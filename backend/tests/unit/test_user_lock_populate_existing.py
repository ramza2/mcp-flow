"""Identity-map refresh options on User / AdminAuthorization locks."""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from app.core.errors import AppError
from app.repositories.user import UserRepository
from app.services.admin_authz import AdminAuthorization


def _capture_execute(session: MagicMock) -> list[object]:
    captured: list[object] = []

    async def _execute(stmt: object, *args: object, **kwargs: object) -> MagicMock:
        captured.append(stmt)
        result = MagicMock()
        result.scalar_one_or_none.return_value = None
        result.scalars.return_value.all.return_value = []
        return result

    session.execute = AsyncMock(side_effect=_execute)
    return captured


def _assert_populate_existing(stmt: object) -> None:
    options = stmt.get_execution_options()  # type: ignore[union-attr]
    assert options.get("populate_existing") is True


@pytest.mark.asyncio
async def test_user_lock_for_update_sets_populate_existing() -> None:
    session = MagicMock()
    captured = _capture_execute(session)
    await UserRepository(session).lock_for_update(uuid.uuid4())
    assert len(captured) == 1
    _assert_populate_existing(captured[0])


@pytest.mark.asyncio
async def test_admin_authz_locks_set_populate_existing() -> None:
    session = MagicMock()
    captured = _capture_execute(session)
    authz = AdminAuthorization(session)
    user_id = uuid.uuid4()

    await authz.lock_active_admin_users()
    with pytest.raises(AppError) as live_missing:
        await authz.lock_user_for_live_row(user_id)
    assert live_missing.value.code == "NOT_FOUND"
    with pytest.raises(AppError) as owner_missing:
        await authz.lock_user_for_ownership(user_id)
    assert owner_missing.value.code == "FORBIDDEN"

    assert len(captured) == 3
    for stmt in captured:
        _assert_populate_existing(stmt)


@pytest.mark.asyncio
async def test_admin_lock_live_row_success_keeps_populate_existing() -> None:
    session = MagicMock()
    user = MagicMock()
    user.id = uuid.uuid4()
    result = MagicMock()
    result.scalar_one_or_none.return_value = user
    session.execute = AsyncMock(return_value=result)

    locked = await AdminAuthorization(session).lock_user_for_live_row(user.id)
    assert locked is user
    stmt = session.execute.await_args.args[0]
    _assert_populate_existing(stmt)
