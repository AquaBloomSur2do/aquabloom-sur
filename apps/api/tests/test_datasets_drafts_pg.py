"""Borradores de datasets, validación de candidatos y manifiesto contra PostgreSQL REAL.

- `POST /api/v1/datasets/candidates`, `/decisions`, `/versions` y `/manifests`: acceso
  público; 422 con cuerpo inválido y 501 (`HTTP Error`, `Error interno del servicio.`)
  con cuerpo válido, sin guardar nada.
- `POST /api/v1/datasets/candidates/validate`: Bearer; 200 o 422 (validación pura).
- `GET /api/v1/datasets/{dataset_id}/versions/{version_id}/manifest`: Bearer; datos
  SOLO de la versión pedida (escenas de `dataset.memberships`, sus observaciones y
  las muestras de esas observaciones), checksums determinísticos, 401/403/404/503.

Sin FakeSupabase, sin mocks de BD y sin `dependency_overrides`. Todos los datos son
sintéticos y se borran por id; al final se comprueba que no quede ninguna fila.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from apps.api.app.core import database
from apps.api.app.core.database import Jsonb
from apps.api.app.domains.dataset import drafts_service_dataset
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

UNREACHABLE_DSN = "postgresql://nadie:nada@127.0.0.1:1/inexistente?connect_timeout=1"
VALIDATE_PATH = "/api/v1/datasets/candidates/validate"
MANIFEST_TEMPLATE = "/api/v1/datasets/{dataset_id}/versions/{version_id}/manifest"
NOT_IMPLEMENTED_MESSAGE = "Error interno del servicio."
DATASET_TABLES = (
    "dataset.datasets",
    "dataset.versions",
    "dataset.memberships",
    "dataset.decisions",
    "dataset.training_manifests",
)
# Cuerpos SINTÉTICOS válidos para los cuatro borradores (ejemplos del contrato).
VALID_DRAFTS: dict[str, dict[str, Any]] = {
    "/api/v1/datasets/candidates": {
        "lake_id": "56b61000-9d1e-4c71-af3b-000000000006",
        "data_uri": "s3://ejemplo/datos/lr-01.csv",
    },
    "/api/v1/datasets/decisions": {
        "candidate_id": "56b61000-9d1e-4c71-af3b-000000000013",
        "decision": "APPROVED",
        "comments": "Variables revisadas.",
    },
    "/api/v1/datasets/versions": {
        "tag": "v1.0.0",
        "changelog": "Primera versión piloto.",
    },
    "/api/v1/datasets/manifests": {
        "version_id": "56b61000-9d1e-4c71-af3b-000000000015",
        "file_paths": ["ingesta/lr-01.csv"],
        "checksum": "cf395e800c6396b39d0f0dfea649a8944ee39e6550371649acbcf1471a2730ee",
    },
}
INVALID_DRAFTS: list[tuple[str, dict[str, Any]]] = [
    ("/api/v1/datasets/candidates", {"data_uri": "s3://x"}),
    ("/api/v1/datasets/candidates", {"lake_id": "no-es-uuid", "data_uri": "s3://x"}),
    (
        "/api/v1/datasets/candidates",
        {"lake_id": str(uuid4()), "data_uri": "s3://x", "status": "OTRO"},
    ),
    ("/api/v1/datasets/decisions", {"candidate_id": str(uuid4()), "decision": "MAYBE"}),
    ("/api/v1/datasets/decisions", {"decision": "APPROVED"}),
    ("/api/v1/datasets/versions", {"changelog": "sin tag"}),
    ("/api/v1/datasets/versions", {"tag": "v1"}),
    (
        "/api/v1/datasets/manifests",
        {"version_id": str(uuid4()), "file_paths": [], "checksum": "x"},
    ),
    (
        "/api/v1/datasets/manifests",
        {"version_id": str(uuid4()), "file_paths": ["a"] * 51, "checksum": "x"},
    ),
    ("/api/v1/datasets/manifests", {"version_id": str(uuid4()), "file_paths": ["a"]}),
]
VALIDATION_BODY = {
    "candidate_id": "56b61000-9d1e-4c71-af3b-000000000013",
    "acquisition_date": "2026-11-11T14:30:00Z",
    "variables": [
        {"variable": "temperatura", "unit": "°C"},
        {"variable": "ph", "unit": "adimensional"},
    ],
}


# --- Fixtures -----------------------------------------------------------------------


class SatelliteCleanup:
    """Escenas y observaciones (antes que los lagos: `scenes.lake_id` no tiene CASCADE)."""

    def __init__(self) -> None:
        self.scene_ids: list[str] = []
        self.observation_ids: list[str] = []

    def purge(self) -> None:
        with database.get_db_connection() as connection:
            for table, ids in (
                ("satellite.spectral_observations", self.observation_ids),
                ("satellite.scenes", self.scene_ids),
            ):
                if ids:
                    connection.execute(
                        f"DELETE FROM {table} WHERE id = ANY(%s::uuid[])", (ids,)
                    )


def _count(table: str, ids: list[str]) -> int:
    if not ids:
        return 0
    row = database.fetch_one(
        f"SELECT count(*) AS total FROM {table} WHERE id = ANY(%s::uuid[])", (ids,)
    )
    return int(row["total"])


@pytest.fixture(autouse=True)
def no_residual_rows(pg_pool: None) -> Iterator[dict[str, Any]]:
    """Se cierra AL FINAL: 0 filas sintéticas residuales tras todas las limpiezas."""
    trackers: dict[str, Any] = {}
    yield trackers
    core, sat = trackers.get("core"), trackers.get("sat")
    if core is not None:
        assert _count("public.samples", core.sample_ids) == 0
        assert _count("public.lakes", core.lake_ids) == 0
        assert _count("public.organizations", core.organization_ids) == 0
    if sat is not None:
        assert _count("satellite.scenes", sat.scene_ids) == 0
        assert _count("satellite.spectral_observations", sat.observation_ids) == 0
    for dataset_id in trackers.get("datasets", []):
        assert _count("dataset.datasets", [dataset_id]) == 0


@pytest.fixture
def world(
    no_residual_rows,
    pg_cleanup,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_station,
) -> Iterator[dict[str, Any]]:
    """Organización con un miembro, un lago, una estación y helpers de inserción."""
    sat = SatelliteCleanup()
    no_residual_rows["core"] = pg_cleanup
    no_residual_rows["sat"] = sat
    no_residual_rows["datasets"] = []
    member = create_pg_user(role="investigador")
    organization = create_pg_organization(members=[(member, "member")])
    lake = create_pg_lake(organization_id=organization["id"])
    station = create_pg_station(lake["id"])

    def make_dataset(organization_id: Any = None, *, version_number: int = 1):
        dataset = database.fetch_one(
            "INSERT INTO dataset.datasets (name, organization_id) VALUES (%s, %s) RETURNING id",
            (
                f"Dataset Pytest {uuid4().hex[:8]}",
                organization_id or organization["id"],
            ),
        )
        no_residual_rows["datasets"].append(str(dataset["id"]))
        version = database.fetch_one(
            """
            INSERT INTO dataset.versions (dataset_id, version_number, status, state)
            VALUES (%s, %s, 'DRAFT', 'DRAFT') RETURNING id
            """,
            (dataset["id"], version_number),
        )
        return str(dataset["id"]), str(version["id"])

    def add_membership(version_id: str, external_id: str, provider: str = "Sentinel-2"):
        database.execute(
            """
            INSERT INTO dataset.memberships (version_id, scene_provider, scene_external_id)
            VALUES (%s, %s, %s)
            """,
            (version_id, provider, external_id),
        )

    def make_scene(lake_id: Any, identifier: str, *, metadata: dict | None = None):
        scene = database.fetch_one(
            """
            INSERT INTO satellite.scenes (lake_id, scene_identifier, acquisition_date, metadata)
            VALUES (%s, %s, %s, %s) RETURNING id
            """,
            (lake_id, identifier, "2026-11-20", Jsonb(metadata or {})),
        )
        sat.scene_ids.append(str(scene["id"]))
        return str(scene["id"])

    def make_sample(station_id: Any, value: float = 3.2):
        sample = database.fetch_one(
            """
            INSERT INTO public.samples (station_id, collected_at, value, metadata)
            VALUES (%s, %s, %s, '{}'::jsonb) RETURNING id
            """,
            (station_id, datetime(2026, 11, 20, 14, tzinfo=UTC), value),
        )
        pg_cleanup.sample_ids.append(str(sample["id"]))
        return str(sample["id"])

    def make_observation(scene_id: str, sample_id: str, index_value: float = 0.5):
        observation = database.fetch_one(
            """
            INSERT INTO satellite.spectral_observations
                (scene_id, sample_id, bands, spectral_index, index_value, unit, quality)
            VALUES (%s, %s, %s, 'NDCI', %s, 'adimensional', 'OPTIMA') RETURNING id
            """,
            (scene_id, sample_id, Jsonb({"B04": 0.1, "B05": 0.3}), index_value),
        )
        sat.observation_ids.append(str(observation["id"]))
        return str(observation["id"])

    yield {
        "member": member,
        "organization": organization,
        "lake": lake,
        "station": station,
        "make_dataset": make_dataset,
        "add_membership": add_membership,
        "make_scene": make_scene,
        "make_sample": make_sample,
        "make_observation": make_observation,
    }
    sat.purge()


@pytest.fixture
def no_pilot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Sin metadatos del piloto (ruta de configuración inexistente)."""
    monkeypatch.setattr(
        drafts_service_dataset, "PILOT_METADATA_PATH", tmp_path / "no-existe.json"
    )


def _assert_error(response, status_code: int) -> dict[str, Any]:
    assert response.status_code == status_code, response.text
    body = response.json()
    assert response.headers["x-correlation-id"] == body["correlation_id"]
    assert "Traceback" not in response.text
    assert "postgresql://" not in response.text
    return body


def _manifest_path(dataset_id: Any, version_id: Any) -> str:
    return MANIFEST_TEMPLATE.format(dataset_id=dataset_id, version_id=version_id)


def _dataset_table_counts() -> dict[str, int]:
    return {
        table: int(
            database.fetch_one(f"SELECT count(*) AS total FROM {table}")["total"]
        )
        for table in DATASET_TABLES
    }


# --- Borradores: 501 / 422 ------------------------------------------------------------


@pytest.mark.parametrize("path", sorted(VALID_DRAFTS))
def test_valid_draft_returns_501_with_contract_error_and_saves_nothing(
    api_client, path: str
) -> None:
    before = _dataset_table_counts()
    response = api_client.post(
        path, json=VALID_DRAFTS[path], headers={"X-Correlation-ID": "pytest-drafts-501"}
    )
    assert response.status_code == 501, response.text
    assert response.headers["x-correlation-id"] == "pytest-drafts-501"
    assert response.json() == {
        "error": "HTTP Error",
        "message": NOT_IMPLEMENTED_MESSAGE,
        "correlation_id": "pytest-drafts-501",
    }
    assert _dataset_table_counts() == before


@pytest.mark.parametrize("path", sorted(VALID_DRAFTS))
def test_draft_is_public_but_also_accepts_a_token(
    api_client, create_pg_user, path: str
) -> None:
    user = create_pg_user()
    response = api_client.post(path, json=VALID_DRAFTS[path], headers=user["headers"])
    assert _assert_error(response, 501)["message"] == NOT_IMPLEMENTED_MESSAGE


@pytest.mark.parametrize(("path", "body"), INVALID_DRAFTS)
def test_invalid_draft_body_returns_422(api_client, path: str, body) -> None:
    response = api_client.post(path, json=body)
    payload = _assert_error(response, 422)
    assert payload["error"] == "Validation Error"
    assert payload["details"]


def test_draft_without_body_returns_422(api_client) -> None:
    for path in VALID_DRAFTS:
        assert _assert_error(api_client.post(path), 422)["error"] == "Validation Error"


def test_drafts_openapi_still_announces_201(api_client) -> None:
    paths = api_client.get("/openapi.json").json()["paths"]
    for path in VALID_DRAFTS:
        assert "201" in paths[path]["post"]["responses"]
        assert "security" not in paths[path]["post"]


# --- Validación de candidatos -----------------------------------------------------------


def test_validate_candidate_returns_200(api_client, create_pg_user) -> None:
    user = create_pg_user(role="auditor")
    response = api_client.post(
        VALIDATE_PATH, json=VALIDATION_BODY, headers=user["headers"]
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "message": "Validación exitosa. Variables, unidades y fechas son compatibles.",
        "candidate_id": VALIDATION_BODY["candidate_id"],
        "status": "VALIDATED",
    }


def test_validate_accepts_date_without_timezone_as_utc(
    api_client, create_pg_user
) -> None:
    user = create_pg_user()
    body = {**VALIDATION_BODY, "acquisition_date": "2026-11-11T14:30:00"}
    assert (
        api_client.post(VALIDATE_PATH, json=body, headers=user["headers"]).status_code
        == 200
    )


def test_validate_requires_token(api_client) -> None:
    _assert_error(api_client.post(VALIDATE_PATH, json=VALIDATION_BODY), 401)
    tampered = api_client.post(
        VALIDATE_PATH,
        json=VALIDATION_BODY,
        headers={"Authorization": "Bearer token-alterado"},
    )
    assert _assert_error(tampered, 401)["error"] == "Unauthorized"


@pytest.mark.parametrize(
    "overrides",
    [
        {"candidate_id": "no-es-uuid"},
        {"acquisition_date": "no-es-fecha"},
        {"acquisition_date": (datetime.now(UTC) + timedelta(days=1)).isoformat()},
        {"variables": []},
        {"variables": [{"variable": "temperatura", "unit": "°C"}] * 51},
        {"variables": [{"variable": "salinidad", "unit": "psu"}]},
        {"variables": [{"variable": "temperatura", "unit": "kelvin"}]},
        {"variables": [{"variable": "ph"}]},
    ],
)
def test_validate_rejects_invalid_payload(
    api_client, create_pg_user, overrides
) -> None:
    user = create_pg_user()
    response = api_client.post(
        VALIDATE_PATH, json={**VALIDATION_BODY, **overrides}, headers=user["headers"]
    )
    assert _assert_error(response, 422)["error"] == "Validation Error"


# --- Manifiesto -----------------------------------------------------------------------


def test_manifest_contains_only_the_version_data(
    api_client, world, no_pilot, create_pg_user, create_pg_organization, create_pg_lake
) -> None:
    dataset_id, version_id = world["make_dataset"]()
    other_dataset, other_version = world["make_dataset"](version_number=1)

    scene_in = world["make_scene"](
        world["lake"]["id"], "S2_IN_VERSION", metadata={"is_experimental": True}
    )
    scene_out = world["make_scene"](world["lake"]["id"], "S2_OTRA_VERSION")
    sample_a = world["make_sample"](world["station"]["id"], 3.2)
    sample_b = world["make_sample"](world["station"]["id"], 4.8)
    obs_in_1 = world["make_observation"](scene_in, sample_a, 0.4)
    obs_in_2 = world["make_observation"](scene_in, sample_b, 0.6)
    world["make_observation"](scene_out, world["make_sample"](world["station"]["id"]))

    # Escena con el mismo identificador en un lago de OTRA organización: no se cruza.
    other_org = create_pg_organization()
    foreign_lake = create_pg_lake(organization_id=other_org["id"])
    world["make_scene"](foreign_lake["id"], "S2_SOLO_AJENA")

    world["add_membership"](version_id, "S2_IN_VERSION")
    world["add_membership"](version_id, "S2_SOLO_AJENA")
    world["add_membership"](other_version, "S2_OTRA_VERSION")

    response = api_client.get(
        _manifest_path(dataset_id, version_id), headers=world["member"]["headers"]
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert_response_matches_openapi(api_client, MANIFEST_TEMPLATE, "get", 200, body)
    assert body["dataset_id"] == dataset_id
    assert body["version_id"] == version_id
    assert body["version_number"] == "1"
    assert body["pilot_fixture"] is None

    sources = {item["id"]: item for item in body["sources"]}
    assert set(sources) == {scene_in, "S2_SOLO_AJENA"}
    assert sources[scene_in]["source_name"] == "Sentinel-2"
    assert sources[scene_in]["is_experimental"] is True
    assert sources[scene_in]["is_synthetic"] is False
    assert sources["S2_SOLO_AJENA"]["is_experimental"] is False
    assert {item["id"] for item in body["observations"]} == {obs_in_1, obs_in_2}
    assert {item["id"] for item in body["records"]} == {sample_a, sample_b}
    assert [rule["id"] for rule in body["rules"]] == ["rule-01", "rule-02"]
    for item in (
        body["sources"] + body["observations"] + body["records"] + body["rules"]
    ):
        assert len(item["checksum"]) == 64
    assert len(body["manifest_checksum"]) == 64
    assert other_dataset != dataset_id


def test_manifest_checksum_is_deterministic_and_tracks_changes(
    api_client, world, no_pilot
) -> None:
    dataset_id, version_id = world["make_dataset"]()
    scene = world["make_scene"](world["lake"]["id"], "S2_DETERMINISTA")
    world["add_membership"](version_id, "S2_DETERMINISTA")
    world["make_observation"](scene, world["make_sample"](world["station"]["id"]))
    path = _manifest_path(dataset_id, version_id)
    headers = world["member"]["headers"]

    first = api_client.get(path, headers=headers).json()
    second = api_client.get(path, headers=headers).json()
    assert first == second

    world["make_observation"](scene, world["make_sample"](world["station"]["id"]))
    third = api_client.get(path, headers=headers).json()
    assert third["manifest_checksum"] != first["manifest_checksum"]
    assert len(third["observations"]) == 2


def test_manifest_of_empty_version(api_client, world, no_pilot) -> None:
    dataset_id, version_id = world["make_dataset"]()
    body = api_client.get(
        _manifest_path(dataset_id, version_id), headers=world["member"]["headers"]
    ).json()
    assert (
        body["sources"] == [] and body["observations"] == [] and body["records"] == []
    )
    assert len(body["rules"]) == 2


def test_manifest_marks_the_pilot_scene_and_includes_its_fixture(
    api_client, world, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = {
        "dataset_version": "pilot-fixture-v1",
        "dataset_is_synthetic": True,
        "scene_identifier": "SYNTHETIC_SENTINEL2_L2A_PILOT_PYTEST",
        "scene_is_synthetic": True,
        "random_seed": 20250115,
        "inputs": [{"name": "B04", "is_synthetic": True}],
    }
    metadata_path = tmp_path / "metadata.json"
    metadata_path.write_text(
        json.dumps(
            {
                "id": "pilot_pytest",
                "provider": "Sentinel-2",
                "is_synthetic": True,
                "sha256": "a" * 64,
                "pilot_fixture": fixture,
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(drafts_service_dataset, "PILOT_METADATA_PATH", metadata_path)

    dataset_id, version_id = world["make_dataset"]()
    pilot_scene = world["make_scene"](
        world["lake"]["id"], "SYNTHETIC_SENTINEL2_L2A_PILOT_PYTEST"
    )
    real_scene = world["make_scene"](world["lake"]["id"], "S2_REAL")
    world["add_membership"](version_id, "SYNTHETIC_SENTINEL2_L2A_PILOT_PYTEST")
    world["add_membership"](version_id, "S2_REAL")

    body = api_client.get(
        _manifest_path(dataset_id, version_id), headers=world["member"]["headers"]
    ).json()
    sources = {item["id"]: item for item in body["sources"]}
    assert sources[pilot_scene]["is_synthetic"] is True
    assert sources[pilot_scene]["checksum"] == "a" * 64
    assert sources[real_scene]["is_synthetic"] is False
    assert sources[real_scene]["checksum"] != "a" * 64
    assert body["pilot_fixture"] == fixture

    # Una versión sin la escena piloto no incluye su fixture.
    dataset_2, version_2 = world["make_dataset"]()
    world["add_membership"](version_2, "S2_REAL")
    other = api_client.get(
        _manifest_path(dataset_2, version_2), headers=world["member"]["headers"]
    ).json()
    assert other["pilot_fixture"] is None


def test_manifest_404_for_missing_or_foreign_version(
    api_client, world, no_pilot
) -> None:
    dataset_id, version_id = world["make_dataset"]()
    other_dataset, other_version = world["make_dataset"]()
    headers = world["member"]["headers"]
    for path in (
        _manifest_path(dataset_id, uuid4()),
        _manifest_path(dataset_id, other_version),
        _manifest_path(uuid4(), version_id),
        _manifest_path(dataset_id, "no-es-uuid"),
    ):
        assert (
            _assert_error(api_client.get(path, headers=headers), 404)["error"]
            == "Not Found"
        )
    assert other_dataset != dataset_id


def test_manifest_requires_token(api_client, world, no_pilot) -> None:
    dataset_id, version_id = world["make_dataset"]()
    path = _manifest_path(dataset_id, version_id)
    _assert_error(api_client.get(path), 401)
    tampered = api_client.get(path, headers={"Authorization": "Bearer token-alterado"})
    assert _assert_error(tampered, 401)["error"] == "Unauthorized"


def test_manifest_403_without_effective_membership(
    api_client, world, no_pilot, create_pg_user
) -> None:
    dataset_id, version_id = world["make_dataset"]()
    path = _manifest_path(dataset_id, version_id)
    outsider = create_pg_user(role="investigador")
    _assert_error(api_client.get(path, headers=outsider["headers"]), 403)

    inactive = create_pg_user(role="investigador")
    database.execute(
        """
        INSERT INTO public.memberships (user_id, organization_id, role, status)
        VALUES (%s, %s, 'member', 'inactive')
        """,
        (inactive["id"], world["organization"]["id"]),
    )
    _assert_error(api_client.get(path, headers=inactive["headers"]), 403)

    database.execute(
        "UPDATE public.organizations SET status = 'inactive' WHERE id = %s",
        (world["organization"]["id"],),
    )
    _assert_error(api_client.get(path, headers=world["member"]["headers"]), 403)


def test_manifest_global_admin_can_read_any_organization(
    api_client, world, no_pilot, create_pg_user
) -> None:
    dataset_id, version_id = world["make_dataset"]()
    admin = create_pg_user(role="administrador")
    response = api_client.get(
        _manifest_path(dataset_id, version_id), headers=admin["headers"]
    )
    assert response.status_code == 200, response.text


def test_manifest_database_unavailable_returns_503(
    api_client, world, no_pilot, restore_pg_pool
) -> None:
    dataset_id, version_id = world["make_dataset"]()
    database.init_db_pool(UNREACHABLE_DSN, timeout=1)
    response = api_client.get(
        _manifest_path(dataset_id, version_id), headers=world["member"]["headers"]
    )
    assert _assert_error(response, 503)["error"] == "ServiceUnavailable"


# --- Rutas ----------------------------------------------------------------------------


def test_draft_routes_are_served_by_the_drafts_controller() -> None:
    from apps.api.app.domains.dataset import (
        drafts_controller_dataset,
        training_controller_dataset,
    )

    drafts = {
        (method, route.path)
        for route in drafts_controller_dataset.router.routes
        for method in route.methods
    }
    assert drafts == {
        ("POST", "/api/v1/datasets/candidates"),
        ("POST", "/api/v1/datasets/decisions"),
        ("POST", "/api/v1/datasets/versions"),
        ("POST", "/api/v1/datasets/manifests"),
        ("POST", VALIDATE_PATH),
        ("GET", MANIFEST_TEMPLATE),
    }
    legacy = {
        (method, route.path)
        for route in training_controller_dataset.router.routes
        for method in route.methods
    }
    assert drafts.isdisjoint(legacy)
