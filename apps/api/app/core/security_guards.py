"""Guardas reutilizables: sesión reciente, MFA reciente y límite de intentos (429).

- `require_recent_session(minutes=5)`: la sesión del token (`sid`) se inició hace
  menos de `minutes` minutos. Para operaciones administrativas y el alta de MFA.
- `require_recent_mfa(minutes=5)`: además, la sesión se verificó con segundo factor
  (`auth_sessions.mfa_verified`). Para las operaciones "MFA reciente" de biblioteca
  e informes (Tandas 4 y 5).
- Límite de intentos sobre `public.login_attempts` (ventana fija por `key`):
  `consume_attempt` (cuenta PRIMERO y decide después, atómico frente a solicitudes
  simultáneas), `release_attempt` y `clear_attempts`.

Todas usan PostgreSQL real; no existe ningún bypass por ambiente.
"""

from __future__ import annotations

import hashlib
import math
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from fastapi import Depends, HTTPException, status

from apps.api.app.core.auth import AuthException, get_current_user
from apps.api.app.core.database import execute, fetch_one

RECENT_SESSION_MINUTES = 5
RATE_LIMIT_MESSAGE = "Demasiados intentos. Vuelve a intentarlo más tarde."


# --- Sesión reciente y MFA reciente ------------------------------------------------


def _session_state(current_user: dict[str, Any], minutes: int) -> dict[str, Any]:
    session_id = current_user.get("session_id")
    if session_id is None:
        raise AuthException(
            "Se requiere una sesión iniciada con /auth/login.",
            {"code": "SESSION_REQUIRED"},
        )
    state = fetch_one(
        """
        SELECT created_at > now() - make_interval(mins => %s) AS is_recent,
               mfa_verified
        FROM public.auth_sessions
        WHERE id = %s AND user_id = %s AND expires_at > now()
        """,
        (minutes, str(session_id), str(current_user["id"])),
    )
    if state is None:
        raise AuthException(
            "La sesión fue cerrada o expiró.", {"code": "SESSION_REVOKED"}
        )
    return state


def require_recent_session(
    minutes: int = RECENT_SESSION_MINUTES,
) -> Callable[..., dict[str, Any]]:
    """Exige una sesión iniciada hace menos de `minutes` minutos (401 si no)."""

    def dependency(
        current_user: dict = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        if not _session_state(current_user, minutes)["is_recent"]:
            raise AuthException(
                f"La sesión tiene más de {minutes} minutos. Inicia sesión de nuevo.",
                {"code": "SESSION_NOT_RECENT"},
            )
        return current_user

    return dependency


def require_recent_mfa(
    minutes: int = RECENT_SESSION_MINUTES,
) -> Callable[..., dict[str, Any]]:
    """Exige una sesión verificada con segundo factor en los últimos `minutes` minutos."""

    def dependency(
        current_user: dict = Depends(get_current_user),  # noqa: B008
    ) -> dict[str, Any]:
        state = _session_state(current_user, minutes)
        if not state["mfa_verified"]:
            raise AuthException(
                "Esta operación requiere una sesión verificada con segundo factor.",
                {"code": "MFA_REQUIRED"},
            )
        if not state["is_recent"]:
            raise AuthException(
                f"El segundo factor se verificó hace más de {minutes} minutos. "
                "Inicia sesión de nuevo.",
                {"code": "MFA_NOT_RECENT"},
            )
        return current_user

    return dependency


# --- Límite de intentos (public.login_attempts) ------------------------------------


def login_rate_limit_key(email: str) -> str:
    """Clave por correo normalizado; se guarda su hash, nunca el correo."""
    digest = hashlib.sha256(email.strip().lower().encode()).hexdigest()
    return f"login:{digest}"


def mfa_rate_limit_key(action: str, user_id: UUID | str) -> str:
    """Clave por usuario para `enroll` o `confirm`."""
    return f"mfa_{action}:{user_id}"


def _retry_after_seconds(window_start: datetime, window_seconds: int) -> int:
    remaining = window_start + timedelta(seconds=window_seconds) - datetime.now(UTC)
    return max(1, math.ceil(remaining.total_seconds()))


def consume_attempt(key: str, *, max_attempts: int, window_seconds: int) -> int:
    """Suma un intento ANTES de validar y responde 429 si supera `max_attempts`.

    El upsert sobre la PK `key` toma el bloqueo de la fila: dos solicitudes
    simultáneas se serializan y cada una ve un total distinto. Así, aunque lleguen N
    a la vez, como máximo `max_attempts` pasan a validarse en cada ventana.
    Devuelve el número de intento dentro de la ventana.
    """
    row = fetch_one(
        """
        INSERT INTO public.login_attempts AS a (key, attempts, window_start)
        VALUES (%(key)s, 1, now())
        ON CONFLICT (key) DO UPDATE SET
            attempts = CASE
                WHEN a.window_start <= now() - make_interval(secs => %(window)s) THEN 1
                ELSE a.attempts + 1
            END,
            window_start = CASE
                WHEN a.window_start <= now() - make_interval(secs => %(window)s)
                    THEN now()
                ELSE a.window_start
            END
        RETURNING attempts, window_start
        """,
        {"key": key, "window": window_seconds},
    )
    if row["attempts"] > max_attempts:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=RATE_LIMIT_MESSAGE,
            headers={
                "Retry-After": str(
                    _retry_after_seconds(row["window_start"], window_seconds)
                )
            },
        )
    return row["attempts"]


def release_attempt(key: str) -> None:
    """Devuelve un intento ya contado que no era un intento de adivinar.

    Ejemplo: el login con la clave correcta al que le falta el segundo factor.
    """
    execute(
        "UPDATE public.login_attempts SET attempts = GREATEST(attempts - 1, 0)"
        " WHERE key = %s",
        (key,),
    )


def clear_attempts(*keys: str) -> None:
    """Borra los contadores tras una operación exitosa."""
    if keys:
        execute("DELETE FROM public.login_attempts WHERE key = ANY(%s)", (list(keys),))
