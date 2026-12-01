"""Pruebas del validador de configuración de staging al arranque (S3-25)."""

from __future__ import annotations

import pytest

from apps.api.app.core.config import (
    REDACTED_VALUE,
    Settings,
    StartupConfigurationError,
    validate_startup_configuration,
)

FAKE_SUPABASE_KEY = "sb-secret-staging-key-987654321"
FAKE_INTERNAL_TOKEN = "internal-staging-token-abcdef"
FAKE_JWT_SECRET = "jwt-super-secret-value-54321"
FAKE_OWN_JWT_SECRET = "own-jwt-secret-staging-at-least-32-chars"
FAKE_DB_PASSWORD = "pg-staging-password-13579"


def _set_valid_staging_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.setenv(
        "DATABASE_URL", f"postgresql://aquabloom:{FAKE_DB_PASSWORD}@db:5432/aquabloom"
    )
    monkeypatch.setenv("JWT_SECRET", FAKE_OWN_JWT_SECRET)
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_KEY", FAKE_SUPABASE_KEY)
    monkeypatch.setenv("SUPABASE_JWT_SECRET", FAKE_JWT_SECRET)
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", FAKE_INTERNAL_TOKEN)
    monkeypatch.setenv("SATELLITE_SERVICE_URL", "http://satellite:8002")
    monkeypatch.setenv("SCIENTIFIC_SERVICE_URL", "http://scientific:8003")
    monkeypatch.setenv("CORE_API_URL", "http://core:8001")


def test_valid_staging_configuration_passes_and_redacts_diagnostic(
    monkeypatch: pytest.MonkeyPatch,
):
    _set_valid_staging_env(monkeypatch)

    cfg = Settings(_env_file=None)
    diagnostic = validate_startup_configuration(cfg)

    assert diagnostic["status"] == "ok"
    assert diagnostic["environment"] == "staging"
    assert diagnostic["errors"] == []
    assert diagnostic["dependencies"]["SCIENTIFIC_SERVICE_URL"] == (
        "http://scientific:8003"
    )
    assert diagnostic["credentials"]["SUPABASE_KEY"] == REDACTED_VALUE
    assert diagnostic["credentials"]["INTERNAL_SERVICE_TOKEN"] == REDACTED_VALUE
    assert diagnostic["credentials"]["SUPABASE_JWT_SECRET"] == REDACTED_VALUE

    serialized = str(diagnostic)
    for secret in (
        FAKE_SUPABASE_KEY,
        FAKE_INTERNAL_TOKEN,
        FAKE_JWT_SECRET,
        FAKE_OWN_JWT_SECRET,
        FAKE_DB_PASSWORD,
    ):
        assert secret not in serialized


def test_staging_allows_optional_core_api_url_unset(
    monkeypatch: pytest.MonkeyPatch,
):
    _set_valid_staging_env(monkeypatch)
    monkeypatch.delenv("CORE_API_URL", raising=False)

    cfg = Settings(_env_file=None)
    diagnostic = validate_startup_configuration(cfg)

    assert diagnostic["status"] == "ok"
    assert "CORE_API_URL" not in diagnostic["dependencies"]


@pytest.mark.parametrize(
    ("invalid_url", "expected_fragment"),
    [
        ("ftp://invalida", "esquema 'ftp'"),
        ("", "vacío"),
        ("   ", "vacío"),
        ("scientific:8003", "no permitido"),
        ("http://", "falta el host"),
        ("http://scientific:99999", "puerto inválido"),
    ],
)
def test_staging_rejects_invalid_scientific_url_without_leaking_credentials(
    monkeypatch: pytest.MonkeyPatch,
    invalid_url: str,
    expected_fragment: str,
):
    _set_valid_staging_env(monkeypatch)
    monkeypatch.setenv("SCIENTIFIC_SERVICE_URL", invalid_url)

    with pytest.raises(StartupConfigurationError) as exc_info:
        Settings(_env_file=None)

    error_message = str(exc_info.value)
    diagnostic_text = str(exc_info.value.diagnostic)

    assert "SCIENTIFIC_SERVICE_URL" in error_message
    assert expected_fragment in error_message
    assert exc_info.value.diagnostic["status"] == "invalid"
    assert exc_info.value.diagnostic["credentials"]["SUPABASE_KEY"] == (
        REDACTED_VALUE
    )
    for secret in (FAKE_SUPABASE_KEY, FAKE_INTERNAL_TOKEN, FAKE_JWT_SECRET):
        assert secret not in error_message
        assert secret not in diagnostic_text


def test_staging_redacts_credentials_embedded_in_invalid_dependency_urls(
    monkeypatch: pytest.MonkeyPatch,
):
    _set_valid_staging_env(monkeypatch)
    embedded_pass = "db-pass-super-secreto"
    query_token = "query-token-ultra-secreto"
    monkeypatch.setenv(
        "SCIENTIFIC_SERVICE_URL",
        f"ftp://admin:{embedded_pass}@invalida:21/api?token={query_token}",
    )
    monkeypatch.setenv(
        "SUPABASE_URL",
        (
            f"https://user:{embedded_pass}@example.supabase.co"
            f"?apikey={FAKE_SUPABASE_KEY}"
        ),
    )

    with pytest.raises(StartupConfigurationError) as exc_info:
        Settings(_env_file=None)

    error_message = str(exc_info.value)
    diagnostic_text = str(exc_info.value.diagnostic)

    assert "SCIENTIFIC_SERVICE_URL" in error_message
    assert "SUPABASE_URL" in error_message
    assert REDACTED_VALUE in error_message
    for secret in (
        FAKE_SUPABASE_KEY,
        FAKE_INTERNAL_TOKEN,
        FAKE_JWT_SECRET,
        embedded_pass,
        query_token,
    ):
        assert secret not in error_message
        assert secret not in diagnostic_text


def test_staging_rejects_invalid_satellite_and_core_urls(
    monkeypatch: pytest.MonkeyPatch,
):
    _set_valid_staging_env(monkeypatch)
    monkeypatch.setenv("SATELLITE_SERVICE_URL", "ftp://satellite-bad")
    monkeypatch.setenv("CORE_API_URL", "   ")

    with pytest.raises(StartupConfigurationError) as exc_info:
        Settings(_env_file=None)

    variables = {issue.variable for issue in exc_info.value.issues}
    assert variables == {"SATELLITE_SERVICE_URL", "CORE_API_URL"}
    for secret in (FAKE_SUPABASE_KEY, FAKE_INTERNAL_TOKEN, FAKE_JWT_SECRET):
        assert secret not in str(exc_info.value)


def test_staging_rejects_blank_supabase_key_or_internal_token(
    monkeypatch: pytest.MonkeyPatch,
):
    _set_valid_staging_env(monkeypatch)
    monkeypatch.setenv("SUPABASE_KEY", "   ")
    monkeypatch.setenv("INTERNAL_SERVICE_TOKEN", "   ")

    with pytest.raises(StartupConfigurationError) as exc_info:
        Settings(_env_file=None)

    variables = {issue.variable for issue in exc_info.value.issues}
    assert {"SUPABASE_KEY", "INTERNAL_SERVICE_TOKEN"} <= variables
    assert REDACTED_VALUE in str(exc_info.value)


def test_development_environment_preserves_flexible_startup(
    monkeypatch: pytest.MonkeyPatch,
):
    _set_valid_staging_env(monkeypatch)
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("SCIENTIFIC_SERVICE_URL", "ftp://invalida")

    cfg = Settings(_env_file=None)
    assert cfg.environment == "development"

    with pytest.raises(StartupConfigurationError) as exc_info:
        validate_startup_configuration(cfg)
    assert "SCIENTIFIC_SERVICE_URL" in str(exc_info.value)


