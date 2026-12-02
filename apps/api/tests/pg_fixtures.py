"""Fixtures reutilizables para pruebas contra PostgreSQL 17.12 REAL (esquema desplegado).

Sin FakeSupabase, sin FakeDatabase, sin MagicMock de BD y sin dependency_overrides:
las pruebas usan el mismo pool (`apps.api.app.core.database`) que la API en vivo.

Registro en un archivo de pruebas de Tanda 1:

    pytest_plugins = ("apps.api.tests.pg_fixtures",)

    def test_algo(api_client, create_pg_user, create_pg_organization, create_pg_lake):
        user = create_pg_user(role="investigador")
        org = create_pg_organization(members=[(user, "supervisor")])
        lake = create_pg_lake(organization_id=org["id"])
        response = api_client.get("/api/v1/...", headers=user["headers"])

Requisitos: `TEST_DATABASE_URL` apuntando a una base DESECHABLE con
`apps/api/tests/schema_pg_real.sql` aplicado. Con `REQUIRE_PG_INTEGRATION=1` (CI)
la ausencia de `TEST_DATABASE_URL` FALLA; sin esa variable, se marca SKIPPED (nunca
pasa en verde). Todos los datos son sintéticos y se borran al terminar, en orden de
claves foráneas, solo por id (sin TRUNCATE ni CASCADE masivo).
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database
from apps.api.app.core.auth import (
    create_access_token,
    create_auth_session,
    hash_password,
)
from apps.api.app.core.database import Jsonb
from apps.api.app.core.security_guards import login_rate_limit_key, mfa_rate_limit_key
from apps.api.app.domains.library.access_service_library import (
    library_write_rate_limit_key,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
SCHEMA_PATH = Path(__file__).resolve().parent / "schema_pg_real.sql"
TEST_EMAIL_DOMAIN = "pytest.aquabloom.test"
TRUE_VALUES = {"1", "true", "yes"}

# Geometrías SINTÉTICAS (no representan límites reales).
SYNTHETIC_POLYGON: dict[str, Any] = {
    "type": "Polygon",
    "coordinates": [[[-72.1, -39.2], [-72.0, -39.2], [-72.0, -39.3], [-72.1, -39.2]]],
}
SYNTHETIC_POINT: dict[str, Any] = {"type": "Point", "coordinates": [-72.05, -39.25]}


def integration_required() -> bool:
    return os.environ.get("REQUIRE_PG_INTEGRATION", "").strip().lower() in TRUE_VALUES


def apply_schema(conninfo: str, schema_path: Path = SCHEMA_PATH) -> None:
    """Aplica el DDL completo en una base vacía (conexión autocommit propia)."""
    with psycopg.connect(conninfo, autocommit=True) as connection:
        connection.execute(schema_path.read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def pg_conninfo() -> str:
    """URL de la base real de pruebas, verificada con `verify_schema_preconditions()`."""
    conninfo = os.environ.get("TEST_DATABASE_URL", "").strip()
    if not conninfo:
        message = (
            "TEST_DATABASE_URL no definida: estas pruebas requieren PostgreSQL real."
        )
        if integration_required():
            pytest.fail(f"REQUIRE_PG_INTEGRATION=1 y {message}")
        pytest.skip(message)
    try:
        database.init_db_pool(conninfo)
        result = database.verify_schema_preconditions()
    except database.DatabaseUnavailableError as exc:
        pytest.fail(f"No se pudo conectar a TEST_DATABASE_URL: {exc}")
    if result["status"] != "ok":
        pytest.fail(
            "La base de pruebas no coincide con el esquema desplegado "
            f"(aplicar apps/api/tests/schema_pg_real.sql): {result}"
        )
    return conninfo


@pytest.fixture(scope="session")
def pg_pool(pg_conninfo: str) -> Iterator[None]:
    """Pool global de la API apuntando a la base real de pruebas."""
    database.init_db_pool(pg_conninfo)
    yield
    database.close_db_pool()


@pytest.fixture
def restore_pg_pool(pg_conninfo: str, pg_pool: None) -> Iterator[None]:
    """Para pruebas que reemplazan el pool (BD inalcanzable, base temporal)."""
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
    """Ids creados por la prueba; se borran en orden seguro de claves foráneas."""

    model_artifact_ids: list[str] = field(default_factory=list)
    pilot_report_ids: list[str] = field(default_factory=list)
    scientific_job_ids: list[str] = field(default_factory=list)
    sample_ids: list[str] = field(default_factory=list)
    station_ids: list[str] = field(default_factory=list)
    audit_station_ids: list[str] = field(default_factory=list)
    lake_ids: list[str] = field(default_factory=list)
    organization_ids: list[str] = field(default_factory=list)
    user_ids: list[str] = field(default_factory=list)
    # Claves de `public.login_attempts` (límite de intentos de login, MFA y escrituras
    # de biblioteca).
    rate_limit_keys: list[str] = field(default_factory=list)
    # Recursos de `library.*` creados fuera de una organización registrada aquí.
    library_resource_ids: list[str] = field(default_factory=list)

    def track_user(self, user_id: Any, email: str | None = None) -> None:
        """Registra el usuario y sus claves de límite de intentos para borrarlas."""
        self.user_ids.append(str(user_id))
        self.rate_limit_keys.extend(
            [
                mfa_rate_limit_key("enroll", user_id),
                mfa_rate_limit_key("confirm", user_id),
                library_write_rate_limit_key(user_id),
            ]
        )
        if email is not None:
            self.track_login_email(email)

    def track_login_email(self, email: str) -> None:
        """Para logins fallidos con correos que no pertenecen a un usuario creado."""
        self.rate_limit_keys.append(login_rate_limit_key(email))

    def purge_library(self) -> None:
        """Borra `library.*` de las organizaciones y recursos registrados.

        Incluye los recursos creados por la API (`POST /library/resources`) en una
        organización de la prueba, aunque la prueba no haya registrado su id. Todo va en
        UNA transacción: las FK `selected/published_version_id` son DEFERRABLE y se
        comprueban en el COMMIT, cuando recursos y versiones ya no existen.
        """
        if not (self.organization_ids or self.library_resource_ids):
            return
        with database.get_db_connection() as connection:
            resource_ids = [
                row["id"]
                for row in connection.execute(
                    """
                    SELECT id FROM library.resources
                    WHERE organization_id = ANY(%s::uuid[]) OR id = ANY(%s::uuid[])
                    """,
                    (self.organization_ids, self.library_resource_ids),
                ).fetchall()
            ]
            if not resource_ids:
                return
            version_scope = (
                "SELECT id FROM library.versions WHERE resource_id = ANY(%s::uuid[])"
            )
            connection.execute(
                "DELETE FROM library.audit WHERE resource_id = ANY(%s::uuid[])",
                (resource_ids,),
            )
            for table in (
                "library.files",
                "library.reviews",
                "library.resource_reports",
            ):
                connection.execute(
                    f"DELETE FROM {table} WHERE version_id IN ({version_scope})",
                    (resource_ids,),
                )
            connection.execute(
                "DELETE FROM library.versions WHERE resource_id = ANY(%s::uuid[])",
                (resource_ids,),
            )
            connection.execute(
                "DELETE FROM library.resources WHERE id = ANY(%s::uuid[])",
                (resource_ids,),
            )

    def purge(self) -> None:
        self.purge_library()
        if self.rate_limit_keys:
            database.execute(
                "DELETE FROM public.login_attempts WHERE key = ANY(%s)",
                (sorted(set(self.rate_limit_keys)),),
            )
        station_audit_ids = sorted(set(self.station_ids) | set(self.audit_station_ids))
        if station_audit_ids:
            database.execute(
                """
                DELETE FROM public.audit_events
                WHERE resource_type = 'station' AND resource_id = ANY(%s::uuid[])
                """,
                (station_audit_ids,),
            )
        if self.sample_ids:
            # Eventos de alta de muestras in situ (sin FK hacia samples).
            database.execute(
                """
                DELETE FROM public.audit_events
                WHERE resource_type = 'sample' AND resource_id = ANY(%s::uuid[])
                """,
                (self.sample_ids,),
            )
        if self.lake_ids:
            # Eventos de alta, edición y desactivación de lagos (sin FK hacia lakes).
            database.execute(
                """
                DELETE FROM public.audit_events
                WHERE resource_type = 'lake' AND resource_id = ANY(%s::uuid[])
                """,
                (self.lake_ids,),
            )
        if self.scientific_job_ids:
            database.execute(
                """
                DELETE FROM public.audit_events
                WHERE resource_type = 'scientific_job' AND resource_id = ANY(%s::uuid[])
                """,
                (self.scientific_job_ids,),
            )
        with database.get_db_connection() as connection:
            if self.scientific_job_ids:
                connection.execute(
                    "DELETE FROM public.model_artifacts WHERE training_job_id = ANY(%s::uuid[])",
                    (self.scientific_job_ids,),
                )
        steps = (
            ("public.model_artifacts", self.model_artifact_ids),
            ("scientific.pilot_reports", self.pilot_report_ids),
            ("scientific.jobs", self.scientific_job_ids),
            ("public.samples", self.sample_ids),
            ("public.stations", self.station_ids),
            ("public.lakes", self.lake_ids),
            # memberships: ON DELETE CASCADE desde organizations y users.
            ("public.organizations", self.organization_ids),
            # profiles, auth_sessions, user_mfa, mfa_recovery_codes: CASCADE.
            ("public.users", self.user_ids),
        )
        with database.get_db_connection() as connection:
            for table, ids in steps:
                if ids:
                    connection.execute(
                        f"DELETE FROM {table} WHERE id = ANY(%s::uuid[])",
                        (ids,),
                    )


@pytest.fixture
def pg_cleanup(pg_pool: None) -> Iterator[PgCleanup]:
    tracker = PgCleanup()
    yield tracker
    tracker.purge()


@pytest.fixture
def create_pg_user(pg_cleanup: PgCleanup) -> Callable[..., dict[str, Any]]:
    """Inserta `public.users` + `public.profiles` en UNA transacción (datos sintéticos)."""

    def factory(
        *,
        password: str = "contrasena-sintetica-de-prueba",
        full_name: str = "Usuario Pytest",
        role: str = "investigador",
        status: str = "active",
    ) -> dict[str, Any]:
        email = f"pytest+{uuid4().hex}@{TEST_EMAIL_DOMAIN}"
        with database.get_db_connection() as connection:
            user = connection.execute(
                """
                INSERT INTO public.users (email, password_hash, role, status)
                VALUES (%s, %s, %s, %s)
                RETURNING id, email, role, status
                """,
                (email, hash_password(password), role, status),
            ).fetchone()
            connection.execute(
                "INSERT INTO public.profiles (id, name, email) VALUES (%s, %s, %s)",
                (user["id"], full_name, email),
            )
        pg_cleanup.track_user(user["id"], email)
        token = create_access_token(user["id"], email, role)
        return {
            **user,
            "full_name": full_name,
            "password": password,
            "token": token,
            "headers": {"Authorization": f"Bearer {token}"},
        }

    return factory


@pytest.fixture
def create_pg_session() -> Callable[..., dict[str, Any]]:
    """Sesión real en `public.auth_sessions` + access token con `sid`.

    Se borra en cascada junto con el usuario (creado con `create_pg_user`).
    """

    def factory(
        user: dict[str, Any],
        *,
        mfa_verified: bool = False,
        ttl_seconds: int | None = None,
    ) -> dict[str, Any]:
        session, refresh_token = create_auth_session(
            user["id"], mfa_verified=mfa_verified, ttl_seconds=ttl_seconds
        )
        token = create_access_token(
            user["id"], user["email"], user["role"], session["id"]
        )
        return {
            **session,
            "refresh_token": refresh_token,
            "access_token": token,
            "headers": {"Authorization": f"Bearer {token}"},
        }

    return factory


@pytest.fixture
def create_pg_organization(pg_cleanup: PgCleanup) -> Callable[..., dict[str, Any]]:
    """Inserta `public.organizations` (name + identifier) y membresías opcionales.

    `members`: iterable de `(usuario, rol)` o `(usuario, rol, estado_membresía)`.
    """

    def factory(
        *,
        name: str | None = None,
        status: str = "active",
        members: Iterable[tuple[Any, ...]] = (),
    ) -> dict[str, Any]:
        suffix = uuid4().hex[:12]
        with database.get_db_connection() as connection:
            organization = connection.execute(
                """
                INSERT INTO public.organizations (name, identifier, status)
                VALUES (%s, %s, %s)
                RETURNING id, name, identifier, status
                """,
                (name or f"Org Pytest {suffix}", f"pytest-{suffix}", status),
            ).fetchone()
            for member in members:
                user, role, *rest = member
                connection.execute(
                    """
                    INSERT INTO public.memberships (user_id, organization_id, role, status)
                    VALUES (%s, %s, %s, %s)
                    """,
                    (
                        user["id"],
                        organization["id"],
                        role,
                        rest[0] if rest else "active",
                    ),
                )
        pg_cleanup.organization_ids.append(str(organization["id"]))
        return organization

    return factory


@pytest.fixture
def create_pg_lake(pg_cleanup: PgCleanup) -> Callable[..., dict[str, Any]]:
    """Inserta `public.lakes` con GeoJSON Polygon en JSONB (`Jsonb`, sin json.dumps)."""

    def factory(
        *,
        organization_id: Any = None,
        geom: dict[str, Any] | None = None,
        status: str = "active",
    ) -> dict[str, Any]:
        lake = database.fetch_one(
            """
            INSERT INTO public.lakes (name, region, geom, status, organization_id)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id, name, region, geom, status, is_active, organization_id
            """,
            (
                f"Lago Pytest {uuid4().hex[:12]}",
                "Región Sintética",
                Jsonb(geom or SYNTHETIC_POLYGON),
                status,
                organization_id,
            ),
        )
        pg_cleanup.lake_ids.append(str(lake["id"]))
        return lake

    return factory


@pytest.fixture
def create_pg_station(pg_cleanup: PgCleanup) -> Callable[..., dict[str, Any]]:
    """Inserta `public.stations` con GeoJSON Point en JSONB."""

    def factory(
        lake_id: Any,
        *,
        code: str | None = None,
        point: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        station = database.fetch_one(
            """
            INSERT INTO public.stations (lake_id, code, name, point)
            VALUES (%s, %s, %s, %s)
            RETURNING id, lake_id, code, name, point, status
            """,
            (
                lake_id,
                code or f"PY-{uuid4().hex[:8]}",
                "Estación Pytest",
                Jsonb(point or SYNTHETIC_POINT),
            ),
        )
        pg_cleanup.station_ids.append(str(station["id"]))
        return station

    return factory


@pytest.fixture
def create_pg_library_resource(pg_cleanup: PgCleanup) -> Callable[..., dict[str, Any]]:
    """Inserta un recurso de `library.*` con su versión 1 seleccionada (sin la API).

    `status="published"` también la deja como versión publicada del recurso. Devuelve la
    fila de la versión con `organization_id` y `owner_id` del recurso. Se borra con
    `PgCleanup.purge_library` (por organización o por id).
    """

    def factory(
        *,
        organization_id: Any,
        owner: dict[str, Any],
        lake_id: Any,
        status: str = "draft",
        visibility: str = "private",
        title: str | None = None,
    ) -> dict[str, Any]:
        resource_id = uuid4()
        version_id = uuid4()
        published = status == "published"
        with database.get_db_connection() as connection:
            connection.execute(
                """
                INSERT INTO library.resources
                    (id, organization_id, owner_id, selected_version_id,
                     published_version_id)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (
                    resource_id,
                    organization_id,
                    owner["id"],
                    version_id,
                    version_id if published else None,
                ),
            )
            version = connection.execute(
                """
                INSERT INTO library.versions (
                    id, resource_id, number, revision, status, title, author,
                    resource_type, license, source_url, lake_id, visibility,
                    description, created_by, published_by, published_at
                )
                VALUES (%s, %s, 1, 1, %s, %s, 'Autora Sintética', 'protocol',
                        'CC-BY-4.0', 'https://example.invalid/recurso', %s, %s,
                        'Recurso sintético de prueba.', %s, %s,
                        CASE WHEN %s THEN now() END)
                RETURNING *
                """,
                (
                    version_id,
                    resource_id,
                    status,
                    title or f"Recurso Pytest {uuid4().hex[:8]}",
                    lake_id,
                    visibility,
                    owner["id"],
                    owner["id"] if published else None,
                    published,
                ),
            ).fetchone()
        pg_cleanup.library_resource_ids.append(str(resource_id))
        return {**version, "organization_id": organization_id, "owner_id": owner["id"]}

    return factory


@pytest.fixture
def add_pg_library_version(pg_cleanup: PgCleanup) -> Callable[..., dict[str, Any]]:
    """Agrega otra versión a un recurso existente y, si se pide, la selecciona o publica."""

    def factory(
        resource_id: Any,
        *,
        created_by: dict[str, Any],
        lake_id: Any,
        status: str = "draft",
        visibility: str = "private",
        select: bool = True,
    ) -> dict[str, Any]:
        version_id = uuid4()
        published = status == "published"
        with database.get_db_connection() as connection:
            number = connection.execute(
                """
                SELECT coalesce(max(number), 0) + 1 AS next
                FROM library.versions WHERE resource_id = %s
                """,
                (resource_id,),
            ).fetchone()["next"]
            version = connection.execute(
                """
                INSERT INTO library.versions (
                    id, resource_id, number, revision, status, title, author,
                    resource_type, license, source_url, lake_id, visibility,
                    description, created_by, published_by, published_at
                )
                VALUES (%s, %s, %s, 1, %s, %s, NULL, 'article', 'CC0-1.0',
                        'https://example.invalid/version', %s, %s, '', %s, %s,
                        CASE WHEN %s THEN now() END)
                RETURNING *
                """,
                (
                    version_id,
                    resource_id,
                    number,
                    status,
                    f"Versión Pytest {number}",
                    lake_id,
                    visibility,
                    created_by["id"],
                    created_by["id"] if published else None,
                    published,
                ),
            ).fetchone()
            if select:
                connection.execute(
                    "UPDATE library.resources SET selected_version_id = %s WHERE id = %s",
                    (version_id, resource_id),
                )
            if published:
                connection.execute(
                    "UPDATE library.resources SET published_version_id = %s WHERE id = %s",
                    (version_id, resource_id),
                )
        pg_cleanup.library_resource_ids.append(str(resource_id))
        return version

    return factory


@pytest.fixture
def create_pg_scientific_job(pg_cleanup: PgCleanup) -> Callable[..., dict[str, Any]]:
    """Inserta un trabajo sintético en `scientific.jobs` y lo registra para limpieza."""

    def factory(
        *,
        organization_id: Any,
        requested_by: Any | None = None,
        job_type: str = "training",
        status: str = "queued",
        dataset_version_id: Any | None = None,
        model_version_id: Any | None = None,
        config: dict[str, Any] | None = None,
        result: dict[str, Any] | None = None,
        result_metadata: dict[str, Any] | None = None,
        error_message: str | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        default_config = (
            config
            if config is not None
            else {
                "dataset_id": str(uuid4()),
                "version_id": str(dataset_version_id or uuid4()),
                "epochs": 10,
                "learning_rate": 0.001,
            }
        )
        job = database.fetch_one(
            """
            INSERT INTO scientific.jobs (
                job_type, status, dataset_version_id, model_version_id,
                requested_by, organization_id, config, idempotency_key,
                result, result_metadata, error_message
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            RETURNING id, job_type, status, dataset_version_id, model_version_id,
                      requested_by, organization_id, config, idempotency_key,
                      result, result_metadata, error_message,
                      created_at, started_at, completed_at, updated_at
            """,
            (
                job_type,
                status,
                str(dataset_version_id) if dataset_version_id is not None else None,
                str(model_version_id) if model_version_id is not None else None,
                str(requested_by) if requested_by is not None else None,
                str(organization_id),
                Jsonb(default_config),
                idempotency_key,
                Jsonb(result) if result is not None else None,
                Jsonb(result_metadata or {}),
                error_message,
            ),
        )
        pg_cleanup.scientific_job_ids.append(str(job["id"]))
        return job

    return factory
