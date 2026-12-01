"""SQL de MFA sobre tablas existentes del esquema desplegado (sin migraciones).

- `public.user_mfa (user_id PK, encrypted_secret, enabled, last_counter, created_at)`
- `public.mfa_recovery_codes (user_id, code_hash)`, PK `(user_id, code_hash)`

Todas las funciones reciben la conexión de la transacción del servicio.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

# Vigencia de una vinculación pendiente (`expires_in` del contrato).
PENDING_ENROLLMENT_SECONDS = 600


def lock_user_mfa(
    connection: psycopg.Connection, user_id: UUID | str
) -> dict[str, Any] | None:
    """Fila MFA del usuario bloqueada hasta el fin de la transacción."""
    return connection.execute(
        """
        SELECT user_id, encrypted_secret, enabled, last_counter,
               created_at > now() - make_interval(secs => %s) AS is_fresh
        FROM public.user_mfa
        WHERE user_id = %s
        FOR UPDATE
        """,
        (PENDING_ENROLLMENT_SECONDS, str(user_id)),
    ).fetchone()


def save_pending_enrollment(
    connection: psycopg.Connection, user_id: UUID | str, encrypted_secret: str
) -> bool:
    """Crea o reemplaza una vinculación pendiente. `False` si el MFA ya está activo."""
    row = connection.execute(
        """
        INSERT INTO public.user_mfa AS m
            (user_id, encrypted_secret, enabled, last_counter, created_at)
        VALUES (%s, %s, false, -1, now())
        ON CONFLICT (user_id) DO UPDATE SET
            encrypted_secret = EXCLUDED.encrypted_secret,
            last_counter = -1,
            created_at = now()
        WHERE NOT m.enabled
        RETURNING user_id
        """,
        (str(user_id), encrypted_secret),
    ).fetchone()
    return row is not None


def enable_mfa(
    connection: psycopg.Connection, user_id: UUID | str, counter: int
) -> bool:
    """Activa el MFA pendiente y registra el paso TOTP ya usado."""
    row = connection.execute(
        """
        UPDATE public.user_mfa
        SET enabled = true, last_counter = %s
        WHERE user_id = %s AND NOT enabled AND last_counter < %s
        RETURNING user_id
        """,
        (counter, str(user_id), counter),
    ).fetchone()
    return row is not None


def advance_last_counter(
    connection: psycopg.Connection, user_id: UUID | str, counter: int
) -> bool:
    """Marca un paso TOTP como usado. `False` si ya se usó ese paso o uno posterior."""
    row = connection.execute(
        """
        UPDATE public.user_mfa
        SET last_counter = %s
        WHERE user_id = %s AND enabled AND last_counter < %s
        RETURNING user_id
        """,
        (counter, str(user_id), counter),
    ).fetchone()
    return row is not None


def replace_recovery_codes(
    connection: psycopg.Connection, user_id: UUID | str, code_hashes: list[str]
) -> None:
    """Reemplaza los códigos de recuperación (solo se guarda el hash)."""
    connection.execute(
        "DELETE FROM public.mfa_recovery_codes WHERE user_id = %s", (str(user_id),)
    )
    with connection.cursor() as cursor:
        cursor.executemany(
            "INSERT INTO public.mfa_recovery_codes (user_id, code_hash) VALUES (%s, %s)",
            [(str(user_id), code_hash) for code_hash in code_hashes],
        )


def consume_recovery_code(
    connection: psycopg.Connection, user_id: UUID | str, code_hash: str
) -> bool:
    """Borra el código si existe: cada código sirve una sola vez."""
    row = connection.execute(
        """
        DELETE FROM public.mfa_recovery_codes
        WHERE user_id = %s AND code_hash = %s
        RETURNING user_id
        """,
        (str(user_id), code_hash),
    ).fetchone()
    return row is not None

