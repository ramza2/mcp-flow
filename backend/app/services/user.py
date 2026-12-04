"""User lifecycle and role membership service (docs/05–06)."""

from __future__ import annotations

import uuid

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import (
    ACTION_USER_CREATE,
    ACTION_USER_DELETE,
    ACTION_USER_PASSWORD_RESET,
    AuditWriter,
)
from app.auth.passwords import hash_password
from app.bootstrap.approval_policy_manage import ADMIN_ROLE_CODE
from app.core.errors import AppError
from app.domain.enums import AuditActorType, AuditResult, ExecutionStatus, UserStatus
from app.models.agent import Agent
from app.models.auth import Role, User
from app.models.execution import Execution
from app.models.schedule import Schedule
from app.models.workflow import Workflow
from app.repositories.resource_grant import ResourceGrantRepository
from app.repositories.role import RoleRepository, UserRoleRepository
from app.repositories.session import SessionRepository
from app.repositories.user import UserRepository
from app.schemas.auth import UserCreate, UserRoleReplaceRequest, UserUpdate
from app.services.admin_authz import AdminAuthorization

_ACTIVE_EXECUTION_STATUSES = (
    ExecutionStatus.CREATED.value,
    ExecutionStatus.QUEUED.value,
    ExecutionStatus.RUNNING.value,
    ExecutionStatus.WAITING_INPUT.value,
    ExecutionStatus.WAITING_APPROVAL.value,
    ExecutionStatus.CANCEL_REQUESTED.value,
)


class UserService:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._users = UserRepository(session)
        self._roles = RoleRepository(session)
        self._user_roles = UserRoleRepository(session)
        self._sessions = SessionRepository(session)
        self._grants = ResourceGrantRepository(session)
        self._admin = AdminAuthorization(session)

    async def _require(self, user_id: uuid.UUID) -> User:
        user = await self._users.get(user_id)
        if user is None:
            raise AppError(
                code="NOT_FOUND",
                message="User not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        return user

    def _raise_version_conflict(self) -> None:
        raise AppError(
            code="RESOURCE_VERSION_CONFLICT",
            message="User lock_version does not match.",
            status_code=status.HTTP_409_CONFLICT,
        )

    async def _assert_username_available(
        self, username: str, *, exclude_id: uuid.UUID | None = None
    ) -> None:
        """Reject username reuse including soft-deleted rows."""
        if await self._users.username_taken(username, exclude_id=exclude_id):
            raise AppError(
                code="RESOURCE_CONFLICT",
                message="username is already in use.",
                status_code=status.HTTP_409_CONFLICT,
            )

    async def _resolve_role_ids(self, role_ids: list[uuid.UUID] | None) -> list[uuid.UUID]:
        if role_ids is None:
            return []
        unique_ids = list(dict.fromkeys(role_ids))
        if len(unique_ids) != len(role_ids):
            raise AppError(
                code="VALIDATION_ERROR",
                message="role_ids must not contain duplicates.",
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )
        for role_id in unique_ids:
            if await self._roles.get(role_id) is None:
                raise AppError(
                    code="VALIDATION_ERROR",
                    message=f"role_id {role_id} does not exist.",
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
        return unique_ids

    def _hash_password_or_raise(self, password: str) -> str:
        try:
            return hash_password(password)
        except ValueError as exc:
            raise AppError(
                code="VALIDATION_ERROR",
                message="password length is invalid.",
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            ) from exc

    async def create(self, data: UserCreate, *, actor_id: uuid.UUID | None = None) -> User:
        """Create user; optional password hash + roles in the same TX."""
        if actor_id is not None:
            await self._admin.begin_admin_write(actor_id)

        try:
            await self._assert_username_available(data.username)
            password_hash: str | None = None
            if data.password is not None:
                password_hash = self._hash_password_or_raise(data.password)
            role_ids = await self._resolve_role_ids(data.role_ids)

            user = await self._users.create(
                username=data.username,
                display_name=data.display_name,
                email=data.email,
                status=str(data.status),
                password_hash=password_hash,
            )
            if role_ids:
                await self._user_roles.replace_all(user.id, role_ids)

            if actor_id is not None:
                await AuditWriter(self._session).append(
                    actor_type=AuditActorType.USER,
                    actor_id=str(actor_id),
                    action=ACTION_USER_CREATE,
                    result=AuditResult.SUCCESS,
                    resource_type="USER",
                    resource_id=str(user.id),
                    after_data={
                        "id": str(user.id),
                        "username": user.username,
                        "display_name": user.display_name,
                        "email": user.email,
                        "status": user.status,
                    },
                    change_set={
                        "password_set": password_hash is not None,
                        "role_ids_count": len(role_ids),
                    },
                    reason="admin_user_create",
                )

            await self._session.commit()
            await self._session.refresh(user)
            return user
        except AppError:
            await self._session.rollback()
            raise
        except IntegrityError as exc:
            await self._session.rollback()
            raise AppError(
                code="RESOURCE_CONFLICT",
                message="username is already in use.",
                status_code=status.HTTP_409_CONFLICT,
            ) from exc

    async def reset_password(
        self,
        user_id: uuid.UUID,
        *,
        password: str,
        actor_id: uuid.UUID,
        expected_lock_version: int,
    ) -> User:
        """Admin password reset with session revoke + audit (OPS-USER-02)."""
        active_admins = await self._admin.lock_active_admin_users()
        await self._admin.require_admin(actor_id)

        admin_by_id = {row.id: row for row in active_admins}
        user = admin_by_id.get(user_id)
        if user is None:
            user = await self._users.lock_for_update(user_id)
        if user is None:
            raise AppError(
                code="NOT_FOUND",
                message="User not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        if user.lock_version != expected_lock_version:
            await self._session.rollback()
            self._raise_version_conflict()

        # Capture plain values before RETURNING mutates the identity-map row.
        before_id = str(user.id)
        before_username = user.username
        before_lock_version = int(user.lock_version)

        try:
            encoded = self._hash_password_or_raise(password)
            updated = await self._users.set_password_hash(
                user_id,
                encoded,
                expected_lock_version=expected_lock_version,
            )
            if updated is None:
                await self._session.rollback()
                self._raise_version_conflict()

            revoked_sessions = await self._sessions.revoke_all_for_user(user_id)
            await AuditWriter(self._session).append(
                actor_type=AuditActorType.USER,
                actor_id=str(actor_id),
                action=ACTION_USER_PASSWORD_RESET,
                result=AuditResult.SUCCESS,
                resource_type="USER",
                resource_id=str(user_id),
                before_data={
                    "id": before_id,
                    "username": before_username,
                    "lock_version": before_lock_version,
                },
                after_data={
                    "id": str(updated.id),
                    "username": updated.username,
                    "lock_version": int(updated.lock_version),
                },
                change_set={
                    "password_set": True,
                    "sessions_revoked": revoked_sessions,
                },
                reason="admin_password_reset",
            )
            await self._session.commit()
            await self._session.refresh(updated)
            return updated
        except AppError:
            await self._session.rollback()
            raise

    async def get(self, user_id: uuid.UUID) -> User:
        return await self._require(user_id)

    async def list(
        self,
        *,
        page: int = 1,
        page_size: int = 20,
        status_filter: str | None = None,
        q: str | None = None,
        sort: str = "-updated_at",
    ) -> tuple[list[User], int]:
        return await self._users.list(
            page=page,
            page_size=page_size,
            status=status_filter,
            q=q,
            sort=sort,
        )

    async def update(
        self,
        user_id: uuid.UUID,
        data: UserUpdate,
        *,
        actor_id: uuid.UUID,
        expected_lock_version: int,
    ) -> User:
        active_admins = await self._admin.lock_active_admin_users()
        await self._admin.require_admin(actor_id)

        admin_by_id = {row.id: row for row in active_admins}
        user = admin_by_id.get(user_id)
        if user is None:
            user = await self._users.lock_for_update(user_id)
        if user is None:
            raise AppError(
                code="NOT_FOUND",
                message="User not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        if user.lock_version != expected_lock_version:
            await self._session.rollback()
            self._raise_version_conflict()

        payload = data.model_dump(exclude_unset=True, exclude={"lock_version"})
        if "status" in payload and payload["status"] is not None:
            payload["status"] = str(payload["status"])

        next_status = str(payload.get("status", user.status))
        would_remain_admin = user_id in admin_by_id and next_status == UserStatus.ACTIVE.value
        self._admin.assert_not_last_active_admin(
            target_user_id=user_id,
            active_admins=active_admins,
            would_remain_admin=would_remain_admin,
        )

        if not payload:
            await self._session.commit()
            return user

        updated = await self._users.update_atomic(
            user_id,
            expected_lock_version=expected_lock_version,
            **payload,
        )
        if updated is None:
            await self._session.rollback()
            current = await self._users.get(user_id)
            if current is None:
                raise AppError(
                    code="NOT_FOUND",
                    message="User not found.",
                    status_code=status.HTTP_404_NOT_FOUND,
                )
            self._raise_version_conflict()
        await self._session.commit()
        await self._session.refresh(updated)
        return updated

    async def list_roles(self, user_id: uuid.UUID) -> list[Role]:
        await self._require(user_id)
        return await self._user_roles.list_roles(user_id)

    async def replace_roles(
        self,
        user_id: uuid.UUID,
        data: UserRoleReplaceRequest,
        *,
        actor_id: uuid.UUID | None = None,
        expected_lock_version: int,
    ) -> list[Role]:
        active_admins = await self._admin.lock_active_admin_users()
        if actor_id is not None:
            await self._admin.require_admin(actor_id)

        admin_by_id = {row.id: row for row in active_admins}
        user = admin_by_id.get(user_id)
        if user is None:
            user = await self._users.lock_for_update(user_id)
        if user is None:
            raise AppError(
                code="NOT_FOUND",
                message="User not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        if user.lock_version != expected_lock_version:
            await self._session.rollback()
            self._raise_version_conflict()

        unique_ids = list(dict.fromkeys(data.role_ids))
        if len(unique_ids) != len(data.role_ids):
            raise AppError(
                code="VALIDATION_ERROR",
                message="role_ids must not contain duplicates.",
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            )

        desired_roles: list[Role] = []
        for role_id in unique_ids:
            role = await self._roles.get(role_id)
            if role is None:
                await self._session.rollback()
                raise AppError(
                    code="VALIDATION_ERROR",
                    message=f"role_id {role_id} does not exist.",
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )
            desired_roles.append(role)

        current_ids = set(await self._user_roles.list_role_ids(user_id))
        desired_ids = set(unique_ids)
        keeps_admin_role = any(role.code == ADMIN_ROLE_CODE for role in desired_roles)
        would_remain_admin = user.status == UserStatus.ACTIVE.value and keeps_admin_role
        self._admin.assert_not_last_active_admin(
            target_user_id=user_id,
            active_admins=active_admins,
            would_remain_admin=would_remain_admin,
        )

        if current_ids == desired_ids:
            await self._session.commit()
            return await self._user_roles.list_roles(user_id)

        await self._user_roles.replace_all(user_id, unique_ids)
        bumped = await self._users.bump_lock_version(
            user_id, expected_lock_version=expected_lock_version
        )
        if bumped is None:
            await self._session.rollback()
            self._raise_version_conflict()
        await self._session.commit()
        return await self._user_roles.list_roles(user_id)

    async def delete(
        self,
        user_id: uuid.UUID,
        *,
        actor_id: uuid.UUID,
        expected_lock_version: int,
    ) -> None:
        """Soft-delete a user with session/role/grant cleanup in one TX.

        Preserves execution / approval / audit history. Does not cascade-delete
        owned Agents, Workflows, Schedules, or Executions.
        """
        if user_id == actor_id:
            raise AppError(
                code="USER_SELF_DELETE_FORBIDDEN",
                message="Users cannot delete their own account.",
                status_code=status.HTTP_409_CONFLICT,
            )

        # Lock ACTIVE ADMIN rows first (ordered by id), re-verify actor, then
        # lock the target when it is not already covered.
        active_admins = await self._admin.lock_active_admin_users()
        await self._admin.require_admin(actor_id)

        admin_by_id = {row.id: row for row in active_admins}
        user = admin_by_id.get(user_id)
        if user is None:
            user = await self._users.lock_for_update(user_id)
        if user is None:
            raise AppError(
                code="NOT_FOUND",
                message="User not found.",
                status_code=status.HTTP_404_NOT_FOUND,
            )
        if user.lock_version != expected_lock_version:
            await self._session.rollback()
            self._raise_version_conflict()

        self._admin.assert_not_last_active_admin(
            target_user_id=user_id,
            active_admins=active_admins,
            would_remain_admin=False,
        )
        await self._assert_no_operational_dependencies(user_id)

        before = {
            "id": str(user.id),
            "username": user.username,
            "display_name": user.display_name,
            "email": user.email,
            "status": user.status,
            "lock_version": user.lock_version,
        }

        revoked_sessions = await self._sessions.revoke_all_for_user(user_id)
        await self._user_roles.replace_all(user_id, [])
        revoked_grants = await self._grants.delete_all_for_user(user_id)

        deleted = await self._users.soft_delete(
            user,
            deleted_by=actor_id,
            expected_lock_version=expected_lock_version,
        )
        if deleted is None:
            await self._session.rollback()
            self._raise_version_conflict()

        # Catch races where owned resources appeared after the first check.
        await self._assert_no_operational_dependencies(user_id)

        await AuditWriter(self._session).append(
            actor_type=AuditActorType.USER,
            actor_id=str(actor_id),
            action=ACTION_USER_DELETE,
            result=AuditResult.SUCCESS,
            resource_type="USER",
            resource_id=str(user_id),
            before_data=before,
            after_data={"deleted": True},
            change_set={
                "deleted_at": "set",
                "sessions_revoked": revoked_sessions,
                "direct_grants_revoked": revoked_grants,
                "roles_revoked": True,
            },
            reason="admin_soft_delete",
        )
        await self._session.commit()

    async def _assert_no_operational_dependencies(self, user_id: uuid.UUID) -> None:
        blockers: list[dict[str, object]] = []

        agent_count = int(
            (
                await self._session.execute(
                    select(func.count())
                    .select_from(Agent)
                    .where(Agent.owner_id == user_id, Agent.deleted_at.is_(None))
                )
            ).scalar_one()
        )
        if agent_count:
            blockers.append({"dependency": "AGENT", "count": agent_count})

        workflow_count = int(
            (
                await self._session.execute(
                    select(func.count())
                    .select_from(Workflow)
                    .where(
                        Workflow.owner_id == user_id,
                        Workflow.deleted_at.is_(None),
                    )
                )
            ).scalar_one()
        )
        if workflow_count:
            blockers.append({"dependency": "WORKFLOW", "count": workflow_count})

        schedule_count = int(
            (
                await self._session.execute(
                    select(func.count())
                    .select_from(Schedule)
                    .where(
                        Schedule.owner_id == user_id,
                        Schedule.deleted_at.is_(None),
                    )
                )
            ).scalar_one()
        )
        if schedule_count:
            blockers.append({"dependency": "SCHEDULE", "count": schedule_count})

        execution_count = int(
            (
                await self._session.execute(
                    select(func.count())
                    .select_from(Execution)
                    .where(
                        Execution.requester_id == user_id,
                        Execution.status.in_(_ACTIVE_EXECUTION_STATUSES),
                    )
                )
            ).scalar_one()
        )
        if execution_count:
            blockers.append({"dependency": "ACTIVE_EXECUTION", "count": execution_count})

        if not blockers:
            return

        kinds = ", ".join(str(item["dependency"]) for item in blockers)
        raise AppError(
            code="USER_HAS_DEPENDENCIES",
            message=(f"User has operational dependencies and cannot be deleted ({kinds})."),
            status_code=status.HTTP_409_CONFLICT,
            details=blockers,
        )
