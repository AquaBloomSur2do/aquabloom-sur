"""Pruebas del validador de configuración de staging al arranque (S3-25)."""

from __future__ import annotations

import pytest

from apps.api.app.core.config import (
    REDACTED_VALUE,
    Settings,
    StartupConfigurationError,
    validate_startup_configuration,
)

FAKE_INTERNAL_TOKEN = "internal-staging-token-abcdef"
FAKE_OWN_JWT_SECRET = "own-jwt-secret-staging-at-least-32-chars"
FAKE_DB_PASSWORD = "pg-staging-password-13579"


def _set_valid_staging_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv(
        "DATABASE_URL", f"postgresql://aquabloom:{FAKE_DB_PASSWORD}@db:5432/aquabloom"
    )
    monkeypatch.setenv("JWT_SECRET", FAKE_OWN_JWT_SECRET)
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", FAKE_INTERNAL_TOKEN)
    monkeypatch.delenv("STORAGE_ROOT", raising=False)


def test_valid_staging_configuration_passes_and_redacts_diagnostic(
    monkeypatch: pytest.MonkeyPatch,
):
    _set_valid_staging_env(monkeypatch)

    cfg = Settings(_env_file=None)
    diagnostic = validate_startup_configuration(cfg)

    assert diagnostic["status"] == "ok"
    assert diagnostic["environment"] == "staging"
    assert diagnostic["errors"] == []
    assert set(diagnostic["dependencies"]) == {"DATABASE_URL"}
    assert diagnostic["credentials"] == {
        "DATABASE_URL": REDACTED_VALUE,
        "JWT_SECRET": REDACTED_VALUE,
        "INTERNAL_SERVICE_TOKEN": REDACTED_VALUE,
    }

    serialized = str(diagnostic)
    for secret in (FAKE_INTERNAL_TOKEN, FAKE_OWN_JWT_SECRET, FAKE_DB_PASSWORD):
        assert secret not in serialized


def test_staging_requires_database_url(monkeypatch: pytest.MonkeyPatch):
    _set_valid_staging_env(monkeypatch)
    monkeypatch.delenv("DATABASE_URL", raising=False)

    with pytest.raises(StartupConfigurationError) as exc_info:
        Settings(_env_file=None)

    variables = {issue.variable for issue in exc_info.value.issues}
    assert variables == {"DATABASE_URL"}
    assert exc_info.value.diagnostic["status"] == "invalid"
    assert FAKE_INTERNAL_TOKEN not in str(exc_info.value)


def test_staging_rejects_blank_optional_secrets(monkeypatch: pytest.MonkeyPatch):
    _set_valid_staging_env(monkeypatch)
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "   ")
    monkeypatch.setenv("COPERNICUS_CLIENT_ID", "   ")
    monkeypatch.setenv("COPERNICUS_CLIENT_SECRET", "   ")

    with pytest.raises(StartupConfigurationError) as exc_info:
        Settings(_env_file=None)

    variables = {issue.variable for issue in exc_info.value.issues}
    assert variables == {
        "INTERNAL_SERVICE_TOKEN",
        "COPERNICUS_CLIENT_ID",
        "COPERNICUS_CLIENT_SECRET",
    }
    assert REDACTED_VALUE in str(exc_info.value)
    for secret in (FAKE_OWN_JWT_SECRET, FAKE_DB_PASSWORD):
        assert secret not in str(exc_info.value)
        assert secret not in str(exc_info.value.diagnostic)


def test_development_environment_preserves_flexible_startup(
    monkeypatch: pytest.MonkeyPatch,
):
    _set_valid_staging_env(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.delenv("DATABASE_URL", raising=False)

    cfg = Settings(_env_file=None)
    assert cfg.environment == "development"

    with pytest.raises(StartupConfigurationError) as exc_info:
        validate_startup_configuration(cfg)
    assert "DATABASE_URL" in str(exc_info.value)
