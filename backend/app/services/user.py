"""User lifecycle and role membership service (docs/05–06)."""

from __future__ import annotations

import uuid

from fastapi import status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.writer import ACTION_USER_DELETE, AuditWriter
from app.bootstrap.approval_policy_manage import ADMIN_ROLE_CODE
from app.core.errors import AppError
from app.domain.enums import AuditActorType, AuditResult, ExecutionStatus, UserStatus
from app.models.agent import Agent
from app.models.auth import Role, User, UserRole
from app.models.execution import Execution
from app.models.schedule import Schedule
from app.models.workflow import Workflow
from app.repositories.resource_grant import ResourceGrantRepository
from app.repositories.role import RoleRepository, UserRoleRepository
from app.repositories.session import SessionRepository
from app.repositories.user import UserRepository
from app.schemas.auth import UserCreate, UserRoleReplaceRequest, UserUpdate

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

    async def _assert_identity_available(
        self,
        *,
        username: str | None = None,
        email: str | None = None,
        exclude_id: uuid.UUID | None = None,
    ) -> None:
        """Reject username/email reuse including soft-deleted rows."""
        if username is not None and await self._users.username_taken(
            username, exclude_id=exclude_id
        ):
            raise AppError(
                code="RESOURCE_CONFLICT",
                message="username is already in use.",
                status_code=status.HTTP_409_CONFLICT,
            )
        if email is not None and await self._users.email_taken(
            email, exclude_id=exclude_id
        ):
            raise AppError(
                code="RESOURCE_CONFLICT",
                message="email is already in use.",
                status_code=status.HTTP_409_CONFLICT,
            )

    async def create(self, data: UserCreate) -> User:
        await self._assert_identity_available(
            username=data.username, email=data.email
        )
        try:
            user = await self._users.create(
                username=data.username,
                display_name=data.display_name,
                email=data.email,
                status=str(data.status),
            )
            await self._session.commit()
            await self._session.refresh(user)
            return user
        except IntegrityError as exc:
            await self._session.rollback()
            raise AppError(
                code="RESOURCE_CONFLICT",
                message="username is already in use.",
                status_code=status.HTTP_409_CONFLICT,
            ) from exc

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
        expected_lock_version: int,
    ) -> User:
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
        if "email" in payload and payload["email"] is not None:
            await self._assert_identity_available(
                email=str(payload["email"]), exclude_id=user_id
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
        expected_lock_version: int,
    ) -> list[Role]:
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

        for role_id in unique_ids:
            role = await self._roles.get(role_id)
            if role is None:
                await self._session.rollback()
                raise AppError(
                    code="VALIDATION_ERROR",
                    message=f"role_id {role_id} does not exist.",
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                )

        current_ids = set(await self._user_roles.list_role_ids(user_id))
        desired_ids = set(unique_ids)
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

        # Lock ACTIVE ADMIN rows first (ordered by id) so concurrent last-admin
        # deletes serialize without lock-order inversion, then lock the target.
        active_admins = await self._lock_active_admin_users()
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

        if user_id in admin_by_id and len(admin_by_id) <= 1:
            raise AppError(
                code="USER_LAST_ADMIN_PROTECTED",
                message="Cannot delete the last ACTIVE ADMIN user.",
                status_code=status.HTTP_409_CONFLICT,
                details=[{"dependency": "ACTIVE_ADMIN", "count": 1}],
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

    async def _lock_active_admin_users(self) -> list[User]:
        """Lock live ACTIVE users holding Role ADMIN in stable id order."""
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
                )
            )
            .scalars()
            .all()
        )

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
            blockers.append(
                {"dependency": "ACTIVE_EXECUTION", "count": execution_count}
            )

        if not blockers:
            return

        kinds = ", ".join(str(item["dependency"]) for item in blockers)
        raise AppError(
            code="USER_HAS_DEPENDENCIES",
            message=(
                "User has operational dependencies and cannot be deleted "
                f"({kinds})."
            ),
            status_code=status.HTTP_409_CONFLICT,
            details=blockers,
        )
