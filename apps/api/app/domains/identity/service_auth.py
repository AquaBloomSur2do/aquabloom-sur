"""Reglas de negocio de `/auth/*` sobre los helpers de `apps.api.app.core.auth`.

Fuera de alcance (Tanda 2): MFA TOTP, códigos de recuperación y límite de intentos
(429). Mientras tanto, una cuenta con MFA habilitada NO obtiene sesión por login.
"""

from __future__ import annotations

from functools import cache
from typing import Any

from apps.api.app.core.auth import (
    AuthException,
    create_access_token,
    create_auth_session,
    create_user_with_profile,
    get_user_memberships,
    hash_password,
    revoke_auth_session,
    rotate_refresh_session,
    verify_password,
)
from apps.api.app.core.config import settings
from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.identity import model_auth
from apps.api.app.domains.identity.schemas_auth import (
    LoginInput,
    RefreshInput,
    RegisterInput,
)

AUTH_PROVIDER = "aquabloom"
TOKEN_TYPE = "bearer"
# Mismo mensaje para correo inexistente, contraseña incorrecta o cuenta inactiva.
INVALID_CREDENTIALS_MESSAGE = "Credenciales inválidas."


@cache
def _timing_equalizer_hash() -> str:
    """Hash descartable para gastar el mismo tiempo cuando el correo no existe."""
    return hash_password("contrasena-inexistente-para-igualar-tiempos")


def _invalid_credentials() -> AuthException:
    return AuthException(INVALID_CREDENTIALS_MESSAGE, {"code": "INVALID_CREDENTIALS"})


def build_session_response(
    user: dict[str, Any], access_token: str, refresh_token: str
) -> dict[str, Any]:
    """Forma `Sesión` del contrato."""
    return {
        "access_token": access_token,
        "token_type": TOKEN_TYPE,
        "expires_in": settings.access_token_ttl_seconds,
        "refresh_token": refresh_token,
        "mfa_required": False,
        "user": {
            "id": user["id"],
            "email": user["email"],
            "app_metadata": {"role": user["role"], "auth_provider": AUTH_PROVIDER},
        },
    }


def register(data: RegisterInput) -> dict[str, Any]:
    """Alta pública como `auditor` y sesión inicial en UNA transacción.

    Si la sesión no se puede crear, el usuario y su perfil se revierten (no quedan
    cuentas sin sesión que bloqueen un reintento con 409).
    Lanza `EmailAlreadyRegisteredError` si el correo ya existe (el controller → 409).
    """
    with get_db_connection() as connection:
        user = create_user_with_profile(
            data.email, data.password, data.full_name, connection=connection
        )
        session, refresh_token = create_auth_session(user["id"], connection=connection)
        access_token = create_access_token(
            user["id"], user["email"], user["role"], session["id"]
        )
    return build_session_response(user, access_token, refresh_token)


def login(data: LoginInput) -> dict[str, Any]:
    """Valida credenciales y crea la sesión en UNA transacción."""
    with get_db_connection() as connection:
        user = model_auth.get_login_candidate(connection, data.email)
        stored_hash = user["password_hash"] if user else _timing_equalizer_hash()
        password_ok = verify_password(data.password, stored_hash)
        if user is None or not password_ok or user["status"] != "active":
            raise _invalid_credentials()
        if user["mfa_enabled"]:
            # El segundo factor llega en Tanda 2: sin verificarlo no hay sesión.
            raise AuthException(
                "Se requiere un segundo factor válido.", {"code": "MFA_REQUIRED"}
            )
        session, refresh_token = create_auth_session(user["id"], connection=connection)
        access_token = create_access_token(
            user["id"], user["email"], user["role"], session["id"]
        )
    return build_session_response(user, access_token, refresh_token)


def refresh(data: RefreshInput) -> dict[str, Any]:
    """Rota el refresh token (el anterior queda inutilizable) y emite un access nuevo."""
    session, refresh_token = rotate_refresh_session(data.refresh_token)
    user = model_auth.get_session_owner(session["user_id"])
    if user is None or user["status"] != "active":
        raise AuthException(
            "La cuenta no existe o está deshabilitada.", {"code": "INACTIVE_USER"}
        )
    access_token = create_access_token(
        user["id"], user["email"], user["role"], session["id"]
    )
    return build_session_response(user, access_token, refresh_token)


def logout(current_user: dict[str, Any]) -> None:
    """Borra la sesión del token: el mismo access token deja de servir."""
    session_id = current_user["session_id"]
    if session_id is None:
        raise AuthException(
            "El token no pertenece a una sesión activa.", {"code": "INVALID_SESSION"}
        )
    if not revoke_auth_session(session_id, current_user["id"]):
        raise AuthException(
            "La sesión fue cerrada o expiró.", {"code": "SESSION_REVOKED"}
        )


def current_user_profile(current_user: dict[str, Any]) -> dict[str, Any]:
    """`CurrentUserResponse`: usuario vigente y solo sus membresías efectivas."""
    memberships = [
        {
            "id": row["id"],
            "role": row["role"],
            "status": row["status"],
            "organization": {
                "id": row["organization_id"],
                "name": row["organization_name"],
                "status": row["organization_status"],
            },
        }
        for row in get_user_memberships(current_user["id"])
    ]
    return {
        "id": current_user["id"],
        "email": current_user["email"],
        "memberships": memberships,
    }
