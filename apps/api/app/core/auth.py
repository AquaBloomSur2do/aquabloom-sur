"""Autenticación propia de AquaBloom Sur (RF-08) sobre el esquema PostgreSQL desplegado.

Tablas reales (ver `apps/api/tests/schema_pg_real.sql`):
    public.users          id, email (minúsculas, UNIQUE), password_hash, role, status
    public.profiles       id (FK users ON DELETE CASCADE), name, status, email
    public.auth_sessions  id (sin default: uuid4 en Python), user_id, refresh_hash
                          (UNIQUE), expires_at, created_at, last_activity_at, mfa_verified

No existe ningún bypass: desarrollo, pruebas y producción validan el token igual.

Helpers para Tanda 1 (`/auth/register`, `/auth/login`, `/auth/refresh`, `/auth/logout`):
    create_user_with_profile        alta atómica users + profiles (una transacción)
    hash_password / verify_password  hashlib.scrypt + salt aleatorio + compare_digest
    create_access_token / verify_jwt PyJWT HS256 con iss, aud, exp, iat, sub (+ sid)
    create_auth_session              sesión con refresh token opaco (solo se guarda su hash)
    rotate_refresh_session           rotación en una transacción con SELECT ... FOR UPDATE
    revoke_auth_session / revoke_all_user_sessions   logout = DELETE de la sesión

Pendiente documentado (fuera de la Base P0):
- Hashes `scrypt-v1$...` existentes en el entorno desplegado: su formato es de tres
  componentes separados por `$`, pero los parámetros (N, r, p, dklen, codificación)
  no están confirmados. `verify_password` los rechaza explícitamente hasta que se
  incorporen los parámetros exactos con un vector de prueba sintético; no se
  inventan parámetros.
- MFA TOTP completo (`public.user_mfa`, `public.mfa_recovery_codes`,
  `public.login_attempts`). Aquí solo se garantiza que una sesión con
  `mfa_verified = false` de un usuario con MFA habilitada NO sirve como acceso pleno
  y que la rotación de refresh nunca eleva `mfa_verified`.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from uuid import UUID, uuid4

import jwt
import psycopg
from fastapi import Depends, Header, HTTPException, Request, Security, status
from fastapi.exceptions import RequestValidationError
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg.errors import UniqueViolation

from apps.api.app.core.config import settings
from apps.api.app.core.database import fetch_all, fetch_one, get_db_connection
from apps.api.app.core.permissions import CATALOG_ACTIONS, has_permission

security = HTTPBearer()
optional_security = HTTPBearer(auto_error=False)

JWT_ALGORITHM = "HS256"
REQUIRED_JWT_CLAIMS = ("exp", "iat", "iss", "aud", "sub")

# Roles y estados permitidos por los CHECK de public.users.
USER_ROLES = frozenset({"administrador", "supervisor", "investigador", "auditor"})
DEFAULT_USER_ROLE = "auditor"
USERS_EMAIL_UNIQUE_CONSTRAINT = "users_email_key"

# Parámetros scrypt propios (OWASP: N=2^15, r=8, p=1). Quedan dentro del hash para
# poder endurecerlos sin invalidar contraseñas. Límites para no aceptar parámetros
# arbitrarios desde un hash almacenado.
SCRYPT_N = 2**15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 64
SCRYPT_SALT_BYTES = 16
SCRYPT_MAXMEM = 64 * 1024 * 1024
SCRYPT_MAX_N = 2**17
SCRYPT_MAX_R = 16
SCRYPT_MAX_P = 4
PASSWORD_MAX_LENGTH = 1024
PASSWORD_HASH_SCHEME = "scrypt"
# Formato del entorno desplegado; parámetros pendientes de confirmación.
LEGACY_SCRYPT_V1_PREFIX = "scrypt-v1$"
REFRESH_TOKEN_BYTES = 48


class AuthException(Exception):
    def __init__(self, message: str, details: dict):
        self.message = message
        self.details = details


class EmailAlreadyRegisteredError(Exception):
    """El correo normalizado ya existe en `public.users` (restricción users_email_key)."""


# --- Contraseñas -------------------------------------------------------------------


def _b64encode(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def hash_password(password: str) -> str:
    """Devuelve `scrypt$N$r$p$salt_b64$hash_b64` con salt aleatorio por contraseña."""
    if not password:
        raise ValueError("La contraseña no puede estar vacía.")
    if len(password) > PASSWORD_MAX_LENGTH:
        raise ValueError("La contraseña excede el largo máximo permitido.")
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
    """Compara en tiempo constante; un hash malformado o no soportado nunca autentica.

    `scrypt-v1$...` (formato del entorno desplegado) se rechaza hasta confirmar sus
    parámetros exactos; ver docstring del módulo.
    """
    if not password or not stored_hash or len(password) > PASSWORD_MAX_LENGTH:
        return False
    if stored_hash.startswith(LEGACY_SCRYPT_V1_PREFIX):
        return False
    try:
        scheme, n, r, p, salt_b64, hash_b64 = stored_hash.split("$")
        if scheme != PASSWORD_HASH_SCHEME:
            return False
        n_value, r_value, p_value = int(n), int(r), int(p)
        if not (
            1 < n_value <= SCRYPT_MAX_N
            and 0 < r_value <= SCRYPT_MAX_R
            and 0 < p_value <= SCRYPT_MAX_P
        ):
            return False
        salt = base64.b64decode(salt_b64, validate=True)
        expected = base64.b64decode(hash_b64, validate=True)
        derived = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n_value,
            r=r_value,
            p=p_value,
            dklen=len(expected),
            maxmem=SCRYPT_MAXMEM,
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(derived, expected)


# --- Alta de usuario (public.users + public.profiles) ------------------------------


def normalize_email(email: str) -> str:
    """Normalización canónica: `email.strip().lower()` (CHECK email = lower(email))."""
    return email.strip().lower()


def create_user_with_profile(
    email: str,
    password: str,
    full_name: str,
    *,
    role: str = DEFAULT_USER_ROLE,
    connection: psycopg.Connection | None = None,
) -> dict[str, Any]:
    """Inserta `public.users` y `public.profiles` en UNA transacción.

    Si falla el perfil, el usuario se revierte. El endpoint público de registro NO
    debe aceptar `role` desde el cuerpo de la solicitud (usar el valor por defecto).
    Lanza `EmailAlreadyRegisteredError` si el correo ya existe.

    Pasar `connection` para hacer el alta dentro de la transacción del llamador (p. ej.
    registro + sesión inicial): si algo falla después, el usuario también se revierte.
    """
    normalized = normalize_email(email)
    name = full_name.strip()
    if not normalized or "@" not in normalized:
        raise ValueError("Correo inválido.")
    if not name:
        raise ValueError("El nombre es obligatorio.")
    if role not in USER_ROLES:
        raise ValueError("Rol no permitido.")
    password_hash = hash_password(password)

    def insert_user_and_profile(
        conn: psycopg.Connection,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        user = conn.execute(
            """
            INSERT INTO public.users (email, password_hash, role)
            VALUES (%s, %s, %s)
            RETURNING id, email, role, status, created_at
            """,
            (normalized, password_hash, role),
        ).fetchone()
        profile = conn.execute(
            """
            INSERT INTO public.profiles (id, name, email)
            VALUES (%s, %s, %s)
            RETURNING name
            """,
            (user["id"], name, normalized),
        ).fetchone()
        return user, profile

    try:
        if connection is not None:
            user, profile = insert_user_and_profile(connection)
        else:
            with get_db_connection() as own_connection:
                user, profile = insert_user_and_profile(own_connection)
    except UniqueViolation as exc:
        if exc.diag.constraint_name == USERS_EMAIL_UNIQUE_CONSTRAINT:
            raise EmailAlreadyRegisteredError(normalized) from None
        raise
    return {**user, "full_name": profile["name"]}


# --- JWT propio --------------------------------------------------------------------


def _jwt_secret() -> str:
    return settings.jwt_secret.get_secret_value()


def create_access_token(
    user_id: UUID | str,
    email: str | None,
    role: str | None,
    session_id: UUID | str | None = None,
) -> str:
    """Emite un access token HS256. `role` es informativo: la autorización consulta BD."""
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


def _require_uuid_claim(payload: dict[str, Any], claim: str, code: str) -> None:
    try:
        UUID(str(payload[claim]))
    except (KeyError, ValueError):
        raise AuthException(f"Token con `{claim}` inválido.", {"code": code}) from None


def verify_jwt(token: str) -> dict[str, Any]:
    """Valida firma, algoritmo, emisor, audiencia, expiración y UUIDs. Lanza AuthException."""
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

    _require_uuid_claim(payload, "sub", "INVALID_SUB")
    if payload.get("sid") is not None:
        _require_uuid_claim(payload, "sid", "INVALID_TOKEN")
    return payload


# --- Sesiones (public.auth_sessions) -----------------------------------------------


def generate_refresh_token() -> str:
    """Token opaco y aleatorio para el cliente; en la BD solo se guarda su hash."""
    return secrets.token_urlsafe(REFRESH_TOKEN_BYTES)


def hash_refresh_token(raw_token: str) -> str:
    """SHA-256 hexadecimal para `public.auth_sessions.refresh_hash`."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


_SESSION_COLUMNS = "id, user_id, expires_at, created_at, last_activity_at, mfa_verified"


def create_auth_session(
    user_id: UUID | str,
    *,
    mfa_verified: bool = False,
    ttl_seconds: int | None = None,
    connection: psycopg.Connection | None = None,
) -> tuple[dict[str, Any], str]:
    """Crea una sesión con `id = uuid4()` y devuelve `(sesión, refresh_token_en_claro)`.

    Pasar `connection` para crearla en la misma transacción que el login.
    """
    raw_token = generate_refresh_token()
    ttl = ttl_seconds if ttl_seconds is not None else settings.refresh_token_ttl_seconds
    params = (
        uuid4(),
        str(user_id),
        hash_refresh_token(raw_token),
        datetime.now(UTC) + timedelta(seconds=ttl),
        mfa_verified,
    )
    query = f"""
        INSERT INTO public.auth_sessions (id, user_id, refresh_hash, expires_at, mfa_verified)
        VALUES (%s, %s, %s, %s, %s)
        RETURNING {_SESSION_COLUMNS}
    """
    if connection is not None:
        session = connection.execute(query, params).fetchone()
    else:
        session = fetch_one(query, params)
    return session, raw_token


def rotate_refresh_session(raw_refresh_token: str) -> tuple[dict[str, Any], str]:
    """Rota el refresh token en UNA transacción (`SELECT ... FOR UPDATE` + `UPDATE`).

    - Un token ya rotado, inexistente o vencido -> `AuthException` (401).
    - Usuario inactivo -> `AuthException`; no se emite nada.
    - `expires_at` NO se extiende (duración absoluta) y `mfa_verified` NO se eleva.
    Dos refresh concurrentes con el mismo token: solo uno tiene éxito.
    """
    new_raw_token = generate_refresh_token()
    with get_db_connection() as connection:
        current = connection.execute(
            """
            SELECT s.id, s.user_id, (s.expires_at > now()) AS is_current,
                   u.status AS user_status
            FROM public.auth_sessions AS s
            JOIN public.users AS u ON u.id = s.user_id
            WHERE s.refresh_hash = %s
            FOR UPDATE OF s
            """,
            (hash_refresh_token(raw_refresh_token),),
        ).fetchone()
        if current is None:
            raise AuthException(
                "Refresh token inválido o ya utilizado.",
                {"code": "INVALID_REFRESH_TOKEN"},
            )
        if not current["is_current"]:
            raise AuthException("La sesión expiró.", {"code": "SESSION_EXPIRED"})
        if current["user_status"] != "active":
            raise AuthException(
                "La cuenta no existe o está deshabilitada.", {"code": "INACTIVE_USER"}
            )
        rotated = connection.execute(
            f"""
            UPDATE public.auth_sessions
            SET refresh_hash = %s, last_activity_at = now()
            WHERE id = %s
            RETURNING {_SESSION_COLUMNS}
            """,
            (hash_refresh_token(new_raw_token), current["id"]),
        ).fetchone()
    return rotated, new_raw_token


def revoke_auth_session(session_id: UUID | str, user_id: UUID | str) -> bool:
    """Logout: elimina la sesión del usuario autenticado. Devuelve si existía."""
    deleted = fetch_one(
        "DELETE FROM public.auth_sessions WHERE id = %s AND user_id = %s RETURNING id",
        (str(session_id), str(user_id)),
    )
    return deleted is not None


def revoke_all_user_sessions(
    user_id: UUID | str, *, connection: psycopg.Connection | None = None
) -> int:
    """Revoca todas las sesiones de un usuario (solo con autorización adecuada).

    Pasar `connection` para revocarlas en la misma transacción que otra operación
    (p. ej. confirmar MFA y emitir la sesión nueva).
    """
    query = "DELETE FROM public.auth_sessions WHERE user_id = %s RETURNING id"
    if connection is not None:
        rows = connection.execute(query, (str(user_id),)).fetchall()
    else:
        rows = fetch_all(query, (str(user_id),))
    return len(rows)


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
    """Usuario ACTUAL desde PostgreSQL (`public.users` + `public.profiles`).

    - Rechaza usuarios inexistentes o con `status != 'active'`.
    - El rol devuelto es el de la BD, no el claim del token.
    - Si el token trae `sid`, la sesión debe seguir vigente (logout lo invalida) y,
      si el usuario tiene MFA habilitada, estar verificada (`mfa_verified`).
    """
    _require_uuid_claim(payload, "sub", "INVALID_SUB")
    if payload.get("sid") is not None:
        _require_uuid_claim(payload, "sid", "INVALID_TOKEN")
    user = fetch_one(
        """
        SELECT u.id, u.email, u.role, u.status, p.name AS full_name,
               s.id AS session_id, s.mfa_verified AS session_mfa_verified,
               EXISTS (
                   SELECT 1 FROM public.user_mfa AS m
                   WHERE m.user_id = u.id AND m.enabled
               ) AS mfa_enabled
        FROM public.users AS u
        LEFT JOIN public.profiles AS p ON p.id = u.id
        LEFT JOIN public.auth_sessions AS s
               ON s.id = %(sid)s::uuid AND s.user_id = u.id AND s.expires_at > now()
        WHERE u.id = %(sub)s::uuid
        """,
        {"sub": payload["sub"], "sid": payload.get("sid")},
    )
    if user is None or user["status"] != "active":
        raise AuthException(
            "La cuenta no existe o está deshabilitada.", {"code": "INACTIVE_USER"}
        )
    if payload.get("sid") is not None:
        if user["session_id"] is None:
            raise AuthException(
                "La sesión fue cerrada o expiró.", {"code": "SESSION_REVOKED"}
            )
        if user["mfa_enabled"] and not user["session_mfa_verified"]:
            raise AuthException(
                "Se requiere completar el segundo factor.", {"code": "MFA_REQUIRED"}
            )
    return {
        "id": user["id"],
        "email": user["email"],
        "role": user["role"],
        "status": user["status"],
        "full_name": user["full_name"],
        "session_id": user["session_id"],
        "claims": payload,
    }


def get_current_principal(
    current_user: dict = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    """Identidad AUTORIZADA para las dependencias de permisos.

    Se construye SOLO con datos vigentes de PostgreSQL (`get_current_user`): el
    `role` es el de `public.users` y se descartan `user_metadata`, `app_metadata`,
    `permissions` y `role` del token, de modo que `has_permission` no puede leer
    privilegios del JWT crudo. Mantiene `sub` para los dominios que lo usan.
    """
    session_id = current_user["session_id"]
    return {
        "sub": str(current_user["id"]),
        "user_id": current_user["id"],
        "email": current_user["email"],
        "role": current_user["role"],
        "status": current_user["status"],
        "full_name": current_user["full_name"],
        "sid": str(session_id) if session_id is not None else None,
    }


def _require_principal_permission(
    principal: dict[str, Any], permission: str, message: str
) -> dict[str, Any]:
    if not has_permission(principal, permission):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=message)
    return principal


def get_user_memberships(user_id: UUID | str) -> list[dict[str, Any]]:
    """Membresías EFECTIVAS (usuario, membresía y organización activos)."""
    return fetch_all(
        """
        SELECT m.id, m.organization_id, m.role, m.status,
               o.name AS organization_name, o.identifier AS organization_identifier,
               o.status AS organization_status
        FROM public.memberships AS m
        JOIN public.organizations AS o ON o.id = m.organization_id
        JOIN public.users AS u ON u.id = m.user_id
        WHERE m.user_id = %s
          AND u.status = 'active'
          AND m.status = 'active'
          AND o.status = 'active'
        ORDER BY o.name
        """,
        (str(user_id),),
    )


_EFFECTIVE_MEMBERSHIP_SQL = """
    SELECT m.id, m.role, m.status, m.organization_id
    FROM public.memberships AS m
    JOIN public.organizations AS o ON o.id = m.organization_id
    JOIN public.users AS u ON u.id = m.user_id
    WHERE m.user_id = %s
      AND m.organization_id = %s
      AND u.status = 'active'
      AND m.status = 'active'
      AND o.status = 'active'
"""


def _verify_organization_membership(
    user_id: str,
    organization_id: UUID,
    normalized_roles: set[str],
    connection: psycopg.Connection | None = None,
) -> dict[str, Any]:
    """Membresía efectiva con rol permitido (403 si no).

    Con `connection` la consulta corre en ESA transacción: así quien ya tiene una
    conexión abierta no pide una segunda al pool (con carga, eso agotaba el pool).
    """
    params = (user_id, str(organization_id))
    if connection is None:
        membership = fetch_one(_EFFECTIVE_MEMBERSHIP_SQL, params)
    else:
        membership = connection.execute(_EFFECTIVE_MEMBERSHIP_SQL, params).fetchone()
    if membership is None or (
        normalized_roles and str(membership["role"]).lower() not in normalized_roles
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes una membresía activa con el rol requerido.",
        )
    return membership


def require_organization_role(
    *allowed_roles: str,
    org_id_param: str | None = None,
) -> Callable[..., dict[str, Any]]:
    """Exige membresía efectiva en la organización con alguno de los roles dados.

    Por defecto lee `X-Organization-ID`; si se indica `org_id_param`, lee el UUID
    desde `request.path_params[org_id_param]`. El rol GLOBAL (`public.users.role`)
    NO concede acceso a organizaciones ajenas; solo cuenta `public.memberships`.
    """
    normalized = {role.strip().lower() for role in allowed_roles}

    if org_id_param is not None:
        def path_checker(
            request: Request,
            current_user: dict = Depends(get_current_user),  # noqa: B008
        ) -> dict[str, Any]:
            raw_org_id = request.path_params.get(org_id_param)
            try:
                organization_id = UUID(str(raw_org_id))
            except (TypeError, ValueError) as exc:
                raise RequestValidationError(
                    [
                        {
                            "type": "uuid_parsing",
                            "loc": ("path", org_id_param),
                            "msg": "Input should be a valid UUID",
                            "input": raw_org_id,
                        }
                    ]
                ) from exc
            membership = _verify_organization_membership(
                str(current_user["id"]), organization_id, normalized
            )
            return {**current_user, "membership": membership}

        return path_checker

    def checker(
        organization_id: Annotated[UUID, Header(alias="X-Organization-ID")],
        payload: dict = Security(verify_supabase_jwt),  # noqa: B008
    ) -> dict[str, Any]:
        membership = _verify_organization_membership(
            str(payload["sub"]), organization_id, normalized
        )
        return {**payload, "membership": membership}

    return checker


def verify_organization_role(
    user_id: UUID | str,
    organization_id: UUID | str,
    allowed_roles: Iterable[str],
    *,
    connection: psycopg.Connection | None = None,
) -> dict[str, Any]:
    """Misma regla que `require_organization_role`, cuando la organización sale del recurso.

    Sirve para endpoints cuya organización no viene en la ruta ni en un header, sino
    que se deduce del recurso (p. ej. la organización dueña de un dataset). Exige
    membresía EFECTIVA con alguno de los roles; si no, 403. El rol global no cuenta.
    Si el llamador ya abrió una transacción, debe pasar su `connection`.
    """
    normalized = {role.strip().lower() for role in allowed_roles}
    return _verify_organization_membership(
        str(user_id), UUID(str(organization_id)), normalized, connection
    )


def require_admin(
    principal: dict = Depends(get_current_principal),  # noqa: B008
) -> dict:
    return _require_principal_permission(
        principal, "admin", "Solo los administradores pueden realizar esta acción."
    )


def require_catalog_create_permission(
    principal: dict = Depends(get_current_principal),  # noqa: B008
) -> dict:
    return _require_principal_permission(
        principal, CATALOG_ACTIONS["CREATE"], "No tienes permisos para crear lagos."
    )


def require_catalog_update_permission(
    principal: dict = Depends(get_current_principal),  # noqa: B008
) -> dict:
    return _require_principal_permission(
        principal,
        CATALOG_ACTIONS["UPDATE"],
        "No tienes permisos para actualizar lagos.",
    )


def require_catalog_disable_permission(
    principal: dict = Depends(get_current_principal),  # noqa: B008
) -> dict:
    return _require_principal_permission(
        principal,
        CATALOG_ACTIONS["DISABLE"],
        "No tienes permisos para desactivar lagos.",
    )
