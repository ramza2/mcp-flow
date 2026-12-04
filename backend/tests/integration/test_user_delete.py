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
from app.schemas.agent import AgentCreate
from app.schemas.auth import UserCreate, UserRoleReplaceRequest, UserUpdate
from app.services.agent import AgentService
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


async def _grant_admin(
    session: AsyncSession, *, user_id: uuid.UUID, admin_role_id: uuid.UUID
) -> None:
    live = await UserRepository(session).get(user_id)
    assert live is not None
    await UserService(session).replace_roles(
        user_id,
        UserRoleReplaceRequest(role_ids=[admin_role_id]),
        expected_lock_version=live.lock_version,
    )


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_user_soft_delete_cleanup_and_reuse_guard(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with integration_session_factory() as session:
        admin_role_id = await _ensure_admin_role(session)
        actor = await _create_user(session, username=f"actor_{uuid.uuid4().hex[:6]}")
        await _grant_admin(session, user_id=actor.id, admin_role_id=admin_role_id)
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

        # Existing email contract remains — soft-deleted emails may be reused.
        reused = await UserService(session).create(
            UserCreate(
                username=f"other_{uuid.uuid4().hex[:6]}",
                display_name="Other",
                email=email,
                status="ACTIVE",  # type: ignore[arg-type]
            )
        )
        assert reused.email == email


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_last_admin_and_dependency_guards(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with integration_session_factory() as session:
        admin_role_id = await _ensure_admin_role(session)
        actor = await _create_user(session)
        await _grant_admin(session, user_id=actor.id, admin_role_id=admin_role_id)
        actor_live = await UserRepository(session).get(actor.id)
        assert actor_live is not None

        # Sole ACTIVE ADMIN cannot demote or deactivate themselves.
        with pytest.raises(Exception) as last_admin_status:
            await UserService(session).update(
                actor.id,
                UserUpdate(status="INACTIVE"),  # type: ignore[arg-type]
                actor_id=actor.id,
                expected_lock_version=actor_live.lock_version,
            )
        assert getattr(last_admin_status.value, "code", None) == (
            "USER_LAST_ADMIN_PROTECTED"
        )

        with pytest.raises(Exception) as last_admin_role:
            await UserService(session).replace_roles(
                actor.id,
                UserRoleReplaceRequest(role_ids=[]),
                actor_id=actor.id,
                expected_lock_version=actor_live.lock_version,
            )
        assert getattr(last_admin_role.value, "code", None) == (
            "USER_LAST_ADMIN_PROTECTED"
        )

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
async def test_pg_concurrent_last_admin_status_change(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    import asyncio

    from app.core.errors import AppError

    async with integration_session_factory() as setup:
        admin_role_id = await _ensure_admin_role(setup)
        first = await _create_user(setup)
        second = await _create_user(setup)
        for target in (first, second):
            await _grant_admin(setup, user_id=target.id, admin_role_id=admin_role_id)
        first_live = await UserRepository(setup).get(first.id)
        second_live = await UserRepository(setup).get(second.id)
        assert first_live is not None and second_live is not None
        first_version = first_live.lock_version
        second_version = second_live.lock_version
        first_id = first.id
        second_id = second.id

    async def deactivate(
        *,
        actor_id: uuid.UUID,
        target_id: uuid.UUID,
        lock_version: int,
    ) -> str:
        async with integration_session_factory() as session:
            try:
                await UserService(session).update(
                    target_id,
                    UserUpdate(status="INACTIVE"),  # type: ignore[arg-type]
                    actor_id=actor_id,
                    expected_lock_version=lock_version,
                )
                return "ok"
            except AppError as exc:
                return exc.code

    # Each ACTIVE ADMIN tries to deactivate the other concurrently.
    results = await asyncio.gather(
        deactivate(
            actor_id=first_id, target_id=second_id, lock_version=second_version
        ),
        deactivate(
            actor_id=second_id, target_id=first_id, lock_version=first_version
        ),
    )
    assert results.count("ok") == 1
    # Loser may see last-admin protection or lose ADMIN eligibility after the winner commits.
    assert any(
        code in {"USER_LAST_ADMIN_PROTECTED", "FORBIDDEN"}
        for code in results
        if code != "ok"
    )

    async with integration_session_factory() as session:
        active_admins = 0
        for user_id in (first_id, second_id):
            user = await UserRepository(session).get(user_id)
            if user is None or user.status != "ACTIVE":
                continue
            roles = await UserService(session).list_roles(user_id)
            if any(role.code == ADMIN_ROLE_CODE for role in roles):
                active_admins += 1
        assert active_admins == 1


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_delete_vs_owned_agent_create_race(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Soft-delete and Agent create serialize on the owner row."""
    import asyncio

    from app.core.errors import AppError
    from app.models.agent import Agent
    from sqlalchemy import func

    async with integration_session_factory() as setup:
        admin_role_id = await _ensure_admin_role(setup)
        actor = await _create_user(setup)
        await _grant_admin(setup, user_id=actor.id, admin_role_id=admin_role_id)
        owner = await _create_user(setup)
        owner_live = await UserRepository(setup).get(owner.id)
        assert owner_live is not None
        actor_id = actor.id
        owner_id = owner.id
        owner_version = owner_live.lock_version

    async def soft_delete() -> str:
        async with integration_session_factory() as session:
            try:
                await UserService(session).delete(
                    owner_id,
                    actor_id=actor_id,
                    expected_lock_version=owner_version,
                )
                return "deleted"
            except AppError as exc:
                return exc.code

    async def create_agent() -> str:
        async with integration_session_factory() as session:
            try:
                await AgentService(session).create(
                    AgentCreate(name=f"race-{uuid.uuid4().hex[:6]}"),
                    owner_id=owner_id,
                )
                return "created"
            except AppError as exc:
                return exc.code

    results = await asyncio.gather(soft_delete(), create_agent())
    assert set(results) <= {
        "deleted",
        "created",
        "FORBIDDEN",
        "USER_HAS_DEPENDENCIES",
    }
    assert "deleted" in results or "created" in results

    async with integration_session_factory() as session:
        owner_row = (
            await session.execute(select(User).where(User.id == owner_id))
        ).scalar_one()
        agent_count = int(
            (
                await session.execute(
                    select(func.count())
                    .select_from(Agent)
                    .where(Agent.owner_id == owner_id, Agent.deleted_at.is_(None))
                )
            ).scalar_one()
        )

    if owner_row.deleted_at is not None:
        # Delete won: no live owned Agent may remain.
        assert agent_count == 0
        assert "created" not in results
    else:
        # Create won first: delete must observe the dependency and fail closed.
        assert agent_count >= 1
        assert "USER_HAS_DEPENDENCIES" in results
        assert "deleted" not in results


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_self_delete_and_version_conflict(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with integration_session_factory() as session:
        admin_role_id = await _ensure_admin_role(session)
        actor = await _create_user(session)
        await _grant_admin(session, user_id=actor.id, admin_role_id=admin_role_id)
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
        # Capture a plain int before update — returning ORM rows mutate the
        # identity-map instance under expire_on_commit=False.
        stale_lock_version = int(target_live.lock_version)
        await UserService(session).update(
            target.id,
            UserUpdate(display_name="renamed"),
            actor_id=actor.id,
            expected_lock_version=stale_lock_version,
        )
        with pytest.raises(Exception) as conflict:
            await UserService(session).delete(
                target.id,
                actor_id=actor.id,
                expected_lock_version=stale_lock_version,
            )
        assert getattr(conflict.value, "code", None) == "RESOURCE_VERSION_CONFLICT"
