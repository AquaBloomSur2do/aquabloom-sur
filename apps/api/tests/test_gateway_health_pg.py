"""Pruebas de integración real contra PostgreSQL 17.12 para salud y permisos del Gateway."""

from __future__ import annotations

import time
from uuid import uuid4

import jwt
import pytest

from apps.api.app.core import database
from apps.api.app.core.config import settings

pytest_plugins = ("apps.api.tests.pg_fixtures",)


def test_liveness_and_postgres_health_real(api_client):
    live_response = api_client.get(
        "/health/live",
        headers={"X-Correlation-ID": "corr-live-pg"},
    )
    assert live_response.status_code == 200
    assert live_response.headers["X-Correlation-ID"] == "corr-live-pg"
    assert live_response.json() == {
        "status": "ok",
        "service": "AquaBloom Sur",
    }

    health_response = api_client.get(
        "/api/v1/health",
        headers={"X-Correlation-ID": "corr-health-pg"},
    )
    assert health_response.status_code == 200
    assert health_response.headers["X-Correlation-ID"] == "corr-health-pg"
    health_data = health_response.json()
    assert health_data["service"] == "AquaBloom Sur"
    assert health_data["version"] == "v1"
    assert health_data["status"] == "ok"
    assert health_data["database"] == {
        "status": "ok",
        "engine": "postgresql",
    }


def test_gateway_health_requires_bearer_token_and_active_session(
    api_client,
    create_pg_user,
    create_pg_session,
):
    unauthenticated = api_client.get(
        "/api/v1/gateway/health",
        headers={"X-Correlation-ID": "corr-gw-health-401"},
    )
    assert unauthenticated.status_code == 401
    assert unauthenticated.headers["WWW-Authenticate"] == "Bearer"
    assert unauthenticated.headers["X-Correlation-ID"] == "corr-gw-health-401"

    user = create_pg_user(role="auditor")
    session = create_pg_session(user)
    database.execute(
        "DELETE FROM public.auth_sessions WHERE user_id = %s",
        (user["id"],),
    )

    revoked = api_client.get(
        "/api/v1/gateway/health",
        headers=session["headers"],
    )
    assert revoked.status_code == 401


def test_gateway_health_returns_200_with_no_store_when_all_dependencies_ok(
    api_client,
    create_pg_user,
    create_pg_session,
):
    admin = create_pg_user(role="administrador")
    session = create_pg_session(admin)
    client = api_client

    response = client.get(
        "/api/v1/gateway/health",
        headers={
            **session["headers"],
            "X-Correlation-ID": "corr-gw-health-200",
        },
    )

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Correlation-ID"] == "corr-gw-health-200"
    assert response.json() == {
        "status": "ok",
        "revision": settings.deployed_commit,
        "dependencies": {
            "core_database": "ok",
        },
    }


def test_gateway_health_returns_503_without_leaking_dsn_when_postgres_unreachable(
    api_client,
    create_pg_user,
    create_pg_session,
    restore_pg_pool,
):
    admin = create_pg_user(role="administrador")
    session = create_pg_session(admin)
    client = api_client

    unreachable_dsn = (
        "postgresql://aquabloom:secreto_pg_no_exponer@127.0.0.1:1/"
        "aquabloom?connect_timeout=1"
    )
    database.close_db_pool()
    try:
        database.init_db_pool(unreachable_dsn)
    except database.DatabaseUnavailableError:
        pass

    started_at = time.perf_counter()
    response = client.get(
        "/api/v1/gateway/health",
        headers={
            **session["headers"],
            "X-Correlation-ID": "corr-gw-health-503-pg",
        },
    )
    elapsed = time.perf_counter() - started_at

    assert elapsed < 7.0, (
        f"El 503 tardó {elapsed:.2f}s; debe evitar el doble timeout contra el pool (< 7s)."
    )
    assert response.status_code == 503
    assert response.headers["Cache-Control"] == "no-store"
    assert response.headers["X-Correlation-ID"] == "corr-gw-health-503-pg"
    assert response.json() == {
        "status": "degraded",
        "revision": settings.deployed_commit,
        "dependencies": {
            "core_database": "error",
        },
    }
    assert "secreto_pg_no_exponer" not in response.text
    assert "127.0.0.1:1" not in response.text


def test_gateway_health_rejects_missing_or_invalid_jwt_with_401_even_when_postgres_unreachable(
    api_client,
    restore_pg_pool,
):
    unreachable_dsn = (
        "postgresql://aquabloom:secreto_pg_no_exponer@127.0.0.1:1/"
        "aquabloom?connect_timeout=1"
    )
    database.close_db_pool()
    try:
        database.init_db_pool(unreachable_dsn)
    except database.DatabaseUnavailableError:
        pass

    missing_token = api_client.get("/api/v1/gateway/health")
    assert missing_token.status_code == 401
    assert missing_token.headers["WWW-Authenticate"] == "Bearer"

    malformed_token = api_client.get(
        "/api/v1/gateway/health",
        headers={"Authorization": "Bearer token-malformado"},
    )
    assert malformed_token.status_code == 401
    assert malformed_token.headers["WWW-Authenticate"] == "Bearer"

    forged_token = jwt.encode(
        {
            "sub": str(uuid4()),
            "aud": "aquabloom-api",
            "iss": "aquabloom-sur",
            "exp": int(time.time()) + 300,
        },
        "otro-secreto-no-valido-de-al-menos-32-caracteres",
        algorithm="HS256",
    )
    invalid_sig = api_client.get(
        "/api/v1/gateway/health",
        headers={"Authorization": f"Bearer {forged_token}"},
    )
    assert invalid_sig.status_code == 401
    assert invalid_sig.headers["WWW-Authenticate"] == "Bearer"


@pytest.mark.parametrize("non_admin_role", ["auditor", "investigador", "supervisor"])
def test_permission_endpoint_rejects_non_admin_roles_in_postgres(
    api_client,
    create_pg_user,
    create_pg_session,
    non_admin_role: str,
):
    unauthenticated = api_client.get("/api/test-permission")
    assert unauthenticated.status_code == 401

    user = create_pg_user(role=non_admin_role)
    session = create_pg_session(user)

    forbidden = api_client.get(
        "/api/test-permission",
        headers={
            **session["headers"],
            "X-Correlation-ID": f"corr-perm-{non_admin_role}",
        },
    )
    assert forbidden.status_code == 403
    assert forbidden.headers["X-Correlation-ID"] == f"corr-perm-{non_admin_role}"


def test_permission_endpoint_allows_admin_and_reflects_live_role_changes(
    api_client,
    create_pg_user,
    create_pg_session,
):
    admin = create_pg_user(role="administrador")
    session = create_pg_session(admin)

    allowed = api_client.get(
        "/api/test-permission",
        headers={
            **session["headers"],
            "X-Correlation-ID": "corr-perm-admin-ok",
        },
    )
    assert allowed.status_code == 200
    assert allowed.headers["X-Correlation-ID"] == "corr-perm-admin-ok"
    assert allowed.json() == {
        "message": "Acceso permitido. Tienes el rol correcto."
    }

    database.execute(
        "UPDATE public.users SET role = 'auditor' WHERE id = %s",
        (admin["id"],),
    )

    revoked = api_client.get("/api/test-permission", headers=session["headers"])
    assert revoked.status_code == 403
