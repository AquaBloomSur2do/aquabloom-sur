"""Casos de uso de MFA: alta (`enroll`), confirmación (`confirm`) y segundo factor del login.

Reglas:
- `enroll` exige sesión reciente (< 5 min), crea una vinculación pendiente que vence
  a los 600 s y nunca reemplaza un MFA ya activo (409).
- `confirm` valida un TOTP real, activa el MFA, genera 10 códigos de recuperación
  (solo se guarda su hash), revoca TODAS las sesiones anteriores y emite una nueva
  con `mfa_verified = true`, todo en UNA transacción.
- Un paso TOTP solo sirve una vez (`user_mfa.last_counter`) y cada código de
  recuperación se borra al usarlo.
- Límite de intentos en `public.login_attempts` (429 con `Retry-After`).
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.core.auth import (
    AuthException,
    create_access_token,
    create_auth_session,
    revoke_all_user_sessions,
)
from apps.api.app.core.config import settings
from apps.api.app.core.database import get_db_connection
from apps.api.app.core.security_guards import (
    clear_attempts,
    ensure_not_rate_limited,
    mfa_rate_limit_key,
    register_attempt,
)
from apps.api.app.domains.identity import domain_mfa, model_mfa

logger = logging.getLogger(__name__)

MFA_MAX_ATTEMPTS = 5
MFA_ATTEMPT_WINDOW_SECONDS = 15 * 60
INVALID_CODE_MESSAGE = "Código de verificación inválido."
ENROLLMENT_EXPIRED_MESSAGE = "La vinculación MFA venció. Vuelve a iniciarla."


class MfaNotConfiguredError(RuntimeError):
    """Falta `MFA_ENCRYPTION_KEY` en este ambiente (503)."""


class MfaAlreadyEnabledError(Exception):
    """La cuenta ya tiene MFA activo (409)."""


class MfaNotPendingError(Exception):
    """No hay una vinculación pendiente que confirmar (409)."""


def _mfa_key() -> bytes:
    if settings.mfa_encryption_key is None:
        raise MfaNotConfiguredError("MFA_ENCRYPTION_KEY no está configurada.")
    return domain_mfa.load_mfa_key(settings.mfa_encryption_key.get_secret_value())


def enroll(current_user: dict[str, Any]) -> dict[str, Any]:
    """Crea (o reinicia) la vinculación pendiente y devuelve el `otpauth://`."""
    key = _mfa_key()
    user_id = current_user["id"]
    rate_key = mfa_rate_limit_key("enroll", user_id)
    ensure_not_rate_limited(
        rate_key,
        max_attempts=MFA_MAX_ATTEMPTS,
        window_seconds=MFA_ATTEMPT_WINDOW_SECONDS,
    )
    register_attempt(rate_key, window_seconds=MFA_ATTEMPT_WINDOW_SECONDS)

    secret = domain_mfa.generate_totp_secret()
    encrypted = domain_mfa.encrypt_totp_secret(secret, user_id=user_id, key=key)
    with get_db_connection() as connection:
        if not model_mfa.save_pending_enrollment(connection, user_id, encrypted):
            raise MfaAlreadyEnabledError(str(user_id))
    return {
        "provisioning_uri": domain_mfa.build_provisioning_uri(
            secret, current_user["email"]
        ),
        "expires_in": model_mfa.PENDING_ENROLLMENT_SECONDS,
        "enabled": False,
    }


def confirm(current_user: dict[str, Any], code: str) -> dict[str, Any]:
    """Activa el MFA con un TOTP válido y emite la sesión nueva verificada.

    Devuelve `{"user", "access_token", "refresh_token", "recovery_codes"}`; el
    controller arma la forma `Sesión` del contrato.
    """
    key = _mfa_key()
    user_id = current_user["id"]
    rate_key = mfa_rate_limit_key("confirm", user_id)
    ensure_not_rate_limited(
        rate_key,
        max_attempts=MFA_MAX_ATTEMPTS,
        window_seconds=MFA_ATTEMPT_WINDOW_SECONDS,
    )
    try:
        with get_db_connection() as connection:
            mfa = model_mfa.lock_user_mfa(connection, user_id)
            if mfa is None or mfa["enabled"]:
                raise MfaNotPendingError(str(user_id))
            if not mfa["is_fresh"]:
                raise AuthException(
                    ENROLLMENT_EXPIRED_MESSAGE, {"code": "MFA_ENROLLMENT_EXPIRED"}
                )
            try:
                secret = domain_mfa.decrypt_totp_secret(
                    mfa["encrypted_secret"], user_id=user_id, key=key
                )
            except domain_mfa.UnreadableMfaSecretError:
                raise AuthException(
                    ENROLLMENT_EXPIRED_MESSAGE, {"code": "MFA_ENROLLMENT_EXPIRED"}
                ) from None
            counter = domain_mfa.match_totp_counter(
                secret, code, last_counter=mfa["last_counter"]
            )
            if counter is None or not model_mfa.enable_mfa(
                connection, user_id, counter
            ):
                raise AuthException(INVALID_CODE_MESSAGE, {"code": "INVALID_MFA_CODE"})

            recovery_codes = domain_mfa.generate_recovery_codes()
            model_mfa.replace_recovery_codes(
                connection,
                user_id,
                [domain_mfa.hash_recovery_code(item) for item in recovery_codes],
            )
            revoke_all_user_sessions(user_id, connection=connection)
            session, refresh_token = create_auth_session(
                user_id, mfa_verified=True, connection=connection
            )
            access_token = create_access_token(
                user_id, current_user["email"], current_user["role"], session["id"]
            )
    except AuthException as exc:
        if exc.details.get("code") == "INVALID_MFA_CODE":
            register_attempt(rate_key, window_seconds=MFA_ATTEMPT_WINDOW_SECONDS)
        raise

    clear_attempts(rate_key, mfa_rate_limit_key("enroll", user_id))
    return {
        "user": current_user,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "recovery_codes": recovery_codes,
    }


def verify_second_factor(
    connection: psycopg.Connection, user_id: UUID | str, second_factor: str
) -> bool:
    """Valida un TOTP (seis dígitos) o un código de recuperación dentro del login.

    Usa la transacción del login: el paso TOTP usado o el código consumido solo se
    confirman si la sesión también se crea.
    """
    mfa = model_mfa.lock_user_mfa(connection, user_id)
    if mfa is None or not mfa["enabled"]:
        return False
    if domain_mfa.is_totp_format(second_factor):
        key = _mfa_key()
        try:
            secret = domain_mfa.decrypt_totp_secret(
                mfa["encrypted_secret"], user_id=user_id, key=key
            )
        except domain_mfa.UnreadableMfaSecretError:
            logger.warning("Secreto MFA ilegible | user_id=%s", user_id)
            return False
        counter = domain_mfa.match_totp_counter(
            secret, second_factor, last_counter=mfa["last_counter"]
        )
        return counter is not None and model_mfa.advance_last_counter(
            connection, user_id, counter
        )
    return model_mfa.consume_recovery_code(
        connection, user_id, domain_mfa.hash_recovery_code(second_factor)
    )
