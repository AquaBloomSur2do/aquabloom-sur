"""Pruebas de límites y tiempos del Gateway (S3-52).

Verifica que una dependencia lenta responde dentro del límite configurado con
un error controlado (HTTP 504 GatewayTimeout) y correlacionable mediante
``X-Correlation-ID`` (cabecera, cuerpo y log), así como el límite máximo de
tamaño de solicitud (HTTP 413 PayloadTooLarge) y la validación de configuración
al arranque en staging.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest
from fastapi.testclient import TestClient

from apps.api.app.core.config import Settings, StartupConfigurationError
from apps.api.app.gateway import controller_gateway, service_gateway
from apps.api.app.main import app

client = TestClient(app)


class _DelayHandler(BaseHTTPRequestHandler):
    delay_seconds: float = 0.0

    def do_GET(self) -> None:  
        time.sleep(self.delay_seconds)
        body = b'{"status":"slow-ok"}'
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except OSError:
            pass

    def log_message(self, format: str, *args) -> None:  
        return None


def _start_delayed_upstream(delay_seconds: float):
    handler_cls = type(
        "ConfiguredDelayHandler",
        (_DelayHandler,),
        {"delay_seconds": delay_seconds},
    )
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


def test_real_slow_http_dependency_times_out_within_limit_and_correlates(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
):
    caplog.set_level(logging.WARNING, logger="apps.api.app.gateway.service_gateway")
    server, upstream_url = _start_delayed_upstream(delay_seconds=1.2)
    try:
        monkeypatch.setattr(
            controller_gateway.settings,
            "satellite_service_url",
            upstream_url,
        )
        monkeypatch.setattr(
            service_gateway.settings,
            "gateway_upstream_timeout_seconds",
            0.2,
        )
        monkeypatch.setattr(
            service_gateway.settings,
            "gateway_connect_timeout_seconds",
            0.2,
        )

        started = time.perf_counter()
        response = client.get(
            "/api/v1/satellite/slow-endpoint",
            headers={"X-Correlation-ID": "trace-slow-real-52"},
        )
        elapsed = time.perf_counter() - started
    finally:
        server.shutdown()
        server.server_close()

    assert elapsed < 0.9
    assert response.status_code == 504
    assert response.headers["x-correlation-id"] == "trace-slow-real-52"
    assert response.json() == {
        "error": "GatewayTimeout",
        "message": "La dependencia excedió el tiempo límite configurado.",
        "details": {
            "timeout_seconds": 0.2,
            "correlation_id": "trace-slow-real-52",
        },
    }
    assert upstream_url not in response.text
    assert any(
        getattr(record, "correlation_id", None) == "trace-slow-real-52"
        and getattr(record, "timeout_seconds", None) == 0.2
        for record in caplog.records
    )


def test_real_http_dependency_within_limit_succeeds(
    monkeypatch: pytest.MonkeyPatch,
):
    server, upstream_url = _start_delayed_upstream(delay_seconds=0.05)
    try:
        monkeypatch.setattr(
            controller_gateway.settings,
            "scientific_service_url",
            upstream_url,
        )
        monkeypatch.setattr(
            service_gateway.settings,
            "gateway_upstream_timeout_seconds",
            1.0,
        )
        monkeypatch.setattr(
            service_gateway.settings,
            "gateway_connect_timeout_seconds",
            0.5,
        )

        response = client.get(
            "/api/v1/scientific/fast-endpoint",
            headers={"X-Correlation-ID": "trace-fast-52"},
        )
    finally:
        server.shutdown()
        server.server_close()

    assert response.status_code == 200
    assert response.headers["x-correlation-id"] == "trace-fast-52"
    assert response.json() == {"status": "slow-ok"}


@pytest.mark.parametrize(
    ("prefix", "url_setting"),
    [
        ("satellite", "satellite_service_url"),
        ("scientific", "scientific_service_url"),
    ],
)
@pytest.mark.parametrize("incoming_correlation_id", ["trace-timeout-1", None])
def test_slow_upstream_async_timeout_returns_504_with_correlation(
    monkeypatch: pytest.MonkeyPatch,
    prefix: str,
    url_setting: str,
    incoming_correlation_id: str | None,
):
    class SlowAsyncClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return None

        async def request(self, method, url, headers, content):
            await asyncio.sleep(0.5)
            return httpx.Response(200, content=b"late")

    monkeypatch.setattr(service_gateway.httpx, "AsyncClient", SlowAsyncClient)
    monkeypatch.setattr(
        controller_gateway.settings,
        url_setting,
        f"https://{prefix}.example.test",
    )
    monkeypatch.setattr(
        service_gateway.settings,
        "gateway_upstream_timeout_seconds",
        0.05,
    )
    monkeypatch.setattr(
        service_gateway.settings,
        "gateway_connect_timeout_seconds",
        0.05,
    )

    headers = {}
    if incoming_correlation_id is not None:
        headers["X-Correlation-ID"] = incoming_correlation_id

    started = time.perf_counter()
    response = client.get(f"/api/v1/{prefix}/status", headers=headers)
    elapsed = time.perf_counter() - started

    assert elapsed < 0.4
    assert response.status_code == 504
    correlation_id = response.headers["x-correlation-id"]
    if incoming_correlation_id is not None:
        assert correlation_id == incoming_correlation_id
    else:
        uuid.UUID(correlation_id)

    payload = response.json()
    assert payload["error"] == "GatewayTimeout"
    assert payload["details"]["timeout_seconds"] == 0.05
    assert payload["details"]["correlation_id"] == correlation_id


def test_request_exceeding_max_body_limit_returns_413_without_calling_upstream(
    monkeypatch: pytest.MonkeyPatch,
):
    called = False

    class GuardAsyncClient:
        async def __aenter__(self):
            nonlocal called
            called = True
            return self

        async def __aexit__(self, exc_type, exc_value, traceback):
            return None

        async def request(self, method, url, headers, content):
            return httpx.Response(200)

    monkeypatch.setattr(service_gateway.httpx, "AsyncClient", GuardAsyncClient)
    monkeypatch.setattr(
        service_gateway.settings,
        "gateway_max_request_body_bytes",
        16,
    )

    response = client.post(
        "/api/v1/satellite/jobs",
        headers={"X-Correlation-ID": "trace-oversize-52"},
        content=b"x" * 64,
    )

    assert called is False
    assert response.status_code == 413
    assert response.headers["x-correlation-id"] == "trace-oversize-52"
    assert response.json() == {
        "error": "PayloadTooLarge",
        "message": (
            "El cuerpo de la solicitud excede el límite configurado en el Gateway."
        ),
        "details": {
            "max_body_bytes": 16,
            "correlation_id": "trace-oversize-52",
        },
    }


@pytest.mark.parametrize(
    ("overrides", "expected_var"),
    [
        ({"gateway_upstream_timeout_seconds": 0}, "GATEWAY_UPSTREAM_TIMEOUT_SECONDS"),
        (
            {"gateway_connect_timeout_seconds": 0},
            "GATEWAY_CONNECT_TIMEOUT_SECONDS",
        ),
        (
            {
                "gateway_upstream_timeout_seconds": 2.0,
                "gateway_connect_timeout_seconds": 5.0,
            },
            "GATEWAY_CONNECT_TIMEOUT_SECONDS",
        ),
        ({"gateway_max_request_body_bytes": 0}, "GATEWAY_MAX_REQUEST_BODY_BYTES"),
    ],
)
def test_staging_startup_rejects_invalid_gateway_limits(
    overrides: dict,
    expected_var: str,
):
    base_kwargs = {
        "environment": "staging",
        "supabase_url": "https://example.supabase.co",
        "supabase_key": "test-staging-key",
        "satellite_service_url": "http://satellite:8002",
        "scientific_service_url": "http://scientific:8003",
        **overrides,
    }

    with pytest.raises(StartupConfigurationError) as exc_info:
        Settings(**base_kwargs)

    assert any(issue.variable == expected_var for issue in exc_info.value.issues)
