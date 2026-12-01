import secrets
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Header, HTTPException, status

from apps.api.app.core.auth import get_current_principal
from apps.api.app.core.config import settings
from apps.api.app.core.permissions import has_permission

__all__ = ["mock_get_current_user", "require_internal_service", "require_permission"]


def mock_get_current_user(
    authorization: Annotated[str | None, Header()] = None,
) -> dict | None:
    """Mock temporal para evaluar el criterio de aceptación del ticket."""
    if not authorization:
        return None
    if authorization == "Bearer token-admin":
        return {"id": "1", "role": "admin"}
    if authorization == "Bearer token-empleado":
        return {"id": "2", "role": "empleado"}

    return None


def require_permission(required_permission: str) -> Callable:
    """Protege endpoints con el rol VIGENTE en `public.users` (vía `get_current_user`).

    Usuario inexistente/inactivo, sesión `sid` cerrada o MFA pendiente -> 401;
    rol sin el permiso -> 403. Nunca se leen roles ni permisos del JWT crudo.
    """

    def permission_checker(
        principal: Annotated[dict, Depends(get_current_principal)],
    ) -> dict:
        if not has_permission(principal, required_permission):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Permisos insuficientes",
            )
        return principal

    return permission_checker


require_admin = require_permission("admin")


def require_internal_service(
    token: Annotated[str | None, Header(alias="X-Internal-Token")] = None,
) -> None:
    """Valida la credencial exclusiva para llamadas entre backends."""
    configured_token = settings.internal_service_token
    if configured_token is None or not configured_token.get_secret_value():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Autenticación interna no configurada.",
        )
    if token is None or not secrets.compare_digest(
        token, configured_token.get_secret_value()
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Autenticación interna requerida.",
        )
