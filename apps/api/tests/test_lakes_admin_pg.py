"""`PATCH /api/v1/lakes/{lake_id}` y `DELETE /api/v1/lakes/{lake_id}` contra PostgreSQL
REAL (esquema desplegado, `schema_pg_real.sql`).

Sin FakeSupabase, sin mocks de BD y sin `dependency_overrides`: usuarios, lagos,
organizaciones, estaciones y auditoría son filas sintéticas reales que se borran por
id al terminar (`pg_cleanup` también borra los `audit_events` de los lagos).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import pytest

from apps.api.app.core import database
from apps.api.app.core.auth import create_access_token
from apps.api.app.core.database import Jsonb
from apps.api.tests.test_lakes_pg import (
    DETAIL_KEYS,
    INVALID_GEOMETRIES,
    POLYGON,
    UNREACHABLE_DSN,
)
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

LAKES_PATH = "/api/v1/lakes"
LAKE_PATH = "/api/v1/lakes/{lake_id}"
FORBIDDEN_UPDATE = "No tienes permisos para actualizar lagos."
FORBIDDEN_DISABLE = "No tienes permisos para desactivar lagos."
FORBIDDEN_STATUS = "No tienes permisos para cambiar el estado de un lago."
NAME_CONFLICT = "Ya existe un lago con ese nombre."

# Geometría SINTÉTICA alternativa (no representa un lago real).
OTHER_POLYGON: dict[str, Any] = {
    "type": "Polygon",
    "coordinates": [
        [[-73.0, -40.0], [-72.9, -40.0], [-72.9, -40.1], [-73.0, -40.1], [-73.0, -40.0]]
    ],
}


def _tag() -> str:
    return uuid4().hex[:10]


def _name(label: str = "Lago") -> str:
    return f"{label} Admin Pytest {_tag()}"


def _url(lake_id: Any) -> str:
    return f"{LAKES_PATH}/{lake_id}"


def _assert_correlation(response) -> dict[str, Any]:
    body = response.json()
    assert response.headers["x-correlation-id"] == body["correlation_id"]
    return body


def _stored(lake_id: Any) -> dict[str, Any]:
    return database.fetch_one(
        """
        SELECT name, region, description, status, is_active, geom,
               jsonb_typeof(geom) AS geom_type, organization_id, updated_at
        FROM public.lakes WHERE id = %s
        """,
        (str(lake_id),),
    )


def _audit_events(lake_id: Any) -> list[dict[str, Any]]:
    return database.fetch_all(
        """
        SELECT actor, action, organization_id, metadata
        FROM public.audit_events
        WHERE resource_type = 'lake' AND resource_id = %s
        ORDER BY event_date, id
        """,
        (str(lake_id),),
    )


@pytest.fixture
def make_lake(pg_cleanup) -> Callable[..., dict[str, Any]]:
    """Inserta un lago sintético con estado, descripción y organización a elección."""

    def factory(
        *,
        name: str | None = None,
        status: str = "active",
        description: str | None = "Ficha sintética",
        organization_id: Any = None,
    ) -> dict[str, Any]:
        lake = database.fetch_one(
            """
            INSERT INTO public.lakes
                (name, region, description, geom, status, organization_id)
            VALUES (%s, %s, %s, %s, %s, %s)
            RETURNING id, name, region, description, status, geom, organization_id,
                      created_at, updated_at
            """,
            (
                name or _name(),
                f"Región Admin Pytest {_tag()}",
                description,
                Jsonb(POLYGON),
                status,
                organization_id,
            ),
        )
        pg_cleanup.lake_ids.append(str(lake["id"]))
        return lake

    return factory


# --- PATCH /api/v1/lakes/{lake_id} ---------------------------------------------------


@pytest.mark.parametrize("role", ["administrador", "supervisor"])
def test_patch_actualiza_solo_lo_enviado_y_audita_en_la_misma_transaccion(
    api_client, create_pg_user, create_pg_organization, make_lake, role
):
    user = create_pg_user(role=role)
    organization = create_pg_organization()
    lake = make_lake(organization_id=organization["id"])

    response = api_client.patch(
        _url(lake["id"]),
        json={"description": "Ficha de monitoreo actualizada."},
        headers=user["headers"],
    )

    assert response.status_code == 200
    body = response.json()
    assert set(body) == DETAIL_KEYS
    assert body["id"] == str(lake["id"])
    assert body["description"] == "Ficha de monitoreo actualizada."
    assert (body["name"], body["region"], body["status"]) == (
        lake["name"],
        lake["region"],
        "active",
    )
    assert body["geom"] == POLYGON
    assert body["stations_count"] == 0
    assert_response_matches_openapi(api_client, LAKE_PATH, "patch", 200, body)

    stored = _stored(lake["id"])
    assert stored["description"] == "Ficha de monitoreo actualizada."
    assert stored["name"] == lake["name"]
    assert stored["updated_at"] > lake["updated_at"]

    [event] = _audit_events(lake["id"])
    assert event["actor"] == user["id"]
    assert event["action"] == "UPDATE"
    assert event["organization_id"] == organization["id"]
    assert event["metadata"] == {"changed_fields": ["description"]}


def test_patch_vacio_o_sin_cambios_devuelve_el_lago_sin_escribir_ni_auditar(
    api_client, create_pg_user, make_lake
):
    admin = create_pg_user(role="administrador")
    lake = make_lake()

    empty = api_client.patch(_url(lake["id"]), json={}, headers=admin["headers"])
    same = api_client.patch(
        _url(lake["id"]),
        json={"name": lake["name"], "description": lake["description"], "geom": POLYGON},
        headers=admin["headers"],
    )

    for response in (empty, same):
        assert response.status_code == 200
        assert response.json()["name"] == lake["name"]
        assert response.json()["description"] == lake["description"]
    assert _stored(lake["id"])["updated_at"] == lake["updated_at"]
    assert _audit_events(lake["id"]) == []


def test_patch_recorta_nombre_y_region_y_reemplaza_la_geometria_como_jsonb(
    api_client, create_pg_user, make_lake
):
    admin = create_pg_user(role="administrador")
    lake = make_lake()
    new_name, new_region = _name("Renombrado"), f"Región Nueva {_tag()}"

    response = api_client.patch(
        _url(lake["id"]),
        json={"name": f"  {new_name} ", "region": f" {new_region}  ", "geom": OTHER_POLYGON},
        headers=admin["headers"],
    )

    assert response.status_code == 200
    body = response.json()
    assert (body["name"], body["region"]) == (new_name, new_region)
    assert body["geom"] == OTHER_POLYGON
    stored = _stored(lake["id"])
    assert stored["geom_type"] == "object"
    assert stored["geom"] == OTHER_POLYGON
    assert (stored["name"], stored["region"]) == (new_name, new_region)
    [event] = _audit_events(lake["id"])
    assert event["metadata"] == {"changed_fields": ["geom", "name", "region"]}

    detail = api_client.get(_url(lake["id"]))
    assert detail.status_code == 200
    assert detail.json()["geom"] == OTHER_POLYGON


def test_patch_con_description_null_la_borra(api_client, create_pg_user, make_lake):
    admin = create_pg_user(role="administrador")
    lake = make_lake(description="Se va a borrar")

    response = api_client.patch(
        _url(lake["id"]), json={"description": None}, headers=admin["headers"]
    )

    assert response.status_code == 200
    assert response.json()["description"] is None
    assert _stored(lake["id"])["description"] is None


def test_patch_ignora_campos_fuera_del_contrato_como_id_e_is_active(
    api_client, create_pg_user, make_lake
):
    admin = create_pg_user(role="administrador")
    lake = make_lake()
    other_id = str(uuid4())

    response = api_client.patch(
        _url(lake["id"]),
        json={"id": other_id, "is_active": False, "description": "Solo esto cambia"},
        headers=admin["headers"],
    )

    assert response.status_code == 200
    assert response.json()["id"] == str(lake["id"])
    stored = _stored(lake["id"])
    assert stored["is_active"] is True
    assert stored["status"] == "active"
    assert stored["description"] == "Solo esto cambia"


@pytest.mark.parametrize("geom", INVALID_GEOMETRIES.values(), ids=INVALID_GEOMETRIES)
def test_patch_con_geometria_invalida_da_422_sin_escribir(
    api_client, create_pg_user, make_lake, geom
):
    admin = create_pg_user(role="administrador")
    lake = make_lake()

    response = api_client.patch(
        _url(lake["id"]), json={"geom": geom}, headers=admin["headers"]
    )

    assert response.status_code == 422
    assert _assert_correlation(response)["error"] == "HTTP Error"
    assert _stored(lake["id"])["geom"] == POLYGON
    assert _audit_events(lake["id"]) == []


def test_patch_con_coordenada_nan_da_422_sin_escribir(
    api_client, create_pg_user, make_lake
):
    admin = create_pg_user(role="administrador")
    lake = make_lake()
    raw_body = (
        '{"geom": {"type": "Polygon", "coordinates": '
        "[[[NaN, -39.2], [-72.0, -39.2], [-72.0, -39.3], [NaN, -39.2]]]}}"
    )

    response = api_client.patch(
        _url(lake["id"]),
        content=raw_body,
        headers={**admin["headers"], "Content-Type": "application/json"},
    )

    assert response.status_code == 422
    assert _stored(lake["id"])["geom"] == POLYGON


@pytest.mark.parametrize(
    "payload",
    [
        {"name": None},
        {"region": None},
        {"geom": None},
        {"status": None},
        {"name": "   "},
        {"region": ""},
        {"status": "archived"},
        {"geom": "POLYGON((-72.1 -39.2, -72.0 -39.2, -72.0 -39.3, -72.1 -39.2))"},
    ],
    ids=[
        "name-null",
        "region-null",
        "geom-null",
        "status-null",
        "nombre-en-blanco",
        "region-vacia",
        "estado-desconocido",
        "geom-wkt",
    ],
)
def test_patch_con_cuerpo_invalido_da_422_de_validacion_sin_escribir(
    api_client, create_pg_user, make_lake, payload
):
    admin = create_pg_user(role="administrador")
    lake = make_lake()

    response = api_client.patch(_url(lake["id"]), json=payload, headers=admin["headers"])

    assert response.status_code == 422
    body = _assert_correlation(response)
    assert body["error"] == "Validation Error"
    assert all("input" not in item for item in body["details"])
    stored = _stored(lake["id"])
    assert (stored["name"], stored["region"], stored["status"]) == (
        lake["name"],
        lake["region"],
        "active",
    )
    assert _audit_events(lake["id"]) == []


def test_patch_con_nombre_de_otro_lago_da_409_sin_escribir(
    api_client, create_pg_user, make_lake
):
    admin = create_pg_user(role="administrador")
    existing = make_lake()
    lake = make_lake()

    response = api_client.patch(
        _url(lake["id"]), json={"name": existing["name"]}, headers=admin["headers"]
    )

    assert response.status_code == 409
    body = _assert_correlation(response)
    assert body["error"] == "HTTP Error"
    assert body["message"] == NAME_CONFLICT
    assert _stored(lake["id"])["name"] == lake["name"]
    assert _audit_events(lake["id"]) == []


def test_supervisor_no_puede_cambiar_el_estado_por_patch(
    api_client, create_pg_user, make_lake
):
    supervisor = create_pg_user(role="supervisor")
    lake = make_lake()

    response = api_client.patch(
        _url(lake["id"]),
        json={"status": "inactive", "description": "Cambio mezclado"},
        headers=supervisor["headers"],
    )

    assert response.status_code == 403
    body = _assert_correlation(response)
    assert body["error"] == "HTTP Error"
    assert body["message"] == FORBIDDEN_STATUS
    stored = _stored(lake["id"])
    assert (stored["status"], stored["is_active"]) == ("active", True)
    assert stored["description"] == lake["description"]
    assert _audit_events(lake["id"]) == []


def test_supervisor_puede_reenviar_el_estado_actual_sin_cambiarlo(
    api_client, create_pg_user, make_lake
):
    # Un formulario que envía todos los campos no debe chocar con el permiso de estado.
    supervisor = create_pg_user(role="supervisor")
    lake = make_lake()

    response = api_client.patch(
        _url(lake["id"]),
        json={"status": "active", "description": "Editado por supervisor"},
        headers=supervisor["headers"],
    )

    assert response.status_code == 200
    assert response.json()["status"] == "active"
    [event] = _audit_events(lake["id"])
    assert event["metadata"] == {"changed_fields": ["description"]}


def test_administrador_desactiva_y_reactiva_por_patch_con_auditoria(
    api_client, create_pg_user, make_lake
):
    admin = create_pg_user(role="administrador")
    lake = make_lake()

    disabled = api_client.patch(
        _url(lake["id"]), json={"status": "inactive"}, headers=admin["headers"]
    )
    assert disabled.status_code == 200
    assert disabled.json()["status"] == "inactive"
    assert _stored(lake["id"])["is_active"] is False
    assert api_client.get(_url(lake["id"])).status_code == 404

    # PATCH alcanza lagos inactivos: es la única forma de reactivarlos.
    enabled = api_client.patch(
        _url(lake["id"]), json={"status": "active"}, headers=admin["headers"]
    )
    assert enabled.status_code == 200
    assert enabled.json()["status"] == "active"
    assert _stored(lake["id"])["is_active"] is True
    assert api_client.get(_url(lake["id"])).status_code == 200

    events = _audit_events(lake["id"])
    assert [event["action"] for event in events] == ["UPDATE", "UPDATE"]
    assert [event["metadata"]["status"] for event in events] == [
        {"from": "active", "to": "inactive"},
        {"from": "inactive", "to": "active"},
    ]


def test_patch_de_lago_inexistente_da_404(api_client, create_pg_user):
    admin = create_pg_user(role="administrador")
    missing = uuid4()

    response = api_client.patch(
        _url(missing), json={"description": "x"}, headers=admin["headers"]
    )

    assert response.status_code == 404
    body = _assert_correlation(response)
    assert body["error"] == "Not Found"
    assert body["message"] == f"El lago con id {missing} no existe."


def test_patch_con_id_que_no_es_uuid_da_422(api_client, create_pg_user):
    admin = create_pg_user(role="administrador")

    response = api_client.patch(
        _url("no-es-un-uuid"), json={"description": "x"}, headers=admin["headers"]
    )

    assert response.status_code == 422
    assert _assert_correlation(response)["error"] == "Validation Error"


def test_patch_sin_token_o_con_token_alterado_da_401(api_client, make_lake):
    lake = make_lake()

    missing = api_client.patch(_url(lake["id"]), json={"description": "x"})
    tampered = api_client.patch(
        _url(lake["id"]),
        json={"description": "x"},
        headers={"Authorization": "Bearer token-alterado"},
    )

    assert missing.status_code == 401
    assert tampered.status_code == 401
    assert _assert_correlation(tampered)["error"] == "Unauthorized"
    assert _stored(lake["id"])["description"] == lake["description"]


@pytest.mark.parametrize("role", ["investigador", "auditor"])
def test_patch_sin_catalog_update_da_403_sin_escribir(
    api_client, create_pg_user, make_lake, role
):
    user = create_pg_user(role=role)
    lake = make_lake()

    response = api_client.patch(
        _url(lake["id"]), json={"description": "x"}, headers=user["headers"]
    )

    assert response.status_code == 403
    assert _assert_correlation(response)["message"] == FORBIDDEN_UPDATE
    assert _stored(lake["id"])["description"] == lake["description"]


def test_patch_usa_el_rol_de_la_bd_y_no_el_del_token(
    api_client, create_pg_user, make_lake
):
    auditor = create_pg_user(role="auditor")
    lake = make_lake()
    # Token firmado con rol "administrador" para un usuario que en la BD es auditor.
    forged = create_access_token(auditor["id"], auditor["email"], "administrador")

    response = api_client.patch(
        _url(lake["id"]),
        json={"description": "x"},
        headers={"Authorization": f"Bearer {forged}"},
    )

    assert response.status_code == 403
    assert _stored(lake["id"])["description"] == lake["description"]


def test_patch_con_bd_caida_da_503_sin_filtrar_detalles(
    api_client, create_pg_user, restore_pg_pool
):
    admin = create_pg_user(role="administrador")
    database.init_db_pool(UNREACHABLE_DSN, timeout=1)

    response = api_client.patch(
        _url(uuid4()), json={"description": "x"}, headers=admin["headers"]
    )

    assert response.status_code == 503
    body = _assert_correlation(response)
    assert body["error"] == "ServiceUnavailable"
    assert "postgresql://" not in response.text


# --- DELETE /api/v1/lakes/{lake_id} --------------------------------------------------


def test_delete_desactiva_el_lago_con_auditoria_y_lo_saca_del_catalogo_publico(
    api_client, create_pg_user, create_pg_organization, create_pg_station, make_lake
):
    admin = create_pg_user(role="administrador")
    organization = create_pg_organization()
    lake = make_lake(organization_id=organization["id"])
    create_pg_station(lake["id"])

    response = api_client.delete(_url(lake["id"]), headers=admin["headers"])

    assert response.status_code == 200
    body = response.json()
    assert set(body) == DETAIL_KEYS
    assert body["id"] == str(lake["id"])
    assert body["status"] == "inactive"
    assert body["geom"] == POLYGON
    assert body["stations_count"] == 1
    assert_response_matches_openapi(api_client, LAKE_PATH, "delete", 200, body)

    stored = _stored(lake["id"])
    assert (stored["status"], stored["is_active"]) == ("inactive", False)
    assert stored["updated_at"] > lake["updated_at"]

    [event] = _audit_events(lake["id"])
    assert event["actor"] == admin["id"]
    assert event["action"] == "DEACTIVATE"
    assert event["organization_id"] == organization["id"]
    assert event["metadata"] == {
        "changed_fields": ["status"],
        "status": {"from": "active", "to": "inactive"},
    }

    assert api_client.get(_url(lake["id"])).status_code == 404
    public = api_client.get(LAKES_PATH, params={"region": lake["region"]}).json()
    assert public["total"] == 0
    inactive = api_client.get(
        LAKES_PATH,
        params={"region": lake["region"], "status": "inactive"},
        headers=admin["headers"],
    ).json()
    assert [item["id"] for item in inactive["items"]] == [str(lake["id"])]


def test_delete_repetido_es_idempotente_y_no_duplica_la_auditoria(
    api_client, create_pg_user, make_lake
):
    admin = create_pg_user(role="administrador")
    lake = make_lake()

    first = api_client.delete(_url(lake["id"]), headers=admin["headers"])
    updated_at = _stored(lake["id"])["updated_at"]
    second = api_client.delete(_url(lake["id"]), headers=admin["headers"])

    assert (first.status_code, second.status_code) == (200, 200)
    assert second.json()["status"] == "inactive"
    assert _stored(lake["id"])["updated_at"] == updated_at
    assert [event["action"] for event in _audit_events(lake["id"])] == ["DEACTIVATE"]


def test_delete_simultaneos_registran_un_solo_evento(
    api_client, create_pg_user, make_lake
):
    # `lock_lake` usa FOR UPDATE: solo la primera solicitud ve el lago activo.
    admin = create_pg_user(role="administrador")
    lake = make_lake()

    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(
            pool.map(
                lambda _: api_client.delete(_url(lake["id"]), headers=admin["headers"]),
                range(5),
            )
        )

    assert [response.status_code for response in responses] == [200] * 5
    assert [event["action"] for event in _audit_events(lake["id"])] == ["DEACTIVATE"]


def test_delete_de_lago_inexistente_da_404(api_client, create_pg_user):
    admin = create_pg_user(role="administrador")
    missing = uuid4()

    response = api_client.delete(_url(missing), headers=admin["headers"])

    assert response.status_code == 404
    body = _assert_correlation(response)
    assert body["error"] == "Not Found"
    assert body["message"] == f"El lago con id {missing} no existe."


def test_delete_con_id_que_no_es_uuid_da_422(api_client, create_pg_user):
    admin = create_pg_user(role="administrador")

    response = api_client.delete(_url("no-es-un-uuid"), headers=admin["headers"])

    assert response.status_code == 422
    assert _assert_correlation(response)["error"] == "Validation Error"


def test_delete_sin_token_da_401(api_client, make_lake):
    lake = make_lake()

    response = api_client.delete(_url(lake["id"]))

    assert response.status_code == 401
    _assert_correlation(response)
    assert _stored(lake["id"])["status"] == "active"


@pytest.mark.parametrize("role", ["supervisor", "investigador", "auditor"])
def test_delete_sin_catalog_disable_da_403_sin_escribir(
    api_client, create_pg_user, make_lake, role
):
    user = create_pg_user(role=role)
    lake = make_lake()

    response = api_client.delete(_url(lake["id"]), headers=user["headers"])

    assert response.status_code == 403
    body = _assert_correlation(response)
    assert body["error"] == "HTTP Error"
    assert body["message"] == FORBIDDEN_DISABLE
    assert _stored(lake["id"])["status"] == "active"
    assert _audit_events(lake["id"]) == []


def test_delete_con_rol_degradado_en_bd_da_403(api_client, create_pg_user, make_lake):
    admin = create_pg_user(role="administrador")
    lake = make_lake()
    database.execute(
        "UPDATE public.users SET role = 'supervisor' WHERE id = %s", (admin["id"],)
    )

    response = api_client.delete(_url(lake["id"]), headers=admin["headers"])

    assert response.status_code == 403
    assert _stored(lake["id"])["status"] == "active"


def test_delete_con_bd_caida_da_503_sin_filtrar_detalles(
    api_client, create_pg_user, restore_pg_pool
):
    admin = create_pg_user(role="administrador")
    database.init_db_pool(UNREACHABLE_DSN, timeout=1)

    response = api_client.delete(_url(uuid4()), headers=admin["headers"])

    assert response.status_code == 503
    body = _assert_correlation(response)
    assert body["error"] == "ServiceUnavailable"
    assert "postgresql://" not in response.text


def test_metadata_de_auditoria_no_copia_la_geometria(
    api_client, create_pg_user, make_lake
):
    admin = create_pg_user(role="administrador")
    lake = make_lake()

    api_client.patch(
        _url(lake["id"]), json={"geom": OTHER_POLYGON}, headers=admin["headers"]
    )

    [event] = _audit_events(lake["id"])
    assert "coordinates" not in json.dumps(event["metadata"])
