"""`GET /api/v1/lakes`, `GET /api/v1/lakes/{lake_id}` y `POST /api/v1/lakes` contra
PostgreSQL REAL (esquema desplegado, `schema_pg_real.sql`).

Sin FakeSupabase, sin mocks de BD y sin `dependency_overrides`: usuarios, lagos,
estaciones y auditoría son filas sintéticas reales que se borran por id al terminar.
Cada prueba usa una región propia para que los totales no dependan de otras filas.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any
from uuid import uuid4

import pytest

from apps.api.app.core import database
from apps.api.app.core.auth import create_access_token
from apps.api.app.core.database import Jsonb
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

LAKES_PATH = "/api/v1/lakes"
UNREACHABLE_DSN = "postgresql://nadie:nada@127.0.0.1:1/inexistente?connect_timeout=1"

# Geometría SINTÉTICA (no representa un lago real).
POLYGON: dict[str, Any] = {
    "type": "Polygon",
    "coordinates": [[[-72.1, -39.2], [-72.0, -39.2], [-72.0, -39.3], [-72.1, -39.2]]],
}
SUMMARY_KEYS = {"id", "name", "region", "description", "status", "stations_count"}
DETAIL_KEYS = SUMMARY_KEYS | {"geom", "created_at", "updated_at"}
FORBIDDEN_INACTIVE = "No tienes permisos para consultar lagos inactivos."
FORBIDDEN_CREATE = "No tienes permisos para crear lagos."


def _tag() -> str:
    return uuid4().hex[:10]


def _region() -> str:
    return f"Región Pytest {_tag()}"


def _name(label: str = "Lago") -> str:
    return f"{label} Pytest {_tag()}"


def _assert_correlation(response) -> dict[str, Any]:
    body = response.json()
    assert response.headers["x-correlation-id"] == body["correlation_id"]
    return body


def _lakes_named(name: str) -> int:
    row = database.fetch_one(
        "SELECT count(*) AS total FROM public.lakes WHERE name = %s", (name,)
    )
    return row["total"]


@pytest.fixture
def insert_lake(pg_cleanup) -> Callable[..., dict[str, Any]]:
    """Inserta un lago sintético con nombre, región y estado a elección."""

    def factory(
        *,
        name: str | None = None,
        region: str | None = None,
        status: str = "active",
        description: str | None = None,
    ) -> dict[str, Any]:
        lake = database.fetch_one(
            """
            INSERT INTO public.lakes (name, region, description, geom, status)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id, name, region, description, status
            """,
            (name or _name(), region or _region(), description, Jsonb(POLYGON), status),
        )
        pg_cleanup.lake_ids.append(str(lake["id"]))
        return lake

    return factory


@pytest.fixture
def track_created_lake(pg_cleanup) -> Iterator[Callable[[Any], None]]:
    """Registra lagos creados por la API para borrarlos junto con su auditoría."""
    created: list[str] = []

    def track(lake_id: Any) -> None:
        created.append(str(lake_id))
        pg_cleanup.lake_ids.append(str(lake_id))

    yield track
    if created:
        database.execute(
            """
            DELETE FROM public.audit_events
            WHERE resource_type = 'lake' AND resource_id = ANY(%s::uuid[])
            """,
            (created,),
        )


# --- GET /api/v1/lakes ---------------------------------------------------------------


def test_listado_publico_devuelve_solo_activos_con_paginacion_estandar(
    api_client, insert_lake
):
    region = _region()
    first = insert_lake(name=_name("Lago A"), region=region, description="Uno")
    second = insert_lake(name=_name("Lago B"), region=region)
    insert_lake(region=region, status="inactive")

    response = api_client.get(LAKES_PATH, params={"region": region})

    assert response.status_code == 200
    body = response.json()
    assert (body["page"], body["page_size"], body["total"]) == (1, 10, 2)
    assert [item["id"] for item in body["items"]] == [
        str(first["id"]),
        str(second["id"]),
    ]
    assert all(set(item) == SUMMARY_KEYS for item in body["items"])
    assert all(item["status"] == "active" for item in body["items"])
    assert body["items"][0]["description"] == "Uno"
    assert body["items"][0]["stations_count"] == 0
    assert_response_matches_openapi(api_client, LAKES_PATH, "get", 200, body)


def test_listado_cuenta_las_estaciones_de_cada_lago(
    api_client, insert_lake, create_pg_station
):
    region = _region()
    lake = insert_lake(region=region)
    create_pg_station(lake["id"])
    create_pg_station(lake["id"])

    items = api_client.get(LAKES_PATH, params={"region": region}).json()["items"]

    assert [item["stations_count"] for item in items] == [2]


def test_filtro_text_busca_en_el_nombre_sin_distinguir_mayusculas(
    api_client, insert_lake
):
    region, tag = _region(), _tag()
    match = insert_lake(name=f"Lago Nadi {tag}", region=region)
    insert_lake(name=f"Laguna Otra {tag}", region=region)

    response = api_client.get(LAKES_PATH, params={"region": region, "text": "NADI"})

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [str(match["id"])]
    assert response.json()["total"] == 1


def test_filtro_text_trata_los_comodines_como_texto_literal(api_client, insert_lake):
    region, tag = _region(), _tag()
    literal = insert_lake(name=f"Lago 100% puro {tag}", region=region)
    insert_lake(name=f"Lago 1000 puro {tag}", region=region)

    percent = api_client.get(LAKES_PATH, params={"region": region, "text": "100%"})
    underscore = api_client.get(LAKES_PATH, params={"region": region, "text": "10_"})

    assert [item["id"] for item in percent.json()["items"]] == [str(literal["id"])]
    assert underscore.json()["items"] == []


def test_filtro_region_es_exacto(api_client, insert_lake):
    region = _region()
    exact = insert_lake(region=region)
    insert_lake(region=f"{region} Norte")

    response = api_client.get(LAKES_PATH, params={"region": region})

    assert [item["id"] for item in response.json()["items"]] == [str(exact["id"])]


def test_paginacion_cuenta_el_total_antes_de_recortar(api_client, insert_lake):
    region, tag = _region(), _tag()
    for index in range(5):
        insert_lake(name=f"Lago {index} Pytest {tag}", region=region)

    pages = [
        api_client.get(
            LAKES_PATH, params={"region": region, "page": page, "limit": 2}
        ).json()
        for page in (1, 2, 3, 4)
    ]

    assert [page["total"] for page in pages] == [5, 5, 5, 5]
    assert [page["page_size"] for page in pages] == [2, 2, 2, 2]
    assert [len(page["items"]) for page in pages] == [2, 2, 1, 0]
    seen = [item["id"] for page in pages for item in page["items"]]
    assert len(seen) == len(set(seen)) == 5


@pytest.mark.parametrize(
    "params",
    [{"text": "ab"}, {"page": 0}, {"limit": 0}, {"limit": 101}, {"page": "uno"}],
    ids=["text-corto", "page-cero", "limit-cero", "limit-101", "page-texto"],
)
def test_listado_valida_los_parametros_con_422(api_client, params):
    response = api_client.get(LAKES_PATH, params=params)

    assert response.status_code == 422
    body = _assert_correlation(response)
    assert body["error"] == "Validation Error"


def test_inactivos_exigen_catalog_disable_leido_desde_la_bd(
    api_client, insert_lake, create_pg_user
):
    region = _region()
    inactive = insert_lake(region=region, status="inactive")
    insert_lake(region=region)
    params = {"region": region, "status": "inactive"}
    auditor = create_pg_user(role="auditor")
    supervisor = create_pg_user(role="supervisor")
    admin = create_pg_user(role="administrador")
    # Token firmado con rol "administrador" para un usuario que en la BD es auditor.
    forged_token = create_access_token(auditor["id"], auditor["email"], "administrador")

    denied = [
        api_client.get(LAKES_PATH, params=params),
        api_client.get(LAKES_PATH, params=params, headers=auditor["headers"]),
        api_client.get(LAKES_PATH, params=params, headers=supervisor["headers"]),
        api_client.get(
            LAKES_PATH,
            params=params,
            headers={"Authorization": f"Bearer {forged_token}"},
        ),
    ]
    for response in denied:
        assert response.status_code == 403
        body = _assert_correlation(response)
        assert body["error"] == "HTTP Error"
        assert body["message"] == FORBIDDEN_INACTIVE

    allowed = api_client.get(LAKES_PATH, params=params, headers=admin["headers"])
    assert allowed.status_code == 200
    assert [item["id"] for item in allowed.json()["items"]] == [str(inactive["id"])]
    assert allowed.json()["items"][0]["status"] == "inactive"

    database.execute(
        "UPDATE public.users SET role = 'auditor' WHERE id = %s", (admin["id"],)
    )
    degraded = api_client.get(LAKES_PATH, params=params, headers=admin["headers"])
    assert degraded.status_code == 403


def test_listado_con_token_invalido_o_usuario_inactivo_da_401(
    api_client, create_pg_user
):
    inactive_user = create_pg_user(status="inactive")

    tampered = api_client.get(
        LAKES_PATH, headers={"Authorization": "Bearer token-alterado"}
    )
    inactive = api_client.get(LAKES_PATH, headers=inactive_user["headers"])

    assert tampered.status_code == 401
    assert _assert_correlation(tampered)["error"] == "Unauthorized"
    assert inactive.status_code == 401
    assert inactive.json()["details"] == {"code": "INACTIVE_USER"}


def test_listado_con_bd_caida_da_503_sin_filtrar_detalles(api_client, restore_pg_pool):
    database.init_db_pool(UNREACHABLE_DSN, timeout=1)

    response = api_client.get(LAKES_PATH)

    assert response.status_code == 503
    body = _assert_correlation(response)
    assert body["error"] == "ServiceUnavailable"
    assert "postgresql://" not in response.text


# --- GET /api/v1/lakes/{lake_id} -------------------------------------------------------


def test_detalle_de_lago_activo_devuelve_geom_como_objeto(api_client, insert_lake):
    lake = insert_lake(description="Ficha sintética")

    response = api_client.get(f"{LAKES_PATH}/{lake['id']}")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == DETAIL_KEYS
    assert body["id"] == str(lake["id"])
    assert body["name"] == lake["name"]
    assert body["description"] == "Ficha sintética"
    assert body["status"] == "active"
    assert body["geom"] == POLYGON
    assert_response_matches_openapi(
        api_client, "/api/v1/lakes/{lake_id}", "get", 200, body
    )


def test_detalle_de_lago_inactivo_o_inexistente_da_404(api_client, insert_lake):
    inactive = insert_lake(status="inactive")

    for lake_id in (inactive["id"], uuid4()):
        response = api_client.get(f"{LAKES_PATH}/{lake_id}")
        assert response.status_code == 404
        assert _assert_correlation(response)["error"] == "Not Found"


def test_detalle_con_id_que_no_es_uuid_da_422(api_client):
    response = api_client.get(f"{LAKES_PATH}/no-es-un-uuid")

    assert response.status_code == 422
    assert _assert_correlation(response)["error"] == "Validation Error"


# --- POST /api/v1/lakes --------------------------------------------------------------


@pytest.mark.parametrize("role", ["administrador", "investigador"])
def test_crear_lago_persiste_en_postgresql_con_auditoria(
    api_client, create_pg_user, track_created_lake, role
):
    user = create_pg_user(role=role)
    payload = {
        "name": _name(),
        "region": _region(),
        "description": "Creado por pytest",
        "geom": POLYGON,
    }

    response = api_client.post(LAKES_PATH, json=payload, headers=user["headers"])

    assert response.status_code == 201
    body = response.json()
    track_created_lake(body["id"])
    assert set(body) == DETAIL_KEYS
    assert {key: body[key] for key in payload} == payload
    assert body["status"] == "active"
    assert body["stations_count"] == 0
    assert_response_matches_openapi(api_client, LAKES_PATH, "post", 201, body)

    stored = database.fetch_one(
        """
        SELECT is_active, jsonb_typeof(geom) AS geom_type, geom
        FROM public.lakes WHERE id = %s
        """,
        (body["id"],),
    )
    assert stored["is_active"] is True
    assert stored["geom_type"] == "object"
    assert stored["geom"] == POLYGON

    audit = database.fetch_one(
        """
        SELECT actor, action, metadata FROM public.audit_events
        WHERE resource_type = 'lake' AND resource_id = %s
        """,
        (body["id"],),
    )
    assert audit["actor"] == user["id"]
    assert audit["action"] == "CREATE"
    assert audit["metadata"] == {"name": payload["name"], "region": payload["region"]}

    detail = api_client.get(f"{LAKES_PATH}/{body['id']}")
    assert detail.status_code == 200
    assert detail.json()["name"] == payload["name"]


def test_crear_lago_recorta_espacios_del_nombre_y_la_region(
    api_client, create_pg_user, track_created_lake
):
    admin = create_pg_user(role="administrador")
    name, region = _name(), _region()

    response = api_client.post(
        LAKES_PATH,
        json={"name": f"  {name}  ", "region": f" {region} ", "geom": POLYGON},
        headers=admin["headers"],
    )

    assert response.status_code == 201
    track_created_lake(response.json()["id"])
    assert (response.json()["name"], response.json()["region"]) == (name, region)
    assert response.json()["description"] is None


def test_crear_lago_sin_token_da_401(api_client):
    response = api_client.post(
        LAKES_PATH, json={"name": _name(), "region": _region(), "geom": POLYGON}
    )

    assert response.status_code == 401
    _assert_correlation(response)


@pytest.mark.parametrize("role", ["supervisor", "auditor"])
def test_crear_lago_sin_catalog_create_da_403_y_no_escribe(
    api_client, create_pg_user, role
):
    user = create_pg_user(role=role)
    name = _name()

    response = api_client.post(
        LAKES_PATH,
        json={"name": name, "region": _region(), "geom": POLYGON},
        headers=user["headers"],
    )

    assert response.status_code == 403
    assert _assert_correlation(response)["message"] == FORBIDDEN_CREATE
    assert _lakes_named(name) == 0


def test_crear_lago_con_nombre_duplicado_da_409_sin_duplicar(
    api_client, create_pg_user, insert_lake
):
    existing = insert_lake()
    admin = create_pg_user(role="administrador")

    response = api_client.post(
        LAKES_PATH,
        json={"name": existing["name"], "region": _region(), "geom": POLYGON},
        headers=admin["headers"],
    )

    assert response.status_code == 409
    body = _assert_correlation(response)
    assert body["error"] == "HTTP Error"
    assert body["message"] == "Ya existe un lago con ese nombre."
    assert _lakes_named(existing["name"]) == 1
    orphan_audit = database.fetch_one(
        """
        SELECT count(*) AS total FROM public.audit_events
        WHERE resource_type = 'lake' AND metadata ->> 'name' = %s
        """,
        (existing["name"],),
    )
    assert orphan_audit["total"] == 0


INVALID_GEOMETRIES = {
    "tipo-point": {"type": "Point", "coordinates": [-72.0, -39.2]},
    "sin-anillos": {"type": "Polygon", "coordinates": []},
    "anillo-corto": {
        "type": "Polygon",
        "coordinates": [[[-72.1, -39.2], [-72.0, -39.2], [-72.1, -39.2]]],
    },
    "anillo-abierto": {
        "type": "Polygon",
        "coordinates": [
            [[-72.1, -39.2], [-72.0, -39.2], [-72.0, -39.3], [-72.1, -39.3]]
        ],
    },
    "longitud-fuera-de-rango": {
        "type": "Polygon",
        "coordinates": [[[-200.0, -39.2], [-72.0, -39.2], [-72.0, -39.3], [-200.0, -39.2]]],
    },
    "latitud-fuera-de-rango": {
        "type": "Polygon",
        "coordinates": [[[-72.1, -95.0], [-72.0, -39.2], [-72.0, -39.3], [-72.1, -95.0]]],
    },
    "coordenada-texto": {
        "type": "Polygon",
        "coordinates": [[["a", -39.2], [-72.0, -39.2], [-72.0, -39.3], ["a", -39.2]]],
    },
    "coordenada-booleana": {
        "type": "Polygon",
        "coordinates": [[[True, -39.2], [-72.0, -39.2], [-72.0, -39.3], [True, -39.2]]],
    },
    "posicion-incompleta": {
        "type": "Polygon",
        "coordinates": [[[-72.1], [-72.0, -39.2], [-72.0, -39.3], [-72.1]]],
    },
}


@pytest.mark.parametrize("geom", INVALID_GEOMETRIES.values(), ids=INVALID_GEOMETRIES)
def test_crear_lago_con_geometria_invalida_da_422_sin_escribir(
    api_client, create_pg_user, geom
):
    admin = create_pg_user(role="administrador")
    name = _name()

    response = api_client.post(
        LAKES_PATH,
        json={"name": name, "region": _region(), "geom": geom},
        headers=admin["headers"],
    )

    assert response.status_code == 422
    assert _assert_correlation(response)["error"] == "HTTP Error"
    assert _lakes_named(name) == 0


def test_crear_lago_con_coordenada_nan_da_422_sin_escribir(api_client, create_pg_user):
    admin = create_pg_user(role="administrador")
    name = _name()
    # JSON con NaN escrito a mano: Python lo acepta al leer el cuerpo.
    raw_body = (
        json.dumps({"name": name, "region": _region()})[:-1]
        + ', "geom": {"type": "Polygon", "coordinates": '
        "[[[NaN, -39.2], [-72.0, -39.2], [-72.0, -39.3], [NaN, -39.2]]]}}"
    )

    response = api_client.post(
        LAKES_PATH,
        content=raw_body,
        headers={**admin["headers"], "Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert _lakes_named(name) == 0


@pytest.mark.parametrize(
    "overrides",
    [
        {"geom": None},
        {"geom": "POLYGON((-72.1 -39.2, -72.0 -39.2, -72.0 -39.3, -72.1 -39.2))"},
        {"name": "   "},
        {"region": ""},
    ],
    ids=["sin-geom", "geom-wkt", "nombre-en-blanco", "region-vacia"],
)
def test_crear_lago_con_cuerpo_invalido_da_422_de_validacion(
    api_client, create_pg_user, overrides
):
    admin = create_pg_user(role="administrador")
    payload = {"name": _name(), "region": _region(), "geom": POLYGON, **overrides}

    response = api_client.post(LAKES_PATH, json=payload, headers=admin["headers"])

    assert response.status_code == 422
    body = _assert_correlation(response)
    assert body["error"] == "Validation Error"
    assert all("input" not in item for item in body["details"])
