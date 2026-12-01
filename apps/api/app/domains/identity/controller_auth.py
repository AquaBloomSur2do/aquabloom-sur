"""Endpoints `/auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout` y `/auth/me`.

Contrato: `ENDPOINTS_API.md` (sección Autenticación). Los 401 usan `AuthException`
(formato `Unauthorized` + `WWW-Authenticate: Bearer`); 503 por BD caída y 409/422 por
restricciones los resuelven los handlers globales de `core/handlers.py`.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status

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

router = APIRouter(prefix="/auth", tags=["Auth"])

NO_STORE_HEADERS = {"Cache-Control": "no-store"}
SESSION_HEADERS = {**NO_STORE_HEADERS, "Pragma": "no-cache"}


def _apply_headers(response: Response, headers: dict[str, str]) -> None:
    for name, value in headers.items():
        response.headers[name] = value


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
def register(data: RegisterInput, response: Response) -> dict[str, Any]:
    try:
        session = service_auth.register(data)
    except EmailAlreadyRegisteredError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe una cuenta con ese correo.",
        ) from None
    _apply_headers(response, SESSION_HEADERS)
    return session


@router.post("/login", response_model=SessionResponse)
def login(data: LoginInput, response: Response) -> dict[str, Any]:
    session = service_auth.login(data)
    _apply_headers(response, SESSION_HEADERS)
    return session


@router.post("/refresh", response_model=SessionResponse)
def refresh(data: RefreshInput, response: Response) -> dict[str, Any]:
    session = service_auth.refresh(data)
    _apply_headers(response, SESSION_HEADERS)
    return session


@router.post(
    "/logout",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
)
def logout(
    current_user: dict = Depends(get_current_user),  # noqa: B008
) -> Response:
    service_auth.logout(current_user)
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE_HEADERS)


@router.get("/me", response_model=CurrentUserResponse)
def read_current_user(
    current_user: dict = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    return service_auth.current_user_profile(current_user)
