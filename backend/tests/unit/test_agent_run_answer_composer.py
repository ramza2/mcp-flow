"""Grounded Agent answer composition contracts (no live Model Provider)."""

from __future__ import annotations

import json
import uuid

from app.services.agent_run_answer_composer import (
    _answer_context,
    _answer_prompt_evidence,
    _answer_validation,
    _build_messages,
    _command_reference_catalog,
    _evidence_contains_wsl_exe,
    _fallback_text,
    _reference_section,
    _validate_composed_answer,
    _validate_model_answer,
    _validated_answer,
    _with_references,
)
from app.services.agent_run_chat_result import (
    CHAT_EVIDENCE_MAX_BYTES,
    AgentRunChatResult,
    ChatDisplayItem,
    _bounded_schema_evidence,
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
    full = _with_references("가" * 1_500, result)
    assert full is not None and 1_500 < len(full) <= 2_400
    assert "https://learn.microsoft.com/a" in full
    assert _with_references("가" * 1_501, result) is None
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
    assert answer is not None and len(answer) <= 2_400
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


def test_model_view_omits_urls_but_server_preserves_references() -> None:
    result = _result(evidence={"results": [
        {"title": "WSL 설치", "contentUrl": "https://learn.microsoft.com/a",
         "content": "Run wsl.exe to open WSL."},
        {"title": "설정", "url": "https://learn.microsoft.com/b", "snippet": "설정 안내"},
    ]})
    messages = _build_messages(question="설치법과 URL 알려줘", result=result)
    payload = json.loads(messages[1]["content"])
    assert payload["evidence"] == {"results": [
        {"title": "WSL 설치", "content": "Run wsl.exe to open WSL."},
        {"title": "설정", "snippet": "설정 안내"},
    ]}
    assert _evidence_contains_wsl_exe(payload["evidence"])
    assert not _evidence_contains_wsl_exe({"content": "https://wsl.exe/path"})
    body, reason = _answer_validation(
        {"answer": "명령: `wsl.exe` 를 실행합니다."},
        allow_wsl_exe=True,
    )
    assert reason is None and body is not None
    answer = _with_references(body, result)
    assert answer is not None
    assert "https://learn.microsoft.com/a" in answer
    assert "https://learn.microsoft.com/b" in answer


def test_wsl_exception_is_narrow_and_does_not_allow_model_links() -> None:
    token = "`wsl.exe`"
    assert _answer_validation({"answer": token})[1] == "MODEL_ANSWER_LINK_REJECTED"
    assert _answer_validation({"answer": token}, allow_wsl_exe=True)[1] is None
    for answer in (
        "wsl.exe",
        "https://" + token,
        token + "/path",
        "www." + token,
        "host." + token,
        "host．" + token,
        token + "／path",
        token + ".example.org",
        "[" + token + "](/fake)",
        token + " https://example.org",
        "`ｗｓｌ．ｅｘｅ`",
        "`setup.exe`",
    ):
        assert _answer_validation(
            {"answer": answer}, allow_wsl_exe=True,
        )[1] == "MODEL_ANSWER_LINK_REJECTED"


def test_validation_failure_codes_are_distinct_and_content_free() -> None:
    cases = (
        ({"answer": "text", "extra": "private"}, "MODEL_RESPONSE_SHAPE_INVALID"),
        ({"answer": " "}, "MODEL_ANSWER_EMPTY"),
        ({"answer": "가" * 1_501}, "MODEL_ANSWER_TOO_LONG"),
        ({"answer": "[REDACTED]"}, "MODEL_ANSWER_REDACTED"),
        ({"answer": "text\u200b"}, "MODEL_ANSWER_CONTROL_CHARACTER"),
        ({"answer": "https://example.org"}, "MODEL_ANSWER_LINK_REJECTED"),
    )
    for payload, code in cases:
        assert _answer_validation(payload) == (None, code)


def test_large_body_and_source_section_have_independent_limits() -> None:
    from dataclasses import replace

    urls = ["https://example.org/" + ch * 300 for ch in "abc"]
    result = replace(
        _result(evidence=[{"url": url} for url in urls]),
        truncated=True,
    )
    body = "한" * 1_500
    assert _validated_answer({"answer": body}) == body
    combined = _with_references(body, result)
    assert combined is not None and 1_500 < len(combined) <= 2_400
    assert combined.startswith(body + "\n\n")
    assert "일부 조회 근거" in combined
    assert urls[0] in combined and urls[1] in combined and urls[2] not in combined
    assert _with_references(body + "한", result) is None


def test_composer_fallback_reports_validation_reason_without_retry(monkeypatch, caplog) -> None:
    import asyncio
    import logging
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.services.agent_run_answer_composer import AgentRunAnswerComposer
    from app.services.agent_run_chat_result import AgentRunChatResultService

    result = _result(evidence={"title": "WSL 설치", "url": "https://learn.microsoft.com/a"})
    monkeypatch.setattr(AgentRunChatResultService, "get_for_owner", AsyncMock(
        return_value=result,
    ))
    profile = SimpleNamespace(
        provider="OPENAI_COMPATIBLE", model="test", base_url="https://llm.test/v1",
        credential_secret_id=None, request_timeout_ms=60_000,
    )
    monkeypatch.setattr(
        "app.services.agent_run_answer_composer.LLMProfileRepository.get",
        AsyncMock(return_value=profile),
    )
    request = SimpleNamespace(agent_version_id=uuid.uuid4(), raw_request_text="WSL 설치")
    version = SimpleNamespace(llm_profile_id=uuid.uuid4())
    session = SimpleNamespace(
        get=AsyncMock(side_effect=[request, version]), commit=AsyncMock(),
    )
    provider = SimpleNamespace(generate_json=AsyncMock(
        return_value={"answer": "https://example.org/PRIVATE_MODEL_VALUE"},
    ))
    composer = AgentRunAnswerComposer(session=session, model_provider=provider)
    monkeypatch.setattr(composer, "_cached", AsyncMock(return_value=None))
    with caplog.at_level(logging.INFO):
        response = asyncio.run(composer.compose_for_owner(
            agent_request_id=result.agent_request_id, requester_id=uuid.uuid4(),
        ))
    assert not response.generated and not response.from_cache
    assert response.fallback_reason == "MODEL_ANSWER_LINK_REJECTED"
    assert provider.generate_json.await_count == 1
    assert provider.generate_json.call_args.kwargs["parameters"]["max_tokens"] == 1_024
    assert "MODEL_ANSWER_LINK_REJECTED" in caplog.text
    assert "category=SCHEME_OR_AUTHORITY" in caplog.text
    assert "PRIVATE_MODEL_VALUE" not in caplog.text
    assert "PRIVATE_MODEL_VALUE" not in response.answer_text


def test_composer_persists_valid_body_with_server_sources(monkeypatch) -> None:
    import asyncio
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.services.agent_run_answer_composer import AgentRunAnswerComposer
    from app.services.agent_run_chat_result import AgentRunChatResultService
    from app.services.conversation import ConversationService

    result = replace(
        _result(evidence={"content": "Run wsl.exe", "url": "https://learn.microsoft.com/a"}),
        display_items=[],
    )
    monkeypatch.setattr(AgentRunChatResultService, "get_for_owner", AsyncMock(
        return_value=result,
    ))
    profile = SimpleNamespace(
        provider="OPENAI_COMPATIBLE", model="test", base_url="https://llm.test/v1",
        credential_secret_id=None, request_timeout_ms=60_000,
    )
    monkeypatch.setattr(
        "app.services.agent_run_answer_composer.LLMProfileRepository.get",
        AsyncMock(return_value=profile),
    )
    request = SimpleNamespace(
        agent_version_id=uuid.uuid4(), conversation_id=uuid.uuid4(),
        raw_request_text="WSL 설치",
    )
    version = SimpleNamespace(llm_profile_id=uuid.uuid4())
    session = SimpleNamespace(
        get=AsyncMock(side_effect=[request, version]), commit=AsyncMock(),
        execute=AsyncMock(),
    )
    provider = SimpleNamespace(generate_json=AsyncMock(
        return_value={"answer": "명령: `wsl.exe` 를 실행합니다."},
    ))
    append = AsyncMock()
    monkeypatch.setattr(ConversationService, "append_message", append)
    composer = AgentRunAnswerComposer(session=session, model_provider=provider)
    monkeypatch.setattr(composer, "_cached", AsyncMock(return_value=None))
    owner = uuid.uuid4()
    response = asyncio.run(composer.compose_for_owner(
        agent_request_id=result.agent_request_id, requester_id=owner,
    ))
    assert response.generated and not response.from_cache
    assert response.fallback_reason is None
    assert "https://learn.microsoft.com/a" in response.answer_text
    assert provider.generate_json.await_count == 1
    assert append.await_count == 1
    assert append.call_args.kwargs["owner_id"] == owner
    assert append.call_args.kwargs["execution_id"] == result.execution_id
    assert append.call_args.kwargs["content_text"] == response.answer_text


# REL-04C's actual model body was not retained. These fixtures cover distinct
# link-rejection mechanisms using synthetic documentation evidence.


def test_model_evidence_omits_embedded_links_without_expanding_budget() -> None:
    evidence = {
        "results": [{
            "title": "WSL 설치",
            "content": "Run wsl.exe --install and reboot. https://example.org/private "
            "Read www.example.org/a next. ＨＴＴＰＳ：／／example.org/full",
            "contentUrl": "https://learn.microsoft.com/a",
            "url": ["https://example.org/array"],
            "snippet": "Use https://wsl.exe/path for an unrelated URL.",
        }],
    }
    projected = _answer_prompt_evidence(evidence)
    encoded = json.dumps(projected, ensure_ascii=False)
    assert "wsl.exe --install and reboot." in encoded
    assert "Read" in encoded and "next." in encoded
    assert "example.org" not in encoded
    assert "https://" not in encoded
    assert "contentUrl" not in encoded and '"url"' not in encoded
    assert not _evidence_contains_wsl_exe(
        _answer_prompt_evidence({"content": "https://wsl.exe/path"})
    )
    assert _utf8_json_size_for_test(projected) <= _utf8_json_size_for_test(evidence)
    assert evidence["results"][0]["contentUrl"] == "https://learn.microsoft.com/a"


def _utf8_json_size_for_test(value) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def test_extended_inline_command_must_match_full_evidence() -> None:
    evidence = {"content": "In PowerShell, run wsl.exe --install -d Ubuntu. Restart."}
    answer = "관리자 PowerShell에서 \x60wsl.exe --install -d Ubuntu\x60를 실행합니다."
    assert _answer_validation(
        {"answer": answer}, model_evidence=evidence,
    ) == (answer, None)
    assert _answer_validation(
        {"answer": answer}, model_evidence={"content": "Run wsl.exe"},
    ) == (None, "MODEL_ANSWER_LINK_REJECTED")
    for invalid in (
        "https://\x60wsl.exe --install -d Ubuntu\x60",
        "\x60wsl.exe --install -d Ubuntu\x60/path",
        "\x60wsl.exe --install -d Ubuntu\x60.example.org",
        "\x60wsl.exe --install -d Ubuntu\x60／path",
        "[\x60wsl.exe --install -d Ubuntu\x60](/fake)",
        "\x60wsl.exe --install -d Debian\x60",
        "\x60wsl.exe --install -d ubuntu\x60",
        "\x60wsl.exe --install;evil\x60",
        "\x60wsl.exe https://example.org\x60",
        "\x60setup.exe --install\x60",
        "\x60ｗｓｌ．ｅｘｅ --install\x60",
        "\x60wſl.exe --install\x60",
    ):
        assert _answer_validation(
            {"answer": invalid}, model_evidence=evidence, allow_wsl_exe=True,
        ) == (None, "MODEL_ANSWER_LINK_REJECTED")


def test_only_exact_trailing_server_reference_rows_are_removed() -> None:
    result = _result(evidence=[
        {"title": "설치", "url": "https://learn.microsoft.com/a"},
        {"title": "설정", "url": "https://learn.microsoft.com/b"},
    ])
    section = _reference_section(result)
    body = "관리자 PowerShell에서 설치 명령을 실행합니다."
    answer = (
        body + "\n\n참고 문서:\n- https://learn.microsoft.com/a"
        "\n출처: https://learn.microsoft.com/b"
    )
    assert _answer_validation(
        {"answer": answer}, source_section=section,
    ) == (body, None)
    combined = _with_references(body, result)
    assert combined is not None
    assert combined.count("https://learn.microsoft.com/a") == 1
    assert combined.count("https://learn.microsoft.com/b") == 1
    assert _answer_validation(
        {"answer": "참고 문서:\n- https://learn.microsoft.com/a"},
        source_section=section,
    ) == (None, "MODEL_ANSWER_EMPTY")
    for rejected in (
        body + "\nhttps://learn.microsoft.com/a?secret=x",
        body + "\nhttps://learn.microsoft.com/a/other",
        body + "\nhttps://learn.microsoft.com/a.example.org",
        body + "\n[출처](https://learn.microsoft.com/a)",
        body + " https://learn.microsoft.com/a",
        body + "\nhttps://learn.microsoft.com/a\n추가 설명입니다.",
        "https://example.org/unknown\n" + body + "\nhttps://learn.microsoft.com/a",
        body + "\nhttps://learn.microsoft.com/a\nhttps://example.org/unknown",
    ):
        assert _answer_validation(
            {"answer": rejected}, source_section=section,
        ) == (None, "MODEL_ANSWER_LINK_REJECTED")
    assert _answer_validation(
        {"answer": body + "\nhttps://learn.microsoft.com/a"},
    ) == (None, "MODEL_ANSWER_LINK_REJECTED")


def test_source_echo_cannot_bypass_original_validation() -> None:
    section = _reference_section(_result(evidence={"url": "https://learn.microsoft.com/a"}))
    for answer, reason in (
        ("[REDACTED]\nhttps://learn.microsoft.com/a", "MODEL_ANSWER_REDACTED"),
        ("가" * 1_500 + "\nhttps://learn.microsoft.com/a", "MODEL_ANSWER_TOO_LONG"),
        ("본문\u200b\nhttps://learn.microsoft.com/a", "MODEL_ANSWER_CONTROL_CHARACTER"),
    ):
        assert _answer_validation(
            {"answer": answer}, source_section=section,
        ) == (None, reason)
    assert _answer_validation(
        {"answer": "본문\nhttps://learn.microsoft.com/a", "other": "private"},
        source_section=section,
    ) == (None, "MODEL_RESPONSE_SHAPE_INVALID")


def test_unrendered_reference_cannot_be_removed_from_body() -> None:
    urls = ["https://example.org/" + ch * 370 for ch in "abc"]
    result = _result(evidence=[{"url": url} for url in urls])
    section = _reference_section(result)
    assert urls[0] in section and urls[2] not in section
    assert _answer_validation(
        {"answer": "본문입니다.\n" + urls[2]}, source_section=section,
    ) == (None, "MODEL_ANSWER_LINK_REJECTED")


def test_rel04c_document_answer_persists_without_model_links(monkeypatch, caplog) -> None:
    import asyncio
    import logging
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.services.agent_run_answer_composer import AgentRunAnswerComposer
    from app.services.agent_run_chat_result import AgentRunChatResultService
    from app.services.conversation import ConversationService

    url = "https://learn.microsoft.com/a"
    result = replace(
        _result(evidence={"title": "WSL", "url": url,
                          "content": "Run wsl.exe --install. Restart. See " + url}),
        display_items=[],
    )
    monkeypatch.setattr(AgentRunChatResultService, "get_for_owner", AsyncMock(
        return_value=result,
    ))
    profile = SimpleNamespace(
        provider="OPENAI_COMPATIBLE", model="test", base_url="https://llm.test/v1",
        credential_secret_id=None, request_timeout_ms=60_000,
    )
    monkeypatch.setattr(
        "app.services.agent_run_answer_composer.LLMProfileRepository.get",
        AsyncMock(return_value=profile),
    )
    request = SimpleNamespace(
        agent_version_id=uuid.uuid4(), conversation_id=uuid.uuid4(),
        raw_request_text="WSL 설치 절차와 참고 주소를 알려줘.",
    )
    session = SimpleNamespace(
        get=AsyncMock(side_effect=[request, SimpleNamespace(llm_profile_id=uuid.uuid4())]),
        commit=AsyncMock(), execute=AsyncMock(),
    )
    body = "관리자 PowerShell에서 \x60wsl.exe --install\x60을 실행하고 재시작합니다."
    provider = SimpleNamespace(generate_json=AsyncMock(
        return_value={"answer": body + "\n참고 문서:\n- " + url},
    ))
    append = AsyncMock()
    monkeypatch.setattr(ConversationService, "append_message", append)
    composer = AgentRunAnswerComposer(session=session, model_provider=provider)
    monkeypatch.setattr(composer, "_cached", AsyncMock(return_value=None))
    with caplog.at_level(logging.INFO):
        response = asyncio.run(composer.compose_for_owner(
            agent_request_id=result.agent_request_id, requester_id=uuid.uuid4(),
        ))
    assert response.generated and not response.from_cache
    assert response.fallback_reason is None
    assert response.answer_text.startswith(body + "\n\n")
    assert response.answer_text.count(url) == 1
    assert provider.generate_json.await_count == 1
    assert append.await_count == 1
    assert append.call_args.kwargs["content_text"] == response.answer_text
    assert append.call_args.kwargs["content"]["answer_policy"] == "MCP-ANS-08D"
    model_payload = json.loads(provider.generate_json.call_args.kwargs["messages"][1]["content"])
    assert url not in json.dumps(model_payload)
    assert "source_echo_removed" in caplog.text
    assert url not in caplog.text


def test_rel05c_late_doc_excerpt_keeps_literal_commands_and_limits() -> None:
    from app.services.agent_run_answer_composer import _evidence_contains_command

    schema = {"type": "object", "properties": {"results": {
        "type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"},
            "content": {"type": "string"},
            "contentUrl": {"type": "string"},
            "password": {"type": "string"},
        }},
    }}}
    prefix = "한글 WSL 개발 환경 문서 " * 10 + "wsl.exe --list --verbose. "
    content = prefix + "한글 WSL 개발 환경 문서 " * 60 + "Run wsl --install. Restart."
    assert content.index("wsl --install") > 922
    data = {"results": [{
        "title": "WSL 설치", "content": content,
        "contentUrl": "https://learn.microsoft.com/a",
        "password": "PRIVATE_VALUE", "undeclared": "PRIVATE_VALUE",
    }]}
    ordinary, _ = _bounded_schema_evidence(data, schema)
    focused, truncated = _bounded_schema_evidence(
        data, schema, document_query="Windows 11의 WSL2 설치 방법을 알려줘",
    )
    assert not _evidence_contains_command(ordinary, "wsl --install")
    assert truncated
    excerpt = focused["results"][0]["content"]
    assert len(excerpt) <= 400
    head, tail = excerpt.split("\n…\n")
    assert content.startswith(head)
    assert tail in content
    assert len(json.dumps(focused, ensure_ascii=False).encode("utf-8")) <= 6144
    assert "PRIVATE_VALUE" not in str(focused)
    assert _evidence_contains_command(focused, "wsl --install")
    assert _evidence_contains_command(focused, "wsl.exe --list --verbose")
    assert focused["results"][0]["contentUrl"] == data["results"][0]["contentUrl"]


def test_document_excerpt_does_not_expand_redacted_or_unrelated_fields() -> None:
    schema = {"type": "object", "properties": {
        "content": {"type": "string"},
        "results": {"type": "array", "items": {"type": "object", "properties": {
            "content": {"type": "string"}, "description": {"type": "string"},
        }}},
    }}
    long_text = "ordinary introduction " * 50 + "wsl --install"
    value = {
        "content": long_text,
        "results": [{
            "content": long_text + " [REDACTED]",
            "description": long_text,
        }],
    }
    projected, _ = _bounded_schema_evidence(
        value, schema, document_query="WSL2 설치",
    )
    assert "content" not in projected["results"][0]
    assert "wsl --install" not in str(projected)
    assert "[REDACTED]" not in str(projected)


def test_source_count_is_rendered_count_not_raw_url_count() -> None:
    result = _result(evidence=[
        {"url": "https://example.org/" + ch * 370} for ch in "abc"
    ])
    data = json.loads(_build_messages(question="출처 알려줘", result=result)[1]["content"])
    assert data["server_reference_count"] == 2
    assert "https://" not in json.dumps(data)
    empty = _result(evidence={"description": "no source"})
    assert json.loads(_build_messages(
        question="출처 알려줘", result=empty,
    )[1]["content"])["server_reference_count"] == 0


def test_reference_absence_claim_rejected_only_with_rendered_sources() -> None:
    result = _result(evidence={"url": "https://learn.microsoft.com/a"})
    section = _reference_section(result)
    for body in (
        "설치 안내입니다. 참고 문서 주소는 제공된 자료에 없음",
        "참고 문서 주소가 제공되지 않았습니다.",
        "참고 출처는 없습니다.",
    ):
        assert _answer_validation(
            {"answer": body}, source_section=section,
        ) == (None, "MODEL_ANSWER_SOURCE_CONTRADICTION")
        assert _answer_validation({"answer": body}) == (body, None)
    body = "설치 명령이 근거에 없습니다."
    assert _answer_validation(
        {"answer": body}, source_section=section,
    ) == (body, None)


def test_source_absence_footer_repair_only_with_rendered_references(caplog) -> None:
    import logging

    result = _result(evidence={"url": "https://learn.microsoft.com/a"})
    section = _reference_section(result)
    body = "설치 명령이 근거에 없습니다. 실제 제공된 절차만 안내합니다."
    request_id = uuid.uuid4()
    footers = (
        "참고 출처는 없습니다.",
        "참고 문서 주소가 제공되지 않았습니다.",
        "참고 자료 링크는 제공된 근거에 없습니다.",
        "문서 URL은 확인할 수 없습니다.",
    )
    with caplog.at_level(logging.INFO):
        for footer in footers:
            original = body + "\n\n" + footer
            assert _answer_validation(
                {"answer": original}, source_section=section, request_id=request_id,
            ) == (body, None)
            # Genuine lack of links is not rewritten.
            assert _answer_validation({"answer": original}) == (original, None)
            assert _answer_validation(
                {"answer": footer}, source_section=section,
            ) == (None, "MODEL_ANSWER_SOURCE_CONTRADICTION")
            combined = _with_references(body, result)
            assert combined is not None and combined.count("https://learn.microsoft.com/a") == 1
            assert footer not in combined
            assert footer not in caplog.text
    assert caplog.text.count("source_absence_footer_removed") == len(footers)
    assert str(request_id) in caplog.text


def test_rel07c_footer_repair_persists_and_reuses_answer_without_retry(monkeypatch) -> None:
    import asyncio
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.services.agent_run_answer_composer import AgentRunAnswerComposer
    from app.services.agent_run_chat_result import AgentRunChatResultService
    from app.services.conversation import ConversationService

    url = "https://learn.microsoft.com/a"
    # Synthetic evidence/body: REL-07C retained the reason, not model content.
    result = replace(
        _result(evidence={"content": "Run wsl --install.", "url": url}),
        display_items=[], document_search=True,
    )
    monkeypatch.setattr(AgentRunChatResultService, "get_for_owner", AsyncMock(
        return_value=result,
    ))
    profile = SimpleNamespace(
        provider="OPENAI_COMPATIBLE", model="test", base_url="https://llm.test/v1",
        credential_secret_id=None, request_timeout_ms=60_000,
    )
    monkeypatch.setattr(
        "app.services.agent_run_answer_composer.LLMProfileRepository.get",
        AsyncMock(return_value=profile),
    )
    request = SimpleNamespace(
        agent_version_id=uuid.uuid4(), conversation_id=uuid.uuid4(),
        raw_request_text="설치 방법과 참고 주소를 알려줘",
    )
    session = SimpleNamespace(
        get=AsyncMock(side_effect=[request, SimpleNamespace(llm_profile_id=uuid.uuid4())]),
        commit=AsyncMock(), execute=AsyncMock(),
    )
    body = "관리자 PowerShell에서 실행합니다.\n`wsl --install`\n설치를 확인합니다."
    footer = "참고 문서 주소가 제공되지 않았습니다."
    provider = SimpleNamespace(generate_json=AsyncMock(
        return_value={
            "blocks": [
                {"type": "text", "text": "관리자 PowerShell에서 실행합니다."},
                {"type": "command_ref", "id": "cmd_01"},
                {"type": "text", "text": "설치를 확인합니다.\n\n" + footer},
            ],
        },
    ))
    append = AsyncMock()
    monkeypatch.setattr(ConversationService, "append_message", append)
    composer = AgentRunAnswerComposer(session=session, model_provider=provider)
    cached = AsyncMock(return_value=None)
    monkeypatch.setattr(composer, "_cached", cached)
    owner = uuid.uuid4()
    response = asyncio.run(composer.compose_for_owner(
        agent_request_id=result.agent_request_id, requester_id=owner,
    ))
    assert response.generated and not response.from_cache and response.fallback_reason is None
    assert response.answer_text.startswith(body + "\n\n")
    assert response.answer_text.count(url) == 1 and footer not in response.answer_text
    assert append.await_count == 1
    assert append.call_args.kwargs["content"]["answer_policy"] == "MCP-ANS-08D"
    assert append.call_args.kwargs["content_text"] == response.answer_text
    cached.return_value = SimpleNamespace(content_text=response.answer_text)
    replay = asyncio.run(composer.compose_for_owner(
        agent_request_id=result.agent_request_id, requester_id=owner,
    ))
    assert replay.generated and replay.from_cache and replay.answer_text == response.answer_text
    assert provider.generate_json.await_count == 1 and append.await_count == 1


def test_source_absence_footer_ambiguous_or_embedded_claims_fail_closed() -> None:
    section = _reference_section(_result(evidence={"url": "https://learn.microsoft.com/a"}))
    body = "설치 안내입니다."
    footer = "참고 문서 주소가 제공되지 않았습니다."
    for answer in (
        body + " " + footer,
        body + "\n" + footer,
        body + "\n\n" + footer + " 추가 설명입니다.",
        footer + "\n\n" + body,
        body + "\n\n" + footer + "\n\n참고 출처는 없습니다.",
        body + "\n\n특정 버전의 " + footer,
        body + "\n\n> " + footer,
        body + "\n\n- " + footer,
        body + '\n\n"' + footer + '"',
        "참고 문서:\n\n" + footer,
        "```\n" + body + "\n\n" + footer,
        "`" + body + "\n\n" + footer,
        body + "\n\n    " + footer,
        body + "\n\n참고 문서 주소가 제공되지 않았습니다만 확인이 필요합니다.",
    ):
        assert _answer_validation(
            {"answer": answer}, source_section=section,
        ) == (None, "MODEL_ANSWER_SOURCE_CONTRADICTION"), answer


def test_source_absence_footer_cannot_bypass_existing_answer_security() -> None:
    section = _reference_section(_result(evidence={"url": "https://learn.microsoft.com/a"}))
    footer = "\n\n참고 출처는 없습니다."
    for body, reason in (
        ("[REDACTED]", "MODEL_ANSWER_REDACTED"),
        ("가" * 1_500, "MODEL_ANSWER_TOO_LONG"),
        ("본문\u200b.", "MODEL_ANSWER_CONTROL_CHARACTER"),
        ("https://invented.example/a", "MODEL_ANSWER_LINK_REJECTED"),
        ("설치: `wsl --install -d Ubuntu`.", "MODEL_ANSWER_COMMAND_UNGROUNDED"),
    ):
        assert _answer_validation(
            {"answer": body + footer}, source_section=section,
            document_search=True, model_evidence={"content": "Run wsl --install."},
        ) == (None, reason)
    assert _answer_validation(
        {"answer": "설치 안내입니다." + footer, "other": "private"},
        source_section=section,
    ) == (None, "MODEL_RESPONSE_SHAPE_INVALID")
    body = "설치: `wsl --install`."
    assert _answer_validation(
        {"answer": body + footer}, source_section=section,
        document_search=True, model_evidence={"content": "Run wsl --install."},
    ) == (body, None)
    # The earlier exact source-echo repair still uses the same server-only URL.
    assert _answer_validation(
        {"answer": body + footer + "\nhttps://learn.microsoft.com/a"},
        source_section=section, document_search=True,
        model_evidence={"content": "Run wsl --install."},
    ) == (body, None)


def test_document_wsl_option_commands_require_literal_inline_evidence() -> None:
    evidence = {"content": "Run wsl --install. Use wsl.exe --list --verbose. "}
    body = "관리자 PowerShell에서 \x60wsl --install\x60을 실행하고 " \
        "\x60wsl.exe --list --verbose\x60로 확인합니다."
    assert _answer_validation(
        {"answer": body}, model_evidence=evidence, document_search=True,
    ) == (body, None)
    for invalid in (
        "버전 확인: \x60wsl --list --verbose\x60",
        "설치: \x60wsl --install -d Ubuntu\x60",
        "설치: wsl --install",
        "설치: \x60\x60wsl --install\x60\x60",
    ):
        assert _answer_validation(
            {"answer": invalid}, model_evidence=evidence, document_search=True,
        ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")
    assert _answer_validation(
        {"answer": "설치: \x60wsl --install\x60"},
        model_evidence={"content": "Run wsl --install --no-distribution."},
        document_search=True,
    ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")
    # Generic non-documentation flows retain the prior policy.
    assert _answer_validation({"answer": "설치: wsl --install"})[1] is None


def test_rel08d_multiple_distinct_late_commands_are_literal_model_evidence() -> None:
    from dataclasses import replace

    from app.services.agent_run_chat_result import _document_excerpt, _document_query_terms

    # Synthetic regression: R1 found the online-list command in stored
    # evidence, but not in the projection. The rejected model body was not retained.
    content = (
        "한글 WSL 개발 환경 문서 " * 10 + "wsl.exe --list --verbose. "
        + "WSL documentation background " * 40 + "Run `wsl --install`. "
        + "WSL documentation background " * 40 + "List available distributions: "
        + "`wsl --list --online`. "
        + "WSL documentation background " * 40 + "Repeat `wsl --install`."
    )
    question = "Windows 11의 WSL2 설치 방법을 알려줘"
    terms = _document_query_terms(question)
    excerpt = _document_excerpt(content, terms, budget=6144)
    assert excerpt is not None
    assert len(excerpt) <= 400
    assert excerpt.count("wsl --install") == 1
    cursor = 0
    for fragment in excerpt.split("\n…\n"):
        cursor = content.index(fragment, cursor) + len(fragment)
    assert "wsl --list --online" in excerpt
    assert "wsl.exe --list --verbose" in excerpt
    result = replace(_result(evidence={"content": excerpt}), document_search=True)
    messages = _build_messages(question=question, result=result)
    evidence = json.loads(messages[1]["content"])["evidence"]
    body = (
        "설치: `wsl --install`. 배포판 목록: `wsl --list --online`. "
        "확인: `wsl.exe --list --verbose`."
    )
    assert _answer_validation(
        {"answer": body}, document_search=True, model_evidence=evidence,
    ) == (body, None)
    for invalid in (
        "목록: `wsl --list --offline`.",
        "목록: `wsl --list`.",
        "설치: `wsl --install --no-distribution`.",
        "확인: `wsl --list --verbose`.",
    ):
        assert _answer_validation(
            {"answer": invalid}, document_search=True, model_evidence=evidence,
        ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")
    assert "server-provided command references" in messages[0]["content"]
    assert "omit the command" in messages[0]["content"]
    generic = _build_messages(question=question, result=replace(result, document_search=False))
    assert "server-provided command references" not in generic[0]["content"]


def test_document_excerpt_never_byte_clips_inline_command_or_url() -> None:
    from app.services.agent_run_chat_result import _EvidenceProjector, _utf8_json_size

    content = (
        "한글 설명 " * 35
        + "`wsl --install --no-distribution`. "
        + "https://learn.microsoft.com/" + "long-path-" * 50
        + " 배포판 목록 `wsl --list --online`."
    )
    terms = ("wsl", "install", "list")
    for budget in (20, 35, 45, 60, 100, 240, 400, 6144):
        projector = _EvidenceProjector(document_terms=terms)
        excerpt = projector.project(
            content, {"type": "string"}, budget=budget, document_content=True,
        )
        assert projector.truncated
        if excerpt is None:
            continue
        assert _utf8_json_size(excerpt) <= budget
        assert len(excerpt) <= 400
        assert "https://" not in excerpt
        if "wsl --install" in excerpt:
            assert "`wsl --install --no-distribution`." in excerpt
        if "wsl --list" in excerpt:
            assert "`wsl --list --online`." in excerpt
        for fragment in excerpt.split("\n…\n"):
            assert fragment in content


def test_document_excerpt_does_not_cut_option_sequence_at_prefix_boundary() -> None:
    from app.services.agent_run_chat_result import _document_excerpt

    content = "x " * 120 + "wsl --list --online. " + "background " * 100
    excerpt = _document_excerpt(content, ("wsl",), budget=6144)
    assert excerpt is not None
    assert "wsl --list --online." in excerpt
    assert _answer_validation(
        {"answer": "목록: `wsl --list`."}, document_search=True,
        model_evidence={"content": excerpt},
    ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")


def test_document_excerpt_distinguishes_argument_variants_and_protects_long_option_runs() -> None:
    from app.services.agent_run_chat_result import _document_excerpt

    filler = "document background " * 35
    content = filler + "Run `wsl -d Ubuntu`. " + filler + "Run `wsl -d Debian`."
    excerpt = _document_excerpt(content, ("wsl",), budget=6144)
    assert excerpt is not None
    assert "`wsl -d Ubuntu`" in excerpt and "`wsl -d Debian`" in excerpt
    command = "wsl" + "".join(f" --option{i}" for i in range(12))
    # A recognized long option sequence must not masquerade as a shorter
    # command because a projection boundary cuts through its options.
    long_content = "x " * 110 + command + ". " + filler
    for budget in (70, 180, 6144):
        excerpt = _document_excerpt(long_content, ("wsl",), budget=budget)
        assert excerpt is None or "wsl" not in excerpt or command in excerpt


def test_oversize_inline_literal_is_not_projected_as_partial_commands() -> None:
    from app.services.agent_run_chat_result import _document_excerpt

    content = (
        "WSL documentation. " * 16
        + "`" + "wsl --different " * 4000 + "`. "
        + "Run `wsl --install`."
    )
    excerpt = _document_excerpt(content, ("wsl", "install"), budget=6144)
    assert excerpt is not None
    assert "wsl --different" not in excerpt
    assert "`wsl --install`" in excerpt
    assert len(excerpt) <= 400


def test_rel09a_rank_six_command_reaches_model_without_allowing_guesses() -> None:
    from dataclasses import replace

    from app.services.agent_run_chat_result import _utf8_json_size

    # REL-09A-R2 shape: two duplicate rows, six anchors, three windows.
    filler = "documentation background " * 30
    commands = (
        "wsl --install", "wsl --install -d Alpha", "wsl --install -d Beta",
        "wsl --install -d Gamma", "wsl --install", "wsl --list --online",
    )
    content = filler + filler.join(f"Run `{cmd}`. " for cmd in commands)
    schema = {"type": "object", "properties": {"results": {
        "type": "array", "items": {
            "type": "object", "properties": {"content": {"type": "string"}},
        },
    }}}
    rows = [{"content": content, "secret": "wsl --private"} for _ in range(2)]
    question = "Windows 11의 WSL2 설치 방법"
    safe, truncated = _bounded_schema_evidence({"results": rows}, schema, document_query=question)
    assert truncated and _utf8_json_size(safe) <= CHAT_EVIDENCE_MAX_BYTES
    assert len(safe["results"]) == 2
    for row in safe["results"]:
        excerpt = row["content"]
        assert len(excerpt) <= 400
        assert excerpt.count("`wsl --install`") == 1
        assert "`wsl --list --online`" in excerpt
        assert "secret" not in row
        cursor = 0
        for fragment in excerpt.split("\n…\n"):
            cursor = content.index(fragment, cursor) + len(fragment)
    result = replace(_result(evidence=safe), truncated=True, document_search=True)
    model = json.loads(_build_messages(question=question, result=result)[1]["content"])["evidence"]
    body = "목록: `wsl --list --online`."
    assert _answer_validation(
        {"answer": body}, document_search=True, model_evidence=model,
    ) == (body, None)
    for cmd in ("wsl --list", "wsl --list --offline", "wsl --private"):
        assert _answer_validation(
            {"answer": f"목록: `{cmd}`."}, document_search=True, model_evidence=model,
        ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")


def test_document_excerpt_prefers_new_options_over_repeated_argument_variants() -> None:
    from app.services.agent_run_chat_result import _document_excerpt

    filler = "manual background " * 40
    content = "`client --fetch A`. " + filler + filler.join(
        f"Run `client --fetch {arg}`. " for arg in ("B", "C", "D")
    ) + filler + "`client --inspect`. " + filler + "`client --verify`."
    excerpt = _document_excerpt(content, ("client", "fetch"), budget=6144)
    assert excerpt is not None
    assert "`client --fetch A`" in excerpt and "`client --fetch B`" in excerpt
    assert "`client --inspect`" in excerpt and "`client --verify`" in excerpt
    assert "`client --fetch C`" not in excerpt
    assert excerpt == _document_excerpt(content, ("client", "fetch"), budget=6144)


def test_document_excerpt_prefers_unseen_secondary_option_and_skips_unfit_core() -> None:
    from app.services.agent_run_chat_result import _document_excerpt, _utf8_json_size

    filler = "manual background " * 40
    commands = (
        "client --fetch A", "client --fetch B", "client --fetch C",
        "client --fetch --remote", "client --inspect " + "x" * 300, "client --verify",
    )
    content = filler + filler.join(f"Run `{cmd}`. " for cmd in commands)
    excerpt = _document_excerpt(content, ("client", "fetch"), budget=360)
    assert excerpt is not None and _utf8_json_size(excerpt) <= 360
    assert "`client --fetch A`" in excerpt
    assert "`client --fetch --remote`" in excerpt and "`client --verify`" in excerpt
    assert "client --inspect" not in excerpt


def test_rank_before_limit_and_share_safe_reference_set() -> None:
    from dataclasses import replace

    rows = [
        {"title": "Atlas charts", "url": "https://docs.example.org/linux/chart"},
        {"title": "Atlas FAQ"},
        {"title": "Atlas logs", "url": "https://docs.example.org/linux/logs"},
        {"title": "Atlas plugins", "url": "https://docs.example.org/linux/plugins"},
        {"title": "Install Atlas", "url": "https://docs.example.org/linux/install"},
        {"title": "Atlas setup", "url": "https://docs.example.org/linux/setup"},
        {"title": "Atlas setup", "url": "https://docs.example.org/linux/setup"},
        {"title": "Atlas install", "url": "https://docs.example.org/linux/setup?key=secret"},
    ]
    question = "Linux Atlas 설치 방법"
    result = replace(_result(evidence={"results": rows}), document_search=True)
    messages = _build_messages(question=question, result=result)
    assert "https://" not in messages[1]["content"]
    assert json.loads(messages[1]["content"])["server_reference_count"] == 2
    section = _reference_section(result, question=question)
    assert section.splitlines()[1:] == [
        "- Install Atlas", "  https://docs.example.org/linux/install",
        "- Atlas setup", "  https://docs.example.org/linux/setup",
    ]
    assert _with_references("설치 절차", result, question=question) == "설치 절차\n\n" + section
    assert _fallback_text(replace(result, display_items=[]), question=question).endswith(section)
    ordinary = replace(result, document_search=False)
    assert _reference_section(ordinary, question=question) == _reference_section(result)
    assert _reference_section(result, question="없는검색어") == _reference_section(result)


def test_document_reference_notice_removed_only_after_validation() -> None:
    section = _reference_section(_result(evidence={"url": "https://docs.example.org/linux/a"}))
    body = "1. `atlas init` 실행. 2. 설정을 확인합니다."
    note = "정확한 URL은 서버에서 추가로 제공됩니다."
    footer = "참고 문서는 'Atlas setup', 'Atlas FAQ' 등이며, " + note

    def validate(text, sources=section):
        return _answer_validation(
            {"answer": text}, document_search=True, source_section=sources,
            model_evidence={"content": "atlas init"},
        )

    for suffix in (note, footer):
        assert validate(body + " " + suffix) == (body, None)
        assert validate(body + " " + suffix, "") == (body + " " + suffix, None)
    assert validate(note)[0] is None
    assert validate(body + " https://bad.example/ " + note)[0] is None
    assert validate(body + " [REDACTED] " + note)[0] is None
    assert validate("실행: `wsl --unknown`. " + note)[1] == "MODEL_ANSWER_COMMAND_UNGROUNDED"
    for text in ("인증 서버에서 토큰을 제공합니다.", note + " 다음 단계를 확인하세요."):
        assert validate(text) == (text, None)

# MCP-ANS-08A: REL-10D-R1 established that the three known literals were
# present, not which model output failed. These are synthetic regressions.


def test_document_command_examples_are_literal_generic_and_deduplicated() -> None:
    from dataclasses import replace

    content = (
        "Run client --inspect. Use `client --fetch Alpha`. "
        "Run `client --fetch Alpha`. Use `client --fetch Beta`. "
        "Use `tool --check --verbose`. No guesses."
    )
    result = replace(_result(evidence={"results": [
        {"content": content, "url": "https://docs.example.org/install"},
        {"content": content, "url": "https://docs.example.org/install"},
    ]}), document_search=True)
    payload = json.loads(_build_messages(question="client setup", result=result)[1]["content"])
    assert set(payload["command_examples"].values()) == {
        "client --inspect", "client --fetch Alpha", "client --fetch Beta", "tool --check --verbose",
    }
    assert len(payload["command_examples"]) == 4
    assert all(literal in content for literal in payload["command_examples"].values())
    assert "https://" not in json.dumps(payload)
    assert "command_examples" not in json.loads(
        _build_messages(question="client setup", result=replace(
            result, document_search=False,
        ))[1]["content"],
    )


def test_document_command_examples_preserve_three_known_literals() -> None:
    from dataclasses import replace

    content = (
        "Run wsl --install. Verify wsl.exe --list --verbose.\n…\n"
        "Use `wsl --list --online`."
    )
    result = replace(_result(evidence={"results": [{
        "title": "Install WSL", "content": content, "url": "https://docs.example.org/wsl/install",
    }]}), document_search=True)
    payload = json.loads(_build_messages(question="WSL 설치", result=result)[1]["content"])
    assert set(payload["command_examples"].values()) == {
        "wsl --install", "wsl.exe --list --verbose", "wsl --list --online",
    }
    answer = "\n".join(f"{i}. `{cmd}` 실행." for i, cmd in enumerate(
        payload["command_examples"].values(), 1,
    ))
    assert _answer_validation(
        {"answer": answer}, model_evidence=payload["evidence"],
        document_search=True, allow_wsl_exe=True,
    ) == (answer, None)


def test_document_command_examples_do_not_synthesize_partial_or_link_literals() -> None:
    from dataclasses import replace

    rows = [
        {"content": "Run `client --fetch https://example.org/private`."},
        {"content": "Run `client --fetch … --remote`."},
        {"content": "client --fetch\n…\n--remote"},
        {"content": "Use ``client --wrong`."},
        {"content": "Run `client --too-long " + "A" * 180 + "`."},
        {"content": "Run `unknown.exe --flag`."},
        {"content": "Run `client --fetch A; other`."},
        {"content": "Run `client --fetch` [REDACTED]."},
        {"content": "Run client --fetch a possible value."},
        {"content": "Run `client --verify`."},
    ]
    result = replace(_result(evidence={"results": rows}), document_search=True)
    payload = json.loads(_build_messages(question="client", result=result)[1]["content"])
    assert list(payload["command_examples"].values()) == ["client --verify"]
    assert "https://" not in json.dumps(payload)


def test_document_command_examples_respect_combined_budget_without_evidence_eviction() -> None:
    from dataclasses import replace

    from app.services.agent_run_chat_result import _utf8_json_size

    content = " ".join(f"`client --verify{i}`." for i in range(16))
    max_padding = CHAT_EVIDENCE_MAX_BYTES - _utf8_json_size({
        "content": content, "description": "",
    })
    for padding in (0, max_padding - 100, max_padding):
        evidence = {"content": content, "description": "x" * padding}
        result = replace(_result(evidence=evidence), document_search=True)
        payload = json.loads(_build_messages(question="client", result=result)[1]["content"])
        assert payload["evidence"] == evidence
        examples = payload.get("command_examples", {})
        assert len(examples) <= 12
        if examples:
            assert _utf8_json_size({
                "evidence": payload["evidence"], "command_examples": examples,
            }) <= CHAT_EVIDENCE_MAX_BYTES
        if padding == 0:
            assert len(examples) == 12
        if padding == max_padding:
            assert not examples


def test_document_prompt_and_reference_selection_share_ranked_rows() -> None:
    from dataclasses import replace

    rows = [
        {"title": "Atlas charts", "url": "https://docs.example.org/atlas/charts",
         "content": "`client --chart`."},
        {"title": "Install Atlas", "url": "https://docs.example.org/atlas/install",
         "content": "`client --install`."},
        {"title": "Atlas setup", "url": "https://docs.example.org/atlas/setup",
         "content": "`client --setup`."},
        {"title": "Atlas setup", "url": "https://docs.example.org/atlas/setup",
         "content": "`client --verify`."},
        {"title": "Unlinked", "content": "`client --guess`."},
    ]
    original = {"results": rows, "content": "`client --unrelated`."}
    result = replace(_result(evidence=original), document_search=True,
                     result_details=[{"title": row["title"]} for row in rows])
    question = "Atlas 설치"
    payload = json.loads(_build_messages(question=question, result=result)[1]["content"])
    assert payload["server_reference_count"] == 2
    assert payload["evidence_truncated"] is True
    assert [row["title"] for row in payload["evidence"]["results"]] == [
        "Install Atlas", "Atlas setup", "Atlas setup",
    ]
    assert list(payload["command_examples"].values()) == [
        "client --install", "client --setup", "client --verify",
    ]
    section = _reference_section(result, question=question)
    assert "charts" not in section
    assert "https://docs.example.org/atlas/install" in section
    assert "https://docs.example.org/atlas/setup" in section
    assert result.safe_evidence is original and len(original["results"]) == 5
    assert len(result.result_details) == 5


def test_document_prompt_excludes_sources_beyond_actual_render_budget() -> None:
    from dataclasses import replace

    rows = [
        {"url": "https://docs.example.org/" + ch * 370, "content": f"`client --{ch}`."}
        for ch in "abcd"
    ]
    result = replace(_result(evidence={"results": rows}), document_search=True)
    payload = json.loads(_build_messages(question="client", result=result)[1]["content"])
    assert payload["server_reference_count"] == 2
    assert list(payload["command_examples"].values()) == ["client --a", "client --b"]
    assert len(payload["evidence"]["results"]) == 2


def test_no_renderable_reference_retains_source_less_evidence() -> None:
    from dataclasses import replace

    evidence = {"results": [
        {"title": "manual", "content": "`client --verify`."},
    ]}
    result = replace(_result(evidence=evidence), document_search=True)
    payload = json.loads(_build_messages(question="client", result=result)[1]["content"])
    assert payload["evidence"] == evidence
    assert payload["server_reference_count"] == 0
    assert list(payload["command_examples"].values()) == ["client --verify"]


def test_command_gate_diagnostics_distinguish_format_literal_and_boundary(caplog) -> None:
    import logging

    evidence = {"content": "wsl --install. wsl --list --online. "}
    body = (
        "`wsl --install`. wsl --install. `wsl --PRIVATE_MODEL_VALUE`. `wsl --list`."
    )
    with caplog.at_level(logging.INFO):
        assert _answer_validation(
            {"answer": body}, model_evidence=evidence, document_search=True,
            request_id=uuid.uuid4(),
        ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")
    assert "code_format_or_boundary=1" in caplog.text
    assert "literal_not_in_evidence=1" in caplog.text
    assert "option_sequence_boundary=1" in caplog.text
    assert "PRIVATE_MODEL_VALUE" not in caplog.text
    assert "wsl --" not in caplog.text


def test_document_composer_rejects_command_from_unselected_row_without_retry(
    monkeypatch, caplog,
) -> None:
    import asyncio
    import logging
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.services.agent_run_answer_composer import AgentRunAnswerComposer
    from app.services.agent_run_chat_result import AgentRunChatResultService

    url = "https://docs.example.org/wsl/install"
    result = replace(_result(evidence={"results": [
        {"title": "Install WSL", "url": url, "content": "Run wsl --install."},
        {"title": "WSL charts", "url": "https://docs.example.org/wsl/charts",
         "content": "Run wsl --PRIVATE_MODEL_VALUE."},
    ]}), document_search=True, display_items=[])
    monkeypatch.setattr(
        AgentRunChatResultService, "get_for_owner", AsyncMock(return_value=result),
    )
    profile = SimpleNamespace(
        provider="OPENAI_COMPATIBLE", model="test", base_url="https://llm.test/v1",
        credential_secret_id=None, request_timeout_ms=60_000,
    )
    monkeypatch.setattr(
        "app.services.agent_run_answer_composer.LLMProfileRepository.get",
        AsyncMock(return_value=profile),
    )
    request = SimpleNamespace(agent_version_id=uuid.uuid4(), raw_request_text="WSL 설치")
    session = SimpleNamespace(
        get=AsyncMock(side_effect=[request, SimpleNamespace(llm_profile_id=uuid.uuid4())]),
        commit=AsyncMock(),
    )
    provider = SimpleNamespace(generate_json=AsyncMock(
        return_value={"blocks": [{"type": "text", "text": "실행: `wsl --PRIVATE_MODEL_VALUE`."}]},
    ))
    composer = AgentRunAnswerComposer(session=session, model_provider=provider)
    monkeypatch.setattr(composer, "_cached", AsyncMock(return_value=None))
    with caplog.at_level(logging.INFO):
        response = asyncio.run(composer.compose_for_owner(
            agent_request_id=result.agent_request_id, requester_id=uuid.uuid4(),
        ))
    assert not response.generated and not response.from_cache
    assert response.fallback_reason == "MODEL_ANSWER_COMMAND_UNGROUNDED"
    assert url in response.answer_text and "charts" not in response.answer_text
    assert provider.generate_json.await_count == 1
    payload = json.loads(provider.generate_json.call_args.kwargs["messages"][1]["content"])
    assert list(payload["command_examples"].values()) == ["wsl --install"]
    assert "PRIVATE_MODEL_VALUE" not in str(payload)
    assert "category=CODE_CONTEXT" in caplog.text
    assert "PRIVATE_MODEL_VALUE" not in caplog.text + response.answer_text


def test_command_gate_reports_oversized_literal_without_raw_text(caplog) -> None:
    import logging

    literal = "wsl --" + "x" * 160
    with caplog.at_level(logging.INFO):
        assert _answer_validation(
            {"answer": f"`{literal}`."}, model_evidence={"content": literal},
            document_search=True, request_id=uuid.uuid4(),
        ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")
    assert "literal_shape_or_size=1" in caplog.text
    assert literal not in caplog.text


def test_document_composer_uses_same_selected_evidence_on_success_and_cache(
    monkeypatch,
) -> None:
    import asyncio
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.services.agent_run_answer_composer import AgentRunAnswerComposer
    from app.services.agent_run_chat_result import AgentRunChatResultService
    from app.services.conversation import ConversationService

    url = "https://docs.example.org/wsl/install"
    result = replace(_result(evidence={"results": [
        {"title": "Install WSL", "url": url, "content": "Run wsl --install."},
        {"title": "WSL charts", "url": "https://docs.example.org/wsl/charts",
         "content": "Run wsl --chart."},
    ]}), document_search=True, display_items=[])
    monkeypatch.setattr(
        AgentRunChatResultService, "get_for_owner", AsyncMock(return_value=result),
    )
    profile = SimpleNamespace(
        provider="OPENAI_COMPATIBLE", model="test", base_url="https://llm.test/v1",
        credential_secret_id=None, request_timeout_ms=60_000,
    )
    monkeypatch.setattr(
        "app.services.agent_run_answer_composer.LLMProfileRepository.get",
        AsyncMock(return_value=profile),
    )
    request = SimpleNamespace(
        agent_version_id=uuid.uuid4(), raw_request_text="WSL 설치",
        conversation_id=uuid.uuid4(),
    )
    session = SimpleNamespace(
        get=AsyncMock(side_effect=[request, SimpleNamespace(llm_profile_id=uuid.uuid4())]),
        commit=AsyncMock(), execute=AsyncMock(),
    )
    body = "1. 설치합니다.\n`wsl --install`"
    provider = SimpleNamespace(generate_json=AsyncMock(
        return_value={"blocks": [
            {"type": "text", "text": "1. 설치합니다."},
            {"type": "command_ref", "id": "cmd_01"},
        ]},
    ))
    composer = AgentRunAnswerComposer(session=session, model_provider=provider)
    cached = AsyncMock(return_value=None)
    monkeypatch.setattr(composer, "_cached", cached)
    append = AsyncMock()
    monkeypatch.setattr(ConversationService, "append_message", append)
    owner = uuid.uuid4()
    response = asyncio.run(composer.compose_for_owner(
        agent_request_id=result.agent_request_id, requester_id=owner,
    ))
    assert response.generated and not response.from_cache
    assert body in response.answer_text and url in response.answer_text
    assert "charts" not in response.answer_text
    payload = json.loads(provider.generate_json.call_args.kwargs["messages"][1]["content"])
    assert list(payload["command_examples"].values()) == ["wsl --install"]
    assert "charts" not in str(payload)
    assert append.call_args.kwargs["content"]["answer_policy"] == "MCP-ANS-08D"
    cached.return_value = SimpleNamespace(content_text=response.answer_text)
    replay = asyncio.run(composer.compose_for_owner(
        agent_request_id=result.agent_request_id, requester_id=owner,
    ))
    assert replay.generated and replay.from_cache and replay.answer_text == response.answer_text
    assert provider.generate_json.await_count == 1 and append.await_count == 1


# MCP-ANS-08B: synthetic representations of REL-11A-R1's two independent
# losses; the real persisted document is deliberately not committed.


def test_related_unlinked_excerpt_retains_novel_command_without_attributing_url() -> None:
    from dataclasses import replace

    url = "https://docs.example.org/atlas/install"
    title = "Install Atlas on Linux"
    linked = {"title": title, "url": url, "content": "Enter the client --install command."}
    unlinked = {"title": title, "content": "```shell\nclient --inspect --verbose\n```"}
    rows = [
        linked, linked.copy(),
        {"title": "Atlas charts", "url": "https://docs.example.org/atlas/charts",
         "content": "`client --chart`."},
        {"title": "Atlas charts", "content": "`client --other`."},
        unlinked, unlinked.copy(),
        {"title": title, "url": "https://docs.example.org/other?key=secret",
         "content": "`client --invalid`."},
    ]
    original = {"results": rows, "content": "`client --hidden`."}
    question = "Atlas Linux 설치"
    result = replace(_result(evidence=original), document_search=True, display_items=[])
    context = _answer_context(question, result)
    payload = json.loads(_build_messages(
        question=question, result=result, context=context,
    )[1]["content"])
    assert payload["server_reference_count"] == 1
    assert payload["unlinked_document_rows"] == [2]
    assert payload["evidence"]["results"] == [
        {"title": title, "content": linked["content"]}, unlinked,
    ]
    assert list(payload["command_examples"].values()) == [
        "client --install", "client --inspect --verbose",
    ]
    assert "문서 주소가 확인되지 않았으며" in context.source_section
    assert context.source_section.count(url) == 1 and "charts" not in context.source_section
    assert "https://" not in json.dumps(payload)
    assert "secret" not in json.dumps(payload)
    assert _fallback_text(result, source_section=context.source_section).endswith(
        context.source_section,
    )
    assert result.safe_evidence is original and len(original["results"]) == 7
    assert payload["evidence_truncated"] is True


def test_unlinked_same_title_is_not_enough_without_query_relevance_or_novel_command() -> None:
    from dataclasses import replace

    linked = {"title": "Atlas setup", "url": "https://docs.example.org/atlas/setup",
              "content": "`client --setup`."}
    rows = [
        linked, {"title": "Atlas setup", "content": "`client --setup`."},
        {"title": "Atlas setup", "content": "`client --verify`."},
        {"title": "Atlas setup", "url": "https://another.example.org/atlas/setup",
         "content": "`client --different`."},
    ]
    result = replace(_result(evidence={"results": rows}), document_search=True)
    for question in ("Atlas", "Atlas 설치"):
        context = _answer_context(question, result)
        assert not context.unlinked_document_rows
        assert "client --verify" not in context.command_examples
    # One related URL, but the duplicate carries no additional useful literal.
    duplicate = replace(result, safe_evidence={"results": rows[:2]})
    context = _answer_context("Atlas 설치", duplicate)
    assert not context.unlinked_document_rows
    assert context.command_examples == ["client --setup"]


def test_unlinked_excludes_valid_but_unrendered_url_and_nested_link_field() -> None:
    from dataclasses import replace

    title = "Atlas setup"
    linked = {"title": title, "url": "https://docs.example.org/atlas/setup",
              "content": "`client --setup`."}
    rows = [
        linked,
        {"title": title, "metadata": {"href": "bad"}, "content": "`client --nested`."},
        {"title": title, "content": "`client --verify`.", "description": "UNRELATED_METADATA"},
        {"title": "Atlas charts", "url": "https://docs.example.org/atlas/charts",
         "content": "`client --chart`."},
    ]
    result = replace(_result(evidence={"results": rows}), document_search=True)
    context = _answer_context("Atlas 설치", result)
    assert context.unlinked_document_rows == (2,)
    assert context.command_examples == ["client --setup", "client --verify"]
    assert "UNRELATED_METADATA" not in str(context.model_evidence)
    assert "client --nested" not in str(context.model_evidence)
    assert "client --chart" not in str(context.model_evidence)


def test_unlinked_never_evicts_existing_evidence_or_exceeds_limit_and_budget() -> None:
    from dataclasses import replace

    from app.services.agent_run_answer_composer import _answer_context
    from app.services.agent_run_chat_result import _utf8_json_size

    title = "Atlas setup"
    linked = {"title": title, "url": "https://docs.example.org/atlas/setup",
              "content": "`client --setup`."}
    extras = [{"title": title, "content": f"`client --check{i}`."} for i in range(4)]
    result = replace(_result(evidence={"results": [linked, *extras]}), document_search=True)
    context = _answer_context("Atlas 설치", result)
    assert context.unlinked_document_rows == (2, 3)
    assert context.command_examples == ["client --setup", "client --check0", "client --check1"]
    assert _utf8_json_size({
        "evidence": context.model_evidence, "command_examples": _command_reference_catalog(
            context.command_examples,
        ),
        "unlinked_document_rows": context.unlinked_document_rows,
    }) <= CHAT_EVIDENCE_MAX_BYTES
    # Extra source notice would not fit. Do not displace any rendered source.
    long_rows = [
        {**linked, "url": "https://docs.example.org/atlas/setup/" + "a" * 340},
        {"title": "Install Atlas", "url": "https://docs.example.org/atlas/install/" + "b" * 340,
         "content": "`client --install`."},
    ]
    tight = replace(result, safe_evidence={"results": [*long_rows, *extras]})
    tight_context = _answer_context("Atlas 설치", tight)
    assert not tight_context.unlinked_document_rows
    assert tight_context.command_examples == ["client --setup", "client --install"]
    assert len(tight_context.source_section) > 780


def test_literal_extractor_handles_explicit_prose_and_complete_markdown_spans() -> None:
    from app.services.agent_run_answer_composer import _literal_option_examples

    text = (
        "Enter the client --install command, then continue. "
        "Use this tool --inspect --verbose invocation. "
        "Use `` client --check A ``.\n"
        "```shell\nclient --list --all\nclient --verify\n```\n"
        "Finally `client --done`."
    )
    assert _literal_option_examples(text) == [
        "client --install", "tool --inspect --verbose", "client --check A",
        "client --list --all", "client --verify", "client --done",
    ]


def test_literal_extractor_rejects_ambiguous_boundaries_and_partial_code_blocks() -> None:
    from app.services.agent_run_answer_composer import _literal_option_examples

    for text in (
        "Run client --fetch a possible argument.",
        "Run client --fetch command.",
        "Enter the client --fetch command --remote.",
        "Use ``client --fetch`.",
        "```shell\nclient --fetch\n",  # unclosed fence
        "```shell\nclient --fetch\n…\n```",  # separated fence fragments
        "```shell\nclient --fetch \\\nclient --remote\n```",
        "```shell\nclient --fetch; client --remote\n```",
        "`client --fetch https://example.org/value`",
        "client --fetch\n…\n--remote",
        "```shell\nclient --fetch\n[REDACTED]\n```",
    ):
        assert _literal_option_examples(text) == [], repr(text)


def test_rel11a_three_literal_regression_and_existing_output_controls() -> None:
    from dataclasses import replace

    title = "Install WSL on Windows"
    url = "https://docs.example.org/windows/wsl/install"
    rows = [
        {"title": title, "url": url,
         "content": "Enter the wsl --install command, then continue. `wsl --list --online`."},
        {"title": title, "content": "```powershell\nwsl.exe --list --verbose\n```"},
        {"title": "WSL charts", "url": "https://docs.example.org/windows/wsl/charts",
         "content": "`wsl --unsupported`."},
    ]
    result = replace(_result(evidence={"results": rows}), document_search=True)
    context = _answer_context("Windows WSL 설치", result)
    assert context.command_examples == [
        "wsl --install", "wsl --list --online", "wsl.exe --list --verbose",
    ]
    assert context.unlinked_document_rows == (2,)
    assert "charts" not in context.source_section
    body = "\n".join(f"{i}. `{cmd}` 실행." for i, cmd in enumerate(
        context.command_examples, 1,
    ))
    def validate(text):
        return _answer_validation(
            {"answer": text}, model_evidence=context.model_evidence,
            document_search=True, allow_wsl_exe=True, source_section=context.source_section,
        )
    assert validate(body) == (body, None)
    assert _with_references(body, result, source_section=context.source_section) == (
        body + "\n\n" + context.source_section
    )
    for bad in (
        "명령: wsl --install.", "명령: ``wsl --install``.",
        "명령: `wsl --install --unsupported`.",
        "명령: `wsl --unsupported`.",
        "명령: `wsl.exe --list`.",
        "https://invalid.example/", "참고 출처: https://invalid.example/",
        "참고 출처는 없습니다.", "[REDACTED]",
    ):
        assert validate(bad)[0] is None, bad


def test_unlinked_candidate_requires_literal_in_original_and_projected_field() -> None:
    from dataclasses import replace

    title = "Atlas setup"
    rows = [
        {"title": title, "url": "https://docs.example.org/atlas/setup",
         "content": "`client --setup`."},
        {"title": title, "content": "`client --fetch https://example.org/private`."},
        {"title": title, "content": "`unknown.exe --inspect`."},
        {"title": title, "content": "client --check\n…\n--remote"},
    ]
    result = replace(_result(evidence={"results": rows}), document_search=True)
    context = _answer_context("Atlas 설치", result)
    assert context.command_examples == ["client --setup"]
    assert not context.unlinked_document_rows


def test_projection_to_mixed_document_context_preserves_exact_safe_literals() -> None:
    from dataclasses import replace

    title = "Install WSL on Windows"
    rows = [
        {"title": title, "url": "https://docs.example.org/windows/wsl/install",
         "content": "Enter the wsl --install command, then use `wsl --list --online`."},
        {"title": title, "content": "To check, use `` wsl.exe --list --verbose ``.",
         "api_key": "NOT_FOR_MODEL"},
        {"title": "WSL charts", "url": "https://docs.example.org/windows/wsl/charts",
         "content": "`wsl --other`."},
    ]
    schema = {"type": "object", "properties": {"results": {
        "type": "array", "items": {"type": "object", "properties": {
            "title": {"type": "string"}, "url": {"type": "string"},
            "content": {"type": "string"}, "api_key": {"type": "string"},
        }},
    }}}
    question = "Windows WSL 설치"
    evidence, truncated = _bounded_schema_evidence(
        {"results": rows}, schema, document_query=question,
    )
    assert "NOT_FOR_MODEL" not in str(evidence)
    result = replace(_result(evidence=evidence), document_search=True, truncated=truncated)
    context = _answer_context(question, result)
    assert context.command_examples == [
        "wsl --install", "wsl --list --online", "wsl.exe --list --verbose",
    ]
    assert context.unlinked_document_rows == (2,)
    assert "charts" not in context.source_section
    assert "NOT_FOR_MODEL" not in str(context.model_evidence)
    assert "https://" not in str(context.model_evidence)


def test_mixed_document_compose_uses_disclosed_context_once_and_reuses_cache(monkeypatch) -> None:
    import asyncio
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.services.agent_run_answer_composer import AgentRunAnswerComposer
    from app.services.agent_run_chat_result import AgentRunChatResultService
    from app.services.conversation import ConversationService

    title = "Install WSL on Windows"
    url = "https://docs.example.org/windows/wsl/install"
    result = replace(_result(evidence={"results": [
        {"title": title, "url": url, "content": "Enter the wsl --install command."},
        {"title": title, "content": "```shell\nwsl.exe --list --verbose\n```"},
    ]}), document_search=True, display_items=[])
    monkeypatch.setattr(AgentRunChatResultService, "get_for_owner", AsyncMock(return_value=result))
    profile = SimpleNamespace(
        provider="OPENAI_COMPATIBLE", model="test", base_url="https://llm.test/v1",
        credential_secret_id=None, request_timeout_ms=60_000,
    )
    monkeypatch.setattr(
        "app.services.agent_run_answer_composer.LLMProfileRepository.get",
        AsyncMock(return_value=profile),
    )
    request = SimpleNamespace(
        agent_version_id=uuid.uuid4(), raw_request_text="Windows WSL 설치",
        conversation_id=uuid.uuid4(),
    )
    session = SimpleNamespace(
        get=AsyncMock(side_effect=[request, SimpleNamespace(llm_profile_id=uuid.uuid4())]),
        commit=AsyncMock(), execute=AsyncMock(),
    )
    body = "1. 설치합니다.\n`wsl --install`\n2. 확인합니다.\n`wsl.exe --list --verbose`"
    provider = SimpleNamespace(generate_json=AsyncMock(
        return_value={"blocks": [
            {"type": "text", "text": "1. 설치합니다."},
            {"type": "command_ref", "id": "cmd_01"},
            {"type": "text", "text": "2. 확인합니다."},
            {"type": "command_ref", "id": "cmd_02"},
        ]},
    ))
    composer = AgentRunAnswerComposer(session=session, model_provider=provider)
    cached = AsyncMock(return_value=None)
    monkeypatch.setattr(composer, "_cached", cached)
    append = AsyncMock()
    monkeypatch.setattr(ConversationService, "append_message", append)
    owner = uuid.uuid4()
    response = asyncio.run(composer.compose_for_owner(
        agent_request_id=result.agent_request_id, requester_id=owner,
    ))
    assert response.generated and not response.from_cache
    assert response.answer_text.startswith(body)
    assert response.answer_text.count(url) == 1
    assert "표시된 참고 출처에 귀속하지 않습니다" in response.answer_text
    payload = json.loads(provider.generate_json.call_args.kwargs["messages"][1]["content"])
    assert payload["unlinked_document_rows"] == [2]
    assert list(payload["command_examples"].values()) == [
        "wsl --install", "wsl.exe --list --verbose",
    ]
    assert append.call_args.kwargs["content"]["answer_policy"] == "MCP-ANS-08D"
    assert append.call_args.kwargs["content_text"] == response.answer_text
    cached.return_value = SimpleNamespace(content_text=response.answer_text)
    replay = asyncio.run(composer.compose_for_owner(
        agent_request_id=result.agent_request_id, requester_id=owner,
    ))
    assert replay.from_cache and replay.answer_text == response.answer_text
    assert provider.generate_json.await_count == 1 and append.await_count == 1


# MCP-ANS-08C: synthetic regressions for the observed REL-11D-R1 failures.
# The rejected provider output was not retained; no raw model replay is claimed.
def _reference_fixture():
    from dataclasses import replace

    title = "Install WSL on Windows"
    linked = {"title": title, "url": "https://docs.example.org/wsl/install",
              "content": "Run wsl --install. Use `wsl --list --online`."}
    unlinked = {"title": title, "content": "```shell\nwsl.exe --list --verbose\n```"}
    excluded = {"title": "CUDA graphics", "url": "https://docs.example.org/cuda",
                "content": "`client --unrelated`."}
    result = replace(_result(evidence={"results": [linked, unlinked, excluded]}),
                     document_search=True)
    question = "Windows WSL 설치"
    return result, question, _answer_context(question, result)


def test_reference_catalog_renders_three_grounded_commands_deterministically() -> None:
    result, question, context = _reference_fixture()
    payload = json.loads(_build_messages(question=question, result=result,
                                        context=context)[1]["content"])
    catalog = payload["command_examples"]
    assert catalog == {
        "cmd_01": "wsl --install",
        "cmd_02": "wsl --list --online",
        "cmd_03": "wsl.exe --list --verbose",
    }
    assert payload["unlinked_document_rows"] == [2]
    assert payload["server_reference_count"] == 1
    assert "CUDA" not in json.dumps(payload)
    assert "cuda" not in context.source_section
    assert "표시된 참고 출처에 귀속하지 않습니다" in context.source_section
    raw = "1. 설치합니다.\n[[cmd_01]]\n2. 확인합니다.\n[[cmd_03]]\n3. 목록을 봅니다.\n[[cmd_02]]"
    expected = (
        "1. 설치합니다.\n`wsl --install`\n2. 확인합니다.\n"
        "`wsl.exe --list --verbose`\n3. 목록을 봅니다.\n`wsl --list --online`"
    )
    for _ in range(2):
        assert _validate_composed_answer(
            {"answer": raw}, context=context, document_search=True,
        ) == (expected, None)
    assert _with_references(expected, result, source_section=context.source_section).count(
        "https://docs.example.org/wsl/install",
    ) == 1
    assert result.safe_evidence["results"][-1]["title"] == "CUDA graphics"


def test_reference_catalog_generic_exact_case_order_and_arguments() -> None:
    from dataclasses import replace

    result = replace(_result(evidence={"content": (
        "Use `Tool --Fetch Alpha --verbose`. Use `tool --fetch Beta`. "
        "Again `Tool --Fetch Alpha --verbose`."
    )}), document_search=True)
    context = _answer_context("fetch", result)
    assert _command_reference_catalog(context.command_examples) == {
        "cmd_01": "Tool --Fetch Alpha --verbose", "cmd_02": "tool --fetch Beta",
    }
    assert _validate_composed_answer(
        {"answer": "먼저 확인합니다.\n  [[cmd_02]]\t\n[[cmd_01]]"},
        context=context, document_search=True,
    ) == ("먼저 확인합니다.\n`tool --fetch Beta`\n`Tool --Fetch Alpha --verbose`", None)


def test_reference_rejects_unknown_forged_and_malformed_ids(caplog) -> None:
    import logging

    _, _, context = _reference_fixture()
    invalid = (
        "[[cmd_00]]", "[[cmd_04]]", "[[cmd_99]]", "[[cmd_01_PRIVATE_VALUE]]",
        "[[CMD_01]]", "[[cmd_1]]", "[[cmd_01 ]]",
        "［［cmd_01］］", "[[cmd_０１]]", "cmd_01", "[[cmd_01]",
        "`[[cmd_01]]`", "1. [[cmd_01]]", "[[cmd_01]].",
        "[[cmd_01]] --extra", "[[cmd_01]][[cmd_02]]", "[[[cmd_01]]]",
    )
    with caplog.at_level(logging.INFO):
        for raw in invalid:
            assert _validate_composed_answer(
                {"answer": raw}, context=context, document_search=True,
                request_id=uuid.uuid4(),
            ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED"), raw
    assert "category=UNKNOWN_ID" in caplog.text and "category=FORMAT" in caplog.text
    for private in ("PRIVATE_VALUE", "[[cmd_", "wsl --install"):
        assert private not in caplog.text


def test_reference_rejects_code_context_and_over_limit() -> None:
    _, _, context = _reference_fixture()
    for raw in (
        "```sh\n[[cmd_01]]\n```", "~~~\n[[cmd_01]]\n~~~",
        "`\n[[cmd_01]]\n`", "\n".join(["[[cmd_01]]"] * 13),
    ):
        assert _validate_composed_answer(
            {"answer": raw}, context=context, document_search=True,
        ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")


def test_reference_rejects_model_authored_direct_options_without_new_exception(caplog) -> None:
    import logging

    _, _, context = _reference_fixture()
    cases = (
        "wsl --install.", "`wsl --unknown`", "`wsl --install`",
        "client --unknown", "client\n--verify", "--verify",
        "[[cmd_01]]\n--unknown", "client --verify\n[[cmd_01]]",
    )
    with caplog.at_level(logging.INFO):
        for raw in cases:
            assert _validate_composed_answer(
                {"answer": raw}, context=context, document_search=True,
                request_id=uuid.uuid4(),
            ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED"), raw
    assert "code_format_or_boundary=1" in caplog.text
    assert "literal_not_in_evidence=1" in caplog.text
    assert "category=DIRECT_OPTION" in caplog.text


def test_reference_empty_catalog_and_non_document_contract() -> None:
    from dataclasses import replace

    result = replace(_result(evidence={"content": "Install the package."}), document_search=True)
    context = _answer_context("install", result)
    assert not context.command_examples
    assert "command_examples" not in json.loads(_build_messages(
        question="install", result=result, context=context,
    )[1]["content"])
    assert _validate_composed_answer(
        {"answer": "[[cmd_01]]"}, context=context, document_search=True,
    ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")
    assert _validate_composed_answer(
        {"answer": "패키지를 설치합니다."}, context=context, document_search=True,
    ) == ("패키지를 설치합니다.", None)
    raw = {"answer": "`client --verify`"}
    assert _validate_composed_answer(
        raw, context=context, document_search=False,
    ) == _answer_validation(raw)


def test_reference_rendered_body_still_passes_all_original_security_gates() -> None:
    _, _, context = _reference_fixture()
    for raw, reason in (
        ("[[cmd_01]]\nhttps://invented.example/a", "MODEL_ANSWER_LINK_REJECTED"),
        ("[[cmd_01]]\n<script>bad</script>", "MODEL_ANSWER_LINK_REJECTED"),
        ("[[cmd_01]]\n추가로 참고 문서 주소가 제공되지 않았습니다.",
         "MODEL_ANSWER_SOURCE_CONTRADICTION"),
        ("[[cmd_01]]\n[REDACTED]", "MODEL_ANSWER_REDACTED"),
        ("[[cmd_01]]\n[TRUNCATED]", "MODEL_ANSWER_REDACTED"),
        ("[[cmd_01]]\nA\x00B", "MODEL_ANSWER_CONTROL_CHARACTER"),
        ("A" * 1500 + "\n[[cmd_01]]", "MODEL_ANSWER_TOO_LONG"),
        ("A" * 1480 + "\n[[cmd_03]]", "MODEL_ANSWER_TOO_LONG"),
    ):
        assert _validate_composed_answer(
            {"answer": raw}, context=context, document_search=True,
        ) == (None, reason), raw[-80:]
    assert _validate_composed_answer(
        {"answer": "[[cmd_01]]", "command_examples": {"cmd_01": "evil"}},
        context=context, document_search=True,
    ) == (None, "MODEL_RESPONSE_SHAPE_INVALID")


def test_reference_budget_accounts_for_serialized_id_overhead() -> None:
    from dataclasses import replace

    from app.services.agent_run_chat_result import _utf8_json_size

    literal = "client --validate"
    evidence = {"content": f"`{literal}`.", "description": ""}
    cost = _utf8_json_size({
        "evidence": evidence, "command_examples": {"cmd_01": literal},
    })
    evidence["description"] = "x" * (CHAT_EVIDENCE_MAX_BYTES - cost)
    result = replace(_result(evidence=evidence), document_search=True)
    context = _answer_context("validate", result)
    assert context.command_examples == [literal]
    assert context.model_evidence == evidence
    evidence = {**evidence, "description": evidence["description"] + "x"}
    context = _answer_context("validate", replace(result, safe_evidence=evidence))
    assert not context.command_examples
    assert context.model_evidence == evidence


def test_reference_unknown_id_falls_back_without_persistence_or_retry(monkeypatch, caplog) -> None:
    import asyncio
    import logging
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.services.agent_run_answer_composer import AgentRunAnswerComposer
    from app.services.agent_run_chat_result import AgentRunChatResultService
    from app.services.conversation import ConversationService

    result, question, context = _reference_fixture()
    monkeypatch.setattr(
        AgentRunChatResultService, "get_for_owner", AsyncMock(return_value=result),
    )
    profile = SimpleNamespace(
        provider="OPENAI_COMPATIBLE", model="test", base_url="https://llm.test/v1",
        credential_secret_id=None, request_timeout_ms=60_000,
    )
    monkeypatch.setattr(
        "app.services.agent_run_answer_composer.LLMProfileRepository.get",
        AsyncMock(return_value=profile),
    )
    request = SimpleNamespace(
        agent_version_id=uuid.uuid4(), raw_request_text=question, conversation_id=uuid.uuid4(),
    )
    session = SimpleNamespace(
        get=AsyncMock(side_effect=[request, SimpleNamespace(llm_profile_id=uuid.uuid4())]),
        commit=AsyncMock(), execute=AsyncMock(),
    )
    provider = SimpleNamespace(generate_json=AsyncMock(
        return_value={"blocks": [
            {"type": "text", "text": "설치합니다."},
            {"type": "command_ref", "id": "cmd_01"},
            {"type": "command_ref", "id": "cmd_99"},
        ]},
    ))
    append = AsyncMock()
    monkeypatch.setattr(ConversationService, "append_message", append)
    composer = AgentRunAnswerComposer(session=session, model_provider=provider)
    cached = AsyncMock(return_value=None)
    monkeypatch.setattr(composer, "_cached", cached)
    with caplog.at_level(logging.INFO):
        response = asyncio.run(composer.compose_for_owner(
            agent_request_id=result.agent_request_id, requester_id=uuid.uuid4(),
        ))
    assert not response.generated and not response.from_cache
    assert response.fallback_reason == "MODEL_ANSWER_COMMAND_UNGROUNDED"
    assert response.answer_text == _fallback_text(result, source_section=context.source_section)
    assert "cmd_99" not in response.answer_text + caplog.text
    assert "wsl --install" not in response.answer_text + caplog.text
    assert "category=UNKNOWN_ID" in caplog.text
    provider.generate_json.assert_awaited_once()
    append.assert_not_awaited()
    session.execute.assert_not_awaited()
    cached.assert_awaited_once()


# MCP-ANS-08D: structured provider contract. REL-12D-R1 logged CODE_CONTEXT;
# its original model output was not stored. These are synthetic regressions.
def _structured_text(text):
    return {"type": "text", "text": text}


def _structured_ref(ref):
    return {"type": "command_ref", "id": ref}


def test_structured_document_prompt_has_one_unambiguous_contract() -> None:
    from dataclasses import replace

    result, question, context = _reference_fixture()
    messages = _build_messages(question=question, result=result, context=context)
    prompt = messages[0]["content"]
    assert 'single "blocks" array' in prompt
    assert '"type":"command_ref","id":"cmd_01"' in prompt
    assert 'field named "answer"' not in prompt
    assert "[[cmd_01]]" not in prompt
    assert "write WSL option commands as single inline code" not in prompt
    generic = _build_messages(question=question, result=replace(result, document_search=False))
    assert 'field named "answer"' in generic[0]["content"]
    assert 'single "blocks" array' not in generic[0]["content"]


def test_structured_three_commands_render_in_order_without_reference_leaks() -> None:
    result, _, context = _reference_fixture()
    response = {"blocks": [
        _structured_text("1. 관리자 PowerShell에서 설치합니다."),
        _structured_ref("cmd_01"),
        _structured_text("2. 설치 상태를 확인합니다."),
        _structured_ref("cmd_03"),
        _structured_text("3. 배포판 목록을 확인합니다."),
        _structured_ref("cmd_02"),
    ]}
    expected = ("1. 관리자 PowerShell에서 설치합니다.\n`wsl --install`\n"
                "2. 설치 상태를 확인합니다.\n`wsl.exe --list --verbose`\n"
                "3. 배포판 목록을 확인합니다.\n`wsl --list --online`")
    for _ in range(2):  # deterministic offline calculation, not provider retry
        actual, reason = _validate_model_answer(response, context=context, document_search=True)
        assert (actual, reason) == (expected, None)
        rendered = _with_references(actual, result, source_section=context.source_section)
        assert "cmd_" not in rendered and "CUDA" not in rendered
        assert rendered.count("https://docs.example.org/wsl/install") == 1
        assert "표시된 참고 출처에 귀속하지 않습니다" in rendered


def test_structured_generic_command_exact_case_order_and_arguments() -> None:
    from dataclasses import replace

    result = replace(_result(evidence={"content": "Use `Tool --Fetch Alpha --verbose`."}),
                     document_search=True)
    context = _answer_context("fetch", result)
    assert _validate_model_answer(
        {"blocks": [_structured_text("조회합니다."), _structured_ref("cmd_01")]},
        context=context, document_search=True,
    ) == ("조회합니다.\n`Tool --Fetch Alpha --verbose`", None)


def test_structured_text_only_and_non_document_contract() -> None:
    from dataclasses import replace

    result = replace(_result(evidence={"content": "Install the package."}), document_search=True)
    context = _answer_context("install", result)
    assert not context.command_examples
    payload = {"blocks": [_structured_text("패키지를 설치합니다.")]}
    assert _validate_model_answer(payload, context=context, document_search=True) == (
        "패키지를 설치합니다.", None,
    )
    assert _validate_model_answer(
        payload, context=context, document_search=False,
    ) == (None, "MODEL_RESPONSE_SHAPE_INVALID")
    assert _validate_model_answer(
        {"answer": "패키지를 설치합니다."}, context=context, document_search=False,
    ) == ("패키지를 설치합니다.", None)
    assert _validate_model_answer(
        {"blocks": [_structured_ref("cmd_01")]}, context=context, document_search=True,
    ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")


def test_structured_contract_rejects_legacy_shape_and_extra_fields() -> None:
    _, _, context = _reference_fixture()
    for payload in (
        None, [], {"answer": "[[cmd_01]]"}, {"blocks": {}}, {"blocks": "text"},
        {"blocks": [_structured_ref("cmd_01")], "answer": "text"},
        {"blocks": [None]}, {"blocks": [["text", "value"]]},
        {"blocks": [{"type": ["text"], "text": "value"}]},
        {"blocks": [{"type": "code", "text": "value"}]},
        {"blocks": [{"type": "text", "text": False}]},
        {"blocks": [_structured_text(" ")]},
        {"blocks": [{"type": "text", "text": "설명", "id": "cmd_01"}]},
        {"blocks": [{"type": "command_ref", "id": 1}]},
        {"blocks": [{"type": "command_ref", "id": "cmd_01", "text": "evil"}]},
        {"blocks": [_structured_text("설명")] * 49},
    ):
        assert _validate_model_answer(payload, context=context, document_search=True) == (
            None, "MODEL_RESPONSE_SHAPE_INVALID",
        )
    assert _validate_model_answer(
        {"blocks": []}, context=context, document_search=True,
    ) == (None, "MODEL_ANSWER_EMPTY")


def test_structured_rejects_unknown_forged_and_noncanonical_ids(caplog) -> None:
    import logging

    _, _, context = _reference_fixture()
    with caplog.at_level(logging.INFO):
        for ref in ("cmd_00", "cmd_99", "CMD_01", "cmd_1", "cmd_０１", " cmd_01",
                    "cmd_01 ", "cmd_01\n", "cmd_01 --PRIVATE_VALUE", "[[cmd_01]]"):
            assert _validate_model_answer(
                {"blocks": [_structured_ref(ref)]}, context=context, document_search=True,
                request_id=uuid.uuid4(),
            ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")
    assert "category=UNKNOWN_ID" in caplog.text and "category=FORMAT" in caplog.text
    assert "PRIVATE_VALUE" not in caplog.text and "cmd_01" not in caplog.text


def test_structured_text_cannot_forge_slots_or_create_code_context(caplog) -> None:
    import logging

    _, _, context = _reference_fixture()
    with caplog.at_level(logging.INFO):
        for text in ("[[cmd_01]]", "cmd_01", "［［cmd_01］］",
                     "```powershell", "~~~", "설명 `PRIVATE_VALUE`", "｀code｀"):
            assert _validate_model_answer(
                {"blocks": [_structured_text(text), _structured_ref("cmd_01")]},
                context=context, document_search=True, request_id=uuid.uuid4(),
            ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")
    assert "category=FORMAT" in caplog.text and "category=CODE_CONTEXT" in caplog.text
    assert "PRIVATE_VALUE" not in caplog.text and "cmd_01" not in caplog.text


def test_structured_direct_options_and_split_option_sequence_fail_closed() -> None:
    _, _, context = _reference_fixture()
    for blocks in (
        [_structured_text("wsl --install")],
        [_structured_text("client --verify")],
        [_structured_text("client"), _structured_text("--verify")],
        [_structured_ref("cmd_01"), _structured_text("--extra")],
    ):
        assert _validate_model_answer(
            {"blocks": blocks}, context=context, document_search=True,
        ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")


def test_structured_preserves_existing_security_and_limits() -> None:
    _, _, context = _reference_fixture()
    for value, reason in (
        ("https://invented.example/a", "MODEL_ANSWER_LINK_REJECTED"),
        ("<script>bad</script>", "MODEL_ANSWER_LINK_REJECTED"),
        ("추가로 참고 문서 주소가 제공되지 않았습니다.", "MODEL_ANSWER_SOURCE_CONTRADICTION"),
        ("[REDACTED]", "MODEL_ANSWER_REDACTED"),
        ("[TRUNCATED]", "MODEL_ANSWER_REDACTED"),
        ("\x1c설명", "MODEL_ANSWER_CONTROL_CHARACTER"),
        (" " * 1500 + "설명", "MODEL_ANSWER_TOO_LONG"),
        ("A" * 1480, "MODEL_ANSWER_TOO_LONG"),
    ):
        assert _validate_model_answer(
            {"blocks": [_structured_ref("cmd_03"), _structured_text(value)]},
            context=context, document_search=True,
        ) == (None, reason)
    assert _validate_model_answer(
        {"blocks": [_structured_ref("cmd_01")] * 13},
        context=context, document_search=True,
    ) == (None, "MODEL_ANSWER_COMMAND_UNGROUNDED")
    assert _validate_model_answer(
        {"blocks": [_structured_ref("cmd_01")] * 12},
        context=context, document_search=True,
    )[1] is None


# MCP-ANS-08E: explicitly opted-in synthetic provider only; no operational
# caller opts in. All previous tests keep exercising the JSON Object path.
def _schema_composer_fixture(monkeypatch, result, question, provider, *, enabled=True):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.services.agent_run_answer_composer import AgentRunAnswerComposer
    from app.services.agent_run_chat_result import AgentRunChatResultService
    from app.services.conversation import ConversationService

    owner = uuid.uuid4()
    owner_check = AsyncMock(return_value=result)
    monkeypatch.setattr(AgentRunChatResultService, "get_for_owner", owner_check)
    profile = SimpleNamespace(
        provider="OPENAI_COMPATIBLE", model="synthetic-model",
        base_url="https://modelops-gateway.openlink.kr/v1",
        credential_secret_id=None, request_timeout_ms=60_000,
    )
    monkeypatch.setattr(
        "app.services.agent_run_answer_composer.LLMProfileRepository.get",
        AsyncMock(return_value=profile),
    )
    request = SimpleNamespace(
        agent_version_id=uuid.uuid4(), raw_request_text=question, conversation_id=uuid.uuid4(),
    )
    session = SimpleNamespace(
        get=AsyncMock(side_effect=[request, SimpleNamespace(llm_profile_id=uuid.uuid4())]),
        commit=AsyncMock(), execute=AsyncMock(),
    )
    append = AsyncMock()
    monkeypatch.setattr(ConversationService, "append_message", append)
    composer = AgentRunAnswerComposer(
        session=session, model_provider=provider, enable_document_schema=enabled,
    )
    cached = AsyncMock(return_value=None)
    monkeypatch.setattr(composer, "_cached", cached)

    async def compose():
        return await composer.compose_for_owner(
            agent_request_id=result.agent_request_id, requester_id=owner,
        )

    return compose, append, cached, session, owner_check


def test_schema_composer_keeps_legacy_contract_by_default(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    result, question, _ = _reference_fixture()
    provider = SimpleNamespace(generate_json=AsyncMock(return_value={
        "blocks": [_structured_text("설치합니다."), _structured_ref("cmd_01")],
    }))
    compose, append, _, _, _ = _schema_composer_fixture(
        monkeypatch, result, question, provider, enabled=False,
    )
    response = asyncio.run(compose())
    assert response.generated
    kwargs = provider.generate_json.call_args.kwargs
    assert "document_schema" not in kwargs
    assert kwargs["parameters"] == {"temperature": 0.0, "max_tokens": 1024}
    assert append.call_args.kwargs["content"]["answer_policy"] == "MCP-ANS-08D"


def test_schema_composer_requires_explicit_provider_without_default_activation() -> None:
    from app.services.agent_run_answer_composer import AgentRunAnswerComposer

    try:
        AgentRunAnswerComposer(session=None, enable_document_schema=True)
    except ValueError:
        pass
    else:
        raise AssertionError("Implicit structured provider was enabled")


def test_schema_composer_binds_exact_prompt_catalog_and_preserves_cache(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    result, question, context = _reference_fixture()
    payload = {"blocks": [
        _structured_text("1. 설치합니다."), _structured_ref("cmd_01"),
        _structured_text("2. 확인합니다."), _structured_ref("cmd_03"),
        _structured_text("3. 목록을 확인합니다."), _structured_ref("cmd_02"),
    ]}
    provider = SimpleNamespace(generate_json=AsyncMock(return_value=payload))
    compose, append, cached, _, owner_check = _schema_composer_fixture(
        monkeypatch, result, question, provider,
    )
    response = asyncio.run(compose())
    assert response.generated and not response.from_cache
    kwargs = provider.generate_json.call_args.kwargs
    prompt = json.loads(kwargs["messages"][1]["content"])
    assert "parameters" not in kwargs
    assert kwargs["document_schema"].reference_ids == tuple(prompt["command_examples"])
    assert kwargs["document_schema"].accepts(payload)
    expected = _validate_model_answer(payload, context=context, document_search=True)[0]
    assert response.answer_text == _with_references(
        expected, result, source_section=context.source_section,
    )
    assert "cmd_" not in response.answer_text and "CUDA" not in response.answer_text
    assert append.call_args.kwargs["content"]["answer_policy"] == "MCP-ANS-08E"
    assert append.call_args.kwargs["content_text"] == response.answer_text
    owner_check.assert_awaited_once()
    cached.return_value = SimpleNamespace(content_text=response.answer_text)
    replay = asyncio.run(compose())
    assert replay.from_cache and replay.answer_text == response.answer_text
    provider.generate_json.assert_awaited_once()
    append.assert_awaited_once()


def test_schema_composer_rejects_schema_invalid_injected_response(monkeypatch, caplog) -> None:
    import asyncio
    import logging
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    result, question, context = _reference_fixture()
    provider = SimpleNamespace(generate_json=AsyncMock(return_value={
        "blocks": [_structured_text("설치합니다."), _structured_ref("cmd_99")],
    }))
    compose, append, cached, session, _ = _schema_composer_fixture(
        monkeypatch, result, question, provider,
    )
    with caplog.at_level(logging.INFO):
        response = asyncio.run(compose())
    assert not response.generated and not response.from_cache
    assert response.fallback_reason == "MODEL_RESPONSE_SHAPE_INVALID"
    assert response.answer_text == _fallback_text(result, source_section=context.source_section)
    assert "cmd_99" not in response.answer_text + caplog.text
    provider.generate_json.assert_awaited_once()
    append.assert_not_awaited()
    session.execute.assert_not_awaited()
    cached.assert_awaited_once()


def test_schema_composer_keeps_security_gates_after_schema_acceptance(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    result, question, context = _reference_fixture()
    for blocks in (
        [_structured_text("미검증 주소 https://evil.example/path")],
        [_structured_text("참고 출처는 제공되지 않았습니다."), _structured_text("추가 안내")],
        [_structured_text("직접 실행 tool --forged.")],
        [_structured_text("설명 [REDACTED]")],
        [_structured_text("설명\u0000")],
        [_structured_text("cmd_01")],
        [_structured_text("설명")] + [_structured_ref("cmd_01")] * 13,
        [_structured_text(" " * 1501)],
    ):
        payload = {"blocks": blocks}
        _, expected_reason = _validate_model_answer(
            payload, context=context, document_search=True,
        )
        assert expected_reason is not None
        provider = SimpleNamespace(generate_json=AsyncMock(return_value=payload))
        compose, append, _, _, _ = _schema_composer_fixture(
            monkeypatch, result, question, provider,
        )
        response = asyncio.run(compose())
        assert provider.generate_json.call_args.kwargs["document_schema"].accepts(payload)
        assert not response.generated and response.fallback_reason == expected_reason
        provider.generate_json.assert_awaited_once()
        append.assert_not_awaited()


def test_schema_composer_no_reference_catalog_is_text_only(monkeypatch) -> None:
    import asyncio
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    result = replace(_result(evidence={"content": "Install the package."}), document_search=True)
    provider = SimpleNamespace(generate_json=AsyncMock(return_value={
        "blocks": [_structured_text("패키지를 설치합니다.")],
    }))
    compose, append, _, _, _ = _schema_composer_fixture(
        monkeypatch, result, "install", provider,
    )
    response = asyncio.run(compose())
    contract = provider.generate_json.call_args.kwargs["document_schema"]
    assert response.generated and contract.reference_ids == ()
    assert not contract.accepts({"blocks": [_structured_ref("cmd_01")]})
    append.assert_awaited_once()


def test_schema_composer_preserves_non_document_answer_even_with_opt_in(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    result = _result(evidence={"name": "Alpha", "status": "available"})
    provider = SimpleNamespace(generate_json=AsyncMock(return_value={"answer": "Alpha 조회 완료"}))
    compose, append, _, _, _ = _schema_composer_fixture(
        monkeypatch, result, "조회", provider,
    )
    response = asyncio.run(compose())
    assert response.generated
    assert "document_schema" not in provider.generate_json.call_args.kwargs
    assert append.call_args.kwargs["content"]["answer_policy"] == "MCP-ANS-08D"


def test_schema_composer_provider_hold_has_no_legacy_retry_or_persistence(monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from app.model_provider.errors import HTTP, ModelProviderError

    result, question, context = _reference_fixture()
    provider = SimpleNamespace(generate_json=AsyncMock(side_effect=ModelProviderError(
        error_code=HTTP, message="synthetic 503", retryable=True,
    )))
    compose, append, _, _, _ = _schema_composer_fixture(
        monkeypatch, result, question, provider,
    )
    response = asyncio.run(compose())
    assert not response.generated and response.fallback_reason == "MODEL_PROVIDER_ERROR"
    assert response.answer_text == _fallback_text(result, source_section=context.source_section)
    provider.generate_json.assert_awaited_once()
    append.assert_not_awaited()


def test_schema_composer_unavailable_evidence_never_calls_provider(monkeypatch) -> None:
    import asyncio
    from dataclasses import replace
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    result, question, _ = _reference_fixture()
    provider = SimpleNamespace(generate_json=AsyncMock())
    compose, append, cached, session, _ = _schema_composer_fixture(
        monkeypatch, replace(result, available=False, unavailable_reason="SCHEMA_INVALID"),
        question, provider,
    )
    response = asyncio.run(compose())
    assert not response.generated and response.fallback_reason == "SCHEMA_INVALID"
    provider.generate_json.assert_not_awaited()
    append.assert_not_awaited()
    cached.assert_not_awaited()
    session.get.assert_not_awaited()


def test_schema_composer_actual_facade_mocktransport_single_generation(monkeypatch) -> None:
    import asyncio
    import os
    from unittest.mock import patch

    import httpx

    from app.model_provider.client import ModelProviderClient

    result, question, _ = _reference_fixture()
    calls = []

    def handler(request):
        calls.append(request)
        body = json.loads(request.content)
        assert body["response_format"]["type"] == "json_schema"
        assert body["chat_template_kwargs"] == {"enable_thinking": False}
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop",
            "message": {"content": json.dumps({"blocks": [
                _structured_text("설치합니다."), _structured_ref("cmd_01"),
            ]})},
        }]})

    async def run():
        with patch.dict(os.environ, {"MODELOPS_API_KEY": "", "MODELOPS_CLIENT_KEY": ""}):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
                provider = ModelProviderClient(http=http, enable_document_schema=True)
                compose, append, _, _, _ = _schema_composer_fixture(
                    monkeypatch, result, question, provider,
                )
                response = await compose()
                assert response.generated and response.answer_text.startswith(
                    "설치합니다.\n`wsl --install`",
                )
                assert len(calls) == 1
                assert append.call_args.kwargs["content"]["answer_policy"] == "MCP-ANS-08E"

    asyncio.run(run())
