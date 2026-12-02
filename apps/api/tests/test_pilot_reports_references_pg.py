"""Referencias de evidencia de informes piloto (AQU-502) contra PostgreSQL 17.12 REAL.

- `GET /api/v1/reports/{id}/references`: `ReferenceIndex` adjunto
  (`referencias-{id}.json`, `no-store`) con las seis referencias confirmadas.
- `GET /api/v1/reports/{id}/references/{kind}`: cada `kind`, 422 para otro valor y 404
  cuando la referencia no está disponible; `model` se lee de `public.model_artifacts`
  (o del modelo de la estimación) y `job` de `scientific.jobs`. Nada se inventa.
- Informe ausente o que el usuario no puede ver: 404 en ambos endpoints.

Los informes se crean con el `POST /api/v1/reports` real de B3. Para probar una
referencia guardada que ya no existe en la base se edita el `payload` con SQL.
Sin mocks de BD ni `dependency_overrides`.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database
from apps.api.app.core.database import Jsonb

pytest_plugins = ("apps.api.tests.pg_fixtures",)

REPORTS_PATH = "/api/v1/reports"
KINDS = ("result", "scene", "dataset", "model", "processing", "job")

BASE_PAYLOAD: dict[str, Any] = {
    "value": 2.1,
    "unit": "µg/L",
    "variable": "chlorophyll-a",
    "observed_at": "2026-11-11T14:30:00+00:00",
    "status": "experimental",
    "scene_id": "S2B_L2A_T18HYB_20261111",
    "dataset_id": "56b61000-9d1e-4c71-af3b-000000000014",
    "dataset_version": "dga-975-paired-162-v1",
}


@pytest.fixture
def estimates() -> Iterator[Callable[..., dict[str, Any]]]:
    """Modelos y estimaciones sintéticas; limpia informes, auditoría y estimaciones."""
    model_ids: list[str] = []
    estimate_ids: list[str] = []

    def factory(lake: dict, station: dict, payload: dict[str, Any]) -> dict[str, Any]:
        model = database.fetch_one(
            """
            INSERT INTO scientific.backprop_models (id, version, artifact, checksum)
            VALUES (%s, %s, %s, %s) RETURNING id, version
            """,
            (uuid4(), f"pytest-dga-{uuid4().hex[:8]}", Jsonb({}), "pytest-checksum"),
        )
        model_ids.append(str(model["id"]))
        estimate = database.fetch_one(
            """
            INSERT INTO scientific.backprop_estimates
                (id, model_id, lake_id, station_id, payload)
            VALUES (%s, %s, %s, %s, %s)
            RETURNING id, model_id
            """,
            (uuid4(), model["id"], lake["id"], station["id"], Jsonb(payload)),
        )
        estimate_ids.append(str(estimate["id"]))
        return {**estimate, "model_version": model["version"]}

    yield factory

    with database.get_db_connection() as connection:
        report_ids = [
            str(row["id"])
            for row in connection.execute(
                "SELECT id FROM scientific.pilot_reports WHERE estimate_id = ANY(%s::uuid[])",
                (estimate_ids,),
            ).fetchall()
        ]
        connection.execute(
            """
            DELETE FROM public.audit_events
            WHERE resource_type = 'pilot_report' AND resource_id = ANY(%s::uuid[])
            """,
            (report_ids,),
        )
        connection.execute(
            "DELETE FROM scientific.pilot_reports WHERE id = ANY(%s::uuid[])",
            (report_ids,),
        )
        connection.execute(
            "DELETE FROM scientific.backprop_estimates WHERE id = ANY(%s::uuid[])",
            (estimate_ids,),
        )
        connection.execute(
            "DELETE FROM scientific.backprop_models WHERE id = ANY(%s::uuid[])",
            (model_ids,),
        )


@pytest.fixture
def world(
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_station,
    create_pg_library_resource,
    create_pg_scientific_job,
    estimates,
) -> dict[str, Any]:
    author = create_pg_user(role="investigador")
    colleague = create_pg_user(role="investigador")
    outsider = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(author, "member"), (colleague, "member")])
    other_org = create_pg_organization(members=[(outsider, "member")])
    lake = create_pg_lake(organization_id=org["id"])
    station = create_pg_station(lake["id"])
    job = create_pg_scientific_job(organization_id=org["id"], requested_by=author["id"])
    foreign_job = create_pg_scientific_job(
        organization_id=other_org["id"], requested_by=outsider["id"]
    )
    published = create_pg_library_resource(
        organization_id=org["id"],
        owner=author,
        lake_id=lake["id"],
        status="published",
        visibility="organization",
    )

    def estimate(**payload_overrides: Any) -> dict[str, Any]:
        return estimates(lake, station, {**BASE_PAYLOAD, **payload_overrides})

    return {
        "author": author,
        "colleague": colleague,
        "outsider": outsider,
        "org": org,
        "other_org": other_org,
        "job": job,
        "foreign_job": foreign_job,
        "published": published,
        "estimate": estimate,
    }


def _full_estimate(world: dict[str, Any], **overrides: Any) -> dict[str, Any]:
    """Estimación que informa las seis referencias (con `processing` y `job`)."""
    values = {"processing_version": "s2-l2a-v1", "job_id": str(world["job"]["id"])}
    values.update(overrides)
    return world["estimate"](**values)


def _create_report(
    client: TestClient,
    world: dict[str, Any],
    estimate: dict[str, Any],
    *,
    visibility: str = "organization",
) -> dict[str, Any]:
    response = client.post(
        REPORTS_PATH,
        json={
            "organization_id": str(world["org"]["id"]),
            "estimate_id": str(estimate["id"]),
            "visibility": visibility,
            "title": "Informe piloto del lago de referencia",
            "method": "Estimación puntual MLP.",
            "limitations": "Cobertura limitada a la estación LR-01.",
            "resource_version_ids": [str(world["published"]["id"])],
        },
        headers=world["author"]["headers"],
    )
    assert response.status_code == 201, response.text
    return response.json()


def _index(client: TestClient, report_id: str, user: dict[str, Any]):
    return client.get(f"{REPORTS_PATH}/{report_id}/references", headers=user["headers"])


def _reference(client: TestClient, report_id: str, kind: str, user: dict[str, Any]):
    return client.get(
        f"{REPORTS_PATH}/{report_id}/references/{kind}", headers=user["headers"]
    )


def _store_reference_id(report_id: str, kind: str, ref_id: str) -> None:
    """Simula una referencia guardada que apunta a otra fila (o a ninguna)."""
    database.execute(
        """
        UPDATE scientific.pilot_reports
        SET payload = jsonb_set(payload, ARRAY['references', %s, 'id'], to_jsonb(%s::text))
        WHERE id = %s
        """,
        (kind, ref_id, report_id),
    )


UNAVAILABLE = {"id": None, "available": False, "href": None}


# --- Índice -------------------------------------------------------------------------------


def test_reference_index_is_attachment_with_all_confirmed_references(
    api_client: TestClient, world
):
    estimate = _full_estimate(world)
    report = _create_report(api_client, world, estimate)
    report_id = report["id"]

    response = _index(api_client, report_id, world["author"])

    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("application/json")
    assert response.headers["content-disposition"] == (
        f'attachment; filename="referencias-{report_id}.json"'
    )
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body == {
        "report_id": report_id,
        "estimate_id": str(estimate["id"]),
        "references": report["payload"]["references"],
        "resources": report["payload"]["resources"],
        "missing_references": [],
    }
    assert body["references"]["job"] == {
        "id": str(world["job"]["id"]),
        "available": True,
        "href": f"/api/v1/reports/{report_id}/references/job",
    }
    assert body["references"]["processing"]["id"] == "s2-l2a-v1"
    assert body["resources"][0]["id"] == str(world["published"]["id"])


def test_reference_index_lists_references_the_estimate_did_not_report(
    api_client: TestClient, world
):
    estimate = world["estimate"]()
    report = _create_report(api_client, world, estimate)

    response = _index(api_client, report["id"], world["colleague"])

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["references"]["processing"] == UNAVAILABLE
    assert body["references"]["job"] == UNAVAILABLE
    assert body["missing_references"] == ["processing", "job"]
    for kind in ("result", "scene", "dataset", "model"):
        assert body["references"][kind] == report["payload"]["references"][kind]


# --- Referencia por tipo -------------------------------------------------------------------


@pytest.mark.parametrize("kind", KINDS)
def test_each_kind_returns_its_reference(api_client: TestClient, world, kind):
    estimate = _full_estimate(world)
    report = _create_report(api_client, world, estimate)

    response = _reference(api_client, report["id"], kind, world["colleague"])

    assert response.status_code == 200, response.text
    expected = report["payload"]["references"][kind]
    assert expected["available"] is True
    assert response.json() == expected


def test_reference_fields_follow_the_contract(api_client: TestClient, world):
    estimate = _full_estimate(world)
    report_id = _create_report(api_client, world, estimate)["id"]
    href = f"/api/v1/reports/{report_id}/references"

    bodies = {
        kind: _reference(api_client, report_id, kind, world["author"]).json()
        for kind in KINDS
    }

    assert bodies["result"] == {
        "id": str(estimate["id"]),
        "available": True,
        "href": f"{href}/result",
        "value": 2.1,
        "unit": "µg/L",
        "observed_at": "2026-11-11T14:30:00+00:00",
        "variable": "chlorophyll-a",
    }
    assert bodies["scene"] == {
        "id": "S2B_L2A_T18HYB_20261111",
        "available": True,
        "href": f"{href}/scene",
        "acquired_at": "2026-11-11T14:30:00+00:00",
    }
    assert bodies["dataset"] == {
        "id": "56b61000-9d1e-4c71-af3b-000000000014",
        "available": True,
        "href": f"{href}/dataset",
        "version": "dga-975-paired-162-v1",
    }
    assert bodies["model"] == {
        "id": str(estimate["model_id"]),
        "available": True,
        "href": f"{href}/model",
        "version": estimate["model_version"],
    }
    assert bodies["processing"] == {
        "id": "s2-l2a-v1",
        "available": True,
        "href": f"{href}/processing",
    }
    assert bodies["job"] == {
        "id": str(world["job"]["id"]),
        "available": True,
        "href": f"{href}/job",
    }


@pytest.mark.parametrize("kind", ["foo", "Result", "resources", "jobs"])
def test_unknown_kind_returns_422(api_client: TestClient, world, kind):
    report = _create_report(api_client, world, _full_estimate(world))

    response = _reference(api_client, report["id"], kind, world["author"])

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "Validation Error"


@pytest.mark.parametrize("kind", ["processing", "job"])
def test_reference_not_reported_returns_404(api_client: TestClient, world, kind):
    report = _create_report(api_client, world, world["estimate"]())

    response = _reference(api_client, report["id"], kind, world["author"])

    assert response.status_code == 404, response.text
    assert response.json()["error"] == "Not Found"


# --- model y job se confirman en la base ----------------------------------------------------


@pytest.mark.parametrize("job_id", [str(uuid4()), "trabajo-sin-uuid"])
def test_job_missing_from_scientific_jobs_is_not_invented(
    api_client: TestClient, world, job_id
):
    estimate = _full_estimate(world, job_id=job_id)
    report = _create_report(api_client, world, estimate)
    assert report["payload"]["references"]["job"]["available"] is True

    single = _reference(api_client, report["id"], "job", world["author"])
    index = _index(api_client, report["id"], world["author"]).json()

    assert single.status_code == 404, single.text
    assert index["references"]["job"] == UNAVAILABLE
    assert index["missing_references"] == ["job"]


def test_job_of_another_organization_is_not_available(api_client: TestClient, world):
    estimate = _full_estimate(world, job_id=str(world["foreign_job"]["id"]))
    report = _create_report(api_client, world, estimate)

    response = _reference(api_client, report["id"], "job", world["author"])

    assert response.status_code == 404, response.text


def _insert_artifact(job_id: Any) -> str:
    row = database.fetch_one(
        """
        INSERT INTO public.model_artifacts
            (training_job_id, filename, content_type, file_size, checksum, storage_path)
        VALUES (%s, 'modelo.pt', 'application/octet-stream', 10, %s, %s)
        RETURNING id
        """,
        (str(job_id), "c" * 64, f"pytest/{uuid4()}/modelo.pt"),
    )
    return str(row["id"])


def test_model_reference_is_read_from_model_artifacts(api_client: TestClient, world):
    estimate = _full_estimate(world)
    report = _create_report(api_client, world, estimate)
    artifact_id = _insert_artifact(world["job"]["id"])
    _store_reference_id(report["id"], "model", artifact_id)

    response = _reference(api_client, report["id"], "model", world["author"])

    assert response.status_code == 200, response.text
    assert response.json() == {
        "id": artifact_id,
        "available": True,
        "href": f"/api/v1/reports/{report['id']}/references/model",
        "version": estimate["model_version"],
    }


def test_model_artifact_of_another_organization_is_not_available(
    api_client: TestClient, world
):
    report = _create_report(api_client, world, _full_estimate(world))
    _store_reference_id(
        report["id"], "model", _insert_artifact(world["foreign_job"]["id"])
    )

    response = _reference(api_client, report["id"], "model", world["author"])

    assert response.status_code == 404, response.text


def test_model_missing_from_the_database_returns_404(api_client: TestClient, world):
    report = _create_report(api_client, world, _full_estimate(world))
    _store_reference_id(report["id"], "model", str(uuid4()))

    single = _reference(api_client, report["id"], "model", world["author"])
    index = _index(api_client, report["id"], world["author"]).json()

    assert single.status_code == 404, single.text
    assert index["references"]["model"] == UNAVAILABLE
    assert index["missing_references"] == ["model"]


def test_result_requires_the_report_estimate_to_exist(api_client: TestClient, world):
    estimate = _full_estimate(world)
    report = _create_report(api_client, world, estimate)
    other = _full_estimate(world)
    _store_reference_id(report["id"], "result", str(other["id"]))

    mismatch = _reference(api_client, report["id"], "result", world["author"])

    assert mismatch.status_code == 404, mismatch.text

    _store_reference_id(report["id"], "result", str(estimate["id"]))
    database.execute(
        "DELETE FROM scientific.backprop_estimates WHERE id = %s", (estimate["id"],)
    )

    deleted = _reference(api_client, report["id"], "result", world["author"])
    index = _index(api_client, report["id"], world["author"]).json()

    assert deleted.status_code == 404, deleted.text
    assert index["references"]["result"] == UNAVAILABLE
    assert index["missing_references"] == ["result"]


def test_malformed_stored_references_are_all_unavailable(api_client: TestClient, world):
    report = _create_report(api_client, world, _full_estimate(world))
    database.execute(
        """
        UPDATE scientific.pilot_reports
        SET payload = jsonb_set(payload, '{references}', '[]'::jsonb)
        WHERE id = %s
        """,
        (report["id"],),
    )

    index = _index(api_client, report["id"], world["author"])
    single = _reference(api_client, report["id"], "scene", world["author"])

    assert index.status_code == 200, index.text
    assert index.json()["references"] == {kind: UNAVAILABLE for kind in KINDS}
    assert index.json()["missing_references"] == list(KINDS)
    assert single.status_code == 404, single.text


# --- Visibilidad del informe ---------------------------------------------------------------


def _status_pair(client: TestClient, report_id: str, user: dict[str, Any]) -> tuple:
    return (
        _index(client, report_id, user).status_code,
        _reference(client, report_id, "result", user).status_code,
    )


def test_private_report_references_are_only_for_its_owner(
    api_client: TestClient, world
):
    report = _create_report(
        api_client, world, _full_estimate(world), visibility="private"
    )

    assert _status_pair(api_client, report["id"], world["author"]) == (200, 200)
    assert _status_pair(api_client, report["id"], world["colleague"]) == (404, 404)


def test_report_of_another_organization_or_missing_returns_404(
    api_client: TestClient, world
):
    report = _create_report(api_client, world, _full_estimate(world))

    assert _status_pair(api_client, report["id"], world["outsider"]) == (404, 404)
    assert _status_pair(api_client, str(uuid4()), world["author"]) == (404, 404)


def test_inactive_membership_cannot_read_references(api_client: TestClient, world):
    report = _create_report(api_client, world, _full_estimate(world))
    database.execute(
        """
        UPDATE public.memberships SET status = 'inactive'
        WHERE user_id = %s AND organization_id = %s
        """,
        (world["colleague"]["id"], world["org"]["id"]),
    )

    assert _status_pair(api_client, report["id"], world["colleague"]) == (404, 404)


def test_references_require_authentication(api_client: TestClient, world):
    report = _create_report(api_client, world, _full_estimate(world))

    assert (
        api_client.get(f"{REPORTS_PATH}/{report['id']}/references").status_code == 401
    )
    assert (
        api_client.get(f"{REPORTS_PATH}/{report['id']}/references/job").status_code
        == 401
    )
