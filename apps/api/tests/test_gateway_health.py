"""Pruebas HTTP aisladas de salud por dependencia en el Gateway (S3-28)."""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import ExitStack
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from apps.api.app.core.config import Settings
from apps.api.app.gateway.health_gateway import (
    DependencyHealth,
    GatewayHealthResponse,
    get_database_health_checker,
    get_health_http_client_factory,
    get_health_settings,
)
from apps.api.app.main import app as core_app


def _build_test_settings() -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        supabase_url="https://internal-project.supabase.co",
        supabase_key="super-secret-supabase-key",
        supabase_jwt_secret="super-secret-jwt-value",
        internal_service_token="super-secret-internal-token",
        satellite_service_url="http://satellite:8002",
        scientific_service_url="http://scientific:8003",
    )


@pytest.fixture
def gateway_health_client() -> Generator[Callable[..., TestClient], None, None]:
    """Crea TestClient sobre Core con overrides aislados y limpieza garantizada."""
    previous_overrides = dict(core_app.dependency_overrides)
    with ExitStack() as stack:

        def _make_client(
            *,
            handler: Callable[[httpx.Request], httpx.Response],
            db_checker: Callable[[], dict[str, Any]] | None = None,
            config: Settings | None = None,
        ) -> TestClient:
            active_config = (
                _build_test_settings() if config is None else config
            )
            effective_checker = (
                (lambda: {"status": "ok", "connection": "successful"})
                if db_checker is None
                else db_checker
            )
            transport = httpx.MockTransport(handler)

            def _mock_client_factory(timeout_seconds: float) -> httpx.AsyncClient:
                return httpx.AsyncClient(
                    timeout=timeout_seconds,
                    transport=transport,
                )

            core_app.dependency_overrides[get_health_settings] = (
                lambda: active_config
            )
            core_app.dependency_overrides[get_database_health_checker] = (
                lambda: effective_checker
            )
            core_app.dependency_overrides[get_health_http_client_factory] = (
                lambda: _mock_client_factory
            )
            return stack.enter_context(TestClient(core_app))

        try:
            yield _make_client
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
    assert data["database"] == {"status": "ok", "connection": "successful"}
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


def test_gateway_health_reports_only_database_when_supabase_fails(
    gateway_health_client,
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "ok"})

    client = gateway_health_client(
        db_checker=lambda: {
            "status": "error",
            "detail": "Fallo de red o permisos insuficientes.",
        },
        handler=handler,
    )
    response = client.get("/api/v1/health/dependencies")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["unhealthy_dependencies"] == ["database"]
    assert data["database"]["status"] == "error"
    assert data["dependencies"]["database"]["healthy"] is False
    assert data["dependencies"]["satellite"]["healthy"] is True
    assert data["dependencies"]["scientific"]["healthy"] is True


def test_gateway_health_handles_unexpected_db_exception_and_invalid_json(
    gateway_health_client,
):
    def failing_db_checker() -> dict[str, Any]:
        raise RuntimeError("socket closed")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, text="not-json")
        if request.url.path == "/api/v1/health":
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(404)

    client = gateway_health_client(
        db_checker=failing_db_checker,
        handler=handler,
    )
    response = client.get("/api/v1/health/dependencies")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["unhealthy_dependencies"] == ["database", "satellite"]
    assert data["dependencies"]["scientific"]["healthy"] is True
    assert "socket closed" not in response.text


def test_gateway_health_reports_multiple_failures_and_degraded_payload(
    gateway_health_client,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(
                200,
                json={"status": "degraded", "queue": "disconnected"},
            )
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
    assert data["dependencies"]["satellite"]["status"] == "degraded"
    assert data["dependencies"]["satellite"]["healthy"] is False
    assert data["dependencies"]["scientific"]["status"] == "error"
    assert data["dependencies"]["scientific"]["http_status"] == 503


def test_gateway_health_does_not_leak_internal_urls_or_secrets(
    gateway_health_client,
):
    test_settings = _build_test_settings()

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            f"failed to connect to {request.url}",
            request=request,
        )

    client = gateway_health_client(handler=handler, config=test_settings)
    response = client.get("/api/v1/health/dependencies")

    assert response.status_code == 200
    raw_body = response.text
    sensitive_values = [
        test_settings.satellite_service_url,
        test_settings.scientific_service_url,
        test_settings.supabase_url,
        test_settings.supabase_key.get_secret_value(),
        test_settings.internal_service_token.get_secret_value(),
        test_settings.supabase_jwt_secret.get_secret_value(),
    ]

    for value in sensitive_values:
        assert value not in raw_body
