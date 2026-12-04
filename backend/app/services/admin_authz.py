"""ADMIN Role authorization helpers (OPS-USER-01).

Server-side gate for User/Role/Permission administration APIs.
Uses live Role ``code=ADMIN`` membership — no new Permission codes.
"""

from __future__ import annotations

import uuid

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bootstrap.approval_policy_manage import ADMIN_ROLE_CODE
from app.core.errors import AppError
from app.domain.enums import UserStatus
from app.models.auth import Role, User, UserRole
from app.repositories.user import UserRepository

# Re-export stable Role code for callers / tests.
ADMIN_ROLE = ADMIN_ROLE_CODE


class AdminAuthorization:
    """ACTIVE User + live ADMIN Role membership checks."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._users = UserRepository(session)

    async def has_live_admin_membership(self, user_id: uuid.UUID) -> bool:
        """True when live ACTIVE user currently holds live Role ADMIN."""
        user = await self._users.get(user_id)
        if user is None or user.status != UserStatus.ACTIVE:
            return False
        stmt = (
            select(User.id)
            .join(UserRole, UserRole.user_id == User.id)
            .join(Role, Role.id == UserRole.role_id)
            .where(
                User.id == user_id,
                User.deleted_at.is_(None),
                User.status == UserStatus.ACTIVE.value,
                Role.code == ADMIN_ROLE_CODE,
                Role.deleted_at.is_(None),
            )
            .limit(1)
        )
        return (await self._session.execute(stmt)).scalar_one_or_none() is not None

    async def require_admin(self, user_id: uuid.UUID) -> User:
        """Fail closed unless actor is live ACTIVE with ADMIN Role."""
        user = await self._users.get(user_id)
        if user is None or user.status != UserStatus.ACTIVE:
            raise AppError(
                code="FORBIDDEN",
                message="Administrator access requires an ACTIVE ADMIN user.",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        if not await self.has_live_admin_membership(user_id):
            raise AppError(
                code="FORBIDDEN",
                message="Administrator access requires Role ADMIN.",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        return user

    async def lock_active_admin_users(self) -> list[User]:
        """Lock live ACTIVE ADMIN users in stable id order (deadlock-safe)."""
        return list(
            (
                await self._session.execute(
                    select(User)
                    .join(UserRole, UserRole.user_id == User.id)
                    .join(Role, Role.id == UserRole.role_id)
                    .where(
                        User.deleted_at.is_(None),
                        User.status == UserStatus.ACTIVE.value,
                        Role.code == ADMIN_ROLE_CODE,
                        Role.deleted_at.is_(None),
                    )
                    .order_by(User.id.asc())
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
            )
            .scalars()
            .all()
        )

    async def begin_admin_write(self, actor_id: uuid.UUID) -> list[User]:
        """Lock ACTIVE ADMINs then re-validate actor for admin mutations.

        Holds the ordered ADMIN ``FOR UPDATE`` set through the caller's TX so a
        concurrent ADMIN revoke/delete cannot leave a stale actor authorized.
        """
        active_admins = await self.lock_active_admin_users()
        await self.require_admin(actor_id)
        return active_admins

    async def lock_user_for_live_row(self, user_id: uuid.UUID) -> User:
        """FOR SHARE lock proving the user row is still live (not soft-deleted).

        Allows INACTIVE/LOCKED so ResourceGrant contracts for non-ACTIVE users
        remain intact while still serializing against soft-delete.
        """
        result = await self._session.execute(
            select(User)
            .where(
                User.id == user_id,
                User.deleted_at.is_(None),
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        user = result.scalar_one_or_none()
        if user is None:
            raise AppError(
                code="NOT_FOUND",
                message="User not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        return user

    async def lock_user_for_ownership(self, user_id: uuid.UUID) -> User:
        """FOR SHARE lock proving owner/requester is still a live ACTIVE user.

        Serializes against soft-delete (which holds FOR UPDATE on the same row)
        so a concurrent delete cannot leave orphan owned resources or new
        Executions for a deleted requester.
        """
        result = await self._session.execute(
            select(User)
            .where(
                User.id == user_id,
                User.deleted_at.is_(None),
                User.status == UserStatus.ACTIVE.value,
            )
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        user = result.scalar_one_or_none()
        if user is None:
            raise AppError(
                code="FORBIDDEN",
                message="Owner user is not an ACTIVE live account.",
                status_code=status.HTTP_403_FORBIDDEN,
            )
        return user

    def assert_not_last_active_admin(
        self,
        *,
        target_user_id: uuid.UUID,
        active_admins: list[User],
        would_remain_admin: bool,
    ) -> None:
        """Raise when the mutation would leave zero ACTIVE ADMIN users."""
        currently_admin = any(row.id == target_user_id for row in active_admins)
        if not currently_admin or would_remain_admin:
            return
        if any(row.id != target_user_id for row in active_admins):
            return
        raise AppError(
            code="USER_LAST_ADMIN_PROTECTED",
            message="Cannot remove the last ACTIVE ADMIN user.",
            status_code=status.HTTP_409_CONFLICT,
            details=[{"dependency": "ACTIVE_ADMIN", "count": 1}],
        )
