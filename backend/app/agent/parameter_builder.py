"""Deterministic Parameter Builder for AgentRequest BUILDING_PARAMETERS.

Internal Agent Runtime only. Does not call Plan Generator, Execution,
MCP tools/call, LLM, or SecretResolver.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.sanitize import _is_sensitive_key
from app.core.errors import AppError
from app.domain.enums import (
    AgentRequestStatus,
    AgentToolGrantEffect,
    BindingKind,
    ClarificationRequestType,
    ParameterProvenance,
    RiskClass,
    ToolVersionValidationStatus,
)
from app.models.conversation import AgentRequest
from app.repositories.agent_request import AgentRequestRepository
from app.repositories.agent_tool_grant import AgentToolGrantRepository
from app.repositories.clarification_request import ClarificationRequestRepository
from app.repositories.mcp_tool import MCPToolRepository
from app.repositories.mcp_tool_policy import MCPToolPolicyRepository
from app.repositories.parameter_build import ParameterBuildRepository
from app.repositories.tool_selection import ToolSelectionRepository
from app.schemas.parameter_binding import (
    LiteralBindingValue,
    ParameterBinding,
    SecretRefBindingValue,
)
from app.schemas.structured_request import (
    STRUCTURED_REQUEST_SCHEMA_VERSION,
    StructuredRequestEntity,
    StructuredRequestV1,
)
from app.services.agent_request import AgentRequestService

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class ParameterBuildOutcome:
    """Internal builder outcome — not a Domain enum."""

    is_complete: bool
    tool_version_id: UUID | None
    bindings: dict[str, ParameterBinding]
    missing_fields: list[str]
    agent_request_status: AgentRequestStatus


class ParameterBuilderService:
    """BUILDING_PARAMETERS → PLANNING | WAITING_INPUT | FAILED."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._requests = AgentRequestRepository(session)
        self._request_service = AgentRequestService(session)
        self._selections = ToolSelectionRepository(session)
        self._tools = MCPToolRepository(session)
        self._policies = MCPToolPolicyRepository(session)
        self._grants = AgentToolGrantRepository(session)
        self._parameter_builds = ParameterBuildRepository(session)
        self._clarifications = ClarificationRequestRepository(session)

    async def build(self, *, agent_request_id: UUID) -> ParameterBuildOutcome:
        request = await self._requests.get(agent_request_id)
        if request is None:
            raise AppError(
                code="NOT_FOUND",
                message="AgentRequest를 찾을 수 없습니다.",
                status_code=404,
            )
        if request.status != AgentRequestStatus.BUILDING_PARAMETERS.value:
            raise AppError(
                code="RESOURCE_CONFLICT",
                message="Parameter Builder는 BUILDING_PARAMETERS 상태에서만 시작할 수 있습니다.",
                status_code=409,
            )

        try:
            return await self._build_locked(request)
        except AppError:
            raise
        except Exception:
            await self._fail_from(
                agent_request_id,
                expected=AgentRequestStatus.BUILDING_PARAMETERS,
            )
            raise

    async def _build_locked(self, request: AgentRequest) -> ParameterBuildOutcome:
        open_clarification = await self._clarifications.get_open_for_agent_request(
            request.id
        )
        if (
            open_clarification is not None
            and open_clarification.request_type
            == ClarificationRequestType.MISSING_PARAMETER.value
        ):
            await self._fail_and_raise(
                request.id,
                message=(
                    "BUILDING_PARAMETERS 상태에 기존 OPEN MISSING_PARAMETER "
                    "clarification이 남아 있습니다."
                ),
            )

        run = await self._selections.get_latest_for_agent_request(request.id)
        if (
            run is None
            or run.agent_request_id != request.id
            or run.agent_version_id != request.agent_version_id
            or run.selected_tool_version_id is None
        ):
            await self._fail_and_raise(
                request.id,
                message=(
                    "latest ToolSelectionRun 또는 selected_tool_version_id를 "
                    "복구할 수 없습니다."
                ),
            )

        candidates = await self._selections.list_candidates_for_run(run.id)
        selected_candidate = next(
            (c for c in candidates if c.tool_version_id == run.selected_tool_version_id),
            None,
        )
        if selected_candidate is None:
            await self._fail_and_raise(
                request.id,
                message=(
                    "selected_tool_version_id가 ToolSelection candidate "
                    "evidence에 없습니다."
                ),
            )

        tool_version = await self._tools.get_version(run.selected_tool_version_id)
        if tool_version is None:
            await self._fail_and_raise(
                request.id,
                message="selected ToolVersion을 찾을 수 없습니다.",
            )
        if tool_version.validation_status != ToolVersionValidationStatus.VALID.value:
            await self._fail_and_raise(
                request.id,
                message="selected ToolVersion이 VALID가 아닙니다.",
            )

        grants = await self._grants.list_for_version(request.agent_version_id)
        grant = next(
            (g for g in grants if g.mcp_tool_id == tool_version.mcp_tool_id),
            None,
        )
        if grant is None or grant.effect != AgentToolGrantEffect.ALLOW.value:
            await self._fail_and_raise(
                request.id,
                message="selected Tool에 대한 ALLOW AgentToolGrant가 없습니다.",
                code="FORBIDDEN",
                status_code=403,
            )

        if grant.parameter_constraints is not None:
            await self._fail_and_raise(
                request.id,
                message=(
                    "parameter_constraints semantics가 정의되기 전까지 "
                    "non-null constraint는 fail closed합니다."
                ),
            )

        try:
            structured = self._load_structured_request(request)
        except AppError:
            await self._fail_and_raise(
                request.id,
                message="structured_request 재검증에 실패했습니다.",
            )

        try:
            properties, required = _validate_input_schema(tool_version.input_schema)
        except ValueError:
            await self._fail_and_raise(
                request.id,
                message="Tool input_schema가 손상되었습니다.",
            )

        bindings, missing_fields = _map_entities_to_bindings(
            entities=list(structured.entities),
            properties=properties,
            required=required,
        )
        # Recover a narrowly supported documentation search query without
        # another LLM call or a full raw-request fallback. Existing bindings win.
        if (
            selected_candidate.risk_class == RiskClass.READ_ONLY.value
            and set(properties) == {"query"}
            and not bindings
        ):
            tool = await self._tools.get(tool_version.mcp_tool_id)
            if (
                tool is not None
                and tool.status == "ACTIVE"
                and tool.current_version_id == tool_version.id
                and tool.remote_name == "microsoft_docs_search"
            ):
                policy = await self._policies.get_by_tool_id(tool.id)
                if policy is not None and policy.risk_class == RiskClass.READ_ONLY.value:
                    query = _compose_docs_search_query(
                        structured=structured,
                        raw_request_text=request.raw_request_text,
                        input_schema=tool_version.input_schema,
                        allow_literal_clause_recovery=True,
                    )
                    if query is not None:
                        bindings["query"] = ParameterBinding(
                            provenance=ParameterProvenance.MODEL_DERIVED,
                            binding=LiteralBindingValue(
                                kind=BindingKind.LITERAL, value=query
                            ),
                        )
                        missing_fields = [name for name in missing_fields if name != "query"]
                        used_literal_clause = any(
                            isinstance(entity.value, str)
                            and entity.value.strip().casefold()
                            not in request.raw_request_text.casefold()
                            for entity in structured.entities
                        )
                        logger.info(
                            "parameter_builder docs_query_composed agent_request_id=%s "
                            "tool_version_id=%s entity_count=%s mode=%s",
                            request.id, tool_version.id, len(structured.entities),
                            "literal_clause" if used_literal_clause else "entities",
                        )
        # A schema-optional search/filter can still be essential to this
        # particular request. Never guess its value or change the Tool schema.
        guarded_field = _unresolved_single_text_input(
            entities=list(structured.entities),
            properties=properties,
            required=required,
            bindings=bindings,
            risk_class=selected_candidate.risk_class,
        )
        if guarded_field is not None:
            bindings.pop(guarded_field, None)
            if guarded_field not in missing_fields:
                missing_fields.append(guarded_field)
        is_complete = len(missing_fields) == 0
        bindings_snapshot = {
            name: binding.model_dump(mode="json") for name, binding in bindings.items()
        }
        input_schema_snapshot = (
            dict(tool_version.input_schema)
            if isinstance(tool_version.input_schema, dict)
            else tool_version.input_schema
        )

        agent_request_id = request.id
        try:
            if is_complete:
                await self._parameter_builds.create(
                    agent_request_id=agent_request_id,
                    tool_selection_run_id=run.id,
                    tool_version_id=tool_version.id,
                    input_schema_snapshot=input_schema_snapshot,
                    parameter_constraints_snapshot=None,
                    bindings_snapshot=bindings_snapshot,
                    missing_fields=[],
                    is_complete=True,
                )
                await self._request_service.compare_and_set_status(
                    agent_request_id,
                    expected_statuses=[AgentRequestStatus.BUILDING_PARAMETERS],
                    new_status=AgentRequestStatus.PLANNING,
                    set_completed_at=False,
                    completed_at=None,
                    extra_values={"missing_fields": []},
                )
                await self._session.commit()
                logger.info(
                    "parameter_builder complete agent_request_id=%s tool_version_id=%s "
                    "parameter_count=%s missing_count=0 is_complete=true",
                    agent_request_id,
                    tool_version.id,
                    len(bindings),
                )
                return ParameterBuildOutcome(
                    is_complete=True,
                    tool_version_id=tool_version.id,
                    bindings=bindings,
                    missing_fields=[],
                    agent_request_status=AgentRequestStatus.PLANNING,
                )

            question_schema = _project_missing_question_schema(
                properties, missing_fields
            )
            if guarded_field is not None:
                question_schema["properties"][guarded_field] = {
                    **question_schema["properties"][guarded_field],
                    "pattern": r"\S",
                }
            prompt_text = f"추가 입력이 필요합니다: {', '.join(missing_fields)}"
            await self._parameter_builds.create(
                agent_request_id=agent_request_id,
                tool_selection_run_id=run.id,
                tool_version_id=tool_version.id,
                input_schema_snapshot=input_schema_snapshot,
                parameter_constraints_snapshot=None,
                bindings_snapshot=bindings_snapshot,
                missing_fields=list(missing_fields),
                is_complete=False,
            )
            await self._clarifications.create_open(
                agent_request_id=agent_request_id,
                request_type=ClarificationRequestType.MISSING_PARAMETER.value,
                question_schema=question_schema,
                prompt_text=prompt_text,
                expires_at=None,
            )
            await self._request_service.compare_and_set_status(
                agent_request_id,
                expected_statuses=[AgentRequestStatus.BUILDING_PARAMETERS],
                new_status=AgentRequestStatus.WAITING_INPUT,
                set_completed_at=False,
                completed_at=None,
                extra_values={"missing_fields": list(missing_fields)},
            )
            await self._session.commit()
            logger.info(
                "parameter_builder waiting_input agent_request_id=%s tool_version_id=%s "
                "parameter_count=%s missing_count=%s is_complete=false",
                agent_request_id,
                tool_version.id,
                len(bindings),
                len(missing_fields),
            )
            return ParameterBuildOutcome(
                is_complete=False,
                tool_version_id=tool_version.id,
                bindings=bindings,
                missing_fields=list(missing_fields),
                agent_request_status=AgentRequestStatus.WAITING_INPUT,
            )
        except AppError as exc:
            await self._session.rollback()
            if exc.code == "RESOURCE_CONFLICT":
                logger.info(
                    "parameter_builder commit_cas_miss agent_request_id=%s",
                    agent_request_id,
                )
            raise
        except Exception:
            await self._session.rollback()
            raise

    def _load_structured_request(self, request: AgentRequest) -> StructuredRequestV1:
        if request.structured_request_version != STRUCTURED_REQUEST_SCHEMA_VERSION:
            raise AppError(
                code="INTERNAL_ERROR",
                message="structured_request_version이 지원되지 않습니다.",
                status_code=500,
            )
        if not isinstance(request.structured_request, dict):
            raise AppError(
                code="INTERNAL_ERROR",
                message="structured_request가 없습니다.",
                status_code=500,
            )
        try:
            return StructuredRequestV1.model_validate(request.structured_request)
        except Exception as exc:
            raise AppError(
                code="INTERNAL_ERROR",
                message="structured_request 재검증에 실패했습니다.",
                status_code=500,
            ) from exc

    async def _fail_and_raise(
        self,
        agent_request_id: UUID,
        *,
        message: str,
        code: str = "INTERNAL_ERROR",
        status_code: int = 500,
    ) -> None:
        logger.warning(
            "parameter_builder failed agent_request_id=%s reason=%s",
            agent_request_id,
            message,
        )
        await self._fail_from(
            agent_request_id,
            expected=AgentRequestStatus.BUILDING_PARAMETERS,
        )
        raise AppError(code=code, message=message, status_code=status_code)

    async def _fail_from(
        self,
        agent_request_id: UUID,
        *,
        expected: AgentRequestStatus,
    ) -> None:
        """Best-effort FAILED transition. Never masks the caller's original exception."""
        try:
            await self._request_service.compare_and_set_status(
                agent_request_id,
                expected_statuses=[expected],
                new_status=AgentRequestStatus.FAILED,
                set_completed_at=True,
                completed_at=datetime.now(UTC),
            )
            await self._session.commit()
        except AppError as exc:
            if exc.code == "RESOURCE_CONFLICT":
                logger.info(
                    "parameter_builder fail_cas_miss agent_request_id=%s expected=%s",
                    agent_request_id,
                    expected.value,
                )
                try:
                    await self._session.rollback()
                except Exception:
                    logger.exception(
                        "parameter_builder fail_cas_miss rollback failed "
                        "agent_request_id=%s",
                        agent_request_id,
                    )
                return
            logger.exception(
                "parameter_builder fail_from app_error agent_request_id=%s code=%s",
                agent_request_id,
                exc.code,
            )
            try:
                await self._session.rollback()
            except Exception:
                logger.exception(
                    "parameter_builder fail_from rollback failed agent_request_id=%s",
                    agent_request_id,
                )
        except Exception:
            logger.exception(
                "parameter_builder fail_from unexpected agent_request_id=%s",
                agent_request_id,
            )
            try:
                await self._session.rollback()
            except Exception:
                logger.exception(
                    "parameter_builder fail_from rollback failed agent_request_id=%s",
                    agent_request_id,
                )


def _validate_input_schema(input_schema: Any) -> tuple[dict[str, Any], list[str]]:
    if not isinstance(input_schema, dict):
        raise ValueError("input_schema must be object")
    schema_type = input_schema.get("type")
    if schema_type is not None and schema_type != "object":
        raise ValueError("input_schema.type must be object when present")

    properties_raw = input_schema.get("properties")
    if properties_raw is None:
        properties: dict[str, Any] = {}
    elif isinstance(properties_raw, dict):
        properties = properties_raw
    else:
        raise ValueError("input_schema.properties must be object when present")

    # Fail closed on normalized property-name collisions before entity matching.
    # Normalize is lookup-only; exact Tool property names are preserved as keys.
    normalized_properties: dict[str, str] = {}
    for prop_name in properties:
        if not isinstance(prop_name, str):
            raise ValueError("input_schema property names must be strings")
        normalized = _normalize_name(prop_name)
        if not normalized:
            raise ValueError(
                f"input_schema property name {prop_name!r} is empty after normalize"
            )
        previous = normalized_properties.get(normalized)
        if previous is not None and previous != prop_name:
            raise ValueError(
                "input_schema properties collide after normalize: "
                f"{previous!r} and {prop_name!r}"
            )
        normalized_properties[normalized] = prop_name

    required_raw = input_schema.get("required")
    if required_raw is None:
        required: list[str] = []
    elif isinstance(required_raw, list):
        required = []
        seen: set[str] = set()
        for item in required_raw:
            if not isinstance(item, str) or not item.strip():
                raise ValueError("required items must be non-empty strings")
            if item in seen:
                raise ValueError("required items must be unique")
            seen.add(item)
            required.append(item)
    else:
        raise ValueError("input_schema.required must be string array when present")

    for name in required:
        if name not in properties:
            raise ValueError(f"required field {name!r} missing from properties")

    return properties, required


def _normalize_name(name: str) -> str:
    return name.strip().casefold()


def _map_entities_to_bindings(
    *,
    entities: list[StructuredRequestEntity],
    properties: dict[str, Any],
    required: list[str],
) -> tuple[dict[str, ParameterBinding], list[str]]:
    # Safe: uniqueness already enforced in _validate_input_schema.
    property_by_norm: dict[str, str] = {
        _normalize_name(prop_name): prop_name for prop_name in properties
    }

    buckets: dict[str, list[StructuredRequestEntity]] = {
        name: [] for name in properties
    }
    for entity in entities:
        matched = property_by_norm.get(_normalize_name(entity.name))
        if matched is None:
            continue
        buckets[matched].append(entity)

    bindings: dict[str, ParameterBinding] = {}
    missing: list[str] = []

    for prop_name in properties:
        matched_entities = buckets[prop_name]
        if not matched_entities:
            if prop_name in required:
                missing.append(prop_name)
            continue

        if len(matched_entities) > 1:
            missing.append(prop_name)
            continue

        entity = matched_entities[0]
        provenance = ParameterProvenance(entity.source)
        if provenance == ParameterProvenance.SECRET_REFERENCE:
            secret_id = _parse_secret_id(entity.value)
            if secret_id is None:
                missing.append(prop_name)
                continue
            bindings[prop_name] = ParameterBinding(
                provenance=provenance,
                binding=SecretRefBindingValue(
                    kind=BindingKind.SECRET_REF,
                    secret_id=secret_id,
                ),
            )
        else:
            bindings[prop_name] = ParameterBinding(
                provenance=provenance,
                binding=LiteralBindingValue(
                    kind=BindingKind.LITERAL,
                    value=entity.value,
                ),
            )

    deduped: list[str] = []
    seen_missing: set[str] = set()
    for name in missing:
        if name not in seen_missing:
            seen_missing.add(name)
            deduped.append(name)
    return bindings, deduped


# Deliberately narrow documentation-search contract. Do not treat arbitrary
# query-shaped tool inputs or arbitrary analyzer entities as external search text.
_DOCS_QUERY_ENTITY_NAMES = frozenset({
    "os_version", "feature", "documentation_type", "product", "topic",
    "platform", "technology", "version", "keyword", "keywords",
})
_DOCS_QUERY_SAFE_SCHEMA_KEYS = frozenset({
    "type", "description", "title", "default", "minLength", "maxLength",
})
_DOCS_QUERY_SAFE_ROOT_KEYS = frozenset({
    "type", "properties", "required", "additionalProperties",
    "description", "title", "$schema",
})
_DOCS_QUERY_UNSAFE = re.compile(
    r"(?i)(?:https?://|www\.|@|[\x00-\x1f\x7f]|"
    r"\b(?:password|passwd|secret|token|credential|authorization|bearer|"
    r"api[_ -]?key|private[_ -]?key|cookie)\b|"
    r"[A-Za-z0-9_-]{32,}|\[REDACTED\]|\[TRUNCATED\])"
)


# An explicit Korean document-search clause, not a generic raw-request fallback.
# Only the search object is exported; the source and output instruction are
# excluded. Fullmatch prevents dropping additional actions or constraints.
_DOCS_LITERAL_CLAUSE = re.compile(
    r"(?i)(?:Microsoft|마이크로소프트) +공식 +문서에서 +"
    r"(?P<query>[A-Za-z0-9가-힣][A-Za-z0-9가-힣 ._+-]{0,239}?)"
    r"(?:을|를) +검색(?:해 *(?:줘|주세요)|해주세요|하고 +"
    r"(?:(?:주요 +)?(?:설치|설정|사용|구성|업데이트|문제 해결) +절차와 +)?"
    r"참고 +문서 +주소를 +알려 *(?:줘|주세요))[.!]?"
)
_DOCS_LITERAL_SENSITIVE = re.compile(
    r"비밀번호|패스워드|인증정보|인증키|접근키|비밀키|개인정보|"
    r"주민등록|계좌번호|카드번호|전화번호|휴대폰|휴대전화|연락처|"
    r"이메일|여권번호|인증코드|토큰|쿠키|"
    r"(?i:[a-z0-9-]+\.[a-z]{2,63}\b)|"
    r"(?<!\d)\d{6,}(?!\d)|(?<!\d)\d{2,4}[- ]\d{2,4}[- ]\d{3,4}(?!\d)"
)
_DOCS_LITERAL_ACTION = re.compile(
    r"(?:검색|조회|삭제|수정|변경|생성|전송|실행|등록|설치|중지|시작)"
    r"(?:하고|한 +후|한 +다음|해 *줘|해 *주세요|하라)|그리고|그런 +다음"
)


def _recover_literal_docs_clause(
    raw_request_text: str, literal_values: list[str],
) -> str | None:
    """Recover an exact search object, never reconstruct a translated entity."""
    match = _DOCS_LITERAL_CLAUSE.fullmatch(raw_request_text)
    if match is None or _DOCS_LITERAL_SENSITIVE.search(raw_request_text):
        return None
    query = match.group("query")
    if _DOCS_LITERAL_ACTION.search(query):
        return None
    # Require a surviving grounded entity within the extracted search object.
    # No translated or ungrounded entity is used to create the query.
    if not any(value.casefold() in query.casefold() for value in literal_values):
        return None
    return query


def _compose_docs_search_query(
    *,
    structured: StructuredRequestV1,
    raw_request_text: str,
    input_schema: Any,
    allow_literal_clause_recovery: bool = False,
) -> str | None:
    """Compose only literal, user-supplied documentation search terms.

    All existing schema, provenance, risk and sensitive-text checks apply.
    The optional recovery is enabled only behind the live docs-tool guard:
    when explicit strings were paraphrased, recover a narrowly recognized
    original search clause, not the ungrounded values or full raw request.
    """
    if (
        structured.request_text != raw_request_text
        or structured.needs_clarification
        or any(hint != RiskClass.READ_ONLY for hint in structured.risk_hints)
        or not isinstance(input_schema, dict)
        or set(input_schema) - _DOCS_QUERY_SAFE_ROOT_KEYS
        or input_schema.get("type") not in (None, "object")
        or input_schema.get("required", []) not in ([], ["query"])
        or not 2 <= len(structured.entities) <= 5
    ):
        return None
    props = input_schema.get("properties")
    if not isinstance(props, dict) or set(props) != {"query"}:
        return None
    schema = props["query"]
    if (
        not isinstance(schema, dict)
        or set(schema) - _DOCS_QUERY_SAFE_SCHEMA_KEYS
        or schema.get("type") != "string"
        or schema.get("default") not in (None, "")
    ):
        return None
    # Reject suspicious original text rather than forwarding part of a
    # credential-bearing request merely because an entity had an allowed name.
    if _DOCS_QUERY_UNSAFE.search(raw_request_text):
        return None
    names: set[str] = set()
    values: list[str] = []
    has_ungrounded_value = False
    raw_cf = raw_request_text.casefold()
    for entity in structured.entities:
        name = _normalize_name(entity.name)
        value = entity.value
        if (
            name not in _DOCS_QUERY_ENTITY_NAMES
            or name in names
            or entity.source != ParameterProvenance.USER_EXPLICIT
            or not isinstance(value, str)
        ):
            return None
        value = value.strip()
        if (
            not 1 <= len(value) <= 100
            or not value.isprintable()
            or _DOCS_QUERY_UNSAFE.search(value)
        ):
            return None
        names.add(name)
        if value.casefold() not in raw_cf:
            has_ungrounded_value = True
            continue
        if not any(value.casefold() == seen.casefold() for seen in values):
            values.append(value)
    if has_ungrounded_value:
        if not allow_literal_clause_recovery or RiskClass.READ_ONLY not in structured.risk_hints:
            return None
        query = _recover_literal_docs_clause(raw_request_text, values)
        if query is None:
            return None
    else:
        if len(values) < 2:
            return None
        query = " ".join(values)
    minimum = schema.get("minLength", 0)
    maximum = schema.get("maxLength", 240)
    if (
        type(minimum) is not int
        or type(maximum) is not int
        or not 0 <= minimum <= len(query) <= min(maximum, 240)
    ):
        return None
    return query


def _unresolved_single_text_input(
    *,
    entities: list[StructuredRequestEntity],
    properties: dict[str, Any],
    required: list[str],
    bindings: dict[str, ParameterBinding],
    risk_class: str,
) -> str | None:
    """Conservative per-request guard, not a new required-input schema rule.

    Only a READ_ONLY candidate with one optional, non-sensitive string input,
    no meaningful default, and explicit unresolved text evidence is eligible.
    Do not infer which of multiple optional filters the user intended.
    """
    if risk_class != RiskClass.READ_ONLY.value or required or len(properties) != 1:
        return None
    name, schema = next(iter(properties.items()))
    if (
        _is_sensitive_key(name)
        or not isinstance(schema, dict)
        or schema.get("type") != "string"
        or schema.get("default") not in (None, "")
        or schema.get("pattern") not in (None, r"\S")
    ):
        return None
    # Keep secret references and their existing clarification semantics intact.
    matching = [
        e for e in entities if _normalize_name(e.name) == _normalize_name(name)
    ]
    if any(e.source == ParameterProvenance.SECRET_REFERENCE for e in matching):
        return None
    existing = bindings.get(name)
    if existing is not None:
        binding = existing.binding
        if not isinstance(binding, LiteralBindingValue):
            return None
        if isinstance(binding.value, str) and binding.value.strip():
            return None
    # A directly named invalid explicit/confirmed input also needs correction.
    if any(
        e.source in (
            ParameterProvenance.USER_EXPLICIT,
            ParameterProvenance.CONVERSATION_CONFIRMED,
        )
        for e in matching
    ):
        return name
    if any(
        e.source == ParameterProvenance.USER_EXPLICIT
        and not _is_sensitive_key(e.name)
        and isinstance(e.value, str)
        and bool(e.value.strip())
        for e in entities
        if _normalize_name(e.name) != _normalize_name(name)
    ):
        return name
    return None


def _parse_secret_id(value: Any) -> UUID | None:
    if isinstance(value, UUID):
        return value
    if isinstance(value, str):
        try:
            return UUID(value)
        except ValueError:
            return None
    return None


def _project_missing_question_schema(
    properties: dict[str, Any],
    missing_fields: list[str],
) -> dict[str, Any]:
    projected: dict[str, Any] = {}
    for name in missing_fields:
        prop_schema = properties.get(name)
        if isinstance(prop_schema, dict):
            projected[name] = prop_schema
        else:
            projected[name] = {"type": "string"}
    return {
        "type": "object",
        "properties": projected,
        "required": list(missing_fields),
        "additionalProperties": False,
    }
