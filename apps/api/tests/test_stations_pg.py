"""Estaciones contra PostgreSQL real y validación GeoJSON pura."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import pytest

from apps.api.app.core import database
from apps.api.app.core.database import Jsonb
from apps.api.app.domains.catalog.domain_geo import (
    InvalidGeoJSONError,
    point_is_covered_by_polygon,
    validate_polygon_geometry,
)
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

STATIONS_PATH = "/api/v1/lakes/{lake_id}/stations"
SYNTHETIC_POLYGON: dict[str, Any] = {
    "type": "Polygon",
    "coordinates": [
        [[-72.1, -39.2], [-72.0, -39.2], [-72.0, -39.3], [-72.1, -39.2]]
    ],
}
STATION_KEYS = {
    "id",
    "lake_id",
    "code",
    "name",
    "point",
    "description",
    "status",
    "created_at",
    "updated_at",
}


def _tag() -> str:
    return uuid4().hex[:10]


def _assert_correlation(response) -> dict[str, Any]:
    body = response.json()
    assert response.headers["x-correlation-id"] == body["correlation_id"]
    return body


@pytest.fixture
def insert_station(pg_cleanup) -> Callable[..., dict[str, Any]]:
    def factory(
        lake_id: UUID,
        *,
        code: str | None = None,
        name: str = "Estación sintética",
        point: dict[str, Any] | None = None,
        description: str | None = None,
        status: str = "active",
    ) -> dict[str, Any]:
        row = database.fetch_one(
            """
            INSERT INTO public.stations
                (lake_id, code, name, point, description, status)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id, lake_id, code, name, point, description, status,
                      created_at, updated_at
            """,
            (
                str(lake_id),
                code or f"PY-{_tag()}",
                name,
                Jsonb(point or {"type": "Point", "coordinates": [-72.05, -39.25]}),
                description,
                status,
            ),
        )
        pg_cleanup.station_ids.append(str(row["id"]))
        return row

    return factory


# --- GeoJSON puro -------------------------------------------------------------------


def test_ray_casting_detecta_interior_exterior_y_borde():
    assert point_is_covered_by_polygon(SYNTHETIC_POLYGON, -72.05, -39.25)
    assert point_is_covered_by_polygon(SYNTHETIC_POLYGON, -72.1, -39.2)
    assert not point_is_covered_by_polygon(SYNTHETIC_POLYGON, -71.9, -39.25)


def test_ray_casting_excluye_el_interior_de_huecos():
    polygon_with_hole = {
        "type": "Polygon",
        "coordinates": [
            [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]],
            [[3, 3], [7, 3], [7, 7], [3, 7], [3, 3]],
        ],
    }

    assert point_is_covered_by_polygon(polygon_with_hole, 2, 2)
    assert not point_is_covered_by_polygon(polygon_with_hole, 5, 5)
    assert point_is_covered_by_polygon(polygon_with_hole, 3, 5)


@pytest.mark.parametrize(
    "geometry",
    [
        None,
        {"type": "Point", "coordinates": [0, 0]},
        {"type": "Polygon", "coordinates": []},
        {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [0, 0]]]},
        {
            "type": "Polygon",
            "coordinates": [[[0, 0], [1, 0], [1, 1], [0, 1]]],
        },
        {
            "type": "Polygon",
            "coordinates": [[[0, 0], [1, 0], [1, 1], [190, 0], [0, 0]]],
        },
        {
            "type": "Polygon",
            "coordinates": [[[True, 0], [1, 0], [1, 1], [True, 0]]],
        },
    ],
    ids=[
        "nula",
        "tipo-equivocado",
        "sin-anillos",
        "anillo-corto",
        "anillo-abierto",
        "coordenada-fuera-de-rango",
        "coordenada-booleana",
    ],
)
def test_validacion_rechaza_geometrias_geojson_invalidas(geometry):
    with pytest.raises(InvalidGeoJSONError):
        validate_polygon_geometry(geometry)


# --- GET ----------------------------------------------------------------------------


def test_get_estaciones_es_publico_filtra_y_devuelve_point_como_dict(
    api_client, create_pg_lake, insert_station
):
    lake = create_pg_lake()
    active = insert_station(
        lake["id"], code=f"ACT-{_tag()}", description="Punto de observación"
    )
    insert_station(lake["id"], status="inactive")

    response = api_client.get(
        STATIONS_PATH.format(lake_id=lake["id"]),
        params={"status_filter": "active"},
    )

    assert response.status_code == 200
    stations = response.json()
    assert len(stations) == 1
    assert set(stations[0]) == STATION_KEYS
    assert stations[0]["id"] == str(active["id"])
    assert stations[0]["point"] == {"type": "Point", "coordinates": [-72.05, -39.25]}
    assert stations[0]["description"] == "Punto de observación"
    assert_response_matches_openapi(api_client, STATIONS_PATH, "get", 200, stations)


def test_get_estaciones_sin_filtro_devuelve_todos_los_estados(
    api_client, create_pg_lake, insert_station
):
    lake = create_pg_lake()
    insert_station(lake["id"], status="active")
    insert_station(lake["id"], status="inactive")

    response = api_client.get(STATIONS_PATH.format(lake_id=lake["id"]))

    assert response.status_code == 200
    assert {station["status"] for station in response.json()} == {"active", "inactive"}


def test_get_estaciones_con_lago_inexistente_da_404(api_client):
    response = api_client.get(STATIONS_PATH.format(lake_id=uuid4()))

    assert response.status_code == 404
    assert _assert_correlation(response)["error"] == "Not Found"


# --- POST ---------------------------------------------------------------------------


def test_post_crea_estacion_en_postgresql_con_coordenadas_lon_lat(
    api_client, create_pg_user, create_pg_organization, create_pg_lake, pg_cleanup
):
    user = create_pg_user(role="investigador")
    organization = create_pg_organization()
    lake = create_pg_lake(organization_id=organization["id"])
    payload = {
        "code": f"NEW-{_tag()}",
        "name": "Nueva estación",
        "latitude": -39.25,
        "longitude": -72.05,
        "description": "Alta sintética",
    }

    response = api_client.post(
        STATIONS_PATH.format(lake_id=lake["id"]),
        json=payload,
        headers=user["headers"],
    )

    assert response.status_code == 201
    body = response.json()
    pg_cleanup.station_ids.append(body["id"])
    pg_cleanup.audit_station_ids.append(body["id"])
    assert set(body) == {"id", "message"}
    assert body["message"] == "Estación creada exitosamente."
    assert_response_matches_openapi(api_client, STATIONS_PATH, "post", 201, body)
    stored = database.fetch_one(
        """
        SELECT point, jsonb_typeof(point) AS point_type
        FROM public.stations WHERE id = %s
        """,
        (body["id"],),
    )
    assert stored["point_type"] == "object"
    assert stored["point"] == {
        "type": "Point",
        "coordinates": [-72.05, -39.25],
    }
    audit_count = database.fetch_one(
        """
        SELECT count(*) AS total FROM public.audit_events
        WHERE resource_type = 'station' AND resource_id = %s
        """,
        (body["id"],),
    )
    audit = database.fetch_one(
        """
        SELECT actor, action, organization_id, metadata
        FROM public.audit_events
        WHERE resource_type = 'station' AND resource_id = %s
        """,
        (body["id"],),
    )
    assert audit_count["total"] == 1
    assert audit["actor"] == user["id"]
    assert audit["action"] == "create"
    assert audit["organization_id"] == organization["id"]
    assert audit["metadata"] == {
        "changed_fields": ["code", "name", "point", "description", "status"]
    }


def test_post_con_status_invalido_da_422(api_client, create_pg_user, create_pg_lake):
    user = create_pg_user(role="investigador")
    lake = create_pg_lake()

    response = api_client.post(
        STATIONS_PATH.format(lake_id=lake["id"]),
        json={
            "code": f"STATUS-{_tag()}",
            "name": "Estado inválido",
            "latitude": -39.25,
            "longitude": -72.05,
            "status": "lo-que-sea",
        },
        headers=user["headers"],
    )

    assert response.status_code == 422
    _assert_correlation(response)


def test_post_rechaza_punto_fuera_del_lago_con_422(
    api_client, create_pg_user, create_pg_lake
):
    user = create_pg_user(role="investigador")
    lake = create_pg_lake()

    response = api_client.post(
        STATIONS_PATH.format(lake_id=lake["id"]),
        json={
            "code": f"OUT-{_tag()}",
            "name": "Fuera del lago",
            "latitude": -38.0,
            "longitude": -70.0,
        },
        headers=user["headers"],
    )

    assert response.status_code == 422
    _assert_correlation(response)


def test_post_rechaza_geometria_invalida_del_lago_con_422(
    api_client, create_pg_user, create_pg_lake
):
    user = create_pg_user(role="investigador")
    lake = create_pg_lake(geom={"type": "Polygon", "coordinates": []})

    response = api_client.post(
        STATIONS_PATH.format(lake_id=lake["id"]),
        json={
            "code": f"BAD-{_tag()}",
            "name": "Geometría inválida",
            "latitude": -39.25,
            "longitude": -72.05,
        },
        headers=user["headers"],
    )

    assert response.status_code == 422
    _assert_correlation(response)


def test_post_codigo_duplicado_da_409(api_client, create_pg_user, create_pg_lake, insert_station):
    user = create_pg_user(role="investigador")
    lake = create_pg_lake()
    code = f"DUP-{_tag()}"
    insert_station(lake["id"], code=code)

    response = api_client.post(
        STATIONS_PATH.format(lake_id=lake["id"]),
        json={
            "code": code,
            "name": "Código repetido",
            "latitude": -39.25,
            "longitude": -72.05,
        },
        headers=user["headers"],
    )

    assert response.status_code == 409
    _assert_correlation(response)


def test_post_con_lago_inexistente_da_404(api_client, create_pg_user):
    user = create_pg_user(role="investigador")
    response = api_client.post(
        STATIONS_PATH.format(lake_id=uuid4()),
        json={
            "code": f"MISS-{_tag()}",
            "name": "Lago ausente",
            "latitude": -39.25,
            "longitude": -72.05,
        },
        headers=user["headers"],
    )

    assert response.status_code == 404
    _assert_correlation(response)


def test_post_sin_autenticacion_da_401(api_client, create_pg_lake):
    lake = create_pg_lake()
    response = api_client.post(
        STATIONS_PATH.format(lake_id=lake["id"]),
        json={
            "code": f"AUTH-{_tag()}",
            "name": "Sin token",
            "latitude": -39.25,
            "longitude": -72.05,
        },
    )

    assert response.status_code == 401
    _assert_correlation(response)


def test_post_sin_catalog_create_da_403(api_client, create_pg_user, create_pg_lake):
    user = create_pg_user(role="auditor")
    lake = create_pg_lake()
    response = api_client.post(
        STATIONS_PATH.format(lake_id=lake["id"]),
        json={
            "code": f"DENY-{_tag()}",
            "name": "Sin permiso",
            "latitude": -39.25,
            "longitude": -72.05,
        },
        headers=user["headers"],
    )

    assert response.status_code == 403
    _assert_correlation(response)


# --- PATCH --------------------------------------------------------------------------


def test_patch_actualiza_campos_parciales(
    api_client,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    insert_station,
    pg_cleanup,
):
    user = create_pg_user(role="administrador")
    organization = create_pg_organization()
    lake = create_pg_lake(organization_id=organization["id"])
    station = insert_station(lake["id"])

    response = api_client.patch(
        f"/api/v1/stations/{station['id']}",
        json={
            "name": "Nombre actualizado",
            "code": f"UPD-{_tag()}",
            "description": "Descripción actualizada",
            "status": "inactive",
        },
        headers=user["headers"],
    )

    assert response.status_code == 200
    assert response.json()["name"] == "Nombre actualizado"
    assert response.json()["description"] == "Descripción actualizada"
    assert response.json()["status"] == "inactive"
    assert database.fetch_one(
        "SELECT code FROM public.stations WHERE id = %s", (station["id"],)
    )["code"].startswith("UPD-")
    pg_cleanup.audit_station_ids.append(str(station["id"]))
    audit_count = database.fetch_one(
        """
        SELECT count(*) AS total FROM public.audit_events
        WHERE resource_type = 'station' AND resource_id = %s
        """,
        (station["id"],),
    )
    audit = database.fetch_one(
        """
        SELECT actor, action, organization_id, metadata
        FROM public.audit_events
        WHERE resource_type = 'station' AND resource_id = %s
        """,
        (station["id"],),
    )
    assert audit_count["total"] == 1
    assert audit["actor"] == user["id"]
    assert audit["action"] == "update"
    assert audit["organization_id"] == organization["id"]
    assert audit["metadata"] == {
        "changed_fields": ["code", "description", "name", "status"]
    }


def test_patch_actualiza_punto_con_latitud_y_longitud_juntas(
    api_client, create_pg_user, create_pg_lake, insert_station
):
    user = create_pg_user(role="administrador")
    lake = create_pg_lake()
    station = insert_station(lake["id"])

    response = api_client.patch(
        f"/api/v1/stations/{station['id']}",
        json={"latitude": -39.24, "longitude": -72.06},
        headers=user["headers"],
    )

    assert response.status_code == 200
    assert response.json()["point"] == {
        "type": "Point",
        "coordinates": [-72.06, -39.24],
    }


def test_patch_rechaza_punto_fuera_del_lago_con_422(
    api_client, create_pg_user, create_pg_lake, insert_station
):
    user = create_pg_user(role="administrador")
    lake = create_pg_lake()
    station = insert_station(lake["id"])

    response = api_client.patch(
        f"/api/v1/stations/{station['id']}",
        json={"latitude": -38.0, "longitude": -70.0},
        headers=user["headers"],
    )

    assert response.status_code == 422
    _assert_correlation(response)


def test_patch_con_una_sola_coordenada_da_422(
    api_client, create_pg_user, create_pg_lake, insert_station
):
    user = create_pg_user(role="administrador")
    lake = create_pg_lake()
    station = insert_station(lake["id"])

    response = api_client.patch(
        f"/api/v1/stations/{station['id']}",
        json={"latitude": -39.24},
        headers=user["headers"],
    )

    assert response.status_code == 422
    assert _assert_correlation(response)["error"] == "Validation Error"


def test_patch_codigo_con_espacios_duplicado_da_409(
    api_client, create_pg_user, create_pg_lake, insert_station
):
    user = create_pg_user(role="administrador")
    lake = create_pg_lake()
    existing = insert_station(lake["id"], code="LR-01")
    target = insert_station(lake["id"])

    response = api_client.patch(
        f"/api/v1/stations/{target['id']}",
        json={"code": f" {existing['code']} "},
        headers=user["headers"],
    )

    assert response.status_code == 409
    _assert_correlation(response)


@pytest.mark.parametrize("field", ["code", "name"])
def test_patch_rechaza_texto_vacio_despues_de_strip(
    api_client, create_pg_user, create_pg_lake, insert_station, field
):
    user = create_pg_user(role="administrador")
    lake = create_pg_lake()
    station = insert_station(lake["id"])

    response = api_client.patch(
        f"/api/v1/stations/{station['id']}",
        json={field: "   "},
        headers=user["headers"],
    )

    assert response.status_code == 422
    _assert_correlation(response)


def test_patch_con_status_invalido_da_422(
    api_client, create_pg_user, create_pg_lake, insert_station
):
    user = create_pg_user(role="administrador")
    lake = create_pg_lake()
    station = insert_station(lake["id"])

    response = api_client.patch(
        f"/api/v1/stations/{station['id']}",
        json={"status": "lo-que-sea"},
        headers=user["headers"],
    )

    assert response.status_code == 422
    _assert_correlation(response)


def test_patch_estacion_inexistente_da_404(api_client, create_pg_user):
    user = create_pg_user(role="administrador")
    response = api_client.patch(
        f"/api/v1/stations/{uuid4()}",
        json={"name": "No existe"},
        headers=user["headers"],
    )

    assert response.status_code == 404
    _assert_correlation(response)


def test_patch_sin_autenticacion_da_401(api_client, create_pg_lake, insert_station):
    lake = create_pg_lake()
    station = insert_station(lake["id"])

    response = api_client.patch(
        f"/api/v1/stations/{station['id']}", json={"name": "Sin token"}
    )

    assert response.status_code == 401
    _assert_correlation(response)


def test_patch_sin_catalog_update_da_403(
    api_client, create_pg_user, create_pg_lake, insert_station
):
    user = create_pg_user(role="investigador")
    lake = create_pg_lake()
    station = insert_station(lake["id"])

    response = api_client.patch(
        f"/api/v1/stations/{station['id']}",
        json={"name": "Sin permiso"},
        headers=user["headers"],
    )

    assert response.status_code == 403
    _assert_correlation(response)


def test_post_con_status_null_crea_estacion_activa(
    api_client, create_pg_user, create_pg_lake, pg_cleanup
):
    user = create_pg_user(role="investigador")
    lake = create_pg_lake()

    response = api_client.post(
        STATIONS_PATH.format(lake_id=lake["id"]),
        json={
            "code": f"NULLST-{_tag()}",
            "name": "Estación con status nulo",
            "latitude": -39.25,
            "longitude": -72.05,
            "status": None,
        },
        headers=user["headers"],
    )

    assert response.status_code == 201
    station_id = response.json()["id"]
    pg_cleanup.station_ids.append(station_id)
    stored = database.fetch_one(
        "SELECT status FROM public.stations WHERE id = %s", (station_id,)
    )
    assert stored["status"] == "active"
    audit = database.fetch_one(
        """
        SELECT metadata FROM public.audit_events
        WHERE resource_type = 'station' AND resource_id = %s
        """,
        (station_id,),
    )
    assert "status" in audit["metadata"]["changed_fields"]


@pytest.mark.parametrize(
    "payload",
    [{}, {"source": "DGA", "activity": "Monitoreo"}],
    ids=["cuerpo-vacio", "solo-campos-ignorados"],
)
def test_patch_sin_cambios_no_registra_auditoria(
    api_client, create_pg_user, create_pg_lake, insert_station, payload
):
    user = create_pg_user(role="administrador")
    lake = create_pg_lake()
    station = insert_station(lake["id"])

    before = database.fetch_one(
        """
        SELECT count(*) AS total FROM public.audit_events
        WHERE resource_type = 'station' AND resource_id = %s
        """,
        (station["id"],),
    )["total"]

    response = api_client.patch(
        f"/api/v1/stations/{station['id']}",
        json=payload,
        headers=user["headers"],
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(station["id"])
    assert response.json()["name"] == station["name"]
    after = database.fetch_one(
        """
        SELECT count(*) AS total FROM public.audit_events
        WHERE resource_type = 'station' AND resource_id = %s
        """,
        (station["id"],),
    )["total"]
    assert after == before


def test_patch_con_cambios_registra_un_evento_update(
    api_client,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    insert_station,
):
    user = create_pg_user(role="administrador")
    organization = create_pg_organization()
    lake = create_pg_lake(organization_id=organization["id"])
    station = insert_station(lake["id"])

    before = database.fetch_one(
        """
        SELECT count(*) AS total FROM public.audit_events
        WHERE resource_type = 'station' AND resource_id = %s
        """,
        (station["id"],),
    )["total"]

    response = api_client.patch(
        f"/api/v1/stations/{station['id']}",
        json={"name": "Estación renombrada"},
        headers=user["headers"],
    )

    assert response.status_code == 200
    after = database.fetch_one(
        """
        SELECT count(*) AS total FROM public.audit_events
        WHERE resource_type = 'station' AND resource_id = %s
        """,
        (station["id"],),
    )["total"]
    event = database.fetch_one(
        """
        SELECT actor, action, organization_id, metadata
        FROM public.audit_events
        WHERE resource_type = 'station' AND resource_id = %s
        """,
        (station["id"],),
    )
    assert after - before == 1
    assert event["actor"] == user["id"]
    assert event["action"] == "update"
    assert event["organization_id"] == organization["id"]
    assert event["metadata"] == {"changed_fields": ["name"]}
