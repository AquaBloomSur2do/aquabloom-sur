"""Autenticación propia de AquaBloom Sur (RF-08): JWT HS256 + contraseñas scrypt.

No existe ningún bypass: desarrollo, pruebas y producción validan el token igual.

Helpers para `/auth/login`, `/auth/register` y `/auth/refresh` (Tanda 1):
    hash_password / verify_password          -> hashlib.scrypt + salt + compare_digest
    create_access_token / verify_jwt         -> PyJWT HS256 con iss, aud, exp, iat, sub
    generate_refresh_token / hash_refresh_token -> token opaco + SHA-256 para la BD
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from collections.abc import Callable
from typing import Annotated, Any
from uuid import UUID, uuid4

import jwt
from fastapi import APIRouter, Header, HTTPException, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from apps.api.app.core.config import settings
from apps.api.app.core.database import fetch_all, fetch_one, supabase
from apps.api.app.core.permissions import CATALOG_ACTIONS, has_permission
from apps.api.app.domains.identity.service_identity import get_current_user_profile

router = APIRouter(prefix="/auth", tags=["Auth"])
security = HTTPBearer()
optional_security = HTTPBearer(auto_error=False)

JWT_ALGORITHM = "HS256"
REQUIRED_JWT_CLAIMS = ("exp", "iat", "iss", "aud", "sub")

# Parámetros scrypt (OWASP: N=2^15, r=8, p=1). Quedan dentro del hash almacenado
# para poder endurecerlos a futuro sin invalidar contraseñas existentes.
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 64
SCRYPT_SALT_BYTES = 16
SCRYPT_MAXMEM = 64 * 1024 * 1024
PASSWORD_HASH_SCHEME = "scrypt"
REFRESH_TOKEN_BYTES = 48


class AuthException(Exception):
    def __init__(self, message: str, details: dict):
        self.message = message
        self.details = details


class OrganizationResponse(BaseModel):
    id: UUID
    name: str
    status: str


class MembershipResponse(BaseModel):
    id: UUID
    role: str
    status: str
    organization: OrganizationResponse


class CurrentUserResponse(BaseModel):
    id: UUID
    email: str | None
    memberships: list[MembershipResponse]


# --- Contraseñas -------------------------------------------------------------------


def _b64encode(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    """Devuelve `scrypt$N$r$p$salt_b64$hash_b64` con salt aleatorio por contraseña."""
    if not password:
        raise ValueError("La contraseña no puede estar vacía.")
    salt = secrets.token_bytes(SCRYPT_SALT_BYTES)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=SCRYPT_N,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
        maxmem=SCRYPT_MAXMEM,
    )
    return "$".join(
        (
            PASSWORD_HASH_SCHEME,
            str(SCRYPT_N),
            str(SCRYPT_R),
            str(SCRYPT_P),
            _b64encode(salt),
            _b64encode(derived),
        )
    )


def verify_password(password: str, stored_hash: str) -> bool:
    """Compara en tiempo constante; un hash malformado nunca autentica."""
    if not password or not stored_hash:
        return False
    try:
        scheme, n, r, p, salt_b64, hash_b64 = stored_hash.split("$")
        if scheme != PASSWORD_HASH_SCHEME:
            return False
        salt = base64.b64decode(salt_b64, validate=True)
        expected = base64.b64decode(hash_b64, validate=True)
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
            maxmem=SCRYPT_MAXMEM,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(derived, expected)


# --- JWT propio --------------------------------------------------------------------


def _jwt_secret() -> str:
    return settings.jwt_secret.get_secret_value()


def create_access_token(
    user_id: UUID | str,
    email: str | None,
    role: str | None,
    session_id: UUID | str | None = None,
) -> str:
    """Emite un access token HS256 firmado con `JWT_SECRET`."""
    now = int(time.time())
    claims: dict[str, Any] = {
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "sub": str(user_id),
        "email": email,
        "role": role,
        "iat": now,
        "exp": now + settings.access_token_ttl_seconds,
        "jti": str(uuid4()),
    }
    if session_id is not None:
        claims["sid"] = str(session_id)
    return jwt.encode(claims, _jwt_secret(), algorithm=JWT_ALGORITHM)


def verify_jwt(token: str) -> dict[str, Any]:
    """Valida firma, algoritmo, emisor, audiencia y expiración. Lanza AuthException."""
    try:
        payload = jwt.decode(
            token,
            _jwt_secret(),
            algorithms=[JWT_ALGORITHM],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": list(REQUIRED_JWT_CLAIMS)},
        )
    except jwt.ExpiredSignatureError:
        raise AuthException("El token JWT ha expirado.", {"code": "TOKEN_EXPIRED"})
    except jwt.InvalidAudienceError:
        raise AuthException(
            "Audiencia del token inválida.", {"code": "INVALID_AUDIENCE"}
        )
    except jwt.InvalidIssuerError:
        raise AuthException("Emisor del token inválido.", {"code": "INVALID_ISSUER"})
    except jwt.PyJWTError:
        raise AuthException("Token JWT alterado o inválido.", {"code": "INVALID_TOKEN"})

    try:
        UUID(str(payload["sub"]))
    except ValueError:
        raise AuthException(
            "Token sin identificador de usuario válido (sub).", {"code": "INVALID_SUB"}
        )
    return payload


def generate_refresh_token() -> str:
    """Token opaco y aleatorio para el cliente; en la BD solo se guarda su hash."""
    return secrets.token_urlsafe(REFRESH_TOKEN_BYTES)


def hash_refresh_token(raw_token: str) -> str:
    """SHA-256 hexadecimal para `auth.refresh_sessions.token_hash`."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


# --- Dependencias FastAPI ----------------------------------------------------------


def verify_bearer_token(
    credentials: HTTPAuthorizationCredentials = Security(security),  # noqa: B008
) -> dict[str, Any]:
    """Dependencia base: exige `Authorization: Bearer <jwt propio>` válido."""
    return verify_jwt(credentials.credentials)


# Alias temporal: los dominios (y sus pruebas) dependen de este nombre. Ya NO valida
# tokens de Supabase: es exactamente `verify_bearer_token`.
verify_supabase_jwt = verify_bearer_token


def optional_verify_supabase_jwt(
    credentials: HTTPAuthorizationCredentials | None = Security(optional_security),  # noqa: B008
) -> dict | None:
    if credentials is None:
        return None
    return verify_bearer_token(credentials)


def get_current_user(
    payload: dict = Security(verify_supabase_jwt),  # noqa: B008
) -> dict[str, Any]:
    """Usuario del token cargado desde PostgreSQL; rechaza cuentas inexistentes o inactivas."""
    user = fetch_one(
        """
        SELECT id, email, full_name, is_active, last_login_at
        FROM auth.users
        WHERE id = %s
        """,
        (payload["sub"],),
    )
    if user is None or not user["is_active"]:
        raise AuthException(
            "La cuenta no existe o está deshabilitada.", {"code": "INACTIVE_USER"}
        )
    return {**user, "role": payload.get("role"), "claims": payload}


def get_user_memberships(user_id: UUID | str) -> list[dict[str, Any]]:
    """Membresías del usuario con su organización (PostgreSQL real)."""
    return fetch_all(
        """
        SELECT m.id, m.role, m.status, m.organization_id,
               o.name AS organization_name, o.status AS organization_status
        FROM public.memberships AS m
        JOIN public.organizations AS o ON o.id = m.organization_id
        WHERE m.user_id = %s
        ORDER BY o.name
        """,
        (str(user_id),),
    )


def require_organization_role(*allowed_roles: str) -> Callable[..., dict[str, Any]]:
    """Exige membresía activa en `X-Organization-ID` con alguno de los roles dados."""
    normalized = {role.strip().lower() for role in allowed_roles}

    def checker(
        organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
        payload: dict = Security(verify_supabase_jwt),  # noqa: B008
    ) -> dict[str, Any]:
        membership = fetch_one(
            """
            SELECT m.id, m.role, m.status, m.organization_id
            FROM public.memberships AS m
            JOIN public.organizations AS o ON o.id = m.organization_id
            WHERE m.user_id = %s
              AND m.organization_id = %s
              AND m.status = 'active'
              AND o.status = 'active'
            """,
            (payload["sub"], str(organization_id)),
        )
        if membership is None or (
            normalized and str(membership["role"]).lower() not in normalized
        ):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes una membresía activa con el rol requerido.",
            )
        return {**payload, "membership": membership}

    return checker


@router.get("/me", response_model=CurrentUserResponse)
def read_current_user(payload: dict = Security(verify_supabase_jwt)):  # noqa: B008
    # Pendiente Tanda 1 (identity): reemplazar Supabase por consultas PostgreSQL.
    user_id = payload.get("sub")
    email = payload.get("email")

    if not user_id:
        raise AuthException(
            "Token sin identificador de usuario (sub).", {"code": "MISSING_SUB"}
        )

    if supabase is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="El servicio de base de datos no está disponible",
        )

    try:
        return get_current_user_profile(supabase, UUID(user_id), email)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al recuperar el perfil.",
        ) from exc


def require_admin(payload: dict = Security(verify_supabase_jwt)) -> dict:  # noqa: B008
    if not has_permission(payload, "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo los administradores pueden realizar esta acción.",
        )
    return payload


def require_catalog_create_permission(
    payload: dict = Security(verify_supabase_jwt),  # noqa: B008
) -> dict:
    if not has_permission(payload, CATALOG_ACTIONS["CREATE"]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permisos para crear lagos.",
        )
    return payload


def require_catalog_update_permission(
    payload: dict = Security(verify_supabase_jwt),  # noqa: B008
) -> dict:
    if not has_permission(payload, CATALOG_ACTIONS["UPDATE"]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permisos para actualizar lagos.",
        )
    return payload


def require_catalog_disable_permission(
    payload: dict = Security(verify_supabase_jwt),  # noqa: B008
) -> dict:
    if not has_permission(payload, CATALOG_ACTIONS["DISABLE"]):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permisos para desactivar lagos.",
        )
    return payload
