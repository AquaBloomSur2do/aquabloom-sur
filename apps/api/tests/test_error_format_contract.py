"""Contrato del formato de errores (`ENDPOINTS_API.md`, "Errores, cabeceras y redirecciones").

El contrato público, que también consume el APK de 4to año, exige para los
`HTTPException` de la app `{"error": "HTTP Error", "message": ..., "correlation_id": ...}`
y `"Not Found"` en 404. Estas pruebas fallan si alguien cambia ese valor
(ver `CONTEXTO_MIGRACION_POSTGRES.md` §6).

Handlers reales (`register_exception_handlers`) sobre una app mínima y sobre la app
real; sin mocks de BD y sin `dependency_overrides`.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from apps.api.app.core.handlers import register_exception_handlers
from apps.api.app.main import app

pytest_plugins = ("apps.api.tests.pg_fixtures",)

CORRELATION_ID = "contrato-errores"
GENERIC_INTERNAL_MESSAGE = "Error interno del servidor."


def _minimal_app() -> FastAPI:
    minimal = FastAPI()
    register_exception_handlers(minimal)

    @minimal.get("/raise/{status_code}")
    def raise_status(status_code: int):
        raise HTTPException(status_code=status_code, detail=f"detalle {status_code}")

    return minimal


def _assert_correlation(response) -> dict[str, Any]:
    body = response.json()
    assert body["correlation_id"] == CORRELATION_ID
    assert response.headers["x-correlation-id"] == CORRELATION_ID
    return body


@pytest.mark.parametrize("status_code", [400, 403, 409, 422])
def test_http_exception_4xx_usa_http_error(status_code):
    client = TestClient(_minimal_app())
    response = client.get(
        f"/raise/{status_code}", headers={"X-Correlation-ID": CORRELATION_ID}
    )

    assert response.status_code == status_code
    assert _assert_correlation(response) == {
        "error": "HTTP Error",
        "message": f"detalle {status_code}",
        "correlation_id": CORRELATION_ID,
    }


def test_http_exception_404_usa_not_found():
    client = TestClient(_minimal_app())
    response = client.get("/raise/404", headers={"X-Correlation-ID": CORRELATION_ID})

    assert response.status_code == 404
    assert _assert_correlation(response) == {
        "error": "Not Found",
        "message": "detalle 404",
        "correlation_id": CORRELATION_ID,
    }


@pytest.mark.parametrize("status_code", [500, 503])
def test_http_exception_5xx_es_generico(status_code):
    client = TestClient(_minimal_app())
    response = client.get(
        f"/raise/{status_code}", headers={"X-Correlation-ID": CORRELATION_ID}
    )

    assert response.status_code == status_code
    body = _assert_correlation(response)
    assert body["error"] == "InternalServerError"
    assert body["message"] == GENERIC_INTERNAL_MESSAGE
    assert f"detalle {status_code}" not in response.text


def test_app_real_ruta_inexistente_usa_not_found():
    response = TestClient(app).get(
        "/api/v1/ruta-inexistente", headers={"X-Correlation-ID": CORRELATION_ID}
    )

    assert response.status_code == 404
    assert _assert_correlation(response)["error"] == "Not Found"


def test_app_real_metodo_no_permitido_usa_http_error():
    response = TestClient(app).delete(
        "/health/live", headers={"X-Correlation-ID": CORRELATION_ID}
    )

    assert response.status_code == 405
    assert _assert_correlation(response)["error"] == "HTTP Error"


def test_app_real_sin_token_usa_http_error_con_www_authenticate():
    """Comportamiento vigente: HTTPBearer lanza un HTTPException 401."""
    response = TestClient(app).get(
        "/api/test-permission", headers={"X-Correlation-ID": CORRELATION_ID}
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    body = _assert_correlation(response)
    assert body["error"] == "HTTP Error"
    assert body["message"] == "Not authenticated"


def test_app_real_token_invalido_usa_unauthorized_con_details():
    response = TestClient(app).get(
        "/api/test-permission",
        headers={
            "Authorization": "Bearer token-alterado",
            "X-Correlation-ID": CORRELATION_ID,
        },
    )

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    body = _assert_correlation(response)
    assert body["error"] == "Unauthorized"
    assert body["details"] == {"code": "INVALID_TOKEN"}


def test_app_real_validacion_usa_validation_error_sin_input():
    response = TestClient(app).post(
        "/auth/login",
        json={"email": "a@b.cl", "password": "clave-secreta-no-reenviada", "extra": 1},
        headers={"X-Correlation-ID": CORRELATION_ID},
    )

    assert response.status_code == 422
    body = _assert_correlation(response)
    assert body["error"] == "Validation Error"
    assert all({"loc", "msg", "type"} <= set(item) for item in body["details"])
    assert all("input" not in item for item in body["details"])
    assert "clave-secreta-no-reenviada" not in response.text


def test_app_real_403_con_auditor_real_usa_http_error(api_client, create_pg_user):
    auditor = create_pg_user(role="auditor")
    response = api_client.get(
        "/api/test-permission",
        headers={**auditor["headers"], "X-Correlation-ID": CORRELATION_ID},
    )

    assert response.status_code == 403
    assert _assert_correlation(response) == {
        "error": "HTTP Error",
        "message": "Permisos insuficientes",
        "correlation_id": CORRELATION_ID,
    }
