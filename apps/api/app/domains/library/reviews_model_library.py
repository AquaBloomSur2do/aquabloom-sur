"""SQL de revisión y publicación de biblioteca (`library.reviews`, `library.versions`,
`library.resources`).

Los bloqueos (`FOR UPDATE`) los toma el servicio con `versions_model_library` en el mismo
orden que A2 (recurso y luego versión); aquí solo se bloquea la fila de la revisión.
Nunca lee `library.files.content`.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg

REVIEW_COLUMNS = """
    id, version_id, version_revision, requested_by, requested_at, status,
    decided_by, decided_at, reason
"""


def version_has_file(connection: psycopg.Connection, version_id: UUID) -> bool:
    row = connection.execute(
        "SELECT EXISTS (SELECT 1 FROM library.files WHERE version_id = %s) AS has_file",
        (str(version_id),),
    ).fetchone()
    return bool(row and row["has_file"])


def insert_review(
    connection: psycopg.Connection,
    *,
    review_id: UUID,
    version_id: UUID,
    version_revision: int,
    requested_by: UUID,
) -> dict[str, Any]:
    """Revisión `pending` de la revisión vigente de la versión."""
    return connection.execute(
        f"""
        INSERT INTO library.reviews (id, version_id, version_revision, requested_by)
        VALUES (%s, %s, %s, %s)
        RETURNING {REVIEW_COLUMNS}
        """,
        (str(review_id), str(version_id), version_revision, str(requested_by)),
    ).fetchone()


def list_reviews(
    connection: psycopg.Connection, version_id: UUID
) -> list[dict[str, Any]]:
    """Revisiones de la versión, de la más reciente a la más antigua."""
    return connection.execute(
        f"""
        SELECT {REVIEW_COLUMNS}
        FROM library.reviews
        WHERE version_id = %s
        ORDER BY requested_at DESC, id DESC
        """,
        (str(version_id),),
    ).fetchall()


def get_review_target(
    connection: psycopg.Connection, review_id: UUID
) -> dict[str, Any] | None:
    """Versión y recurso de una revisión (sin bloquear), para bloquearlos en orden."""
    return connection.execute(
        """
        SELECT rv.version_id, v.resource_id
        FROM library.reviews AS rv
        JOIN library.versions AS v ON v.id = rv.version_id
        WHERE rv.id = %s
        """,
        (str(review_id),),
    ).fetchone()


def lock_review(
    connection: psycopg.Connection, review_id: UUID
) -> dict[str, Any] | None:
    return connection.execute(
        f"SELECT {REVIEW_COLUMNS} FROM library.reviews WHERE id = %s FOR UPDATE",
        (str(review_id),),
    ).fetchone()


def lock_pending_review(
    connection: psycopg.Connection, version_id: UUID
) -> dict[str, Any] | None:
    """La revisión `pending` de la versión (hay a lo más una, índice único parcial)."""
    return connection.execute(
        f"""
        SELECT {REVIEW_COLUMNS}
        FROM library.reviews
        WHERE version_id = %s AND status = 'pending'
        FOR UPDATE
        """,
        (str(version_id),),
    ).fetchone()


def get_latest_review(
    connection: psycopg.Connection, version_id: UUID
) -> dict[str, Any] | None:
    """Última revisión solicitada de la versión."""
    return connection.execute(
        f"""
        SELECT {REVIEW_COLUMNS}
        FROM library.reviews
        WHERE version_id = %s
        ORDER BY requested_at DESC, id DESC
        LIMIT 1
        """,
        (str(version_id),),
    ).fetchone()


def close_review(
    connection: psycopg.Connection,
    *,
    review_id: UUID,
    status: str,
    decided_by: UUID | None,
    reason: str | None,
) -> dict[str, Any] | None:
    """Cierra una revisión `pending` (`approved`, `rejected` o `withdrawn`).

    Una decisión guarda revisor, fecha y motivo; un retiro no es una decisión y deja
    esos campos en `null` (el evento queda en `library.audit`).
    """
    return connection.execute(
        f"""
        UPDATE library.reviews
        SET status = %(status)s,
            decided_by = %(decided_by)s,
            decided_at = CASE WHEN %(decided_by)s::uuid IS NULL THEN NULL ELSE now() END,
            reason = %(reason)s
        WHERE id = %(review_id)s AND status = 'pending'
        RETURNING {REVIEW_COLUMNS}
        """,
        {
            "status": status,
            "decided_by": str(decided_by) if decided_by is not None else None,
            "reason": reason,
            "review_id": str(review_id),
        },
    ).fetchone()


def set_version_status(
    connection: psycopg.Connection,
    *,
    version_id: UUID,
    from_status: str,
    to_status: str,
    bump_revision: bool = False,
) -> int:
    """Cambia el estado solo si sigue en `from_status`; devuelve las filas afectadas."""
    increment = 1 if bump_revision else 0
    cursor = connection.execute(
        """
        UPDATE library.versions
        SET status = %s, revision = revision + %s
        WHERE id = %s AND status = %s
        """,
        (to_status, increment, str(version_id), from_status),
    )
    return cursor.rowcount


def publish_version(
    connection: psycopg.Connection, *, version_id: UUID, published_by: UUID
) -> int:
    """`approved` → `published` con autor y fecha de publicación."""
    cursor = connection.execute(
        """
        UPDATE library.versions
        SET status = 'published', published_by = %s, published_at = now()
        WHERE id = %s AND status = 'approved'
        """,
        (str(published_by), str(version_id)),
    )
    return cursor.rowcount


def set_published_version(
    connection: psycopg.Connection, *, resource_id: UUID, version_id: UUID
) -> None:
    connection.execute(
        "UPDATE library.resources SET published_version_id = %s WHERE id = %s",
        (str(version_id), str(resource_id)),
    )
