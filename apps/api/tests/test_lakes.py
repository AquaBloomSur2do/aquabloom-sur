from fastapi.testclient import TestClient

from apps.api.app.domains.catalog.model_catalog import get_active_lakes
from apps.api.app.main import app

# Usuarios reales en PostgreSQL: los permisos salen de public.users (get_current_user).
pytest_plugins = ("apps.api.tests.pg_fixtures",)


# GET, POST, PATCH y DELETE de /api/v1/lakes usan PostgreSQL real: sus pruebas están
# en `test_lakes_pg.py` y `test_lakes_admin_pg.py`. Aquí quedan la función heredada
# `get_active_lakes`, los 403 por rol leído desde la BD y el esquema de estaciones.


def test_get_active_lakes_filters_and_transforms_entities():
    class FakeTable:
        def __init__(self, rows):
            self.rows = rows

        def select(self, *args, **kwargs):
            return self

        def eq(self, field, value):
            return self

        def execute(self):
            return type("Response", (), {"data": list(self.rows)})()

    class FakeClient:
        def __init__(self, rows):
            self.rows = rows

        def table(self, table_name):
            assert table_name == "lakes"
            return FakeTable(self.rows)

    raw_rows = [
        {
            "id": "11111111-1111-1111-1111-111111111111",
            "name": "Lago activo",
            "region": "Lima",
            "description": "Activo",
            "status": "active",
            "geom": {
                "type": "Polygon",
                "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 0]]],
            },
            "created_at": "2024-01-01T00:00:00Z",
            "updated_at": "2024-01-02T00:00:00Z",
            "internal_note": "no debe exportarse",
        },
        {
            "id": "22222222-2222-2222-2222-222222222222",
            "name": "Lago inactivo",
            "region": "Arequipa",
            "description": "Inactivo",
            "status": "inactive",
            "geom": {
                "type": "Polygon",
                "coordinates": [[[0, 0], [2, 0], [2, 2], [0, 0]]],
            },
            "created_at": "2024-01-01T00:00:00Z",
            "updated_at": "2024-01-02T00:00:00Z",
            "internal_note": "no debe exportarse",
        },
        {
            "id": "33333333-3333-3333-3333-333333333333",
            "name": "Lago activo con flag",
            "region": "Cusco",
            "description": "Activo por bandera",
            "status": "inactive",
            "is_active": True,
            "geom": "POLYGON((0 0, 5 0, 5 5, 0 0))",
            "created_at": "2024-01-03T00:00:00Z",
            "updated_at": "2024-01-04T00:00:00Z",
            "internal_metadata": {"secret": "hidden"},
        },
    ]

    result = get_active_lakes(FakeClient(raw_rows))

    assert len(result) == 2
    assert all(item.status == "active" for item in result)
    assert {item.name for item in result} == {"Lago activo", "Lago activo con flag"}
    assert all("internal_note" not in item.model_dump() for item in result)
    assert all("internal_metadata" not in item.model_dump() for item in result)
    assert result[0].geom["type"] == "Polygon"
    assert result[1].geom["type"] == "Polygon"
    assert result[1].geom["coordinates"]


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
