"""El campo `error` usa el nombre del código HTTP (CONTEXTO_MIGRACION_POSTGRES.md §6).

Antes, todo `HTTPException` distinto de 404 salía como `"HTTP Error"`. Ahora un 409
sale como `"Conflict"`, un 403 como `"Forbidden"`, etc. Se prueba con los handlers
reales (`register_exception_handlers`) sobre la app real y una app mínima, sin mocks
de BD ni `dependency_overrides`.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from apps.api.app.core.handlers import http_error_name, register_exception_handlers
from apps.api.app.main import app

pytest_plugins = ("apps.api.tests.pg_fixtures",)


def _minimal_app() -> FastAPI:
    minimal = FastAPI()
    register_exception_handlers(minimal)

    @minimal.get("/raise/{status_code}")
    def raise_status(status_code: int):
        raise HTTPException(status_code=status_code, detail=f"detalle {status_code}")

    return minimal


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [
        (400, "Bad Request"),
        (401, "Unauthorized"),
        (403, "Forbidden"),
        (404, "Not Found"),
        (405, "Method Not Allowed"),
        (409, "Conflict"),
        (413, "Content Too Large"),
        (422, "Validation Error"),
        (429, "Too Many Requests"),
        (418, "I'm a Teapot"),
        (499, "HTTP Error"),
    ],
)
def test_http_error_name(status_code, expected):
    assert http_error_name(status_code) == expected


@pytest.mark.parametrize(
    ("status_code", "expected"),
    [(400, "Bad Request"), (403, "Forbidden"), (409, "Conflict"), (422, "Validation Error")],
)
def test_http_exception_usa_el_nombre_del_codigo(status_code, expected):
    client = TestClient(_minimal_app())
    response = client.get(f"/raise/{status_code}", headers={"X-Correlation-ID": "trace-1"})

    assert response.status_code == status_code
    assert response.json() == {
        "error": expected,
        "message": f"detalle {status_code}",
        "correlation_id": "trace-1",
    }
    assert response.headers["x-correlation-id"] == "trace-1"


def test_5xx_sigue_siendo_generico():
    client = TestClient(_minimal_app())
    response = client.get("/raise/503")
    assert response.status_code == 503
    assert response.json()["error"] == "InternalServerError"
    assert response.json()["message"] == "Error interno del servidor."


def test_app_real_404_405_y_401_sin_token():
    client = TestClient(app)
    assert client.get("/api/v1/ruta-inexistente").json()["error"] == "Not Found"

    not_allowed = client.delete("/health/live")
    assert not_allowed.status_code == 405
    assert not_allowed.json()["error"] == "Method Not Allowed"

    unauthenticated = client.get("/api/test-permission")
    assert unauthenticated.status_code == 401
    assert unauthenticated.json()["error"] == "Unauthorized"


def test_app_real_403_con_usuario_real_sin_permiso(api_client, create_pg_user):
    auditor = create_pg_user(role="auditor")
    response = api_client.get("/api/test-permission", headers=auditor["headers"])

    assert response.status_code == 403
    assert response.json()["error"] == "Forbidden"
    assert response.json()["message"] == "Permisos insuficientes"
