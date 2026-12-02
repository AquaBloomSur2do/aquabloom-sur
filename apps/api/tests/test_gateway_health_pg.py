"""Pruebas de integración real contra PostgreSQL 17.12 para salud y permisos del Gateway."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Generator
from uuid import uuid4

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database
from apps.api.app.core.config import settings
from apps.api.app.gateway.health_gateway import get_health_http_client_factory
from apps.api.app.main import app as core_app

pytest_plugins = ("apps.api.tests.pg_fixtures",)


@pytest.fixture
def gateway_stub_client(
    api_client: TestClient,
) -> Generator[Callable[..., TestClient], None, None]:
    """Usa `api_client` sobre PostgreSQL real con stubs HTTP opcionales para microservicios."""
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
    gateway_stub_client,
    create_pg_user,
    create_pg_session,
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/api/v1/health":
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(404)

    admin = create_pg_user(role="administrador")
    session = create_pg_session(admin)
    client = gateway_stub_client(handler=handler)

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
            "satellite": "ok",
            "scientific": "ok",
        },
    }


def test_gateway_health_returns_503_without_leaking_dsn_when_postgres_unreachable(
    gateway_stub_client,
    create_pg_user,
    create_pg_session,
    restore_pg_pool,
):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "ok"})

    admin = create_pg_user(role="administrador")
    session = create_pg_session(admin)
    client = gateway_stub_client(handler=handler)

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
            "satellite": "ok",
            "scientific": "ok",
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


@pytest.mark.parametrize(
    ("failing_service", "expected_deps"),
    [
        (
            "satellite",
            {
                "core_database": "ok",
                "satellite": "unavailable",
                "scientific": "ok",
            },
        ),
        (
            "scientific",
            {
                "core_database": "ok",
                "satellite": "ok",
                "scientific": "unavailable",
            },
        ),
    ],
)
def test_gateway_health_returns_503_when_satellite_or_scientific_unavailable(
    gateway_stub_client,
    create_pg_user,
    create_pg_session,
    failing_service: str,
    expected_deps: dict[str, str],
):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            if failing_service == "satellite":
                raise httpx.ConnectError("connection refused", request=request)
            return httpx.Response(200, json={"status": "ok"})
        if request.url.path == "/api/v1/health":
            if failing_service == "scientific":
                raise httpx.ReadTimeout("read timed out", request=request)
            return httpx.Response(200, json={"status": "ok"})
        return httpx.Response(404)

    user = create_pg_user(role="investigador")
    session = create_pg_session(user)
    client = gateway_stub_client(handler=handler)

    response = client.get(
        "/api/v1/gateway/health",
        headers=session["headers"],
    )

    assert response.status_code == 503
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json() == {
        "status": "degraded",
        "revision": settings.deployed_commit,
        "dependencies": expected_deps,
    }
    raw_body = response.text
    for secret in (
        os.environ.get("TEST_DATABASE_URL", ""),
        os.environ.get("DATABASE_URL", ""),
        settings.jwt_secret.get_secret_value(),
    ):
        if secret:
            assert secret not in raw_body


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
