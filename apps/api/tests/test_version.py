"""Pruebas aisladas del diagnóstico de versión y commit en Gateway (S3-27)."""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import ExitStack

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.core.config import Settings
from apps.api.app.core.system import get_system_settings
from apps.api.app.core.system import router as system_router
from apps.api.app.gateway.health_gateway import (
    get_database_health_checker,
    get_health_http_client_factory,
    get_health_settings,
)
from apps.api.app.main import app as core_app

FORBIDDEN_CONFIG_KEYS = {
    "environment",
    "cors_origins",
    "core_api_url",
    "satellite_service_url",
    "scientific_service_url",
    "internal_service_token",
    "supabase_url",
    "supabase_key",
    "supabase_jwt_secret",
    "settings",
    "env",
}


def _build_settings(
    *,
    git_sha: str | None = None,
    app_version: str | None = None,
) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        git_sha=git_sha,
        app_version=app_version,
        supabase_url="https://internal-project.supabase.co",
        supabase_key="super-secret-supabase-key",
        supabase_jwt_secret="super-secret-jwt-value",
        internal_service_token="super-secret-internal-token",
        satellite_service_url="http://satellite-internal:8002",
        scientific_service_url="http://scientific-internal:8003",
    )


@pytest.fixture
def isolated_version_client() -> Generator[
    Callable[..., TestClient], None, None
]:
    """Crea un TestClient sobre una app FastAPI aislada para /api/v1/version."""
    with ExitStack() as stack:

        def _make_client(config: Settings) -> TestClient:
            isolated_app = FastAPI()
            isolated_app.include_router(system_router)
            isolated_app.dependency_overrides[get_system_settings] = (
                lambda: config
            )
            return stack.enter_context(TestClient(isolated_app))

        yield _make_client


@pytest.fixture
def core_app_client() -> Generator[Callable[..., TestClient], None, None]:
    """Provee TestClient sobre Core con restauración garantizada de overrides."""
    previous_overrides = dict(core_app.dependency_overrides)
    with ExitStack() as stack:

        def _make_core_client(config: Settings) -> TestClient:
            core_app.dependency_overrides[get_system_settings] = lambda: config
            return stack.enter_context(TestClient(core_app))

        try:
            yield _make_core_client
        finally:
            core_app.dependency_overrides.clear()
            core_app.dependency_overrides.update(previous_overrides)


def test_settings_resolves_deployed_commit_from_environment(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", "test-key")
    monkeypatch.delenv("GIT_SHA", raising=False)
    monkeypatch.setenv("APP_VERSION", "f082c02")

    from_app_version = Settings(_env_file=None)
    assert from_app_version.deployed_commit == "f082c02"

    monkeypatch.setenv("GIT_SHA", "  a1b2c3d  ")
    from_git_sha = Settings(_env_file=None)
    assert from_git_sha.deployed_commit == "a1b2c3d"

    monkeypatch.setenv("GIT_SHA", "   ")
    monkeypatch.delenv("APP_VERSION", raising=False)
    fallback = Settings(_env_file=None)
    assert fallback.deployed_commit == "unknown"


def test_version_endpoint_returns_app_version_when_git_sha_is_absent(
    isolated_version_client,
):
    client = isolated_version_client(_build_settings(app_version="f082c02"))

    response = client.get("/api/v1/version")

    assert response.status_code == 200
    assert response.json() == {
        "service": "AquaBloom Sur",
        "version": "v1",
        "commit": "f082c02",
    }


def test_version_endpoint_prioritizes_git_sha_and_strips_whitespace(
    isolated_version_client,
):
    client = isolated_version_client(
        _build_settings(git_sha="  a1b2c3d  ", app_version="staging-local")
    )

    response = client.get("/api/v1/version")

    assert response.status_code == 200
    assert response.json() == {
        "service": "AquaBloom Sur",
        "version": "v1",
        "commit": "a1b2c3d",
    }


def test_version_endpoint_falls_back_to_unknown_when_unset_or_blank(
    isolated_version_client,
):
    client = isolated_version_client(
        _build_settings(git_sha="   ", app_version=None)
    )

    response = client.get("/api/v1/version")

    assert response.status_code == 200
    assert response.json()["commit"] == "unknown"


def test_version_and_health_do_not_leak_internal_configuration(
    core_app_client,
    monkeypatch: pytest.MonkeyPatch,
):
    test_settings = _build_settings(git_sha="deadbeef")

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"status": "ok"})

    def http_client_factory(timeout_seconds: float) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=timeout_seconds,
            transport=httpx.MockTransport(handler),
        )

    monkeypatch.setitem(
        core_app.dependency_overrides,
        get_health_settings,
        lambda: test_settings,
    )
    monkeypatch.setitem(
        core_app.dependency_overrides,
        get_database_health_checker,
        lambda: lambda: {"status": "ok"},
    )
    monkeypatch.setitem(
        core_app.dependency_overrides,
        get_health_http_client_factory,
        lambda: http_client_factory,
    )
    client = core_app_client(test_settings)

    internal_values = [
        test_settings.supabase_url,
        test_settings.supabase_key.get_secret_value(),
        test_settings.satellite_service_url,
        test_settings.scientific_service_url,
        test_settings.cors_origins,
        test_settings.internal_service_token.get_secret_value(),
        test_settings.supabase_jwt_secret.get_secret_value(),
    ]

    version_response = client.get("/api/v1/version")
    health_response = client.get("/api/v1/health/dependencies")

    assert version_response.status_code == 200
    assert health_response.status_code == 200

    version_data = version_response.json()
    health_data = health_response.json()

    assert set(version_data.keys()) == {"service", "version", "commit"}
    assert health_data["commit"] == "deadbeef"
    assert set(health_data.keys()).isdisjoint(FORBIDDEN_CONFIG_KEYS)

    for raw_body in (version_response.text, health_response.text):
        for secret_or_url in internal_values:
            assert secret_or_url not in raw_body


def test_version_endpoint_is_documented_in_openapi():
    isolated_app = FastAPI()
    isolated_app.include_router(system_router)

    schema = isolated_app.openapi()
    assert "/api/v1/version" in schema["paths"]
    get_op = schema["paths"]["/api/v1/version"]["get"]
    assert "System" in get_op.get("tags", [])
