"""Optional ModelOps system identification header, no external Gateway calls."""

from __future__ import annotations

import json
import uuid
from dataclasses import replace

import httpx
import pytest
from app.core.secrets import ResolvedSecret
from app.model_provider.client import (
    EmbeddingConnectionTarget,
    LLMConnectionTarget,
    ModelProviderClient,
)
from app.model_provider.errors import (
    AUTH,
    CREDENTIAL_UNAVAILABLE,
    HTTP,
    PROTOCOL,
    ModelProviderError,
)
from app.model_provider.openai_compatible import (
    OPENAI_COMPATIBLE_PROVIDER,
    OpenAICompatibleAdapter,
)


def _llm(base_url: str) -> LLMConnectionTarget:
    return LLMConnectionTarget(
        provider=OPENAI_COMPATIBLE_PROVIDER,
        model="qwen3-14b",
        base_url=base_url,
        credential_secret_id=None,
    )


def _embedding(base_url: str) -> EmbeddingConnectionTarget:
    return EmbeddingConnectionTarget(
        provider=OPENAI_COMPATIBLE_PROVIDER,
        model="bge-m3",
        base_url=base_url,
        dimension=3,
        credential_secret_id=None,
    )


def _response(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/models"):
        return httpx.Response(200, json={"data": [{"id": "qwen3-14b"}]})
    if request.url.path.endswith("/embeddings"):
        return httpx.Response(
            200, json={"data": [{"index": 0, "embedding": [0.1, 0.2, 0.3]}]}
        )
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": json.dumps({"intent": "ok"})}}]},
    )


@pytest.mark.asyncio
async def test_client_key_is_sent_to_gateway_for_llm_embedding_and_probes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MODELOPS_CLIENT_KEY", "mcpflow-project")
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _response(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ModelProviderClient(http=http)
    base = "https://modelops-gateway.openlink.kr/v1"
    try:
        assert await client.generate_json(
            _llm(base), messages=[{"role": "user", "content": "hello"}]
        ) == {"intent": "ok"}
        assert await client.embed_texts(_embedding(base), ["test"]) == [
            [0.1, 0.2, 0.3]
        ]
        assert (await client.test_llm(_llm(base))).success is True
        assert (await client.test_embedding(_embedding(base))).success is True
    finally:
        await client.aclose()
        await http.aclose()

    assert len(captured) == 4
    assert all(req.headers["x-ai-client"] == "mcpflow-project" for req in captured)
    assert all("authorization" not in req.headers for req in captured)
    chat = json.loads(captured[0].content)
    assert chat["model"] == "qwen3-14b"
    assert chat["stream"] is False
    assert chat["response_format"] == {"type": "json_object"}
    assert json.loads(captured[1].content)["model"] == "bge-m3"


@pytest.mark.asyncio
async def test_missing_client_key_keeps_existing_gateway_requests_unchanged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MODELOPS_CLIENT_KEY", raising=False)
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _response(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ModelProviderClient(http=http)
    try:
        await client.generate_json(
            _llm("https://modelops-gateway.openlink.kr"),
            messages=[{"role": "user", "content": "hello"}],
        )
    finally:
        await client.aclose()
        await http.aclose()
    assert len(captured) == 1
    assert "x-ai-client" not in captured[0].headers
    assert str(captured[0].url).endswith("/v1/chat/completions")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "base_url",
    [
        "https://other-provider.example/v1",
        "https://modelops-gateway.openlink.kr.evil.example/v1",
        "http://modelops-gateway.openlink.kr/v1",
        "https://modelops-gateway.openlink.kr:444/v1",
    ],
)
async def test_key_is_never_forwarded_to_non_gateway_provider(
    monkeypatch: pytest.MonkeyPatch,
    base_url: str,
) -> None:
    monkeypatch.setenv("MODELOPS_CLIENT_KEY", "mcpflow-project")
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _response(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ModelProviderClient(http=http)
    try:
        await client.generate_json(
            _llm(base_url), messages=[{"role": "user", "content": "hello"}]
        )
    finally:
        await client.aclose()
        await http.aclose()
    assert len(captured) == 1
    assert "x-ai-client" not in captured[0].headers


@pytest.mark.asyncio
async def test_invalid_client_key_fails_without_sending_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MODELOPS_CLIENT_KEY", "mcpflow\r\nX-Injected: yes")
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _response(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ModelProviderClient(http=http)
    try:
        with pytest.raises(ModelProviderError) as exc:
            await client.generate_json(
                _llm("https://modelops-gateway.openlink.kr"),
                messages=[{"role": "user", "content": "hello"}],
            )
        assert exc.value.error_code == PROTOCOL
        assert exc.value.message == "Invalid ModelOps client key configuration."
    finally:
        await client.aclose()
        await http.aclose()
    assert captured == []


@pytest.mark.asyncio
async def test_changing_key_requires_new_request_not_code_change(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _response(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ModelProviderClient(http=http)
    try:
        monkeypatch.delenv("MODELOPS_CLIENT_KEY", raising=False)
        await client.test_llm(_llm("https://modelops-gateway.openlink.kr"))
        monkeypatch.setenv("MODELOPS_CLIENT_KEY", "mcpflow-project")
        await client.test_llm(_llm("https://modelops-gateway.openlink.kr"))
    finally:
        await client.aclose()
        await http.aclose()
    assert "x-ai-client" not in captured[0].headers
    assert captured[1].headers["x-ai-client"] == "mcpflow-project"


@pytest.mark.asyncio
async def test_vlm_alias_routes_through_the_same_gateway_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # MCPFlow currently supports JSON/text chat only, not multimodal image inputs.
    # A future dedicated VLM path must keep using the common adapter.
    monkeypatch.setenv("MODELOPS_CLIENT_KEY", "sample-client")
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _response(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ModelProviderClient(http=http)
    target = LLMConnectionTarget(
        provider=OPENAI_COMPATIBLE_PROVIDER,
        model="qwen25-vl",
        base_url="https://modelops-gateway.openlink.kr/v1",
        credential_secret_id=None,
    )
    try:
        await client.generate_json(
            target, messages=[{"role": "user", "content": "test"}]
        )
    finally:
        await client.aclose()
        await http.aclose()

    assert len(captured) == 1
    assert captured[0].headers["x-ai-client"] == "sample-client"
    assert json.loads(captured[0].content)["model"] == "qwen25-vl"
    assert str(captured[0].url).endswith("/v1/chat/completions")


@pytest.mark.asyncio
async def test_project_identification_does_not_override_bearer_authentication(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MODELOPS_CLIENT_KEY", "sample-client")
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _response(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    adapter = OpenAICompatibleAdapter(http=http)
    try:
        await adapter.generate_json(
            base_url="https://modelops-gateway.openlink.kr/v1",
            model="qwen3-14b",
            messages=[{"role": "user", "content": "test"}],
            bearer_token="test-secret",
        )
    finally:
        await adapter.aclose()
        await http.aclose()

    assert len(requests) == 1
    assert requests[0].headers["x-ai-client"] == "sample-client"
    assert requests[0].headers["authorization"] == "Bearer test-secret"


@pytest.mark.asyncio
async def test_invalid_key_returns_structured_failure_for_connection_probes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MODELOPS_CLIENT_KEY", "invalid\r\nclient")
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return _response(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ModelProviderClient(http=http)
    try:
        llm = await client.test_llm(
            _llm("https://modelops-gateway.openlink.kr/v1")
        )
        embedding = await client.test_embedding(
            _embedding("https://modelops-gateway.openlink.kr/v1")
        )
    finally:
        await client.aclose()
        await http.aclose()

    assert llm.success is False and llm.error_code == PROTOCOL
    assert embedding.success is False and embedding.error_code == PROTOCOL
    assert captured == []


@pytest.mark.asyncio
async def test_whitespace_only_key_omits_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("MODELOPS_CLIENT_KEY", "   ")
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _response(request)

    http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    client = ModelProviderClient(http=http)
    try:
        await client.test_llm(_llm("https://modelops-gateway.openlink.kr"))
    finally:
        await client.aclose()
        await http.aclose()
    assert len(requests) == 1
    assert "x-ai-client" not in requests[0].headers


_GATEWAY = "https://modelops-gateway.openlink.kr"
_SYNTHETIC_KEY = "synthetic-gateway-bearer"


async def _invoke(client, kind, base, secret_id=None):
    llm = replace(_llm(base), credential_secret_id=secret_id)
    embedding = replace(_embedding(base), credential_secret_id=secret_id)
    if kind == "llm":
        return await client.generate_json(
            llm, messages=[{"role": "user", "content": "synthetic"}]
        )
    if kind == "embedding":
        return await client.embed_texts(embedding, ["synthetic"])
    if kind == "llm-probe":
        return await client.test_llm(llm)
    return await client.test_embedding(embedding)


_KINDS = ["llm", "embedding", "llm-probe", "embedding-probe"]


@pytest.mark.asyncio
@pytest.mark.parametrize("key", [None, "", "  ", _SYNTHETIC_KEY])
@pytest.mark.parametrize("base", [_GATEWAY, _GATEWAY + ":443/v1"])
async def test_optional_gateway_bearer_all_paths(monkeypatch, key, base):
    if key is None:
        monkeypatch.delenv("MODELOPS_API_KEY", raising=False)
    else:
        monkeypatch.setenv("MODELOPS_API_KEY", key)
    monkeypatch.setenv("MODELOPS_CLIENT_KEY", "synthetic-client")
    requests = []

    def handler(request):
        requests.append(request)
        return _response(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = ModelProviderClient(http=http)
        for kind in _KINDS:
            result = await _invoke(client, kind, base)
            if kind.endswith("-probe"):
                assert result.success
    assert len(requests) == 4
    for request in requests:
        assert request.headers["x-ai-client"] == "synthetic-client"
        if key and key.strip():
            assert request.headers["authorization"] == f"Bearer {key}"
        else:
            assert "authorization" not in request.headers


@pytest.mark.asyncio
@pytest.mark.parametrize("base", [
    "https://provider.example/v1",
    _GATEWAY + ".evil.example/v1",
    "http://modelops-gateway.openlink.kr",
    _GATEWAY + ":444",
    _GATEWAY + "?ignored=1",
    _GATEWAY + "#ignored",
])
async def test_gateway_bearer_and_identity_not_forwarded(monkeypatch, base):
    monkeypatch.setenv("MODELOPS_API_KEY", _SYNTHETIC_KEY)
    monkeypatch.setenv("MODELOPS_CLIENT_KEY", "synthetic-client")
    requests = []

    def handler(request):
        requests.append(request)
        return _response(request)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler),
        headers={"Authorization": f"Bearer {_SYNTHETIC_KEY}",
                 "X-AI-Client": "injected-default"},
        auth=("injected-user", "injected-password"),
    ) as http:
        client = ModelProviderClient(http=http)
        for kind in _KINDS:
            result = await _invoke(client, kind, base)
            if kind.endswith("-probe"):
                assert result.success
    assert len(requests) == 4
    assert all("authorization" not in r.headers for r in requests)
    assert all("x-ai-client" not in r.headers for r in requests)


@pytest.mark.parametrize("base,url", [
    (_GATEWAY, "https://other.example/v1/models"),
    ("https://other.example", _GATEWAY + "/v1/models"),
    ("https://user@modelops-gateway.openlink.kr", _GATEWAY),
    (_GATEWAY + "\\evil.example", _GATEWAY),
])
def test_both_origins_required(monkeypatch, base, url):
    monkeypatch.setenv("MODELOPS_API_KEY", _SYNTHETIC_KEY)
    monkeypatch.setenv("MODELOPS_CLIENT_KEY", "synthetic-client")
    headers = OpenAICompatibleAdapter()._auth_headers(
        None, base_url=base, request_url=url
    )
    assert "Authorization" not in headers
    assert "X-AI-Client" not in headers


class _Resolver:
    def __init__(self, material):
        self.material = material

    async def resolve(self, secret_id):
        if self.material is None:
            return None
        return ResolvedSecret(secret_id, "synthetic", {"api_key": self.material})


@pytest.mark.asyncio
@pytest.mark.parametrize("base,material,expected,auth", [
    (_GATEWAY, None, CREDENTIAL_UNAVAILABLE, None),
    (_GATEWAY, "other-credential", AUTH, None),
    (_GATEWAY, _SYNTHETIC_KEY, None, _SYNTHETIC_KEY),
    ("https://provider.example", "provider-credential", None, "provider-credential"),
    ("https://provider.example", _SYNTHETIC_KEY, AUTH, None),
])
async def test_resolver_preserved_and_conflicts_fail_closed(
    monkeypatch, base, material, expected, auth
):
    monkeypatch.setenv("MODELOPS_API_KEY", _SYNTHETIC_KEY)
    monkeypatch.setenv("MODELOPS_CLIENT_KEY", "synthetic-client")
    calls = []

    def handler(request):
        calls.append(request)
        return _response(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = ModelProviderClient(http=http, secret_resolver=_Resolver(material))
        for kind in _KINDS:
            if expected and not kind.endswith("-probe"):
                with pytest.raises(ModelProviderError) as exc:
                    await _invoke(client, kind, base, uuid.uuid4())
                assert exc.value.error_code == expected
                assert not exc.value.retryable
                assert _SYNTHETIC_KEY not in str(exc.value)
            else:
                result = await _invoke(client, kind, base, uuid.uuid4())
                if kind.endswith("-probe"):
                    assert result.success == (expected is None)
                    assert result.error_code == expected
                    assert _SYNTHETIC_KEY not in (result.error_message or "")
    if expected:
        assert not calls
    else:
        assert len(calls) == 4
        assert all(r.headers["authorization"] == f"Bearer {auth}" for r in calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["change-me", "bad key", "bad\r\nkey", "bad\u2603key"])
async def test_invalid_gateway_credential_never_sends_request(monkeypatch, key):
    monkeypatch.setenv("MODELOPS_API_KEY", key)
    calls = []

    def handler(request):
        calls.append(request)
        return _response(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        client = ModelProviderClient(http=http)
        for kind in _KINDS:
            if kind.endswith("-probe"):
                result = await _invoke(client, kind, _GATEWAY)
                assert not result.success and result.error_code == AUTH
                assert key not in (result.error_message or "")
            else:
                with pytest.raises(ModelProviderError) as exc:
                    await _invoke(client, kind, _GATEWAY)
                assert exc.value.error_code == AUTH
                assert not exc.value.retryable
                assert key not in str(exc.value)
    assert not calls


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [302, 307, 401, 403, 503])
@pytest.mark.parametrize("kind", _KINDS)
async def test_gateway_http_error_safe_even_with_redirecting_client(
    monkeypatch, caplog, kind, status
):
    monkeypatch.setenv("MODELOPS_API_KEY", _SYNTHETIC_KEY)
    monkeypatch.setenv("MODELOPS_CLIENT_KEY", "synthetic-client")
    calls = []

    def handler(request):
        calls.append(request)
        assert request.url.host == "modelops-gateway.openlink.kr"
        assert request.headers["authorization"] == f"Bearer {_SYNTHETIC_KEY}"
        return httpx.Response(
            status,
            headers={"Location": "https://provider.example/v1/models"},
            json={"error": _SYNTHETIC_KEY, "body": "synthetic-private-body"},
        )

    expected = AUTH if status in (401, 403) else HTTP
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=True
    ) as http:
        client = ModelProviderClient(http=http)
        if kind.endswith("-probe"):
            result = await _invoke(client, kind, _GATEWAY)
            assert not result.success and result.error_code == expected
            message = result.error_message or ""
        else:
            with pytest.raises(ModelProviderError) as exc:
                await _invoke(client, kind, _GATEWAY)
            assert exc.value.error_code == expected
            assert exc.value.retryable == (status >= 500)
            message = str(exc.value)
    assert len(calls) == 1
    assert _SYNTHETIC_KEY not in message + caplog.text
    assert "synthetic-private-body" not in message + caplog.text


@pytest.mark.asyncio
async def test_gateway_transport_exception_chain_suppressed(monkeypatch):
    monkeypatch.setenv("MODELOPS_API_KEY", _SYNTHETIC_KEY)

    def handler(request):
        raise httpx.ConnectError(_SYNTHETIC_KEY, request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
        with pytest.raises(ModelProviderError) as exc:
            await _invoke(ModelProviderClient(http=http), "llm", _GATEWAY)
        assert exc.value.__cause__ is None
        assert exc.value.__suppress_context__
        assert _SYNTHETIC_KEY not in str(exc.value)
