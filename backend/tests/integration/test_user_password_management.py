"""PostgreSQL integration coverage for OPS-USER-02 password management."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from app.audit.writer import ACTION_USER_PASSWORD_RESET
from app.auth.passwords import verify_password
from app.auth.tokens import sha256_hex
from app.bootstrap.approval_policy_manage import ADMIN_ROLE_CODE
from app.core.config import get_settings
from app.core.errors import AppError
from app.domain.enums import UserStatus
from app.models.audit import AuditEvent
from app.models.auth import User
from app.repositories.role import RoleRepository
from app.repositories.session import SessionRepository
from app.repositories.user import UserRepository
from app.schemas.auth import UserCreate, UserRoleReplaceRequest
from app.services.authentication import AuthenticationService
from app.services.user import UserService
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

OLD_PASSWORD = "initial-password-01"
NEW_PASSWORD = "rotated-password-02"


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
                password=OLD_PASSWORD,
                role_ids=[role.id],
            ),
            actor_id=actor_id,
        )
        assert created.password_hash is not None
        assert verify_password(OLD_PASSWORD, created.password_hash)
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
        before_version = int(refreshed.lock_version)
        updated = await UserService(session).reset_password(
            created.id,
            password=NEW_PASSWORD,
            actor_id=actor_id,
            expected_lock_version=before_version,
        )
        assert verify_password(NEW_PASSWORD, updated.password_hash or "")
        assert not verify_password(OLD_PASSWORD, updated.password_hash or "")
        assert await SessionRepository(session).count_active_for_user(created.id) == 0

        audits = (
            (
                await session.execute(
                    select(AuditEvent).where(
                        AuditEvent.action == ACTION_USER_PASSWORD_RESET,
                        AuditEvent.resource_id == str(created.id),
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(audits) == 1
        assert (audits[0].before_data or {}).get("lock_version") == before_version
        assert (audits[0].after_data or {}).get("lock_version") == before_version + 1
        assert updated.lock_version == before_version + 1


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


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_login_vs_password_reset_orders_and_race(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Login and admin reset serialize; old password never leaves a lasting session."""
    settings = get_settings()

    async with integration_session_factory() as setup:
        actor_id = await _seed_admin(setup)
        target = await UserService(setup).create(
            UserCreate(
                username=f"race_{uuid.uuid4().hex[:8]}",
                display_name="Race",
                email=f"race_{uuid.uuid4().hex[:8]}@example.com",
                status=UserStatus.ACTIVE,
                password=OLD_PASSWORD,
            ),
            actor_id=actor_id,
        )
        await SessionRepository(setup).create(
            user_id=target.id,
            token_hash=sha256_hex(f"pre-{uuid.uuid4().hex}"),
            issued_at=datetime.now(UTC),
            expires_at=datetime.now(UTC) + timedelta(hours=1),
        )
        await setup.commit()
        target_id = target.id
        username = target.username
        lock_version = int(target.lock_version)

    # Order A: login first, then reset — existing + new sessions revoked.
    async with integration_session_factory() as session:
        login = await AuthenticationService(session, settings).login(
            username=username, password=OLD_PASSWORD
        )
        assert login.raw_session_token
        assert await SessionRepository(session).count_active_for_user(target_id) >= 1
        live = await UserRepository(session).get(target_id)
        assert live is not None
        await UserService(session).reset_password(
            target_id,
            password=NEW_PASSWORD,
            actor_id=actor_id,
            expected_lock_version=int(live.lock_version),
        )
        assert await SessionRepository(session).count_active_for_user(target_id) == 0

    with pytest.raises(AppError) as old_login:
        async with integration_session_factory() as session:
            await AuthenticationService(session, settings).login(
                username=username, password=OLD_PASSWORD
            )
    assert old_login.value.code == "AUTH_INVALID_CREDENTIALS"

    async with integration_session_factory() as session:
        ok = await AuthenticationService(session, settings).login(
            username=username, password=NEW_PASSWORD
        )
        assert ok.raw_session_token
        live = await UserRepository(session).get(target_id)
        assert live is not None
        # Restore known password/version for next scenarios.
        await UserService(session).reset_password(
            target_id,
            password=OLD_PASSWORD,
            actor_id=actor_id,
            expected_lock_version=int(live.lock_version),
        )

    # Order B: reset first, then old-password login fails.
    async with integration_session_factory() as session:
        live = await UserRepository(session).get(target_id)
        assert live is not None
        await UserService(session).reset_password(
            target_id,
            password=NEW_PASSWORD,
            actor_id=actor_id,
            expected_lock_version=int(live.lock_version),
        )
    with pytest.raises(AppError) as after_reset:
        async with integration_session_factory() as session:
            await AuthenticationService(session, settings).login(
                username=username, password=OLD_PASSWORD
            )
    assert after_reset.value.code == "AUTH_INVALID_CREDENTIALS"

    async with integration_session_factory() as session:
        live = await UserRepository(session).get(target_id)
        assert live is not None
        await UserService(session).reset_password(
            target_id,
            password=OLD_PASSWORD,
            actor_id=actor_id,
            expected_lock_version=int(live.lock_version),
        )
        lock_version = int(
            (await UserRepository(session).get(target_id)).lock_version  # type: ignore[union-attr]
        )

    async def login_side() -> str:
        async with integration_session_factory() as session:
            try:
                await AuthenticationService(session, settings).login(
                    username=username, password=OLD_PASSWORD
                )
                return "login"
            except AppError as exc:
                return exc.code

    async def reset_side() -> str:
        async with integration_session_factory() as session:
            try:
                await UserService(session).reset_password(
                    target_id,
                    password=NEW_PASSWORD,
                    actor_id=actor_id,
                    expected_lock_version=lock_version,
                )
                return "reset"
            except AppError as exc:
                return exc.code

    results = await asyncio.gather(login_side(), reset_side())
    assert "reset" in results or "RESOURCE_VERSION_CONFLICT" in results

    async with integration_session_factory() as session:
        row = await UserRepository(session).get(target_id)
        assert row is not None
        # Durable invariant: if reset committed, only NEW works and no stale sessions.
        if verify_password(NEW_PASSWORD, row.password_hash or ""):
            assert not verify_password(OLD_PASSWORD, row.password_hash or "")
            assert await SessionRepository(session).count_active_for_user(target_id) == 0
            with pytest.raises(AppError):
                await AuthenticationService(session, settings).login(
                    username=username, password=OLD_PASSWORD
                )
        else:
            assert verify_password(OLD_PASSWORD, row.password_hash or "")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_login_vs_soft_delete_race(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    settings = get_settings()

    async with integration_session_factory() as setup:
        actor_id = await _seed_admin(setup)
        target = await UserService(setup).create(
            UserCreate(
                username=f"delrace_{uuid.uuid4().hex[:8]}",
                display_name="DelRace",
                email=f"delrace_{uuid.uuid4().hex[:8]}@example.com",
                status=UserStatus.ACTIVE,
                password=OLD_PASSWORD,
            ),
            actor_id=actor_id,
        )
        await setup.commit()
        target_id = target.id
        username = target.username
        lock_version = int(target.lock_version)

    async def login_side() -> str:
        async with integration_session_factory() as session:
            try:
                await AuthenticationService(session, settings).login(
                    username=username, password=OLD_PASSWORD
                )
                return "login"
            except AppError as exc:
                return exc.code

    async def delete_side() -> str:
        async with integration_session_factory() as session:
            try:
                await UserService(session).delete(
                    target_id,
                    actor_id=actor_id,
                    expected_lock_version=lock_version,
                )
                return "deleted"
            except AppError as exc:
                return exc.code

    results = await asyncio.gather(login_side(), delete_side())
    assert any(
        item in results
        for item in ("login", "deleted", "AUTH_INVALID_CREDENTIALS", "RESOURCE_VERSION_CONFLICT")
    )

    async with integration_session_factory() as session:
        row = (await session.execute(select(User).where(User.id == target_id))).scalar_one()
        if row.deleted_at is not None:
            assert await SessionRepository(session).count_active_for_user(target_id) == 0
            with pytest.raises(AppError) as deleted_login:
                await AuthenticationService(session, settings).login(
                    username=username, password=OLD_PASSWORD
                )
            assert deleted_login.value.code == "AUTH_INVALID_CREDENTIALS"
        else:
            assert "deleted" not in results


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_login_rehash_does_not_overwrite_password_reset(
    integration_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """Weak-hash login rehash must not clobber a concurrent admin reset."""
    from argon2 import PasswordHasher

    settings = get_settings()
    weak = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)
    weak_hash = weak.hash(OLD_PASSWORD)

    async with integration_session_factory() as setup:
        actor_id = await _seed_admin(setup)
        target = await UserService(setup).create(
            UserCreate(
                username=f"rehash_{uuid.uuid4().hex[:8]}",
                display_name="Rehash",
                email=f"rehash_{uuid.uuid4().hex[:8]}@example.com",
                status=UserStatus.ACTIVE,
                password=OLD_PASSWORD,
            ),
            actor_id=actor_id,
        )
        await UserRepository(setup).set_password_hash(target.id, weak_hash)
        await setup.commit()
        target_id = target.id
        username = target.username
        live = await UserRepository(setup).get(target_id)
        assert live is not None
        lock_version = int(live.lock_version)

    async def login_side() -> str:
        async with integration_session_factory() as session:
            try:
                await AuthenticationService(session, settings).login(
                    username=username, password=OLD_PASSWORD
                )
                return "login"
            except AppError as exc:
                return exc.code

    async def reset_side() -> str:
        async with integration_session_factory() as session:
            try:
                await UserService(session).reset_password(
                    target_id,
                    password=NEW_PASSWORD,
                    actor_id=actor_id,
                    expected_lock_version=lock_version,
                )
                return "reset"
            except AppError as exc:
                return exc.code

    await asyncio.gather(login_side(), reset_side())

    async with integration_session_factory() as session:
        row = await UserRepository(session).get(target_id)
        assert row is not None
        assert row.password_hash != weak_hash
        if verify_password(NEW_PASSWORD, row.password_hash or ""):
            assert not verify_password(OLD_PASSWORD, row.password_hash or "")
        else:
            # Login won entirely before reset; reset must have conflicted.
            assert verify_password(OLD_PASSWORD, row.password_hash or "")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_pg_login_identity_map_refreshes_after_concurrent_reset(
    integration_session_factory: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Deterministic race: lookup stale hash → reset commits → FOR UPDATE refreshes.

    Forces order with asyncio.Event so the login Session holds the pre-reset
    User in its identity map when the concurrent reset commits. ``populate_existing``
    on ``lock_for_update`` must reload the new hash so old-password auth fails
    and no lasting Session is created.
    """
    settings = get_settings()
    lookup_done = asyncio.Event()
    reset_committed = asyncio.Event()

    async with integration_session_factory() as setup:
        actor_id = await _seed_admin(setup)
        target = await UserService(setup).create(
            UserCreate(
                username=f"idmap_{uuid.uuid4().hex[:8]}",
                display_name="IdMap",
                email=f"idmap_{uuid.uuid4().hex[:8]}@example.com",
                status=UserStatus.ACTIVE,
                password=OLD_PASSWORD,
            ),
            actor_id=actor_id,
        )
        await setup.commit()
        target_id = target.id
        username = target.username
        lock_version = int(target.lock_version)

    # Install the gate only after fixture setup, and scope it to the login TX.
    original_lock = UserRepository.lock_for_update
    login_session: AsyncSession | None = None

    async def gated_lock(self: UserRepository, user_id: uuid.UUID) -> User | None:
        if self._session is login_session and user_id == target_id:
            assert any(
                isinstance(obj, User) and obj.id == user_id
                for obj in self._session.identity_map.values()
            ), "Login must have the pre-reset User loaded."
            lookup_done.set()
            await asyncio.wait_for(reset_committed.wait(), timeout=30)
        return await original_lock(self, user_id)

    monkeypatch.setattr(UserRepository, "lock_for_update", gated_lock)

    async def login_side() -> str:
        nonlocal login_session
        async with integration_session_factory() as session:
            login_session = session
            try:
                await AuthenticationService(session, settings).login(
                    username=username, password=OLD_PASSWORD
                )
                return "login"
            except AppError as exc:
                return exc.code

    async def reset_side() -> str:
        await asyncio.wait_for(lookup_done.wait(), timeout=30)
        async with integration_session_factory() as session:
            try:
                await UserService(session).reset_password(
                    target_id,
                    password=NEW_PASSWORD,
                    actor_id=actor_id,
                    expected_lock_version=lock_version,
                )
                reset_committed.set()
                return "reset"
            except AppError as exc:
                reset_committed.set()
                return exc.code

    results = await asyncio.wait_for(asyncio.gather(login_side(), reset_side()), timeout=60)
    assert results == ["AUTH_INVALID_CREDENTIALS", "reset"]

    async with integration_session_factory() as session:
        row = await UserRepository(session).get(target_id)
        assert row is not None
        assert verify_password(NEW_PASSWORD, row.password_hash or "")
        assert not verify_password(OLD_PASSWORD, row.password_hash or "")
        assert await SessionRepository(session).count_active_for_user(target_id) == 0
