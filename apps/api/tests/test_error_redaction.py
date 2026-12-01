import logging
import os

from fastapi import HTTPException
from fastapi.testclient import TestClient

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "test-service-key")

from apps.api.app.core import database as api_database
from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.main import app

FAKE_SECRET = "supabase-service-key-S3-87-DO-NOT-LEAK"
FAKE_JWT = "eyJhbGciOiJIUzI1NiJ9.FAKE-JWT-S3-87"
FAKE_INTERNAL_TOKEN = "internal-token-S3-87-DO-NOT-LEAK"
TRACE_ID = "trace-s3-87-api"
FORBIDDEN_MARKERS = [
    FAKE_SECRET,
    FAKE_JWT,
    FAKE_INTERNAL_TOKEN,
    "Traceback",
    "site-packages",
    "/home/",
    "apps/api",
]


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {FAKE_JWT}",
        "X-Internal-Token": FAKE_INTERNAL_TOKEN,
        "X-Correlation-ID": TRACE_ID,
    }


def _assert_generic_internal_error(response) -> None:
    assert response.status_code == 500
    assert response.headers.get("x-correlation-id") == TRACE_ID
    body = response.json()
    assert body["error"] == "InternalServerError"
    assert body["message"] == "Error interno del servidor."
    for marker in FORBIDDEN_MARKERS:
        assert marker not in response.text


def _assert_logs_are_safe(caplog, logger_name: str) -> None:
    assert any(
        record.name == logger_name
        and getattr(record, "correlation_id", None) == TRACE_ID
        for record in caplog.records
    )
    for marker in FORBIDDEN_MARKERS:
        assert marker not in caplog.text


def test_unhandled_exception_returns_generic_error_with_correlation(caplog):
    caplog.set_level(logging.INFO)

    def raise_internal():
        raise RuntimeError(
            f"Traceback (most recent call last): {FAKE_SECRET} {FAKE_JWT}"
        )

    app.dependency_overrides[verify_supabase_jwt] = raise_internal
    try:
        response = TestClient(app, raise_server_exceptions=False).get(
            "/api/test-permission", headers=_headers()
        )
    finally:
        app.dependency_overrides.pop(verify_supabase_jwt, None)

    _assert_generic_internal_error(response)
    _assert_logs_are_safe(caplog, "apps.api.app.core.handlers")


def test_http_500_detail_is_sanitized(caplog):
    caplog.set_level(logging.INFO)

    def raise_http_500():
        raise HTTPException(
            status_code=500,
            detail=f"Fallo interno {FAKE_SECRET} {FAKE_JWT}",
        )

    app.dependency_overrides[verify_supabase_jwt] = raise_http_500
    try:
        response = TestClient(app, raise_server_exceptions=False).get(
            "/api/test-permission", headers=_headers()
        )
    finally:
        app.dependency_overrides.pop(verify_supabase_jwt, None)

    _assert_generic_internal_error(response)
    _assert_logs_are_safe(caplog, "apps.api.app.main")


def test_unauthorized_response_does_not_echo_tokens(caplog):
    caplog.set_level(logging.INFO)

    response = TestClient(app, raise_server_exceptions=False).get(
        "/auth/me", headers=_headers()
    )

    assert response.status_code == 401
    assert response.headers.get("x-correlation-id") == TRACE_ID
    for marker in [FAKE_SECRET, FAKE_JWT, FAKE_INTERNAL_TOKEN]:
        assert marker not in response.text
        assert marker not in caplog.text


def test_database_health_failure_does_not_leak_credentials(caplog):
    """Un PostgreSQL inalcanzable (conexión real rechazada) no filtra la contraseña."""
    caplog.set_level(logging.WARNING)
    api_database.close_db_pool()
    api_database.init_db_pool(
        f"postgresql://aquabloom:{FAKE_SECRET}@127.0.0.1:1/aquabloom",
        timeout=1.0,
    )
    try:
        result = api_database.check_database_connection()
    finally:
        api_database.close_db_pool()

    assert result["status"] == "error"
    assert FAKE_SECRET not in str(result)
    assert FAKE_SECRET not in caplog.text
