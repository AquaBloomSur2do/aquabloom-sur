import logging
import os

from fastapi import HTTPException
from fastapi.testclient import TestClient

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "test-service-key")

from apps.scientific.app.core import database as scientific_database
from apps.scientific.app.core.dependencies import require_authenticated_user
from apps.scientific.app.main import app

FAKE_SECRET = "supabase-service-key-S3-87-DO-NOT-LEAK"
FAKE_JWT = "eyJhbGciOiJIUzI1NiJ9.FAKE-JWT-S3-87"
FAKE_INTERNAL_TOKEN = "internal-token-S3-87-DO-NOT-LEAK"
TRACE_ID = "trace-s3-87-scientific"
ORGANIZATION_ID = "11111111-1111-1111-1111-111111111111"
JOB_ID = "22222222-2222-2222-2222-222222222222"
FORBIDDEN_MARKERS = [
    FAKE_SECRET,
    FAKE_JWT,
    FAKE_INTERNAL_TOKEN,
    "Traceback",
    "site-packages",
    "/home/",
    "apps/scientific",
]


def _headers() -> dict[str, str]:
    return {
        "Authorization": f"Bearer {FAKE_JWT}",
        "X-Organization-ID": ORGANIZATION_ID,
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


def _assert_logs_are_safe(caplog) -> None:
    assert any(
        record.name == "apps.scientific.app.main"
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

    app.dependency_overrides[require_authenticated_user] = raise_internal
    try:
        response = TestClient(app, raise_server_exceptions=False).get(
            f"/api/v1/executions/{JOB_ID}", headers=_headers()
        )
    finally:
        app.dependency_overrides.pop(require_authenticated_user, None)

    _assert_generic_internal_error(response)
    _assert_logs_are_safe(caplog)


def test_http_500_detail_is_sanitized(caplog):
    caplog.set_level(logging.INFO)

    def raise_http_500():
        raise HTTPException(
            status_code=500,
            detail=f"Fallo interno {FAKE_SECRET} {FAKE_JWT}",
        )

    app.dependency_overrides[require_authenticated_user] = raise_http_500
    try:
        response = TestClient(app, raise_server_exceptions=False).get(
            f"/api/v1/executions/{JOB_ID}", headers=_headers()
        )
    finally:
        app.dependency_overrides.pop(require_authenticated_user, None)

    _assert_generic_internal_error(response)
    _assert_logs_are_safe(caplog)


def test_unauthorized_response_does_not_echo_tokens(caplog):
    caplog.set_level(logging.INFO)

    response = TestClient(app, raise_server_exceptions=False).get(
        f"/api/v1/executions/{JOB_ID}", headers=_headers()
    )

    assert response.status_code == 401
    assert response.headers.get("x-correlation-id") == TRACE_ID
    for marker in [FAKE_SECRET, FAKE_JWT, FAKE_INTERNAL_TOKEN]:
        assert marker not in response.text
        assert marker not in caplog.text


def test_supabase_init_log_redacts_exception_message(caplog, monkeypatch):
    caplog.set_level(logging.ERROR)

    def fail_create_client(**_kwargs):
        raise RuntimeError(
            f"SUPABASE_KEY={FAKE_SECRET} URL=https://example.supabase.co"
        )

    monkeypatch.setattr(scientific_database, "create_client", fail_create_client)

    assert scientific_database.get_supabase_client() is None
    assert "Fallo crítico al inicializar cliente Supabase" in caplog.text
    assert "RuntimeError" in caplog.text
    assert FAKE_SECRET not in caplog.text
