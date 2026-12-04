"""PostgreSQL integration tests for OPS-USER-01 User soft-delete."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from app.auth.tokens import sha256_hex
from app.bootstrap.approval_policy_manage import ADMIN_ROLE_CODE
from app.models.auth import User
from app.models.session import Session
from app.repositories.agent import AgentRepository
from app.repositories.resource_grant import ResourceGrantRepository
from app.repositories.role import RoleRepository, UserRoleRepository
from app.repositories.session import SessionRepository
from app.repositories.user import UserRepository
from app.schemas.auth import UserCreate, UserRoleReplaceRequest, UserUpdate
from app.services.user import UserService
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def _create_user(
    session: AsyncSession, *, username: str | None = None, status: str = "ACTIVE"
) -> User:
    suffix = uuid.uuid4().hex[:8]
    username = username or f"pg_del_{suffix}"
    return await UserService(session).create(
        UserCreate(
            username=username,
            display_name=f"PG {suffix}",
            email=f"{username}@example.com",
            status=status,  # type: ignore[arg-type]
        )
    )


async def _ensure_admin_role(session: AsyncSession) -> uuid.UUID:
    roles = RoleRepository(session)
    existing = await roles.get_by_code(ADMIN_ROLE_CODE)
    if existing is not None:
        return existing.id
    role = await roles.create(
        code=ADMIN_ROLE_CODE, name="Administrator", description="pg admin"
    )
    await session.commit()
    return role.id


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_user_soft_delete_cleanup_and_reuse_guard(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with integration_session_factory() as session:
        actor = await _create_user(session, username=f"actor_{uuid.uuid4().hex[:6]}")
        target = await _create_user(session, username=f"target_{uuid.uuid4().hex[:6]}")
        role = await RoleRepository(session).create(
            code=f"r_{uuid.uuid4().hex[:6]}", name="Role", description=None
        )
        await session.commit()

        refreshed = await UserRepository(session).get(target.id)
        assert refreshed is not None
        await UserService(session).replace_roles(
            target.id,
            UserRoleReplaceRequest(role_ids=[role.id]),
            expected_lock_version=refreshed.lock_version,
        )
        await ResourceGrantRepository(session).create(
            user_id=target.id,
            role_id=None,
            resource_type="AGENT",
            resource_id=uuid.uuid4(),
        )
        await SessionRepository(session).create(
            user_id=target.id,
            token_hash=sha256_hex(f"tok-{uuid.uuid4().hex}"),
            issued_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(hours=2),
        )
        await session.commit()

        live = await UserRepository(session).get(target.id)
        assert live is not None
        username = live.username
        email = live.email
        await UserService(session).delete(
            target.id,
            actor_id=actor.id,
            expected_lock_version=live.lock_version,
        )

        assert await UserRepository(session).get(target.id) is None
        row = (
            await session.execute(select(User).where(User.id == target.id))
        ).scalar_one()
        assert row.deleted_at is not None
        assert await UserRoleRepository(session).list_role_ids(target.id) == []
        _, grant_total = await ResourceGrantRepository(session).list_for_user(
            target.id, page=1, page_size=10
        )
        assert grant_total == 0
        sessions = list(
            (
                await session.execute(
                    select(Session).where(Session.user_id == target.id)
                )
            )
            .scalars()
            .all()
        )
        assert sessions and all(item.revoked_at is not None for item in sessions)

        with pytest.raises(Exception) as username_exc:
            await _create_user(session, username=username)
        assert getattr(username_exc.value, "code", None) == "RESOURCE_CONFLICT"

        with pytest.raises(Exception) as email_exc:
            await UserService(session).create(
                UserCreate(
                    username=f"other_{uuid.uuid4().hex[:6]}",
                    display_name="Other",
                    email=email,
                    status="ACTIVE",  # type: ignore[arg-type]
                )
            )
        assert getattr(email_exc.value, "code", None) == "RESOURCE_CONFLICT"


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_last_admin_and_dependency_guards(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with integration_session_factory() as session:
        actor = await _create_user(session)
        admin_role_id = await _ensure_admin_role(session)
        sole = await _create_user(session)
        sole_live = await UserRepository(session).get(sole.id)
        assert sole_live is not None
        await UserService(session).replace_roles(
            sole.id,
            UserRoleReplaceRequest(role_ids=[admin_role_id]),
            expected_lock_version=sole_live.lock_version,
        )
        sole_after = await UserRepository(session).get(sole.id)
        assert sole_after is not None
        with pytest.raises(Exception) as last_admin:
            await UserService(session).delete(
                sole.id,
                actor_id=actor.id,
                expected_lock_version=sole_after.lock_version,
            )
        assert getattr(last_admin.value, "code", None) == "USER_LAST_ADMIN_PROTECTED"

        owned = await _create_user(session)
        await AgentRepository(session).create(
            code=f"pg-agt-{uuid.uuid4().hex[:8]}",
            name="Owned",
            owner_id=owned.id,
        )
        await session.commit()
        owned_live = await UserRepository(session).get(owned.id)
        assert owned_live is not None
        with pytest.raises(Exception) as deps:
            await UserService(session).delete(
                owned.id,
                actor_id=actor.id,
                expected_lock_version=owned_live.lock_version,
            )
        assert getattr(deps.value, "code", None) == "USER_HAS_DEPENDENCIES"
        assert {"dependency": "AGENT", "count": 1} in getattr(
            deps.value, "details", []
        )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_self_delete_and_version_conflict(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with integration_session_factory() as session:
        actor = await _create_user(session)
        target = await _create_user(session)
        live = await UserRepository(session).get(actor.id)
        assert live is not None
        with pytest.raises(Exception) as self_delete:
            await UserService(session).delete(
                actor.id,
                actor_id=actor.id,
                expected_lock_version=live.lock_version,
            )
        assert getattr(self_delete.value, "code", None) == "USER_SELF_DELETE_FORBIDDEN"

        target_live = await UserRepository(session).get(target.id)
        assert target_live is not None
        await UserService(session).update(
            target.id,
            UserUpdate(display_name="renamed"),
            expected_lock_version=target_live.lock_version,
        )
        with pytest.raises(Exception) as conflict:
            await UserService(session).delete(
                target.id,
                actor_id=actor.id,
                expected_lock_version=target_live.lock_version,
            )
        assert getattr(conflict.value, "code", None) == "RESOURCE_VERSION_CONFLICT"
