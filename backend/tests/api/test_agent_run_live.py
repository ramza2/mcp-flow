"""Real AgentRun phase 1 — owner-scoped persistence and actual Analyzer path.

The model provider is mocked at the external HTTP boundary; these tests are
not claims of actual ModelOps performance or MCP execution.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from app.agent.parameter_builder import ParameterBuilderService
from app.agent.plan_generator import PlanGeneratorService
from app.agent.plan_validator import PlanValidatorService
from app.agent.tool_selector import ToolSelectorService
from app.model_provider.client import ModelProviderClient
from app.models.agent import AgentVersion
from app.models.conversation import AgentRequest
from app.models.model_profile import LLMProfile
from app.repositories.agent import AgentRepository
from app.repositories.agent_version import AgentVersionRepository
from app.repositories.clarification_request import ClarificationRequestRepository
from app.repositories.parameter_build import ParameterBuildRepository
from app.repositories.plan_generation import PlanGenerationRepository
from app.repositories.plan_validation import PlanValidationRepository
from app.repositories.tool_selection import ToolSelectionRepository
from httpx import AsyncClient
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def _seed_runnable(
    factory: async_sessionmaker[AsyncSession],
    *,
    visibility: str = "INTERNAL",
    owner_id: uuid.UUID | None = None,
) -> tuple[uuid.UUID, uuid.UUID]:
    async with factory() as session:
        profile = LLMProfile(
            code=f"profile-{uuid.uuid4().hex[:10]}",
            name="Mocked ModelOps profile",
            provider="OPENAI_COMPATIBLE",
            model="qwen3-14b",
            base_url="https://modelops-gateway.openlink.kr/v1",
        )
        session.add(profile)
        await session.flush()
        agent = await AgentRepository(session).create(
            code=f"agent-{uuid.uuid4().hex[:10]}",
            name="Real Analysis Agent",
            status="ACTIVE",
            visibility=visibility,
            owner_id=owner_id,
        )
        version = await AgentVersionRepository(session).create(
            agent_id=agent.id,
            version_no=2,
            system_instruction="Structure the user's request only.",
            llm_profile_id=profile.id,
            request_schema_version="1.0",
            plan_schema_version="1.0",
            selection_settings={},
            planning_settings={},
            response_settings={},
            content_hash="a" * 64,
        )
        version.status = "PUBLISHED"
        agent.current_version_id = version.id
        await session.commit()
        return agent.id, version.id


@pytest.mark.asyncio
async def test_live_agent_run_persists_then_analyzes_only_once(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent_id, version_id = await _seed_runnable(db_session_factory)
    sent: list[str] = []

    async def fake_generate(self, target, *, messages, parameters=None):
        sent.append(messages[-1]["content"])
        return {
            "intent": "Find project documents",
            "entities": [],
            "constraints": [],
            "expected_outputs": ["Found documents"],
            "required_capabilities": ["document.lookup"],
            "risk_hints": ["READ_ONLY"],
            "missing_inputs": [],
            "ambiguities": [],
            "needs_clarification": False,
        }

    monkeypatch.setattr(ModelProviderClient, "generate_json", fake_generate)

    agents = await authenticated_db_client.get("/api/v1/agent-requests/available-agents")
    assert agents.status_code == 200
    assert any(item["id"] == str(agent_id) for item in agents.json()["items"])

    response = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "프로젝트 문서를 검색해줘"},
    )
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["status"] == "RECEIVED"
    assert created["agent_version_id"] == str(version_id)
    assert created["structured_request"] is None
    request_id = created["id"]

    # No asynchronous model call or Tool call at submission time.
    assert not sent

    analyzed = await authenticated_db_client.post(f"/api/v1/agent-requests/{request_id}/analyze")
    assert analyzed.status_code == 200, analyzed.text
    assert analyzed.json()["status"] == "RETRIEVING"
    assert analyzed.json()["structured_request"]["intent"] == "Find project documents"
    assert sent == ["프로젝트 문서를 검색해줘"]

    persisted = await authenticated_db_client.get(f"/api/v1/agent-requests/{request_id}")
    assert persisted.status_code == 200
    assert persisted.json()["status"] == "RETRIEVING"

    latest = await authenticated_db_client.get(
        f"/api/v1/agent-requests/conversations/{created['conversation_id']}/latest"
    )
    assert latest.status_code == 200
    assert latest.json()["id"] == request_id

    duplicate = await authenticated_db_client.post(
        f"/api/v1/agent-requests/{request_id}/analyze"
    )
    assert duplicate.status_code == 409
    assert sent == ["프로젝트 문서를 검색해줘"]


@pytest.mark.asyncio
async def test_live_agent_run_rejects_unpublished_and_blank_prompt(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    agent_id, _ = await _seed_runnable(db_session_factory)
    invalid = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "  "},
    )
    assert invalid.status_code == 422
    async with db_session_factory() as session:
        version = (await session.execute(
            select(AgentVersion).where(AgentVersion.agent_id == agent_id)
        )).scalar_one()
        version.status = "DRAFT"
        await session.commit()
    agents = await authenticated_db_client.get("/api/v1/agent-requests/available-agents")
    assert not any(a["id"] == str(agent_id) for a in agents.json()["items"])
    response = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "문서를 검색해줘"},
    )
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_live_agent_run_private_other_owner_is_hidden_and_rejected(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    other_id = uuid.uuid4()
    agent_id, _ = await _seed_runnable(
        db_session_factory, visibility="PRIVATE", owner_id=other_id
    )
    agents = await authenticated_db_client.get("/api/v1/agent-requests/available-agents")
    assert not any(a["id"] == str(agent_id) for a in agents.json()["items"])
    response = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "개인 문서 검색"},
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_live_agent_run_private_own_active_published_is_listed(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    session = await authenticated_db_client.get("/api/v1/auth/session")
    assert session.status_code == 200, session.text
    owner_id = uuid.UUID(session.json()["user"]["id"])
    agent_id, _ = await _seed_runnable(
        db_session_factory, visibility="PRIVATE", owner_id=owner_id
    )
    agents = await authenticated_db_client.get("/api/v1/agent-requests/available-agents")
    assert agents.status_code == 200
    assert any(a["id"] == str(agent_id) for a in agents.json()["items"])


@pytest.mark.asyncio
async def test_unowned_agent_run_request_does_not_leak(
    authenticated_db_client: AsyncClient,
) -> None:
    missing_id = uuid.uuid4()
    response = await authenticated_db_client.get(
        f"/api/v1/agent-requests/{missing_id}"
    )
    assert response.status_code == 404
    response = await authenticated_db_client.post(
        f"/api/v1/agent-requests/{missing_id}/analyze"
    )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_agent_run_selection_bridge_is_owner_scoped_and_one_shot(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent_id, _ = await _seed_runnable(db_session_factory)
    created_response = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "날씨를 조회해줘"},
    )
    assert created_response.status_code == 201
    request_id = created_response.json()["id"]
    base = f"/api/v1/agent-requests/{request_id}"

    before = await authenticated_db_client.get(f"{base}/selection")
    assert before.status_code == 200
    assert before.json()["selection"] is None

    premature = await authenticated_db_client.post(f"{base}/select-tool")
    assert premature.status_code == 409

    async with db_session_factory() as session:
        await session.execute(
            update(AgentRequest)
            .where(AgentRequest.id == uuid.UUID(request_id))
            .values(status="RETRIEVING")
        )
        await session.commit()

    stored_run = SimpleNamespace(
        id=uuid.uuid4(),
        decision="NO_MATCH",
        selected_tool_version_id=None,
        confidence=None,
        reason_summary=None,
        created_at=datetime.now(UTC),
    )
    calls: list[uuid.UUID] = []

    async def fake_select(self, *, agent_request_id: uuid.UUID):
        calls.append(agent_request_id)
        async with db_session_factory() as session:
            await session.execute(
                update(AgentRequest)
                .where(AgentRequest.id == agent_request_id)
                .values(status="REJECTED")
            )
            await session.commit()

    async def fake_latest(self, agent_request_id: uuid.UUID):
        assert agent_request_id == uuid.UUID(request_id)
        return stored_run

    monkeypatch.setattr(ToolSelectorService, "select", fake_select)
    monkeypatch.setattr(
        ToolSelectionRepository, "get_latest_for_agent_request", fake_latest
    )

    selected = await authenticated_db_client.post(f"{base}/select-tool")
    assert selected.status_code == 200, selected.text
    assert selected.json()["request"]["status"] == "REJECTED"
    assert selected.json()["selection"]["decision"] == "NO_MATCH"
    assert selected.json()["selection"]["selected_tool_version_id"] is None
    assert calls == [uuid.UUID(request_id)]

    persisted = await authenticated_db_client.get(f"{base}/selection")
    assert persisted.status_code == 200
    assert persisted.json()["selection"]["id"] == str(stored_run.id)

    duplicate = await authenticated_db_client.post(f"{base}/select-tool")
    assert duplicate.status_code == 409
    assert calls == [uuid.UUID(request_id)]

    missing = uuid.uuid4()
    assert (
        await authenticated_db_client.get(
            f"/api/v1/agent-requests/{missing}/selection"
        )
    ).status_code == 404
    assert (
        await authenticated_db_client.post(
            f"/api/v1/agent-requests/{missing}/select-tool"
        )
    ).status_code == 404


@pytest.mark.asyncio
async def test_agent_run_planning_bridge_is_owner_scoped_and_stage_gated(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent_id, _ = await _seed_runnable(db_session_factory)
    response = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "문서 조회해줘"},
    )
    assert response.status_code == 201
    request_id = response.json()["id"]
    base = f"/api/v1/agent-requests/{request_id}"

    initial = await authenticated_db_client.get(f"{base}/progress")
    assert initial.status_code == 200
    assert initial.json()["parameter_build"] is None
    assert initial.json()["plan"] is None
    assert initial.json()["validation"] is None

    for suffix in ("build-parameters", "generate-plan", "validate-plan"):
        assert (await authenticated_db_client.post(f"{base}/{suffix}")).status_code == 409

    unknown = uuid.uuid4()
    for suffix in ("progress", "build-parameters", "generate-plan", "validate-plan"):
        method = "get" if suffix == "progress" else "post"
        result = await getattr(authenticated_db_client, method)(
            f"/api/v1/agent-requests/{unknown}/{suffix}"
        )
        assert result.status_code == 404

    async with db_session_factory() as session:
        await session.execute(
            update(AgentRequest).where(AgentRequest.id == uuid.UUID(request_id))
            .values(status="BUILDING_PARAMETERS")
        )
        await session.commit()

    calls: list[tuple[str, uuid.UUID]] = []

    async def _advance(name: str, request_uuid: uuid.UUID, to_status: str):
        calls.append((name, request_uuid))
        async with db_session_factory() as session:
            await session.execute(
                update(AgentRequest).where(AgentRequest.id == request_uuid)
                .values(status=to_status)
            )
            await session.commit()

    async def fake_build(self, *, agent_request_id: uuid.UUID):
        await _advance("build", agent_request_id, "PLANNING")

    async def fake_generate(self, *, agent_request_id: uuid.UUID):
        await _advance("generate", agent_request_id, "VALIDATING")

    async def fake_validate(self, *, agent_request_id: uuid.UUID):
        await _advance("validate", agent_request_id, "READY")

    monkeypatch.setattr(ParameterBuilderService, "build", fake_build)
    monkeypatch.setattr(PlanGeneratorService, "generate", fake_generate)
    monkeypatch.setattr(PlanValidatorService, "validate", fake_validate)

    for suffix, expected_status in (
        ("build-parameters", "PLANNING"),
        ("generate-plan", "VALIDATING"),
        ("validate-plan", "READY"),
    ):
        result = await authenticated_db_client.post(f"{base}/{suffix}")
        assert result.status_code == 200, result.text
        assert result.json()["request"]["status"] == expected_status
        assert (await authenticated_db_client.post(f"{base}/{suffix}")).status_code == 409
    assert [name for name, _ in calls] == ["build", "generate", "validate"]
    assert all(id_ == uuid.UUID(request_id) for _, id_ in calls)


@pytest.mark.asyncio
async def test_agent_run_progress_projects_only_safe_binding_values(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.repositories.mcp_server import MCPServerRepository
    from app.repositories.mcp_tool import MCPToolRepository

    agent_id, _ = await _seed_runnable(db_session_factory)
    async with db_session_factory() as session:
        server = await MCPServerRepository(session).create(
            code="preview-server", name="Preview MCP", transport_type="STREAMABLE_HTTP",
            endpoint_url="https://mcp.test/mcp",
        )
        tools = MCPToolRepository(session)
        tool = await tools.create_tool(
            mcp_server_id=server.id, remote_name="docs_search", display_name="공식 문서 검색",
        )
        companion = await tools.create_tool(
            mcp_server_id=server.id, remote_name="docs_detail", display_name="문서 상세 조회",
        )
        version = await tools.create_version(
            mcp_tool_id=tool.id, version_no=1, content_hash="a" * 64,
            validation_status="VALID", input_schema={"properties": {"query": {"type": "string"}}},
        )
        companion_version = await tools.create_version(
            mcp_tool_id=companion.id, version_no=1, content_hash="b" * 64,
            validation_status="VALID", input_schema={"properties": {"id": {"type": "string"}}},
        )
        await session.commit()
        tool_id, version_id = tool.id, version.id
        companion_id, companion_version_id = companion.id, companion_version.id
    response = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "WSL2 development 자료를 요약해 줘"},
    )
    assert response.status_code == 201
    request_id = response.json()["id"]
    now = datetime.now(UTC)
    secret = "MUST_NOT_APPEAR_PRIVATE_SECRET"
    plan_id = uuid.uuid4()
    plan_hash = "a" * 64
    validation_hash = plan_hash

    async def fake_parameter(self, request_uuid: uuid.UUID):
        assert request_uuid == uuid.UUID(request_id)
        return SimpleNamespace(
            id=uuid.uuid4(), tool_version_id=uuid.uuid4(),
            is_complete=True, missing_fields=[], created_at=now,
            input_schema_snapshot={"properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer"},
                "password": {"type": "string"},
                "token": {"type": "string"},
                "city": {"type": "string", "writeOnly": True},
                "payload": {"type": "object"},
                "keyword": {"type": "string"},
                "search": {"type": "string"},
            }},
            bindings_snapshot={
                "query": {"provenance": "USER_EXPLICIT", "binding": {
                    "kind": "LITERAL", "value": "WSL2 development",
                }},
                "limit": {"binding": {"kind": "LITERAL", "value": 5}},
                "password": {"binding": {"kind": "LITERAL", "value": secret}},
                "token": {"binding": {"kind": "SECRET_REF", "secret_id": secret}},
                "city": {"binding": {"kind": "LITERAL", "value": secret}},
                "payload": {"binding": {"kind": "LITERAL", "value": {"x": secret}}},
                "keyword": {"binding": {"kind": "LITERAL", "value": "Bearer " + secret}},
                "search": {"binding": {"kind": "LITERAL", "value": "hidden generated text"}},
            },
        )

    async def fake_plan(self, request_uuid: uuid.UUID):
        assert request_uuid == uuid.UUID(request_id)
        return SimpleNamespace(
            id=plan_id, plan_hash=plan_hash, created_at=now,
            plan_snapshot={
                "goal": "문서 검색", "steps": [
                    {"id": "tool_1", "name": "도구 실행", "type": "TOOL", "config": {
                        "tool_version_id": str(version_id), "bindings": {
                            "query": {"kind": "LITERAL", "value": "WSL2 development"},
                        },
                    }},
                    {"id": "tool_2", "name": "상세", "type": "TOOL", "config": {
                        "tool_version_id": str(companion_version_id), "bindings": {
                            "id": {"kind": "STEP_OUTPUT", "step_id": "tool_1", "path": secret},
                        },
                    }},
                ],
            },
        )

    async def fake_refs(self, run_id: uuid.UUID):
        assert run_id == plan_id
        return [
            SimpleNamespace(step_key="tool_1", mcp_tool_version_id=version_id),
            SimpleNamespace(step_key="tool_2", mcp_tool_version_id=companion_version_id),
        ]

    async def fake_validation(self, request_uuid: uuid.UUID):
        assert request_uuid == uuid.UUID(request_id)
        return SimpleNamespace(
            id=uuid.uuid4(), decision="WAITING_CONFIRMATION",
            confirmation_required=True, errors=[], warnings=[],
            plan_generation_run_id=plan_id, plan_hash=validation_hash,
            created_at=now, policy_snapshot={
                "schema_version": "agent_request_sequential_policy.v1",
                "token": secret,
                "tool_steps": {
                    "tool_1": {"tool_version_id": str(version_id), "policy": {"tool_policy": {
                        "mcp_tool_id": str(tool_id), "risk_class": "READ_ONLY",
                        "requires_confirmation": True, "requires_approval": False,
                    }}},
                    "tool_2": {"tool_version_id": str(companion_version_id), "policy": {
                        "tool_policy": {
                            "mcp_tool_id": str(companion_id), "risk_class": "READ_ONLY",
                        },
                    }},
                },
            },
        )

    async def fake_clarification(self, request_uuid: uuid.UUID):
        assert request_uuid == uuid.UUID(request_id)
        return SimpleNamespace(
            id=uuid.uuid4(), request_type="PLAN_CONFIRMATION",
            prompt_text="실행계획 확인", requested_at=now,
            question_schema={
                "properties": {
                    "confirmed": {"type": "boolean", "default": secret},
                },
                "required": ["confirmed"],
            },
            response_payload={"token": secret},
        )

    monkeypatch.setattr(
        ParameterBuildRepository, "get_latest_for_agent_request", fake_parameter
    )
    monkeypatch.setattr(
        PlanGenerationRepository, "get_latest_for_agent_request", fake_plan
    )
    monkeypatch.setattr(PlanGenerationRepository, "get_tool_refs_for_run", fake_refs)
    monkeypatch.setattr(
        PlanValidationRepository, "get_latest_for_agent_request", fake_validation
    )
    monkeypatch.setattr(
        ClarificationRequestRepository, "get_open_for_agent_request", fake_clarification
    )
    result = await authenticated_db_client.get(
        f"/api/v1/agent-requests/{request_id}/progress"
    )
    assert result.status_code == 200, result.text
    data = result.json()
    fields = {row["name"]: row for row in data["parameter_build"]["arguments"]}
    assert fields["query"]["display_value"] == "WSL2 development"
    assert fields["limit"]["display_value"] == "5"
    assert fields["token"]["display_kind"] == "SECRET"
    for name in ("password", "token", "city", "payload", "keyword", "search"):
        assert fields[name]["display_value"] is None
    assert data["plan"]["goal"] == "문서 검색"
    assert data["plan"]["step_names"] == ["도구 실행", "상세"]
    first, second = data["plan"]["preview_steps"]
    assert first["tool_name"] == "공식 문서 검색"
    assert first["arguments"][0]["display_value"] == "WSL2 development"
    assert first["risk_class"] == "READ_ONLY"
    assert first["requires_confirmation"] is True
    assert second["tool_name"] == "문서 상세 조회"
    assert second["arguments"][0]["display_kind"] == "STEP_OUTPUT"
    assert second["arguments"][0]["display_value"] is None
    assert second["requires_approval"] is None
    assert data["validation"]["decision"] == "WAITING_CONFIRMATION"
    assert data["open_clarification"]["fields"][0]["value_type"] == "boolean"
    assert secret not in result.text
    assert "bindings_snapshot" not in result.text
    assert "plan_snapshot" not in result.text
    assert "response_payload" not in result.text
    assert "hidden generated text" not in result.text
    validation_hash = "b" * 64
    stale = await authenticated_db_client.get(f"/api/v1/agent-requests/{request_id}/progress")
    assert stale.status_code == 200, stale.text
    assert all(step["risk_class"] is None for step in stale.json()["plan"]["preview_steps"])


@pytest.mark.asyncio
async def test_agent_run_without_id_uses_single_runnable_agent(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent_id, version_id = await _seed_runnable(db_session_factory)
    monkeypatch.setattr(
        "app.api.v1.agent_requests.get_settings",
        lambda: SimpleNamespace(default_agent_id=None),
    )
    agents = await authenticated_db_client.get("/api/v1/agent-requests/available-agents")
    assert agents.status_code == 200
    assert agents.json()["default_agent_id"] == str(agent_id)

    created = await authenticated_db_client.post(
        "/api/v1/agent-requests", json={"request_text": "반려동물 목록을 보여줘"},
    )
    assert created.status_code == 201, created.text
    assert created.json()["agent_version_id"] == str(version_id)


@pytest.mark.asyncio
async def test_agent_run_without_id_rejects_ambiguous_default_and_allows_explicit(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent_id, version_id = await _seed_runnable(db_session_factory)
    await _seed_runnable(db_session_factory)
    monkeypatch.setattr(
        "app.api.v1.agent_requests.get_settings",
        lambda: SimpleNamespace(default_agent_id=None),
    )
    agents = await authenticated_db_client.get("/api/v1/agent-requests/available-agents")
    assert agents.status_code == 200
    assert agents.json()["default_agent_id"] is None

    ambiguous = await authenticated_db_client.post(
        "/api/v1/agent-requests", json={"request_text": "목록을 조회해줘"},
    )
    assert ambiguous.status_code == 409
    explicit = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "목록을 조회해줘"},
    )
    assert explicit.status_code == 201
    assert explicit.json()["agent_version_id"] == str(version_id)


@pytest.mark.asyncio
async def test_agent_run_configured_default_pins_version_and_explicit_override(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    default_id, default_version_id = await _seed_runnable(db_session_factory)
    other_id, other_version_id = await _seed_runnable(db_session_factory)
    monkeypatch.setattr(
        "app.api.v1.agent_requests.get_settings",
        lambda: SimpleNamespace(default_agent_id=str(default_id)),
    )
    listed = await authenticated_db_client.get("/api/v1/agent-requests/available-agents")
    assert listed.status_code == 200
    assert listed.json()["default_agent_id"] == str(default_id)

    implicit = await authenticated_db_client.post(
        "/api/v1/agent-requests", json={"request_text": "목록을 조회해줘"},
    )
    assert implicit.status_code == 201, implicit.text
    assert implicit.json()["agent_version_id"] == str(default_version_id)

    explicit = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(other_id), "request_text": "목록을 조회해줘"},
    )
    assert explicit.status_code == 201
    assert explicit.json()["agent_version_id"] == str(other_version_id)


@pytest.mark.asyncio
async def test_configured_private_default_does_not_leak_to_other_owner(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hidden_id, _ = await _seed_runnable(
        db_session_factory, visibility="PRIVATE", owner_id=uuid.uuid4(),
    )
    monkeypatch.setattr(
        "app.api.v1.agent_requests.get_settings",
        lambda: SimpleNamespace(default_agent_id=str(hidden_id)),
    )
    listed = await authenticated_db_client.get("/api/v1/agent-requests/available-agents")
    assert listed.status_code == 200
    assert listed.json()["items"] == []
    assert listed.json()["default_agent_id"] is None

    implicit = await authenticated_db_client.post(
        "/api/v1/agent-requests", json={"request_text": "비공개 Agent 조회"},
    )
    assert implicit.status_code == 409


@pytest.mark.asyncio
async def test_configured_unpublished_default_is_not_automatically_runnable(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent_id, version_id = await _seed_runnable(db_session_factory)
    monkeypatch.setattr(
        "app.api.v1.agent_requests.get_settings",
        lambda: SimpleNamespace(default_agent_id=str(agent_id)),
    )
    async with db_session_factory() as session:
        version = await session.get(AgentVersion, version_id)
        assert version is not None
        version.status = "DRAFT"
        await session.commit()

    listed = await authenticated_db_client.get("/api/v1/agent-requests/available-agents")
    assert listed.status_code == 200
    assert listed.json()["default_agent_id"] is None
    implicit = await authenticated_db_client.post(
        "/api/v1/agent-requests", json={"request_text": "조회"},
    )
    assert implicit.status_code == 409


@pytest.mark.asyncio
async def test_invalid_default_configuration_is_rejected_but_explicit_still_works(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agent_id, _ = await _seed_runnable(db_session_factory)
    monkeypatch.setattr(
        "app.api.v1.agent_requests.get_settings",
        lambda: SimpleNamespace(default_agent_id="not-a-uuid"),
    )
    invalid = await authenticated_db_client.post(
        "/api/v1/agent-requests", json={"request_text": "조회"},
    )
    assert invalid.status_code == 409
    explicit = await authenticated_db_client.post(
        "/api/v1/agent-requests",
        json={"agent_id": str(agent_id), "request_text": "조회"},
    )
    assert explicit.status_code == 201
