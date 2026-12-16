"""Unit tests for ParameterBuilderService."""

from __future__ import annotations

import uuid
from typing import Any
from unittest.mock import AsyncMock

import pytest
from app.agent.parameter_builder import (
    ParameterBuilderService,
    _compose_docs_search_query,
    _validate_input_schema,
)
from app.core.errors import AppError
from app.domain.enums import (
    AgentRequestStatus,
    AgentToolGrantEffect,
    BindingKind,
    ClarificationRequestType,
    ConversationMessageRole,
    ParameterProvenance,
    RiskClass,
    ToolVersionValidationStatus,
)
from app.model_provider.openai_compatible import OPENAI_COMPATIBLE_PROVIDER
from app.repositories.agent import AgentRepository
from app.repositories.agent_request import AgentRequestRepository
from app.repositories.agent_tool_grant import AgentToolGrantRepository
from app.repositories.agent_version import AgentVersionRepository
from app.repositories.clarification_request import ClarificationRequestRepository
from app.repositories.llm_profile import LLMProfileRepository
from app.repositories.mcp_server import MCPServerRepository
from app.repositories.mcp_tool import MCPToolRepository
from app.repositories.mcp_tool_policy import MCPToolPolicyRepository
from app.repositories.parameter_build import ParameterBuildRepository
from app.repositories.tool_selection import ToolSelectionRepository
from app.repositories.user import UserRepository
from app.schemas.parameter_binding import (
    LiteralBindingValue,
    ParameterBinding,
    ParameterBuildSnapshot,
    SecretRefBindingValue,
)
from app.schemas.structured_request import StructuredRequestV1
from app.services.agent_request import AgentRequestService
from app.services.conversation import ConversationService
from sqlalchemy.ext.asyncio import AsyncSession


def _structured_dict(
    *,
    request_text: str = "서울 날씨 알려줘",
    entities: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return StructuredRequestV1.model_validate(
        {
            "schema_version": "1.0",
            "request_text": request_text,
            "intent": "날씨 조회",
            "entities": entities
            if entities is not None
            else [
                {
                    "name": "location",
                    "value": "서울",
                    "source": ParameterProvenance.USER_EXPLICIT.value,
                }
            ],
            "constraints": [],
            "expected_outputs": ["날씨"],
            "required_capabilities": ["weather.lookup"],
            "risk_hints": [RiskClass.READ_ONLY.value],
            "missing_inputs": [],
            "ambiguities": [],
            "needs_clarification": False,
        }
    ).model_dump(mode="json")


async def _seed_building_parameters(
    session: AsyncSession,
    *,
    entities: list[dict[str, Any]] | None = None,
    required: list[str] | None = None,
    input_schema: dict[str, Any] | None = None,
    validation_status: str = ToolVersionValidationStatus.VALID.value,
    grant_effect: str = AgentToolGrantEffect.ALLOW.value,
    parameter_constraints: dict[str, Any] | None = None,
    include_candidate: bool = True,
    selected_tool_version_id: uuid.UUID | None = None,
    decision: str = "AUTO_SELECT",
    candidate_risk: str = "READ_ONLY",
    remote_name: str = "weather_lookup",
    request_text: str = "서울 날씨 알려줘",
    docs_policy_risk: str = "READ_ONLY",
    create_selection_run: bool = True,
    leave_status: str = AgentRequestStatus.BUILDING_PARAMETERS.value,
) -> dict[str, Any]:
    user = await UserRepository(session).create(
        username=f"u-{uuid.uuid4().hex[:8]}",
        display_name="Owner",
        email=f"{uuid.uuid4().hex[:8]}@example.com",
        status="ACTIVE",
    )
    agent = await AgentRepository(session).create(
        code=f"agt-{uuid.uuid4().hex[:8]}",
        name="Builder Agent",
        owner_id=user.id,
    )
    profile = await LLMProfileRepository(session).create(
        code=f"llm-{uuid.uuid4().hex[:8]}",
        name="Builder LLM",
        provider=OPENAI_COMPATIBLE_PROVIDER,
        model="gpt-test",
        base_url="https://llm.test/v1",
        parameters={"temperature": 0.0},
    )
    version = await AgentVersionRepository(session).create(
        agent_id=agent.id,
        version_no=1,
        system_instruction="Build carefully.",
        llm_profile_id=profile.id,
        request_schema_version="1.0",
        plan_schema_version="1.0",
        selection_settings={
            "auto_select_threshold": 0.82,
            "confirmation_threshold": 0.60,
            "max_candidates": 12,
        },
        planning_settings={},
        response_settings={},
        content_hash=uuid.uuid4().hex,
    )

    server = await MCPServerRepository(session).create(
        code=f"srv-{uuid.uuid4().hex[:8]}",
        name="Weather",
        transport_type="STREAMABLE_HTTP",
        endpoint_url="https://mcp.test/mcp",
        status="ACTIVE",
    )
    tools = MCPToolRepository(session)
    tool = await tools.create_tool(
        mcp_server_id=server.id,
        remote_name=remote_name,
        display_name=remote_name,
        tags=["weather"],
        status="ACTIVE",
    )
    req = list(required) if required is not None else ["location"]
    schema = input_schema or {
        "type": "object",
        "properties": {name: {"type": "string"} for name in req},
        "required": req,
    }
    tool_version = await tools.create_version(
        mcp_tool_id=tool.id,
        version_no=1,
        content_hash=uuid.uuid4().hex,
        validation_status=validation_status,
        remote_description="lookup weather",
        input_schema=schema,
    )
    if remote_name == "microsoft_docs_search":
        tool.current_version_id = tool_version.id
        await MCPToolPolicyRepository(session).create(
            mcp_tool_id=tool.id,
            risk_class=docs_policy_risk,
            requires_confirmation=False,
            requires_approval=False,
            approval_policy_id=None,
            timeout_ms=30000,
            max_attempts=1,
            backoff_policy=None,
            max_result_bytes=64000,
            allow_auto_select=True,
            data_classification=None,
            policy_metadata=None,
        )
    await AgentToolGrantRepository(session).replace_all(
        version.id,
        [
            {
                "mcp_tool_id": tool.id,
                "effect": grant_effect,
                "parameter_constraints": parameter_constraints,
            }
        ],
    )

    conv = await ConversationService(session).create_conversation(
        owner_id=user.id, agent_id=agent.id, title="B"
    )
    message = await ConversationService(session).append_message(
        conversation_id=conv.id,
        owner_id=user.id,
        role=ConversationMessageRole.USER,
        content={"text": request_text},
        content_text=request_text,
    )
    request = await AgentRequestService(session).create_received(
        conversation_id=conv.id,
        requester_id=user.id,
        agent_version_id=version.id,
        source_message_id=message.id,
    )
    structured = _structured_dict(entities=entities, request_text=request_text)
    await AgentRequestService(session).compare_and_set_status(
        request.id,
        expected_statuses=[AgentRequestStatus.RECEIVED],
        new_status=AgentRequestStatus.RETRIEVING,
        analyzed_at=request.created_at,
        extra_values={
            "structured_request": structured,
            "structured_request_version": "1.0",
            "missing_fields": [],
        },
    )
    await AgentRequestService(session).compare_and_set_status(
        request.id,
        expected_statuses=[AgentRequestStatus.RETRIEVING],
        new_status=AgentRequestStatus.SELECTING,
    )
    await AgentRequestService(session).compare_and_set_status(
        request.id,
        expected_statuses=[AgentRequestStatus.SELECTING],
        new_status=AgentRequestStatus.BUILDING_PARAMETERS,
    )
    if leave_status != AgentRequestStatus.BUILDING_PARAMETERS.value:
        await AgentRequestService(session).compare_and_set_status(
            request.id,
            expected_statuses=[AgentRequestStatus.BUILDING_PARAMETERS],
            new_status=leave_status,
        )

    selected_id = (
        selected_tool_version_id
        if selected_tool_version_id is not None
        else tool_version.id
    )
    run_id = None
    if create_selection_run:
        run = await ToolSelectionRepository(session).create_run(
            agent_request_id=request.id,
            agent_version_id=version.id,
            embedding_profile_id=uuid.uuid4(),
            llm_profile_id=profile.id,
            registry_snapshot={},
            model_snapshot={},
            threshold_snapshot={},
            decision=decision,
            selected_tool_version_id=selected_id,
            confidence=0.95,
            candidate_margin=0.2,
            required_input_coverage=1.0,
            reason_summary="selected",
            ambiguities=[],
        )
        run_id = run.id
        if include_candidate:
            await ToolSelectionRepository(session).add_candidates(
                tool_selection_run_id=run.id,
                candidates=[
                    {
                        "tool_version_id": tool_version.id,
                        "input_rank": 1,
                        "retrieval_score": 0.9,
                        "llm_fit_score": 0.95,
                        "reason_summary": "fit",
                        "risk_class": candidate_risk,
                    }
                ],
            )
    await session.commit()
    return {
        "request_id": request.id,
        "agent_version_id": version.id,
        "tool_id": tool.id,
        "tool_version_id": tool_version.id,
        "run_id": run_id,
    }


def test_binding_schema_contract() -> None:
    literal = LiteralBindingValue(value="서울")
    assert literal.kind == BindingKind.LITERAL
    assert literal.model_dump(mode="json") == {"kind": "LITERAL", "value": "서울"}

    secret_id = uuid.uuid4()
    secret = SecretRefBindingValue(secret_id=secret_id)
    assert secret.kind == BindingKind.SECRET_REF
    assert secret.model_dump(mode="json") == {
        "kind": "SECRET_REF",
        "secret_id": str(secret_id),
    }

    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        LiteralBindingValue.model_validate({"kind": "LITERAL", "value": "x", "extra": 1})
    with pytest.raises(ValidationError):
        SecretRefBindingValue.model_validate(
            {"kind": "SECRET_REF", "secret_id": "not-a-uuid"}
        )

    binding = ParameterBinding(
        provenance=ParameterProvenance.USER_EXPLICIT,
        binding=literal,
    )
    assert binding.provenance == ParameterProvenance.USER_EXPLICIT
    assert binding.binding.kind == BindingKind.LITERAL


def test_parameter_build_snapshot_literal_round_trip() -> None:
    payload = {
        "location": {
            "provenance": "USER_EXPLICIT",
            "binding": {
                "kind": "LITERAL",
                "value": "서울",
            },
        }
    }
    snapshot = ParameterBuildSnapshot.model_validate(payload)
    assert "location" in snapshot.root
    assert snapshot.root["location"].provenance == ParameterProvenance.USER_EXPLICIT
    assert snapshot.root["location"].binding.kind == BindingKind.LITERAL
    dumped = snapshot.model_dump(mode="json")
    assert dumped == payload
    assert "root" not in dumped


def test_parameter_build_snapshot_secret_ref_round_trip() -> None:
    secret_id = uuid.uuid4()
    payload = {
        "credential": {
            "provenance": "SECRET_REFERENCE",
            "binding": {
                "kind": "SECRET_REF",
                "secret_id": str(secret_id),
            },
        }
    }
    snapshot = ParameterBuildSnapshot.model_validate(payload)
    assert snapshot.root["credential"].provenance == ParameterProvenance.SECRET_REFERENCE
    assert snapshot.root["credential"].binding.kind == BindingKind.SECRET_REF
    assert snapshot.root["credential"].binding.secret_id == secret_id
    dumped = snapshot.model_dump(mode="json")
    assert dumped == payload
    assert "root" not in dumped


def test_validate_input_schema_property_collision_location() -> None:
    with pytest.raises(ValueError, match="collide"):
        _validate_input_schema(
            {
                "type": "object",
                "properties": {
                    "Location": {"type": "string"},
                    "location": {"type": "string"},
                },
                "required": ["location"],
            }
        )


def test_validate_input_schema_property_collision_whitespace() -> None:
    with pytest.raises(ValueError, match="collide"):
        _validate_input_schema(
            {
                "type": "object",
                "properties": {
                    " location ": {"type": "string"},
                    "LOCATION": {"type": "string"},
                },
            }
        )


@pytest.mark.asyncio
async def test_complete_literal_bindings(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(db_session)
    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    assert outcome.is_complete is True
    assert outcome.agent_request_status == AgentRequestStatus.PLANNING
    assert outcome.missing_fields == []
    assert outcome.bindings["location"].provenance == ParameterProvenance.USER_EXPLICIT
    assert outcome.bindings["location"].binding.kind == BindingKind.LITERAL
    assert outcome.bindings["location"].binding.value == "서울"

    row = await AgentRequestRepository(db_session).get(seeded["request_id"])
    assert row is not None
    assert row.status == AgentRequestStatus.PLANNING.value
    assert row.completed_at is None
    assert row.missing_fields == []

    run = await ParameterBuildRepository(db_session).get_latest_complete_for_agent_request(
        seeded["request_id"]
    )
    assert run is not None
    assert run.is_complete is True
    assert run.tool_version_id == seeded["tool_version_id"]
    assert run.bindings_snapshot["location"]["provenance"] == "USER_EXPLICIT"
    assert run.bindings_snapshot["location"]["binding"]["kind"] == "LITERAL"


@pytest.mark.asyncio
async def test_provenance_variants_map_to_literal(db_session: AsyncSession) -> None:
    for provenance in (
        ParameterProvenance.CONVERSATION_CONFIRMED,
        ParameterProvenance.MODEL_DERIVED,
        ParameterProvenance.POLICY_DEFAULT,
    ):
        seeded = await _seed_building_parameters(
            db_session,
            entities=[
                {"name": "location", "value": "부산", "source": provenance.value}
            ],
        )
        outcome = await ParameterBuilderService(db_session).build(
            agent_request_id=seeded["request_id"]
        )
        assert outcome.is_complete is True
        assert outcome.bindings["location"].provenance == provenance
        assert outcome.bindings["location"].binding.kind == BindingKind.LITERAL


@pytest.mark.asyncio
async def test_secret_reference_binding(db_session: AsyncSession) -> None:
    secret_id = uuid.uuid4()
    seeded = await _seed_building_parameters(
        db_session,
        required=["credential"],
        entities=[
            {
                "name": "credential",
                "value": str(secret_id),
                "source": ParameterProvenance.SECRET_REFERENCE.value,
            }
        ],
    )
    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    assert outcome.is_complete is True
    assert outcome.bindings["credential"].binding.kind == BindingKind.SECRET_REF
    assert outcome.bindings["credential"].binding.secret_id == secret_id


@pytest.mark.asyncio
async def test_invalid_secret_reference_waiting_input(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        required=["credential"],
        entities=[
            {
                "name": "credential",
                "value": "plain-password",
                "source": ParameterProvenance.SECRET_REFERENCE.value,
            }
        ],
    )
    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    assert outcome.is_complete is False
    assert outcome.agent_request_status == AgentRequestStatus.WAITING_INPUT
    assert "credential" in outcome.missing_fields
    run = await ParameterBuildRepository(db_session).get_latest_for_agent_request(
        seeded["request_id"]
    )
    assert run is not None
    assert "plain-password" not in str(run.bindings_snapshot)
    clarification = await ClarificationRequestRepository(
        db_session
    ).get_open_for_agent_request(seeded["request_id"])
    assert clarification is not None
    assert clarification.request_type == ClarificationRequestType.MISSING_PARAMETER.value
    assert clarification.expires_at is None


@pytest.mark.asyncio
async def test_required_missing_waiting_input(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        required=["location", "date"],
        entities=[
            {
                "name": "location",
                "value": "서울",
                "source": ParameterProvenance.USER_EXPLICIT.value,
            }
        ],
    )
    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    assert outcome.is_complete is False
    assert outcome.missing_fields == ["date"]
    assert "location" in outcome.bindings
    row = await AgentRequestRepository(db_session).get(seeded["request_id"])
    assert row is not None
    assert row.status == AgentRequestStatus.WAITING_INPUT.value
    assert row.completed_at is None
    assert row.missing_fields == ["date"]


@pytest.mark.asyncio
async def test_unknown_entity_ignored_optional_absent_ok(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        required=["location"],
        input_schema={
            "type": "object",
            "properties": {
                "location": {"type": "string"},
                "unit": {"type": "string"},
            },
            "required": ["location"],
        },
        entities=[
            {
                "name": "location",
                "value": "서울",
                "source": ParameterProvenance.USER_EXPLICIT.value,
            },
            {
                "name": "intent_hint",
                "value": "weather",
                "source": ParameterProvenance.MODEL_DERIVED.value,
            },
        ],
    )
    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    assert outcome.is_complete is True
    assert set(outcome.bindings) == {"location"}


@pytest.mark.asyncio
async def test_casefold_unique_match(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        entities=[
            {
                "name": "Location",
                "value": "서울",
                "source": ParameterProvenance.USER_EXPLICIT.value,
            }
        ],
    )
    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    assert outcome.is_complete is True
    assert set(outcome.bindings) == {"location"}
    assert "location" in outcome.bindings
    assert "Location" not in outcome.bindings


@pytest.mark.asyncio
async def test_property_collision_failed_no_run(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        input_schema={
            "type": "object",
            "properties": {
                "Location": {"type": "string"},
                "location": {"type": "string"},
            },
            "required": ["location"],
            "additionalProperties": False,
        },
        required=["location"],
    )
    with pytest.raises(AppError):
        await ParameterBuilderService(db_session).build(
            agent_request_id=seeded["request_id"]
        )
    row = await AgentRequestRepository(db_session).get(seeded["request_id"])
    assert row is not None
    assert row.status == AgentRequestStatus.FAILED.value
    assert row.completed_at is not None
    run = await ParameterBuildRepository(db_session).get_latest_for_agent_request(
        seeded["request_id"]
    )
    assert run is None
    clarification = await ClarificationRequestRepository(
        db_session
    ).get_open_for_agent_request(seeded["request_id"])
    assert clarification is None


@pytest.mark.asyncio
async def test_exact_property_key_preserved(db_session: AsyncSession) -> None:
    """Entity casefold-matches; durable key keeps exact Tool property name."""
    seeded = await _seed_building_parameters(
        db_session,
        input_schema={
            "type": "object",
            "properties": {"Location": {"type": "string"}},
            "required": ["Location"],
            "additionalProperties": False,
        },
        required=["Location"],
        entities=[
            {
                "name": "location",
                "value": "서울",
                "source": ParameterProvenance.USER_EXPLICIT.value,
            }
        ],
    )
    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    assert outcome.is_complete is True
    assert set(outcome.bindings) == {"Location"}
    run = await ParameterBuildRepository(db_session).get_latest_complete_for_agent_request(
        seeded["request_id"]
    )
    assert run is not None
    assert "Location" in run.bindings_snapshot
    assert "location" not in run.bindings_snapshot


@pytest.mark.asyncio
async def test_duplicate_normalized_entity_waiting_input(
    db_session: AsyncSession,
) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        entities=[
            {
                "name": "location",
                "value": "서울",
                "source": ParameterProvenance.USER_EXPLICIT.value,
            },
            {
                "name": "Location",
                "value": "부산",
                "source": ParameterProvenance.USER_EXPLICIT.value,
            },
        ],
    )
    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    assert outcome.is_complete is False
    assert "location" in outcome.missing_fields
    assert "location" not in outcome.bindings


@pytest.mark.asyncio
async def test_wrong_status_resource_conflict_no_run(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        leave_status=AgentRequestStatus.PLANNING.value,
    )
    with pytest.raises(AppError) as exc_info:
        await ParameterBuilderService(db_session).build(
            agent_request_id=seeded["request_id"]
        )
    assert exc_info.value.code == "RESOURCE_CONFLICT"
    assert (
        await ParameterBuildRepository(db_session).get_latest_for_agent_request(
            seeded["request_id"]
        )
        is None
    )


@pytest.mark.asyncio
async def test_no_selection_run_failed(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(db_session, create_selection_run=False)
    with pytest.raises(AppError):
        await ParameterBuilderService(db_session).build(
            agent_request_id=seeded["request_id"]
        )
    row = await AgentRequestRepository(db_session).get(seeded["request_id"])
    assert row is not None
    assert row.status == AgentRequestStatus.FAILED.value
    assert row.completed_at is not None


@pytest.mark.asyncio
async def test_selected_not_in_candidates_failed(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        include_candidate=False,
    )
    with pytest.raises(AppError):
        await ParameterBuilderService(db_session).build(
            agent_request_id=seeded["request_id"]
        )
    row = await AgentRequestRepository(db_session).get(seeded["request_id"])
    assert row is not None
    assert row.status == AgentRequestStatus.FAILED.value


@pytest.mark.asyncio
async def test_invalid_tool_version_failed(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        validation_status=ToolVersionValidationStatus.INVALID.value,
    )
    with pytest.raises(AppError):
        await ParameterBuilderService(db_session).build(
            agent_request_id=seeded["request_id"]
        )
    row = await AgentRequestRepository(db_session).get(seeded["request_id"])
    assert row is not None
    assert row.status == AgentRequestStatus.FAILED.value


@pytest.mark.asyncio
async def test_grant_deny_failed(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        grant_effect=AgentToolGrantEffect.DENY.value,
    )
    with pytest.raises(AppError) as exc_info:
        await ParameterBuilderService(db_session).build(
            agent_request_id=seeded["request_id"]
        )
    assert exc_info.value.code == "FORBIDDEN"
    row = await AgentRequestRepository(db_session).get(seeded["request_id"])
    assert row is not None
    assert row.status == AgentRequestStatus.FAILED.value


@pytest.mark.asyncio
async def test_parameter_constraints_non_null_failed(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        parameter_constraints={"allowed_values": ["x"]},
    )
    with pytest.raises(AppError):
        await ParameterBuilderService(db_session).build(
            agent_request_id=seeded["request_id"]
        )
    row = await AgentRequestRepository(db_session).get(seeded["request_id"])
    assert row is not None
    assert row.status == AgentRequestStatus.FAILED.value


@pytest.mark.asyncio
async def test_malformed_input_schema_failed(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        input_schema={"type": "string"},
    )
    with pytest.raises(AppError):
        await ParameterBuilderService(db_session).build(
            agent_request_id=seeded["request_id"]
        )
    row = await AgentRequestRepository(db_session).get(seeded["request_id"])
    assert row is not None
    assert row.status == AgentRequestStatus.FAILED.value


@pytest.mark.asyncio
async def test_confirm_decision_still_builds(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(db_session, decision="CONFIRM")
    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    assert outcome.is_complete is True
    assert outcome.agent_request_status == AgentRequestStatus.PLANNING


@pytest.mark.asyncio
async def test_no_external_work_invoked(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = await _seed_building_parameters(db_session)
    calls = {"llm": 0, "retrieval": 0, "secret": 0, "mcp": 0}

    monkeypatch.setattr(
        "app.model_provider.client.ModelProviderClient.generate_json",
        AsyncMock(side_effect=AssertionError("LLM")),
        raising=False,
    )
    monkeypatch.setattr(
        "app.search.tool_retrieval.ToolRetrievalService.retrieve",
        AsyncMock(side_effect=AssertionError("retrieval")),
        raising=False,
    )
    monkeypatch.setattr(
        "app.core.secrets.UnimplementedSecretResolver.resolve",
        AsyncMock(side_effect=AssertionError("secret")),
        raising=False,
    )
    monkeypatch.setattr(
        "app.mcp.client.MCPHttpClient.call_tool",
        AsyncMock(side_effect=AssertionError("mcp")),
        raising=False,
    )

    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    assert outcome.is_complete is True
    assert calls == {"llm": 0, "retrieval": 0, "secret": 0, "mcp": 0}


@pytest.mark.asyncio
async def test_restart_recovery_from_durable_run(db_session: AsyncSession) -> None:
    seeded = await _seed_building_parameters(db_session)
    await ParameterBuilderService(db_session).build(agent_request_id=seeded["request_id"])

    recovered = await ParameterBuildRepository(
        db_session
    ).get_latest_complete_for_agent_request(seeded["request_id"])
    row = await AgentRequestRepository(db_session).get(seeded["request_id"])
    assert row is not None
    assert row.status == AgentRequestStatus.PLANNING.value
    assert recovered is not None
    assert recovered.tool_version_id == seeded["tool_version_id"]
    assert recovered.bindings_snapshot["location"]["binding"]["value"] == "서울"
    assert recovered.bindings_snapshot["location"]["provenance"] == "USER_EXPLICIT"

    validated = ParameterBuildSnapshot.model_validate(recovered.bindings_snapshot)
    assert set(validated.root) == {"location"}
    assert validated.root["location"].binding.kind == BindingKind.LITERAL
    assert validated.root["location"].binding.value == "서울"
    assert validated.model_dump(mode="json") == recovered.bindings_snapshot
    assert "root" not in validated.model_dump(mode="json")


@pytest.mark.asyncio
async def test_unmapped_optional_text_waits_and_accepts_only_nonblank_confirmation(
    db_session: AsyncSession,
) -> None:
    """OPS-MCP-01F: no valid alignment must not become an empty search."""
    from app.schemas.clarification import ClarificationResponseSubmit
    from app.services.clarification_response import ClarificationResponseService

    topic = "WSL2 개발 환경 구성 방법"
    seeded = await _seed_building_parameters(
        db_session,
        required=[],
        input_schema={"type": "object", "properties": {
            "query": {"type": "string", "default": None},
        }},
        entities=[{"name": "topic", "value": topic, "source": "USER_EXPLICIT"}],
    )
    rid = seeded["request_id"]
    outcome = await ParameterBuilderService(db_session).build(agent_request_id=rid)
    assert not outcome.is_complete
    assert outcome.agent_request_status == AgentRequestStatus.WAITING_INPUT
    assert outcome.missing_fields == ["query"]
    assert outcome.bindings == {}
    run = await ParameterBuildRepository(db_session).get_latest_for_agent_request(rid)
    assert run is not None
    assert run.is_complete is False
    assert run.bindings_snapshot == {}
    assert run.missing_fields == ["query"]
    clarification = await ClarificationRequestRepository(
        db_session
    ).get_open_for_agent_request(rid)
    assert clarification is not None
    assert clarification.question_schema["required"] == ["query"]
    assert clarification.question_schema["properties"]["query"]["pattern"] == r"\S"
    request = await AgentRequestRepository(db_session).get(rid)
    assert request is not None
    # Rejected submissions roll back the session and expire ORM instances.
    # Keep scalar identities before the first submission, then reload via await.
    clarification_id = clarification.id
    requester_id = request.requester_id
    service = ClarificationResponseService(db_session)
    for value in ("", "   ", None, 42):
        with pytest.raises(AppError) as exc:
            await service.submit_response(
                agent_request_id=rid,
                clarification_id=clarification_id,
                requester_id=requester_id,
                body=ClarificationResponseSubmit(response_payload={"query": value}),
            )
        assert exc.value.code == "VALIDATION_ERROR"
        pending = await ClarificationRequestRepository(
            db_session
        ).get_open_for_agent_request(rid)
        assert pending is not None
        assert pending.id == clarification_id
        waiting = await AgentRequestRepository(db_session).get(rid)
        assert waiting is not None
        assert waiting.status == AgentRequestStatus.WAITING_INPUT.value
        assert waiting.missing_fields == ["query"]

    resumed = await service.submit_response(
        agent_request_id=rid,
        clarification_id=clarification_id,
        requester_id=requester_id,
        body=ClarificationResponseSubmit(response_payload={"query": topic}),
    )
    assert resumed.agent_request_status == AgentRequestStatus.RETRIEVING
    request = await AgentRequestRepository(db_session).get(rid)
    assert request is not None
    structured = StructuredRequestV1.model_validate(request.structured_request)
    confirmed = next(e for e in structured.entities if e.name == "query")
    assert confirmed.value == topic
    assert confirmed.source == ParameterProvenance.CONVERSATION_CONFIRMED


@pytest.mark.parametrize("value", [None, "", "  ", 42])
@pytest.mark.asyncio
async def test_named_optional_invalid_literal_waits(
    db_session: AsyncSession, value: Any,
) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        required=[],
        input_schema={"type": "object", "properties": {
            "query": {"type": "string"},
        }},
        entities=[{"name": "query", "value": value, "source": "USER_EXPLICIT"}],
    )
    result = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"],
    )
    assert result.agent_request_status == AgentRequestStatus.WAITING_INPUT
    assert result.missing_fields == ["query"]
    assert result.bindings == {}


@pytest.mark.parametrize("case", [
    "bound", "no_entities", "no_properties", "multiple_optional",
    "write", "default", "non_text", "sensitive", "model_only",
])
@pytest.mark.asyncio
async def test_single_text_guard_preserves_other_optional_semantics(
    db_session: AsyncSession, case: str,
) -> None:
    props: dict[str, Any] = {"query": {"type": "string"}}
    entities = [{"name": "topic", "value": "WSL2", "source": "USER_EXPLICIT"}]
    if case == "bound":
        entities.append({
            "name": "query", "value": "WSL2", "source": "CONVERSATION_CONFIRMED",
        })
    elif case == "no_entities":
        entities = []
    elif case == "no_properties":
        props = {}
    elif case == "multiple_optional":
        props["language"] = {"type": "string"}
    elif case == "default":
        props["query"]["default"] = "all"
    elif case == "non_text":
        props["query"] = {"type": "integer"}
    elif case == "sensitive":
        props = {"api_key": {"type": "string"}}
    elif case == "model_only":
        entities[0]["source"] = "MODEL_DERIVED"
    seeded = await _seed_building_parameters(
        db_session,
        required=[],
        input_schema={"type": "object", "properties": props},
        entities=entities,
        candidate_risk="IDEMPOTENT_WRITE" if case == "write" else "READ_ONLY",
    )
    result = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"],
    )
    assert result.is_complete
    assert result.agent_request_status == AgentRequestStatus.PLANNING
    assert result.missing_fields == []
    if case == "bound":
        assert set(result.bindings) == {"query"}
    else:
        assert result.bindings == {}


_DOCS_REQUEST = "Microsoft 공식 문서에서 Windows 11의 WSL2 설치 방법을 검색해 줘."
_DOCS_ENTITIES = [
    {"name": "os_version", "value": "Windows 11", "source": "USER_EXPLICIT"},
    {"name": "feature", "value": "WSL2", "source": "USER_EXPLICIT"},
    {"name": "documentation_type", "value": "설치 방법", "source": "USER_EXPLICIT"},
]
_DOCS_SCHEMA = {
    "type": "object",
    "properties": {"query": {"type": "string"}},
    "required": [],
}


def test_docs_query_composes_only_explicit_terms() -> None:
    structured = StructuredRequestV1.model_validate(
        _structured_dict(request_text=_DOCS_REQUEST, entities=_DOCS_ENTITIES)
    )
    assert _compose_docs_search_query(
        structured=structured, raw_request_text=_DOCS_REQUEST,
        input_schema=_DOCS_SCHEMA,
    ) == "Windows 11 WSL2 설치 방법"


@pytest.mark.parametrize("case", [
    "unknown_name", "duplicate_name", "non_explicit", "invented_value",
    "secret_reference", "sensitive_text", "url", "ambiguous", "mismatched_request",
    "explicit_query", "multiple_properties", "schema_pattern", "max_length",
    "default", "write_hint", "single_entity",
])
def test_docs_query_fails_closed(case: str) -> None:
    import copy

    request_text = _DOCS_REQUEST
    data = _structured_dict(request_text=request_text, entities=copy.deepcopy(_DOCS_ENTITIES))
    schema = copy.deepcopy(_DOCS_SCHEMA)
    if case == "unknown_name":
        data["entities"][0]["name"] = "account"
    elif case == "duplicate_name":
        data["entities"][1]["name"] = "OS_VERSION"
    elif case == "non_explicit":
        data["entities"][1]["source"] = "MODEL_DERIVED"
    elif case == "invented_value":
        data["entities"][1]["value"] = "Windows Server"
    elif case == "secret_reference":
        data["entities"][1]["source"] = "SECRET_REFERENCE"
    elif case in ("sensitive_text", "url"):
        request_text += " password=example" if case == "sensitive_text" else " https://example.com"
        data["request_text"] = request_text
    elif case == "ambiguous":
        data["ambiguities"] = ["unclear"]
        data["needs_clarification"] = True
    elif case == "mismatched_request":
        request_text += " extra"
    elif case == "explicit_query":
        data["entities"][1]["name"] = "query"
    elif case == "multiple_properties":
        schema["properties"]["limit"] = {"type": "integer"}
    elif case == "schema_pattern":
        schema["properties"]["query"]["pattern"] = "^other$"
    elif case == "max_length":
        schema["properties"]["query"]["maxLength"] = 5
    elif case == "default":
        schema["properties"]["query"]["default"] = "all"
    elif case == "write_hint":
        data["risk_hints"] = ["IDEMPOTENT_WRITE"]
    elif case == "single_entity":
        data["entities"] = data["entities"][:1]
    structured = StructuredRequestV1.model_validate(data)
    assert _compose_docs_search_query(
        structured=structured, raw_request_text=request_text, input_schema=schema,
    ) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("remote_name,policy_risk,expected", [
    ("microsoft_docs_search", "READ_ONLY", True),
    ("microsoft_docs_search", "IDEMPOTENT_WRITE", False),
    ("weather_lookup", "READ_ONLY", False),
])
async def test_docs_query_recovery_in_builder(
    db_session: AsyncSession, remote_name: str, policy_risk: str, expected: bool,
) -> None:
    seeded = await _seed_building_parameters(
        db_session,
        entities=_DOCS_ENTITIES,
        required=[],
        input_schema=_DOCS_SCHEMA,
        remote_name=remote_name,
        request_text=_DOCS_REQUEST,
        docs_policy_risk=policy_risk,
    )
    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    assert outcome.is_complete is expected
    if expected:
        assert outcome.agent_request_status == AgentRequestStatus.PLANNING
        binding = outcome.bindings["query"]
        assert binding.provenance == ParameterProvenance.MODEL_DERIVED
        assert isinstance(binding.binding, LiteralBindingValue)
        assert binding.binding.value == "Windows 11의 WSL2 설치 방법"
    else:
        assert outcome.agent_request_status == AgentRequestStatus.WAITING_INPUT
        assert outcome.missing_fields == ["query"]


# REL-02C-R1: the actual analyzer response used English paraphrases of
# Korean source text. Keep the strict entity path and test live guarded recovery.
_REL02C_REQUEST = (
    "Microsoft 공식 문서에서 Windows 11의 WSL2 설치 방법을 검색하고 "
    "주요 설치 절차와 참고 문서 주소를 알려줘."
)
_REL02C_ENTITIES = [
    {"name": "os_version", "value": "Windows 11", "source": "USER_EXPLICIT"},
    {"name": "feature", "value": "WSL2 installation method", "source": "USER_EXPLICIT"},
    {"name": "documentation_type", "value": "official Microsoft documentation",
     "source": "USER_EXPLICIT"},
]
_REL02C_SCHEMA = {
    "type": "object",
    "properties": {"query": {
        "type": "string", "default": None, "description": "Search query",
    }},
}


def test_rel02c_paraphrased_entities_recover_only_literal_search_clause() -> None:
    structured = StructuredRequestV1.model_validate(_structured_dict(
        request_text=_REL02C_REQUEST, entities=_REL02C_ENTITIES,
    ))
    assert _compose_docs_search_query(
        structured=structured, raw_request_text=_REL02C_REQUEST,
        input_schema=_REL02C_SCHEMA,
    ) is None
    query = _compose_docs_search_query(
        structured=structured, raw_request_text=_REL02C_REQUEST,
        input_schema=_REL02C_SCHEMA, allow_literal_clause_recovery=True,
    )
    assert query == "Windows 11의 WSL2 설치 방법"
    assert query in _REL02C_REQUEST
    assert "installation" not in query
    assert "검색" not in query


@pytest.mark.parametrize("case", [
    "unmatched_grammar", "extra_action", "inner_action", "private_text", "unsafe_raw",
    "phone_number", "unknown_name", "duplicate_name", "non_explicit", "secret_ref",
    "write_hint", "no_risk_hint", "ambiguous", "no_anchor",
    "schema_constraint", "max_length", "explicit_query", "raw_mismatch",
])
def test_literal_clause_recovery_preserves_guards(case: str) -> None:
    import copy

    raw = _REL02C_REQUEST
    data = _structured_dict(request_text=raw, entities=copy.deepcopy(_REL02C_ENTITIES))
    schema = copy.deepcopy(_REL02C_SCHEMA)
    if case == "unmatched_grammar":
        raw = raw.replace("공식 문서에서", "인터넷에서")
    elif case == "extra_action":
        raw += " 그리고 계정을 삭제해 줘."
    elif case == "inner_action":
        raw = raw.replace("설치 방법", "설치하고 계정 삭제 방법")
    elif case == "phone_number":
        raw = raw.replace("설치 방법", "010-1234-5678 설치 방법")
    elif case == "private_text":
        raw = raw.replace("설치 방법", "비밀번호 1234")
    elif case == "unsafe_raw":
        raw = raw.replace("설치 방법", "password example")
    elif case == "unknown_name":
        data["entities"][1]["name"] = "account"
    elif case == "duplicate_name":
        data["entities"][1]["name"] = "os_version"
    elif case == "non_explicit":
        data["entities"][1]["source"] = "MODEL_DERIVED"
    elif case == "secret_ref":
        data["entities"][1]["source"] = "SECRET_REFERENCE"
    elif case == "write_hint":
        data["risk_hints"] = ["IDEMPOTENT_WRITE"]
    elif case == "no_risk_hint":
        data["risk_hints"] = []
    elif case == "ambiguous":
        data["ambiguities"] = ["unclear"]
        data["needs_clarification"] = True
    elif case == "no_anchor":
        data["entities"][0]["value"] = "Windows Server"
    elif case == "schema_constraint":
        schema["properties"]["query"]["pattern"] = "^other$"
    elif case == "max_length":
        schema["properties"]["query"]["maxLength"] = 5
    elif case == "explicit_query":
        data["entities"][1]["name"] = "query"
    if case != "raw_mismatch":
        data["request_text"] = raw
    else:
        raw += " extra"
    structured = StructuredRequestV1.model_validate(data)
    assert _compose_docs_search_query(
        structured=structured, raw_request_text=raw, input_schema=schema,
        allow_literal_clause_recovery=True,
    ) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("remote_name,policy_risk,expected", [
    ("microsoft_docs_search", "READ_ONLY", True),
    ("microsoft_docs_search", "IDEMPOTENT_WRITE", False),
    ("weather_lookup", "READ_ONLY", False),
])
async def test_rel02c_literal_recovery_in_builder(
    db_session: AsyncSession, remote_name: str, policy_risk: str, expected: bool,
) -> None:
    seeded = await _seed_building_parameters(
        db_session, entities=_REL02C_ENTITIES, required=[],
        input_schema=_REL02C_SCHEMA, remote_name=remote_name,
        request_text=_REL02C_REQUEST, docs_policy_risk=policy_risk,
    )
    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    assert outcome.is_complete is expected
    if expected:
        assert outcome.agent_request_status == AgentRequestStatus.PLANNING
        binding = outcome.bindings["query"]
        assert binding.provenance == ParameterProvenance.MODEL_DERIVED
        assert isinstance(binding.binding, LiteralBindingValue)
        assert binding.binding.value == "Windows 11의 WSL2 설치 방법"
    else:
        assert outcome.agent_request_status == AgentRequestStatus.WAITING_INPUT
        assert outcome.missing_fields == ["query"]


def test_literal_clause_recovery_is_not_wsl_specific() -> None:
    raw = "Microsoft 공식 문서에서 Azure VM의 백업 설정 방법을 검색해 줘."
    entities = [
        {"name": "product", "value": "Azure VM", "source": "USER_EXPLICIT"},
        {"name": "topic", "value": "backup configuration", "source": "USER_EXPLICIT"},
    ]
    structured = StructuredRequestV1.model_validate(_structured_dict(
        request_text=raw, entities=entities,
    ))
    assert _compose_docs_search_query(
        structured=structured, raw_request_text=raw,
        input_schema=_REL02C_SCHEMA, allow_literal_clause_recovery=True,
    ) == "Azure VM의 백업 설정 방법"


def test_document_type_alias_is_scoped_and_duplicate_fails_closed() -> None:
    entities = [
        {"name": "os_version", "value": "Windows 11", "source": "USER_EXPLICIT"},
        {"name": "feature", "value": "WSL2", "source": "USER_EXPLICIT"},
        {"name": "document_type", "value": "공식 문서", "source": "USER_EXPLICIT"},
    ]
    data = _structured_dict(request_text=_REL02C_REQUEST, entities=entities)
    structured = StructuredRequestV1.model_validate(data)
    assert _compose_docs_search_query(
        structured=structured, raw_request_text=_REL02C_REQUEST,
        input_schema=_REL02C_SCHEMA, allow_literal_clause_recovery=True,
        require_literal_clause=True,
    ) == "Windows 11의 WSL2 설치 방법"
    # An alias cannot widen the old literal-entity fallback outside the
    # explicitly recognized full request grammar.
    unsupported = _REL02C_REQUEST + " 그리고 계정을 삭제해 줘."
    assert _compose_docs_search_query(
        structured=StructuredRequestV1.model_validate(
            _structured_dict(request_text=unsupported, entities=entities)
        ),
        raw_request_text=unsupported, input_schema=_REL02C_SCHEMA,
        allow_literal_clause_recovery=True,
    ) is None
    entities.append({
        "name": "documentation_type", "value": "공식 문서", "source": "USER_EXPLICIT",
    })
    structured = StructuredRequestV1.model_validate(
        _structured_dict(request_text=_REL02C_REQUEST, entities=entities)
    )
    assert _compose_docs_search_query(
        structured=structured, raw_request_text=_REL02C_REQUEST,
        input_schema=_REL02C_SCHEMA, allow_literal_clause_recovery=True,
    ) is None


# REL-06C diagnostic masked the actual OS and renamed source labels. These
# synthetic labels exercise the observed value/provenance shapes, not raw logs.
_REL06C_PARTIAL = [
    {"name": "operating_system", "value": "Windows 11", "source": "USER_EXPLICIT"},
    {"name": "feature", "value": "WSL2", "source": "USER_EXPLICIT"},
    {"name": "query", "value": "설치 방법", "source": "USER_EXPLICIT"},
]


@pytest.mark.parametrize("case", [
    "partial_query", "before_alignment", "paraphrase", "all_literal",
    "non_wsl_product", "single_complete",
])
def test_complete_clause_recovery_across_label_variants(case: str) -> None:
    import copy

    from app.agent.docs_search_query import recover_complete_docs_search_clause

    raw = _REL02C_REQUEST
    entities = copy.deepcopy(_REL06C_PARTIAL)
    expected = "Windows 11의 WSL2 설치 방법"
    if case == "before_alignment":
        entities[2]["name"] = "requested_procedure"
    elif case == "paraphrase":
        entities = copy.deepcopy(_REL02C_ENTITIES)
    elif case == "all_literal":
        entities = copy.deepcopy(_DOCS_ENTITIES)
    elif case == "single_complete":
        entities = [{"name": "query", "value": expected, "source": "USER_EXPLICIT"}]
    elif case == "non_wsl_product":
        raw = "Microsoft 공식 문서에서 Azure VM의 백업 설정 방법을 검색해 줘."
        entities = [
            {"name": "cloud_product", "value": "Azure VM", "source": "USER_EXPLICIT"},
            {"name": "query", "value": "백업 설정 방법", "source": "USER_EXPLICIT"},
        ]
        expected = "Azure VM의 백업 설정 방법"
    structured = StructuredRequestV1.model_validate(
        _structured_dict(request_text=raw, entities=entities)
    )
    assert recover_complete_docs_search_clause(
        structured=structured, raw_request_text=raw, input_schema=_REL02C_SCHEMA,
    ) == expected


@pytest.mark.parametrize("case", [
    "unknown_ungrounded", "unknown_outside_clause", "sensitive_label",
    "duplicate_label", "non_explicit", "secret_ref", "non_string",
    "raw_sensitive", "additional_action", "ambiguous", "schema_pattern",
    "wrong_risk", "no_risk", "raw_mismatch", "single_partial",
])
def test_complete_clause_label_recovery_fails_closed(case: str) -> None:
    import copy

    from app.agent.docs_search_query import recover_complete_docs_search_clause

    raw = _REL02C_REQUEST
    entities = copy.deepcopy(_REL06C_PARTIAL)
    schema = copy.deepcopy(_REL02C_SCHEMA)
    if case == "unknown_ungrounded":
        entities[0]["value"] = "Windows Server"
    elif case == "unknown_outside_clause":
        entities[0]["value"] = "Microsoft"
    elif case == "sensitive_label":
        entities[0]["name"] = "api_key"
    elif case == "duplicate_label":
        entities[0]["name"] = "QUERY"
    elif case == "non_explicit":
        entities[0]["source"] = "MODEL_DERIVED"
    elif case == "secret_ref":
        entities[0]["source"] = "SECRET_REFERENCE"
    elif case == "non_string":
        entities[0]["value"] = 11
    elif case == "raw_sensitive":
        raw = raw.replace("설치 방법", "비밀번호 1234 설치 방법")
    elif case == "additional_action":
        raw += " 그리고 계정을 삭제해 줘."
    elif case == "schema_pattern":
        schema["properties"]["query"]["pattern"] = "^other$"
    elif case == "single_partial":
        entities = entities[2:]
    data = _structured_dict(request_text=raw, entities=entities)
    if case == "ambiguous":
        data["ambiguities"] = ["unclear"]
        data["needs_clarification"] = True
    elif case == "wrong_risk":
        data["risk_hints"] = ["IDEMPOTENT_WRITE"]
    elif case == "no_risk":
        data["risk_hints"] = []
    elif case == "raw_mismatch":
        raw += " extra"
    assert recover_complete_docs_search_clause(
        structured=StructuredRequestV1.model_validate(data),
        raw_request_text=raw,
        input_schema=schema,
    ) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [
    "partial", "no_binding", "complete_explicit", "confirmed", "unverified",
    "unverified_no_binding", "different_tool", "other_grammar", "single_complete",
    "unverified_single_partial",
])
async def test_rel06c_builder_complete_query_or_clarification(
    db_session: AsyncSession, case: str,
) -> None:
    import copy

    entities = copy.deepcopy(_REL06C_PARTIAL)
    raw = _REL02C_REQUEST
    remote_name = "microsoft_docs_search"
    expected = "Windows 11의 WSL2 설치 방법"
    provenance = ParameterProvenance.MODEL_DERIVED
    if case == "no_binding":
        entities[2]["name"] = "requested_procedure"
    elif case in ("complete_explicit", "single_complete"):
        entities[2]["value"] = expected
        if case == "single_complete":
            entities = entities[2:]
        provenance = ParameterProvenance.USER_EXPLICIT
    elif case == "unverified_single_partial":
        entities = entities[2:]
    elif case == "confirmed":
        entities[2]["source"] = "CONVERSATION_CONFIRMED"
        expected = "설치 방법"
        provenance = ParameterProvenance.CONVERSATION_CONFIRMED
    elif case in ("unverified", "unverified_no_binding"):
        entities[0]["value"] = "Windows Server"
        if case == "unverified_no_binding":
            entities[2]["name"] = "requested_procedure"
    elif case == "different_tool":
        remote_name = "other_search"
        expected = "설치 방법"
        provenance = ParameterProvenance.USER_EXPLICIT
    elif case == "other_grammar":
        raw = "설치 방법을 검색해 줘."
        entities = entities[2:]
        expected = "설치 방법"
        provenance = ParameterProvenance.USER_EXPLICIT
    seeded = await _seed_building_parameters(
        db_session, entities=entities, required=[],
        input_schema=_REL02C_SCHEMA, remote_name=remote_name,
        request_text=raw,
    )
    outcome = await ParameterBuilderService(db_session).build(
        agent_request_id=seeded["request_id"]
    )
    run = await ParameterBuildRepository(db_session).get_latest_for_agent_request(
        seeded["request_id"]
    )
    assert run is not None
    if case.startswith("unverified"):
        assert not outcome.is_complete
        assert outcome.agent_request_status == AgentRequestStatus.WAITING_INPUT
        assert outcome.missing_fields == ["query"]
        assert "query" not in outcome.bindings
        assert not run.is_complete and "query" not in run.bindings_snapshot
        clarification = await ClarificationRequestRepository(
            db_session
        ).get_open_for_agent_request(seeded["request_id"])
        assert clarification is not None
        assert clarification.request_type == "MISSING_PARAMETER"
        return
    assert outcome.is_complete
    assert outcome.agent_request_status == AgentRequestStatus.PLANNING
    assert outcome.missing_fields == []
    assert outcome.bindings["query"].model_dump(mode="json") == {
        "provenance": provenance.value,
        "binding": {"kind": "LITERAL", "value": expected},
    }
    assert run.is_complete
    assert run.bindings_snapshot["query"] == outcome.bindings["query"].model_dump(mode="json")
