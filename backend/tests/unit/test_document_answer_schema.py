"""MCP-ANS-08E contract and real Provider adapter with httpx.MockTransport only."""

from __future__ import annotations

import asyncio
import json
import os
from unittest.mock import patch

import httpx
from jsonschema import Draft202012Validator

from app.model_provider.client import LLMConnectionTarget, ModelProviderClient
from app.model_provider.errors import HTTP, PROTOCOL, ModelProviderError
from app.model_provider.openai_compatible import OpenAICompatibleAdapter
from app.model_provider.structured_output import DocumentAnswerSchema

_GATEWAY = "https://modelops-gateway.openlink.kr/v1"
_MESSAGES = [{"role": "user", "content": "synthetic evidence only"}]
_CONTRACT = DocumentAnswerSchema(("cmd_01", "cmd_02"))
_TEXT = {"type": "text", "text": "설치 후 결과를 확인합니다."}
_REF = {"type": "command_ref", "id": "cmd_02"}
_VALID = {"blocks": [_TEXT, _REF]}


def test_document_schema_closed_ordered_disjoint_blocks() -> None:
    schema = _CONTRACT.schema()
    Draft202012Validator.check_schema(schema)
    assert _CONTRACT.accepts(_VALID)
    assert _CONTRACT.accepts({"blocks": [_REF, _TEXT]})
    assert _CONTRACT.accepts({"blocks": [_TEXT]})
    assert schema["additionalProperties"] is False
    items = schema["properties"]["blocks"]["items"]["oneOf"]
    assert items[0]["properties"]["type"]["enum"] == ["text"]
    assert items[1]["properties"]["type"]["enum"] == ["command_ref"]
    assert items[1]["properties"]["id"]["enum"] == ["cmd_01", "cmd_02"]
    assert all(branch["additionalProperties"] is False for branch in items)
    assert _CONTRACT.response_format()["json_schema"]["strict"] is True


def test_document_schema_is_request_local_and_immutable() -> None:
    rf = _CONTRACT.response_format()
    rf["json_schema"]["schema"]["properties"]["blocks"]["items"]["oneOf"][1][
        "properties"
    ]["id"]["enum"].append("cmd_99")
    assert not _CONTRACT.accepts({"blocks": [{"type": "command_ref", "id": "cmd_99"}]})
    assert not DocumentAnswerSchema(("cmd_01",)).accepts({"blocks": [_REF]})
    assert _CONTRACT.accepts({"blocks": [_REF]})


def test_document_schema_empty_catalog_has_only_text_branch() -> None:
    contract = DocumentAnswerSchema(())
    Draft202012Validator.check_schema(contract.schema())
    items = contract.schema()["properties"]["blocks"]["items"]
    assert "oneOf" not in items
    assert contract.accepts({"blocks": [_TEXT]})
    assert not contract.accepts({"blocks": [_REF]})
    assert not contract.accepts({"blocks": []})


def test_document_schema_rejects_invalid_catalogs() -> None:
    for ids in (
        ("cmd_01", "cmd_01"), ("CMD_01",), ("cmd_01 ",), ("cmd_０１",),
        (1,), ("cmd_01",) * 13, ["cmd_01"],
    ):
        try:
            DocumentAnswerSchema(ids)
        except ValueError as exc:
            assert str(exc) == "Invalid document answer reference catalog."
        else:
            raise AssertionError("Invalid catalog accepted")


def test_document_schema_rejects_shape_and_reference_forgery() -> None:
    for payload in (
        None, [], {"answer": "legacy"}, {"blocks": []}, {"blocks": {}},
        {"blocks": [_TEXT], "extra": True}, {"blocks": [None]},
        {"blocks": [{"type": "text"}]}, {"blocks": [{"type": "text", "text": 1}]},
        {"blocks": [{"type": "text", "text": "설명", "id": "cmd_01"}]},
        {"blocks": [{"type": "command_ref", "id": "cmd_01", "text": "literal"}]},
        {"blocks": [{"type": "command_ref", "id": "cmd_99"}]},
        {"blocks": [{"type": "command_ref", "id": "CMD_01"}]},
        {"blocks": [{"type": "command_ref", "id": "cmd_01 "}]},
        {"blocks": [_TEXT] * 49},
    ):
        assert not _CONTRACT.accepts(payload)


def test_document_schema_rejects_code_context_with_conservative_pattern() -> None:
    for prose in ("", "`command`", "~~~", "｀command｀", "～", "설명\n`command"):
        assert not _CONTRACT.accepts({"blocks": [{"type": "text", "text": prose}]})
    assert _CONTRACT.accepts({"blocks": [{"type": "text", "text": "1. 설명\n2. 확인"}]})
    # Meaning/normalization/combined length remain the composer's responsibility.
    assert _CONTRACT.accepts({"blocks": [{"type": "text", "text": "   "}]})


def test_document_schema_uses_only_verified_gateway_subset() -> None:
    allowed = {
        "type", "properties", "required", "additionalProperties", "enum",
        "items", "minItems", "maxItems", "pattern", "oneOf",
    }

    def check(node, depth=0):
        assert depth <= 12 and set(node) <= allowed
        if node.get("type") == "object":
            assert node["additionalProperties"] is False
            assert set(node["required"]) == set(node["properties"])
            for child in node["properties"].values():
                check(child, depth + 1)
        if "items" in node:
            check(node["items"], depth + 1)
        for alternative in node.get("oneOf", []):
            check(alternative, depth + 1)
        if "enum" in node:
            assert 1 <= len(node["enum"]) <= 64
        if "pattern" in node:
            assert not {"minLength", "maxLength"} & set(node)

    for contract in (_CONTRACT, DocumentAnswerSchema(())):
        check(contract.schema())


def _outer(content, *, finish_reason="stop", **message_fields):
    return {"choices": [{
        "finish_reason": finish_reason,
        "message": {"content": content, **message_fields},
    }]}


def _exchange(
    *, response=None, raw=None, status=200, enabled=True, document_schema=_CONTRACT,
    base_url=_GATEWAY, parameters=None, through_client=False,
):
    calls = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if raw is not None:
            return httpx.Response(status, content=raw)
        return httpx.Response(
            status,
            json=response if response is not None else _outer(json.dumps(_VALID)),
        )

    async def run():
        with patch.dict(os.environ, {"MODELOPS_API_KEY": "", "MODELOPS_CLIENT_KEY": ""}):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
                try:
                    if through_client:
                        provider = ModelProviderClient(http=http, enable_document_schema=enabled)
                        value = await provider.generate_json(
                            LLMConnectionTarget(
                                provider="OPENAI_COMPATIBLE", model="synthetic-model",
                                base_url=base_url, credential_secret_id=None,
                            ),
                            messages=_MESSAGES, parameters=parameters,
                            document_schema=document_schema,
                        )
                    else:
                        adapter = OpenAICompatibleAdapter(
                            http=http, enable_document_schema=enabled,
                        )
                        value = await adapter.generate_json(
                            base_url=base_url, model="synthetic-model", messages=_MESSAGES,
                            parameters=parameters, document_schema=document_schema,
                        )
                    return value, None
                except ModelProviderError as exc:
                    return None, exc

    value, error = asyncio.run(run())
    return value, error, calls


def test_document_schema_transport_exact_contract_and_final_content_only() -> None:
    value, error, calls = _exchange(
        response=_outer(json.dumps(_VALID), reasoning_content="private synthetic reasoning"),
        through_client=True,
    )
    assert error is None and value == _VALID and len(calls) == 1
    request = calls[0]
    assert str(request.url) == _GATEWAY + "/chat/completions"
    assert json.loads(request.content) == {
        "model": "synthetic-model", "messages": _MESSAGES, "stream": False,
        "temperature": 0, "max_tokens": 1024,
        "response_format": _CONTRACT.response_format(),
        "chat_template_kwargs": {"enable_thinking": False},
    }
    assert "private synthetic reasoning" not in json.dumps(value)


def test_document_schema_requires_both_explicit_injection_and_opt_in() -> None:
    for factory in (ModelProviderClient, OpenAICompatibleAdapter):
        try:
            factory(enable_document_schema=True)
        except ValueError:
            pass
        else:
            raise AssertionError("Implicit transport incorrectly enabled")
    for through_client in (False, True):
        value, error, calls = _exchange(enabled=False, through_client=through_client)
        assert value is None and error.error_code == PROTOCOL
        assert not error.retryable and not calls


def test_document_schema_rejects_untrusted_origin_and_parameter_override() -> None:
    for origin in (
        "https://other.example/v1",
        "https://modelops-gateway.openlink.kr.evil.example/v1",
        "http://modelops-gateway.openlink.kr/v1",
        "https://modelops-gateway.openlink.kr/alternate/v1",
        "https://modelops-gateway.openlink.kr/v1?x=1",
    ):
        value, error, calls = _exchange(base_url=origin)
        assert value is None and error.error_code == PROTOCOL and not calls
    for parameters in (
        {}, {"max_tokens": 2048}, {"response_format": {"type": "json_object"}},
        {"chat_template_kwargs": {"enable_thinking": True}}, {"guided_json": {}},
    ):
        for through_client in (False, True):
            value, error, calls = _exchange(parameters=parameters, through_client=through_client)
            assert value is None and error.error_code == PROTOCOL and not calls


def test_document_schema_rejects_arbitrary_schema_dict() -> None:
    for through_client in (False, True):
        value, error, calls = _exchange(
            document_schema={"type": "object"}, through_client=through_client,
        )
        assert value is None and error.error_code == PROTOCOL and not calls


def test_document_schema_requires_complete_stop_even_for_valid_json() -> None:
    for finish_reason in ("length", "tool_calls", "content_filter", None, "error"):
        value, error, calls = _exchange(response=_outer(
            json.dumps(_VALID), finish_reason=finish_reason,
        ))
        assert value is None and error.error_code == PROTOCOL and not error.retryable
        assert len(calls) == 1


def test_document_schema_rejects_ambiguous_or_invalid_json_without_retry() -> None:
    for content in (
        '<think>hidden</think>' + json.dumps(_VALID),
        '{"blocks":[{"type":"text","text":"x","text":"y"}]}',
        '{"blocks":[{"type":"text","text":NaN}]}',
        '{"blocks":[{"type":"text","text":Infinity}]}',
        '{"blocks":[{"type":"command_ref","id":"cmd_99"}]}',
        '{"blocks":[{"type":"text","text":"`literal`"}]}',
        '{"answer":"legacy"}',
        '{"blocks":[',
    ):
        value, error, calls = _exchange(response=_outer(content))
        assert value is None and error.error_code == PROTOCOL and not error.retryable
        assert len(calls) == 1
        assert content not in str(error)
    value, error, calls = _exchange(raw=b'{"choices":[],"choices":[]}')
    assert value is None and error.error_code == PROTOCOL and len(calls) == 1


def test_document_schema_rejects_tool_call_metadata() -> None:
    for additional in ({"tool_calls": [{"id": "synthetic"}]}, {"function_call": {"name": "x"}}):
        value, error, calls = _exchange(response=_outer(json.dumps(_VALID), **additional))
        assert value is None and error.error_code == PROTOCOL and len(calls) == 1


def test_document_schema_gateway_hold_does_not_retry_or_downgrade() -> None:
    value, error, calls = _exchange(status=503, response={"error": {
        "code": "STRUCTURED_OUTPUT_UNAVAILABLE",
    }})
    assert value is None and error.error_code == HTTP and len(calls) == 1
    assert json.loads(calls[0].content)["response_format"]["type"] == "json_schema"


def test_legacy_json_object_keeps_existing_thinking_and_request_contract() -> None:
    value, error, calls = _exchange(
        document_schema=None, enabled=False, through_client=True,
        parameters={"temperature": 0.2, "max_tokens": 1024},
        response=_outer('<think>hidden</think>{"answer":"legacy"}', finish_reason=None),
    )
    assert error is None and value == {"answer": "legacy"} and len(calls) == 1
    assert json.loads(calls[0].content) == {
        "model": "synthetic-model", "messages": _MESSAGES, "stream": False,
        "temperature": 0.2, "max_tokens": 1024,
        "response_format": {"type": "json_object"},
    }


def test_legacy_parameters_cannot_bypass_structured_generation_policy() -> None:
    for key in (
        "response_format", "guided_json", "guided_regex", "guided_choice",
        "guided_grammar", "structured_outputs", "json_schema",
    ):
        value, error, calls = _exchange(
            document_schema=None, enabled=False, parameters={key: {}},
        )
        assert value is None and error.error_code == PROTOCOL and not calls


def test_document_schema_rejects_more_than_one_completion_choice() -> None:
    payload = _outer(json.dumps(_VALID))
    payload["choices"].append(payload["choices"][0])
    value, error, calls = _exchange(response=payload)
    assert value is None and error.error_code == PROTOCOL and len(calls) == 1


def test_document_schema_gateway_credentials_and_redirect_contract() -> None:
    calls = []

    def handler(request):
        calls.append(request)
        assert request.headers["Authorization"] == "Bearer synthetic-gateway-key"
        assert request.headers["X-AI-Client"] == "synthetic-mcpflow"
        return httpx.Response(302, headers={"Location": "https://untrusted.example/v1"})

    async def run():
        with patch.dict(os.environ, {
            "MODELOPS_API_KEY": "synthetic-gateway-key",
            "MODELOPS_CLIENT_KEY": "synthetic-mcpflow",
        }):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
                adapter = OpenAICompatibleAdapter(http=http, enable_document_schema=True)
                try:
                    await adapter.generate_json(
                        base_url=_GATEWAY, model="synthetic-model", messages=_MESSAGES,
                        document_schema=_CONTRACT,
                    )
                except ModelProviderError as exc:
                    assert exc.error_code == HTTP
                else:
                    raise AssertionError("Redirect was accepted")

    asyncio.run(run())
    assert len(calls) == 1 and str(calls[0].url) == _GATEWAY + "/chat/completions"


def test_document_schema_secret_reference_cannot_be_bypassed_by_gateway_key() -> None:
    import uuid

    from app.model_provider.errors import CREDENTIAL_UNAVAILABLE

    calls = []

    def handler(request):
        calls.append(request)
        raise AssertionError("Unresolved profile secret reached transport")

    async def run():
        with patch.dict(os.environ, {"MODELOPS_API_KEY": "synthetic-gateway-key"}):
            async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
                provider = ModelProviderClient(http=http, enable_document_schema=True)
                try:
                    await provider.generate_json(
                        LLMConnectionTarget(
                            provider="OPENAI_COMPATIBLE", model="synthetic-model",
                            base_url=_GATEWAY, credential_secret_id=uuid.uuid4(),
                        ),
                        messages=_MESSAGES, document_schema=_CONTRACT,
                    )
                except ModelProviderError as exc:
                    assert exc.error_code == CREDENTIAL_UNAVAILABLE and not exc.retryable
                else:
                    raise AssertionError("Unresolved profile secret was bypassed")

    asyncio.run(run())
    assert not calls
