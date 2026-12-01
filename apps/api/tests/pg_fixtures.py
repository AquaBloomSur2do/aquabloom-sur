"""Fixtures reutilizables para pruebas contra PostgreSQL + PostGIS REAL.

Sin FakeSupabase, sin FakeDatabase, sin MagicMock de BD y sin dependency_overrides:
las pruebas usan el mismo pool (`apps.api.app.core.database`) que la API en vivo.

Uso en un archivo de pruebas de Tanda 1:

    from apps.api.tests.pg_fixtures import *  # noqa: F403  (registra las fixtures)

    def test_algo(api_client, pg_cleanup, create_pg_user):
        user = create_pg_user(role="administrador")
        response = api_client.get("/api/v1/...", headers=user["headers"])

Requisitos: `TEST_DATABASE_URL` apuntando a un PostgreSQL 17 + PostGIS 3.5 con
`database/staging/bootstrap_isolated_supabase.sql` y las migraciones 000-041 ya
aplicadas. Si la variable no existe las pruebas se marcan SKIPPED (nunca pasan en
falso); si la base existe pero no está migrada, fallan con un mensaje claro.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database
from apps.api.app.core.auth import create_access_token, hash_password

REPO_ROOT = Path(__file__).resolve().parents[3]
MIGRATIONS_DIR = REPO_ROOT / "database" / "migrations"
BOOTSTRAP_PATH = REPO_ROOT / "database" / "staging" / "bootstrap_isolated_supabase.sql"
MIGRATION_FILENAME_RE = re.compile(r"^(\d+)_([A-Za-z0-9_.-]+)\.sql$")
TEST_EMAIL_DOMAIN = "pytest.aquabloom.test"

# Relaciones mínimas que la base de pruebas debe tener (bootstrap + 000-041).
REQUIRED_RELATIONS: tuple[str, ...] = (
    "auth.users",
    "auth.refresh_sessions",
    "public.profiles",
    "public.organizations",
    "public.memberships",
    "public.lakes",
    "public.stations",
    "public.samples",
    "public.audit_events",
    "satellite.scenes",
)
REQUIRED_AUTH_USER_COLUMNS: tuple[str, ...] = (
    "password_hash",
    "full_name",
    "is_active",
    "last_login_at",
)


def ordered_migration_files(migrations_dir: Path = MIGRATIONS_DIR) -> list[Path]:
    """Mismo orden que `scripts/run_staging_migrations.py`: (prefijo, nombre)."""
    files: list[tuple[int, str, Path]] = []
    for path in migrations_dir.glob("*.sql"):
        match = MIGRATION_FILENAME_RE.match(path.name)
        if match is None:
            raise ValueError(f"Nombre de migración inválido: {path.name}")
        files.append((int(match.group(1)), path.name, path))
    return [path for _, _, path in sorted(files)]


def apply_sql_file(connection: psycopg.Connection, path: Path) -> None:
    """Ejecuta un archivo SQL completo (sin parámetros) en una conexión autocommit."""
    connection.execute(path.read_text(encoding="utf-8"))


def missing_schema_objects(conninfo: str) -> list[str]:
    """Lista relaciones o columnas requeridas que faltan en la base indicada."""
    missing: list[str] = []
    with psycopg.connect(conninfo, connect_timeout=5) as connection:
        for relation in REQUIRED_RELATIONS:
            row = connection.execute(
                "SELECT to_regclass(%s) IS NOT NULL", (relation,)
            ).fetchone()
            if not row[0]:
                missing.append(relation)
        columns = {
            row[0]
            for row in connection.execute(
                """
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'auth' AND table_name = 'users'
                """
            ).fetchall()
        }
        missing.extend(
            f"auth.users.{column}"
            for column in REQUIRED_AUTH_USER_COLUMNS
            if column not in columns
        )
    return missing


@pytest.fixture(scope="session")
def pg_conninfo() -> str:
    """URL de la base real de pruebas; verifica conexión y migraciones aplicadas."""
    conninfo = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not conninfo:
        pytest.skip(
            "TEST_DATABASE_URL no definida: estas pruebas requieren PostgreSQL real."
        )
    try:
        missing = missing_schema_objects(conninfo)
    except psycopg.OperationalError as exc:
        pytest.fail(
            "No se pudo conectar a TEST_DATABASE_URL "
            f"({type(exc).__name__}). ¿Está levantado el contenedor PostGIS?"
        )
    if missing:
        pytest.fail(
            "La base de pruebas no tiene las migraciones 000-041 aplicadas. "
            f"Faltan: {', '.join(missing)}"
        )
    return conninfo


@pytest.fixture(scope="session")
def pg_pool(pg_conninfo: str) -> Iterator[None]:
    """Apunta el pool global de la API a la base real de pruebas."""
    database.init_db_pool(pg_conninfo)
    yield
    database.close_db_pool()


@pytest.fixture
def restore_pg_pool(pg_conninfo: str, pg_pool: None) -> Iterator[None]:
    """Para pruebas que reemplazan el pool (p. ej. BD inalcanzable): lo restaura."""
    yield
    database.init_db_pool(pg_conninfo)


@pytest.fixture
def api_client(pg_pool: None) -> TestClient:
    """TestClient de la app real, sin overrides, usando el pool de la BD de pruebas."""
    from apps.api.app.main import app

    assert app.dependency_overrides == {}, "Las pruebas reales no usan overrides."
    return TestClient(app)


@dataclass
class PgCleanup:
    """Registra filas creadas por la prueba y las borra al terminar (orden seguro)."""

    user_ids: list[str] = field(default_factory=list)
    organization_ids: list[str] = field(default_factory=list)
    sample_ids: list[str] = field(default_factory=list)

    def purge(self) -> None:
        if self.sample_ids:
            database.execute(
                "DELETE FROM public.samples WHERE id = ANY(%s::uuid[])",
                (self.sample_ids,),
            )
        if self.organization_ids:
            database.execute(
                "DELETE FROM public.organizations WHERE id = ANY(%s::uuid[])",
                (self.organization_ids,),
            )
        if self.user_ids:
            # ON DELETE CASCADE elimina profiles, memberships y refresh_sessions.
            database.execute(
                "DELETE FROM auth.users WHERE id = ANY(%s::uuid[])",
                (self.user_ids,),
            )


@pytest.fixture
def pg_cleanup(pg_pool: None) -> Iterator[PgCleanup]:
    tracker = PgCleanup()
    yield tracker
    tracker.purge()


@pytest.fixture
def create_pg_user(pg_cleanup: PgCleanup) -> Callable[..., dict[str, Any]]:
    """Crea un usuario real en `auth.users` (perfil por trigger) y su access token."""

    def factory(
        *,
        password: str = "contrasena-de-prueba-segura",
        full_name: str = "Usuario Pytest",
        role: str = "investigador",
        is_active: bool = True,
    ) -> dict[str, Any]:
        email = f"pytest+{uuid4().hex}@{TEST_EMAIL_DOMAIN}"
        user = database.fetch_one(
            """
            INSERT INTO auth.users (email, password_hash, full_name, is_active)
            VALUES (%s, %s, %s, %s)
            RETURNING id, email, full_name, is_active
            """,
            (email, hash_password(password), full_name, is_active),
        )
        pg_cleanup.user_ids.append(str(user["id"]))
        token = create_access_token(user["id"], email, role)
        return {
            **user,
            "password": password,
            "role": role,
            "token": token,
            "headers": {"Authorization": f"Bearer {token}"},
        }

    return factory


@pytest.fixture
def create_pg_organization(pg_cleanup: PgCleanup) -> Callable[..., dict[str, Any]]:
    """Crea una organización real; las membresías se borran en cascada."""

    def factory(*, name: str | None = None, status: str = "active") -> dict[str, Any]:
        suffix = uuid4().hex[:12]
        organization = database.fetch_one(
            """
            INSERT INTO public.organizations (name, identifier, status)
            VALUES (%s, %s, %s)
            RETURNING id, name, identifier, status
            """,
            (name or f"Org Pytest {suffix}", f"pytest-{suffix}", status),
        )
        pg_cleanup.organization_ids.append(str(organization["id"]))
        return organization

    return factory
