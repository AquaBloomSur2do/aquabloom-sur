"""PR Base P0: núcleo de la API contra PostgreSQL 17.12 REAL (esquema desplegado).

CERO FakeSupabase, CERO FakeDatabase, CERO MagicMock de BD y CERO
dependency_overrides de BD o auth. Datos 100 % sintéticos. Ejecutar con:

    REQUIRE_PG_INTEGRATION=1 TEST_DATABASE_URL=postgresql://... \\
    DATABASE_URL=postgresql://... JWT_SECRET=... ENVIRONMENT=development \\
    PYTHONPATH=. pytest apps/api/tests/test_pg_core_base.py -v
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID, uuid4

import jwt
import psycopg
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

pytest.register_assert_rewrite("apps.api.tests.pg_fixtures")

from apps.api.app.core import auth, database
from apps.api.app.core.config import Settings, settings
from apps.api.app.core.database import Jsonb
from apps.api.app.core.handlers import register_exception_handlers
from apps.api.tests.pg_fixtures import (
    REPO_ROOT,
    SCHEMA_PATH,
    SYNTHETIC_POINT,
    SYNTHETIC_POLYGON,
    apply_schema,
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


def _auth_error_code(callable_, *args) -> str:
    with pytest.raises(auth.AuthException) as exc_info:
        callable_(*args)
    return exc_info.value.details["code"]


# --- 1. Esquema real ---------------------------------------------------------------


def test_schema_real_aplica_limpio_y_valida_precondiciones(
    pg_conninfo, restore_pg_pool
):
    """Base NUEVA + schema_pg_real.sql -> 39 tablas, sin esquema auth, precondiciones OK.

    Luego rompe la copia temporal a propósito y el validador lo detecta.
    """
    db_name = f"aquabloom_schema_{uuid4().hex[:12]}"
    fresh = urlunsplit(urlsplit(pg_conninfo)._replace(path=f"/{db_name}"))
    with psycopg.connect(pg_conninfo, autocommit=True) as admin:
        admin.execute(f'CREATE DATABASE "{db_name}"')
    try:
        apply_schema(fresh)
        database.init_db_pool(fresh)
        assert database.verify_schema_preconditions()["status"] == "ok"
        info = database.fetch_one(
            """
            SELECT current_setting('server_version_num')::int AS version,
                   to_regnamespace('auth') IS NULL AS sin_auth,
                   (SELECT count(*) FROM information_schema.tables
                    WHERE table_type = 'BASE TABLE' AND table_schema IN
                    ('public','dataset','library','satellite','scientific')) AS tablas
            """
        )
        assert info["version"] >= 170000
        assert info["sin_auth"] is True
        assert info["tablas"] == 39

        database.execute(
            "ALTER TABLE public.auth_sessions RENAME COLUMN refresh_hash TO token_hash"
        )
        database.execute("DROP TABLE scientific.backprop_estimates")
        database.execute("ALTER TABLE public.lakes DROP COLUMN is_active")
        database.execute(
            "ALTER TABLE public.lakes ADD COLUMN is_active boolean DEFAULT true"
        )
        broken = database.verify_schema_preconditions()
        assert broken["status"] == "incompatible"
        assert broken["missing_tables"] == ["scientific.backprop_estimates"]
        assert "public.auth_sessions.refresh_hash" in broken["missing_columns"]
        assert broken["not_generated"] == ["public.lakes.is_active"]
    finally:
        database.close_db_pool()
        with psycopg.connect(pg_conninfo, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{db_name}" WITH (FORCE)')


def test_schema_pg_real_no_contiene_datos_ni_secretos():
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    assert sql.count("CREATE TABLE") == 39
    forbidden = (r"^COPY ", r"^INSERT ", r"lowrite", r"lo_create", r"\\restrict")
    for pattern in forbidden:
        assert not re.search(pattern, sql, flags=re.MULTILINE), pattern
    assert "scrypt" not in sql
    assert "@" not in sql
    assert "CREATE SCHEMA auth" not in sql


def test_base_de_pruebas_coincide_con_esquema_desplegado(pg_pool):
    assert database.verify_schema_preconditions() == {
        "status": "ok",
        "missing_tables": [],
        "missing_columns": [],
        "type_mismatches": [],
        "not_generated": [],
    }


# --- 2. Identidad: public.users + public.profiles ----------------------------------


def test_alta_atomica_usuario_y_perfil_con_correo_normalizado(pg_cleanup):
    local = f"Ana.{uuid4().hex[:8]}"
    user = auth.create_user_with_profile(
        f"  {local}@PYTEST.Aquabloom.TEST ", "contrasena-sintetica-larga", " Ana Test "
    )
    pg_cleanup.track_user(user["id"])

    assert user["email"] == f"{local.lower()}@pytest.aquabloom.test"
    assert user["role"] == "auditor"
    assert user["status"] == "active"
    assert user["full_name"] == "Ana Test"
    assert isinstance(user["id"], UUID)
    assert user["created_at"].tzinfo is not None
    assert "password_hash" not in user

    row = database.fetch_one(
        """
        SELECT u.password_hash, p.name, p.email, p.status
        FROM public.users u JOIN public.profiles p ON p.id = u.id
        WHERE u.id = %s
        """,
        (user["id"],),
    )
    assert row["name"] == "Ana Test"
    assert row["email"] == user["email"]
    assert row["status"] == "active"
    assert "contrasena-sintetica-larga" not in row["password_hash"]
    assert auth.verify_password("contrasena-sintetica-larga", row["password_hash"])


def test_alta_revierte_usuario_si_falla_el_perfil(pg_pool):
    email = f"rollback+{uuid4().hex}@pytest.aquabloom.test"
    with pytest.raises(psycopg.DataError):
        # El NUL se rechaza al insertar el PERFIL, después de insertar el usuario.
        auth.create_user_with_profile(email, "contrasena-sintetica-larga", "Nombre\x00")
    assert (
        database.fetch_one("SELECT id FROM public.users WHERE email = %s", (email,))
        is None
    )


def test_correo_duplicado_en_mayusculas_no_duplica_usuario(pg_cleanup):
    email = f"dup+{uuid4().hex}@pytest.aquabloom.test"
    user = auth.create_user_with_profile(email, "contrasena-sintetica-larga", "Dup")
    pg_cleanup.track_user(user["id"])

    with pytest.raises(auth.EmailAlreadyRegisteredError):
        auth.create_user_with_profile(email.upper(), "otra-contrasena-larga", "Dup 2")
    count = database.fetch_one(
        "SELECT count(*) AS n FROM public.users WHERE email = %s", (email,)
    )
    assert count["n"] == 1

    # Escritura directa sin normalizar: la BD la rechaza (CHECK email = lower(email)).
    with pytest.raises(psycopg.errors.CheckViolation) as exc_info:
        database.execute(
            "INSERT INTO public.users (email, password_hash) VALUES (%s, 'x')",
            (email.upper(),),
        )
    violation = database.classify_constraint_violation(exc_info.value)
    assert (violation.http_status, violation.constraint) == (422, "users_email_check")


def test_alta_valida_rol_y_datos_antes_de_escribir(pg_pool):
    with pytest.raises(ValueError):
        auth.create_user_with_profile("sin-arroba", "contrasena-larga-x", "Nombre")
    with pytest.raises(ValueError):
        auth.create_user_with_profile("a@pytest.aquabloom.test", "contrasena-x", "  ")
    with pytest.raises(ValueError):
        auth.create_user_with_profile(
            "a@pytest.aquabloom.test", "contrasena-x", "N", role="superadmin"
        )


def test_get_current_user_usa_estado_y_rol_de_la_bd(create_pg_user):
    active = create_pg_user(full_name="Usuaria Activa", role="auditor")
    inactive = create_pg_user(status="inactive")

    # El token dice "administrador", pero manda el rol vigente en public.users.
    forged = auth.verify_jwt(
        auth.create_access_token(active["id"], active["email"], "administrador")
    )
    current = auth.get_current_user(forged)
    assert current["id"] == active["id"]
    assert current["full_name"] == "Usuaria Activa"
    assert current["role"] == "auditor"
    assert current["status"] == "active"

    assert (
        _auth_error_code(auth.get_current_user, auth.verify_jwt(inactive["token"]))
        == "INACTIVE_USER"
    )
    ghost = auth.verify_jwt(auth.create_access_token(uuid4(), "x@y.cl", "auditor"))
    assert _auth_error_code(auth.get_current_user, ghost) == "INACTIVE_USER"


# --- 3. Sesiones: public.auth_sessions ---------------------------------------------


def test_sesion_guarda_solo_hash_y_usa_uuid_generado(create_pg_user, create_pg_session):
    user = create_pg_user()
    session = create_pg_session(user)

    stored = database.fetch_one(
        "SELECT id, refresh_hash, mfa_verified FROM public.auth_sessions WHERE id = %s",
        (session["id"],),
    )
    assert isinstance(stored["id"], UUID)
    assert (
        stored["refresh_hash"]
        == hashlib.sha256(session["refresh_token"].encode()).hexdigest()
    )
    assert session["refresh_token"] not in stored["refresh_hash"]
    assert stored["mfa_verified"] is False
    assert session["expires_at"].tzinfo is not None

    current = auth.get_current_user(auth.verify_jwt(session["access_token"]))
    assert current["session_id"] == session["id"]


def test_rotacion_invalida_el_token_anterior_sin_extender_ni_elevar(
    create_pg_user, create_pg_session
):
    user = create_pg_user()
    session = create_pg_session(user)

    rotated, new_token = auth.rotate_refresh_session(session["refresh_token"])

    assert rotated["id"] == session["id"]
    assert rotated["expires_at"] == session["expires_at"]
    assert rotated["mfa_verified"] is False
    assert rotated["last_activity_at"] >= session["last_activity_at"]
    assert new_token != session["refresh_token"]
    assert (
        _auth_error_code(auth.rotate_refresh_session, session["refresh_token"])
        == "INVALID_REFRESH_TOKEN"
    )
    again, _ = auth.rotate_refresh_session(new_token)
    assert again["id"] == session["id"]


def test_dos_refresh_concurrentes_solo_uno_gana(create_pg_user, create_pg_session):
    user = create_pg_user()
    session = create_pg_session(user)
    barrier = threading.Barrier(2)

    def attempt(_: int) -> str:
        barrier.wait()
        try:
            auth.rotate_refresh_session(session["refresh_token"])
        except auth.AuthException as exc:
            return exc.details["code"]
        return "OK"

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = sorted(executor.map(attempt, range(2)))

    assert results == ["INVALID_REFRESH_TOKEN", "OK"]


def test_refresh_vencido_o_de_usuario_inactivo_no_rota(
    create_pg_user, create_pg_session
):
    user = create_pg_user()
    expired = create_pg_session(user, ttl_seconds=-60)
    assert (
        _auth_error_code(auth.rotate_refresh_session, expired["refresh_token"])
        == "SESSION_EXPIRED"
    )

    deactivated = create_pg_user()
    session = create_pg_session(deactivated)
    database.execute(
        "UPDATE public.users SET status = 'inactive' WHERE id = %s",
        (deactivated["id"],),
    )
    assert (
        _auth_error_code(auth.rotate_refresh_session, session["refresh_token"])
        == "INACTIVE_USER"
    )


def test_logout_borra_la_sesion_e_invalida_el_access_token(
    create_pg_user, create_pg_session
):
    user = create_pg_user()
    other = create_pg_user()
    session = create_pg_session(user)
    payload = auth.verify_jwt(session["access_token"])

    assert auth.revoke_auth_session(session["id"], other["id"]) is False
    assert auth.revoke_auth_session(session["id"], user["id"]) is True
    assert auth.revoke_auth_session(session["id"], user["id"]) is False
    assert _auth_error_code(auth.get_current_user, payload) == "SESSION_REVOKED"
    assert (
        _auth_error_code(auth.rotate_refresh_session, session["refresh_token"])
        == "INVALID_REFRESH_TOKEN"
    )


def test_sesiones_se_borran_en_cascada_y_refresh_hash_es_unico(
    create_pg_user, create_pg_session
):
    user = create_pg_user()
    first = create_pg_session(user)
    create_pg_session(user)

    with pytest.raises(psycopg.errors.UniqueViolation) as exc_info:
        database.execute(
            """
            INSERT INTO public.auth_sessions (id, user_id, refresh_hash, expires_at)
            VALUES (%s, %s, %s, now() + interval '1 hour')
            """,
            (uuid4(), user["id"], auth.hash_refresh_token(first["refresh_token"])),
        )
    assert database.classify_constraint_violation(exc_info.value).http_status == 409

    assert auth.revoke_all_user_sessions(user["id"]) == 2
    create_pg_session(user)
    database.execute("DELETE FROM public.users WHERE id = %s", (user["id"],))
    remaining = database.fetch_one(
        "SELECT count(*) AS n FROM public.auth_sessions WHERE user_id = %s",
        (user["id"],),
    )
    assert remaining["n"] == 0


def test_sesion_sin_mfa_verificada_no_da_acceso_si_mfa_esta_habilitada(
    create_pg_user, create_pg_session
):
    user = create_pg_user()
    database.execute(
        """
        INSERT INTO public.user_mfa (user_id, encrypted_secret, enabled)
        VALUES (%s, 'secreto-sintetico-no-real', true)
        """,
        (user["id"],),
    )
    pending = create_pg_session(user, mfa_verified=False)
    verified = create_pg_session(user, mfa_verified=True)

    assert (
        _auth_error_code(
            auth.get_current_user, auth.verify_jwt(pending["access_token"])
        )
        == "MFA_REQUIRED"
    )
    current = auth.get_current_user(auth.verify_jwt(verified["access_token"]))
    assert current["session_id"] == verified["id"]
    rotated, _ = auth.rotate_refresh_session(pending["refresh_token"])
    assert rotated["mfa_verified"] is False


# --- 4. Organizaciones y membresías ------------------------------------------------


def _denied(check, organization_id, token_payload) -> int:
    with pytest.raises(HTTPException) as exc_info:
        check(organization_id, token_payload)
    return exc_info.value.status_code


def test_require_organization_role_aisla_organizaciones_y_estados(
    create_pg_user, create_pg_organization
):
    member = create_pg_user(role="administrador")
    inactive_member = create_pg_user()
    org_a = create_pg_organization(
        members=[(member, "supervisor"), (inactive_member, "supervisor", "inactive")]
    )
    org_b = create_pg_organization()
    org_off = create_pg_organization(
        status="inactive", members=[(member, "supervisor")]
    )

    checker = auth.require_organization_role("supervisor", "administrador")
    payload = auth.verify_jwt(member["token"])
    assert checker(org_a["id"], payload)["membership"]["role"] == "supervisor"

    # Rol global "administrador" sin membresía en B: no concede acceso.
    assert _denied(checker, org_b["id"], payload) == 403
    assert _denied(checker, org_off["id"], payload) == 403
    inactive_payload = auth.verify_jwt(inactive_member["token"])
    assert _denied(checker, org_a["id"], inactive_payload) == 403
    admin_only = auth.require_organization_role("administrador")
    assert _denied(admin_only, org_a["id"], payload) == 403

    database.execute(
        "UPDATE public.users SET status = 'inactive' WHERE id = %s", (member["id"],)
    )
    assert _denied(checker, org_a["id"], payload) == 403


def test_get_user_memberships_solo_devuelve_membresias_efectivas(
    create_pg_user, create_pg_organization
):
    user = create_pg_user()
    org_ok = create_pg_organization(members=[(user, "investigador")])
    create_pg_organization(members=[(user, "supervisor", "inactive")])
    create_pg_organization(status="inactive", members=[(user, "supervisor")])

    memberships = auth.get_user_memberships(user["id"])

    assert [(m["organization_id"], m["role"]) for m in memberships] == [
        (org_ok["id"], "investigador")
    ]
    assert memberships[0]["organization_identifier"] == org_ok["identifier"]


# --- 4b. Permisos SIEMPRE desde PostgreSQL (revisión PR #352, punto 2) -------------

PERMISSION_PATH = "/api/test-permission"
SYNTHETIC_LAKE = {
    "name": "Lago Sintético",
    "region": "Región Sintética",
    "geom": SYNTHETIC_POLYGON,
}


@pytest.fixture
def admin_with_session(create_pg_user, create_pg_session):
    """Administrador real con sesión real: el access token lleva `sid`."""

    def factory() -> tuple[dict, dict]:
        admin = create_pg_user(role="administrador")
        return admin, create_pg_session(admin)

    return factory


def test_admin_con_sesion_vigente_tiene_permiso(api_client, admin_with_session):
    _, session = admin_with_session()

    response = api_client.get(PERMISSION_PATH, headers=session["headers"])

    assert response.status_code == 200
    principal = auth.get_current_principal(
        auth.get_current_user(auth.verify_jwt(session["access_token"]))
    )
    assert principal["role"] == "administrador"
    assert auth.require_catalog_create_permission(principal) is principal
    assert auth.require_catalog_disable_permission(principal) is principal


def test_rol_degradado_en_bd_da_403_aunque_el_token_diga_administrador(
    api_client, admin_with_session
):
    admin, session = admin_with_session()
    database.execute(
        "UPDATE public.users SET role = 'auditor' WHERE id = %s", (admin["id"],)
    )

    denied = api_client.get(PERMISSION_PATH, headers=session["headers"])
    create = api_client.post(
        "/api/v1/lakes", json=SYNTHETIC_LAKE, headers=session["headers"]
    )
    update = api_client.patch(
        f"/api/v1/lakes/{uuid4()}", json={"name": "x"}, headers=session["headers"]
    )
    disable = api_client.delete(f"/api/v1/lakes/{uuid4()}", headers=session["headers"])

    assert [r.status_code for r in (denied, create, update, disable)] == [403] * 4
    assert denied.json()["message"] == "Permisos insuficientes"
    assert create.json()["message"] == "No tienes permisos para crear lagos."
    _assert_correlation(denied)


def test_sesion_borrada_logout_da_401(api_client, admin_with_session):
    admin, session = admin_with_session()
    assert auth.revoke_auth_session(session["id"], admin["id"]) is True

    response = api_client.get(PERMISSION_PATH, headers=session["headers"])
    create = api_client.post(
        "/api/v1/lakes", json=SYNTHETIC_LAKE, headers=session["headers"]
    )

    assert response.status_code == 401
    assert response.json()["details"] == {"code": "SESSION_REVOKED"}
    assert create.status_code == 401
    _assert_correlation(response)


def test_usuario_inactivo_en_bd_da_401(api_client, admin_with_session):
    admin, session = admin_with_session()
    database.execute(
        "UPDATE public.users SET status = 'inactive' WHERE id = %s", (admin["id"],)
    )

    response = api_client.get(PERMISSION_PATH, headers=session["headers"])
    disable = api_client.delete(f"/api/v1/lakes/{uuid4()}", headers=session["headers"])

    assert response.status_code == 401
    assert response.json()["details"] == {"code": "INACTIVE_USER"}
    assert disable.status_code == 401
    _assert_correlation(response)


def test_claims_de_rol_y_permisos_del_jwt_no_conceden_acceso(
    api_client, create_pg_user
):
    auditor = create_pg_user(role="auditor")
    forged = _signed_token(
        sub=str(auditor["id"]),
        role="administrador",
        user_metadata={"role": "administrador"},
        app_metadata={"role": "administrador"},
        permissions=["admin", "catalog:create"],
    )

    response = api_client.get(
        PERMISSION_PATH, headers={"Authorization": f"Bearer {forged}"}
    )

    assert response.status_code == 403
    principal = auth.get_current_principal(
        auth.get_current_user(auth.verify_jwt(forged))
    )
    assert principal["role"] == "auditor"
    assert not {"user_metadata", "app_metadata", "permissions"} & set(principal)


def test_sin_database_url_un_endpoint_con_get_current_user_responde_503(
    api_client, admin_with_session, monkeypatch, restore_pg_pool
):
    _, session = admin_with_session()
    database.close_db_pool()
    monkeypatch.setattr(settings, "database_url", None)

    response = api_client.get(
        PERMISSION_PATH,
        headers={**session["headers"], "X-Correlation-ID": "sin-database-url"},
    )

    assert response.status_code == 503
    assert response.json() == {
        "error": "ServiceUnavailable",
        "message": "La base de datos no está disponible. Intenta más tarde.",
        "correlation_id": "sin-database-url",
    }
    assert response.headers["X-Correlation-ID"] == "sin-database-url"


# --- 5. Lagos, estaciones y muestras (GeoJSON en JSONB) ----------------------------


def test_lago_guarda_geojson_polygon_y_is_active_es_generada(
    create_pg_organization, create_pg_lake
):
    organization = create_pg_organization()
    lake = create_pg_lake(organization_id=organization["id"])

    assert lake["geom"] == SYNTHETIC_POLYGON
    assert lake["is_active"] is True
    stored = database.fetch_one(
        """
        SELECT jsonb_typeof(geom) AS tipo, geom->>'type' AS geo
        FROM public.lakes WHERE id = %s
        """,
        (lake["id"],),
    )
    assert stored == {"tipo": "object", "geo": "Polygon"}

    updated = database.fetch_one(
        "UPDATE public.lakes SET status = 'inactive' WHERE id = %s RETURNING is_active",
        (lake["id"],),
    )
    assert updated["is_active"] is False
    with pytest.raises(psycopg.errors.GeneratedAlways):
        database.execute(
            "UPDATE public.lakes SET is_active = true WHERE id = %s", (lake["id"],)
        )


def test_lago_rechaza_tipo_geojson_invalido_y_advierte_doble_serializacion(
    create_pg_lake, pg_cleanup
):
    with pytest.raises(psycopg.errors.CheckViolation) as exc_info:
        create_pg_lake(geom=SYNTHETIC_POINT)
    assert exc_info.value.diag.constraint_name == "lakes_geojson_polygon"

    # json.dumps + Jsonb guarda un STRING JSON: el CHECK evalúa NULL y no lo
    # rechaza. Por eso los dominios deben pasar el dict directo a Jsonb(...).
    double = database.fetch_one(
        """
        INSERT INTO public.lakes (name, region, geom)
        VALUES (%s, 'Región Sintética', %s)
        RETURNING id, jsonb_typeof(geom) AS tipo
        """,
        (f"Lago Doble {uuid4().hex[:8]}", Jsonb(json.dumps(SYNTHETIC_POLYGON))),
    )
    pg_cleanup.lake_ids.append(str(double["id"]))
    assert double["tipo"] == "string"


def test_estacion_point_unica_por_lago_y_lago_debe_existir(
    create_pg_lake, create_pg_station
):
    lake = create_pg_lake()
    station = create_pg_station(lake["id"], code="PY-001")
    assert station["point"] == SYNTHETIC_POINT

    with pytest.raises(psycopg.errors.UniqueViolation) as duplicate:
        create_pg_station(lake["id"], code="PY-001")
    assert database.classify_constraint_violation(duplicate.value).http_status == 409

    with pytest.raises(psycopg.errors.CheckViolation):
        create_pg_station(lake["id"], point=SYNTHETIC_POLYGON)
    with pytest.raises(psycopg.errors.ForeignKeyViolation) as missing_lake:
        create_pg_station(uuid4())
    violation = database.classify_constraint_violation(missing_lake.value)
    assert (violation.http_status, violation.code) == (422, "INVALID_REFERENCE")


def test_muestras_exigen_estacion_valida_y_aceptan_valor_nulo(
    pg_cleanup, create_pg_lake, create_pg_station
):
    station = create_pg_station(create_pg_lake()["id"])
    collected_at = datetime.fromisoformat("2026-11-15T10:30:00-03:00")

    sample = database.fetch_one(
        """
        INSERT INTO public.samples (station_id, collected_at, value, metadata)
        VALUES (%s, %s, %s, %s)
        RETURNING id, station_id, collected_at, value, metadata
        """,
        (station["id"], collected_at, 12.5, Jsonb({"origen": "sintetico"})),
    )
    pg_cleanup.sample_ids.append(str(sample["id"]))
    assert sample["collected_at"] == collected_at
    assert sample["value"] == 12.5
    assert sample["metadata"] == {"origen": "sintetico"}

    no_value = database.fetch_one(
        "INSERT INTO public.samples (station_id) VALUES (%s) RETURNING id, value, metadata",
        (station["id"],),
    )
    pg_cleanup.sample_ids.append(str(no_value["id"]))
    assert no_value["value"] is None
    assert no_value["metadata"] == {}

    with pytest.raises(psycopg.errors.NotNullViolation) as null_station:
        database.execute("INSERT INTO public.samples (station_id) VALUES (NULL)")
    assert database.classify_constraint_violation(null_station.value).http_status == 422
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        database.execute(
            "INSERT INTO public.samples (station_id) VALUES (%s)", (uuid4(),)
        )


def test_transaccion_hace_rollback_completo_si_falla(create_pg_lake, create_pg_station):
    station = create_pg_station(create_pg_lake()["id"])
    marker = f"rollback-{uuid4().hex}"
    with (
        pytest.raises(psycopg.errors.ForeignKeyViolation),
        database.get_db_connection() as connection,
    ):
        connection.execute(
            "INSERT INTO public.samples (station_id, metadata) VALUES (%s, %s)",
            (station["id"], Jsonb({"marker": marker})),
        )
        connection.execute(
            "INSERT INTO public.samples (station_id) VALUES (%s)", (uuid4(),)
        )
    leftover = database.fetch_one(
        "SELECT count(*) AS n FROM public.samples WHERE metadata->>'marker' = %s",
        (marker,),
    )
    assert leftover["n"] == 0


# --- 6. Endpoints del sistema y salud ----------------------------------------------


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


def test_health_ok_caida_503_y_recuperacion_del_pool(
    api_client, pg_conninfo, restore_pg_pool
):
    expected_ok = {
        "service": "AquaBloom Sur",
        "version": "v1",
        "revision": settings.deployed_commit,
        "status": "ok",
        "database": {"status": "ok", "engine": "postgresql"},
    }
    ok = api_client.get("/api/v1/health")
    assert (ok.status_code, ok.json()) == (200, expected_ok)

    database.init_db_pool(UNREACHABLE_DATABASE_URL, timeout=1.0)
    down = api_client.get("/api/v1/health")
    assert down.status_code == 503
    assert down.json() == {
        **expected_ok,
        "status": "degraded",
        "database": {"status": "error", "engine": "postgresql"},
    }
    assert "no-usar" not in down.text
    assert down.headers["X-Correlation-ID"]

    database.init_db_pool(pg_conninfo)
    recovered = api_client.get("/api/v1/health")
    assert (recovered.status_code, recovered.json()) == (200, expected_ok)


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


# --- 7. Errores de BD mapeados por los handlers globales ---------------------------


def _db_error_app() -> FastAPI:
    """App mínima con los handlers reales y SQL real (sin overrides ni mocks)."""
    app = FastAPI()
    register_exception_handlers(app)

    @app.middleware("http")
    async def _correlation(request, call_next):
        request.state.correlation_id = request.headers.get(
            "X-Correlation-ID", "corr-db"
        )
        response = await call_next(request)
        response.headers["X-Correlation-ID"] = request.state.correlation_id
        return response

    @app.post("/duplicado/{email}")
    def duplicate(email: str) -> dict:
        database.execute(
            "INSERT INTO public.users (email, password_hash) VALUES (%s, 'x')", (email,)
        )
        return {}

    @app.post("/estacion-inexistente")
    def missing_station() -> dict:
        database.execute(
            "INSERT INTO public.samples (station_id) VALUES (%s)", (uuid4(),)
        )
        return {}

    @app.get("/bd-caida")
    def unavailable() -> dict:
        database.fetch_one("SELECT 1")
        return {}

    return app


def test_handlers_mapean_restricciones_a_409_422_y_caida_a_503(
    create_pg_user, restore_pg_pool
):
    user = create_pg_user()
    client = TestClient(_db_error_app(), raise_server_exceptions=False)

    conflict = client.post(f"/duplicado/{user['email']}")
    assert conflict.status_code == 409
    assert conflict.json() == {
        "error": "Conflict",
        "message": "El recurso ya existe.",
        "details": {"code": "CONFLICT"},
        "correlation_id": "corr-db",
    }
    assert user["email"] not in conflict.text
    assert "users_email_key" not in conflict.text

    reference = client.post("/estacion-inexistente")
    assert reference.status_code == 422
    assert reference.json()["details"] == {"code": "INVALID_REFERENCE"}
    assert "samples" not in reference.text

    database.init_db_pool(UNREACHABLE_DATABASE_URL, timeout=1.0)
    down = client.get("/bd-caida")
    assert down.status_code == 503
    assert down.json()["error"] == "ServiceUnavailable"
    assert "no-usar" not in down.text
    _assert_correlation(down)


# --- 8. Contraseñas y JWT propio ---------------------------------------------------


def test_hash_password_scrypt_con_salt_aleatorio_y_limites():
    first = auth.hash_password("una-contrasena-larga-y-segura")
    second = auth.hash_password("una-contrasena-larga-y-segura")

    assert first != second
    assert first.split("$")[:4] == ["scrypt", "32768", "8", "1"]
    assert auth.verify_password("una-contrasena-larga-y-segura", first)
    assert not auth.verify_password("otra-contrasena", first)
    assert not auth.verify_password("una-contrasena-larga-y-segura", "malformado")
    assert not auth.verify_password("una-contrasena-larga-y-segura", "")
    # Parámetros abusivos en un hash almacenado no se ejecutan.
    abusive = "$".join(["scrypt", str(2**20), "8", "1", *first.split("$")[4:]])
    assert not auth.verify_password("una-contrasena-larga-y-segura", abusive)
    with pytest.raises(ValueError):
        auth.hash_password("")
    with pytest.raises(ValueError):
        auth.hash_password("x" * (auth.PASSWORD_MAX_LENGTH + 1))


def test_formato_scrypt_v1_desplegado_se_rechaza_hasta_confirmar_parametros():
    synthetic_v1 = "scrypt-v1$" + "A" * 24 + "$" + "B" * 88
    assert auth.verify_password("cualquier-contrasena", synthetic_v1) is False


def test_access_token_propio_tiene_claims_requeridos():
    user_id = uuid4()
    session_id = uuid4()
    token = auth.create_access_token(user_id, "a@b.cl", "supervisor", session_id)

    header = jwt.get_unverified_header(token)
    payload = auth.verify_jwt(token)

    assert header["alg"] == "HS256"
    assert payload["sub"] == str(user_id)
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
        (lambda: _signed_token(sid="no-es-uuid"), "INVALID_TOKEN"),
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
        "sid",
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


def test_codigo_del_nucleo_no_usa_esquema_heredado_ni_bypass():
    core = REPO_ROOT / "apps/api/app/core"
    source = "\n".join(path.read_text(encoding="utf-8") for path in core.glob("*.py"))
    for legacy in (
        "auth.users",
        "auth.refresh_sessions",
        "token_hash",
        "revoked_at",
        "last_login_at",
        "ST_AsGeoJSON",
        "PYTEST_CURRENT_TEST",
        "11111111-1111-1111-1111-111111111111",
    ):
        assert legacy not in source, legacy
    assert not (REPO_ROOT / "database/migrations/041_own_auth_and_fixes.sql").exists()


# --- 9. Formato uniforme de errores HTTP -------------------------------------------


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


# --- 10. Configuración sin Supabase ------------------------------------------------


def test_settings_funciona_sin_variables_de_supabase(monkeypatch):
    for name in ("SUPABASE_URL", "SUPABASE_KEY", "SUPABASE_JWT_SECRET"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("JWT_SECRET", "secreto-de-prueba-de-al-menos-32-caracteres")

    cfg = Settings(_env_file=None)

    assert cfg.supabase_url is None and cfg.supabase_key is None
    assert cfg.jwt_issuer == "aquabloom-sur"
    assert cfg.access_token_ttl_seconds == 1200
    assert cfg.refresh_token_ttl_seconds == 604800


def test_allow_registration_es_false_por_defecto_y_solo_se_habilita_por_env(
    monkeypatch,
):
    monkeypatch.setenv("JWT_SECRET", "secreto-de-prueba-de-al-menos-32-caracteres")
    monkeypatch.delenv("ALLOW_REGISTRATION", raising=False)
    assert Settings(_env_file=None).allow_registration is False

    monkeypatch.setenv("ALLOW_REGISTRATION", "true")
    assert Settings(_env_file=None).allow_registration is True

    monkeypatch.setenv("ALLOW_REGISTRATION", "false")
    assert Settings(_env_file=None).allow_registration is False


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
        "from apps.api.app.core.database import verify_schema_preconditions\n"
        "with TestClient(app) as c:\n"
        "    r = c.get('/api/v1/health')\n"
        "    print(r.status_code, r.json()['database']['engine'],"
        " verify_schema_preconditions()['status'])\n"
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
    assert result.stdout.strip().splitlines()[-1] == "200 postgresql ok"
