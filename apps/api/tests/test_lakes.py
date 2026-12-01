from fastapi.testclient import TestClient

from apps.api.app.main import app

# Usuarios reales en PostgreSQL: los permisos salen de public.users (get_current_user).
pytest_plugins = ("apps.api.tests.pg_fixtures",)


# GET, POST, PATCH y DELETE de /api/v1/lakes usan PostgreSQL real: sus pruebas están
# en `test_lakes_pg.py` y `test_lakes_admin_pg.py`. Aquí quedan los 403 por rol leído
# desde la BD y el esquema de estaciones.


def test_lake_crud_rejects_unauthorized_users(create_pg_user):
    # "auditor" solo tiene catalog:read en public.users: el 403 llega antes de buscar
    # el lago, así que basta un id cualquiera.
    auditor = create_pg_user(role="auditor")
    client = TestClient(app, headers=auditor["headers"])
    payload = {
        "name": "Lago prohibido",
        "region": "Tacna",
        "description": "No debería crearse",
        "geom": {"type": "Polygon", "coordinates": [[[0, 0], [5, 0], [5, 5], [0, 0]]]},
    }

    create_response = client.post("/api/v1/lakes", json=payload)
    assert create_response.status_code == 403

    update_response = client.patch(
        "/api/v1/lakes/11111111-1111-1111-1111-111111111111",
        json={"name": "Intento cambiar"},
    )
    assert update_response.status_code == 403

    delete_response = client.delete(
        "/api/v1/lakes/11111111-1111-1111-1111-111111111111"
    )
    assert delete_response.status_code == 403


def test_supervisor_cannot_disable_lake(create_pg_user):
    supervisor = create_pg_user(role="supervisor")
    response = TestClient(app).delete(
        "/api/v1/lakes/11111111-1111-1111-1111-111111111111",
        headers=supervisor["headers"],
    )

    assert response.status_code == 403


def test_get_lake_stations_documents_station_response_model():
    operation = app.openapi()["paths"]["/api/v1/lakes/{lake_id}/stations"]["get"]
    response_schema = operation["responses"]["200"]["content"]["application/json"][
        "schema"
    ]

    assert response_schema["type"] == "array"
    assert response_schema["items"]["$ref"] == "#/components/schemas/StationOut"
