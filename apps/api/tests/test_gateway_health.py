"""Pruebas de integración de salud por dependencia en el Gateway sobre PostgreSQL real."""

from __future__ import annotations

import os
from collections.abc import Callable, Generator

import httpx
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
    get_health_http_client_factory,
)
from apps.api.app.main import app as core_app

pytest_plugins = ("apps.api.tests.pg_fixtures",)


@pytest.fixture
def gateway_health_client(
    api_client: TestClient,
) -> Generator[Callable[..., TestClient], None, None]:
    """Usa el `api_client` real contra PostgreSQL y permite stubs HTTP para microservicios."""
    previous_overrides = dict(core_app.dependency_overrides)

    def _configure(
        *,
        handler: Callable[[httpx.Request], httpx.Response],
    ) -> TestClient:
        transport = httpx.MockTransport(handler)

        def _stub_client_factory(timeout_seconds: float) -> httpx.AsyncClient:
            return httpx.AsyncClient(
                timeout=timeout_seconds,
                transport=transport,
            )

        core_app.dependency_overrides[get_health_http_client_factory] = (
            lambda: _stub_client_factory
        )
        return api_client

    try:
        yield _configure
    finally:
        core_app.dependency_overrides.clear()
        core_app.dependency_overrides.update(previous_overrides)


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
        GatewayDependenciesStatus(
            core_database="ok",
            satellite="ok",
            scientific="ok",
            satellite_estimation_worker="ok",
        )

    with pytest.raises(ValidationError):
        GatewayStatusResponse(
            status="ok",
            revision="test-commit",
            dependencies=GatewayDependenciesStatus(
                core_database="ok",
                satellite="ok",
                scientific="ok",
            ),
            unexpected="forbidden",
        )


def test_gateway_health_ok_when_all_pilot_dependencies_respond(
    gateway_health_client,
):
    received_headers: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        received_headers[request.url.path] = request.headers.get(
            "X-Correlation-ID"
        )
        if request.url.path == "/health":
            return httpx.Response(
                200,
                json={"service": "aquabloom-satellite", "status": "ok"},
            )
        if request.url.path == "/api/v1/health":
            return httpx.Response(
                200,
                json={"service": "AquaBloom Sur Scientific API", "status": "ok"},
            )
        return httpx.Response(404)

    client = gateway_health_client(handler=handler)
    response = client.get(
        "/api/v1/health/dependencies",
        headers={"X-Correlation-ID": "corr-s3-28-ok"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["service"] == "AquaBloom Sur"
    assert data["version"] == "v1"
    assert data["status"] == "ok"
    assert data["database"] == {"status": "ok", "engine": "postgresql"}
    assert data["unhealthy_dependencies"] == []
    assert data["dependencies"]["database"]["healthy"] is True
    assert data["dependencies"]["satellite"]["healthy"] is True
    assert data["dependencies"]["satellite"]["http_status"] == 200
    assert data["dependencies"]["scientific"]["healthy"] is True
    assert data["dependencies"]["scientific"]["http_status"] == 200
    assert received_headers == {
        "/health": "corr-s3-28-ok",
        "/api/v1/health": "corr-s3-28-ok",
    }


def test_gateway_health_reports_only_satellite_when_satellite_is_down(
    gateway_health_client,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path == "/api/v1/health":
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(404)

    client = gateway_health_client(handler=handler)
    response = client.get("/api/v1/health/dependencies")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["unhealthy_dependencies"] == ["satellite"]
    assert data["dependencies"]["database"]["healthy"] is True
    assert data["dependencies"]["scientific"]["healthy"] is True
    assert data["dependencies"]["satellite"]["healthy"] is False
    assert data["dependencies"]["satellite"]["status"] == "error"
    assert "conexión" in data["dependencies"]["satellite"]["detail"]


def test_gateway_health_reports_only_scientific_on_timeout(
    gateway_health_client,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/api/v1/health":
            raise httpx.ReadTimeout("read timed out", request=request)
        return httpx.Response(404)

    client = gateway_health_client(handler=handler)
    response = client.get("/api/v1/health/dependencies")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["unhealthy_dependencies"] == ["scientific"]
    assert data["dependencies"]["database"]["healthy"] is True
    assert data["dependencies"]["satellite"]["healthy"] is True
    assert data["dependencies"]["scientific"]["healthy"] is False
    assert data["dependencies"]["scientific"]["status"] == "error"
    assert "espera" in data["dependencies"]["scientific"]["detail"]


def test_gateway_health_reports_only_database_when_postgres_fails(
    gateway_health_client,
    restore_pg_pool,
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "ok"})

    unreachable_dsn = (
        "postgresql://aquabloom:secreto_pg_no_exponer@127.0.0.1:1/"
        "aquabloom?connect_timeout=1"
    )
    database.close_db_pool()
    try:
        database.init_db_pool(unreachable_dsn)
    except database.DatabaseUnavailableError:
        pass

    client = gateway_health_client(handler=handler)
    response = client.get("/api/v1/health/dependencies")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["unhealthy_dependencies"] == ["database"]
    assert data["database"]["status"] == "error"
    assert data["dependencies"]["database"]["healthy"] is False
    assert data["dependencies"]["satellite"]["healthy"] is True
    assert data["dependencies"]["scientific"]["healthy"] is True
    assert "secreto_pg_no_exponer" not in response.text
    assert "127.0.0.1:1" not in response.text


def test_gateway_health_handles_invalid_json_and_multiple_failures(
    gateway_health_client,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, text="not-json")
        if request.url.path == "/api/v1/health":
            return httpx.Response(503, json={"detail": "overloaded"})
        return httpx.Response(404)

    client = gateway_health_client(handler=handler)
    response = client.get("/api/v1/health/dependencies")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["unhealthy_dependencies"] == ["satellite", "scientific"]
    assert data["dependencies"]["database"]["healthy"] is True
    assert data["dependencies"]["satellite"]["status"] == "error"
    assert data["dependencies"]["satellite"]["healthy"] is False
    assert data["dependencies"]["scientific"]["status"] == "error"
    assert data["dependencies"]["scientific"]["http_status"] == 503


def test_gateway_health_does_not_leak_internal_urls_or_secrets(
    gateway_health_client,
):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            f"failed to connect to {request.url}",
            request=request,
        )

    client = gateway_health_client(handler=handler)
    response = client.get("/api/v1/health/dependencies")

    assert response.status_code == 200
    raw_body = response.text
    sensitive_values = [
        os.environ.get("TEST_DATABASE_URL", ""),
        os.environ.get("DATABASE_URL", ""),
        settings.satellite_service_url,
        settings.scientific_service_url,
        settings.jwt_secret.get_secret_value(),
    ]
    if settings.internal_service_token is not None:
        sensitive_values.append(
            settings.internal_service_token.get_secret_value()
        )

    for value in sensitive_values:
        if value:
            assert value not in raw_body
