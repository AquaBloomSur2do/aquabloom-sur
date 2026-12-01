"""Pruebas de integración real contra PostgreSQL 17.12 para salud y permisos del Gateway."""

from __future__ import annotations

import os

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


def test_gateway_health_dependencies_reports_real_postgres_ok_without_leaks(
    api_client,
):
    response = api_client.get(
        "/api/v1/health/dependencies",
        headers={"X-Correlation-ID": "corr-deps-pg-ok"},
    )

    assert response.status_code == 200
    assert response.headers["X-Correlation-ID"] == "corr-deps-pg-ok"
    data = response.json()
    assert data["service"] == "AquaBloom Sur"
    assert data["version"] == "v1"
    assert data["database"] == {
        "status": "ok",
        "engine": "postgresql",
    }
    assert data["dependencies"]["database"] == {
        "status": "ok",
        "healthy": True,
        "detail": "Base de datos operativa.",
        "http_status": None,
    }
    assert "database" not in data["unhealthy_dependencies"]

    raw_body = response.text
    sensitive_candidates = [
        os.environ.get("TEST_DATABASE_URL", ""),
        os.environ.get("DATABASE_URL", ""),
        settings.jwt_secret.get_secret_value(),
        settings.satellite_service_url,
        settings.scientific_service_url,
    ]
    for secret in sensitive_candidates:
        if secret:
            assert secret not in raw_body


def test_gateway_health_dependencies_degraded_when_postgres_unreachable(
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

    response = api_client.get(
        "/api/v1/health/dependencies",
        headers={"X-Correlation-ID": "corr-deps-pg-down"},
    )

    assert response.status_code == 200
    assert response.headers["X-Correlation-ID"] == "corr-deps-pg-down"
    data = response.json()
    assert data["status"] == "degraded"
    assert data["database"]["status"] == "error"
    assert "database" in data["unhealthy_dependencies"]
    assert data["dependencies"]["database"]["healthy"] is False
    assert data["dependencies"]["database"]["status"] == "error"
    assert "secreto_pg_no_exponer" not in response.text
    assert "127.0.0.1:1" not in response.text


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
