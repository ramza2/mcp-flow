"""API tests for GET /workflows/{id}/execution-authorization (UX-05F2)."""

from __future__ import annotations

import uuid

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

API = "/api/v1/workflows"


@pytest.fixture
async def authz_client(
    unauthenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncClient:
    from app.auth.passwords import hash_password
    from app.domain.enums import UserStatus
    from app.repositories.user import UserRepository

    client = unauthenticated_db_client
    username = f"wf-authz-{uuid.uuid4().hex[:10]}"
    password = "correct-horse-battery-staple"
    async with db_session_factory() as session:
        user = await UserRepository(session).create(
            username=username,
            display_name="WF Authz API",
            email=f"{username}@example.com",
            status=UserStatus.ACTIVE,
        )
        await UserRepository(session).set_password_hash(user.id, hash_password(password))
        await session.commit()
        client.authz_user_id = user.id  # type: ignore[attr-defined]
        client.authz_username = username  # type: ignore[attr-defined]
        client.authz_password = password  # type: ignore[attr-defined]

    login = await client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": password},
    )
    assert login.status_code == 200, login.text
    csrf = await client.get("/api/v1/auth/csrf")
    assert csrf.status_code == 200
    client.headers["X-CSRF-Token"] = csrf.json()["csrf_token"]
    return client


async def _create_workflow(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> uuid.UUID:
    from app.schemas.workflow import WorkflowCreate
    from app.services.workflow import WorkflowService

    async with db_session_factory() as session:
        workflow = await WorkflowService(session).create(
            WorkflowCreate(name="Authz WF", visibility="PRIVATE")
        )
        await session.commit()
        return workflow.id


async def _grant_workflow_execute_role(
    db_session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: uuid.UUID,
    with_permission: bool = True,
) -> uuid.UUID:
    """Attach a role (optionally with workflow.execute) and return role_id."""
    from app.repositories.role import PermissionRepository
    from app.repositories.user import UserRepository
    from app.schemas.auth import (
        RoleCreate,
        RolePermissionReplaceRequest,
        UserRoleReplaceRequest,
    )
    from app.services.role import RoleService
    from app.services.user import UserService

    async with db_session_factory() as session:
        role = await RoleService(session).create(
            RoleCreate(code=f"wf-az-{uuid.uuid4().hex[:8]}", name="WF Authz Role")
        )
        if with_permission:
            perm = await PermissionRepository(session).get_by_code("workflow.execute")
            assert perm is not None
            await RoleService(session).replace_permissions(
                role.id,
                RolePermissionReplaceRequest(permission_ids=[perm.id]),
                expected_lock_version=1,
            )
        user = await UserRepository(session).get(user_id)
        assert user is not None
        await UserService(session).replace_roles(
            user_id,
            UserRoleReplaceRequest(role_ids=[role.id]),
            expected_lock_version=int(user.lock_version),
        )
        await session.commit()
        return role.id


async def _grant_workflow_resource(
    db_session_factory: async_sessionmaker[AsyncSession],
    *,
    workflow_id: uuid.UUID,
    user_id: uuid.UUID | None = None,
    role_id: uuid.UUID | None = None,
) -> uuid.UUID:
    from app.domain.enums import ResourceGrantResourceType
    from app.schemas.auth import ResourceGrantCreate
    from app.services.authorization import ResourceGrantService

    async with db_session_factory() as session:
        grants = ResourceGrantService(session)
        body = ResourceGrantCreate(
            resource_type=ResourceGrantResourceType.WORKFLOW,
            resource_id=workflow_id,
        )
        if user_id is not None:
            grant = await grants.create_for_user(user_id, body)
        else:
            assert role_id is not None
            grant = await grants.create_for_role(role_id, body)
        await session.commit()
        return grant.id


def _url(workflow_id: uuid.UUID) -> str:
    return f"{API}/{workflow_id}/execution-authorization"


@pytest.mark.asyncio
async def test_openapi_exposes_get_only_execution_authorization(db_app) -> None:
    paths = db_app.openapi()["paths"]
    path = "/api/v1/workflows/{workflow_id}/execution-authorization"
    assert path in paths
    methods = {
        m.lower()
        for m in paths[path]
        if m.lower() not in {"parameters", "head", "options"}
    }
    assert methods == {"get"}
    operation = paths[path]["get"]
    schema = operation["responses"]["200"]["content"]["application/json"]["schema"]
    # AuthorizationDecision fields
    props = schema.get("properties") or schema.get("$ref")
    assert props is not None
    params = operation.get("parameters") or []
    param_names = {p.get("name") for p in params if isinstance(p, dict)}
    assert "user_id" not in param_names


@pytest.mark.asyncio
async def test_unauthenticated_rejected(
    unauthenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    wf_id = await _create_workflow(db_session_factory)
    response = await unauthenticated_db_client.get(_url(wf_id))
    assert response.status_code in {401, 403}


@pytest.mark.asyncio
async def test_missing_workflow_404(authz_client: AsyncClient) -> None:
    response = await authz_client.get(_url(uuid.uuid4()))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_direct_grant_allowed(
    authz_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id = authz_client.authz_user_id  # type: ignore[attr-defined]
    wf_id = await _create_workflow(db_session_factory)
    await _grant_workflow_execute_role(db_session_factory, user_id=user_id)
    await _grant_workflow_resource(db_session_factory, workflow_id=wf_id, user_id=user_id)

    response = await authz_client.get(_url(wf_id))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body == {"allowed": True, "reason_code": "ALLOWED"}
    assert "grants" not in body
    assert "user_id" not in body


@pytest.mark.asyncio
async def test_role_inherited_grant_allowed(
    authz_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id = authz_client.authz_user_id  # type: ignore[attr-defined]
    wf_id = await _create_workflow(db_session_factory)
    role_id = await _grant_workflow_execute_role(db_session_factory, user_id=user_id)
    await _grant_workflow_resource(db_session_factory, workflow_id=wf_id, role_id=role_id)

    response = await authz_client.get(_url(wf_id))
    assert response.status_code == 200, response.text
    assert response.json() == {"allowed": True, "reason_code": "ALLOWED"}


@pytest.mark.asyncio
async def test_client_supplied_user_id_ignored_current_principal_only(
    authz_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Query/body user_id must not switch the decision to another user."""
    from app.auth.passwords import hash_password
    from app.domain.enums import UserStatus
    from app.repositories.user import UserRepository

    current_user_id = authz_client.authz_user_id  # type: ignore[attr-defined]
    wf_id = await _create_workflow(db_session_factory)

    async with db_session_factory() as session:
        other = await UserRepository(session).create(
            username=f"other-authz-{uuid.uuid4().hex[:8]}",
            display_name="Other Authz",
            email=f"other-authz-{uuid.uuid4().hex[:8]}@example.com",
            status=UserStatus.ACTIVE,
        )
        await UserRepository(session).set_password_hash(
            other.id, hash_password("correct-horse-battery-staple")
        )
        await session.commit()
        other_id = other.id

    # Only the *other* user has execute permission + WORKFLOW grant.
    await _grant_workflow_execute_role(db_session_factory, user_id=other_id)
    await _grant_workflow_resource(
        db_session_factory, workflow_id=wf_id, user_id=other_id
    )
    # Current principal has neither permission nor grant.
    await _grant_workflow_execute_role(
        db_session_factory, user_id=current_user_id, with_permission=False
    )

    response = await authz_client.get(
        _url(wf_id),
        params={"user_id": str(other_id)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["allowed"] is False
    assert body["reason_code"] in {"PERMISSION_MISSING", "RESOURCE_GRANT_MISSING"}
    assert body != {"allowed": True, "reason_code": "ALLOWED"}
    assert "grants" not in body
    assert str(other_id) not in response.text


@pytest.mark.asyncio
async def test_permission_missing(
    authz_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id = authz_client.authz_user_id  # type: ignore[attr-defined]
    wf_id = await _create_workflow(db_session_factory)
    await _grant_workflow_execute_role(db_session_factory, user_id=user_id, with_permission=False)
    await _grant_workflow_resource(db_session_factory, workflow_id=wf_id, user_id=user_id)

    response = await authz_client.get(_url(wf_id))
    assert response.status_code == 200
    assert response.json() == {
        "allowed": False,
        "reason_code": "PERMISSION_MISSING",
    }


@pytest.mark.asyncio
async def test_resource_grant_missing(
    authz_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id = authz_client.authz_user_id  # type: ignore[attr-defined]
    wf_id = await _create_workflow(db_session_factory)
    await _grant_workflow_execute_role(db_session_factory, user_id=user_id)

    response = await authz_client.get(_url(wf_id))
    assert response.status_code == 200
    assert response.json() == {
        "allowed": False,
        "reason_code": "RESOURCE_GRANT_MISSING",
    }


@pytest.mark.asyncio
async def test_inactive_user(
    authz_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from app.domain.enums import UserStatus
    from app.repositories.user import UserRepository

    user_id = authz_client.authz_user_id  # type: ignore[attr-defined]
    wf_id = await _create_workflow(db_session_factory)
    await _grant_workflow_execute_role(db_session_factory, user_id=user_id)
    await _grant_workflow_resource(db_session_factory, workflow_id=wf_id, user_id=user_id)

    async with db_session_factory() as session:
        user = await UserRepository(session).get(user_id)
        assert user is not None
        user.status = UserStatus.INACTIVE.value
        await session.commit()

    response = await authz_client.get(_url(wf_id))
    # Session may reject inactive users, or authorize_resource returns decision.
    if response.status_code == 200:
        body = response.json()
        assert body["allowed"] is False
        assert body["reason_code"] in {"USER_NOT_ACTIVE", "USER_NOT_FOUND"}
    else:
        assert response.status_code in {401, 403}


@pytest.mark.asyncio
async def test_grant_revoked_then_denied(
    authz_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    user_id = authz_client.authz_user_id  # type: ignore[attr-defined]
    wf_id = await _create_workflow(db_session_factory)
    await _grant_workflow_execute_role(db_session_factory, user_id=user_id)
    grant_id = await _grant_workflow_resource(
        db_session_factory, workflow_id=wf_id, user_id=user_id
    )

    allowed = await authz_client.get(_url(wf_id))
    assert allowed.json()["allowed"] is True

    from app.services.authorization import ResourceGrantService

    async with db_session_factory() as session:
        await ResourceGrantService(session).delete_for_user(user_id, grant_id)

    denied = await authz_client.get(_url(wf_id))
    assert denied.status_code == 200
    assert denied.json() == {
        "allowed": False,
        "reason_code": "RESOURCE_GRANT_MISSING",
    }


@pytest.mark.asyncio
async def test_get_has_no_write_side_effects(
    authz_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    from app.models.audit import AuditEvent
    from app.repositories.resource_grant import ResourceGrantRepository
    from app.services.workflow import WorkflowService
    from sqlalchemy import func, select

    user_id = authz_client.authz_user_id  # type: ignore[attr-defined]
    wf_id = await _create_workflow(db_session_factory)
    await _grant_workflow_execute_role(db_session_factory, user_id=user_id)
    await _grant_workflow_resource(db_session_factory, workflow_id=wf_id, user_id=user_id)

    async with db_session_factory() as session:
        before = await WorkflowService(session).get(wf_id)
        before_lock = int(before.lock_version)
        before_updated = before.updated_at
        before_grants = await ResourceGrantRepository(session).list_for_user(
            user_id, page=1, page_size=100
        )
        before_grant_count = before_grants[1]
        before_audit = (
            await session.execute(select(func.count()).select_from(AuditEvent))
        ).scalar_one()

    response = await authz_client.get(_url(wf_id))
    assert response.status_code == 200
    assert response.json()["allowed"] is True

    async with db_session_factory() as session:
        after = await WorkflowService(session).get(wf_id)
        assert int(after.lock_version) == before_lock
        assert after.updated_at == before_updated
        after_grants = await ResourceGrantRepository(session).list_for_user(
            user_id, page=1, page_size=100
        )
        assert after_grants[1] == before_grant_count
        after_audit = (
            await session.execute(select(func.count()).select_from(AuditEvent))
        ).scalar_one()
        assert after_audit == before_audit
