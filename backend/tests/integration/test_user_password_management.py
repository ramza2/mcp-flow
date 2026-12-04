"""PostgreSQL integration coverage for OPS-USER-02 password management."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from app.auth.passwords import verify_password
from app.auth.tokens import sha256_hex
from app.bootstrap.approval_policy_manage import ADMIN_ROLE_CODE
from app.core.errors import AppError
from app.domain.enums import UserStatus
from app.repositories.role import RoleRepository
from app.repositories.session import SessionRepository
from app.repositories.user import UserRepository
from app.schemas.auth import UserCreate, UserRoleReplaceRequest
from app.services.user import UserService
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker


async def _ensure_admin_role(session: AsyncSession) -> uuid.UUID:
    roles = RoleRepository(session)
    existing = await roles.get_by_code(ADMIN_ROLE_CODE)
    if existing is not None:
        return existing.id
    role = await roles.create(code=ADMIN_ROLE_CODE, name="Administrator", description="pg admin")
    await session.flush()
    return role.id


async def _seed_admin(session: AsyncSession) -> uuid.UUID:
    suffix = uuid.uuid4().hex[:8]
    actor = await UserService(session).create(
        UserCreate(
            username=f"adm_{suffix}",
            display_name=f"Admin {suffix}",
            email=f"adm_{suffix}@example.com",
            status=UserStatus.ACTIVE,
            password="correct-horse-battery-staple",
        )
    )
    admin_role_id = await _ensure_admin_role(session)
    live = await UserRepository(session).get(actor.id)
    assert live is not None
    await UserService(session).replace_roles(
        actor.id,
        UserRoleReplaceRequest(role_ids=[admin_role_id]),
        expected_lock_version=live.lock_version,
    )
    return actor.id


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_create_with_password_roles_and_reset_revokes(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with integration_session_factory() as session:
        actor_id = await _seed_admin(session)
        role = await RoleRepository(session).create(
            code=f"r_{uuid.uuid4().hex[:6]}", name="Role", description=None
        )
        await session.commit()

        created = await UserService(session).create(
            UserCreate(
                username=f"u_{uuid.uuid4().hex[:8]}",
                display_name="Created",
                email=f"u_{uuid.uuid4().hex[:8]}@example.com",
                status=UserStatus.ACTIVE,
                password="initial-password-01",
                role_ids=[role.id],
            ),
            actor_id=actor_id,
        )
        assert created.password_hash is not None
        assert verify_password("initial-password-01", created.password_hash)
        roles = await UserService(session).list_roles(created.id)
        assert [item.id for item in roles] == [role.id]

        await SessionRepository(session).create(
            user_id=created.id,
            token_hash=sha256_hex(f"tok-{uuid.uuid4().hex}"),
            issued_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(hours=2),
        )
        await session.commit()

        refreshed = await UserRepository(session).get(created.id)
        assert refreshed is not None
        updated = await UserService(session).reset_password(
            created.id,
            password="rotated-password-02",
            actor_id=actor_id,
            expected_lock_version=refreshed.lock_version,
        )
        assert verify_password("rotated-password-02", updated.password_hash or "")
        assert not verify_password("initial-password-01", updated.password_hash or "")
        assert await SessionRepository(session).count_active_for_user(created.id) == 0


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_invalid_role_create_does_not_persist_user(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with integration_session_factory() as session:
        actor_id = await _seed_admin(session)
        username = f"bad_{uuid.uuid4().hex[:8]}"
        with pytest.raises(AppError) as raised:
            await UserService(session).create(
                UserCreate(
                    username=username,
                    display_name="Bad",
                    email=f"{username}@example.com",
                    status=UserStatus.ACTIVE,
                    password="correct-horse-battery-staple",
                    role_ids=[uuid.uuid4()],
                ),
                actor_id=actor_id,
            )
        assert raised.value.code == "VALIDATION_ERROR"
        assert await UserRepository(session).get_by_username(username) is None
