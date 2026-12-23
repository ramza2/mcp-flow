"""Agent Run chat-result API — owner-only Tool payload projection."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

import pytest
from app.model_provider.client import ModelProviderClient
from app.models.execution import Execution, ExecutionStep
from app.repositories.mcp_server import MCPServerRepository
from app.repositories.mcp_tool import MCPToolRepository
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from tests.api.test_agent_run_live import _seed_runnable


@pytest.mark.asyncio
async def test_chat_result_no_execution_and_foreign_404(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    agent_id, _ = await _seed_runnable(db_session_factory)
    created = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "반려동물 목록 조회"},
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]

    empty = await authenticated_db_client.get(
        f"/api/v1/agent-requests/{request_id}/chat-result"
    )
    assert empty.status_code == 200, empty.text
    body = empty.json()
    assert body["available"] is False
    assert body["unavailable_reason"] == "NO_EXECUTION"
    assert body["result_details"] == []
    assert body["display_items"] == []

    # No Execution means no LLM call, and a deterministic answer.
    no_execution_answer = await authenticated_db_client.post(
        f"/api/v1/agent-requests/{request_id}/compose-answer"
    )
    assert no_execution_answer.status_code == 200, no_execution_answer.text
    assert no_execution_answer.json()["generated"] is False
    assert no_execution_answer.json()["fallback_reason"] == "NO_EXECUTION"

    foreign = await authenticated_db_client.get(
        f"/api/v1/agent-requests/{uuid.uuid4()}/chat-result"
    )
    assert foreign.status_code == 404


@pytest.mark.asyncio
async def test_chat_result_projects_pets_and_masks_secrets(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session_info = await authenticated_db_client.get("/api/v1/auth/session")
    assert session_info.status_code == 200, session_info.text
    owner_id = uuid.UUID(session_info.json()["user"]["id"])

    agent_id, _ = await _seed_runnable(db_session_factory)
    created = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "반려동물 목록 조회"},
    )
    assert created.status_code == 201, created.text
    request_id = uuid.UUID(created.json()["id"])

    async with db_session_factory() as session:
        server = await MCPServerRepository(session).create(
            code=f"srv-{uuid.uuid4().hex[:8]}",
            name="Pets Server",
            transport_type="STREAMABLE_HTTP",
            endpoint_url="http://127.0.0.1:8091",
            status="ACTIVE",
        )
        tools = MCPToolRepository(session)
        tool = await tools.create_tool(
            mcp_server_id=server.id,
            remote_name=f"listPets.{uuid.uuid4().hex[:6]}",
            display_name="GET /pets",
            tags=["pets"],
            status="ACTIVE",
        )
        version = await tools.create_version(
            mcp_tool_id=tool.id,
            version_no=1,
            content_hash=uuid.uuid4().hex + uuid.uuid4().hex,
            validation_status="VALID",
            remote_description="List pets",
            input_schema={"type": "object", "properties": {}},
            output_schema={
                "type": "object",
                "required": ["pets"],
                "properties": {
                    "pets": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["name", "status"],
                            "properties": {
                                "name": {"type": "string"},
                                "status": {"type": "string"},
                            },
                        },
                    }
                },
            },
        )
        tool.current_version_id = version.id
        now = datetime.now(UTC)
        execution = Execution(
            id=uuid.uuid4(),
            source_type="AGENT_REQUEST",
            trigger_type="USER",
            requester_id=owner_id,
            agent_request_id=request_id,
            agent_version_id=None,
            status="SUCCEEDED",
            plan_schema_version="1.0",
            plan_snapshot={"steps": []},
            plan_hash="e" * 64,
            input_snapshot={},
            policy_snapshot={},
            requested_at=now,
            finished_at=now,
            lock_version=1,
        )
        session.add(execution)
        await session.flush()
        session.add(
            ExecutionStep(
                id=uuid.uuid4(),
                execution_id=execution.id,
                step_key="list_pets",
                step_type="TOOL",
                mcp_tool_version_id=version.id,
                sequence_hint=1,
                status="SUCCEEDED",
                step_snapshot={},
                result_inline={
                    "content": [{"type": "text", "text": "ok"}],
                    "structured_content": {
                        "pets": [
                            {"id": 1, "name": "Alpha", "status": "available"},
                            {"id": 2, "name": "Beta", "status": "pending"},
                        ],
                        "password": "MUST_NOT_LEAK_SECRET",
                    },
                    "metadata": {},
                    "result_type": None,
                    "duration_ms": 12,
                },
                attempt_count=1,
                finished_at=now,
                lock_version=1,
            )
        )
        await session.commit()
        execution_id = execution.id

    ok = await authenticated_db_client.get(
        f"/api/v1/agent-requests/{request_id}/chat-result"
    )
    assert ok.status_code == 200, ok.text
    payload = ok.json()
    assert payload["available"] is True
    assert payload["execution_id"] == str(execution_id)
    assert payload["execution_status"] == "SUCCEEDED"
    assert payload["tool_name"] == "GET /pets"
    assert [(i["name"], i["status"]) for i in payload["display_items"]] == [
        ("Alpha", "available"),
        ("Beta", "pending"),
    ]
    assert "MUST_NOT_LEAK_SECRET" not in ok.text

    # Composer may only send schema-declared Tool evidence to the Agent LLM.
    model_inputs: list[dict] = []

    async def fake_generate(self, target, *, messages, parameters=None):
        model_inputs.append(json.loads(messages[-1]["content"]))
        return {"answer": (
            "조회된 반려동물은 Alpha와 Beta이며 상태는 각각 available, pending입니다."
        )}

    monkeypatch.setattr(ModelProviderClient, "generate_json", fake_generate)
    answer = await authenticated_db_client.post(
        f"/api/v1/agent-requests/{request_id}/compose-answer"
    )
    assert answer.status_code == 200, answer.text
    first = answer.json()
    assert first["generated"] is True
    assert first["from_cache"] is False
    assert first["execution_id"] == str(execution_id)
    assert "Alpha와 Beta" in first["answer_text"]
    assert len(model_inputs) == 1
    assert model_inputs[0]["evidence"] == {
        "pets": [
            {"name": "Alpha", "status": "available"},
            {"name": "Beta", "status": "pending"},
        ]
    }
    assert "MUST_NOT_LEAK_SECRET" not in str(model_inputs)

    again = await authenticated_db_client.post(
        f"/api/v1/agent-requests/{request_id}/compose-answer"
    )
    assert again.status_code == 200
    assert again.json()["from_cache"] is True
    assert again.json()["answer_text"] == first["answer_text"]
    assert len(model_inputs) == 1


@pytest.mark.asyncio
async def test_chat_result_schema_invalid_fail_closed(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    session_info = await authenticated_db_client.get("/api/v1/auth/session")
    owner_id = uuid.UUID(session_info.json()["user"]["id"])
    agent_id, _ = await _seed_runnable(db_session_factory)
    created = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "조회"},
    )
    request_id = uuid.UUID(created.json()["id"])

    async with db_session_factory() as session:
        server = await MCPServerRepository(session).create(
            code=f"srv-{uuid.uuid4().hex[:8]}",
            name="Bad Schema Server",
            transport_type="STREAMABLE_HTTP",
            endpoint_url="http://127.0.0.1:8091",
            status="ACTIVE",
        )
        tools = MCPToolRepository(session)
        tool = await tools.create_tool(
            mcp_server_id=server.id,
            remote_name=f"bad.{uuid.uuid4().hex[:6]}",
            display_name="Bad Tool",
            status="ACTIVE",
        )
        version = await tools.create_version(
            mcp_tool_id=tool.id,
            version_no=1,
            content_hash=uuid.uuid4().hex + uuid.uuid4().hex,
            validation_status="VALID",
            input_schema={"type": "object"},
            output_schema={
                "type": "object",
                "required": ["pets"],
                "properties": {"pets": {"type": "array"}},
            },
        )
        now = datetime.now(UTC)
        execution = Execution(
            id=uuid.uuid4(),
            source_type="AGENT_REQUEST",
            trigger_type="USER",
            requester_id=owner_id,
            agent_request_id=request_id,
            status="SUCCEEDED",
            plan_schema_version="1.0",
            plan_snapshot={"steps": []},
            plan_hash="f" * 64,
            input_snapshot={},
            policy_snapshot={},
            requested_at=now,
            finished_at=now,
            lock_version=1,
        )
        session.add(execution)
        await session.flush()
        session.add(
            ExecutionStep(
                id=uuid.uuid4(),
                execution_id=execution.id,
                step_key="bad",
                step_type="TOOL",
                mcp_tool_version_id=version.id,
                sequence_hint=1,
                status="SUCCEEDED",
                step_snapshot={},
                result_inline={
                    "content": [],
                    "structured_content": {"not_pets": True},
                    "metadata": {},
                    "duration_ms": 1,
                },
                attempt_count=1,
                finished_at=now,
                lock_version=1,
            )
        )
        await session.commit()

    result = await authenticated_db_client.get(
        f"/api/v1/agent-requests/{request_id}/chat-result"
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["available"] is False
    assert body["unavailable_reason"] == "SCHEMA_INVALID"
    assert body["result_details"] == []
    assert body["display_items"] == []


_PETS_OUTPUT_SCHEMA = {
    "type": "object",
    "required": ["pets"],
    "properties": {
        "pets": {
            "type": "array",
            "items": {
                "type": "object",
                "required": ["name", "status"],
                "properties": {
                    "name": {"type": "string"},
                    "status": {"type": "string"},
                },
            },
        }
    },
}


@pytest.mark.asyncio
async def test_chat_result_factory_wrapper_body_pets_not_http_status_text(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Real Factory Runtime shape: ok/http_status/body.pets — not content 'HTTP 200'."""
    session_info = await authenticated_db_client.get("/api/v1/auth/session")
    owner_id = uuid.UUID(session_info.json()["user"]["id"])
    agent_id, _ = await _seed_runnable(db_session_factory)
    created = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "반려동물 목록 조회"},
    )
    assert created.status_code == 201, created.text
    request_id = uuid.UUID(created.json()["id"])

    async with db_session_factory() as session:
        server = await MCPServerRepository(session).create(
            code=f"srv-{uuid.uuid4().hex[:8]}",
            name="Factory Pets Server",
            transport_type="STREAMABLE_HTTP",
            endpoint_url="http://127.0.0.1:8091",
            status="ACTIVE",
        )
        tools = MCPToolRepository(session)
        tool = await tools.create_tool(
            mcp_server_id=server.id,
            remote_name=f"factory.pets.{uuid.uuid4().hex[:6]}",
            display_name="GET /pets",
            tags=["pets"],
            status="ACTIVE",
        )
        version = await tools.create_version(
            mcp_tool_id=tool.id,
            version_no=1,
            content_hash=uuid.uuid4().hex + uuid.uuid4().hex,
            validation_status="VALID",
            remote_description="Factory list pets",
            input_schema={"type": "object", "properties": {}},
            output_schema=_PETS_OUTPUT_SCHEMA,
        )
        tool.current_version_id = version.id
        now = datetime.now(UTC)
        execution = Execution(
            id=uuid.uuid4(),
            source_type="AGENT_REQUEST",
            trigger_type="USER",
            requester_id=owner_id,
            agent_request_id=request_id,
            status="SUCCEEDED",
            plan_schema_version="1.0",
            plan_snapshot={"steps": []},
            plan_hash="a" * 64,
            input_snapshot={},
            policy_snapshot={},
            requested_at=now,
            finished_at=now,
            lock_version=1,
        )
        session.add(execution)
        await session.flush()
        session.add(
            ExecutionStep(
                id=uuid.uuid4(),
                execution_id=execution.id,
                step_key="factory_list_pets",
                step_type="TOOL",
                mcp_tool_version_id=version.id,
                sequence_hint=1,
                status="SUCCEEDED",
                step_snapshot={},
                result_inline={
                    # Exact Factory Runtime MCP projection (runtime_mcp.py).
                    "content": [{"type": "text", "text": "HTTP 200"}],
                    "structured_content": {
                        "ok": True,
                        "http_status": 200,
                        "latency_ms": 18,
                        "protocol_version": "2026-07-28",
                        "body": {
                            "pets": [
                                {"id": 1, "name": "Alpha", "status": "available"},
                                {"id": 2, "name": "Beta", "status": "pending"},
                            ]
                        },
                    },
                    "metadata": {},
                    "result_type": None,
                    "duration_ms": 18,
                },
                attempt_count=1,
                finished_at=now,
                lock_version=1,
            )
        )
        await session.commit()

    response = await authenticated_db_client.get(
        f"/api/v1/agent-requests/{request_id}/chat-result"
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["available"] is True
    assert [(i["name"], i["status"]) for i in payload["display_items"]] == [
        ("Alpha", "available"),
        ("Beta", "pending"),
    ]
    assert "Alpha" in response.text and "available" in response.text
    assert "Beta" in response.text and "pending" in response.text
    # Transport status text must not become the business answer.
    assert payload["summary_text"] is not None
    assert "HTTP 200" not in payload["summary_text"]
    assert "2건" in payload["summary_text"]


@pytest.mark.asyncio
async def test_chat_result_rejects_http_200_content_without_pets_projection(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Content-only 'HTTP 200' without pets must not be treated as the result."""
    session_info = await authenticated_db_client.get("/api/v1/auth/session")
    owner_id = uuid.UUID(session_info.json()["user"]["id"])
    agent_id, _ = await _seed_runnable(db_session_factory)
    created = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "조회"},
    )
    request_id = uuid.UUID(created.json()["id"])

    async with db_session_factory() as session:
        server = await MCPServerRepository(session).create(
            code=f"srv-{uuid.uuid4().hex[:8]}",
            name="Http Only Server",
            transport_type="STREAMABLE_HTTP",
            endpoint_url="http://127.0.0.1:8091",
            status="ACTIVE",
        )
        tools = MCPToolRepository(session)
        tool = await tools.create_tool(
            mcp_server_id=server.id,
            remote_name=f"http.only.{uuid.uuid4().hex[:6]}",
            display_name="Opaque Tool",
            status="ACTIVE",
        )
        version = await tools.create_version(
            mcp_tool_id=tool.id,
            version_no=1,
            content_hash=uuid.uuid4().hex + uuid.uuid4().hex,
            validation_status="VALID",
            input_schema={"type": "object"},
            output_schema=None,
        )
        now = datetime.now(UTC)
        execution = Execution(
            id=uuid.uuid4(),
            source_type="AGENT_REQUEST",
            trigger_type="USER",
            requester_id=owner_id,
            agent_request_id=request_id,
            status="SUCCEEDED",
            plan_schema_version="1.0",
            plan_snapshot={"steps": []},
            plan_hash="b" * 64,
            input_snapshot={},
            policy_snapshot={},
            requested_at=now,
            finished_at=now,
            lock_version=1,
        )
        session.add(execution)
        await session.flush()
        session.add(
            ExecutionStep(
                id=uuid.uuid4(),
                execution_id=execution.id,
                step_key="opaque",
                step_type="TOOL",
                mcp_tool_version_id=version.id,
                sequence_hint=1,
                status="SUCCEEDED",
                step_snapshot={},
                result_inline={
                    "content": [{"type": "text", "text": "HTTP 200"}],
                    "structured_content": {
                        "ok": True,
                        "http_status": 200,
                        "body": {"message": "no pets here"},
                    },
                    "metadata": {},
                    "duration_ms": 3,
                },
                attempt_count=1,
                finished_at=now,
                lock_version=1,
            )
        )
        await session.commit()

    response = await authenticated_db_client.get(
        f"/api/v1/agent-requests/{request_id}/chat-result"
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["available"] is False
    assert payload["unavailable_reason"] == "NO_SAFE_PROJECTION"
    assert payload["display_items"] == []
    assert payload["summary_text"] is not None
    assert "HTTP 200" not in payload["summary_text"]
    assert "no pets here" not in response.text


@pytest.mark.parametrize("case", [
    "ticket", "large_docs", "large_docs_fake_url", "large_docs_model_error",
    "empty_docs", "invalid_large_docs", "docs_late_command", "docs_ungrounded_command",
    "docs_source_absence_footer", "docs_source_contradiction", "docs_multi_command",
    "docs_unknown_reference", "docs_legacy_shape", "docs_forged_text_ref", "docs_code_context",
    "failed_step", "failed_upstream", "oversize",
])
@pytest.mark.asyncio
async def test_chat_result_composes_generic_schema_declared_tool(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    """Non-pet structured results reach the LLM only through declared fields."""
    large_docs = case != "ticket"
    expected_unavailable = {
        "empty_docs": "NO_SAFE_PROJECTION",
        "invalid_large_docs": "SCHEMA_INVALID",
        "failed_step": "NO_TOOL_STEP",
        "failed_upstream": "UPSTREAM_FAILED",
        "oversize": "TOO_LARGE",
    }.get(case)
    if large_docs:
        output_schema = {
            "type": "object", "required": ["results"], "properties": {
                "results": {"type": "array", "items": {
                    "type": "object", "required": ["title", "content", "contentUrl"],
                    "properties": {
                        "title": {"type": "string"},
                        "content": {"type": "string"},
                        "contentUrl": {"type": "string"},
                        "password": {"type": "string"},
                    },
                }},
            },
        }
        structured = {"results": [
            {
                "title": f"WSL guide {i}",
                "content": "한글 WSL 개발 환경 문서 " * 150,
                "contentUrl": f"https://learn.microsoft.com/docs/{i}",
                "password": "DONT_SEND_SECRET",
                "undeclared": "DONT_SEND_UNDECLARED",
            }
            for i in range(10)
        ]}
        question = "WSL2 공식 문서를 검색하고 출처를 알려줘"
        answer_text = "WSL 개발 환경 설치 안내 문서를 참고할 수 있습니다."
        if case.startswith("docs_"):
            question = "Windows 11의 WSL2 설치 방법을 검색하고 참고 주소를 알려줘"
            for item in structured["results"]:
                item["content"] = (
                    "한글 WSL 개발 환경 문서 " * 10 + "wsl.exe --list --verbose. "
                    + "한글 WSL 개발 환경 문서 " * 60 + "Run wsl --install. Restart."
                )
            answer_text = (
                "1. 관리자 PowerShell에서 설치합니다.\n`wsl --install`\n"
                "2. 설치 상태를 확인합니다.\n`wsl.exe --list --verbose`"
            )
            if case == "docs_source_absence_footer":
                answer_text += "\n설치 상태를 확인합니다."
            if case == "docs_multi_command":
                for item in structured["results"]:
                    item["content"] += (
                        " WSL documentation background " * 40
                        + "List available distributions: `wsl --list --online`."
                    )
                answer_text += "\n3. 배포판 목록을 확인합니다.\n`wsl --list --online`"
        if case == "empty_docs":
            structured["results"] = []
        elif case == "invalid_large_docs":
            # Invalid field outside the eventual evidence budget must still
            # cause full schema re-validation to fail.
            structured["results"][-1].pop("title")
        elif case == "failed_upstream":
            structured = {"ok": True, "http_status": 404, "body": structured}
        elif case == "oversize":
            structured["results"][0]["content"] = "X" * 256_001
    else:
        output_schema = {
            "type": "object", "required": ["ticket_id", "priority"], "properties": {
                "ticket_id": {"type": "string"},
                "priority": {"type": "integer"},
                "password": {"type": "string"},
            },
        }
        structured = {
            "ticket_id": "INC-42", "priority": 2,
            "password": "DONT_SEND_SECRET",
            "undeclared": "DONT_SEND_UNDECLARED",
        }
        question = "장애 티켓 INC-42의 우선순위를 알려줘"
        answer_text = "장애 티켓 INC-42의 우선순위는 2입니다."
    session_info = await authenticated_db_client.get("/api/v1/auth/session")
    assert session_info.status_code == 200
    owner_id = uuid.UUID(session_info.json()["user"]["id"])
    agent_id, _ = await _seed_runnable(db_session_factory)
    created = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={
            "agent_id": str(agent_id),
            "request_text": question,
        },
    )
    assert created.status_code == 201, created.text
    request_id = uuid.UUID(created.json()["id"])

    async with db_session_factory() as session:
        server = await MCPServerRepository(session).create(
            code=f"srv-{uuid.uuid4().hex[:8]}",
            name="Ticket MCP Server",
            transport_type="STREAMABLE_HTTP",
            endpoint_url="http://127.0.0.1:8091",
            status="ACTIVE",
        )
        tools = MCPToolRepository(session)
        tool = await tools.create_tool(
            mcp_server_id=server.id,
            remote_name=(
                "microsoft_docs_search" if case.startswith("docs_")
                else f"getTicket.{uuid.uuid4().hex[:6]}"
            ),
            display_name="Get Ticket",
            status="ACTIVE",
        )
        version = await tools.create_version(
            mcp_tool_id=tool.id,
            version_no=1,
            content_hash=uuid.uuid4().hex + uuid.uuid4().hex,
            validation_status="VALID",
            input_schema={"type": "object", "properties": {}},
            output_schema=output_schema,
        )
        tool.current_version_id = version.id
        now = datetime.now(UTC)
        execution = Execution(
            id=uuid.uuid4(),
            source_type="AGENT_REQUEST",
            trigger_type="USER",
            requester_id=owner_id,
            agent_request_id=request_id,
            status="PARTIALLY_SUCCEEDED" if case == "failed_step" else "SUCCEEDED",
            plan_schema_version="1.0",
            plan_snapshot={"steps": []},
            plan_hash="c" * 64,
            input_snapshot={},
            policy_snapshot={},
            requested_at=now,
            finished_at=now,
            lock_version=1,
        )
        session.add(execution)
        await session.flush()
        session.add(
            ExecutionStep(
                id=uuid.uuid4(),
                execution_id=execution.id,
                step_key="ticket_lookup",
                step_type="TOOL",
                mcp_tool_version_id=version.id,
                sequence_hint=1,
                status="FAILED" if case == "failed_step" else "SUCCEEDED",
                step_snapshot={},
                result_inline={
                    "content": [{"type": "text", "text": "HTTP 200"}],
                    "structured_content": structured,
                    "metadata": {},
                    "duration_ms": 10,
                },
                attempt_count=1,
                finished_at=now,
                lock_version=1,
            )
        )
        await session.commit()

    result = await authenticated_db_client.get(
        f"/api/v1/agent-requests/{request_id}/chat-result"
    )
    assert result.status_code == 200, result.text
    if expected_unavailable is not None:
        assert result.json()["available"] is False
        assert result.json()["unavailable_reason"] == expected_unavailable
        assert result.json()["result_details"] == []
        assert result.json()["display_items"] == []
        assert "DONT_SEND_SECRET" not in result.text

        async def unexpected_generate(self, target, *, messages, parameters=None):
            pytest.fail("unavailable result must not invoke answer model")

        monkeypatch.setattr(ModelProviderClient, "generate_json", unexpected_generate)
        answer = await authenticated_db_client.post(
            f"/api/v1/agent-requests/{request_id}/compose-answer"
        )
        assert answer.status_code == 200, answer.text
        assert answer.json()["generated"] is False
        assert answer.json()["fallback_reason"] == expected_unavailable
        return
    assert result.json()["available"] is True
    assert result.json()["display_items"] == []
    details = result.json()["result_details"]
    if large_docs:
        assert len(details) == 10
        assert details[0] == {
            "title": "WSL guide 0", "url": "https://learn.microsoft.com/docs/0",
        }
        assert "한글 WSL 개발 환경 문서" not in result.text
    else:
        assert details == [{"ticket_id": "INC-42", "priority": "2"}]
    assert "safe_evidence" not in result.json()
    assert "document_search" not in result.json()
    assert "DONT_SEND_UNDECLARED" not in result.text
    assert "DONT_SEND_SECRET" not in result.text
    assert "HTTP 200" not in result.text
    assert result.json()["truncated"] is large_docs

    model_inputs: list[dict] = []

    async def fake_generate(self, target, *, messages, parameters=None):
        model_inputs.append(json.loads(messages[-1]["content"]))
        if case == "large_docs_fake_url":
            return {"answer": "공식 출처: https://invented.example/fake"}
        if case == "docs_ungrounded_command":
            return {"blocks": [{"type": "text", "text": "버전 확인: wsl --list --verbose"}]}
        if case == "docs_unknown_reference":
            return {"blocks": [{"type": "command_ref", "id": "cmd_99"}]}
        if case == "docs_legacy_shape":
            return {"answer": "설치합니다.\n[[cmd_01]]"}
        if case == "docs_forged_text_ref":
            return {"blocks": [{"type": "text", "text": "설치합니다.\n[[cmd_01]]"}]}
        if case == "docs_code_context":
            return {"blocks": [
                {"type": "text", "text": "```powershell"},
                {"type": "command_ref", "id": "cmd_01"},
                {"type": "text", "text": "```"},
            ]}
        if case.startswith("docs_"):
            catalog = model_inputs[-1]["command_examples"]
            assert isinstance(catalog, dict)
            refs = {f"`{literal}`": ref for ref, literal in catalog.items()}
            blocks = []
            for line in answer_text.splitlines():
                if line in refs:
                    blocks.append({"type": "command_ref", "id": refs[line]})
                else:
                    assert "`" not in line
                    blocks.append({"type": "text", "text": line})
            if case == "docs_source_absence_footer":
                blocks.append({"type": "text", "text": "\n참고 문서 주소가 제공되지 않았습니다."})
            if case == "docs_source_contradiction":
                blocks.append({
                    "type": "text",
                    "text": "추가로 참고 문서 주소가 제공되지 않았습니다.",
                })
            return {"blocks": blocks}
        if case == "large_docs_model_error":
            from app.model_provider.errors import ModelProviderError

            raise ModelProviderError(error_code="TIMEOUT", message="test failure")
        return {"answer": answer_text}

    monkeypatch.setattr(ModelProviderClient, "generate_json", fake_generate)
    answer = await authenticated_db_client.post(
        f"/api/v1/agent-requests/{request_id}/compose-answer"
    )
    assert answer.status_code == 200, answer.text
    response = answer.json()
    fallback = case in {
        "large_docs_fake_url", "large_docs_model_error", "docs_ungrounded_command",
        "docs_source_contradiction", "docs_unknown_reference", "docs_legacy_shape",
        "docs_forged_text_ref", "docs_code_context",
    }
    assert response["generated"] is not fallback
    if fallback:
        expected_reason = {
            "large_docs_fake_url": "MODEL_ANSWER_LINK_REJECTED",
            "large_docs_model_error": "MODEL_PROVIDER_ERROR",
            "docs_ungrounded_command": "MODEL_ANSWER_COMMAND_UNGROUNDED",
            "docs_source_contradiction": "MODEL_ANSWER_SOURCE_CONTRADICTION",
            "docs_unknown_reference": "MODEL_ANSWER_COMMAND_UNGROUNDED",
            "docs_legacy_shape": "MODEL_RESPONSE_SHAPE_INVALID",
            "docs_forged_text_ref": "MODEL_ANSWER_COMMAND_UNGROUNDED",
            "docs_code_context": "MODEL_ANSWER_COMMAND_UNGROUNDED",
        }[case]
        assert response["fallback_reason"] == expected_reason
        assert "자연어 답변을 생성하지 못했습니다" in response["answer_text"]
        assert "invented.example" not in response["answer_text"]
    elif large_docs:
        assert response["answer_text"].startswith(answer_text)
        assert response["fallback_reason"] is None
        if case == "docs_source_absence_footer":
            assert "참고 문서 주소가 제공되지 않았습니다." not in response["answer_text"]
    else:
        assert response["answer_text"] == answer_text
        assert response["fallback_reason"] is None
    assert "cmd_" not in response["answer_text"]
    assert len(model_inputs) == 1
    evidence = model_inputs[0]["evidence"]
    if large_docs:
        rows = evidence["results"]
        assert 1 < len(rows) < 10
        assert rows[0]["title"] == "WSL guide 0"
        # Source URLs are server-only; the model must not echo or invent them.
        assert all(set(row) <= {"title", "content"} for row in rows)
        assert "https://" not in json.dumps(evidence)
        assert rows[0]["content"]
        if case.startswith("docs_"):
            assert "wsl --install" in rows[0]["content"]
            assert "wsl.exe --list --verbose" in rows[0]["content"]
            assert len(rows[0]["content"]) <= 400
        if case == "docs_multi_command":
            assert "wsl --list --online" in rows[0]["content"]
        assert "https://learn.microsoft.com/docs/0" in response["answer_text"]
        assert "문장별 인용 아님" in response["answer_text"]
        assert "일부 조회 근거" in response["answer_text"]
        source_urls = [
            line.strip().removeprefix("- ")
            for line in response["answer_text"].splitlines()
            if "https://" in line
        ]
        assert 1 <= len(source_urls) <= 3
        # Match the server sources to actual projected result details AND the
        # same bounded evidence rows sent to the model (by unique title).
        evidence_titles = {row["title"] for row in rows}
        expected_urls = [
            row["url"] for row in details if row["title"] in evidence_titles
        ][:3]
        assert source_urls == expected_urls
        assert model_inputs[0]["server_reference_count"] == len(source_urls)
        assert len(source_urls) == len(set(source_urls))
        assert len(response["answer_text"]) <= 2_400
        if not fallback:
            cached = await authenticated_db_client.post(
                f"/api/v1/agent-requests/{request_id}/compose-answer"
            )
            assert cached.status_code == 200
            assert cached.json()["from_cache"] is True
            assert cached.json()["answer_text"] == response["answer_text"]
            assert len(model_inputs) == 1
        assert len(json.dumps(
            evidence, ensure_ascii=False, separators=(",", ":"),
        ).encode("utf-8")) <= 6144
    else:
        assert evidence == {"ticket_id": "INC-42", "priority": 2}
    assert "DONT_SEND_SECRET" not in str(model_inputs)
    assert "DONT_SEND_UNDECLARED" not in str(model_inputs)
