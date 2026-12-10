"""Grounded Agent answer composition contracts (no live Model Provider)."""

from __future__ import annotations

import json
import uuid

from app.services.agent_run_answer_composer import (
    _build_messages,
    _fallback_text,
    _validated_answer,
    _with_references,
)
from app.services.agent_run_chat_result import (
    CHAT_EVIDENCE_MAX_BYTES,
    AgentRunChatResult,
    ChatDisplayItem,
    _schema_declared_evidence,
)


def _result(*, evidence=None, available=True):
    return AgentRunChatResult(
        agent_request_id=uuid.uuid4(),
        execution_id=uuid.uuid4(),
        execution_status="SUCCEEDED",
        available=available,
        unavailable_reason=None if available else "SCHEMA_INVALID",
        tool_name="GET /pets/{id}",
        display_items=[ChatDisplayItem(name="Alpha", status="available")],
        summary_text="조회 결과 1건",
        truncated=False,
        safe_evidence=evidence,
    )


def test_answer_prompt_uses_only_bounded_safe_evidence() -> None:
    result = _result(evidence={"id": 1, "name": "Alpha", "status": "available"})
    messages = _build_messages(
        question="ID 1인 반려동물 상세정보를 알려줘", result=result,
    )
    assert messages[0]["role"] == "system"
    assert "Do not infer breed, lifespan" in messages[0]["content"]
    data = json.loads(messages[1]["content"])
    assert data["evidence"] == {"id": 1, "name": "Alpha", "status": "available"}
    assert "GET /pets/{id}" not in messages[1]["content"]


def test_answer_prompt_falls_back_to_allowlisted_rows_when_evidence_too_large() -> None:
    result = _result(evidence={"description": "X" * 10_000})
    messages = _build_messages(question="조회", result=result)
    data = json.loads(messages[1]["content"])
    assert data["evidence"] == [{"name": "Alpha", "status": "available"}]
    assert "X" * 100 not in messages[1]["content"]


def test_schema_projection_strips_sensitive_keys_and_undeclared_payload() -> None:
    schema = {
        "type": "object",
        "properties": {
            "id": {"type": "integer"},
            "name": {"type": "string"},
            "breed": {"type": "string"},
            "password": {"type": "string"},
            "details": {
                "type": "object",
                "properties": {
                    "lifespan_years": {"type": "integer"},
                    "api_key": {"type": "string"},
                },
            },
        },
    }
    data = {
        "id": 1, "name": "Alpha", "breed": "Golden Retriever",
        "password": "DONT_SEND", "unknown": "DONT_SEND",
        "details": {"lifespan_years": 12, "api_key": "DONT_SEND"},
    }
    safe = _schema_declared_evidence(data, schema)
    assert safe == {
        "id": 1,
        "name": "Alpha",
        "breed": "Golden Retriever",
        "details": {"lifespan_years": 12},
    }
    assert "DONT_SEND" not in str(safe)


def test_schema_projection_fails_closed_without_declared_properties() -> None:
    assert _schema_declared_evidence(
        {"raw": "private"}, {"type": "object"},
    ) is None
    assert _schema_declared_evidence(
        {"password": "[REDACTED]"},
        {"type": "object", "properties": {"password": {"type": "string"}}},
    ) is None
    assert _schema_declared_evidence(
        {"name": "Alpha"},
        {"$ref": "#/definitions/pet"},
    ) is None


def test_answer_validation_rejects_oversize_and_redacted_content() -> None:
    assert _validated_answer({"answer": "Alpha는 조회된 반려동물입니다."}) == (
        "Alpha는 조회된 반려동물입니다."
    )
    assert _validated_answer({"answer": ""}) is None
    assert _validated_answer({"answer": "[REDACTED]"}) is None
    assert _validated_answer({"answer": "X" * 2_000}) is None
    assert _validated_answer({"wrong": "Alpha"}) is None


def test_deterministic_fallback_has_only_verified_facts() -> None:
    text = _fallback_text(_result())
    assert "Alpha" in text and "available" in text
    assert "골든리트리버" not in text
    unavailable = _fallback_text(_result(available=False))
    assert unavailable == "조회 결과 1건"


def test_answer_is_never_composed_for_unavailable_execution(monkeypatch) -> None:
    import asyncio
    from unittest.mock import AsyncMock

    from app.services.agent_run_answer_composer import AgentRunAnswerComposer
    from app.services.agent_run_chat_result import AgentRunChatResultService

    async def fake_result(*, agent_request_id, requester_id):
        return _result(available=False)

    fake_get = AsyncMock(side_effect=fake_result)
    monkeypatch.setattr(AgentRunChatResultService, "get_for_owner", fake_get)
    composer = AgentRunAnswerComposer(session=object())
    response = asyncio.run(
        composer.compose_for_owner(
            agent_request_id=uuid.uuid4(), requester_id=uuid.uuid4(),
        )
    )
    assert response.generated is False
    assert response.fallback_reason == "SCHEMA_INVALID"
    assert fake_get.await_count == 1


def test_legacy_display_row_fallback_respects_utf8_evidence_budget() -> None:
    from dataclasses import replace

    result = replace(
        _result(),
        display_items=[ChatDisplayItem(name="한" * 200, status="글" * 64)] * 20,
    )
    payload = json.loads(_build_messages(question="조회", result=result)[1]["content"])
    rows = payload["evidence"]
    assert 0 < len(rows) < 20
    assert len(json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )) <= CHAT_EVIDENCE_MAX_BYTES


def test_references_use_only_bounded_source_fields_and_deduplicate() -> None:
    from dataclasses import replace

    result = replace(
        _result(evidence={"results": [
            {"title": "WSL 설치", "contentUrl": "https://learn.microsoft.com/a"},
            {"title": "중복", "url": "https://learn.microsoft.com/a"},
            {"title": "문서 B", "href": "https://learn.microsoft.com/b"},
            {"title": "무시", "url": "https://example.org/?token=secret"},
            {"description": "https://example.org/not-a-source"},
            {"title": "문서 C", "url": "https://learn.microsoft.com/c"},
            {"title": "문서 D", "url": "https://learn.microsoft.com/d"},
        ]}),
        truncated=True,
    )
    answer = _with_references("설치 문서를 참고하세요.", result)
    assert answer is not None
    assert answer.count("https://learn.microsoft.com/a") == 1
    assert "WSL 설치" in answer
    assert "https://learn.microsoft.com/b" in answer
    assert "https://learn.microsoft.com/c" in answer
    assert "https://learn.microsoft.com/d" not in answer
    assert "example.org" not in answer
    assert "문장별 인용 아님" in answer
    assert "일부 조회 근거" in answer


def test_model_links_and_extra_fields_are_rejected() -> None:
    for answer in (
        "https://example.org/fake",
        "www.example.org",
        "mailto:someone@example.org",
        "https:example.org",
        "//example.org/path",
        "example.org",
        "[공식 문서](/fake)",
        "[문서][ref]",
        "[ref]: /fake",
        "ｈｔｔｐｓ：／／example.org",
        "<a href='/fake'>문서</a>",
        "숨김\u200b링크",
    ):
        assert _validated_answer({"answer": answer}) is None
    assert _validated_answer({"answer": "조회 결과", "sources": []}) is None
    assert _validated_answer({"answer": "WSL 설치 방법입니다."}) is not None


def test_reference_fallback_retains_safe_links_and_bounds_final_answer() -> None:
    from dataclasses import replace

    result = replace(
        _result(evidence={"title": "설치 안내", "url": "https://learn.microsoft.com/a"}),
        display_items=[],
    )
    fallback = _fallback_text(result)
    assert "자연어 답변을 생성하지 못했습니다" in fallback
    assert "설치 안내" in fallback
    assert "https://learn.microsoft.com/a" in fallback
    assert _with_references("가" * 1_500, result) is None
    oversized = replace(result, safe_evidence={
        "url": "https://learn.microsoft.com/a",
        "content": "한" * 10_000,
    })
    assert "https://" not in _fallback_text(oversized)


def test_reference_section_never_slices_a_url() -> None:
    from dataclasses import replace

    urls = ["https://example.org/" + ch * 370 for ch in "abc"]
    result = replace(_result(evidence=[{"url": url} for url in urls]), truncated=True)
    answer = _with_references("조회 결과입니다.", result)
    assert answer is not None and len(answer) <= 1_500
    found = [line.removeprefix("- ") for line in answer.splitlines() if "https://" in line]
    assert 0 < len(found) < len(urls)
    assert found == urls[:len(found)]


def test_cache_does_not_reuse_pre_reference_policy_answers() -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, MagicMock

    from app.services.agent_run_answer_composer import AgentRunAnswerComposer

    old = SimpleNamespace(
        content={"kind": "AGENT_RUN_GROUNDED_ANSWER_V1"},
        content_text="historical answer",
    )
    current = SimpleNamespace(
        content={"kind": "AGENT_RUN_GROUNDED_ANSWER_V2"},
        content_text="current answer",
    )
    query = MagicMock()
    query.scalars.return_value.all.return_value = [old]
    session = SimpleNamespace(execute=AsyncMock(return_value=query))
    composer = AgentRunAnswerComposer(session)
    execution_id = uuid.uuid4()
    assert asyncio.run(composer._cached(execution_id)) is None
    query.scalars.return_value.all.return_value = [old, current]
    assert asyncio.run(composer._cached(execution_id)) is current
