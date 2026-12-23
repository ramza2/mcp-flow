"""OpenAI-compatible Model Provider adapter (FNC-AGT-009)."""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.model_provider.base_url import join_api_path, normalize_openai_compatible_root
from app.model_provider.errors import (
    AUTH,
    DIMENSION_MISMATCH,
    HTTP,
    MODEL_NOT_FOUND,
    NETWORK,
    PROTOCOL,
    TIMEOUT,
    TLS,
    ModelProviderError,
)
from app.model_provider.structured_output import (
    DOCUMENT_GENERATION_TOKENS,
    DocumentAnswerSchema,
)

logger = logging.getLogger(__name__)

# Adapter routing identifier — not a Canonical Domain Provider enum.
OPENAI_COMPATIBLE_PROVIDER = "OPENAI_COMPATIBLE"

_EMBEDDING_PROBE_INPUT = "mcpflow connection test"
# Default Model Provider runtime / connection-probe HTTP timeout (ms).
# Profile `request_timeout_ms` may override runtime generate_json/embed_texts only.
DEFAULT_REQUEST_TIMEOUT_MS = 15000
_DEFAULT_TIMEOUT_MS = DEFAULT_REQUEST_TIMEOUT_MS

_MODELOPS_GATEWAY_HOST = "modelops-gateway.openlink.kr"
_CLIENT_KEY_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def _is_modelops_origin(url: str) -> bool:
    """Match only the configured HTTPS Gateway, without ambiguous URL syntax."""
    try:
        target = urlsplit(url)
        return (
            target.scheme == "https"
            and target.netloc.lower() in {
                _MODELOPS_GATEWAY_HOST, f"{_MODELOPS_GATEWAY_HOST}:443"
            }
            and not target.query
            and not target.fragment
            and not any(ord(c) <= 32 or ord(c) == 127 or c == "\\" for c in url)
        )
    except ValueError:
        return False


@dataclass(frozen=True, slots=True)
class ConnectionProbeResult:
    success: bool
    latency_ms: int
    error_code: str | None = None
    error_message: str | None = None


# Profile `parameters` must never override these chat-completion system keys.
_RESERVED_CHAT_PARAMETER_KEYS = frozenset(
    {
        "model",
        "messages",
        "stream",
        "response_format",
        "tools",
        "tool_choice",
        "functions",
        "function_call",
        # Never permit alternative structured-generation bypasses via profile
        # parameters; STRUCT-01 reserves these independently at the Gateway.
        "guided_json",
        "guided_regex",
        "guided_choice",
        "guided_grammar",
        "structured_outputs",
        "json_schema",
    }
)


def _unique_json_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object key.")
        result[key] = value
    return result


def _reject_json_constant(_value: str) -> None:
    raise ValueError("Non-JSON constant.")


class OpenAICompatibleAdapter:
    """OpenAI-compatible HTTP adapter for probes, embeddings, and JSON chat."""

    def __init__(
        self, http: httpx.AsyncClient | None = None, *, enable_document_schema: bool = False,
    ) -> None:
        if enable_document_schema and http is None:
            raise ValueError("Document Schema requires explicit transport injection.")
        # No operational configuration or production call site enables this.
        self._enable_document_schema = enable_document_schema
        self._http = http
        self._owns_http = http is None

    async def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            # Match MCP outbound posture: no redirects by default.
            self._http = httpx.AsyncClient(follow_redirects=False)
            self._owns_http = True
        return self._http

    async def aclose(self) -> None:
        if self._owns_http and self._http is not None:
            await self._http.aclose()
            self._http = None

    def _auth_headers(
        self, bearer_token: str | None, *, base_url: str, request_url: str
    ) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        trusted = _is_modelops_origin(base_url) and _is_modelops_origin(request_url)
        gateway_key = os.getenv("MODELOPS_API_KEY", "").strip()

        # Profile credentials are still resolved by ModelProviderClient first.
        # Never use a process credential to bypass an unavailable Secret reference.
        if gateway_key:
            if trusted:
                if gateway_key == "change-me" or not all(
                    33 <= ord(c) <= 126 for c in gateway_key
                ):
                    raise ModelProviderError(
                        error_code=AUTH,
                        message="Invalid ModelOps Gateway credential configuration.",
                        retryable=False,
                    )
                if bearer_token and bearer_token != gateway_key:
                    raise ModelProviderError(
                        error_code=AUTH,
                        message="Conflicting ModelOps Gateway credentials.",
                        retryable=False,
                    )
                bearer_token = gateway_key
            elif bearer_token and bearer_token.strip() == gateway_key:
                raise ModelProviderError(
                    error_code=AUTH,
                    message="ModelOps Gateway credential cannot be used at this origin.",
                    retryable=False,
                )

        if bearer_token:
            headers["Authorization"] = f"Bearer {bearer_token}"

        # Never forward the optional project identifier to third-party hosts.
        if trusted:
            client_key = os.getenv("MODELOPS_CLIENT_KEY", "")
            if client_key.strip():
                if not _CLIENT_KEY_PATTERN.fullmatch(client_key):
                    raise ModelProviderError(
                        error_code=PROTOCOL,
                        message="Invalid ModelOps client key configuration.",
                        retryable=False,
                    )
                headers["X-AI-Client"] = client_key
        return headers

    def _map_transport_error(self, exc: Exception) -> ModelProviderError:
        if isinstance(exc, httpx.TimeoutException):
            return ModelProviderError(
                error_code=TIMEOUT,
                message="Model provider connection timed out.",
                retryable=True,
            )
        if isinstance(exc, httpx.ConnectError):
            # TLS handshake failures often surface as ConnectError subclasses.
            message = str(exc).lower()
            if "ssl" in message or "tls" in message or "certificate" in message:
                return ModelProviderError(
                    error_code=TLS,
                    message="TLS handshake with model provider failed.",
                    retryable=False,
                )
            return ModelProviderError(
                error_code=NETWORK,
                message="Failed to connect to model provider.",
                retryable=True,
            )
        if isinstance(exc, httpx.NetworkError):
            return ModelProviderError(
                error_code=NETWORK,
                message="Failed to connect to model provider.",
                retryable=True,
            )
        return ModelProviderError(
            error_code=PROTOCOL,
            message="Unexpected model provider transport failure.",
            retryable=False,
        )

    def _map_http_status(self, status_code: int) -> ModelProviderError:
        if status_code in {401, 403}:
            return ModelProviderError(
                error_code=AUTH,
                message="Model provider rejected authentication.",
                retryable=False,
            )
        return ModelProviderError(
            error_code=HTTP,
            message=f"Model provider returned HTTP {status_code}.",
            retryable=status_code >= 500,
        )

    async def _request(
        self,
        *,
        method: str,
        url: str,
        headers: dict[str, str],
        timeout_ms: int,
        json_body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        client = await self._client()
        timeout = httpx.Timeout(timeout_ms / 1000.0)
        # Never log Authorization headers or response bodies/vectors.
        logger.info("Model provider request method=%s", method)
        try:
            request = client.build_request(
                method,
                url,
                headers=headers,
                json=json_body,
                timeout=timeout,
            )
            # An injected client is a transport, not a credential authority.
            # Do not inherit default auth/identity headers when omitted above.
            for name in ("Authorization", "X-AI-Client"):
                if name not in headers:
                    request.headers.pop(name, None)
            response = await client.send(request, auth=None, follow_redirects=False)
        except Exception as exc:
            raise self._map_transport_error(exc) from None
        if not 200 <= response.status_code < 300:
            raise self._map_http_status(response.status_code)
        return response

    def _parse_json(self, response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError:
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Model provider returned non-JSON response.",
                retryable=False,
            ) from None

    async def test_llm(
        self,
        *,
        base_url: str,
        model: str,
        bearer_token: str | None = None,
        timeout_ms: int = _DEFAULT_TIMEOUT_MS,
    ) -> ConnectionProbeResult:
        started = time.perf_counter()
        api_root = normalize_openai_compatible_root(base_url)
        url = join_api_path(api_root, "models")
        try:
            headers = self._auth_headers(bearer_token, base_url=base_url, request_url=url)
            response = await self._request(
                method="GET",
                url=url,
                headers=headers,
                timeout_ms=timeout_ms,
            )
            payload = self._parse_json(response)
            if not isinstance(payload, dict):
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Model list response must be a JSON object.",
                    retryable=False,
                )
            data = payload.get("data")
            if not isinstance(data, list):
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Model list response missing data array.",
                    retryable=False,
                )
            model_ids: set[str] = set()
            for item in data:
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    model_ids.add(item["id"])
            if model not in model_ids:
                raise ModelProviderError(
                    error_code=MODEL_NOT_FOUND,
                    message=f"Configured model '{model}' was not found in provider models list.",
                    retryable=False,
                )
        except ModelProviderError as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            return ConnectionProbeResult(
                success=False,
                latency_ms=latency_ms,
                error_code=exc.error_code,
                error_message=exc.message,
            )
        latency_ms = int((time.perf_counter() - started) * 1000)
        return ConnectionProbeResult(success=True, latency_ms=latency_ms)

    async def embed_texts(
        self,
        *,
        base_url: str,
        model: str,
        inputs: list[str],
        expected_dimension: int,
        bearer_token: str | None = None,
        timeout_ms: int = _DEFAULT_TIMEOUT_MS,
    ) -> list[list[float]]:
        """Production embeddings call — never logs vectors or credentials."""
        if not inputs:
            return []
        if expected_dimension <= 0:
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="expected_dimension must be positive.",
                retryable=False,
            )

        api_root = normalize_openai_compatible_root(base_url)
        url = join_api_path(api_root, "embeddings")
        headers = self._auth_headers(bearer_token, base_url=base_url, request_url=url)
        body = {"model": model, "input": inputs}
        response = await self._request(
            method="POST",
            url=url,
            headers=headers,
            timeout_ms=timeout_ms,
            json_body=body,
        )
        payload = self._parse_json(response)
        if not isinstance(payload, dict):
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Embedding response must be a JSON object.",
                retryable=False,
            )
        data = payload.get("data")
        if not isinstance(data, list):
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Embedding response missing data array.",
                retryable=False,
            )
        if len(data) != len(inputs):
            raise ModelProviderError(
                error_code=PROTOCOL,
                message=(
                    f"Embedding result count mismatch: expected {len(inputs)}, "
                    f"got {len(data)}."
                ),
                retryable=False,
            )

        # OpenAI-compatible responses may include index; validate mapping strictly.
        present_flags = [("index" in item) if isinstance(item, dict) else False for item in data]
        if any(present_flags) and not all(present_flags):
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Embedding data entries must either all include index or all omit it.",
                retryable=False,
            )

        ordered_items: list[Any]
        if all(present_flags):
            by_index: dict[int, Any] = {}
            for item in data:
                if not isinstance(item, dict):
                    raise ModelProviderError(
                        error_code=PROTOCOL,
                        message="Embedding data entry must be an object.",
                        retryable=False,
                    )
                idx = item.get("index")
                if isinstance(idx, bool) or not isinstance(idx, int):
                    raise ModelProviderError(
                        error_code=PROTOCOL,
                        message="Embedding index must be an integer.",
                        retryable=False,
                    )
                if idx < 0 or idx >= len(inputs):
                    raise ModelProviderError(
                        error_code=PROTOCOL,
                        message="Embedding index is out of range.",
                        retryable=False,
                    )
                if idx in by_index:
                    raise ModelProviderError(
                        error_code=PROTOCOL,
                        message="Embedding response contains duplicate index values.",
                        retryable=False,
                    )
                by_index[idx] = item
            if set(by_index.keys()) != set(range(len(inputs))):
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Embedding indexes must cover 0..n-1 exactly.",
                    retryable=False,
                )
            ordered_items = [by_index[i] for i in range(len(inputs))]
        else:
            ordered_items = []
            for item in data:
                if not isinstance(item, dict):
                    raise ModelProviderError(
                        error_code=PROTOCOL,
                        message="Embedding data entry must be an object.",
                        retryable=False,
                    )
                ordered_items.append(item)

        vectors: list[list[float]] = []
        for item in ordered_items:
            vector = item.get("embedding")
            if not isinstance(vector, list) or len(vector) == 0:
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Embedding vector is missing or empty.",
                    retryable=False,
                )
            parsed: list[float] = []
            for value in vector:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ModelProviderError(
                        error_code=PROTOCOL,
                        message="Embedding vector contains non-numeric values.",
                        retryable=False,
                    )
                number = float(value)
                if number != number or number in (float("inf"), float("-inf")):
                    raise ModelProviderError(
                        error_code=PROTOCOL,
                        message="Embedding vector contains NaN or Infinity.",
                        retryable=False,
                    )
                parsed.append(number)
            if len(parsed) != expected_dimension:
                raise ModelProviderError(
                    error_code=DIMENSION_MISMATCH,
                    message=(
                        f"Embedding dimension mismatch: expected {expected_dimension}, "
                        f"got {len(parsed)}."
                    ),
                    retryable=False,
                )
            vectors.append(parsed)
        return vectors

    async def test_embedding(
        self,
        *,
        base_url: str,
        model: str,
        dimension: int,
        bearer_token: str | None = None,
        timeout_ms: int = _DEFAULT_TIMEOUT_MS,
    ) -> ConnectionProbeResult:
        started = time.perf_counter()
        api_root = normalize_openai_compatible_root(base_url)
        url = join_api_path(api_root, "embeddings")
        body = {"model": model, "input": _EMBEDDING_PROBE_INPUT}
        try:
            headers = self._auth_headers(bearer_token, base_url=base_url, request_url=url)
            response = await self._request(
                method="POST",
                url=url,
                headers=headers,
                timeout_ms=timeout_ms,
                json_body=body,
            )
            payload = self._parse_json(response)
            if not isinstance(payload, dict):
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Embedding response must be a JSON object.",
                    retryable=False,
                )
            data = payload.get("data")
            if not isinstance(data, list) or not data:
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Embedding response missing data entries.",
                    retryable=False,
                )
            first = data[0]
            if not isinstance(first, dict):
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Embedding data entry must be an object.",
                    retryable=False,
                )
            vector = first.get("embedding")
            if not isinstance(vector, list) or len(vector) == 0:
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Embedding vector is missing or empty.",
                    retryable=False,
                )
            if len(vector) != dimension:
                raise ModelProviderError(
                    error_code=DIMENSION_MISMATCH,
                    message=(
                        f"Embedding dimension mismatch: expected {dimension}, "
                        f"got {len(vector)}."
                    ),
                    retryable=False,
                )
        except ModelProviderError as exc:
            latency_ms = int((time.perf_counter() - started) * 1000)
            return ConnectionProbeResult(
                success=False,
                latency_ms=latency_ms,
                error_code=exc.error_code,
                error_message=exc.message,
            )
        latency_ms = int((time.perf_counter() - started) * 1000)
        return ConnectionProbeResult(success=True, latency_ms=latency_ms)

    def _merge_chat_parameters(
        self,
        *,
        model: str,
        messages: list[dict[str, Any]],
        parameters: dict[str, Any] | None,
    ) -> dict[str, Any]:
        if parameters:
            reserved = sorted(set(parameters) & _RESERVED_CHAT_PARAMETER_KEYS)
            if reserved:
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message=(
                        "LLM profile parameters must not override reserved "
                        f"chat keys: {', '.join(reserved)}."
                    ),
                    retryable=False,
                )
        body: dict[str, Any] = {}
        if parameters:
            body.update(parameters)
        body["model"] = model
        body["messages"] = messages
        body["stream"] = False
        body["response_format"] = {"type": "json_object"}
        return body

    def _parse_chat_json_content(
        self, payload: Any, *, document_schema: DocumentAnswerSchema | None = None,
    ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Chat completion response must be a JSON object.",
                retryable=False,
            )
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Chat completion response missing choices.",
                retryable=False,
            )
        if document_schema is not None and len(choices) != 1:
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Structured chat completion must contain exactly one choice.",
                retryable=False,
            )
        first = choices[0]
        if not isinstance(first, dict):
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Chat completion choice must be an object.",
                retryable=False,
            )
        if document_schema is not None and first.get("finish_reason") != "stop":
            # A parseable prefix is not proof of a complete constrained answer.
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Structured chat completion did not finish normally.",
                retryable=False,
            )
        message = first.get("message")
        if not isinstance(message, dict):
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Chat completion message must be an object.",
                retryable=False,
            )
        if document_schema is not None and (
            message.get("tool_calls") or message.get("function_call")
        ):
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Structured chat completion contains unexpected tool calls.",
                retryable=False,
            )
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Chat completion content must be a non-empty string.",
                retryable=False,
            )
        # Qwen-family OpenAI-compatible runtimes may prepend hidden reasoning in
        # <think>...</think>. Drop only leading think blocks; keep the existing
        # strict JSON contract for the actual assistant payload.
        json_content = content.lstrip()
        while document_schema is None and json_content.startswith("<think>"):
            closing = json_content.find("</think>")
            if closing < 0:
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Chat completion reasoning block is not terminated.",
                    retryable=False,
                )
            json_content = json_content[closing + len("</think>") :].lstrip()
        try:
            if document_schema is None:
                parsed = json.loads(json_content)
            else:
                # Thinking is explicitly disabled. Only final content is
                # parsed; separate reasoning fields are never copied out.
                # Duplicate keys and non-JSON constants must not be repaired
                # into a seemingly valid closed Schema instance.
                parsed = json.loads(
                    json_content,
                    object_pairs_hook=_unique_json_object,
                    parse_constant=_reject_json_constant,
                )
        except (ValueError, RecursionError):
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Chat completion content is not valid JSON.",
                retryable=False,
            ) from None
        if not isinstance(parsed, dict):
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Chat completion JSON must be an object.",
                retryable=False,
            )
        if document_schema is not None and not document_schema.accepts(parsed):
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="Structured chat completion violates its response Schema.",
                retryable=False,
            )
        return parsed

    async def generate_json(
        self,
        *,
        base_url: str,
        model: str,
        messages: list[dict[str, Any]],
        parameters: dict[str, Any] | None = None,
        document_schema: DocumentAnswerSchema | None = None,
        bearer_token: str | None = None,
        timeout_ms: int = _DEFAULT_TIMEOUT_MS,
    ) -> dict[str, Any]:
        """Production chat completion that returns a parsed JSON object.

        Never logs message content, credentials, or Authorization headers.
        """

        if not messages:
            raise ModelProviderError(
                error_code=PROTOCOL,
                message="messages must not be empty.",
                retryable=False,
            )
        for item in messages:
            if not isinstance(item, dict):
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Each chat message must be an object.",
                    retryable=False,
                )
            role = item.get("role")
            content = item.get("content")
            if not isinstance(role, str) or not role.strip():
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Chat message role must be a non-empty string.",
                    retryable=False,
                )
            if not isinstance(content, str):
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Chat message content must be a string.",
                    retryable=False,
                )

        api_root = normalize_openai_compatible_root(base_url)
        url = join_api_path(api_root, "chat/completions")
        if document_schema is not None:
            if (
                not self._enable_document_schema
                or type(document_schema) is not DocumentAnswerSchema
                or parameters is not None
                or not _is_modelops_origin(base_url)
                or not _is_modelops_origin(url)
                or urlsplit(url).path != "/v1/chat/completions"
            ):
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Document Schema transport is unavailable or invalid.",
                    retryable=False,
                )
            # Explicit, server-owned request contract. The Gateway must still
            # prove and authorize the exact route before future activation.
            body = self._merge_chat_parameters(
                model=model,
                messages=messages,
                parameters={"temperature": 0.0, "max_tokens": DOCUMENT_GENERATION_TOKENS},
            )
            body["response_format"] = document_schema.response_format()
            body["chat_template_kwargs"] = {"enable_thinking": False}
        else:
            body = self._merge_chat_parameters(
                model=model, messages=messages, parameters=parameters
            )
        headers = self._auth_headers(bearer_token, base_url=base_url, request_url=url)
        logger.info(
            "model_provider chat_completions model=%s message_count=%s",
            model,
            len(messages),
        )
        response = await self._request(
            method="POST",
            url=url,
            headers=headers,
            timeout_ms=timeout_ms,
            json_body=body,
        )
        if document_schema is not None:
            try:
                payload = response.json(
                    object_pairs_hook=_unique_json_object,
                    parse_constant=_reject_json_constant,
                )
            except (ValueError, RecursionError):
                raise ModelProviderError(
                    error_code=PROTOCOL,
                    message="Structured chat completion envelope is not valid JSON.",
                    retryable=False,
                ) from None
            return self._parse_chat_json_content(payload, document_schema=document_schema)
        return self._parse_chat_json_content(self._parse_json(response))
