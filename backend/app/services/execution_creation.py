"""Create Execution CREATED from READY AgentRequest (docs/04/05 foundation).

Stops at CREATED. No queue / Celery / Outbox / ApprovalRequest / SecretResolver / MCP.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.agent.plan_validator import _literal_matches_type
from app.agent.sequential_readonly_pair import (
    AGENT_REQUEST_SEQUENTIAL_POLICY_SCHEMA,
    DETERMINISTIC_TOOL_STEP_ID_2,
    companion_literal_matches_explicit_id,
    companion_param_json_type,
    is_safe_readonly_policy,
)
from app.core.errors import AppError
from app.domain.enums import (
    AgentRequestStatus,
    AuthorableStepType,
    BindingKind,
    ExecutionSourceType,
)
from app.execution.materialize import (
    ExecutionMaterializeParams,
    ExecutionPlanMaterializer,
)
from app.execution.runtime_preflight import (
    assert_answered_plan_confirmation,
    assert_current_tool_executable,
)
from app.repositories.agent_request import AgentRequestRepository
from app.repositories.agent_version import AgentVersionRepository
from app.repositories.execution import ExecutionRepository
from app.repositories.idempotency import IdempotencyRepository
from app.repositories.mcp_tool import MCPToolRepository
from app.repositories.parameter_build import ParameterBuildRepository
from app.repositories.plan_generation import PlanGenerationRepository
from app.repositories.plan_validation import PlanValidationRepository
from app.schemas.execution import AgentRequestExecutionCreateResult
from app.schemas.execution_plan import (
    DETERMINISTIC_TOOL_STEP_ID,
    EXECUTION_PLAN_SCHEMA_VERSION,
    ExecutionPlanV1,
    ToolStepConfigV1,
    compute_plan_hash,
    parse_complex_tool_step_config,
)
from app.schemas.parameter_binding import ParameterBuildSnapshot
from app.schemas.plan_binding import PlanLiteralBinding, PlanStepOutputBinding
from app.schemas.structured_request import (
    STRUCTURED_REQUEST_SCHEMA_VERSION,
    StructuredRequestV1,
)

logger = logging.getLogger(__name__)

_OPERATION_SCOPE = "AGENT_REQUEST_EXECUTION_CREATE_V1"
_TRIGGER_USER = "USER"
_RESOURCE_EXECUTION = "EXECUTION"
_IDEMPOTENCY_KEY_MAX_LEN = 128
_IDEMPOTENCY_PK_NAME = "pk_api_idempotency_records"


@dataclass(frozen=True, slots=True)
class ExecutionCreationOutcome:
    result: AgentRequestExecutionCreateResult
    http_status: int
    replayed: bool


def _request_hash(agent_request_id: uuid.UUID) -> str:
    payload = {
        "agent_request_id": str(agent_request_id),
        "source_type": ExecutionSourceType.AGENT_REQUEST.value,
        "trigger_type": _TRIGGER_USER,
    }
    raw = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _semantic_equal(left: Any, right: Any) -> bool:
    return json.loads(json.dumps(left, sort_keys=True, default=str)) == json.loads(
        json.dumps(right, sort_keys=True, default=str)
    )


def _constraint_name(exc: IntegrityError) -> str | None:
    orig = getattr(exc, "orig", None)
    if orig is None:
        return None
    diag = getattr(orig, "diag", None)
    name = getattr(diag, "constraint_name", None) if diag is not None else None
    if name:
        return str(name)
    name = getattr(orig, "constraint_name", None)
    return str(name) if name else None


def _is_idempotency_pk_violation(exc: IntegrityError) -> bool:
    """True only for api_idempotency_records composite PK collisions.

    Other UNIQUE violations must propagate unchanged.
    """
    name = _constraint_name(exc)
    if name == _IDEMPOTENCY_PK_NAME:
        return True

    orig = getattr(exc, "orig", None)
    msg = str(orig if orig is not None else exc)
    if _IDEMPOTENCY_PK_NAME in msg:
        return True

    # SQLite create_all fallback (no named PK constraint): table+PK columns.
    lower = msg.lower()
    if (
        "unique constraint failed" in lower
        and "api_idempotency_records" in lower
        and "idempotency_key" in lower
    ):
        return True
    return False


class ExecutionCreationService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._requests = AgentRequestRepository(session)
        self._versions = AgentVersionRepository(session)
        self._validations = PlanValidationRepository(session)
        self._plans = PlanGenerationRepository(session)
        self._builds = ParameterBuildRepository(session)
        self._tools = MCPToolRepository(session)
        self._executions = ExecutionRepository(session)
        self._idempotency = IdempotencyRepository(session)

    async def create_from_agent_request(
        self,
        *,
        agent_request_id: uuid.UUID,
        requester_id: uuid.UUID,
        idempotency_key: str,
    ) -> ExecutionCreationOutcome:
        key = idempotency_key.strip()
        if not key:
            raise AppError(
                code="VALIDATION_ERROR",
                message="Idempotency-Key must be a non-empty string.",
                status_code=400,
            )
        if len(key) > _IDEMPOTENCY_KEY_MAX_LEN:
            raise AppError(
                code="VALIDATION_ERROR",
                message=(
                    f"Idempotency-Key must be at most "
                    f"{_IDEMPOTENCY_KEY_MAX_LEN} characters."
                ),
                status_code=400,
            )

        request = await self._requests.get(agent_request_id)
        if request is None:
            raise AppError(
                code="NOT_FOUND",
                message="AgentRequest를 찾을 수 없습니다.",
                status_code=404,
            )
        if request.requester_id != requester_id:
            raise AppError(
                code="FORBIDDEN",
                message="AgentRequest requester만 Execution을 생성할 수 있습니다.",
                status_code=403,
            )

        principal_key = str(requester_id)
        req_hash = _request_hash(request.id)

        existing = await self._idempotency.get(
            principal_key=principal_key,
            operation_scope=_OPERATION_SCOPE,
            idempotency_key=key,
        )
        if existing is not None:
            return await self._replay_or_conflict(existing, req_hash)

        if request.status != AgentRequestStatus.READY.value:
            raise AppError(
                code="EXECUTION_NOT_READY",
                message="AgentRequest가 READY 상태가 아닙니다.",
                status_code=409,
            )

        ctx = await self._preflight(request)

        try:
            outcome = await self._insert_created(
                request=request,
                ctx=ctx,
                principal_key=principal_key,
                idempotency_key=key,
                request_hash=req_hash,
            )
            await self._session.commit()
            return outcome
        except IntegrityError as exc:
            await self._session.rollback()
            if not _is_idempotency_pk_violation(exc):
                raise
            raced = await self._idempotency.get(
                principal_key=principal_key,
                operation_scope=_OPERATION_SCOPE,
                idempotency_key=key,
            )
            if raced is None:
                raise AppError(
                    code="RESOURCE_CONFLICT",
                    message="Execution 생성 중 충돌이 발생했습니다.",
                    status_code=409,
                ) from exc
            return await self._replay_or_conflict(raced, req_hash)

    async def _replay_or_conflict(
        self, record: Any, request_hash: str
    ) -> ExecutionCreationOutcome:
        if record.request_hash != request_hash:
            raise AppError(
                code="IDEMPOTENCY_KEY_REUSED",
                message="Idempotency-Key가 다른 요청에 재사용되었습니다.",
                status_code=409,
            )
        if record.status != "COMPLETED":
            raise AppError(
                code="RESOURCE_CONFLICT",
                message="Idempotency record가 COMPLETED가 아닙니다.",
                status_code=409,
            )
        if record.resource_type != _RESOURCE_EXECUTION or record.resource_id is None:
            raise AppError(
                code="RESOURCE_CONFLICT",
                message="Idempotency resource metadata가 손상되었습니다.",
                status_code=409,
            )
        execution = await self._executions.get(record.resource_id)
        if execution is None:
            raise AppError(
                code="RESOURCE_CONFLICT",
                message="Idempotency가 가리키는 Execution이 없습니다.",
                status_code=409,
            )
        if record.response_status != 201 or record.response_body is None:
            raise AppError(
                code="RESOURCE_CONFLICT",
                message="Idempotency response snapshot이 손상되었습니다.",
                status_code=409,
            )
        try:
            result = AgentRequestExecutionCreateResult.model_validate(
                record.response_body
            )
        except ValidationError as exc:
            raise AppError(
                code="RESOURCE_CONFLICT",
                message="Idempotency response snapshot이 유효하지 않습니다.",
                status_code=409,
            ) from exc
        if result.id != record.resource_id:
            raise AppError(
                code="RESOURCE_CONFLICT",
                message="Idempotency response snapshot id가 resource_id와 불일치합니다.",
                status_code=409,
            )
        return ExecutionCreationOutcome(
            result=result,
            http_status=int(record.response_status),
            replayed=True,
        )

    async def _preflight(self, request: Any) -> dict[str, Any]:
        from app.services.admin_authz import AdminAuthorization

        # Serialize requester soft-delete against AgentRequest Execution create.
        await AdminAuthorization(self._session).lock_user_for_ownership(
            request.requester_id
        )

        validation = await self._validations.get_latest_for_agent_request(request.id)
        if (
            validation is None
            or validation.decision != "READY"
            or validation.confirmation_required
            or validation.clarification_request_id is not None
        ):
            raise AppError(
                code="EXECUTION_NOT_READY",
                message="latest READY PlanValidationRun을 복구할 수 없습니다.",
                status_code=409,
            )

        plan_run = await self._plans.get_by_id(validation.plan_generation_run_id)
        if plan_run is None:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="PlanGenerationRun을 찾을 수 없습니다.",
                status_code=409,
            )
        latest_plan = await self._plans.get_latest_for_agent_request(request.id)
        if latest_plan is None or latest_plan.id != plan_run.id:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="latest PlanGenerationRun과 validation lineage 불일치.",
                status_code=409,
            )

        recomputed = compute_plan_hash(plan_run.plan_snapshot)
        if not (validation.plan_hash == plan_run.plan_hash == recomputed):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="plan_hash triple check 실패.",
                status_code=409,
            )

        try:
            plan = ExecutionPlanV1.model_validate(plan_run.plan_snapshot)
        except Exception as exc:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="ExecutionPlanV1 재검증 실패.",
                status_code=409,
            ) from exc

        if not _semantic_equal(plan.model_dump(mode="json"), plan_run.plan_snapshot):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="Plan snapshot semantic equality 실패.",
                status_code=409,
            )

        agent_version = await self._versions.get(request.agent_version_id)
        if agent_version is None:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="AgentVersion을 찾을 수 없습니다.",
                status_code=409,
            )
        if not (
            plan_run.plan_schema_version
            == plan.schema_version
            == agent_version.plan_schema_version
            == EXECUTION_PLAN_SCHEMA_VERSION
        ):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="plan_schema_version mismatch.",
                status_code=409,
            )
        if (
            plan.source.type != "AGENT"
            or plan.source.agent_version_id != request.agent_version_id
            or plan_run.agent_version_id != request.agent_version_id
        ):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="Plan source/agent_version mismatch.",
                status_code=409,
            )
        if plan.inputs != {}:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="AgentRequest foundation Plan inputs는 {}만 허용.",
                status_code=409,
            )
        if len(plan.steps) not in (1, 2):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="TOOL 1개 또는 순차 READ_ONLY pair(2개)만 지원.",
                status_code=409,
            )
        step = plan.steps[0]
        if step.id != DETERMINISTIC_TOOL_STEP_ID or step.type != AuthorableStepType.TOOL:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="tool_1 TOOL step이 필요합니다.",
                status_code=409,
            )
        if len(plan.steps) == 2:
            return await self._preflight_sequential_pair(
                request=request,
                validation=validation,
                plan_run=plan_run,
                plan=plan,
            )

        build_run = await self._builds.get_by_id(plan_run.parameter_build_run_id)
        if build_run is None:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="ParameterBuildRun 없음.",
                status_code=409,
            )
        if (
            build_run.agent_request_id != request.id
            or not build_run.is_complete
            or list(build_run.missing_fields) != []
            or build_run.parameter_constraints_snapshot is not None
        ):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="ParameterBuildRun lineage precondition 실패.",
                status_code=409,
            )
        try:
            build_snapshot = ParameterBuildSnapshot.model_validate(
                build_run.bindings_snapshot
            )
        except Exception as exc:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="ParameterBuildSnapshot 재검증 실패.",
                status_code=409,
            ) from exc
        try:
            tool_cfg = ToolStepConfigV1.model_validate(step.config)
        except Exception as exc:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="ToolStepConfigV1 재검증 실패.",
                status_code=409,
            ) from exc

        refs = await self._plans.get_tool_refs_for_run(plan_run.id)
        if len(refs) != 1 or refs[0].step_key != DETERMINISTIC_TOOL_STEP_ID:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="PlanGenerationToolRef는 tool_1 단건이어야 합니다.",
                status_code=409,
            )
        if not (
            build_run.tool_version_id
            == tool_cfg.tool_version_id
            == refs[0].mcp_tool_version_id
        ):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="ToolVersion 3-way invariant 실패.",
                status_code=409,
            )

        tool_version = await self._tools.get_version(tool_cfg.tool_version_id)
        if tool_version is None:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="ToolVersion 없음.",
                status_code=409,
            )
        if build_run.input_schema_snapshot != tool_version.input_schema:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="input_schema evidence mismatch.",
                status_code=409,
            )

        projected = {
            k: b.binding.model_dump(mode="json") for k, b in build_snapshot.root.items()
        }
        plan_bindings = {
            k: v.model_dump(mode="json") for k, v in tool_cfg.bindings.items()
        }
        if projected != plan_bindings:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="binding projection mismatch.",
                status_code=409,
            )
        self._validate_bindings(tool_version.input_schema, tool_cfg.bindings)

        authz = await assert_current_tool_executable(
            self._session,
            requester_id=request.requester_id,
            agent_version_id=request.agent_version_id,
            tool_version_id=tool_version.id,
            expected_policy_snapshot=dict(validation.policy_snapshot),
            plan_timeout_seconds=step.timeout_seconds,
        )

        if authz.confirmation_required:
            await assert_answered_plan_confirmation(
                self._session,
                agent_request_id=request.id,
                requester_id=request.requester_id,
                plan_generation_run_id=plan_run.id,
                plan_hash=plan_run.plan_hash,
                policy_snapshot=authz.policy_snapshot,
            )

        return {
            "validation": validation,
            "plan_run": plan_run,
            "plan": plan,
            "tool_version": authz.tool_version,
            "policy_snapshot": authz.policy_snapshot,
        }

    async def _preflight_sequential_pair(
        self,
        *,
        request: Any,
        validation: Any,
        plan_run: Any,
        plan: ExecutionPlanV1,
    ) -> dict[str, Any]:
        """READY create gate for tool_1 → tool_2 READ_ONLY sequential plans."""
        first, second = plan.steps[0], plan.steps[1]
        if (
            first.id != DETERMINISTIC_TOOL_STEP_ID
            or second.id != DETERMINISTIC_TOOL_STEP_ID_2
            or first.type != AuthorableStepType.TOOL
            or second.type != AuthorableStepType.TOOL
            or list(first.depends_on) != []
            or list(second.depends_on) != [DETERMINISTIC_TOOL_STEP_ID]
            or plan.completion.response_step_ids != [DETERMINISTIC_TOOL_STEP_ID_2]
        ):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="순차 READ_ONLY pair Plan shape이 올바르지 않습니다.",
                status_code=409,
            )

        snapshot = validation.policy_snapshot
        if (
            not isinstance(snapshot, dict)
            or snapshot.get("schema_version") != AGENT_REQUEST_SEQUENTIAL_POLICY_SCHEMA
        ):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="순차 pair policy_snapshot schema mismatch.",
                status_code=409,
            )
        tool_steps = snapshot.get("tool_steps")
        if not isinstance(tool_steps, dict):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="순차 pair policy_snapshot.tool_steps 없음.",
                status_code=409,
            )

        build_run = await self._builds.get_by_id(plan_run.parameter_build_run_id)
        if build_run is None:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="ParameterBuildRun 없음.",
                status_code=409,
            )
        if (
            build_run.agent_request_id != request.id
            or not build_run.is_complete
            or list(build_run.missing_fields) != []
            or build_run.parameter_constraints_snapshot is not None
        ):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="ParameterBuildRun lineage precondition 실패.",
                status_code=409,
            )
        try:
            build_snapshot = ParameterBuildSnapshot.model_validate(
                build_run.bindings_snapshot
            )
        except Exception as exc:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="ParameterBuildSnapshot 재검증 실패.",
                status_code=409,
            ) from exc
        try:
            cfg1 = ToolStepConfigV1.model_validate(first.config)
            cfg2 = parse_complex_tool_step_config(second.config)
        except Exception as exc:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="순차 pair TOOL config 재검증 실패.",
                status_code=409,
            ) from exc

        refs = await self._plans.get_tool_refs_for_run(plan_run.id)
        ref_by_key = {r.step_key: r for r in refs}
        ref1 = ref_by_key.get(DETERMINISTIC_TOOL_STEP_ID)
        ref2 = ref_by_key.get(DETERMINISTIC_TOOL_STEP_ID_2)
        if (
            len(refs) != 2
            or ref1 is None
            or ref2 is None
            or ref1.mcp_tool_version_id != cfg1.tool_version_id
            or ref2.mcp_tool_version_id != cfg2.tool_version_id
            or build_run.tool_version_id != cfg1.tool_version_id
        ):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="순차 pair ToolVersion / ToolRef invariant 실패.",
                status_code=409,
            )

        tv1 = await self._tools.get_version(cfg1.tool_version_id)
        tv2 = await self._tools.get_version(cfg2.tool_version_id)
        if tv1 is None or tv2 is None:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="ToolVersion 없음.",
                status_code=409,
            )
        if build_run.input_schema_snapshot != tv1.input_schema:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="input_schema evidence mismatch.",
                status_code=409,
            )

        projected = {
            k: b.binding.model_dump(mode="json") for k, b in build_snapshot.root.items()
        }
        plan_bindings = {
            k: v.model_dump(mode="json") for k, v in cfg1.bindings.items()
        }
        if projected != plan_bindings:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="binding projection mismatch.",
                status_code=409,
            )
        self._validate_bindings(tv1.input_schema, cfg1.bindings)
        structured = self._load_structured_request(request)
        self._validate_companion_bindings(
            tv2.input_schema, cfg2.bindings, structured=structured
        )

        # Per-step authz against pinned sequential policy entries (no bypass).
        for step, tool_version in ((first, tv1), (second, tv2)):
            entry = tool_steps.get(step.id)
            if not isinstance(entry, dict):
                raise AppError(
                    code="EXECUTION_PRECONDITION_FAILED",
                    message=f"순차 pair policy entry 없음: {step.id}",
                    status_code=409,
                )
            expected = entry.get("policy")
            if not isinstance(expected, dict):
                raise AppError(
                    code="EXECUTION_PRECONDITION_FAILED",
                    message=f"순차 pair policy 없음: {step.id}",
                    status_code=409,
                )
            if str(entry.get("tool_version_id")) != str(tool_version.id):
                raise AppError(
                    code="EXECUTION_PRECONDITION_FAILED",
                    message=f"순차 pair policy tool_version mismatch: {step.id}",
                    status_code=409,
                )
            authz = await assert_current_tool_executable(
                self._session,
                requester_id=request.requester_id,
                agent_version_id=request.agent_version_id,
                tool_version_id=tool_version.id,
                expected_policy_snapshot=dict(expected),
                plan_timeout_seconds=step.timeout_seconds,
            )
            if authz.confirmation_required or not is_safe_readonly_policy(
                authz.tool_policy
            ):
                raise AppError(
                    code="EXECUTION_PRECONDITION_FAILED",
                    message=(
                        "순차 READ_ONLY pair는 confirmation/approval 없는 "
                        "READ_ONLY Tool만 허용합니다."
                    ),
                    status_code=409,
                )

        return {
            "validation": validation,
            "plan_run": plan_run,
            "plan": plan,
            "tool_version": tv1,
            "policy_snapshot": dict(snapshot),
        }

    def _load_structured_request(self, request: Any) -> StructuredRequestV1:
        if request.structured_request_version != STRUCTURED_REQUEST_SCHEMA_VERSION:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="structured_request_version이 지원되지 않습니다.",
                status_code=409,
            )
        if not isinstance(request.structured_request, dict):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="structured_request가 없습니다.",
                status_code=409,
            )
        try:
            return StructuredRequestV1.model_validate(request.structured_request)
        except Exception as exc:
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="structured_request 재검증에 실패했습니다.",
                status_code=409,
            ) from exc

    def _validate_companion_bindings(
        self,
        input_schema: Any,
        bindings: dict[str, Any],
        *,
        structured: StructuredRequestV1,
    ) -> None:
        """tool_2: STEP_OUTPUT handoff or evidenced explicit-id LITERAL."""
        if not isinstance(input_schema, dict) or input_schema.get("type") != "object":
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="tool_2 input_schema.type must be object.",
                status_code=409,
            )
        properties = input_schema.get("properties")
        if not isinstance(properties, dict):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="tool_2 input_schema.properties must be object.",
                status_code=409,
            )
        required = input_schema.get("required", [])
        if not isinstance(required, list) or not all(isinstance(x, str) for x in required):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="tool_2 input_schema.required must be string[].",
                status_code=409,
            )
        for key in bindings:
            if key not in properties:
                raise AppError(
                    code="EXECUTION_PRECONDITION_FAILED",
                    message=f"unknown tool_2 binding key={key!r}",
                    status_code=409,
                )
        for req in required:
            if req not in bindings:
                raise AppError(
                    code="EXECUTION_PRECONDITION_FAILED",
                    message=f"missing required tool_2 binding={req!r}",
                    status_code=409,
                )
        for key, binding in bindings.items():
            if isinstance(binding, PlanStepOutputBinding):
                if binding.step_id != DETERMINISTIC_TOOL_STEP_ID:
                    raise AppError(
                        code="EXECUTION_PRECONDITION_FAILED",
                        message="tool_2 STEP_OUTPUT.step_id는 tool_1이어야 합니다.",
                        status_code=409,
                    )
                if not isinstance(binding.path, str) or not binding.path.startswith("/"):
                    raise AppError(
                        code="EXECUTION_PRECONDITION_FAILED",
                        message=f"invalid STEP_OUTPUT.path for {key!r}",
                        status_code=409,
                    )
                continue
            if isinstance(binding, PlanLiteralBinding):
                target_type = companion_param_json_type(input_schema, key)
                if target_type is None:
                    raise AppError(
                        code="EXECUTION_PRECONDITION_FAILED",
                        message=(
                            f"tool_2 LITERAL {key!r}의 JSON Schema type을 "
                            f"확인할 수 없습니다."
                        ),
                        status_code=409,
                    )
                if not companion_literal_matches_explicit_id(
                    structured,
                    param_name=key,
                    literal_value=binding.value,
                    target_json_type=target_type,
                ):
                    raise AppError(
                        code="EXECUTION_PRECONDITION_FAILED",
                        message=(
                            "순차 pair tool_2 LITERAL은 StructuredRequest의 "
                            "USER_EXPLICIT/CONVERSATION_CONFIRMED id entity와 "
                            "일치해야 합니다."
                        ),
                        status_code=409,
                    )
                continue
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message=(
                    f"tool_2 binding {key!r} must be STEP_OUTPUT or "
                    f"evidenced LITERAL."
                ),
                status_code=409,
            )

    def _validate_bindings(self, input_schema: Any, bindings: dict[str, Any]) -> None:
        if not isinstance(input_schema, dict) or input_schema.get("type") != "object":
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="input_schema.type must be object.",
                status_code=409,
            )
        properties = input_schema.get("properties")
        if not isinstance(properties, dict):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="input_schema.properties must be object.",
                status_code=409,
            )
        required = input_schema.get("required", [])
        if not isinstance(required, list) or not all(isinstance(x, str) for x in required):
            raise AppError(
                code="EXECUTION_PRECONDITION_FAILED",
                message="input_schema.required must be string[].",
                status_code=409,
            )
        for key in bindings:
            if key not in properties:
                raise AppError(
                    code="EXECUTION_PRECONDITION_FAILED",
                    message=f"unknown binding key={key!r}",
                    status_code=409,
                )
        for req in required:
            if req not in bindings:
                raise AppError(
                    code="EXECUTION_PRECONDITION_FAILED",
                    message=f"missing required binding={req!r}",
                    status_code=409,
                )
        for key, binding in bindings.items():
            if binding.kind not in (BindingKind.LITERAL, BindingKind.SECRET_REF):
                raise AppError(
                    code="EXECUTION_PRECONDITION_FAILED",
                    message=f"unsupported binding kind={binding.kind!r}",
                    status_code=409,
                )
            if binding.kind == BindingKind.SECRET_REF:
                if binding.secret_id is None:
                    raise AppError(
                        code="EXECUTION_PRECONDITION_FAILED",
                        message="SECRET_REF requires secret_id.",
                        status_code=409,
                    )
                continue
            prop = properties.get(key)
            if isinstance(prop, dict):
                schema_type = prop.get("type")
                if isinstance(schema_type, str) and not _literal_matches_type(
                    binding.value, schema_type
                ):
                    raise AppError(
                        code="EXECUTION_PRECONDITION_FAILED",
                        message=f"literal type mismatch for {key!r}",
                        status_code=409,
                    )

    async def _insert_created(
        self,
        *,
        request: Any,
        ctx: dict[str, Any],
        principal_key: str,
        idempotency_key: str,
        request_hash: str,
    ) -> ExecutionCreationOutcome:
        validation = ctx["validation"]
        plan_run = ctx["plan_run"]
        plan: ExecutionPlanV1 = ctx["plan"]
        policy_snapshot = ctx["policy_snapshot"]
        now = datetime.now(UTC)

        materialized = await ExecutionPlanMaterializer(self._session).materialize(
            ExecutionMaterializeParams(
                source_type=ExecutionSourceType.AGENT_REQUEST.value,
                trigger_type=_TRIGGER_USER,
                requester_id=request.requester_id,
                agent_request_id=request.id,
                agent_version_id=request.agent_version_id,
                plan_validation_run_id=validation.id,
                plan_snapshot=dict(plan_run.plan_snapshot),
                plan_hash=plan_run.plan_hash,
                input_snapshot={},
                policy_snapshot=dict(policy_snapshot),
                trace_id=request.trace_id,
                requested_at=now,
            )
        )
        execution = materialized.execution
        # Keep response step_count aligned with materialized rows (1 or 2 TOOL).
        assert len(materialized.steps) == len(plan.steps)
        result = AgentRequestExecutionCreateResult(
            id=execution.id,
            status=execution.status,
            source_type=execution.source_type,
            trigger_type=execution.trigger_type,
            agent_request_id=execution.agent_request_id,
            agent_version_id=execution.agent_version_id,
            plan_hash=execution.plan_hash,
            requested_at=execution.requested_at,
            step_count=len(materialized.steps),
        )
        await self._idempotency.create_completed(
            principal_key=principal_key,
            operation_scope=_OPERATION_SCOPE,
            idempotency_key=idempotency_key,
            request_hash=request_hash,
            response_status=201,
            response_body=result.model_dump(mode="json"),
            resource_type=_RESOURCE_EXECUTION,
            resource_id=execution.id,
            completed_at=now,
        )
        from app.audit.writer import ACTION_EXECUTION_CREATE, AuditWriter
        from app.domain.enums import AuditActorType, AuditResult

        await AuditWriter(self._session).append(
            actor_type=AuditActorType.USER,
            actor_id=str(request.requester_id),
            action=ACTION_EXECUTION_CREATE,
            result=AuditResult.SUCCESS,
            resource_type="EXECUTION",
            resource_id=str(execution.id),
            execution_id=execution.id,
            change_set={
                "source_type": execution.source_type,
                "trigger_type": execution.trigger_type,
                "agent_request_id": str(execution.agent_request_id)
                if execution.agent_request_id
                else None,
                "workflow_version_id": None,
                "schedule_occurrence_id": None,
            },
            occurred_at=now,
        )
        return ExecutionCreationOutcome(
            result=result, http_status=201, replayed=False
        )
