"""Acceso real a PostgreSQL + PostGIS propio mediante un pool de psycopg 3.

Uso desde los dominios (siempre con parámetros, nunca interpolando strings):

    from apps.api.app.core.database import fetch_all, fetch_one, execute

    lake = fetch_one("SELECT id, name FROM public.lakes WHERE id = %s", (lake_id,))
    rows = fetch_all("SELECT id FROM public.lakes WHERE status = %(s)s", {"s": "active"})
    execute("UPDATE public.lakes SET status = %s WHERE id = %s", ("disabled", lake_id))

Cada helper toma una conexión del pool y hace COMMIT al terminar (o ROLLBACK si
falla). Para varias sentencias en una misma transacción usar `get_db_connection()`.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolTimeout

from apps.api.app.core.config import settings

logger = logging.getLogger(__name__)

DEFAULT_POOL_MIN_SIZE = 1
DEFAULT_POOL_MAX_SIZE = 10
DEFAULT_POOL_TIMEOUT_SECONDS = 5.0
DEFAULT_CONNECT_TIMEOUT_SECONDS = 3

QueryParams = Sequence[Any] | Mapping[str, Any] | None

_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()


class DatabaseNotConfiguredError(RuntimeError):
    """Se lanza cuando `DATABASE_URL` no está definida en el entorno."""


def _configured_conninfo() -> str | None:
    if settings.database_url is None:
        return None
    value = settings.database_url.get_secret_value().strip()
    return value or None


def init_db_pool(
    conninfo: str | None = None,
    *,
    timeout: float = DEFAULT_POOL_TIMEOUT_SECONDS,
    min_size: int = DEFAULT_POOL_MIN_SIZE,
    max_size: int = DEFAULT_POOL_MAX_SIZE,
) -> ConnectionPool:
    """Crea (o reemplaza) el pool global. No bloquea si PostgreSQL no responde."""
    global _pool
    resolved = conninfo or _configured_conninfo()
    if resolved is None:
        raise DatabaseNotConfiguredError("DATABASE_URL no está configurada.")

    with _pool_lock:
        if _pool is not None:
            _pool.close()
        pool = ConnectionPool(
            conninfo=resolved,
            min_size=min_size,
            max_size=max_size,
            timeout=timeout,
            open=False,
            kwargs={
                "row_factory": dict_row,
                "connect_timeout": DEFAULT_CONNECT_TIMEOUT_SECONDS,
                "application_name": "aquabloom-api",
            },
            name="aquabloom-api",
        )
        pool.open(wait=False)
        _pool = pool
    return pool


def get_db_pool() -> ConnectionPool:
    """Devuelve el pool global; lo crea de forma perezosa desde `DATABASE_URL`."""
    if _pool is not None:
        return _pool
    return init_db_pool()


def close_db_pool() -> None:
    """Cierra el pool global (lifespan de FastAPI y teardown de pruebas)."""
    global _pool
    with _pool_lock:
        if _pool is not None:
            _pool.close()
            _pool = None


@contextmanager
def get_db_connection() -> Iterator[psycopg.Connection]:
    """Conexión del pool en una transacción: COMMIT al salir, ROLLBACK si falla."""
    with get_db_pool().connection() as connection:
        yield connection


def fetch_one(query: str, params: QueryParams = None) -> dict[str, Any] | None:
    """Ejecuta una consulta parametrizada y devuelve la primera fila (o `None`)."""
    with get_db_connection() as connection:
        return connection.execute(query, params).fetchone()


def fetch_all(query: str, params: QueryParams = None) -> list[dict[str, Any]]:
    """Ejecuta una consulta parametrizada y devuelve todas las filas."""
    with get_db_connection() as connection:
        return connection.execute(query, params).fetchall()


def execute(query: str, params: QueryParams = None) -> int:
    """Ejecuta INSERT/UPDATE/DELETE parametrizado y devuelve las filas afectadas.

    Para recuperar filas con `RETURNING` usar `fetch_one` o `fetch_all`.
    """
    with get_db_connection() as connection:
        return connection.execute(query, params).rowcount


def check_database_connection() -> dict[str, str]:
    """Ejecuta `SELECT 1` real contra PostgreSQL sin exponer credenciales."""
    try:
        row = fetch_one("SELECT 1 AS ok")
    except DatabaseNotConfiguredError:
        return {"status": "error", "detail": "DATABASE_URL no está configurada."}
    except PoolTimeout:
        return {"status": "error", "detail": "PostgreSQL no respondió a tiempo."}
    except psycopg.Error as exc:
        logger.warning(
            "Fallo de salud PostgreSQL | exception_type=%s", type(exc).__name__
        )
        return {"status": "error", "detail": "No fue posible consultar PostgreSQL."}

    if not row or row.get("ok") != 1:
        return {"status": "error", "detail": "Respuesta inesperada de PostgreSQL."}
    return {"status": "ok", "engine": "postgresql"}


# --- Compatibilidad temporal de arranque (Tanda 1) ---------------------------------
# Los dominios aún no migrados importan `supabase` y responden 503 cuando es `None`
# (`if supabase is None: raise HTTPException(503)`). Al migrar cada dominio a los
# helpers de arriba, eliminar su import de `supabase`; al terminar, borrar esto.
supabase = None

# `gateway/health_gateway.py` aún importa este nombre; ahora consulta PostgreSQL real.
check_supabase_connection = check_database_connection
