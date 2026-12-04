from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.principal import CurrentPrincipal
from app.core.config import Settings
from app.db.session import get_db_session
from app.mcp.client import MCPHttpClient
from app.services.authentication import AuthenticationService
from app.services.health import DatabasePing, ping_database


def get_app_settings(request: Request) -> Settings:
    """Return settings bound to this application instance (create_app injection)."""
    return request.app.state.settings


def get_request_id_dep(request: Request) -> str:
    return getattr(request.state, "request_id", "-")


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
RequestIdDep = Annotated[str, Depends(get_request_id_dep)]
DbSessionDep = Annotated[AsyncSession, Depends(get_db_session)]

# SSE-only: release the auth DB session after the path operation returns and
# before StreamingResponse body consumption. Do not use for ordinary REST.
SseDbSessionDep = Annotated[
    AsyncSession, Depends(get_db_session, scope="function")
]


async def get_database_ping() -> DatabasePing:
    """Default readiness DB ping — override in tests."""
    return ping_database


DatabasePingDep = Annotated[DatabasePing, Depends(get_database_ping)]


async def get_mcp_http_client() -> AsyncIterator[MCPHttpClient]:
    """Request-scoped MCP HTTP client (facade creates CurrentMCPClient)."""
    client = MCPHttpClient()
    try:
        yield client
    finally:
        await client.aclose()


MCPHttpClientDep = Annotated[MCPHttpClient, Depends(get_mcp_http_client)]


async def get_current_principal(
    request: Request,
    session: DbSessionDep,
    settings: SettingsDep,
) -> CurrentPrincipal:
    """Resolve CurrentPrincipal from Session cookie (no X-User-ID trust)."""
    raw = request.cookies.get(settings.session_cookie_name)
    return await AuthenticationService(session, settings).resolve_principal(raw)


async def require_authenticated_session(
    principal: Annotated[CurrentPrincipal, Depends(get_current_principal)],
) -> CurrentPrincipal:
    return principal


CurrentPrincipalDep = Annotated[
    CurrentPrincipal, Depends(require_authenticated_session)
]


async def get_sse_current_principal(
    request: Request,
    session: SseDbSessionDep,
    settings: SettingsDep,
) -> CurrentPrincipal:
    """SSE-only principal resolve using a function-scoped DB session."""
    raw = request.cookies.get(settings.session_cookie_name)
    return await AuthenticationService(session, settings).resolve_principal(raw)


SseCurrentPrincipalDep = Annotated[
    CurrentPrincipal, Depends(get_sse_current_principal)
]


async def require_csrf_for_unsafe_request(
    request: Request,
    principal: CurrentPrincipalDep,
    session: DbSessionDep,
    settings: SettingsDep,
) -> None:
    """CSRF check for unsafe methods when Cookie Session is used.

    Safe methods (GET/HEAD/OPTIONS) skip CSRF. Login is exempt because it
    has no Session yet and is mounted outside the protected application router.
    """
    method = request.method.upper()
    if method in {"GET", "HEAD", "OPTIONS"}:
        return
    provided = request.headers.get(settings.csrf_header_name)
    await AuthenticationService(session, settings).require_csrf(
        session_id=principal.session_id,
        provided_token=provided,
    )


async def require_authenticated_api_request(
    request: Request,
    principal: CurrentPrincipalDep,
    session: DbSessionDep,
    settings: SettingsDep,
) -> CurrentPrincipal:
    """Require a valid Session; enforce CSRF on unsafe methods.

    Used by the protected application router under /api/v1 (excluding /auth/*).
    Authentication only — endpoint Permission/RBAC enforcement is deferred.
    """
    await require_csrf_for_unsafe_request(
        request=request,
        principal=principal,
        session=session,
        settings=settings,
    )
    return principal


async def require_admin_principal(
    principal: CurrentPrincipalDep,
    session: DbSessionDep,
) -> CurrentPrincipal:
    """Require live ACTIVE User with live Role ``ADMIN`` (OPS-USER-01).

    Applied to /users, /roles, /permissions administration routers.
    Does not invent Permission codes. Re-reads membership from DB.
    """
    from app.services.admin_authz import AdminAuthorization

    await AdminAuthorization(session).require_admin(principal.user_id)
    return principal


AdminPrincipalDep = Annotated[
    CurrentPrincipal, Depends(require_admin_principal)
]
