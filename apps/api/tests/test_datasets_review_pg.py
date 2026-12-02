"""Revisión, aprobación y estados de datasets contra PostgreSQL REAL (AQU-490).

- `GET /api/v1/datasets/review`: lectores (`admin`, `administrador`, `supervisor`,
  `investigador`, `auditor`) de la organización dueña; paginación por nivel.
- `POST .../memberships/{id}/decisions`, `POST .../versions/{id}/candidates`,
  `PATCH .../versions/{id}/state` y `POST .../versions/{id}/publish`: aprobadores
  (`admin`, `administrador`, `supervisor`).
- Bugs del contrato corregidos: `publish` responde 200 (antes 500) y `candidates`
  responde 201 llenando `scene_provider` (antes 400).
- Al publicar, el CSV (`acquisition_date,ndci,chlorophyll_a`) queda en `STORAGE_ROOT`
  y su SHA-256 coincide con `dataset.training_manifests`.

Sin FakeSupabase, sin mocks de BD y sin `dependency_overrides`. Datos sintéticos que
se borran por id; al final se comprueba que no quede ninguna fila.
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest

from apps.api.app.core import database
from apps.api.app.core.config import settings
from apps.api.app.core.database import Jsonb
from apps.api.app.domains.dataset import review_model_dataset, review_service_dataset
from apps.api.app.domains.dataset.review_schemas_dataset import (
    DatasetVersionStateUpdate,
    VersionState,
)
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

REVIEW_PATH = "/api/v1/datasets/review"
APPROVER_ROLES = ("admin", "administrador", "supervisor")
READER_ONLY_ROLES = ("investigador", "auditor")
CSV_HEADER = ["acquisition_date", "ndci", "chlorophyll_a"]


def _decision_path(membership_id: Any) -> str:
    return f"/api/v1/datasets/memberships/{membership_id}/decisions"


def _candidates_path(version_id: Any) -> str:
    return f"/api/v1/datasets/versions/{version_id}/candidates"


def _state_path(version_id: Any) -> str:
    return f"/api/v1/datasets/versions/{version_id}/state"


def _publish_path(version_id: Any) -> str:
    return f"/api/v1/datasets/versions/{version_id}/publish"


# --- Fixtures -----------------------------------------------------------------------


def _count(table: str, ids: list[str]) -> int:
    if not ids:
        return 0
    row = database.fetch_one(
        f"SELECT count(*) AS total FROM {table} WHERE id = ANY(%s::uuid[])", (ids,)
    )
    return int(row["total"])


@pytest.fixture
def storage_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """`STORAGE_ROOT` de la prueba: carpeta temporal propia (configuración, no BD)."""
    root = tmp_path / "storage"
    root.mkdir()
    monkeypatch.setattr(settings, "storage_root", str(root))
    return root


def _stored_files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file())


@pytest.fixture
def world(
    pg_pool: None,
    pg_cleanup,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_station,
    storage_root: Path,
) -> Iterator[dict[str, Any]]:
    """Una organización con un usuario por rol, lago, estación y helpers de datos."""
    dataset_ids: list[str] = []
    scene_ids: list[str] = []
    observation_ids: list[str] = []

    users = {role: create_pg_user() for role in (*APPROVER_ROLES, *READER_ONLY_ROLES)}
    users["member"] = create_pg_user()
    organization = create_pg_organization(
        members=[(user, role) for role, user in users.items()]
    )
    lake = create_pg_lake(organization_id=organization["id"])
    station = create_pg_station(lake["id"])

    outsider = create_pg_user()
    other_org = create_pg_organization(members=[(outsider, "supervisor")])
    other_lake = create_pg_lake(organization_id=other_org["id"])
    other_station = create_pg_station(other_lake["id"])

    def make_dataset(
        organization_id: Any = None, *, state: str = "DRAFT", version_number: int = 1
    ) -> tuple[str, str]:
        dataset = database.fetch_one(
            """
            INSERT INTO dataset.datasets (name, organization_id)
            VALUES (%s, %s) RETURNING id
            """,
            (
                f"Dataset Pytest {uuid4().hex[:8]}",
                organization_id or organization["id"],
            ),
        )
        dataset_ids.append(str(dataset["id"]))
        version = database.fetch_one(
            """
            INSERT INTO dataset.versions (dataset_id, version_number, status, state)
            VALUES (%s, %s, %s, %s) RETURNING id
            """,
            (dataset["id"], version_number, state, state),
        )
        return str(dataset["id"]), str(version["id"])

    def add_version(dataset_id: str, version_number: int, state: str = "DRAFT") -> str:
        version = database.fetch_one(
            """
            INSERT INTO dataset.versions (dataset_id, version_number, status, state)
            VALUES (%s, %s, %s, %s) RETURNING id
            """,
            (dataset_id, version_number, state, state),
        )
        return str(version["id"])

    def make_scene(lake_id: Any = None, identifier: str | None = None) -> dict:
        scene = database.fetch_one(
            """
            INSERT INTO satellite.scenes
                (lake_id, scene_identifier, acquisition_date, provider)
            VALUES (%s, %s, %s, 'Sentinel-2')
            RETURNING id, scene_identifier, provider
            """,
            (
                lake_id or lake["id"],
                identifier or f"S2_PYTEST_{uuid4().hex[:10]}",
                "2026-11-20",
            ),
        )
        scene_ids.append(str(scene["id"]))
        return scene

    def add_membership(version_id: str, scene: dict) -> str:
        row = database.fetch_one(
            """
            INSERT INTO dataset.memberships (version_id, scene_provider, scene_external_id)
            VALUES (%s, %s, %s) RETURNING id
            """,
            (version_id, scene["provider"], scene["scene_identifier"]),
        )
        return str(row["id"])

    def decide(membership_id: str, decision: str, minutes: int = 0) -> None:
        database.execute(
            """
            INSERT INTO dataset.decisions (membership_id, decision, reason, decided_at)
            VALUES (%s, %s, 'Pytest', now() + make_interval(mins => %s))
            """,
            (membership_id, decision, minutes),
        )

    def make_observation(
        scene: dict,
        value: float | None,
        ndci: float,
        *,
        station_id: Any = None,
        quarantined: bool = False,
    ) -> str:
        sample = database.fetch_one(
            """
            INSERT INTO public.samples (station_id, collected_at, value, metadata)
            VALUES (%s, %s, %s, %s) RETURNING id
            """,
            (
                station_id or station["id"],
                datetime(2026, 11, 20, 14, tzinfo=UTC),
                value,
                Jsonb({"is_quarantined": True} if quarantined else {}),
            ),
        )
        pg_cleanup.sample_ids.append(str(sample["id"]))
        observation = database.fetch_one(
            """
            INSERT INTO satellite.spectral_observations
                (scene_id, sample_id, bands, spectral_index, index_value, unit, quality)
            VALUES (%s, %s, %s, 'NDCI', %s, 'adimensional', 'OPTIMA') RETURNING id
            """,
            (scene["id"], sample["id"], Jsonb({"B04": 0.1, "B05": 0.3}), ndci),
        )
        observation_ids.append(str(observation["id"]))
        return str(observation["id"])

    yield {
        "users": users,
        "outsider": outsider,
        "organization": organization,
        "other_org": other_org,
        "lake": lake,
        "other_lake": other_lake,
        "other_station": other_station,
        "make_dataset": make_dataset,
        "add_version": add_version,
        "make_scene": make_scene,
        "add_membership": add_membership,
        "decide": decide,
        "make_observation": make_observation,
        "storage_root": storage_root,
    }

    with database.get_db_connection() as connection:
        if dataset_ids:
            connection.execute(
                """
                DELETE FROM public.audit_events
                WHERE resource_type = 'dataset' AND resource_id = ANY(%s::uuid[])
                """,
                (dataset_ids,),
            )
            # versions, memberships, decisions y training_manifests: CASCADE.
            connection.execute(
                "DELETE FROM dataset.datasets WHERE id = ANY(%s::uuid[])",
                (dataset_ids,),
            )
        for table, ids in (
            ("satellite.spectral_observations", observation_ids),
            ("satellite.scenes", scene_ids),
        ):
            if ids:
                connection.execute(
                    f"DELETE FROM {table} WHERE id = ANY(%s::uuid[])", (ids,)
                )
    assert _count("dataset.datasets", dataset_ids) == 0
    assert _count("satellite.scenes", scene_ids) == 0
    assert _count("satellite.spectral_observations", observation_ids) == 0


def _assert_error(response, status_code: int) -> dict[str, Any]:
    assert response.status_code == status_code, response.text
    body = response.json()
    assert response.headers["x-correlation-id"] == body["correlation_id"]
    assert "Traceback" not in response.text
    assert "postgresql://" not in response.text
    return body


def _headers(world: dict[str, Any], role: str) -> dict[str, str]:
    return world["users"][role]["headers"]


def _version_row(version_id: str) -> dict[str, Any]:
    return database.fetch_one(
        "SELECT state, status, published_at FROM dataset.versions WHERE id = %s",
        (version_id,),
    )


def _manifest_row(version_id: str) -> dict[str, Any] | None:
    return database.fetch_one(
        """
        SELECT id, storage_path, checksum, variables, sources
        FROM dataset.training_manifests WHERE version_id = %s
        """,
        (version_id,),
    )


def _audit_events(dataset_id: str, action: str) -> list[dict[str, Any]]:
    return database.fetch_all(
        """
        SELECT actor, action, organization_id, metadata
        FROM public.audit_events
        WHERE resource_type = 'dataset' AND resource_id = %s AND action = %s
        ORDER BY event_date
        """,
        (dataset_id, action),
    )


# --- 401: los cinco endpoints exigen Bearer -------------------------------------------


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("get", REVIEW_PATH, None),
        ("post", _publish_path(uuid4()), None),
        ("post", _decision_path(uuid4()), {"decision": "accepted", "reason": "ok"}),
        ("post", _candidates_path(uuid4()), {"candidate_ids": [str(uuid4())]}),
        ("patch", _state_path(uuid4()), {"state": "IN_REVIEW"}),
    ],
)
def test_review_endpoints_require_bearer(api_client, method, path, body) -> None:
    kwargs = {"json": body} if body is not None else {}
    response = getattr(api_client, method)(path, **kwargs)
    _assert_error(response, 401)


# --- GET /review ----------------------------------------------------------------------


@pytest.mark.parametrize("role", (*APPROVER_ROLES, *READER_ONLY_ROLES))
def test_review_lists_datasets_of_the_reader_organization(
    api_client, world, role: str
) -> None:
    dataset_id, version_id = world["make_dataset"](state="IN_REVIEW")
    scene = world["make_scene"]()
    membership_id = world["add_membership"](version_id, scene)
    world["decide"](membership_id, "accepted")
    world["make_dataset"](world["other_org"]["id"])  # de otra organización

    response = api_client.get(REVIEW_PATH, headers=_headers(world, role))

    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["id"] for item in body["items"]] == [dataset_id]
    version = body["items"][0]["versions"][0]
    assert version["id"] == version_id
    assert version["state"] == version["status"] == "IN_REVIEW"
    membership = version["memberships"][0]
    assert membership["id"] == membership_id
    assert membership["scene_provider"] == "Sentinel-2"
    assert membership["scene_external_id"] == scene["scene_identifier"]
    assert membership["decisions"][0]["decision"] == "accepted"
    assert body["has_more"] is False
    assert_response_matches_openapi(api_client, REVIEW_PATH, "get", 200, body)


def test_review_returns_empty_items_without_reader_role(api_client, world) -> None:
    world["make_dataset"]()
    response = api_client.get(REVIEW_PATH, headers=_headers(world, "member"))
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


def test_review_never_shows_datasets_of_other_organizations(api_client, world) -> None:
    own_dataset, _ = world["make_dataset"]()
    foreign_dataset, _ = world["make_dataset"](world["other_org"]["id"])

    outsider = api_client.get(REVIEW_PATH, headers=world["outsider"]["headers"]).json()
    member = api_client.get(REVIEW_PATH, headers=_headers(world, "auditor")).json()

    assert [item["id"] for item in outsider["items"]] == [foreign_dataset]
    assert [item["id"] for item in member["items"]] == [own_dataset]


def test_review_paginates_datasets(api_client, world) -> None:
    first, _ = world["make_dataset"]()
    second, _ = world["make_dataset"]()
    headers = _headers(world, "investigador")

    page_one = api_client.get(REVIEW_PATH, params={"page_size": 1}, headers=headers)
    page_two = api_client.get(
        REVIEW_PATH, params={"page": 2, "page_size": 1}, headers=headers
    )
    page_three = api_client.get(
        REVIEW_PATH, params={"page": 3, "page_size": 1}, headers=headers
    )

    assert page_one.json()["has_more"] is True
    assert page_two.json()["has_more"] is False
    assert page_three.json()["items"] == []
    ids = [page_one.json()["items"][0]["id"], page_two.json()["items"][0]["id"]]
    assert sorted(ids) == sorted([first, second])


def test_review_paginates_versions_and_memberships(api_client, world) -> None:
    dataset_id, first_version = world["make_dataset"]()
    world["add_version"](dataset_id, 2)
    world["add_membership"](first_version, world["make_scene"]())
    world["add_membership"](first_version, world["make_scene"]())
    headers = _headers(world, "auditor")

    versions = api_client.get(
        REVIEW_PATH, params={"version_page_size": 1}, headers=headers
    ).json()
    assert len(versions["items"][0]["versions"]) == 1
    assert versions["has_more_versions"] is True

    memberships = api_client.get(
        REVIEW_PATH, params={"membership_page_size": 1}, headers=headers
    ).json()
    listed = [
        membership
        for version in memberships["items"][0]["versions"]
        for membership in version["memberships"]
    ]
    assert len(listed) == 1
    assert memberships["has_more_memberships"] is True
    assert memberships["membership_page_size"] == 1


def test_review_paginates_organization_memberships(
    api_client, world, create_pg_organization
) -> None:
    reader = world["users"]["supervisor"]
    second_org = create_pg_organization(members=[(reader, "investigador")])
    # Sin rol lector: no cuenta para la paginación de organizaciones.
    create_pg_organization(members=[(reader, "member")])
    own_dataset, _ = world["make_dataset"]()
    second_dataset, _ = world["make_dataset"](second_org["id"])
    params = {"org_membership_page_size": 1}

    first = api_client.get(REVIEW_PATH, params=params, headers=reader["headers"])
    second = api_client.get(
        REVIEW_PATH,
        params={**params, "org_membership_page": 2},
        headers=reader["headers"],
    )
    third = api_client.get(
        REVIEW_PATH,
        params={**params, "org_membership_page": 3},
        headers=reader["headers"],
    )

    assert first.json()["has_more_org_memberships"] is True
    assert second.json()["has_more_org_memberships"] is False
    assert third.json()["items"] == []
    listed = [item["id"] for item in first.json()["items"] + second.json()["items"]]
    assert sorted(listed) == sorted([own_dataset, second_dataset])


def test_review_decisions_are_newest_first_and_paginated(api_client, world) -> None:
    _, version_id = world["make_dataset"]()
    membership_id = world["add_membership"](version_id, world["make_scene"]())
    world["decide"](membership_id, "rejected", minutes=0)
    world["decide"](membership_id, "accepted", minutes=1)

    body = api_client.get(
        REVIEW_PATH,
        params={"decision_page_size": 1},
        headers=_headers(world, "auditor"),
    ).json()

    decisions = body["items"][0]["versions"][0]["memberships"][0]["decisions"]
    assert [decision["decision"] for decision in decisions] == ["accepted"]
    assert body["has_more_decisions"] is True


@pytest.mark.parametrize(
    "params",
    [{"page": 0}, {"page_size": 101}, {"decision_page_size": 0}],
)
def test_review_rejects_invalid_pagination(api_client, world, params) -> None:
    response = api_client.get(
        REVIEW_PATH, params=params, headers=_headers(world, "supervisor")
    )
    assert _assert_error(response, 422)["error"] == "Validation Error"


# --- Decisiones -----------------------------------------------------------------------


@pytest.mark.parametrize("role", APPROVER_ROLES)
def test_approver_registers_decision_with_audit(api_client, world, role: str) -> None:
    dataset_id, version_id = world["make_dataset"](state="IN_REVIEW")
    membership_id = world["add_membership"](version_id, world["make_scene"]())
    user = world["users"][role]

    response = api_client.post(
        _decision_path(membership_id),
        json={"decision": "accepted", "reason": "  Escena revisada.  "},
        headers={**user["headers"], "X-Correlation-ID": "pytest-decision"},
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["membership_id"] == membership_id
    assert body["decision"] == "accepted"
    assert body["reason"] == "Escena revisada."
    assert body["decided_by"] == str(user["id"])
    [event] = _audit_events(dataset_id, "REVIEW_DECISION")
    assert event["actor"] == user["id"]
    assert event["organization_id"] == world["organization"]["id"]
    assert event["metadata"]["decision_id"] == body["id"]
    assert event["metadata"]["version_id"] == version_id
    assert event["metadata"]["correlation_id"] == "pytest-decision"


@pytest.mark.parametrize("role", (*READER_ONLY_ROLES, "member"))
def test_reader_cannot_register_decision(api_client, world, role: str) -> None:
    dataset_id, version_id = world["make_dataset"]()
    membership_id = world["add_membership"](version_id, world["make_scene"]())

    response = api_client.post(
        _decision_path(membership_id),
        json={"decision": "accepted", "reason": "ok"},
        headers=_headers(world, role),
    )

    _assert_error(response, 403)
    assert _audit_events(dataset_id, "REVIEW_DECISION") == []


def test_approver_of_another_organization_gets_403(api_client, world) -> None:
    _, version_id = world["make_dataset"]()
    membership_id = world["add_membership"](version_id, world["make_scene"]())
    response = api_client.post(
        _decision_path(membership_id),
        json={"decision": "accepted", "reason": "ok"},
        headers=world["outsider"]["headers"],
    )
    _assert_error(response, 403)


@pytest.mark.parametrize("state", ["APPROVED", "PUBLISHED", "ARCHIVED"])
def test_decision_on_locked_version_returns_403(api_client, world, state: str) -> None:
    dataset_id, version_id = world["make_dataset"](state=state)
    membership_id = world["add_membership"](version_id, world["make_scene"]())

    response = api_client.post(
        _decision_path(membership_id),
        json={"decision": "rejected", "reason": "tarde"},
        headers=_headers(world, "supervisor"),
    )

    assert state in _assert_error(response, 403)["message"]
    assert _audit_events(dataset_id, "REVIEW_DECISION") == []


def test_decision_for_missing_membership_returns_404(api_client, world) -> None:
    response = api_client.post(
        _decision_path(uuid4()),
        json={"decision": "accepted", "reason": "ok"},
        headers=_headers(world, "admin"),
    )
    _assert_error(response, 404)


@pytest.mark.parametrize(
    "body",
    [
        {"decision": "accepted", "reason": "   "},
        {"decision": "maybe", "reason": "ok"},
        {"decision": "accepted"},
    ],
)
def test_decision_with_invalid_body_returns_422(api_client, world, body) -> None:
    response = api_client.post(
        _decision_path(uuid4()), json=body, headers=_headers(world, "admin")
    )
    assert _assert_error(response, 422)["error"] == "Validation Error"


# --- Candidatos (bug corregido: antes 400 por `scene_provider`) -------------------------


def test_candidates_fill_not_null_columns_and_return_201(api_client, world) -> None:
    _, version_id = world["make_dataset"]()
    scene_a, scene_b = world["make_scene"](), world["make_scene"]()

    response = api_client.post(
        _candidates_path(version_id),
        json={"candidate_ids": [str(scene_a["id"]), str(scene_b["id"])]},
        headers=_headers(world, "supervisor"),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["message"] == "Candidatos incorporados exitosamente."
    assert body["count"] == 2
    assert {item["scene_external_id"] for item in body["inserted"]} == {
        scene_a["scene_identifier"],
        scene_b["scene_identifier"],
    }
    assert all(item["scene_provider"] == "Sentinel-2" for item in body["inserted"])
    assert all(item["version_id"] == version_id for item in body["inserted"])


def test_candidates_already_in_version_are_skipped(api_client, world) -> None:
    _, version_id = world["make_dataset"]()
    scene = world["make_scene"]()
    body = {"candidate_ids": [str(scene["id"]), str(scene["id"])]}
    headers = _headers(world, "administrador")

    first = api_client.post(_candidates_path(version_id), json=body, headers=headers)
    second = api_client.post(_candidates_path(version_id), json=body, headers=headers)

    assert first.status_code == 201, first.text
    assert first.json()["count"] == 1
    assert second.status_code == 201, second.text
    assert second.json() == {
        "message": "Candidatos incorporados exitosamente.",
        "count": 0,
        "inserted": [],
    }


def test_candidates_from_another_organization_return_400(api_client, world) -> None:
    _, version_id = world["make_dataset"]()
    own = world["make_scene"]()
    foreign = world["make_scene"](world["other_lake"]["id"])

    response = api_client.post(
        _candidates_path(version_id),
        json={"candidate_ids": [str(own["id"]), str(foreign["id"]), str(uuid4())]},
        headers=_headers(world, "supervisor"),
    )

    assert str(foreign["id"]) in _assert_error(response, 400)["message"]
    count = database.fetch_one(
        "SELECT count(*) AS total FROM dataset.memberships WHERE version_id = %s",
        (version_id,),
    )
    assert count["total"] == 0


@pytest.mark.parametrize(
    ("role", "state"),
    [
        ("investigador", "DRAFT"),
        ("auditor", "DRAFT"),
        ("member", "DRAFT"),
        ("supervisor", "APPROVED"),
        ("supervisor", "PUBLISHED"),
        ("supervisor", "ARCHIVED"),
    ],
)
def test_candidates_forbidden(api_client, world, role: str, state: str) -> None:
    _, version_id = world["make_dataset"](state=state)
    response = api_client.post(
        _candidates_path(version_id),
        json={"candidate_ids": [str(world["make_scene"]()["id"])]},
        headers=_headers(world, role),
    )
    _assert_error(response, 403)
    count = database.fetch_one(
        "SELECT count(*) AS total FROM dataset.memberships WHERE version_id = %s",
        (version_id,),
    )
    assert count["total"] == 0


def test_candidates_from_inactive_lake_return_400(
    api_client, world, create_pg_lake
) -> None:
    inactive = create_pg_lake(
        organization_id=world["organization"]["id"], status="inactive"
    )
    scene = world["make_scene"](inactive["id"])
    _, version_id = world["make_dataset"]()

    response = api_client.post(
        _candidates_path(version_id),
        json={"candidate_ids": [str(scene["id"])]},
        headers=_headers(world, "supervisor"),
    )

    assert str(scene["id"]) in _assert_error(response, 400)["message"]


def test_candidates_for_missing_version_return_404(api_client, world) -> None:
    response = api_client.post(
        _candidates_path(uuid4()),
        json={"candidate_ids": [str(uuid4())]},
        headers=_headers(world, "supervisor"),
    )
    _assert_error(response, 404)


@pytest.mark.parametrize(
    "body", [{"candidate_ids": []}, {"candidate_ids": ["no-uuid"]}, {}]
)
def test_candidates_with_invalid_body_return_422(api_client, world, body) -> None:
    response = api_client.post(
        _candidates_path(uuid4()), json=body, headers=_headers(world, "supervisor")
    )
    assert _assert_error(response, 422)["error"] == "Validation Error"


# --- PATCH .../state ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "target"),
    [
        ("DRAFT", "IN_REVIEW"),
        ("DRAFT", "ARCHIVED"),
        ("IN_REVIEW", "APPROVED"),
        ("IN_REVIEW", "DRAFT"),
        ("APPROVED", "DRAFT"),
        ("APPROVED", "ARCHIVED"),
        ("PUBLISHED", "ARCHIVED"),
    ],
)
def test_valid_transitions_write_uppercase_state(
    api_client, world, start: str, target: str
) -> None:
    dataset_id, version_id = world["make_dataset"](state=start)
    if target == "APPROVED":  # aprobar exige la revisión completa
        membership_id = world["add_membership"](version_id, world["make_scene"]())
        world["decide"](membership_id, "accepted")

    response = api_client.patch(
        _state_path(version_id),
        json={"state": target.lower()},
        headers=_headers(world, "supervisor"),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == version_id
    assert body["state"] == body["status"] == target
    row = _version_row(version_id)
    assert row["state"] == row["status"] == target
    [event] = _audit_events(dataset_id, "STATE_CHANGE")
    assert event["metadata"]["from"] == start
    assert event["metadata"]["to"] == target
    assert _manifest_row(version_id) is None


@pytest.mark.parametrize(
    ("start", "target"),
    [
        ("DRAFT", "PUBLISHED"),
        ("DRAFT", "APPROVED"),
        ("DRAFT", "DRAFT"),
        ("IN_REVIEW", "PUBLISHED"),
        ("PUBLISHED", "DRAFT"),
        ("PUBLISHED", "APPROVED"),
        ("ARCHIVED", "DRAFT"),
        ("ARCHIVED", "PUBLISHED"),
    ],
)
def test_invalid_transitions_return_400_without_changes(
    api_client, world, start: str, target: str
) -> None:
    dataset_id, version_id = world["make_dataset"](state=start)

    response = api_client.patch(
        _state_path(version_id),
        json={"state": target},
        headers=_headers(world, "admin"),
    )

    assert (
        "Transición de estado no permitida" in _assert_error(response, 400)["message"]
    )
    assert _version_row(version_id)["state"] == start
    assert _audit_events(dataset_id, "STATE_CHANGE") == []
    assert _stored_files(world["storage_root"]) == []


@pytest.mark.parametrize("role", (*READER_ONLY_ROLES, "member"))
def test_state_change_requires_approver(api_client, world, role: str) -> None:
    _, version_id = world["make_dataset"]()
    response = api_client.patch(
        _state_path(version_id),
        json={"state": "IN_REVIEW"},
        headers=_headers(world, role),
    )
    _assert_error(response, 403)
    assert _version_row(version_id)["state"] == "DRAFT"


def test_state_change_by_another_organization_returns_403(api_client, world) -> None:
    _, version_id = world["make_dataset"]()
    response = api_client.patch(
        _state_path(version_id),
        json={"state": "IN_REVIEW"},
        headers=world["outsider"]["headers"],
    )
    _assert_error(response, 403)


def test_state_change_for_missing_version_returns_404(api_client, world) -> None:
    response = api_client.patch(
        _state_path(uuid4()),
        json={"state": "IN_REVIEW"},
        headers=_headers(world, "supervisor"),
    )
    _assert_error(response, 404)


@pytest.mark.parametrize("body", [{"state": "OTRO"}, {}, {"state": 3}])
def test_state_change_with_invalid_body_returns_422(api_client, world, body) -> None:
    response = api_client.patch(
        _state_path(uuid4()), json=body, headers=_headers(world, "supervisor")
    )
    assert _assert_error(response, 422)["error"] == "Validation Error"


# --- Publicación y CSV de entrenamiento ------------------------------------------------


def _version_ready_to_publish(world: dict[str, Any]) -> tuple[str, str]:
    """Versión APPROVED con datos aceptados, rechazados, en cuarentena y ajenos."""
    dataset_id, version_id = world["make_dataset"](state="APPROVED")
    accepted = world["make_scene"]()
    rejected = world["make_scene"]()
    undecided = world["make_scene"]()
    accepted_membership = world["add_membership"](version_id, accepted)
    world["decide"](accepted_membership, "rejected", minutes=0)
    world["decide"](accepted_membership, "accepted", minutes=1)  # la última manda
    world["decide"](world["add_membership"](version_id, rejected), "rejected")
    world["add_membership"](version_id, undecided)

    world["make_observation"](accepted, 12.5, 0.25)
    world["make_observation"](accepted, 3.0, -0.1)
    world["make_observation"](accepted, 99.0, 0.9, quarantined=True)
    world["make_observation"](accepted, None, 0.4)
    world["make_observation"](rejected, 7.0, 0.3)
    world["make_observation"](undecided, 8.0, 0.35)
    # Escena con el MISMO identificador en un lago de otra organización.
    foreign = world["make_scene"](
        world["other_lake"]["id"], accepted["scene_identifier"]
    )
    world["make_observation"](
        foreign, 50.0, 0.8, station_id=world["other_station"]["id"]
    )
    return dataset_id, version_id


def _read_csv(storage_root: Path, storage_path: str) -> tuple[bytes, list[list[str]]]:
    content = (storage_root / storage_path).read_bytes()
    return content, list(csv.reader(io.StringIO(content.decode("utf-8"))))


def _assert_training_csv(world: dict[str, Any], version_id: str) -> dict[str, Any]:
    manifest = _manifest_row(version_id)
    assert manifest is not None
    assert manifest["storage_path"].startswith("training/")
    content, rows = _read_csv(world["storage_root"], manifest["storage_path"])
    assert hashlib.sha256(content).hexdigest() == manifest["checksum"]
    assert manifest["variables"] == CSV_HEADER
    assert rows[0] == CSV_HEADER
    assert sorted(rows[1:]) == sorted(
        [["2026-11-20", "0.25", "12.5"], ["2026-11-20", "-0.1", "3.0"]]
    )
    assert len(manifest["sources"]) == 1
    assert _stored_files(world["storage_root"]) == [
        world["storage_root"] / manifest["storage_path"]
    ]
    return manifest


@pytest.mark.parametrize("role", APPROVER_ROLES)
def test_patch_to_published_writes_csv_and_manifest(
    api_client, world, role: str
) -> None:
    dataset_id, version_id = _version_ready_to_publish(world)

    response = api_client.patch(
        _state_path(version_id),
        json={"state": "PUBLISHED"},
        headers=_headers(world, role),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["state"] == body["status"] == "PUBLISHED"
    assert body["published_at"] is not None
    manifest = _assert_training_csv(world, version_id)
    [event] = _audit_events(dataset_id, "STATE_CHANGE")
    assert event["metadata"]["training_manifest_id"] == str(manifest["id"])


def test_publish_endpoint_returns_200_with_version_response(api_client, world) -> None:
    _, version_id = _version_ready_to_publish(world)
    path = _publish_path(version_id)

    response = api_client.post(path, headers=_headers(world, "supervisor"))

    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {
        "id",
        "dataset_id",
        "version_number",
        "status",
        "created_at",
        "published_at",
    }
    assert body["id"] == version_id
    assert body["status"] == "PUBLISHED"
    assert body["published_at"] is not None
    assert _version_row(version_id)["state"] == "PUBLISHED"
    _assert_training_csv(world, version_id)
    assert_response_matches_openapi(
        api_client,
        "/api/v1/datasets/versions/{version_id}/publish",
        "post",
        200,
        body,
    )


def test_publish_is_idempotent_and_keeps_the_same_csv(api_client, world) -> None:
    _, version_id = _version_ready_to_publish(world)
    headers = _headers(world, "admin")

    first = api_client.post(_publish_path(version_id), headers=headers)
    manifest = _manifest_row(version_id)
    second = api_client.post(_publish_path(version_id), headers=headers)

    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert _manifest_row(version_id) == manifest
    assert len(_stored_files(world["storage_root"])) == 1


@pytest.mark.parametrize("state", ["DRAFT", "IN_REVIEW", "ARCHIVED"])
def test_publish_requires_approved_version(api_client, world, state: str) -> None:
    _, version_id = world["make_dataset"](state=state)
    response = api_client.post(
        _publish_path(version_id), headers=_headers(world, "supervisor")
    )
    _assert_error(response, 409)
    assert _version_row(version_id)["state"] == state
    assert _stored_files(world["storage_root"]) == []


@pytest.mark.parametrize("role", (*READER_ONLY_ROLES, "member"))
def test_publish_requires_approver(api_client, world, role: str) -> None:
    _, version_id = world["make_dataset"](state="APPROVED")
    response = api_client.post(_publish_path(version_id), headers=_headers(world, role))
    _assert_error(response, 403)
    assert _version_row(version_id)["state"] == "APPROVED"


def test_publish_missing_version_returns_404(api_client, world) -> None:
    response = api_client.post(
        _publish_path(uuid4()), headers=_headers(world, "supervisor")
    )
    _assert_error(response, 404)


def test_publishing_without_accepted_data_writes_header_only(api_client, world) -> None:
    _, version_id = world["make_dataset"](state="APPROVED")
    response = api_client.patch(
        _state_path(version_id),
        json={"state": "PUBLISHED"},
        headers=_headers(world, "supervisor"),
    )
    assert response.status_code == 200, response.text
    manifest = _manifest_row(version_id)
    _, rows = _read_csv(world["storage_root"], manifest["storage_path"])
    assert rows == [CSV_HEADER]
    assert manifest["sources"] == []


def test_failed_manifest_insert_removes_csv_and_rolls_back(
    world, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset_id, version_id = _version_ready_to_publish(world)

    def broken_insert(*_args, **_kwargs):
        raise RuntimeError("fallo sintético al registrar el manifiesto")

    monkeypatch.setattr(review_model_dataset, "insert_training_manifest", broken_insert)

    with pytest.raises(RuntimeError, match="fallo sintético"):
        review_service_dataset.update_version_state(
            version_id,
            DatasetVersionStateUpdate(state=VersionState.PUBLISHED),
            user_id=world["users"]["supervisor"]["id"],
        )

    assert _stored_files(world["storage_root"]) == []
    assert _version_row(version_id)["state"] == "APPROVED"
    assert _manifest_row(version_id) is None
    assert _audit_events(dataset_id, "STATE_CHANGE") == []


# --- Aprobar exige la revisión completa -------------------------------------------------


def _approve(api_client, world, version_id: str):
    return api_client.patch(
        _state_path(version_id),
        json={"state": "APPROVED"},
        headers=_headers(world, "supervisor"),
    )


def test_approve_without_scenes_returns_409(api_client, world) -> None:
    _, version_id = world["make_dataset"](state="IN_REVIEW")
    assert (
        "sin escenas"
        in _assert_error(_approve(api_client, world, version_id), 409)["message"]
    )
    assert _version_row(version_id)["state"] == "IN_REVIEW"


def test_approve_with_undecided_scenes_returns_409(api_client, world) -> None:
    dataset_id, version_id = world["make_dataset"](state="IN_REVIEW")
    decided = world["add_membership"](version_id, world["make_scene"]())
    world["decide"](decided, "accepted")
    world["add_membership"](version_id, world["make_scene"]())

    body = _assert_error(_approve(api_client, world, version_id), 409)

    assert "1 escena(s) sin decisión" in body["message"]
    assert _version_row(version_id)["state"] == "IN_REVIEW"
    assert _audit_events(dataset_id, "STATE_CHANGE") == []


def test_approve_with_only_rejected_scenes_returns_409(api_client, world) -> None:
    _, version_id = world["make_dataset"](state="IN_REVIEW")
    membership_id = world["add_membership"](version_id, world["make_scene"]())
    world["decide"](membership_id, "accepted", minutes=0)
    world["decide"](membership_id, "rejected", minutes=1)  # la última manda

    body = _assert_error(_approve(api_client, world, version_id), 409)

    assert "sin escenas aceptadas" in body["message"]


def test_approve_with_complete_review_returns_200(api_client, world) -> None:
    _, version_id = world["make_dataset"](state="IN_REVIEW")
    accepted = world["add_membership"](version_id, world["make_scene"]())
    rejected = world["add_membership"](version_id, world["make_scene"]())
    world["decide"](accepted, "accepted")
    world["decide"](rejected, "rejected")

    response = _approve(api_client, world, version_id)

    assert response.status_code == 200, response.text
    assert _version_row(version_id)["state"] == "APPROVED"


# --- Membresía efectiva ------------------------------------------------------------------


def test_global_admin_without_membership_gets_403(api_client, world, create_pg_user):
    _, version_id = world["make_dataset"](state="APPROVED")
    admin = create_pg_user(role="administrador")

    for response in (
        api_client.patch(
            _state_path(version_id), json={"state": "DRAFT"}, headers=admin["headers"]
        ),
        api_client.post(_publish_path(version_id), headers=admin["headers"]),
    ):
        _assert_error(response, 403)
    assert api_client.get(REVIEW_PATH, headers=admin["headers"]).json()["items"] == []
    assert _version_row(version_id)["state"] == "APPROVED"


@pytest.mark.parametrize(
    ("membership_status", "organization_status"),
    [("inactive", "active"), ("active", "inactive")],
)
def test_inactive_membership_or_organization_gets_403(
    api_client,
    world,
    create_pg_user,
    create_pg_organization,
    membership_status: str,
    organization_status: str,
) -> None:
    user = create_pg_user()
    organization = create_pg_organization(
        status=organization_status,
        members=[(user, "supervisor", membership_status)],
    )
    _, version_id = world["make_dataset"](organization["id"])

    response = api_client.patch(
        _state_path(version_id), json={"state": "IN_REVIEW"}, headers=user["headers"]
    )

    _assert_error(response, 403)
    assert api_client.get(REVIEW_PATH, headers=user["headers"]).json()["items"] == []


# --- Una sola conexión por request (sin agotar el pool) -----------------------------------


def test_writes_work_with_a_single_connection_pool(
    api_client, world, pg_conninfo: str, restore_pg_pool: None
) -> None:
    """Antes, el chequeo de rol pedía una 2.ª conexión con la 1.ª tomada: 503."""
    dataset_id, version_id = world["make_dataset"](state="IN_REVIEW")
    scene = world["make_scene"]()
    headers = _headers(world, "supervisor")
    database.init_db_pool(pg_conninfo, max_size=1, timeout=2)

    patch_back = api_client.patch(
        _state_path(version_id), json={"state": "DRAFT"}, headers=headers
    )
    candidates = api_client.post(
        _candidates_path(version_id),
        json={"candidate_ids": [str(scene["id"])]},
        headers=headers,
    )
    membership_id = candidates.json()["inserted"][0]["id"]
    decision = api_client.post(
        _decision_path(membership_id),
        json={"decision": "accepted", "reason": "ok"},
        headers=headers,
    )
    to_review = api_client.patch(
        _state_path(version_id), json={"state": "IN_REVIEW"}, headers=headers
    )
    approved = _approve(api_client, world, version_id)
    published = api_client.post(_publish_path(version_id), headers=headers)

    assert patch_back.status_code == 200, patch_back.text
    assert candidates.status_code == 201, candidates.text
    assert decision.status_code == 201, decision.text
    assert to_review.status_code == 200, to_review.text
    assert approved.status_code == 200, approved.text
    assert published.status_code == 200, published.text
    assert _manifest_row(version_id) is not None
    assert len(_audit_events(dataset_id, "STATE_CHANGE")) == 4


# --- Publicación: CSV faltante y límite de tamaño -------------------------------------------


def test_publish_of_published_version_without_manifest_generates_csv(
    api_client, world
) -> None:
    _, version_id = world["make_dataset"](state="PUBLISHED")
    assert _manifest_row(version_id) is None

    first = api_client.post(_publish_path(version_id), headers=_headers(world, "admin"))
    manifest = _manifest_row(version_id)
    second = api_client.post(
        _publish_path(version_id), headers=_headers(world, "admin")
    )

    assert first.status_code == second.status_code == 200
    assert manifest is not None
    assert _manifest_row(version_id) == manifest
    assert len(_stored_files(world["storage_root"])) == 1


def test_csv_over_the_worker_limit_returns_409_without_files(
    api_client, world, monkeypatch: pytest.MonkeyPatch
) -> None:
    dataset_id, version_id = _version_ready_to_publish(world)
    monkeypatch.setattr(review_service_dataset, "MAX_TRAINING_FILE_SIZE", 10)

    response = api_client.post(
        _publish_path(version_id), headers=_headers(world, "supervisor")
    )

    assert "supera el máximo" in _assert_error(response, 409)["message"]
    assert _stored_files(world["storage_root"]) == []
    assert _version_row(version_id)["state"] == "APPROVED"
    assert _manifest_row(version_id) is None
    assert _audit_events(dataset_id, "STATE_CHANGE") == []
