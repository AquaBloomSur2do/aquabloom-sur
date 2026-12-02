"""`GET /api/v1/health/dependencies` (S3-28): salud de la API y de PostgreSQL."""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from apps.api.app.core import database
from apps.api.app.core.config import settings
from apps.api.app.gateway.health_gateway import (
    DependencyHealth,
    GatewayDependenciesStatus,
    GatewayHealthResponse,
    GatewayStatusResponse,
)

pytest_plugins = ("apps.api.tests.pg_fixtures",)


def test_health_models_forbid_extra_fields():
    with pytest.raises(ValidationError):
        DependencyHealth(
            status="ok",
            healthy=True,
            detail="Operativo.",
            unexpected="forbidden",
        )

    with pytest.raises(ValidationError):
        GatewayHealthResponse(
            service="AquaBloom Sur",
            version="v1",
            commit="test-commit",
            status="ok",
            database={"status": "ok"},
            dependencies={},
            unhealthy_dependencies=[],
            extra_field="forbidden",
        )

    with pytest.raises(ValidationError):
        GatewayDependenciesStatus(core_database="ok", satellite="ok")

    with pytest.raises(ValidationError):
        GatewayStatusResponse(
            status="ok",
            revision="test-commit",
            dependencies=GatewayDependenciesStatus(core_database="ok"),
            unexpected="forbidden",
        )


def test_health_dependencies_ok_with_postgres(api_client: TestClient):
    response = api_client.get(
        "/api/v1/health/dependencies",
        headers={"X-Correlation-ID": "corr-s3-28-ok"},
    )

    assert response.status_code == 200
    assert response.headers["x-correlation-id"] == "corr-s3-28-ok"
    data = response.json()
    assert data["service"] == "AquaBloom Sur"
    assert data["version"] == "v1"
    assert data["status"] == "ok"
    assert data["database"] == {"status": "ok", "engine": "postgresql"}
    assert data["unhealthy_dependencies"] == []
    assert set(data["dependencies"]) == {"database"}
    assert data["dependencies"]["database"]["healthy"] is True


def test_health_dependencies_degraded_when_postgres_fails(
    api_client: TestClient,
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

    response = api_client.get("/api/v1/health/dependencies")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["unhealthy_dependencies"] == ["database"]
    assert data["database"]["status"] == "error"
    assert data["dependencies"]["database"]["healthy"] is False
    assert "secreto_pg_no_exponer" not in response.text
    assert "127.0.0.1:1" not in response.text


def test_health_dependencies_does_not_leak_secrets(api_client: TestClient):
    response = api_client.get("/api/v1/health/dependencies")

    assert response.status_code == 200
    sensitive_values = [
        os.environ.get("TEST_DATABASE_URL", ""),
        os.environ.get("DATABASE_URL", ""),
        settings.jwt_secret.get_secret_value(),
    ]
    if settings.internal_service_token is not None:
        sensitive_values.append(settings.internal_service_token.get_secret_value())

    for value in sensitive_values:
        if value:
            assert value not in response.text
