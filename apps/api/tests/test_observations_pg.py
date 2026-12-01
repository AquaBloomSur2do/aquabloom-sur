"""Alta de escenas (`POST /api/v1/lakes/{lake_id}/scenes`) y observaciones espectrales
(`POST` y `GET /api/v1/observations`) contra PostgreSQL REAL (`schema_pg_real.sql`).

Sin FakeSupabase, sin mocks de BD y sin `dependency_overrides`. Usuarios, organizaciones,
lagos, estaciones, muestras, escenas y observaciones son filas SINTÉTICAS que se borran
por id y en orden de claves foráneas. Al final se verifica que no quede ninguna fila.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any
from uuid import uuid4

import pytest
from starlette.routing import NoMatchFound

from apps.api.app.core import database
from apps.api.app.core.database import Jsonb
from apps.api.app.gateway import service_gateway
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

OBSERVATIONS_PATH = "/api/v1/observations"
UNREACHABLE_DSN = "postgresql://nadie:nada@127.0.0.1:1/inexistente?connect_timeout=1"
SCENE_KEYS = {"id", "lake_id", "scene_identifier", "acquisition_date", "created_at"}
OBSERVATION_KEYS = {
    "id",
    "scene_id",
    "sample_id",
    "bands",
    "spectral_index",
    "index_value",
    "unit",
    "quality",
}
# Valores SINTÉTICOS de prueba (no son mediciones reales).
BANDS = {"B04": 0.1, "B05": 0.3}


def _scenes_path(lake_id: Any) -> str:
    return f"/api/v1/lakes/{lake_id}/scenes"


def _assert_error(response, status_code: int) -> dict[str, Any]:
    assert response.status_code == status_code, response.text
    body = response.json()
    assert response.headers["x-correlation-id"] == body["correlation_id"]
    return body


class SatelliteCleanup:
    """Escenas y observaciones creadas por la prueba (antes que los lagos: sin CASCADE)."""

    def __init__(self) -> None:
        self.observation_ids: list[str] = []
        self.scene_ids: list[str] = []

    def purge(self) -> None:
        with database.get_db_connection() as connection:
            if self.scene_ids:
                # Eventos de alta de escenas (sin FK hacia satellite.scenes).
                connection.execute(
                    """
                    DELETE FROM public.audit_events
                    WHERE resource_type = 'scene' AND resource_id = ANY(%s::uuid[])
                    """,
                    (self.scene_ids,),
                )
            for table, ids in (
                ("satellite.spectral_observations", self.observation_ids),
                ("satellite.scenes", self.scene_ids),
            ):
                if ids:
                    connection.execute(
                        f"DELETE FROM {table} WHERE id = ANY(%s::uuid[])", (ids,)
                    )


def _remaining(table: str, ids: list[str]) -> int:
    if not ids:
        return 0
    row = database.fetch_one(
        f"SELECT count(*) AS total FROM {table} WHERE id = ANY(%s::uuid[])", (ids,)
    )
    return row["total"]


@pytest.fixture(autouse=True)
def residual_rows_check(pg_pool: None) -> Iterator[dict[str, Any]]:
    """Se cierra al FINAL: comprueba 0 filas residuales tras ambas limpiezas."""
    trackers: dict[str, Any] = {}
    yield trackers
    sat, core = trackers.get("satellite"), trackers.get("core")
    leftovers = {}
    checks = []
    if sat is not None:
        checks += [
            ("satellite.spectral_observations", sat.observation_ids),
            ("satellite.scenes", sat.scene_ids),
        ]
    if core is not None:
        checks += [
            ("public.samples", core.sample_ids),
            ("public.stations", core.station_ids),
            ("public.lakes", core.lake_ids),
            ("public.organizations", core.organization_ids),
            ("public.users", core.user_ids),
        ]
    for table, ids in checks:
        if remaining := _remaining(table, ids):
            leftovers[table] = remaining
    if sat is not None and sat.scene_ids:
        audit = database.fetch_one(
            """
            SELECT count(*) AS total FROM public.audit_events
            WHERE resource_type = 'scene' AND resource_id = ANY(%s::uuid[])
            """,
            (sat.scene_ids,),
        )
        if audit["total"]:
            leftovers["public.audit_events (scene)"] = audit["total"]
    assert leftovers == {}, f"Filas residuales tras la limpieza: {leftovers}"


@pytest.fixture
def sat_cleanup(
    pg_cleanup, residual_rows_check: dict[str, Any]
) -> Iterator[SatelliteCleanup]:
    tracker = SatelliteCleanup()
    residual_rows_check["satellite"] = tracker
    residual_rows_check["core"] = pg_cleanup
    yield tracker
    tracker.purge()


@pytest.fixture
def create_scene(sat_cleanup: SatelliteCleanup) -> Callable[..., dict[str, Any]]:
    """Escena insertada directo en `satellite.scenes` (sin `capture_date`)."""

    def factory(lake_id: Any) -> dict[str, Any]:
        scene = database.fetch_one(
            """
            INSERT INTO satellite.scenes (lake_id, scene_identifier, acquisition_date)
            VALUES (%s, %s, '2026-11-11')
            RETURNING id, lake_id, scene_identifier
            """,
            (lake_id, f"PYTEST_S2_{uuid4().hex[:12]}"),
        )
        sat_cleanup.scene_ids.append(str(scene["id"]))
        return scene

    return factory


@pytest.fixture
def create_sample(pg_cleanup) -> Callable[..., dict[str, Any]]:
    """Muestra SINTÉTICA en `public.samples` (requiere una estación)."""

    def factory(station_id: Any) -> dict[str, Any]:
        sample = database.fetch_one(
            """
            INSERT INTO public.samples (station_id, value, metadata)
            VALUES (%s, %s, %s)
            RETURNING id, station_id
            """,
            (station_id, 1.5, Jsonb({"origen": "pytest"})),
        )
        pg_cleanup.sample_ids.append(str(sample["id"]))
        return sample

    return factory


@pytest.fixture
def org_scope(
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_station,
    create_scene,
    create_sample,
) -> dict[str, Any]:
    """Miembro de una organización con un lago, una escena y una muestra de ese lago."""
    member = create_pg_user(role="investigador")
    organization = create_pg_organization(members=[(member, "investigador")])
    lake = create_pg_lake(organization_id=organization["id"])
    station = create_pg_station(lake["id"])
    return {
        "member": member,
        "organization": organization,
        "lake": lake,
        "scene": create_scene(lake["id"]),
        "sample": create_sample(station["id"]),
        "headers": {
            **member["headers"],
            "X-Organization-ID": str(organization["id"]),
        },
    }


def _observation_body(scope: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    return {
        "scene_id": str(scope["scene"]["id"]),
        "sample_id": str(scope["sample"]["id"]),
        "bands": BANDS,
        "spectral_index": "NDCI",
        "index_value": 0.5,
        "unit": "adimensional",
        "quality": "OPTIMA",
        **overrides,
    }


def _post_observation(
    api_client, sat_cleanup: SatelliteCleanup, headers: dict[str, str], body: dict
):
    response = api_client.post(OBSERVATIONS_PATH, json=body, headers=headers)
    if response.status_code == 201:
        sat_cleanup.observation_ids.append(response.json()["id"])
    return response


def _post_scene(api_client, sat_cleanup: SatelliteCleanup, lake_id, headers, body):
    response = api_client.post(_scenes_path(lake_id), json=body, headers=headers)
    if response.status_code == 201:
        sat_cleanup.scene_ids.append(response.json()["id"])
    return response


# --- POST /api/v1/lakes/{lake_id}/scenes ---------------------------------------------


def test_crear_escena_inserta_en_satellite_scenes_con_valores_por_defecto(
    api_client, create_pg_user, create_pg_lake, sat_cleanup
):
    admin = create_pg_user(role="administrador")
    lake = create_pg_lake()
    body = {
        "scene_identifier": "  S2B_L2A_T18HYB_20261111  ",
        "acquisition_date": "2026-11-11",
    }

    response = _post_scene(api_client, sat_cleanup, lake["id"], admin["headers"], body)

    assert response.status_code == 201, response.text
    created = response.json()
    assert set(created) == SCENE_KEYS
    assert created["lake_id"] == str(lake["id"])
    assert created["scene_identifier"] == "S2B_L2A_T18HYB_20261111"
    assert created["acquisition_date"] == "2026-11-11"
    assert_response_matches_openapi(
        api_client,
        "/api/v1/lakes/{lake_id}/scenes",
        "post",
        response.status_code,
        response.json(),
    )
    row = database.fetch_one(
        """
        SELECT provider, metadata, file_references, capture_date::text AS capture_date
        FROM satellite.scenes WHERE id = %s
        """,
        (created["id"],),
    )
    assert row == {
        "provider": "Sentinel-2",
        "metadata": {},
        "file_references": [],
        "capture_date": "2026-11-11",
    }
    audit = database.fetch_all(
        """
        SELECT actor, action, organization_id, metadata
        FROM public.audit_events
        WHERE resource_type = 'scene' AND resource_id = %s
        """,
        (created["id"],),
    )
    assert audit == [
        {
            "actor": admin["id"],
            "action": "create",
            "organization_id": lake["organization_id"],
            "metadata": {"changed_fields": ["acquisition_date", "scene_identifier"]},
        }
    ]


def test_crear_escena_guarda_provider_y_metadata_y_aparece_en_el_listado(
    api_client, create_pg_user, create_pg_lake, sat_cleanup
):
    admin = create_pg_user(role="administrador")
    lake = create_pg_lake()
    body = {
        "scene_identifier": "LC09_SINTETICA_001",
        "acquisition_date": "2026-11-08",
        "provider": "Landsat-9",
        "metadata": {"cloud_cover": 12.5, "origen": "pytest"},
    }

    response = _post_scene(api_client, sat_cleanup, lake["id"], admin["headers"], body)

    assert response.status_code == 201, response.text
    row = database.fetch_one(
        "SELECT provider, metadata, jsonb_typeof(metadata) AS kind "
        "FROM satellite.scenes WHERE id = %s",
        (response.json()["id"],),
    )
    assert row == {
        "provider": "Landsat-9",
        "metadata": {"cloud_cover": 12.5, "origen": "pytest"},
        "kind": "object",
    }
    listing = api_client.get(
        _scenes_path(lake["id"]),
        params={"start_date": "2026-11-01", "end_date": "2026-11-30"},
    )
    assert [item["id"] for item in listing.json()["items"]] == [response.json()["id"]]


def test_escena_duplicada_en_el_mismo_lago_da_409_y_en_otro_lago_201(
    api_client, create_pg_user, create_pg_lake, sat_cleanup
):
    admin = create_pg_user(role="administrador")
    lake, other_lake = create_pg_lake(), create_pg_lake()
    body = {"scene_identifier": "S2_DUPLICADA", "acquisition_date": "2026-11-11"}

    first = _post_scene(api_client, sat_cleanup, lake["id"], admin["headers"], body)
    duplicate = _post_scene(api_client, sat_cleanup, lake["id"], admin["headers"], body)
    elsewhere = _post_scene(
        api_client, sat_cleanup, other_lake["id"], admin["headers"], body
    )

    assert first.status_code == 201
    assert _assert_error(duplicate, 409)["message"] == (
        "El lago ya tiene una escena con ese identificador."
    )
    assert elsewhere.status_code == 201
    total = database.fetch_one(
        "SELECT count(*) AS total FROM satellite.scenes WHERE lake_id = %s",
        (lake["id"],),
    )["total"]
    assert total == 1


def test_crear_escena_en_lago_inexistente_o_inactivo_da_404(
    api_client, create_pg_user, create_pg_lake, sat_cleanup
):
    admin = create_pg_user(role="administrador")
    inactive = create_pg_lake(status="inactive")
    body = {"scene_identifier": "S2_SIN_LAGO", "acquisition_date": "2026-11-11"}

    for lake_id in (uuid4(), inactive["id"]):
        response = _post_scene(api_client, sat_cleanup, lake_id, admin["headers"], body)
        assert _assert_error(response, 404)["error"] == "Not Found"
    assert sat_cleanup.scene_ids == []


def test_crear_escena_exige_catalog_create(
    api_client, create_pg_user, create_pg_lake, sat_cleanup
):
    auditor = create_pg_user(role="auditor")
    lake = create_pg_lake()
    body = {"scene_identifier": "S2_PROHIBIDA", "acquisition_date": "2026-11-11"}

    forbidden = _post_scene(
        api_client, sat_cleanup, lake["id"], auditor["headers"], body
    )
    anonymous = _post_scene(api_client, sat_cleanup, lake["id"], {}, body)

    _assert_error(forbidden, 403)
    _assert_error(anonymous, 401)
    assert sat_cleanup.scene_ids == []


@pytest.mark.parametrize(
    "body",
    [
        {"scene_identifier": "   ", "acquisition_date": "2026-11-11"},
        {"scene_identifier": "S2_X", "acquisition_date": "no-es-fecha"},
        {"scene_identifier": "S2_X"},
        {"scene_identifier": "x" * 256, "acquisition_date": "2026-11-11"},
        {"scene_identifier": "S2_X", "acquisition_date": "2026-11-11", "metadata": []},
    ],
)
def test_crear_escena_con_cuerpo_invalido_da_422(
    api_client, create_pg_user, create_pg_lake, sat_cleanup, body
):
    admin = create_pg_user(role="administrador")
    lake = create_pg_lake()

    response = _post_scene(api_client, sat_cleanup, lake["id"], admin["headers"], body)

    assert _assert_error(response, 422)["error"] == "Validation Error"


# --- POST /api/v1/observations -------------------------------------------------------


def test_crear_observacion_inserta_en_spectral_observations(
    api_client, org_scope, sat_cleanup
):
    response = _post_observation(
        api_client, sat_cleanup, org_scope["headers"], _observation_body(org_scope)
    )

    assert response.status_code == 201, response.text
    created = response.json()
    assert set(created) == OBSERVATION_KEYS
    assert created["scene_id"] == str(org_scope["scene"]["id"])
    assert created["sample_id"] == str(org_scope["sample"]["id"])
    assert created["bands"] == BANDS
    assert created["quality"] == "OPTIMA"
    assert_response_matches_openapi(
        api_client, OBSERVATIONS_PATH, "post", response.status_code, response.json()
    )
    row = database.fetch_one(
        """
        SELECT bands, jsonb_typeof(bands) AS kind, spectral_index, index_value, unit,
               quality
        FROM satellite.spectral_observations WHERE id = %s
        """,
        (created["id"],),
    )
    assert row == {
        "bands": BANDS,
        "kind": "object",
        "spectral_index": "NDCI",
        "index_value": 0.5,
        "unit": "adimensional",
        "quality": "OPTIMA",
    }


def test_observacion_sin_membresia_en_la_organizacion_del_lago_da_403(
    api_client, org_scope, create_pg_user, create_pg_organization, sat_cleanup
):
    outsider = create_pg_user(role="investigador")
    other_org = create_pg_organization(members=[(outsider, "investigador")])
    body = _observation_body(org_scope)

    # Membresía real, pero en OTRA organización: no es la del lago.
    other_headers = {**outsider["headers"], "X-Organization-ID": str(other_org["id"])}
    # Afirma la organización del lago sin ser miembro.
    spoofed_headers = {
        **outsider["headers"],
        "X-Organization-ID": str(org_scope["organization"]["id"]),
    }

    for headers in (other_headers, spoofed_headers):
        response = _post_observation(api_client, sat_cleanup, headers, body)
        _assert_error(response, 403)
    assert sat_cleanup.observation_ids == []


def test_observacion_con_membresia_inactiva_da_403(
    api_client,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_station,
    create_scene,
    create_sample,
    sat_cleanup,
):
    member = create_pg_user()
    organization = create_pg_organization(
        members=[(member, "investigador", "inactive")]
    )
    lake = create_pg_lake(organization_id=organization["id"])
    scope = {
        "scene": create_scene(lake["id"]),
        "sample": create_sample(create_pg_station(lake["id"])["id"]),
    }
    headers = {**member["headers"], "X-Organization-ID": str(organization["id"])}

    response = _post_observation(
        api_client, sat_cleanup, headers, _observation_body(scope)
    )

    _assert_error(response, 403)


@pytest.fixture
def orphan_scope(
    create_pg_lake, create_pg_station, create_scene, create_sample
) -> dict[str, Any]:
    """Lago SIN organización, con una escena y una muestra de ese lago."""
    orphan_lake = create_pg_lake(organization_id=None)
    return {
        "lake": orphan_lake,
        "scene": create_scene(orphan_lake["id"]),
        "sample": create_sample(create_pg_station(orphan_lake["id"])["id"]),
    }


def _get_observations(api_client, scope: dict[str, Any], headers: dict[str, str]):
    return api_client.get(
        OBSERVATIONS_PATH,
        params={
            "scene_id": str(scope["scene"]["id"]),
            "sample_id": str(scope["sample"]["id"]),
        },
        headers=headers,
    )


def test_lago_sin_organizacion_solo_lo_usa_el_administrador_global(
    api_client, orphan_scope, create_pg_user, sat_cleanup
):
    # Decisión de equipo (CONTEXTO §5): sin organización, solo el administrador global.
    admin = create_pg_user(role="administrador")

    post = _post_observation(
        api_client, sat_cleanup, admin["headers"], _observation_body(orphan_scope)
    )
    get = _get_observations(api_client, orphan_scope, admin["headers"])

    assert post.status_code == 201, post.text
    assert get.status_code == 200, get.text
    assert [item["id"] for item in get.json()] == [post.json()["id"]]


@pytest.mark.parametrize("role", ["supervisor", "investigador", "auditor"])
def test_lago_sin_organizacion_da_403_al_resto_de_los_roles(
    api_client, orphan_scope, create_pg_user, create_pg_organization, sat_cleanup, role
):
    user = create_pg_user(role=role)
    organization = create_pg_organization(members=[(user, "administrador")])
    # Ni siendo administrador de una organización: el lago no tiene organización.
    for headers in (
        user["headers"],
        {**user["headers"], "X-Organization-ID": str(organization["id"])},
    ):
        post = _post_observation(
            api_client, sat_cleanup, headers, _observation_body(orphan_scope)
        )
        get = _get_observations(api_client, orphan_scope, headers)
        _assert_error(post, 403)
        _assert_error(get, 403)
    assert sat_cleanup.observation_ids == []


def test_administrador_global_sin_membresia_no_accede_a_lagos_con_organizacion(
    api_client, org_scope, create_pg_user, sat_cleanup
):
    # El rol global no concede acceso a organizaciones ajenas.
    admin = create_pg_user(role="administrador")

    post = _post_observation(
        api_client, sat_cleanup, admin["headers"], _observation_body(org_scope)
    )
    get = _get_observations(api_client, org_scope, admin["headers"])

    _assert_error(post, 403)
    _assert_error(get, 403)


def test_observacion_sin_cabecera_de_organizacion_usa_la_del_lago(
    api_client, org_scope, sat_cleanup
):
    # Contrato: la organización sale del lago de la escena; el header es opcional.
    member_headers = org_scope["member"]["headers"]

    post = _post_observation(
        api_client, sat_cleanup, member_headers, _observation_body(org_scope)
    )
    get = _get_observations(api_client, org_scope, member_headers)

    assert post.status_code == 201, post.text
    assert get.status_code == 200, get.text
    assert [item["id"] for item in get.json()] == [post.json()["id"]]


def test_observacion_sin_cabecera_y_sin_membresia_da_403(
    api_client, org_scope, create_pg_user, sat_cleanup
):
    outsider = create_pg_user(role="investigador")

    post = _post_observation(
        api_client, sat_cleanup, outsider["headers"], _observation_body(org_scope)
    )
    get = _get_observations(api_client, org_scope, outsider["headers"])

    _assert_error(post, 403)
    _assert_error(get, 403)
    assert sat_cleanup.observation_ids == []


def test_cabecera_de_otra_organizacion_da_403_aunque_sea_miembro_del_lago(
    api_client, org_scope, create_pg_organization, sat_cleanup
):
    member = org_scope["member"]
    other_org = create_pg_organization(members=[(member, "investigador")])
    headers = {**member["headers"], "X-Organization-ID": str(other_org["id"])}

    post = _post_observation(
        api_client, sat_cleanup, headers, _observation_body(org_scope)
    )
    get = _get_observations(api_client, org_scope, headers)

    _assert_error(post, 403)
    _assert_error(get, 403)
    assert sat_cleanup.observation_ids == []


def test_observacion_sin_token_da_401(api_client, org_scope, sat_cleanup):
    response = _post_observation(
        api_client,
        sat_cleanup,
        {"X-Organization-ID": str(org_scope["organization"]["id"])},
        _observation_body(org_scope),
    )

    _assert_error(response, 401)
    assert sat_cleanup.observation_ids == []


def test_observacion_con_escena_inexistente_o_de_lago_inactivo_da_404(
    api_client, org_scope, create_pg_lake, create_scene, sat_cleanup
):
    inactive_lake = create_pg_lake(
        organization_id=org_scope["organization"]["id"], status="inactive"
    )
    inactive_scene = create_scene(inactive_lake["id"])

    for scene_id in (uuid4(), inactive_scene["id"]):
        response = _post_observation(
            api_client,
            sat_cleanup,
            org_scope["headers"],
            _observation_body(org_scope, scene_id=str(scene_id)),
        )
        assert _assert_error(response, 404)["message"] == (
            "La escena no existe o su lago no está activo."
        )


def test_observacion_con_muestra_inexistente_da_404_sin_insertar(
    api_client, org_scope, sat_cleanup
):
    response = _post_observation(
        api_client,
        sat_cleanup,
        org_scope["headers"],
        _observation_body(org_scope, sample_id=str(uuid4())),
    )

    assert _assert_error(response, 404)["message"] == "La muestra no existe."
    total = database.fetch_one(
        "SELECT count(*) AS total FROM satellite.spectral_observations WHERE scene_id = %s",
        (org_scope["scene"]["id"],),
    )["total"]
    assert total == 0


def test_observacion_con_muestra_de_otro_lago_da_422(
    api_client, org_scope, create_pg_lake, create_pg_station, create_sample, sat_cleanup
):
    other_lake = create_pg_lake(organization_id=org_scope["organization"]["id"])
    foreign_sample = create_sample(create_pg_station(other_lake["id"])["id"])

    response = _post_observation(
        api_client,
        sat_cleanup,
        org_scope["headers"],
        _observation_body(org_scope, sample_id=str(foreign_sample["id"])),
    )

    assert _assert_error(response, 422)["message"] == (
        "La muestra no pertenece al lago de la escena."
    )


@pytest.mark.parametrize(
    "overrides",
    [
        {"quality": "BUENA"},
        {"bands": {}},
        {"bands": {"B04": "alto"}},
        {"bands": {"B04": True}},
        {"bands": {"B04": 0.1, "B05": False}},
        {"bands": {" ": 0.1}},
        {"spectral_index": "x" * 51},
        {"unit": "   "},
        {"index_value": None},
        {"scene_id": "no-es-uuid"},
    ],
)
def test_observacion_con_cuerpo_invalido_da_422(
    api_client, org_scope, sat_cleanup, overrides
):
    response = _post_observation(
        api_client,
        sat_cleanup,
        org_scope["headers"],
        _observation_body(org_scope, **overrides),
    )

    assert _assert_error(response, 422)["error"] == "Validation Error"
    assert sat_cleanup.observation_ids == []


# --- GET /api/v1/observations --------------------------------------------------------


def test_listar_observaciones_devuelve_las_de_la_escena_y_la_muestra(
    api_client, org_scope, create_pg_station, create_sample, sat_cleanup
):
    headers = org_scope["headers"]
    first = _post_observation(
        api_client, sat_cleanup, headers, _observation_body(org_scope, index_value=0.1)
    )
    second = _post_observation(
        api_client, sat_cleanup, headers, _observation_body(org_scope, index_value=0.2)
    )
    # Otra muestra del mismo lago: no debe aparecer en el filtro.
    other_sample = create_sample(create_pg_station(org_scope["lake"]["id"])["id"])
    _post_observation(
        api_client,
        sat_cleanup,
        headers,
        _observation_body(org_scope, sample_id=str(other_sample["id"])),
    )

    response = api_client.get(
        OBSERVATIONS_PATH,
        params={
            "scene_id": str(org_scope["scene"]["id"]),
            "sample_id": str(org_scope["sample"]["id"]),
        },
        headers=headers,
    )

    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()] == [
        first.json()["id"],
        second.json()["id"],
    ]
    assert all(set(item) == OBSERVATION_KEYS for item in response.json())
    assert_response_matches_openapi(
        api_client, OBSERVATIONS_PATH, "get", response.status_code, response.json()
    )


def test_listar_observaciones_sin_filas_devuelve_lista_vacia(
    api_client, org_scope, sat_cleanup
):
    response = api_client.get(
        OBSERVATIONS_PATH,
        params={
            "scene_id": str(org_scope["scene"]["id"]),
            "sample_id": str(uuid4()),
        },
        headers=org_scope["headers"],
    )

    assert response.status_code == 200
    assert response.json() == []


def test_listar_observaciones_exige_scene_id_y_sample_id(
    api_client, org_scope, sat_cleanup
):
    for params in (
        {"scene_id": str(org_scope["scene"]["id"])},
        {"sample_id": str(org_scope["sample"]["id"])},
    ):
        response = api_client.get(
            OBSERVATIONS_PATH, params=params, headers=org_scope["headers"]
        )
        _assert_error(response, 422)


def test_listar_observaciones_respeta_la_organizacion_del_lago(
    api_client, org_scope, create_pg_user, create_pg_organization, sat_cleanup
):
    outsider = create_pg_user()
    other_org = create_pg_organization(members=[(outsider, "investigador")])

    response = api_client.get(
        OBSERVATIONS_PATH,
        params={
            "scene_id": str(org_scope["scene"]["id"]),
            "sample_id": str(org_scope["sample"]["id"]),
        },
        headers={**outsider["headers"], "X-Organization-ID": str(other_org["id"])},
    )

    _assert_error(response, 403)


def test_listar_observaciones_de_escena_inexistente_da_404(
    api_client, org_scope, sat_cleanup
):
    response = api_client.get(
        OBSERVATIONS_PATH,
        params={"scene_id": str(uuid4()), "sample_id": str(org_scope["sample"]["id"])},
        headers=org_scope["headers"],
    )

    _assert_error(response, 404)


# --- Sin proxy y sin datos de demostración --------------------------------------------


def test_observaciones_no_pasan_por_el_proxy_de_satellite(
    api_client, org_scope, sat_cleanup, monkeypatch
):
    def _proxy_prohibido(*_args, **_kwargs):
        raise AssertionError("/api/v1/observations no debe reenviarse a satellite")

    monkeypatch.setattr(service_gateway.httpx, "AsyncClient", _proxy_prohibido)

    created = _post_observation(
        api_client, sat_cleanup, org_scope["headers"], _observation_body(org_scope)
    )
    listed = api_client.get(
        OBSERVATIONS_PATH,
        params={
            "scene_id": str(org_scope["scene"]["id"]),
            "sample_id": str(org_scope["sample"]["id"]),
        },
        headers=org_scope["headers"],
    )

    assert created.status_code == 201
    assert len(listed.json()) == 1
    with pytest.raises(NoMatchFound):
        api_client.app.url_path_for("proxy_legacy_observations_root")


def test_observaciones_con_bd_caida_da_503_sin_observacion_de_demostracion(
    api_client, org_scope, restore_pg_pool
):
    database.init_db_pool(UNREACHABLE_DSN, timeout=1)

    response = api_client.get(
        OBSERVATIONS_PATH,
        params={"scene_id": str(uuid4()), "sample_id": str(uuid4())},
        headers=org_scope["headers"],
    )

    body = _assert_error(response, 503)
    assert body["error"] == "ServiceUnavailable"
    assert "observations" not in response.text and "NDCI" not in response.text
