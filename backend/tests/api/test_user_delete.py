"""SQLite API tests for OPS-USER-01 soft-delete User."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from app.auth.tokens import sha256_hex
from app.bootstrap.approval_policy_manage import ADMIN_ROLE_CODE
from app.domain.enums import AuditActorType, UserStatus
from app.models.audit import AuditEvent
from app.models.auth import User
from app.models.execution import Execution
from app.models.session import Session
from app.repositories.agent import AgentRepository
from app.repositories.resource_grant import ResourceGrantRepository
from app.repositories.role import RoleRepository, UserRoleRepository
from app.repositories.session import SessionRepository
from app.repositories.user import UserRepository
from app.schemas.auth import UserRoleReplaceRequest
from app.services.user import UserService
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

USERS = "/api/v1/users"
AUTH = "/api/v1/auth"


@pytest.fixture
async def db_client(authenticated_db_client: AsyncClient) -> AsyncClient:
    return authenticated_db_client


def _user_body(**overrides: Any) -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:8]
    payload = {
        "username": f"del_{suffix}",
        "display_name": f"Delete {suffix}",
        "email": f"del_{suffix}@example.com",
        "status": "ACTIVE",
    }
    payload.update(overrides)
    return payload


async def _create_user(client: AsyncClient, **overrides: Any) -> dict[str, Any]:
    response = await client.post(USERS, json=_user_body(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


async def _actor_user_id(client: AsyncClient) -> str:
    session = await client.get(f"{AUTH}/session")
    assert session.status_code == 200, session.text
    return session.json()["user"]["id"]


async def _ensure_admin_role(
    db_session_factory: async_sessionmaker[AsyncSession],
) -> uuid.UUID:
    async with db_session_factory() as session:
        roles = RoleRepository(session)
        existing = await roles.get_by_code(ADMIN_ROLE_CODE)
        if existing is not None:
            return existing.id
        role = await roles.create(
            code=ADMIN_ROLE_CODE,
            name="Administrator",
            description="test admin",
        )
        await session.commit()
        return role.id


async def _assign_admin(
    db_session_factory: async_sessionmaker[AsyncSession],
    *,
    user_id: uuid.UUID,
    admin_role_id: uuid.UUID,
) -> None:
    async with db_session_factory() as session:
        user = await UserRepository(session).get(user_id)
        assert user is not None
        await UserService(session).replace_roles(
            user_id,
            UserRoleReplaceRequest(role_ids=[admin_role_id]),
            expected_lock_version=user.lock_version,
        )


@pytest.mark.asyncio
async def test_delete_user_soft_delete_and_cleanup(
    db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    created = await _create_user(db_client)
    user_id = uuid.UUID(created["id"])

    async with db_session_factory() as session:
        role = await RoleRepository(session).create(
            code=f"ops_{uuid.uuid4().hex[:6]}",
            name="Ops",
            description=None,
        )
        await session.commit()
        role_id = role.id

    async with db_session_factory() as session:
        user = await UserRepository(session).get(user_id)
        assert user is not None
        await UserService(session).replace_roles(
            user_id,
            UserRoleReplaceRequest(role_ids=[role_id]),
            expected_lock_version=user.lock_version,
        )

    async with db_session_factory() as session:
        await ResourceGrantRepository(session).create(
            user_id=user_id,
            role_id=None,
            resource_type="MCP_TOOL",
            resource_id=uuid.uuid4(),
        )
        await SessionRepository(session).create(
            user_id=user_id,
            token_hash=sha256_hex(f"raw-{uuid.uuid4().hex}"),
            issued_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
            csrf_token_hash=sha256_hex("csrf"),
        )
        await session.commit()

    detail = await db_client.get(f"{USERS}/{created['id']}")
    assert detail.status_code == 200
    lock_version = detail.json()["lock_version"]

    deleted = await db_client.delete(
        f"{USERS}/{created['id']}",
        headers={"If-Match": str(lock_version)},
    )
    assert deleted.status_code == 204, deleted.text

    missing = await db_client.get(f"{USERS}/{created['id']}")
    assert missing.status_code == 404

    listing = await db_client.get(USERS, params={"q": created["username"]})
    assert listing.status_code == 200
    assert all(item["id"] != created["id"] for item in listing.json()["items"])

    async with db_session_factory() as session:
        deleted_row = (
            await session.execute(select(User).where(User.id == user_id))
        ).scalar_one()
        assert deleted_row.deleted_at is not None
        assert deleted_row.username == created["username"]
        assert deleted_row.email == created["email"]

        roles = await UserRoleRepository(session).list_role_ids(user_id)
        assert roles == []

        grants, total = await ResourceGrantRepository(session).list_for_user(
            user_id, page=1, page_size=20
        )
        assert total == 0
        assert grants == []

        active_sessions = await SessionRepository(session).count_active_for_user(
            user_id
        )
        assert active_sessions == 0
        sessions = list(
            (
                await session.execute(
                    select(Session).where(Session.user_id == user_id)
                )
            )
            .scalars()
            .all()
        )
        assert sessions
        assert all(item.revoked_at is not None for item in sessions)

        audits = list(
            (
                await session.execute(
                    select(AuditEvent).where(
                        AuditEvent.action == "user.delete",
                        AuditEvent.resource_id == str(user_id),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(audits) == 1
        assert audits[0].actor_type == AuditActorType.USER.value
        assert audits[0].result == "SUCCESS"


@pytest.mark.asyncio
async def test_delete_requires_if_match_and_rejects_self(
    db_client: AsyncClient,
) -> None:
    created = await _create_user(db_client)
    missing_header = await db_client.delete(f"{USERS}/{created['id']}")
    assert missing_header.status_code == 422

    actor_id = await _actor_user_id(db_client)
    self_detail = await db_client.get(f"{USERS}/{actor_id}")
    assert self_detail.status_code == 200
    self_delete = await db_client.delete(
        f"{USERS}/{actor_id}",
        headers={"If-Match": str(self_detail.json()["lock_version"])},
    )
    assert self_delete.status_code == 409
    assert self_delete.json()["error"]["code"] == "USER_SELF_DELETE_FORBIDDEN"


@pytest.mark.asyncio
async def test_delete_version_conflict(db_client: AsyncClient) -> None:
    created = await _create_user(db_client)
    conflict = await db_client.delete(
        f"{USERS}/{created['id']}",
        headers={"If-Match": "999"},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "RESOURCE_VERSION_CONFLICT"


@pytest.mark.asyncio
async def test_delete_last_active_admin_blocked(
    db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    admin_role_id = await _ensure_admin_role(db_session_factory)
    sole = await _create_user(db_client)
    await _assign_admin(
        db_session_factory,
        user_id=uuid.UUID(sole["id"]),
        admin_role_id=admin_role_id,
    )
    detail = await db_client.get(f"{USERS}/{sole['id']}")
    assert detail.status_code == 200

    blocked = await db_client.delete(
        f"{USERS}/{sole['id']}",
        headers={"If-Match": str(detail.json()["lock_version"])},
    )
    assert blocked.status_code == 409
    body = blocked.json()["error"]
    assert body["code"] == "USER_LAST_ADMIN_PROTECTED"
    assert body["details"] == [{"dependency": "ACTIVE_ADMIN", "count": 1}]

    other = await _create_user(db_client)
    await _assign_admin(
        db_session_factory,
        user_id=uuid.UUID(other["id"]),
        admin_role_id=admin_role_id,
    )
    refreshed = await db_client.get(f"{USERS}/{sole['id']}")
    allowed = await db_client.delete(
        f"{USERS}/{sole['id']}",
        headers={"If-Match": str(refreshed.json()["lock_version"])},
    )
    assert allowed.status_code == 204, allowed.text


@pytest.mark.asyncio
async def test_delete_blocked_by_owned_agent(
    db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    created = await _create_user(db_client)
    user_id = uuid.UUID(created["id"])
    async with db_session_factory() as session:
        await AgentRepository(session).create(
            code=f"agt-{uuid.uuid4().hex[:8]}",
            name="Owned Agent",
            description=None,
            visibility="PRIVATE",
            owner_id=user_id,
            status="DRAFT",
        )
        await session.commit()

    detail = await db_client.get(f"{USERS}/{created['id']}")
    blocked = await db_client.delete(
        f"{USERS}/{created['id']}",
        headers={"If-Match": str(detail.json()["lock_version"])},
    )
    assert blocked.status_code == 409
    error = blocked.json()["error"]
    assert error["code"] == "USER_HAS_DEPENDENCIES"
    assert {"dependency": "AGENT", "count": 1} in error["details"]


@pytest.mark.asyncio
async def test_delete_blocked_by_active_execution(
    db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    created = await _create_user(db_client)
    user_id = uuid.UUID(created["id"])
    now = datetime.now(UTC)
    async with db_session_factory() as session:
        session.add(
            Execution(
                id=uuid.uuid4(),
                source_type="MANUAL_TOOL_TEST",
                trigger_type="USER",
                requester_id=user_id,
                status="RUNNING",
                plan_schema_version="1.0",
                plan_snapshot={"steps": []},
                plan_hash="a" * 64,
                input_snapshot={},
                policy_snapshot={},
                requested_at=now,
                lock_version=1,
            )
        )
        await session.commit()

    detail = await db_client.get(f"{USERS}/{created['id']}")
    blocked = await db_client.delete(
        f"{USERS}/{created['id']}",
        headers={"If-Match": str(detail.json()["lock_version"])},
    )
    assert blocked.status_code == 409
    error = blocked.json()["error"]
    assert error["code"] == "USER_HAS_DEPENDENCIES"
    assert {"dependency": "ACTIVE_EXECUTION", "count": 1} in error["details"]


@pytest.mark.asyncio
async def test_deleted_username_and_email_cannot_be_reused(
    db_client: AsyncClient,
) -> None:
    created = await _create_user(db_client)
    deleted = await db_client.delete(
        f"{USERS}/{created['id']}",
        headers={"If-Match": str(created["lock_version"])},
    )
    assert deleted.status_code == 204, deleted.text

    username_reuse = await db_client.post(
        USERS,
        json=_user_body(username=created["username"]),
    )
    assert username_reuse.status_code == 409
    assert username_reuse.json()["error"]["code"] == "RESOURCE_CONFLICT"

    email_reuse = await db_client.post(
        USERS,
        json=_user_body(email=created["email"]),
    )
    assert email_reuse.status_code == 409
    assert email_reuse.json()["error"]["code"] == "RESOURCE_CONFLICT"


@pytest.mark.asyncio
async def test_inactive_admin_does_not_count_as_last_admin(
    db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    admin_role_id = await _ensure_admin_role(db_session_factory)
    active = await _create_user(db_client)
    inactive = await _create_user(db_client, status=UserStatus.INACTIVE.value)
    await _assign_admin(
        db_session_factory,
        user_id=uuid.UUID(active["id"]),
        admin_role_id=admin_role_id,
    )
    await _assign_admin(
        db_session_factory,
        user_id=uuid.UUID(inactive["id"]),
        admin_role_id=admin_role_id,
    )
    detail = await db_client.get(f"{USERS}/{active['id']}")
    blocked = await db_client.delete(
        f"{USERS}/{active['id']}",
        headers={"If-Match": str(detail.json()["lock_version"])},
    )
    assert blocked.status_code == 409
    assert blocked.json()["error"]["code"] == "USER_LAST_ADMIN_PROTECTED"
