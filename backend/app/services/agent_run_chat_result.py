"""Owner-scoped Agent Run chat result projection.

Distinct from Operations safe detail (which never exposes Tool payloads).
This endpoint is for the Agent Run chat owner only: ownership check, sensitive
key masking, size limits, and optional output_schema re-validation before any
structured Tool payload is projected for display.
"""

from __future__ import annotations

import json
import math
import re
import uuid
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.sanitize import REDACTION_MARKER, _is_sensitive_key, sanitize_audit_value
from app.execution.result_validator import validate_tool_result
from app.mcp.contracts import NormalizedToolResult
from app.models.execution import Execution, ExecutionStep
from app.models.mcp import MCPTool, MCPToolVersion
from app.repositories.agent_request import AgentRequestRepository
from app.schemas.execution_plan import ExecutionPlanV1

# Chat display budget — tighter than persistence result_inline_max_bytes.
CHAT_RESULT_MAX_BYTES = 32_768
CHAT_RESULT_MAX_DISPLAY_ITEMS = 50
CHAT_EVIDENCE_MAX_BYTES = 6_144
# Independent bound for reading/validating stored inline data, not a new
# Execution persistence limit. Large evidence is projected, never sent raw.
CHAT_RESULT_MAX_SOURCE_BYTES = 256_000
_MAX_EVIDENCE_STRING_CHARS = 400
_BLOCKED_EVIDENCE_KEYS = frozenset({
    "metadata", "requestmeta", "responsemeta", "requeststate", "inputrequests",
    "bindings", "bindingssnapshot", "secretid", "credentialsecretid",
    "requestsnapshot", "policysnapshot", "inputsnapshot", "plansnapshot",
    "headers", "authheaders", "requestpayload", "responsepayload",
    "secretref", "secretrefs", "secretreference",
})

_SUCCESS_STATUSES = frozenset({"SUCCEEDED", "PARTIALLY_SUCCEEDED"})
_TERMINAL_STATUSES = frozenset(
    {
        "SUCCEEDED",
        "PARTIALLY_SUCCEEDED",
        "FAILED",
        "CANCELLED",
        "TIMED_OUT",
    }
)


@dataclass(frozen=True, slots=True)
class ChatDisplayItem:
    name: str
    status: str


@dataclass(frozen=True, slots=True)
class ChatStepStatus:
    step_key: str
    status: str
    tool_name: str | None = None


@dataclass(frozen=True, slots=True)
class AgentRunChatResult:
    agent_request_id: uuid.UUID
    execution_id: uuid.UUID | None
    execution_status: str | None
    available: bool
    unavailable_reason: str | None
    tool_name: str | None
    display_items: list[ChatDisplayItem]
    summary_text: str | None
    truncated: bool
    steps: list[ChatStepStatus] = field(default_factory=list)
    # Internal only: bounded, schema-declared facts for answer composition.
    safe_evidence: Any | None = None
    # Public, narrower than the internal model evidence; never raw JSON.
    result_details: list[dict[str, str]] = field(default_factory=list)


def _utf8_json_size(value: Any) -> int:
    return len(
        json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).encode(
            "utf-8"
        )
    )


def _is_factory_runtime_wrapper(structured: dict[str, Any]) -> bool:
    """Factory Runtime MCP envelope: ok + http_status + body|body_text."""
    return isinstance(structured.get("ok"), bool) and isinstance(
        structured.get("http_status"), int
    ) and ("body" in structured or "body_text" in structured)


def _extract_pets_list(structured: dict[str, Any]) -> list[Any] | None:
    """Return the pets array from direct or Factory wrapper shapes.

    Direct: ``{pets:[...]}``
    Factory: ``{ok, http_status, body:{pets:[...]}}`` — only when upstream ok/2xx.
    """
    direct = structured.get("pets")
    if isinstance(direct, list):
        return direct

    body = structured.get("body")
    if not isinstance(body, dict):
        return None
    nested = body.get("pets")
    if not isinstance(nested, list):
        return None

    # Factory (or Factory-like) envelope: never treat failed upstream as success.
    if "ok" in structured and structured.get("ok") is not True:
        return None
    http_status = structured.get("http_status")
    if isinstance(http_status, int) and not (200 <= http_status < 300):
        return None
    return nested


def _extract_single_pet(structured: dict[str, Any]) -> dict[str, Any] | None:
    """Return a single pet object from direct or Factory body shapes."""
    if _is_factory_runtime_wrapper(structured):
        if structured.get("ok") is not True:
            return None
        http_status = structured.get("http_status")
        if isinstance(http_status, int) and not (200 <= http_status < 300):
            return None
        body = structured.get("body")
        if isinstance(body, dict) and isinstance(body.get("name"), str):
            return body
        return None
    if isinstance(structured.get("name"), str) and (
        "status" in structured or "id" in structured
    ):
        return structured
    pet = structured.get("pet")
    if isinstance(pet, dict) and isinstance(pet.get("name"), str):
        return pet
    return None


def _project_pets(structured: Any) -> list[ChatDisplayItem] | None:
    """Allowlisted name/status rows from pets list or a single pet object."""
    if not isinstance(structured, dict):
        return None
    pets = _extract_pets_list(structured)
    if pets is None:
        single = _extract_single_pet(structured)
        pets = [single] if single is not None else None
    if pets is None:
        return None
    items: list[ChatDisplayItem] = []
    for raw in pets[:CHAT_RESULT_MAX_DISPLAY_ITEMS]:
        if not isinstance(raw, dict):
            continue
        name = raw.get("name")
        status = raw.get("status")
        if not isinstance(name, str) or not name.strip():
            continue
        if not isinstance(status, str) or not status.strip():
            continue
        if any(marker in name or marker in status for marker in (
            REDACTION_MARKER, "[TRUNCATED]",
        )):
            continue
        item = ChatDisplayItem(name=name.strip()[:200], status=status.strip()[:64])
        if _utf8_json_size([
            {"name": row.name, "status": row.status} for row in [*items, item]
        ]) > CHAT_RESULT_MAX_BYTES:
            break
        items.append(item)
    return items or None


def _schema_validation_payload(structured: Any) -> Any:
    """Choose the JSON value to re-validate against ToolVersion.output_schema.

    Factory Runtime wraps upstream JSON under ``body``; validate that body
    (not the ok/http_status envelope) when the Factory shape is present.
    """
    if not isinstance(structured, dict):
        return structured
    if _is_factory_runtime_wrapper(structured):
        body = structured.get("body")
        return body if isinstance(body, (dict, list)) else None
    return structured


def _allowed_evidence_key(key: Any) -> bool:
    if not isinstance(key, str) or not key or len(key) > 80:
        return False
    normalized = "".join(ch for ch in key.lower() if ch not in "_- ")
    return (
        not key.startswith("_")
        and REDACTION_MARKER not in key
        and not _is_sensitive_key(key)
        and normalized not in _BLOCKED_EVIDENCE_KEYS
    )


def _is_url_field(name: str) -> bool:
    normalized = "".join(ch for ch in name.lower() if ch not in "_- ")
    return normalized.endswith(("url", "uri", "href", "link"))


def _whole_url(value: str) -> bool:
    """Do not publish a sliced URL or a URL carrying userinfo/query secrets.

    This is a conservative text projection rule, not a network destination
    allowlist or proof that the URL is an official source.
    """
    try:
        parts = urlsplit(value)
        return (
            parts.scheme in {"http", "https"}
            and bool(parts.hostname)
            and parts.username is None
            and parts.password is None
            and not parts.query
            and not parts.fragment
            and not any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in value)
            and "\\" not in value
        )
    except ValueError:
        return False


@dataclass(slots=True)
class _EvidenceProjector:
    truncated: bool = False

    def project(
        self, value: Any, schema: Any, *, budget: int, depth: int = 0,
        url_field: bool = False,
    ) -> Any | None:
        """Use only declared JSON leaves; account for actual UTF-8 JSON bytes."""
        if budget <= 0 or depth > 4:
            self.truncated = True
            return None
        if not isinstance(schema, dict):
            return None
        declared = schema.get("type")
        # Common nullable schema form; no arbitrary union/ref expansion.
        if isinstance(declared, list) and len(declared) == 2 and "null" in declared:
            declared = next((item for item in declared if item != "null"), None)

        if declared == "object" and isinstance(value, dict):
            properties = schema.get("properties")
            if not isinstance(properties, dict):
                return None
            fields = [
                (key, child) for key, child in properties.items()
                if _allowed_evidence_key(key) and key in value
            ]
            # Keep short scalar identifiers, titles and whole links before long
            # text / nested data. Stable order within each group.
            def rank(field: tuple[str, Any]) -> int:
                item = value[field[0]]
                if isinstance(item, str):
                    if _is_url_field(field[0]) or item.lower().startswith(
                        ("https://", "http://"),
                    ):
                        return 0
                    return 1 if len(item) <= 200 else 3
                return 2 if not isinstance(item, (dict, list)) else 4

            fields.sort(key=rank)
            if len(fields) > 30:
                self.truncated = True
            result: dict[str, Any] = {}
            for key, child_schema in fields[:30]:
                remaining = (
                    budget - _utf8_json_size(result) - _utf8_json_size(key)
                    - 1 - int(bool(result))
                )
                projected = self.project(
                    value[key], child_schema, budget=remaining, depth=depth + 1,
                    url_field=_is_url_field(key),
                )
                if projected is not None:
                    result[key] = projected
            return result or None

        if declared == "array" and isinstance(value, list):
            item_schema = schema.get("items")
            if not isinstance(item_schema, dict):
                return None
            if len(value) > 20:
                self.truncated = True
            items: list[Any] = []
            for raw in value[:20]:
                # Project each row within the array budget. Do not add a
                # partial final row just to fill the remaining byte budget.
                projected = self.project(
                    raw, item_schema, budget=budget - 2, depth=depth + 1,
                    url_field=url_field,
                )
                if projected is None:
                    continue
                candidate = [*items, projected]
                if _utf8_json_size(candidate) > budget:
                    self.truncated = True
                    break
                items.append(projected)
            return items or None

        if declared == "string" and isinstance(value, str):
            if not value.strip() or any(
                marker in value for marker in (REDACTION_MARKER, "[TRUNCATED]")
            ):
                return None
            if url_field or value.lstrip().lower().startswith(("https://", "http://")):
                if not _whole_url(value):
                    return None
                if (
                    len(value) > _MAX_EVIDENCE_STRING_CHARS
                    or _utf8_json_size(value) > budget
                ):
                    self.truncated = True
                    return None
                return value
            upper = min(len(value), _MAX_EVIDENCE_STRING_CHARS)
            # Bound the serialized string including escaping / multibyte text.
            lo, hi = 0, upper
            while lo < hi:
                mid = (lo + hi + 1) // 2
                if _utf8_json_size(value[:mid]) <= budget:
                    lo = mid
                else:
                    hi = mid - 1
            if lo < len(value):
                self.truncated = True
            return value[:lo] if lo and value[:lo].strip() else None

        scalar = (
            (declared == "boolean" and isinstance(value, bool))
            or (declared == "integer" and type(value) is int)
            or (
                declared == "number"
                and (type(value) is int or (type(value) is float and math.isfinite(value)))
            )
        )
        if scalar:
            if _utf8_json_size(value) <= budget:
                return value
            self.truncated = True
        return None


def _bounded_schema_evidence(value: Any, schema: Any) -> tuple[Any | None, bool]:
    projector = _EvidenceProjector()
    evidence = projector.project(value, schema, budget=CHAT_EVIDENCE_MAX_BYTES)
    # Defense in depth: the composer must never get an oversize projection.
    if evidence is not None and _utf8_json_size(evidence) > CHAT_EVIDENCE_MAX_BYTES:
        return None, True
    return evidence, projector.truncated


def _schema_declared_evidence(
    value: Any, schema: Any, *, depth: int = 0,
) -> Any | None:
    """Compatibility helper for callers/tests of the bounded projection."""
    return _EvidenceProjector().project(
        value, schema, budget=CHAT_EVIDENCE_MAX_BYTES, depth=depth,
    )


# Public detail view is intentionally narrower than model evidence. Only known
# business fields and record containers are traversed, never arbitrary JSON.
_DETAIL_FIELDS = {
    "title": "title", "name": "name", "status": "status",
    "url": "url", "uri": "url", "href": "url", "link": "url",
    "contenturl": "url", "ticketid": "ticket_id",
    "priority": "priority", "count": "count", "total": "total",
    "totalcount": "total",
}
_DETAIL_CONTAINERS = frozenset({
    "results", "items", "documents", "records", "pets", "pet", "data", "tickets",
})
_DETAIL_SECRET = re.compile(
    r"(?i)(?:password|passwd|secret|token|credential|authorization|"
    r"api[\s_-]*key|private[\s_-]*key|bearer|cookie|비밀번호|암호|토큰|인증키|"
    r"비밀|-----BEGIN|\bsk[-_]|[A-Za-z0-9_-]{32,})"
)


def _detail_schema_safe(schema: Any) -> bool:
    if not isinstance(schema, dict):
        return False
    if any(key in schema for key in (
        "$ref", "allOf", "oneOf", "anyOf", "not", "if", "then", "else",
    )):
        return False
    for key, value in schema.items():
        normalized = re.sub(r"[^a-z]", "", str(key).lower())
        if any(word in normalized for word in ("secret", "sensitive", "writeonly", "password")):
            if value is not False:
                return False
    return not any(
        isinstance(schema.get(key), str) and _DETAIL_SECRET.search(schema[key])
        for key in ("title", "description")
    )


def _detail_scalar(value: Any, schema: Any, label: str) -> str | None:
    if not _detail_schema_safe(schema):
        return None
    declared = schema.get("type")
    if isinstance(declared, list) and len(declared) == 2 and "null" in declared:
        declared = next((item for item in declared if item != "null"), None)
    if label in {"priority", "count", "total"} and declared == "integer":
        return str(value) if type(value) is int and 0 <= value <= 1_000_000_000 else None
    if declared != "string" or not isinstance(value, str):
        return None
    if label in {"count", "total"}:
        return None
    if (
        not value.strip() or not value.isprintable()
        or REDACTION_MARKER in value or "[TRUNCATED]" in value
        or _DETAIL_SECRET.search(value) or "@" in value
    ):
        return None
    if label == "url":
        if schema.get("format") not in (None, "", "uri", "uri-reference"):
            return None
        # No encoded paths, query parameters, fragments, credentials or links
        # with suspicious long tokens. URLs remain plain text in the UI.
        return value if len(value) <= 400 and "%" not in value and _whole_url(value) else None
    if schema.get("format") not in (None, ""):
        return None
    if len(value) > 200 or re.search(r"(?i)https?://", value):
        return None
    return value


def _public_result_details(value: Any, schema: Any) -> list[dict[str, str]]:
    """Project complete, allowlisted fields from the already validated payload.

    A small display-only summary, not arbitrary output or a DLP guarantee.
    No clipping of values before credential checks. Unknown fields, schema
    annotations indicating sensitivity and unstructured content are excluded.
    """
    rows: list[dict[str, str]] = []

    def visit(node: Any, spec: Any, depth: int) -> None:
        if len(rows) >= 10 or depth > 4 or not _detail_schema_safe(spec):
            return
        if spec.get("type") == "array" and isinstance(node, list):
            for item in node[:20]:
                visit(item, spec.get("items"), depth + 1)
            return
        if spec.get("type") != "object" or not isinstance(node, dict):
            return
        properties = spec.get("properties")
        if not isinstance(properties, dict):
            return
        row: dict[str, str] = {}
        children: list[tuple[Any, Any]] = []
        for key, child_schema in list(properties.items())[:100]:
            if not _allowed_evidence_key(key) or key not in node:
                continue
            normalized = re.sub(r"[_-]", "", key.lower())
            label = _DETAIL_FIELDS.get(normalized)
            if label is not None and label not in row:
                projected = _detail_scalar(node[key], child_schema, label)
                if projected is not None:
                    row[label] = projected
            elif normalized in _DETAIL_CONTAINERS:
                children.append((node[key], child_schema))
        if row and _utf8_json_size([*rows, row]) <= CHAT_EVIDENCE_MAX_BYTES:
            rows.append(row)
        for child, child_schema in children:
            visit(child, child_schema, depth + 1)

    visit(value, schema, 0)
    return rows


class AgentRunChatResultService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._requests = AgentRequestRepository(session)

    async def get_for_owner(
        self,
        *,
        agent_request_id: uuid.UUID,
        requester_id: uuid.UUID,
    ) -> AgentRunChatResult:
        request = await self._requests.get(agent_request_id)
        if request is None or request.requester_id != requester_id:
            # Same owner-only 404 posture as other Agent Run endpoints.
            from app.core.errors import AppError

            raise AppError(
                code="NOT_FOUND",
                message="요청을 찾을 수 없습니다.",
                status_code=404,
            )

        execution = await self._latest_owned_execution(
            agent_request_id=request.id,
            requester_id=requester_id,
        )
        if execution is None:
            return AgentRunChatResult(
                agent_request_id=request.id,
                execution_id=None,
                execution_status=None,
                available=False,
                unavailable_reason="NO_EXECUTION",
                tool_name=None,
                display_items=[],
                summary_text="아직 실행이 시작되지 않았습니다.",
                truncated=False,
            )

        step_statuses = await self._tool_step_statuses(execution)

        if execution.status not in _TERMINAL_STATUSES:
            return AgentRunChatResult(
                agent_request_id=request.id,
                execution_id=execution.id,
                execution_status=execution.status,
                available=False,
                unavailable_reason="NOT_TERMINAL",
                tool_name=None,
                display_items=[],
                summary_text=self._status_summary(execution.status),
                truncated=False,
                steps=step_statuses,
            )

        if execution.status not in _SUCCESS_STATUSES:
            return AgentRunChatResult(
                agent_request_id=request.id,
                execution_id=execution.id,
                execution_status=execution.status,
                available=False,
                unavailable_reason=execution.status,
                tool_name=None,
                display_items=[],
                summary_text=self._failure_summary(execution),
                truncated=False,
                steps=step_statuses,
            )

        step = await self._response_tool_step(execution)
        if step is None or step.status != "SUCCEEDED":
            return AgentRunChatResult(
                agent_request_id=request.id,
                execution_id=execution.id,
                execution_status=execution.status,
                available=False,
                unavailable_reason="NO_TOOL_STEP",
                tool_name=None,
                display_items=[],
                summary_text="실행은 끝났지만 표시할 Tool 결과가 없습니다.",
                truncated=False,
                steps=step_statuses,
            )

        tool_name = await self._tool_display_name(step.mcp_tool_version_id)
        inline = step.result_inline
        if inline is None:
            return AgentRunChatResult(
                agent_request_id=request.id,
                execution_id=execution.id,
                execution_status=execution.status,
                available=False,
                unavailable_reason="EMPTY_RESULT",
                tool_name=tool_name,
                display_items=[],
                summary_text="Tool 응답이 비어 있습니다.",
                truncated=False,
                steps=step_statuses,
            )

        if not isinstance(inline, dict):
            return AgentRunChatResult(
                agent_request_id=request.id,
                execution_id=execution.id,
                execution_status=execution.status,
                available=False,
                unavailable_reason="INVALID_RESULT_SHAPE",
                tool_name=tool_name,
                display_items=[],
                summary_text="Tool 응답 형식을 확인할 수 없습니다.",
                truncated=False,
                steps=step_statuses,
            )

        # Validate the persisted response before clipping it. It has already
        # passed per-invocation secret-echo redaction at the Runner boundary.
        # Do not run the whole MCP envelope through the audit snapshot budget:
        # it can replace an otherwise valid large result with a marker object.
        if _utf8_json_size(inline) > CHAT_RESULT_MAX_SOURCE_BYTES:
            return AgentRunChatResult(
                agent_request_id=request.id,
                execution_id=execution.id,
                execution_status=execution.status,
                available=False,
                unavailable_reason="TOO_LARGE",
                tool_name=tool_name,
                display_items=[],
                summary_text="저장된 결과가 안전한 조회 한도를 초과합니다.",
                truncated=True,
                steps=step_statuses,
            )

        structured = inline.get("structured_content")
        if isinstance(structured, dict) and _is_factory_runtime_wrapper(structured):
            http_status = structured.get("http_status")
            if (
                structured.get("ok") is not True
                or type(http_status) is not int
                or not 200 <= http_status < 300
            ):
                return AgentRunChatResult(
                    agent_request_id=request.id,
                    execution_id=execution.id,
                    execution_status=execution.status,
                    available=False,
                    unavailable_reason="UPSTREAM_FAILED",
                    tool_name=tool_name,
                    display_items=[],
                    summary_text="외부 조회가 실패하여 결과를 표시하지 않습니다.",
                    truncated=False,
                    steps=step_statuses,
                )

        output_schema = await self._output_schema(step.mcp_tool_version_id)
        if output_schema is not None:
            schema_payload = _schema_validation_payload(structured)
            # Re-validate display candidate against ToolVersion.output_schema.
            # Fail closed: do not show structured payload when invalid.
            synthetic = NormalizedToolResult(
                protocol_success=True,
                tool_error=False,
                content=[],
                structured_content=schema_payload
                if isinstance(schema_payload, (dict, list))
                else None,
            )
            validation = validate_tool_result(synthetic, output_schema=output_schema)
            if not validation.ok:
                return AgentRunChatResult(
                    agent_request_id=request.id,
                    execution_id=execution.id,
                    execution_status=execution.status,
                    available=False,
                    unavailable_reason="SCHEMA_INVALID",
                    tool_name=tool_name,
                    display_items=[],
                    summary_text="Tool 응답이 스키마와 맞지 않아 표시하지 않습니다.",
                    truncated=False,
                    steps=step_statuses,
                )

        # Preserve the existing allowlisted pets compatibility path. Generic
        # evidence is independently schema-projected with sensitive keys omitted,
        # instead of applying audit's all-or-nothing size limit to business data.
        pets = _project_pets(sanitize_audit_value(structured))
        schema_evidence, evidence_truncated = _bounded_schema_evidence(
            _schema_validation_payload(structured), output_schema,
        )

        # Prefer the existing pet display cards. Other MCP Tool payloads are
        # eligible only when their declared output schema was re-validated and
        # yielded a bounded, sensitive-key-filtered structured projection.
        # Never substitute unstructured Tool content or transport status text.
        if not pets and schema_evidence is None:
            return AgentRunChatResult(
                agent_request_id=request.id,
                execution_id=execution.id,
                execution_status=execution.status,
                available=False,
                unavailable_reason="NO_SAFE_PROJECTION",
                tool_name=tool_name,
                display_items=[],
                summary_text=(
                    "실행은 완료됐지만 채팅에 안전하게 표시할 수 있는 "
                    "조회 항목이 없습니다."
                ),
                truncated=evidence_truncated,
                steps=step_statuses,
            )

        summary = (
            f"{tool_name or '조회'} 결과 {len(pets)}건을 가져왔습니다."
            if pets
            else f"{tool_name or '조회'}에서 검증된 구조화 결과를 받았습니다."
        )
        if evidence_truncated:
            summary += " 답변에는 제한된 일부 근거만 사용됩니다."
        return AgentRunChatResult(
            agent_request_id=request.id,
            execution_id=execution.id,
            execution_status=execution.status,
            available=True,
            unavailable_reason=None,
            tool_name=tool_name,
            display_items=pets or [],
            summary_text=summary,
            truncated=evidence_truncated,
            steps=step_statuses,
            safe_evidence=schema_evidence,
            result_details=(
                _public_result_details(_schema_validation_payload(structured), output_schema)
                if execution.source_type == "AGENT_REQUEST" else []
            ),
        )

    async def _latest_owned_execution(
        self,
        *,
        agent_request_id: uuid.UUID,
        requester_id: uuid.UUID,
    ) -> Execution | None:
        stmt = (
            select(Execution)
            .where(
                Execution.agent_request_id == agent_request_id,
                Execution.requester_id == requester_id,
            )
            .order_by(Execution.requested_at.desc())
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none()

    async def _response_tool_step(self, execution: Execution) -> ExecutionStep | None:
        """Prefer Plan completion.response_step_ids; else first TOOL by sequence."""
        preferred_keys: list[str] = []
        try:
            plan = ExecutionPlanV1.model_validate(execution.plan_snapshot)
            preferred_keys = [
                sid for sid in plan.completion.response_step_ids if isinstance(sid, str)
            ]
        except Exception:
            preferred_keys = []

        steps = await self._list_tool_steps(execution.id)
        if not steps:
            return None
        by_key = {s.step_key: s for s in steps}
        for key in preferred_keys:
            step = by_key.get(key)
            if step is not None:
                return step
        return steps[0]

    async def _list_tool_steps(self, execution_id: uuid.UUID) -> list[ExecutionStep]:
        stmt = (
            select(ExecutionStep)
            .where(
                ExecutionStep.execution_id == execution_id,
                ExecutionStep.step_type == "TOOL",
            )
            .order_by(ExecutionStep.sequence_hint.asc(), ExecutionStep.step_key.asc())
        )
        return list((await self._session.execute(stmt)).scalars().all())

    async def _tool_step_statuses(
        self, execution: Execution
    ) -> list[ChatStepStatus]:
        steps = await self._list_tool_steps(execution.id)
        out: list[ChatStepStatus] = []
        for step in steps:
            tool_name = await self._tool_display_name(step.mcp_tool_version_id)
            out.append(
                ChatStepStatus(
                    step_key=step.step_key,
                    status=step.status,
                    tool_name=tool_name,
                )
            )
        return out

    async def _tool_display_name(
        self, tool_version_id: uuid.UUID | None
    ) -> str | None:
        if tool_version_id is None:
            return None
        row = (
            await self._session.execute(
                select(MCPTool.display_name, MCPTool.remote_name)
                .join(MCPToolVersion, MCPToolVersion.mcp_tool_id == MCPTool.id)
                .where(MCPToolVersion.id == tool_version_id)
            )
        ).first()
        if row is None:
            return None
        return row[0] or row[1]

    async def _output_schema(self, tool_version_id: uuid.UUID | None) -> Any:
        if tool_version_id is None:
            return None
        version = await self._session.get(MCPToolVersion, tool_version_id)
        if version is None:
            return None
        return version.output_schema

    @staticmethod
    def _status_summary(status: str) -> str:
        labels = {
            "CREATED": "실행이 생성되었습니다.",
            "QUEUED": "실행 대기열에 있습니다.",
            "RUNNING": "실행이 진행 중입니다.",
            "WAITING_INPUT": "실행 중 추가 입력이 필요합니다.",
            "WAITING_APPROVAL": "실행을 계속하려면 승인이 필요합니다.",
            "CANCEL_REQUESTED": "실행 취소가 요청되었습니다.",
        }
        return labels.get(status, f"실행 상태: {status}")

    @staticmethod
    def _failure_summary(execution: Execution) -> str:
        code = execution.error_code
        if code == "APPROVAL_REJECTED":
            return "승인이 거절되어 실행이 종료되었습니다."
        if code == "APPROVAL_EXPIRED":
            return "승인 기한이 지나 실행이 종료되었습니다."
        if execution.status == "CANCELLED":
            return "실행이 취소되었습니다."
        if execution.status == "TIMED_OUT":
            return "실행 시간이 초과되었습니다."
        if code:
            return f"실행에 실패했습니다. ({code})"
        return "실행에 실패했습니다."
