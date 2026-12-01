"""Acceso real a PostgreSQL 17 mediante un pool de psycopg 3.

El esquema de referencia es el desplegado (ver `apps/api/tests/schema_pg_real.sql`):
identidad en `public.users`/`public.profiles`/`public.auth_sessions` y geometrías
GeoJSON en columnas `jsonb` (`public.lakes.geom`, `public.stations.point`).

Uso desde los dominios (siempre con parámetros, nunca interpolando strings):

    from apps.api.app.core.database import Jsonb, execute, fetch_all, fetch_one

    lake = fetch_one("SELECT id, name, geom FROM public.lakes WHERE id = %s", (lake_id,))
    rows = fetch_all("SELECT id FROM public.lakes WHERE status = %(s)s", {"s": "active"})
    execute("UPDATE public.lakes SET status = %s WHERE id = %s", ("inactive", lake_id))

    with get_db_connection() as conn:          # varias sentencias, UNA transacción
        conn.execute("INSERT ...", (..., Jsonb(polygon)))
        conn.execute("INSERT ...", (...))

Tipos: psycopg devuelve `uuid.UUID`, `datetime` con zona horaria y `jsonb` ya
decodificado (dict/list). Para ESCRIBIR jsonb usar `Jsonb(valor)`; no serializar
con `json.dumps` (doble serialización).

Errores:
- `DatabaseUnavailableError` -> PostgreSQL inalcanzable o pool agotado (503).
- `psycopg.errors.IntegrityError` se propaga intacta para que el dominio decida;
  `classify_constraint_violation()` la traduce a 409/422 sin exponer SQL.
"""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool, PoolTimeout

from apps.api.app.core.config import settings

__all__ = [
    "REQUIRED_SCHEMA",
    "ConstraintViolation",
    "DatabaseNotConfiguredError",
    "DatabaseUnavailableError",
    "Jsonb",
    "check_database_connection",
    "classify_constraint_violation",
    "close_db_pool",
    "execute",
    "fetch_all",
    "fetch_one",
    "get_db_connection",
    "get_db_pool",
    "init_db_pool",
    "verify_schema_preconditions",
]

logger = logging.getLogger(__name__)

DEFAULT_POOL_MIN_SIZE = 1
DEFAULT_POOL_MAX_SIZE = 10
DEFAULT_POOL_TIMEOUT_SECONDS = 5.0
DEFAULT_CONNECT_TIMEOUT_SECONDS = 3

QueryParams = Sequence[Any] | Mapping[str, Any] | None

_pool: ConnectionPool | None = None
_pool_lock = threading.Lock()


class DatabaseNotConfiguredError(RuntimeError):
    """`DATABASE_URL` no está definida en el entorno."""


class DatabaseUnavailableError(RuntimeError):
    """PostgreSQL no responde o el pool no entregó conexión a tiempo (503)."""


# --- Pool --------------------------------------------------------------------------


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
            # Verifica cada conexión al entregarla: tras una caída de PostgreSQL
            # el pool descarta las conexiones rotas en vez de devolver un 500.
            check=ConnectionPool.check_connection,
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
    """Una conexión del pool dentro de UNA transacción: COMMIT al salir, ROLLBACK si falla.

    Las fallas de conectividad se convierten en `DatabaseUnavailableError`; las
    violaciones de restricciones (`IntegrityError`) se propagan sin cambios.
    """
    try:
        with get_db_pool().connection() as connection, connection.transaction():
            yield connection
    except PoolTimeout as exc:
        raise DatabaseUnavailableError("PostgreSQL no respondió a tiempo.") from exc
    except psycopg.OperationalError as exc:
        raise DatabaseUnavailableError(
            "No fue posible comunicarse con PostgreSQL."
        ) from exc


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


# --- Errores de restricciones (SQLSTATE clase 23) ----------------------------------


@dataclass(frozen=True, slots=True)
class ConstraintViolation:
    """Traducción segura de una violación de restricción a un error HTTP."""

    sqlstate: str
    kind: str
    constraint: str | None
    http_status: int
    code: str
    message: str


_CONSTRAINT_ERRORS: dict[str, tuple[str, int, str, str]] = {
    "23505": ("unique", 409, "CONFLICT", "El recurso ya existe."),
    "23503": (
        "foreign_key",
        422,
        "INVALID_REFERENCE",
        "El recurso referenciado no existe o está en uso.",
    ),
    "23502": ("not_null", 422, "MISSING_VALUE", "Falta un valor obligatorio."),
    "23514": ("check", 422, "CONSTRAINT_VIOLATION", "Un valor no cumple las reglas."),
}


def classify_constraint_violation(exc: BaseException) -> ConstraintViolation | None:
    """Devuelve la clasificación de 23505/23503/23502/23514, o `None` si no aplica.

    Los dominios deben capturar primero las restricciones que conocen (p. ej.
    `users_email_key` -> 409 "correo ya registrado") y usar esto como respaldo.
    """
    if not isinstance(exc, psycopg.Error):
        return None
    sqlstate = exc.sqlstate or ""
    mapping = _CONSTRAINT_ERRORS.get(sqlstate)
    if mapping is None:
        return None
    kind, http_status, code, message = mapping
    constraint = exc.diag.constraint_name if exc.diag else None
    return ConstraintViolation(sqlstate, kind, constraint, http_status, code, message)


# --- Salud y precondiciones de esquema ---------------------------------------------


def check_database_connection() -> dict[str, str]:
    """Ejecuta `SELECT 1` real contra PostgreSQL sin exponer credenciales."""
    try:
        row = fetch_one("SELECT 1 AS ok")
    except DatabaseNotConfiguredError:
        return {"status": "error", "detail": "DATABASE_URL no está configurada."}
    except DatabaseUnavailableError as exc:
        return {"status": "error", "detail": str(exc)}
    except psycopg.Error as exc:
        logger.warning(
            "Fallo de salud PostgreSQL | exception_type=%s", type(exc).__name__
        )
        return {"status": "error", "detail": "No fue posible consultar PostgreSQL."}

    if not row or row.get("ok") != 1:
        return {"status": "error", "detail": "Respuesta inesperada de PostgreSQL."}
    return {"status": "ok", "engine": "postgresql"}


# Tablas y columnas críticas del esquema desplegado de las que depende el núcleo
# y Tanda 1. Se verifica SOLO lectura de catálogo; nunca se ejecuta DDL.
REQUIRED_SCHEMA: dict[str, tuple[str, ...]] = {
    "public.users": ("id", "email", "password_hash", "role", "status", "created_at"),
    "public.profiles": ("id", "name", "status", "email"),
    "public.auth_sessions": (
        "id",
        "user_id",
        "refresh_hash",
        "expires_at",
        "last_activity_at",
        "mfa_verified",
    ),
    "public.organizations": ("id", "name", "identifier", "status"),
    "public.memberships": ("id", "user_id", "organization_id", "role", "status"),
    "public.lakes": (
        "id",
        "name",
        "region",
        "geom",
        "status",
        "is_active",
        "organization_id",
    ),
    "public.stations": ("id", "lake_id", "code", "name", "point", "status"),
    "public.samples": ("id", "station_id", "collected_at", "value", "metadata"),
    "public.audit_events": (
        "actor",
        "action",
        "resource_type",
        "resource_id",
        "event_date",
        "organization_id",
        "metadata",
    ),
    "public.audit_logs": (
        "actor_id",
        "action",
        "resource_type",
        "resource_id",
        "details",
    ),
    "satellite.scenes": (
        "id",
        "lake_id",
        "scene_identifier",
        "acquisition_date",
        "capture_date",
    ),
    "satellite.spectral_observations": ("id", "scene_id", "sample_id", "index_value"),
    "scientific.backprop_estimates": (
        "id",
        "model_id",
        "lake_id",
        "station_id",
        "payload",
    ),
}
REQUIRED_COLUMN_TYPES: dict[str, str] = {
    "public.lakes.geom": "jsonb",
    "public.stations.point": "jsonb",
    "public.samples.metadata": "jsonb",
    "public.auth_sessions.refresh_hash": "text",
}
REQUIRED_GENERATED_COLUMNS: tuple[str, ...] = (
    "public.lakes.is_active",
    "satellite.scenes.capture_date",
)


def verify_schema_preconditions() -> dict[str, Any]:
    """Diagnóstico NO destructivo: compara el catálogo con `REQUIRED_SCHEMA`.

    Devuelve `{"status": "ok"|"incompatible", "missing_tables": [...],
    "missing_columns": [...], "type_mismatches": [...], "not_generated": [...]}`.
    Pensado para CI y despliegue (no para cada request). Lanza
    `DatabaseUnavailableError` si PostgreSQL no responde.
    """
    tables = list(REQUIRED_SCHEMA)
    existing = fetch_all(
        "SELECT t AS name FROM unnest(%s::text[]) AS t WHERE to_regclass(t) IS NOT NULL",
        (tables,),
    )
    present_tables = {row["name"] for row in existing}
    columns = fetch_all(
        """
        SELECT table_schema || '.' || table_name AS table_name,
               column_name, data_type, is_generated
        FROM information_schema.columns
        WHERE table_schema || '.' || table_name = ANY(%s::text[])
        """,
        (tables,),
    )
    by_column = {f"{row['table_name']}.{row['column_name']}": row for row in columns}

    missing_tables = [table for table in tables if table not in present_tables]
    missing_columns = [
        f"{table}.{column}"
        for table in tables
        if table in present_tables
        for column in REQUIRED_SCHEMA[table]
        if f"{table}.{column}" not in by_column
    ]
    type_mismatches = [
        f"{name} (esperado {expected}, encontrado {by_column[name]['data_type']})"
        for name, expected in REQUIRED_COLUMN_TYPES.items()
        if name in by_column and by_column[name]["data_type"] != expected
    ]
    not_generated = [
        name
        for name in REQUIRED_GENERATED_COLUMNS
        if name in by_column and by_column[name]["is_generated"] != "ALWAYS"
    ]
    compatible = not (
        missing_tables or missing_columns or type_mismatches or not_generated
    )
    return {
        "status": "ok" if compatible else "incompatible",
        "missing_tables": missing_tables,
        "missing_columns": missing_columns,
        "type_mismatches": type_mismatches,
        "not_generated": not_generated,
    }


# --- Compatibilidad temporal de arranque (Tanda 1) ---------------------------------
# Los dominios aún no migrados importan `supabase` y responden 503 cuando es `None`
# (`if supabase is None: raise HTTPException(503)`). Al migrar cada dominio a los
# helpers de arriba, eliminar su import de `supabase`; al terminar, borrar esto.
supabase = None

# `gateway/health_gateway.py` aún importa este nombre; ahora consulta PostgreSQL real.
check_supabase_connection = check_database_connection


def _main() -> int:
    """CLI de despliegue/CI: `python -m apps.api.app.core.database` (usa DATABASE_URL)."""
    try:
        result = verify_schema_preconditions()
    except (DatabaseNotConfiguredError, DatabaseUnavailableError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    finally:
        close_db_pool()
    for key, values in result.items():
        if key != "status" and values:
            print(f"{key}: {', '.join(values)}", file=sys.stderr)
    print(f"Precondiciones de esquema: {result['status']}")
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(_main())
