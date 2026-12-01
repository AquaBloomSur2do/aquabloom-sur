"""Endpoints `/auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout` y `/auth/me`.

Contrato: `ENDPOINTS_API.md` (sección Autenticación). Los 401 usan `AuthException`
(formato `Unauthorized` + `WWW-Authenticate: Bearer`); 503 por BD caída y 409/422 por
restricciones los resuelven los handlers globales de `core/handlers.py`.

Todas las respuestas de este router, incluidos los errores (401, 403, 409, 422, 429,
503), salen con `Cache-Control: no-store`; register, login, refresh y
`/auth/mfa/confirm` además con `Pragma: no-cache` (ver `NoStoreAuthRoute`, que
también usa `controller_mfa`).
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.routing import APIRoute
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from apps.api.app.core.auth import EmailAlreadyRegisteredError, get_current_user
from apps.api.app.core.config import settings
from apps.api.app.domains.identity import service_auth
from apps.api.app.domains.identity.schemas_auth import (
    CurrentUserResponse,
    LoginInput,
    RefreshInput,
    RegisterInput,
    SessionResponse,
)
from apps.api.app.domains.identity.service_mfa import MfaNotConfiguredError

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
SESSION_HEADERS = {**NO_STORE_HEADERS, "Pragma": "no-cache"}
SESSION_PATHS = frozenset(
    {"/auth/register", "/auth/login", "/auth/refresh", "/auth/mfa/confirm"}
)
MFA_NOT_CONFIGURED_DETAIL = "El segundo factor no está disponible en este ambiente."


def _find_exception_handler(request: Request, exc: Exception) -> Callable | None:
    """Mismo handler que elegiría la app (`register_exception_handlers`).

    Se omite el handler genérico de `Exception`: los 500 inesperados siguen su camino
    normal (log + respuesta genérica) sin que este router los intercepte.
    """
    handlers = request.app.exception_handlers
    if isinstance(exc, StarletteHTTPException) and exc.status_code in handlers:
        return handlers[exc.status_code]
    for cls in type(exc).__mro__:
        if cls is Exception:
            return None
        if cls in handlers:
            return handlers[cls]
    return None


class NoStoreAuthRoute(APIRoute):
    """Agrega las cabeceras anti-caché a toda respuesta de `/auth/*`, también errores.

    Los errores se convierten aquí con los handlers globales (mismo formato y
    `X-Correlation-ID`) para poder agregarles las cabeceras antes de salir.
    """

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        original_handler = super().get_route_handler()
        headers = SESSION_HEADERS if self.path in SESSION_PATHS else NO_STORE_HEADERS

        async def handler(request: Request) -> Response:
            try:
                response = await original_handler(request)
            except Exception as exc:
                exception_handler = _find_exception_handler(request, exc)
                if exception_handler is None:
                    raise
                if inspect.iscoroutinefunction(exception_handler):
                    response = await exception_handler(request, exc)
                else:
                    response = await run_in_threadpool(exception_handler, request, exc)
            response.headers.update(headers)
            return response

        return handler


router = APIRouter(prefix="/auth", tags=["Auth"], route_class=NoStoreAuthRoute)


def require_registration_enabled() -> None:
    """403 antes de validar el cuerpo cuando `ALLOW_REGISTRATION` no es `true`."""
    if not settings.allow_registration:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="El registro público está deshabilitado.",
        )


@router.post(
    "/register",
    response_model=SessionResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_registration_enabled)],
)
def register(data: RegisterInput) -> dict[str, Any]:
    try:
        return service_auth.register(data)
    except EmailAlreadyRegisteredError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe una cuenta con ese correo.",
        ) from None


@router.post("/login", response_model=SessionResponse)
def login(data: LoginInput) -> dict[str, Any]:
    try:
        return service_auth.login(data)
    except MfaNotConfiguredError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=MFA_NOT_CONFIGURED_DETAIL,
        ) from None


@router.post("/refresh", response_model=SessionResponse)
def refresh(data: RefreshInput) -> dict[str, Any]:
    return service_auth.refresh(data)


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def logout(
    current_user: dict = Depends(get_current_user),  # noqa: B008
) -> Response:
    service_auth.logout(current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=CurrentUserResponse)
def read_current_user(
    current_user: dict = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    return service_auth.current_user_profile(current_user)
