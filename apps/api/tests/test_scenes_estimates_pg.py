"""Escenas (`GET /api/v1/scenes`, `GET /api/v1/lakes/{lake_id}/scenes`) y estimaciones
(`GET /api/v1/lakes/{lake_id}/estimates`) contra PostgreSQL REAL (`schema_pg_real.sql`).

Sin FakeSupabase, sin mocks de BD y sin `dependency_overrides`: lagos, estaciones,
escenas, modelos, estimaciones y resultados satelitales son filas SINTÉTICAS reales
que se borran por id al terminar. Al final de cada prueba se verifica que no quede
ninguna fila residual en las tablas usadas.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import uuid4

import pytest
from starlette.routing import NoMatchFound

from apps.api.app.core import database
from apps.api.app.core.database import Jsonb
from apps.api.app.gateway import service_gateway
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

SCENES_PATH = "/api/v1/scenes"
UNREACHABLE_DSN = "postgresql://nadie:nada@127.0.0.1:1/inexistente?connect_timeout=1"
SCENE_KEYS = {"id", "lake_id", "scene_identifier", "acquisition_date", "created_at"}
START, END = date(2026, 11, 5), date(2026, 11, 11)
RANGE = {"start_date": START.isoformat(), "end_date": END.isoformat()}

# Payload SINTÉTICO de una estimación histórica (no son mediciones reales).
HISTORICAL_PAYLOAD: dict[str, Any] = {
    "value": 2.1,
    "unit": "µg/L",
    "variable": "chlorophyll-a",
    "observed_at": "2026-11-10T14:30:00+00:00",
    "status": "experimental",
    "dataset_version": "pytest-dataset-v1",
    "warnings": ["Valor sintético de prueba."],
    "dispersion_between_networks": 0.3,
    "outside_training_range": False,
    "scene_id": None,
}
SATELLITE_PREDICTION: dict[str, Any] = {
    "value": 3.4,
    "unit": "µg/L",
    "variable": "chlorophyll-a",
    "status": "experimental",
    "model_version": "pytest-model-sat",
    "warnings": ["Predicción satelital sintética."],
    "dispersion_between_networks": 0.5,
    "outside_training_range": True,
    "dataset_id": None,
}
SATELLITE_QUALITY: dict[str, Any] = {
    "accepted": True,
    "reasons": [],
    "valid_pixels": 9,
    "total_pixels": 9,
    "valid_fraction": 1.0,
}


def _assert_correlation(response) -> dict[str, Any]:
    body = response.json()
    assert response.headers["x-correlation-id"] == body["correlation_id"]
    return body


def _has_null(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, dict):
        return any(_has_null(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_null(item) for item in value)
    return False


# --- Datos sintéticos y limpieza -----------------------------------------------------

RESIDUAL_TABLES = (
    ("satellite.acquisition_results", "result_ids"),
    ("satellite.acquisition_jobs", "job_ids"),
    ("scientific.backprop_estimates", "estimate_ids"),
    ("scientific.backprop_models", "model_ids"),
    ("satellite.scenes", "scene_ids"),
)
CORE_TABLES = (
    ("public.stations", "station_ids"),
    ("public.lakes", "lake_ids"),
    ("public.organizations", "organization_ids"),
    ("public.users", "user_ids"),
)


class SatelliteCleanup:
    def __init__(self) -> None:
        self.result_ids: list[str] = []
        self.job_ids: list[str] = []
        self.estimate_ids: list[str] = []
        self.model_ids: list[str] = []
        self.scene_ids: list[str] = []

    def purge(self) -> None:
        with database.get_db_connection() as connection:
            for table, attribute in RESIDUAL_TABLES:
                ids = getattr(self, attribute)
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
    leftovers = {}
    for key, tables in (("satellite", RESIDUAL_TABLES), ("core", CORE_TABLES)):
        tracker = trackers.get(key)
        if tracker is None:
            continue
        for table, attribute in tables:
            remaining = _remaining(table, getattr(tracker, attribute))
            if remaining:
                leftovers[table] = remaining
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
    """Inserta `satellite.scenes` (sin escribir la columna generada `capture_date`)."""

    def factory(lake_id: Any, acquisition_date: date) -> dict[str, Any]:
        scene = database.fetch_one(
            """
            INSERT INTO satellite.scenes (lake_id, scene_identifier, acquisition_date)
            VALUES (%s, %s, %s)
            RETURNING id, lake_id, scene_identifier, acquisition_date, created_at,
                      capture_date
            """,
            (lake_id, f"PYTEST_S2_{uuid4().hex[:12]}", acquisition_date),
        )
        sat_cleanup.scene_ids.append(str(scene["id"]))
        return scene

    return factory


@pytest.fixture
def create_model(sat_cleanup: SatelliteCleanup) -> Callable[..., dict[str, Any]]:
    def factory() -> dict[str, Any]:
        model = database.fetch_one(
            """
            INSERT INTO scientific.backprop_models (id, version, artifact, checksum)
            VALUES (%s, %s, %s, %s)
            RETURNING id, version
            """,
            (uuid4(), f"pytest-model-{uuid4().hex[:10]}", Jsonb({}), "pytest-checksum"),
        )
        sat_cleanup.model_ids.append(str(model["id"]))
        return model

    return factory


@pytest.fixture
def create_estimate(sat_cleanup: SatelliteCleanup) -> Callable[..., dict[str, Any]]:
    def factory(
        *, model: dict, lake: dict, station: dict, payload: dict[str, Any]
    ) -> dict[str, Any]:
        estimate = database.fetch_one(
            """
            INSERT INTO scientific.backprop_estimates
                (id, model_id, lake_id, station_id, payload)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id, model_id, lake_id, station_id, payload
            """,
            (uuid4(), model["id"], lake["id"], station["id"], Jsonb(payload)),
        )
        sat_cleanup.estimate_ids.append(str(estimate["id"]))
        return estimate

    return factory


@pytest.fixture
def create_acquisition_result(
    sat_cleanup: SatelliteCleanup,
) -> Callable[..., dict[str, Any]]:
    """Trabajo `succeeded` + resultado en `satellite.acquisition_results`."""

    def factory(
        *,
        lake: dict,
        station: dict,
        prediction: dict[str, Any] | None,
        acquired_at: datetime,
    ) -> dict[str, Any]:
        with database.get_db_connection() as connection:
            job = connection.execute(
                """
                INSERT INTO satellite.acquisition_jobs
                    (id, lake_id, idempotency_key, peer_hash, start_date, end_date,
                     status)
                VALUES (%s, %s, %s, 'pytest-peer', %s, %s, 'succeeded')
                RETURNING id
                """,
                (uuid4(), lake["id"], uuid4(), START, END),
            ).fetchone()
            result = connection.execute(
                """
                INSERT INTO satellite.acquisition_results
                    (id, job_id, station_id, lake_id, scene_id, processing_version,
                     acquired_at, raster_sha256, provenance, quality, prediction)
                VALUES (%s, %s, %s, %s, %s, 'pytest-proc-v1', %s, %s, %s, %s, %s)
                RETURNING id, scene_id, processing_version, raster_sha256
                """,
                (
                    uuid4(),
                    job["id"],
                    station["id"],
                    lake["id"],
                    f"PYTEST_S2_{uuid4().hex[:12]}",
                    acquired_at,
                    "0" * 64,
                    Jsonb({"origen": "pytest"}),
                    Jsonb(SATELLITE_QUALITY),
                    Jsonb(prediction) if prediction is not None else None,
                ),
            ).fetchone()
        sat_cleanup.job_ids.append(str(job["id"]))
        sat_cleanup.result_ids.append(str(result["id"]))
        return result

    return factory


@pytest.fixture
def lake_with_scenes(create_pg_lake, create_scene) -> dict[str, Any]:
    """Lago con 3 escenas dentro del rango (bordes incluidos) y 2 fuera."""
    lake = create_pg_lake()
    inside = [
        create_scene(lake["id"], START),
        create_scene(lake["id"], date(2026, 11, 8)),
        create_scene(lake["id"], END),
    ]
    create_scene(lake["id"], START - timedelta(days=1))
    create_scene(lake["id"], END + timedelta(days=1))
    return {"lake": lake, "inside": inside}


# --- GET /api/v1/scenes --------------------------------------------------------------


def test_scenes_lee_satellite_scenes_inclusivo_y_descendente(
    api_client, create_pg_user, lake_with_scenes
):
    user = create_pg_user()
    lake = lake_with_scenes["lake"]

    response = api_client.get(
        SCENES_PATH,
        params={"lake_id": str(lake["id"]), **RANGE},
        headers=user["headers"],
    )

    assert response.status_code == 200
    body = response.json()
    assert body["page"] == 1 and body["page_size"] == 10 and body["total"] == 3
    assert [item["acquisition_date"] for item in body["items"]] == [
        "2026-11-11",
        "2026-11-08",
        "2026-11-05",
    ]
    expected_ids = {str(scene["id"]) for scene in lake_with_scenes["inside"]}
    assert {item["id"] for item in body["items"]} == expected_ids
    assert all(set(item) == SCENE_KEYS for item in body["items"])
    assert "capture_date" not in response.text
    assert_response_matches_openapi(api_client, SCENES_PATH, "get", 200, body)
    # La columna generada refleja `acquisition_date` (no se escribió).
    assert all(
        scene["capture_date"] == scene["acquisition_date"]
        for scene in lake_with_scenes["inside"]
    )


def test_scenes_pagina_con_total_previo_al_recorte(
    api_client, create_pg_user, lake_with_scenes
):
    user = create_pg_user()
    params = {"lake_id": str(lake_with_scenes["lake"]["id"]), **RANGE}

    first = api_client.get(
        SCENES_PATH, params={**params, "page_size": 2}, headers=user["headers"]
    )
    second = api_client.get(
        SCENES_PATH,
        params={**params, "page": 2, "page_size": 2},
        headers=user["headers"],
    )

    assert first.status_code == second.status_code == 200
    assert [i["acquisition_date"] for i in first.json()["items"]] == [
        "2026-11-11",
        "2026-11-08",
    ]
    assert [i["acquisition_date"] for i in second.json()["items"]] == ["2026-11-05"]
    assert first.json()["total"] == second.json()["total"] == 3


def test_scenes_no_mezcla_escenas_de_otro_lago(
    api_client, create_pg_user, create_pg_lake, create_scene, lake_with_scenes
):
    user = create_pg_user()
    other = create_pg_lake()
    create_scene(other["id"], date(2026, 11, 9))

    response = api_client.get(
        SCENES_PATH,
        params={"lake_id": str(other["id"]), **RANGE},
        headers=user["headers"],
    )

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["lake_id"] == str(other["id"])


def test_scenes_rango_invertido_da_400(api_client, create_pg_user, create_pg_lake):
    user = create_pg_user()
    lake = create_pg_lake()

    response = api_client.get(
        SCENES_PATH,
        params={
            "lake_id": str(lake["id"]),
            "start_date": END.isoformat(),
            "end_date": START.isoformat(),
        },
        headers=user["headers"],
    )

    assert response.status_code == 400
    body = _assert_correlation(response)
    assert body["error"] == "HTTP Error"


def test_scenes_sin_token_token_invalido_o_usuario_inactivo_da_401(
    api_client, create_pg_user, create_pg_lake
):
    lake = create_pg_lake()
    params = {"lake_id": str(lake["id"]), **RANGE}
    inactive_user = create_pg_user(status="inactive")

    missing = api_client.get(SCENES_PATH, params=params)
    tampered = api_client.get(
        SCENES_PATH, params=params, headers={"Authorization": "Bearer token-alterado"}
    )
    inactive = api_client.get(
        SCENES_PATH, params=params, headers=inactive_user["headers"]
    )

    for response in (missing, tampered, inactive):
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        _assert_correlation(response)
    # Sin cabecera responde el esquema Bearer de FastAPI; con token, `AuthException`.
    assert tampered.json()["error"] == inactive.json()["error"] == "Unauthorized"
    assert inactive.json()["details"] == {"code": "INACTIVE_USER"}


def test_scenes_lago_inexistente_o_inactivo_da_404(
    api_client, create_pg_user, create_pg_lake, create_scene
):
    user = create_pg_user()
    inactive = create_pg_lake(status="inactive")
    create_scene(inactive["id"], date(2026, 11, 8))

    for lake_id in (inactive["id"], uuid4()):
        response = api_client.get(
            SCENES_PATH,
            params={"lake_id": str(lake_id), **RANGE},
            headers=user["headers"],
        )
        assert response.status_code == 404
        assert _assert_correlation(response)["error"] == "Not Found"


@pytest.mark.parametrize(
    "params",
    [
        {"start_date": "2026-11-05", "end_date": "2026-11-11"},
        {"lake_id": "no-es-uuid", "start_date": "2026-11-05", "end_date": "2026-11-11"},
        {
            "lake_id": str(uuid4()),
            "start_date": "2026-11-05",
            "end_date": "2026-11-11",
            "page_size": 101,
        },
    ],
    ids=["sin-lake_id", "lake_id-invalido", "page_size-mayor-a-100"],
)
def test_scenes_valida_parametros_con_422(api_client, create_pg_user, params):
    user = create_pg_user()

    response = api_client.get(SCENES_PATH, params=params, headers=user["headers"])

    assert response.status_code == 422
    assert _assert_correlation(response)["error"] == "Validation Error"


def test_scenes_ya_no_pasa_por_el_proxy_hacia_satellite(
    api_client, create_pg_user, lake_with_scenes, monkeypatch
):
    def _proxy_prohibido(*_args, **_kwargs):
        raise AssertionError("/api/v1/scenes no debe reenviarse a satellite")

    monkeypatch.setattr(service_gateway.httpx, "AsyncClient", _proxy_prohibido)
    user = create_pg_user()

    response = api_client.get(
        SCENES_PATH,
        params={"lake_id": str(lake_with_scenes["lake"]["id"]), **RANGE},
        headers=user["headers"],
    )

    assert response.status_code == 200
    assert response.json()["total"] == 3
    with pytest.raises(NoMatchFound):
        api_client.app.url_path_for("proxy_legacy_scenes_root")
    with pytest.raises(NoMatchFound):
        api_client.app.url_path_for("proxy_legacy_scenes_path", path="escena-1")
    # `observations` tampoco pasa por el proxy (AQU-485).
    with pytest.raises(NoMatchFound):
        api_client.app.url_path_for("proxy_legacy_observations_root")
    assert api_client.get(f"{SCENES_PATH}/escena-1").status_code == 404


def test_scenes_con_bd_caida_da_503_sin_filtrar_detalles(
    api_client, create_pg_user, restore_pg_pool
):
    user = create_pg_user()
    database.init_db_pool(UNREACHABLE_DSN, timeout=1)

    response = api_client.get(
        SCENES_PATH, params={"lake_id": str(uuid4()), **RANGE}, headers=user["headers"]
    )

    assert response.status_code == 503
    assert _assert_correlation(response)["error"] == "ServiceUnavailable"
    assert "postgresql://" not in response.text


# --- GET /api/v1/lakes/{lake_id}/scenes ----------------------------------------------


def test_lake_scenes_es_publico_con_page_size_20(api_client, lake_with_scenes):
    lake = lake_with_scenes["lake"]

    response = api_client.get(f"/api/v1/lakes/{lake['id']}/scenes", params=RANGE)

    assert response.status_code == 200
    body = response.json()
    assert body["page"] == 1 and body["page_size"] == 20 and body["total"] == 3
    assert [item["acquisition_date"] for item in body["items"]] == [
        "2026-11-11",
        "2026-11-08",
        "2026-11-05",
    ]
    assert all(set(item) == SCENE_KEYS for item in body["items"])
    assert_response_matches_openapi(
        api_client, "/api/v1/lakes/{lake_id}/scenes", "get", 200, body
    )


def test_lake_scenes_rango_invertido_da_422(api_client, create_pg_lake):
    lake = create_pg_lake()

    response = api_client.get(
        f"/api/v1/lakes/{lake['id']}/scenes",
        params={"start_date": END.isoformat(), "end_date": START.isoformat()},
    )

    assert response.status_code == 422
    body = _assert_correlation(response)
    assert body["error"] == "HTTP Error"


def test_lake_scenes_lago_inexistente_o_inactivo_da_404(
    api_client, create_pg_lake, create_scene
):
    inactive = create_pg_lake(status="inactive")
    create_scene(inactive["id"], date(2026, 11, 8))

    for lake_id in (inactive["id"], uuid4()):
        response = api_client.get(f"/api/v1/lakes/{lake_id}/scenes", params=RANGE)
        assert response.status_code == 404
        assert _assert_correlation(response)["error"] == "Not Found"


# --- GET /api/v1/lakes/{lake_id}/estimates -------------------------------------------


@pytest.fixture
def lake_with_estimates(
    create_pg_lake,
    create_pg_station,
    create_model,
    create_estimate,
    create_acquisition_result,
) -> dict[str, Any]:
    lake = create_pg_lake()
    station = create_pg_station(lake["id"], code="PY-EST-01")
    model = create_model()
    estimate = create_estimate(
        model=model, lake=lake, station=station, payload=HISTORICAL_PAYLOAD
    )
    satellite = create_acquisition_result(
        lake=lake,
        station=station,
        prediction=SATELLITE_PREDICTION,
        acquired_at=datetime(2026, 11, 11, 14, 0, tzinfo=UTC),
    )
    # Resultado sin predicción: nunca se expone (no se inventan valores).
    create_acquisition_result(
        lake=lake,
        station=station,
        prediction=None,
        acquired_at=datetime(2026, 11, 9, 14, 0, tzinfo=UTC),
    )
    return {
        "lake": lake,
        "station": station,
        "model": model,
        "estimate": estimate,
        "satellite": satellite,
    }


def _estimates(api_client, lake_id: Any, headers: dict, include_satellite: bool):
    return api_client.get(
        f"/api/v1/lakes/{lake_id}/estimates",
        params={"include_satellite": str(include_satellite).lower()},
        headers=headers,
    )


def test_estimates_historicas_sin_satelite(
    api_client, create_pg_user, lake_with_estimates
):
    user = create_pg_user()
    data = lake_with_estimates

    response = _estimates(api_client, data["lake"]["id"], user["headers"], False)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["model_status"] == "experimental"
    assert body["scope"] == "historical_dataset_points"
    assert "measurements" not in body
    assert not _has_null(body)
    (item,) = body["items"]
    assert item["id"] == str(data["estimate"]["id"])
    assert item["lake_id"] == str(data["lake"]["id"])
    assert item["model_id"] == str(data["model"]["id"])
    assert item["model_version"] == data["model"]["version"]
    assert item["station_id"] == str(data["station"]["id"])
    assert item["point_id"] == "PY-EST-01"
    assert (item["longitude"], item["latitude"]) == (-72.05, -39.25)
    assert item["value"] == 2.1
    assert item["warnings"] == ["Valor sintético de prueba."]
    assert item["outside_training_range"] is False
    assert "scene_id" not in item and "source" not in item
    assert_response_matches_openapi(
        api_client, "/api/v1/lakes/{lake_id}/estimates", "get", 200, body
    )


def test_estimates_con_satelite_suma_acquisition_results(
    api_client, create_pg_user, lake_with_estimates
):
    user = create_pg_user()
    data = lake_with_estimates

    response = _estimates(api_client, data["lake"]["id"], user["headers"], True)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["scope"] == "historical_and_satellite_points"
    assert not _has_null(body)
    assert [item["id"] for item in body["items"]] == [
        str(data["satellite"]["id"]),
        str(data["estimate"]["id"]),
    ]
    satellite = body["items"][0]
    assert satellite["source"] == "satellite_acquisition"
    assert satellite["scene_id"] == data["satellite"]["scene_id"]
    assert satellite["processing_version"] == "pytest-proc-v1"
    assert satellite["raster_sha256"] == "0" * 64
    assert satellite["quality"] == SATELLITE_QUALITY
    assert satellite["observed_at"].startswith("2026-11-11T14:00:00")
    assert satellite["value"] == 3.4
    assert satellite["point_id"] == "PY-EST-01"
    assert "dataset_id" not in satellite and "raster" not in satellite
    assert_response_matches_openapi(
        api_client, "/api/v1/lakes/{lake_id}/estimates", "get", 200, body
    )


@pytest.mark.parametrize("include_satellite", [False, True])
def test_estimates_sin_filas_devuelve_items_vacios(
    api_client, create_pg_user, create_pg_lake, include_satellite
):
    user = create_pg_user()
    lake = create_pg_lake()

    response = _estimates(api_client, lake["id"], user["headers"], include_satellite)

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["items"] == []
    assert "measurements" not in body
    assert body["model_status"] == "experimental"


def test_estimates_omite_payload_incompleto_sin_inventar_valores(
    api_client,
    create_pg_user,
    create_pg_lake,
    create_pg_station,
    create_model,
    create_estimate,
):
    user = create_pg_user()
    lake = create_pg_lake()
    station = create_pg_station(lake["id"])
    model = create_model()
    incomplete = {key: v for key, v in HISTORICAL_PAYLOAD.items() if key != "value"}
    create_estimate(model=model, lake=lake, station=station, payload=incomplete)
    valid = create_estimate(
        model=model, lake=lake, station=station, payload=HISTORICAL_PAYLOAD
    )

    response = _estimates(api_client, lake["id"], user["headers"], False)

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [str(valid["id"])]


def test_estimates_sin_token_da_401(api_client, create_pg_lake):
    lake = create_pg_lake()

    response = api_client.get(f"/api/v1/lakes/{lake['id']}/estimates")

    assert response.status_code == 401
    _assert_correlation(response)
    assert response.headers["www-authenticate"] == "Bearer"


def test_estimates_lago_no_disponible_da_404(
    api_client, create_pg_user, create_pg_lake
):
    user = create_pg_user()
    inactive = create_pg_lake(status="inactive")

    for lake_id in (inactive["id"], uuid4()):
        response = _estimates(api_client, lake_id, user["headers"], True)
        assert response.status_code == 404
        assert _assert_correlation(response)["error"] == "Not Found"


def test_estimates_con_bd_caida_da_503(api_client, create_pg_user, restore_pg_pool):
    user = create_pg_user()
    database.init_db_pool(UNREACHABLE_DSN, timeout=1)

    response = _estimates(api_client, uuid4(), user["headers"], False)

    assert response.status_code == 503
    assert _assert_correlation(response)["error"] == "ServiceUnavailable"
