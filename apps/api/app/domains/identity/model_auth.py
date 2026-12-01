"""Consultas SQL de autenticación sobre el esquema desplegado (`public.users`).

Solo lectura: las escrituras de usuarios y sesiones usan los helpers de
`apps.api.app.core.auth` (`create_user_with_profile`, `create_auth_session`,
`rotate_refresh_session`, `revoke_auth_session`).
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.core.database import fetch_one


def get_login_candidate(
    connection: psycopg.Connection, email: str
) -> dict[str, Any] | None:
    """Usuario por correo normalizado con su hash y si tiene MFA habilitada."""
    return connection.execute(
        """
        SELECT u.id, u.email, u.password_hash, u.role, u.status,
               EXISTS (
                   SELECT 1 FROM public.user_mfa AS m
                   WHERE m.user_id = u.id AND m.enabled
               ) AS mfa_enabled
        FROM public.users AS u
        WHERE u.email = %s
        """,
        (email,),
    ).fetchone()


def get_session_owner(user_id: UUID | str) -> dict[str, Any] | None:
    """Datos públicos del dueño de una sesión, para armar la respuesta de refresh."""
    return fetch_one(
        "SELECT id, email, role, status FROM public.users WHERE id = %s",
        (str(user_id),),
    )
