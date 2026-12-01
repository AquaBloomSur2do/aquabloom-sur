"""PR Base P0: núcleo de la API contra PostgreSQL 17 + PostGIS 3.5 REAL.

CERO FakeSupabase, CERO FakeDatabase, CERO MagicMock de BD y CERO
dependency_overrides de BD o auth. Ejecutar con:

    TEST_DATABASE_URL=postgresql://... DATABASE_URL=postgresql://... \\
    JWT_SECRET=... ENVIRONMENT=development PYTHONPATH=. \\
    pytest apps/api/tests/test_pg_core_base.py -v
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

import jwt
import psycopg
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

pytest.register_assert_rewrite("apps.api.tests.pg_fixtures")

from apps.api.app.core import auth, database
from apps.api.app.core.config import Settings, settings
from apps.api.tests.pg_fixtures import (
    BOOTSTRAP_PATH,
    REPO_ROOT,
    apply_sql_file,
    missing_schema_objects,
    ordered_migration_files,
)

# Registra las fixtures reales (pg_pool, api_client, create_pg_user, ...).
pytest_plugins = ("apps.api.tests.pg_fixtures",)

UNREACHABLE_DATABASE_URL = "postgresql://aquabloom:no-usar@127.0.0.1:1/aquabloom"
PROTECTED_PATH = "/auth/me"


def _assert_correlation(response) -> str:
    """El correlation_id viaja en el header y es idéntico en el cuerpo JSON."""
    header_value = response.headers.get("X-Correlation-ID")
    assert header_value
    assert response.json()["correlation_id"] == header_value
    return header_value


def _signed_token(**overrides) -> str:
    now = int(time.time())
    claims = {
        "iss": settings.jwt_issuer,
        "aud": settings.jwt_audience,
        "sub": str(uuid4()),
        "email": "pytest@aquabloom.test",
        "role": "administrador",
        "iat": now,
        "exp": now + 60,
    }
    secret = overrides.pop("secret", settings.jwt_secret.get_secret_value())
    claims.update(overrides)
    return jwt.encode(claims, secret, algorithm="HS256")


# --- 1. Migraciones reales ---------------------------------------------------------


def test_bootstrap_y_migraciones_000_041_aplican_limpias_en_postgis(pg_conninfo):
    """Crea una base NUEVA, aplica bootstrap + 49 migraciones, verifica y la borra."""
    db_name = f"aquabloom_mig_{uuid4().hex[:12]}"
    parts = urlsplit(pg_conninfo)
    fresh_conninfo = urlunsplit(parts._replace(path=f"/{db_name}"))
    migrations = ordered_migration_files()

    assert migrations[0].name.startswith("000_")
    assert migrations[-1].name == "041_own_auth_and_fixes.sql"
    assert len(migrations) == 49

    with psycopg.connect(pg_conninfo, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{db_name}"')
    try:
        with psycopg.connect(fresh_conninfo, autocommit=True) as connection:
            apply_sql_file(connection, BOOTSTRAP_PATH)
            for path in migrations:
                try:
                    apply_sql_file(connection, path)
                except psycopg.Error as exc:
                    pytest.fail(f"Falló la migración {path.name}: {exc}")
            # Idempotencia de la migración nueva.
            apply_sql_file(connection, migrations[-1])
            postgis = connection.execute("SELECT PostGIS_Version()").fetchone()[0]
            server = connection.execute("SHOW server_version").fetchone()[0]

        assert missing_schema_objects(fresh_conninfo) == []
        assert postgis.startswith("3.5")
        assert server.startswith("17")
    finally:
        with psycopg.connect(pg_conninfo, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')


def test_base_de_pruebas_tiene_tablas_y_columnas_nuevas(pg_pool):
    tables = database.fetch_all(
        """
        SELECT table_schema || '.' || table_name AS name
        FROM information_schema.tables
        WHERE (table_schema, table_name) IN (
            ('auth', 'users'), ('auth', 'refresh_sessions'), ('public', 'samples'),
            ('satellite', 'scenes'), ('public', 'audit_events')
        )
        """
    )
    assert {row["name"] for row in tables} == {
        "auth.users",
        "auth.refresh_sessions",
        "public.samples",
        "satellite.scenes",
        "public.audit_events",
    }
    columns = database.fetch_all(
        """
        SELECT column_name, data_type, is_nullable, column_default
        FROM information_schema.columns
        WHERE table_schema = 'auth' AND table_name = 'users'
        """
    )
    by_name = {row["column_name"]: row for row in columns}
    assert by_name["password_hash"]["data_type"] == "text"
    assert by_name["full_name"]["data_type"] == "text"
    assert by_name["is_active"]["is_nullable"] == "NO"
    assert by_name["is_active"]["column_default"] == "true"
    assert by_name["last_login_at"]["data_type"] == "timestamp with time zone"
    index = database.fetch_one(
        "SELECT indexdef FROM pg_indexes WHERE indexname = 'users_email_lower_unique_idx'"
    )
    assert "UNIQUE" in index["indexdef"] and "lower(email)" in index["indexdef"]


def test_postgis_real_con_srid_4326(pg_pool):
    row = database.fetch_one(
        """
        SELECT ST_AsGeoJSON(ST_SetSRID(ST_MakePoint(%s, %s), 4326))::json AS geom,
               ST_SRID(ST_SetSRID(ST_MakePoint(%s, %s), 4326)) AS srid
        """,
        (-72.33, -39.27, -72.33, -39.27),
    )
    assert row["srid"] == 4326
    assert row["geom"] == {"type": "Point", "coordinates": [-72.33, -39.27]}


# --- 2. Helpers de acceso a datos --------------------------------------------------


def test_usuario_real_crea_perfil_por_trigger_y_correo_unico(
    pg_cleanup, create_pg_user
):
    user = create_pg_user(full_name="Ana Limnóloga")

    profile = database.fetch_one(
        "SELECT name, email FROM public.profiles WHERE id = %s", (user["id"],)
    )
    assert profile == {"name": "Ana Limnóloga", "email": user["email"]}

    stored = database.fetch_one(
        "SELECT password_hash FROM auth.users WHERE id = %s", (user["id"],)
    )
    assert stored["password_hash"].startswith("scrypt$")
    assert user["password"] not in stored["password_hash"]
    assert auth.verify_password(user["password"], stored["password_hash"])

    with pytest.raises(psycopg.errors.UniqueViolation):
        database.execute(
            "INSERT INTO auth.users (email) VALUES (%s)", (user["email"].upper(),)
        )


def test_refresh_session_guarda_solo_hash_y_cascada(pg_cleanup, create_pg_user):
    user = create_pg_user()
    raw_token = auth.generate_refresh_token()
    token_hash = auth.hash_refresh_token(raw_token)

    session = database.fetch_one(
        """
        INSERT INTO auth.refresh_sessions (user_id, token_hash, expires_at)
        VALUES (%s, %s, now() + make_interval(secs => %s))
        RETURNING id, token_hash, revoked_at
        """,
        (user["id"], token_hash, settings.refresh_token_ttl_seconds),
    )
    assert session["token_hash"] == hashlib.sha256(raw_token.encode()).hexdigest()
    assert session["revoked_at"] is None

    affected = database.execute(
        "UPDATE auth.refresh_sessions SET revoked_at = now() WHERE id = %s",
        (session["id"],),
    )
    assert affected == 1

    database.execute("DELETE FROM auth.users WHERE id = %s", (user["id"],))
    assert (
        database.fetch_one(
            "SELECT id FROM auth.refresh_sessions WHERE id = %s", (session["id"],)
        )
        is None
    )


def test_samples_insercion_real_con_estacion_nula(pg_cleanup):
    sample = database.fetch_one(
        """
        INSERT INTO public.samples (variable, value, unit)
        VALUES (%s, %s, %s)
        RETURNING id, station_id, variable, value, unit, sampled_at
        """,
        ("chlorophyll_a", 12.5, "ug/L"),
    )
    pg_cleanup.sample_ids.append(str(sample["id"]))
    assert sample["station_id"] is None
    assert sample["value"] == 12.5
    assert sample["sampled_at"] is not None


def test_transaccion_hace_rollback_si_falla(pg_cleanup):
    marker = f"rollback-{uuid4().hex}"
    with (
        pytest.raises(psycopg.errors.NotNullViolation),
        database.get_db_connection() as connection,
    ):
        connection.execute(
            "INSERT INTO public.samples (variable, value, unit) VALUES (%s, 1, 'u')",
            (marker,),
        )
        connection.execute(
            "INSERT INTO public.samples (variable, value, unit) VALUES (NULL, 1, 'u')"
        )
    assert (
        database.fetch_one(
            "SELECT id FROM public.samples WHERE variable = %s", (marker,)
        )
        is None
    )


# --- 3. Endpoints del sistema ------------------------------------------------------


def test_root_responde_ambiente_y_correlation(api_client):
    response = api_client.get("/")
    assert response.status_code == 200
    assert response.json() == {
        "message": f"API inicializada en ambiente: {settings.environment}"
    }
    assert response.headers["X-Correlation-ID"]


def test_health_live(api_client):
    response = api_client.get("/health/live", headers={"X-Correlation-ID": "live-1"})
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "AquaBloom Sur"}
    assert response.headers["X-Correlation-ID"] == "live-1"


def test_health_ok_contra_postgresql_real(api_client):
    response = api_client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {
        "service": "AquaBloom Sur",
        "version": "v1",
        "revision": settings.deployed_commit,
        "status": "ok",
        "database": {"status": "ok", "engine": "postgresql"},
    }
    assert response.headers["X-Correlation-ID"]


def test_health_503_con_postgresql_inalcanzable(api_client, restore_pg_pool):
    database.init_db_pool(UNREACHABLE_DATABASE_URL, timeout=1.0)

    response = api_client.get("/api/v1/health")

    assert response.status_code == 503
    assert response.json() == {
        "service": "AquaBloom Sur",
        "version": "v1",
        "revision": settings.deployed_commit,
        "status": "degraded",
        "database": {"status": "error", "engine": "postgresql"},
    }
    assert "no-usar" not in response.text
    assert response.headers["X-Correlation-ID"]


def test_lifespan_abre_y_cierra_el_pool(pg_conninfo, pg_pool, monkeypatch):
    from apps.api.app.main import app

    monkeypatch.setattr(settings, "database_url", SecretStr(pg_conninfo))
    database.close_db_pool()
    try:
        with TestClient(app) as client:
            assert database._pool is not None
            assert client.get("/api/v1/health").status_code == 200
        assert database._pool is None
    finally:
        database.init_db_pool(pg_conninfo)


# --- 4. Contraseñas y JWT propio ---------------------------------------------------


def test_hash_password_scrypt_con_salt_aleatorio():
    first = auth.hash_password("una-contrasena-larga-y-segura")
    second = auth.hash_password("una-contrasena-larga-y-segura")

    assert first != second
    assert first.split("$")[:4] == ["scrypt", "32768", "8", "1"]
    assert auth.verify_password("una-contrasena-larga-y-segura", first)
    assert not auth.verify_password("otra-contrasena", first)
    assert not auth.verify_password("una-contrasena-larga-y-segura", "malformado")
    assert not auth.verify_password("una-contrasena-larga-y-segura", "")
    with pytest.raises(ValueError):
        auth.hash_password("")


def test_access_token_propio_tiene_claims_requeridos():
    user_id = uuid4()
    session_id = uuid4()
    token = auth.create_access_token(user_id, "a@b.cl", "supervisor", session_id)

    header = jwt.get_unverified_header(token)
    payload = auth.verify_jwt(token)

    assert header["alg"] == "HS256"
    assert payload["sub"] == str(user_id)
    assert payload["email"] == "a@b.cl"
    assert payload["role"] == "supervisor"
    assert payload["sid"] == str(session_id)
    assert payload["iss"] == "aquabloom-sur"
    assert payload["aud"] == "aquabloom-api"
    assert payload["exp"] - payload["iat"] == settings.access_token_ttl_seconds


def test_refresh_tokens_son_unicos_y_hash_sha256():
    tokens = {auth.generate_refresh_token() for _ in range(50)}
    assert len(tokens) == 50
    token = tokens.pop()
    assert len(token) >= 64
    assert auth.hash_refresh_token(token) == hashlib.sha256(token.encode()).hexdigest()


@pytest.mark.parametrize(
    ("token_factory", "expected_code"),
    [
        (lambda: "token-falso", "INVALID_TOKEN"),
        (
            lambda: _signed_token(secret="otro-secreto-de-al-menos-32-caracteres"),
            "INVALID_TOKEN",
        ),
        (lambda: _signed_token(exp=int(time.time()) - 10), "TOKEN_EXPIRED"),
        (
            lambda: _signed_token(iss="https://proyecto.supabase.co/auth/v1"),
            "INVALID_ISSUER",
        ),
        (lambda: _signed_token(aud="authenticated"), "INVALID_AUDIENCE"),
        (lambda: _signed_token(sub="no-es-uuid"), "INVALID_SUB"),
        (
            lambda: jwt.encode({"sub": str(uuid4())}, None, algorithm="none"),
            "INVALID_TOKEN",
        ),
    ],
    ids=[
        "malformado",
        "otro-secreto",
        "vencido",
        "emisor",
        "audiencia",
        "sub",
        "alg-none",
    ],
)
def test_token_invalido_da_401_incluso_en_development(
    api_client, monkeypatch, token_factory, expected_code
):
    monkeypatch.setattr(settings, "environment", "development")

    response = api_client.get(
        PROTECTED_PATH, headers={"Authorization": f"Bearer {token_factory()}"}
    )

    assert response.status_code == 401
    body = response.json()
    assert body["error"] == "Unauthorized"
    assert body["details"] == {"code": expected_code}
    assert response.headers["WWW-Authenticate"] == "Bearer"
    _assert_correlation(response)


def test_token_ausente_da_401_con_correlation(api_client, monkeypatch):
    monkeypatch.setattr(settings, "environment", "development")
    response = api_client.get(PROTECTED_PATH, headers={"X-Correlation-ID": "sin-token"})
    assert response.status_code == 401
    assert _assert_correlation(response) == "sin-token"


def test_no_existe_bypass_de_desarrollo_en_el_codigo():
    source = (REPO_ROOT / "apps/api/app/core/auth.py").read_text(encoding="utf-8")
    assert "11111111-1111-1111-1111-111111111111" not in source
    assert "PYTEST_CURRENT_TEST" not in source


# --- 5. Dependencias de autorización con BD real -----------------------------------


def test_get_current_user_lee_postgresql_y_rechaza_inactivos(
    pg_cleanup, create_pg_user
):
    active = create_pg_user(full_name="Usuaria Activa")
    inactive = create_pg_user(is_active=False)

    current = auth.get_current_user(auth.verify_jwt(active["token"]))
    assert current["id"] == active["id"]
    assert current["full_name"] == "Usuaria Activa"
    assert current["role"] == active["role"]

    with pytest.raises(auth.AuthException) as exc_info:
        auth.get_current_user(auth.verify_jwt(inactive["token"]))
    assert exc_info.value.details == {"code": "INACTIVE_USER"}

    ghost = auth.verify_jwt(auth.create_access_token(uuid4(), "x@y.cl", "auditor"))
    with pytest.raises(auth.AuthException):
        auth.get_current_user(ghost)


def test_membresias_y_rol_de_organizacion_desde_postgresql(
    pg_cleanup, create_pg_user, create_pg_organization
):
    user = create_pg_user()
    organization = create_pg_organization()
    other_organization = create_pg_organization()
    database.execute(
        """
        INSERT INTO public.memberships (user_id, organization_id, role, status)
        VALUES (%s, %s, 'supervisor', 'active')
        """,
        (user["id"], organization["id"]),
    )
    payload = auth.verify_jwt(user["token"])

    memberships = auth.get_user_memberships(user["id"])
    assert [(m["organization_id"], m["role"]) for m in memberships] == [
        (organization["id"], "supervisor")
    ]

    allowed = auth.require_organization_role("supervisor", "administrador")
    assert allowed(organization["id"], payload)["membership"]["role"] == "supervisor"

    with pytest.raises(HTTPException) as wrong_role:
        auth.require_organization_role("administrador")(organization["id"], payload)
    assert wrong_role.value.status_code == 403

    with pytest.raises(HTTPException) as foreign_org:
        allowed(other_organization["id"], payload)
    assert foreign_org.value.status_code == 403


# --- 6. Formato uniforme de errores ------------------------------------------------


def test_404_incluye_correlation_en_header_y_body(api_client):
    response = api_client.get(
        "/api/v1/ruta-inexistente", headers={"X-Correlation-ID": "corr-404"}
    )
    assert response.status_code == 404
    assert response.json() == {
        "error": "Not Found",
        "message": "Not Found",
        "correlation_id": "corr-404",
    }
    assert response.headers["X-Correlation-ID"] == "corr-404"


def test_422_incluye_correlation_y_no_reenvia_el_input(api_client):
    response = api_client.get("/api/v1/lakes?page=secreto-no-reenviado")
    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "Validation Error"
    assert body["details"] and {"type", "loc", "msg"} >= set(body["details"][0])
    assert "secreto-no-reenviado" not in response.text
    _assert_correlation(response)


def test_correlation_id_invalido_se_reemplaza_por_uuid(api_client):
    response = api_client.get(
        "/api/v1/ruta-inexistente", headers={"X-Correlation-ID": "malo con espacios"}
    )
    correlation_id = _assert_correlation(response)
    assert correlation_id != "malo con espacios"
    assert len(correlation_id) == 36


# --- 7. Configuración sin Supabase -------------------------------------------------


def test_settings_funciona_sin_variables_de_supabase(monkeypatch):
    for name in ("SUPABASE_URL", "SUPABASE_KEY", "SUPABASE_JWT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JWT_SECRET", "secreto-de-prueba-de-al-menos-32-caracteres")

    cfg = Settings(_env_file=None)

    assert cfg.supabase_url is None and cfg.supabase_key is None
    assert cfg.jwt_issuer == "aquabloom-sur"
    assert cfg.access_token_ttl_seconds == 1200
    assert cfg.refresh_token_ttl_seconds == 604800
    assert cfg.allow_registration is True
    assert cfg.library_module_enabled is False


def test_settings_rechaza_jwt_secret_corto(monkeypatch):
    monkeypatch.setenv("JWT_SECRET", "corto")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)


def test_app_importa_sin_supabase_en_un_proceso_limpio(tmp_path, pg_conninfo):
    """Proceso nuevo, sin .env ni variables SUPABASE_*: la app importa y responde."""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("SUPABASE") and key != "PYTEST_CURRENT_TEST"
    }
    env.update(
        PYTHONPATH=str(REPO_ROOT),
        DATABASE_URL=pg_conninfo,
        JWT_SECRET=settings.jwt_secret.get_secret_value(),
    )
    script = (
        "from fastapi.testclient import TestClient\n"
        "from apps.api.app.main import app\n"
        "with TestClient(app) as c:\n"
        "    r = c.get('/api/v1/health')\n"
        "    print(r.status_code, r.json()['database']['engine'])\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.strip().splitlines()[-1] == "200 postgresql"
