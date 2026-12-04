"""OPS-USER-02: user create with password/roles + admin password reset."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from app.audit.writer import ACTION_USER_CREATE, ACTION_USER_PASSWORD_RESET
from app.auth.passwords import hash_password, verify_password
from app.domain.enums import UserStatus
from app.models.audit import AuditEvent
from app.repositories.user import UserRepository
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

USERS = "/api/v1/users"
ROLES = "/api/v1/roles"
AUTH = "/api/v1/auth"
PASSWORD = "correct-horse-battery-staple"


@pytest.fixture
async def db_client(admin_db_client):
    return admin_db_client


def _user_body(**overrides: Any) -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:8]
    payload = {
        "username": f"pw_{suffix}",
        "display_name": f"PW {suffix}",
        "email": f"pw_{suffix}@example.com",
        "status": "ACTIVE",
    }
    payload.update(overrides)
    return payload


async def _create_role(client: AsyncClient) -> dict[str, Any]:
    suffix = uuid.uuid4().hex[:8]
    response = await client.post(
        ROLES,
        json={"code": f"r_{suffix}", "name": f"Role {suffix}", "description": None},
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_create_user_with_password_and_roles_single_tx(
    db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    db_app,
) -> None:
    role = await _create_role(db_client)
    body = _user_body(password=PASSWORD, role_ids=[role["id"]])
    created = await db_client.post(USERS, json=body)
    assert created.status_code == 201, created.text
    payload = created.json()
    assert "password" not in payload
    assert "password_hash" not in payload
    assert payload["username"] == body["username"]
    user_id = payload["id"]

    roles = await db_client.get(f"{USERS}/{user_id}/roles")
    assert roles.status_code == 200
    assert [item["id"] for item in roles.json()] == [role["id"]]

    transport = ASGITransport(app=db_app)
    async with AsyncClient(transport=transport, base_url="http://test") as bare:
        login = await bare.post(
            f"{AUTH}/login",
            json={"username": body["username"], "password": PASSWORD},
        )
        assert login.status_code == 200, login.text

    async with db_session_factory() as session:
        user = await UserRepository(session).get(uuid.UUID(user_id))
        assert user is not None
        assert user.password_hash is not None
        assert verify_password(PASSWORD, user.password_hash)
        assert "password" not in (user.password_hash or "")
        audits = (
            (
                await session.execute(
                    select(AuditEvent).where(
                        AuditEvent.action == ACTION_USER_CREATE,
                        AuditEvent.resource_id == user_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(audits) == 1
        change_set = audits[0].change_set or {}
        assert change_set.get("password_set") is True
        assert "password" not in change_set
        assert "password_hash" not in (audits[0].after_data or {})


@pytest.mark.asyncio
async def test_create_user_without_password_remains_compatible(
    db_client: AsyncClient,
    db_app,
) -> None:
    body = _user_body()
    created = await db_client.post(USERS, json=body)
    assert created.status_code == 201, created.text
    assert "password_hash" not in created.json()

    transport = ASGITransport(app=db_app)
    async with AsyncClient(transport=transport, base_url="http://test") as bare:
        login = await bare.post(
            f"{AUTH}/login",
            json={"username": body["username"], "password": PASSWORD},
        )
        assert login.status_code == 401


@pytest.mark.asyncio
async def test_create_user_rolls_back_on_invalid_role(
    db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    missing_role = str(uuid.uuid4())
    body = _user_body(password=PASSWORD, role_ids=[missing_role])
    response = await db_client.post(USERS, json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "VALIDATION_ERROR"

    listing = await db_client.get(USERS, params={"q": body["username"]})
    assert listing.status_code == 200
    assert listing.json()["total"] == 0

    async with db_session_factory() as session:
        assert await UserRepository(session).get_by_username(body["username"]) is None


@pytest.mark.asyncio
async def test_admin_password_reset_revokes_sessions_and_audits(
    db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
    db_app,
) -> None:
    body = _user_body(password=PASSWORD)
    created = await db_client.post(USERS, json=body)
    assert created.status_code == 201, created.text
    user = created.json()
    user_id = user["id"]
    before_lock_version = int(user["lock_version"])

    transport = ASGITransport(app=db_app)
    async with AsyncClient(transport=transport, base_url="http://test") as login_client:
        login = await login_client.post(
            f"{AUTH}/login",
            json={"username": body["username"], "password": PASSWORD},
        )
        assert login.status_code == 200, login.text
        assert (await login_client.get(f"{AUTH}/session")).status_code == 200

        new_password = "brand-new-password-99"
        reset = await db_client.post(
            f"{USERS}/{user_id}/password",
            headers={"If-Match": str(before_lock_version)},
            json={"password": new_password, "lock_version": before_lock_version},
        )
        assert reset.status_code == 200, reset.text
        reset_body = reset.json()
        assert "password" not in reset_body
        assert "password_hash" not in reset_body
        assert reset_body["lock_version"] == before_lock_version + 1

        assert (await login_client.get(f"{AUTH}/session")).status_code == 401
        assert (
            await login_client.post(
                f"{AUTH}/login",
                json={"username": body["username"], "password": PASSWORD},
            )
        ).status_code == 401
        assert (
            await login_client.post(
                f"{AUTH}/login",
                json={"username": body["username"], "password": new_password},
            )
        ).status_code == 200

    async with db_session_factory() as session:
        audits = (
            (
                await session.execute(
                    select(AuditEvent).where(
                        AuditEvent.action == ACTION_USER_PASSWORD_RESET,
                        AuditEvent.resource_id == user_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        assert len(audits) == 1
        change_set = audits[0].change_set or {}
        assert change_set.get("password_set") is True
        assert change_set.get("sessions_revoked", 0) >= 1
        assert (audits[0].before_data or {}).get("lock_version") == before_lock_version
        assert (audits[0].after_data or {}).get("lock_version") == before_lock_version + 1
        blob = str(audits[0].before_data) + str(audits[0].after_data) + str(change_set)
        assert new_password not in blob
        assert PASSWORD not in blob
        assert "$argon2" not in blob.lower()


@pytest.mark.asyncio
async def test_password_reset_requires_if_match_and_version(
    db_client: AsyncClient,
) -> None:
    created = await db_client.post(USERS, json=_user_body(password=PASSWORD))
    assert created.status_code == 201
    user = created.json()

    missing = await db_client.post(
        f"{USERS}/{user['id']}/password",
        json={"password": "another-valid-password"},
    )
    assert missing.status_code == 422

    stale = await db_client.post(
        f"{USERS}/{user['id']}/password",
        headers={"If-Match": "999"},
        json={"password": "another-valid-password", "lock_version": 999},
    )
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "RESOURCE_VERSION_CONFLICT"


@pytest.mark.asyncio
async def test_non_admin_cannot_create_or_reset_password(
    authenticated_db_client: AsyncClient,
    db_session_factory: async_sessionmaker[AsyncSession],
) -> None:
    async with db_session_factory() as session:
        suffix = uuid.uuid4().hex[:8]
        target = await UserRepository(session).create(
            username=f"tgt_{suffix}",
            display_name=f"Target {suffix}",
            email=f"tgt_{suffix}@example.com",
            status=UserStatus.ACTIVE,
            password_hash=hash_password(PASSWORD),
        )
        await session.commit()
        target_id = str(target.id)
        lock_version = int(target.lock_version)

    forbidden_create = await authenticated_db_client.post(USERS, json=_user_body(password=PASSWORD))
    assert forbidden_create.status_code == 403

    forbidden_reset = await authenticated_db_client.post(
        f"{USERS}/{target_id}/password",
        headers={"If-Match": str(lock_version)},
        json={"password": "another-valid-password"},
    )
    assert forbidden_reset.status_code == 403
