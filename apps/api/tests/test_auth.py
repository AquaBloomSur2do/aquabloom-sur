import time

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.testclient import TestClient

from apps.api.app.core import auth
from apps.api.app.main import app

# Usuarios reales en PostgreSQL: los permisos salen de public.users (get_current_user).
pytest_plugins = ("apps.api.tests.pg_fixtures",)


@pytest.fixture
def client():
    app.dependency_overrides.clear()
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


dummy_payload = {
    "name": "Lago Villarrica",
    "region": "Araucania",
    "description": "Creación autorizada",
    "geom": {"type": "Polygon", "coordinates": [[[0, 0], [5, 0], [5, 5], [0, 0]]]},
}


def test_token_ausente(client):
    response = client.post("/api/v1/lakes", json=dummy_payload)
    assert response.status_code == 401
    assert "message" in response.json()
    assert response.json()["message"] == "Not authenticated"


def test_token_vencido(client):
    def mock_expired():
        raise HTTPException(status_code=401, detail="Token expired")

    app.dependency_overrides[auth.verify_bearer_token] = mock_expired

    response = client.post("/api/v1/lakes", json=dummy_payload)
    assert response.status_code == 401
    assert response.json()["message"] == "Token expired"


# El alta exitosa con permiso `catalog:create` se prueba contra PostgreSQL real en
# `test_lakes_pg.py` (POST /api/v1/lakes ya no usa el cliente heredado).


def test_permiso_insuficiente(client, create_pg_user):
    auditor = create_pg_user(role="auditor")
    response = client.post(
        "/api/v1/lakes", json=dummy_payload, headers=auditor["headers"]
    )
    assert response.status_code == 403
    assert "message" in response.json()
    assert response.json()["message"] == "No tienes permisos para crear lagos."


def test_verifica_token_propio_hs256():
    token = auth.create_access_token(
        "11111111-1111-1111-1111-111111111111", "admin@test.cl", "administrador"
    )
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

    payload = auth.verify_bearer_token(credentials)

    assert payload["sub"] == "11111111-1111-1111-1111-111111111111"
    assert payload["iss"] == auth.settings.jwt_issuer
    assert payload["aud"] == auth.settings.jwt_audience


def test_rechaza_token_es256_aunque_tenga_emisor_valido():
    private_key = ec.generate_private_key(ec.SECP256R1())
    token = auth.jwt.encode(
        {
            "sub": "11111111-1111-1111-1111-111111111111",
            "aud": auth.settings.jwt_audience,
            "iss": auth.settings.jwt_issuer,
            "iat": int(time.time()),
            "exp": int(time.time()) + 60,
        },
        private_key,
        algorithm="ES256",
    )
    credentials = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)

    with pytest.raises(auth.AuthException) as exc_info:
        auth.verify_bearer_token(credentials)
    assert exc_info.value.details == {"code": "INVALID_TOKEN"}
