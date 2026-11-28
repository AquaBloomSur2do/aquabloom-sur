"""Pruebas del diagnóstico de versión y commit expuesto por Gateway (S3-27)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from apps.api.app import main as api_main
from apps.api.app.core.config import settings
from apps.api.app.main import app

client = TestClient(app)

FORBIDDEN_CONFIG_KEYS = {
    "environment",
    "cors_origins",
    "satellite_service_url",
    "scientific_service_url",
    "internal_service_token",
    "supabase_url",
    "supabase_key",
    "supabase_jwt_secret",
    "settings",
    "env",
}


def test_version_endpoint_returns_app_version_when_git_sha_is_absent(monkeypatch):
    monkeypatch.delenv("GIT_SHA", raising=False)
    monkeypatch.setenv("APP_VERSION", "f082c02")

    response = client.get("/api/v1/version")

    assert response.status_code == 200
    assert response.json() == {
        "service": "AquaBloom Sur",
        "version": "v1",
        "commit": "f082c02",
    }


def test_version_endpoint_prioritizes_git_sha_and_strips_whitespace(monkeypatch):
    monkeypatch.setenv("APP_VERSION", "staging-local")
    monkeypatch.setenv("GIT_SHA", "  a1b2c3d  ")

    response = client.get("/api/v1/version")

    assert response.status_code == 200
    assert response.json() == {
        "service": "AquaBloom Sur",
        "version": "v1",
        "commit": "a1b2c3d",
    }


def test_version_endpoint_falls_back_to_unknown_when_unset_or_blank(monkeypatch):
    monkeypatch.setenv("GIT_SHA", "   ")
    monkeypatch.delenv("APP_VERSION", raising=False)

    response = client.get("/api/v1/version")

    assert response.status_code == 200
    assert response.json()["commit"] == "unknown"


def test_version_and_health_do_not_leak_internal_configuration(monkeypatch):
    monkeypatch.setenv("GIT_SHA", "deadbeef")
    monkeypatch.setattr(
        api_main,
        "check_supabase_connection",
        lambda: {"status": "ok"},
    )

    internal_values = [
        settings.supabase_url,
        settings.supabase_key.get_secret_value(),
        settings.satellite_service_url,
        settings.scientific_service_url,
        settings.cors_origins,
    ]
    if settings.internal_service_token is not None:
        internal_values.append(settings.internal_service_token.get_secret_value())
    if settings.supabase_jwt_secret is not None:
        internal_values.append(settings.supabase_jwt_secret.get_secret_value())

    version_response = client.get("/api/v1/version")
    health_response = client.get("/api/v1/health")

    assert version_response.status_code == 200
    assert health_response.status_code == 200

    version_data = version_response.json()
    health_data = health_response.json()

    assert set(version_data.keys()) == {"service", "version", "commit"}
    assert health_data["commit"] == "deadbeef"
    assert set(health_data.keys()).isdisjoint(FORBIDDEN_CONFIG_KEYS)

    for raw_body in (version_response.text, health_response.text):
        for secret_or_url in internal_values:
            if secret_or_url:
                assert secret_or_url not in raw_body


def test_version_endpoint_is_documented_in_openapi():
    schema = app.openapi()
    assert "/api/v1/version" in schema["paths"]
    get_op = schema["paths"]["/api/v1/version"]["get"]
    assert "System" in get_op.get("tags", [])


