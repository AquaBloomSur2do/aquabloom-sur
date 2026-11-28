"""Pruebas HTTP de salud por dependencia en el Gateway (S3-28)."""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from apps.api.app import main as api_main
from apps.api.app.core.config import settings
from apps.api.app.gateway import health_gateway
from apps.api.app.main import app

client = TestClient(app)


def _patch_health_dependencies(
    monkeypatch: pytest.MonkeyPatch,
    *,
    db_checker=None,
    handler,
) -> None:
    monkeypatch.setattr(
        settings,
        "satellite_service_url",
        "http://satellite:8002",
    )
    monkeypatch.setattr(
        settings,
        "scientific_service_url",
        "http://scientific:8003",
    )

    effective_checker = (
        (lambda: {"status": "ok", "connection": "successful"})
        if db_checker is None
        else db_checker
    )
    monkeypatch.setattr(
        api_main,
        "check_supabase_connection",
        effective_checker,
    )

    transport = httpx.MockTransport(handler)
    original_async_client = httpx.AsyncClient

    def _mock_async_client(*args, **kwargs):
        kwargs["transport"] = transport
        return original_async_client(*args, **kwargs)

    monkeypatch.setattr(health_gateway.httpx, "AsyncClient", _mock_async_client)


def test_gateway_health_ok_when_all_pilot_dependencies_respond(
    monkeypatch: pytest.MonkeyPatch,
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

    _patch_health_dependencies(monkeypatch, handler=handler)

    response = client.get(
        "/api/v1/health",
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
    monkeypatch: pytest.MonkeyPatch,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            raise httpx.ConnectError("connection refused", request=request)
        if request.url.path == "/api/v1/health":
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(404)

    _patch_health_dependencies(monkeypatch, handler=handler)

    response = client.get("/api/v1/health")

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
    monkeypatch: pytest.MonkeyPatch,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/api/v1/health":
            raise httpx.ReadTimeout("read timed out", request=request)
        return httpx.Response(404)

    _patch_health_dependencies(monkeypatch, handler=handler)

    response = client.get("/api/v1/health")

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
    monkeypatch: pytest.MonkeyPatch,
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "ok"})

    _patch_health_dependencies(
        monkeypatch,
        db_checker=lambda: {
            "status": "error",
            "detail": "Fallo de red o permisos insuficientes.",
        },
        handler=handler,
    )

    response = client.get("/api/v1/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["unhealthy_dependencies"] == ["database"]
    assert data["database"]["status"] == "error"
    assert data["dependencies"]["database"]["healthy"] is False
    assert data["dependencies"]["satellite"]["healthy"] is True
    assert data["dependencies"]["scientific"]["healthy"] is True


def test_gateway_health_handles_unexpected_db_exception_and_invalid_json(
    monkeypatch: pytest.MonkeyPatch,
):
    def failing_db_checker() -> dict:
        raise RuntimeError("socket closed")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, text="not-json")
        if request.url.path == "/api/v1/health":
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(404)

    _patch_health_dependencies(
        monkeypatch,
        db_checker=failing_db_checker,
        handler=handler,
    )

    response = client.get("/api/v1/health")

    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "degraded"
    assert data["unhealthy_dependencies"] == ["database", "satellite"]
    assert data["dependencies"]["scientific"]["healthy"] is True
    assert "socket closed" not in response.text


def test_gateway_health_reports_multiple_failures_and_degraded_payload(
    monkeypatch: pytest.MonkeyPatch,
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

    _patch_health_dependencies(monkeypatch, handler=handler)

    response = client.get("/api/v1/health")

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
    monkeypatch: pytest.MonkeyPatch,
):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(
            f"failed to connect to {request.url}",
            request=request,
        )

    _patch_health_dependencies(monkeypatch, handler=handler)

    response = client.get("/api/v1/health")

    assert response.status_code == 200
    raw_body = response.text
    sensitive_values = [
        settings.satellite_service_url,
        settings.scientific_service_url,
        settings.supabase_url,
        settings.supabase_key.get_secret_value(),
    ]
    if settings.internal_service_token is not None:
        sensitive_values.append(
            settings.internal_service_token.get_secret_value()
        )
    if settings.supabase_jwt_secret is not None:
        sensitive_values.append(settings.supabase_jwt_secret.get_secret_value())

    for value in sensitive_values:
        if value:
            assert value not in raw_body



