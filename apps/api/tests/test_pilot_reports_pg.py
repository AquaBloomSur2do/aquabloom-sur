"""Informes piloto (AQU-498) contra PostgreSQL 17.12 REAL.

- `POST /api/v1/reports`: payload armado solo con datos reales de la estimación y de
  las versiones citadas; 403 (sin permiso, estimación ajena, cita incompatible), 404,
  409 (sin publicar, versión de dataset, límite), 422 (más de 10 citas) y evento de
  auditoría en la misma transacción.
- `GET /api/v1/reports` y `GET /api/v1/reports/{id}`: privados solo para su dueño,
  `organization` para miembros activos; `get_visible_report` para B4 y B5.

Sin mocks de BD ni `dependency_overrides`. Solo se reemplaza la constante del límite.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database
from apps.api.app.core.database import Jsonb
from apps.api.app.domains.pilot_reports import (
    model_pilot_reports,
    service_pilot_reports,
)

pytest_plugins = ("apps.api.tests.pg_fixtures",)

REPORTS_PATH = "/api/v1/reports"

ESTIMATE_PAYLOAD = {
    "value": 2.1,
    "unit": "µg/L",
    "variable": "chlorophyll-a",
    "observed_at": "2026-11-11T14:30:00+00:00",
    "status": "experimental",
    "point_id": "LR-01",
    "scene_id": "S2B_L2A_T18HYB_20261111",
    "dataset_id": "56b61000-9d1e-4c71-af3b-000000000014",
    "dataset_version": "dga-975-paired-162-v1",
    "warnings": [
        "Clorofila-a experimental: no acredita toxicidad, agua segura ni pronóstico."
    ],
    "sample_id": "56b61000-9d1e-4c71-af3b-000000000009",
    "measurements": [
        {
            "id": "56b61000-9d1e-4c71-af3b-000000000009",
            "name": "LR-01",
            "value": 2.4,
            "unit": "µg/L",
            "variable": "chlorophyll-a",
            "measured_at": "2026-11-11",
            "time_precision": "date",
            "warning": "Hora de muestreo no registrada.",
        }
    ],
}


@pytest.fixture
def estimates() -> Iterator[Callable[..., dict[str, Any]]]:
    """Crea modelos y estimaciones sintéticas; limpia informes, auditoría y estimaciones."""
    model_ids: list[str] = []
    estimate_ids: list[str] = []

    def factory(lake: dict, station: dict, payload: dict | None = None) -> dict:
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
            RETURNING id, model_id, lake_id, station_id, payload
            """,
            (
                uuid4(),
                model["id"],
                lake["id"],
                station["id"],
                Jsonb(ESTIMATE_PAYLOAD if payload is None else payload),
            ),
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
    estimates,
) -> dict[str, Any]:
    author = create_pg_user(role="investigador")
    colleague = create_pg_user(role="investigador")
    auditor = create_pg_user(role="auditor")
    outsider = create_pg_user(role="investigador")
    org = create_pg_organization(
        members=[(author, "member"), (colleague, "member"), (auditor, "member")]
    )
    other_org = create_pg_organization(members=[(outsider, "member")])
    lake = create_pg_lake(organization_id=org["id"])
    station = create_pg_station(lake["id"])
    other_lake = create_pg_lake(organization_id=other_org["id"])
    other_station = create_pg_station(other_lake["id"])
    published = create_pg_library_resource(
        organization_id=org["id"],
        owner=author,
        lake_id=lake["id"],
        status="published",
        visibility="organization",
    )
    return {
        "author": author,
        "colleague": colleague,
        "auditor": auditor,
        "outsider": outsider,
        "org": org,
        "other_org": other_org,
        "lake": lake,
        "estimate": estimates(lake, station),
        "foreign_estimate": estimates(other_lake, other_station),
        "published": published,
    }


def _body(world: dict[str, Any], /, **overrides: Any) -> dict[str, Any]:
    body = {
        "organization_id": str(world["org"]["id"]),
        "estimate_id": str(world["estimate"]["id"]),
        "visibility": "organization",
        "title": "Informe piloto del lago de referencia",
        "method": "Estimación puntual MLP.",
        "limitations": "Cobertura limitada a la estación LR-01.",
        "resource_version_ids": [str(world["published"]["id"])],
        "expected_dataset_version": "dga-975-paired-162-v1",
    }
    body.update(overrides)
    return body


def _create(
    client: TestClient, world: dict[str, Any], user: str = "author", **overrides
):
    return client.post(
        REPORTS_PATH, json=_body(world, **overrides), headers=world[user]["headers"]
    )


def _report_count(world: dict[str, Any]) -> int:
    return int(
        database.fetch_one(
            "SELECT count(*) AS total FROM scientific.pilot_reports WHERE organization_id = %s",
            (str(world["org"]["id"]),),
        )["total"]
    )


# --- POST -------------------------------------------------------------------------------


def test_create_report_builds_payload_from_real_data_and_audits(
    api_client: TestClient, world
):
    response = _create(api_client, world)

    assert response.status_code == 201, response.text
    report = response.json()
    report_id = report["id"]
    assert report["owner_id"] == str(world["author"]["id"])
    assert report["estimate_id"] == str(world["estimate"]["id"])
    payload = report["payload"]
    assert payload["schema"] == "aquabloom-pilot-report-v1"
    assert payload["content_format"] == "plain_text"
    assert payload["experimental"] is True
    refs = payload["references"]
    assert refs["result"] == {
        "id": str(world["estimate"]["id"]),
        "available": True,
        "href": f"/api/v1/reports/{report_id}/references/result",
        "value": 2.1,
        "unit": "µg/L",
        "observed_at": "2026-11-11T14:30:00+00:00",
        "variable": "chlorophyll-a",
    }
    assert refs["scene"]["id"] == "S2B_L2A_T18HYB_20261111"
    assert refs["dataset"]["version"] == "dga-975-paired-162-v1"
    assert refs["model"] == {
        "id": str(world["estimate"]["model_id"]),
        "available": True,
        "href": f"/api/v1/reports/{report_id}/references/model",
        "version": world["estimate"]["model_version"],
    }
    assert refs["processing"] == {"id": None, "available": False, "href": None}
    assert refs["job"] == {"id": None, "available": False, "href": None}
    assert payload["missing_references"] == ["processing", "job"]
    assert payload["warnings"] == [
        "Clorofila-a experimental: no acredita toxicidad, agua segura ni pronóstico.",
        service_pilot_reports.UNCERTAINTY_WARNING,
        "Referencias no informadas por el resultado: processing, job.",
    ]
    published = world["published"]
    assert payload["resources"] == [
        {
            "id": str(published["id"]),
            "resource_id": str(published["resource_id"]),
            "version": 1,
            "license": "CC-BY-4.0",
            "source_url": "https://example.invalid/recurso",
            "attribution": "Autora Sintética; CC-BY-4.0; versión 1; "
            "https://example.invalid/recurso",
            "checksum": None,
            "href": f"/api/v1/library/resources/{published['resource_id']}"
            f"/versions/{published['id']}",
        }
    ]
    assert payload["measurement"]["name"] == "LR-01"
    assert payload["metrics"] is None
    assert payload["metrics_scope"] == service_pilot_reports.METRICS_SCOPE_WITHOUT
    audit = database.fetch_one(
        "SELECT action, actor FROM public.audit_events "
        "WHERE resource_type = 'pilot_report' AND resource_id = %s",
        (report_id,),
    )
    assert audit["action"] == "CREATE"
    assert str(audit["actor"]) == str(world["author"]["id"])


def test_create_report_without_citations_defaults_to_private(
    api_client: TestClient, world
):
    body = _body(world, resource_version_ids=[], expected_dataset_version=None)
    del body["visibility"]
    response = api_client.post(
        REPORTS_PATH, json=body, headers=world["author"]["headers"]
    )

    assert response.status_code == 201, response.text
    assert response.json()["visibility"] == "private"
    assert response.json()["payload"]["resources"] == []


def test_create_report_uses_file_checksum_when_cited_version_has_file(
    api_client: TestClient, world
):
    checksum = "b" * 64
    database.execute(
        """
        INSERT INTO library.files (version_id, filename, content_type, checksum, size, content)
        VALUES (%s, 'protocolo.md', 'text/plain; charset=utf-8', %s, 1, 'x')
        """,
        (str(world["published"]["id"]), checksum),
    )

    response = _create(api_client, world)

    assert response.status_code == 201, response.text
    resource = response.json()["payload"]["resources"][0]
    assert resource["checksum"] == checksum
    assert resource["href"].endswith("/file")


@pytest.mark.parametrize("user", ["auditor", "outsider"])
def test_create_report_requires_library_author_in_organization(
    api_client: TestClient, world, user
):
    response = _create(api_client, world, user=user)

    assert response.status_code == 403, response.text
    assert _report_count(world) == 0


def test_create_report_with_estimate_of_another_organization_returns_403(
    api_client: TestClient, world
):
    response = _create(
        api_client, world, estimate_id=str(world["foreign_estimate"]["id"])
    )

    assert response.status_code == 403, response.text
    assert _report_count(world) == 0


def test_create_report_with_missing_estimate_or_version_returns_404(
    api_client: TestClient, world, create_pg_library_resource
):
    private_of_colleague = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["colleague"],
        lake_id=world["lake"]["id"],
        status="published",
        visibility="private",
    )

    missing_estimate = _create(api_client, world, estimate_id=str(uuid4()))
    missing_version = _create(api_client, world, resource_version_ids=[str(uuid4())])
    invisible_version = _create(
        api_client, world, resource_version_ids=[str(private_of_colleague["id"])]
    )

    assert missing_estimate.status_code == 404, missing_estimate.text
    assert missing_version.status_code == 404, missing_version.text
    assert invisible_version.status_code == 404, invisible_version.text
    assert _report_count(world) == 0


def test_create_report_with_unpublished_version_returns_409(
    api_client: TestClient, world, create_pg_library_resource
):
    draft = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=world["lake"]["id"],
        status="draft",
        visibility="organization",
    )

    response = _create(api_client, world, resource_version_ids=[str(draft["id"])])

    assert response.status_code == 409, response.text
    assert "publicada" in response.json()["message"]


def test_create_report_with_other_dataset_version_returns_409(
    api_client: TestClient, world
):
    response = _create(api_client, world, expected_dataset_version="otra-version-v9")

    assert response.status_code == 409, response.text
    assert "dataset" in response.json()["message"]


def test_organization_report_cannot_cite_private_or_foreign_versions(
    api_client: TestClient, world, create_pg_library_resource, create_pg_lake
):
    own_private = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=world["lake"]["id"],
        status="published",
        visibility="private",
    )

    as_org = _create(api_client, world, resource_version_ids=[str(own_private["id"])])
    as_private = _create(
        api_client,
        world,
        visibility="private",
        resource_version_ids=[str(own_private["id"])],
    )

    assert as_org.status_code == 403, as_org.text
    assert as_private.status_code == 201, as_private.text


def test_create_report_accepts_ten_citations_and_rejects_eleven(
    api_client: TestClient, world, create_pg_library_resource
):
    versions = [
        create_pg_library_resource(
            organization_id=world["org"]["id"],
            owner=world["author"],
            lake_id=world["lake"]["id"],
            status="published",
            visibility="public",
        )
        for _ in range(11)
    ]
    ids = [str(version["id"]) for version in versions]

    eleven = _create(api_client, world, resource_version_ids=ids)
    ten = _create(api_client, world, resource_version_ids=ids[:10])
    duplicated = _create(api_client, world, resource_version_ids=[ids[0], ids[0]])

    assert eleven.status_code == 422, eleven.text
    assert duplicated.status_code == 422, duplicated.text
    assert ten.status_code == 201, ten.text
    assert len(ten.json()["payload"]["resources"]) == 10


def test_create_report_limit_returns_409(api_client: TestClient, world, monkeypatch):
    monkeypatch.setattr(service_pilot_reports, "MAX_REPORTS_PER_OWNER", 1)

    first = _create(api_client, world)
    second = _create(api_client, world)

    assert first.status_code == 201, first.text
    assert second.status_code == 409, second.text
    assert _report_count(world) == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"title": ""},
        {"title": "x" * 201},
        {"method": "   "},
        {"limitations": "x" * 8001},
        {"visibility": "public"},
        {"expected_dataset_version": ""},
        {"extra": "campo"},
    ],
)
def test_create_report_validates_input_with_422(
    api_client: TestClient, world, overrides
):
    response = _create(api_client, world, **overrides)

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "Validation Error"


def test_create_report_requires_bearer(api_client: TestClient, world):
    assert api_client.post(REPORTS_PATH, json=_body(world)).status_code == 401


# --- GET ---------------------------------------------------------------------------------


def test_private_reports_are_visible_only_to_their_owner(api_client: TestClient, world):
    private = _create(api_client, world, visibility="private").json()
    shared = _create(api_client, world, visibility="organization").json()

    def listed(user: str) -> list[str]:
        response = api_client.get(REPORTS_PATH, headers=world[user]["headers"])
        assert response.status_code == 200, response.text
        return [item["id"] for item in response.json()["items"]]

    assert listed("author") == [shared["id"], private["id"]]
    assert listed("colleague") == [shared["id"]]
    assert listed("outsider") == []

    def detail(user: str, report_id: str) -> int:
        return api_client.get(
            f"{REPORTS_PATH}/{report_id}", headers=world[user]["headers"]
        ).status_code

    assert detail("author", private["id"]) == 200
    assert detail("colleague", private["id"]) == 404
    assert detail("colleague", shared["id"]) == 200
    assert detail("outsider", shared["id"]) == 404
    assert detail("author", str(uuid4())) == 404


def test_detail_returns_the_full_report(api_client: TestClient, world):
    created = _create(api_client, world).json()

    response = api_client.get(
        f"{REPORTS_PATH}/{created['id']}", headers=world["colleague"]["headers"]
    )

    assert response.status_code == 200, response.text
    assert response.json() == created


def test_list_paginates_with_limit_and_offset(api_client: TestClient, world):
    ids = [_create(api_client, world).json()["id"] for _ in range(3)]

    page = api_client.get(
        REPORTS_PATH,
        params={"limit": 2, "offset": 1},
        headers=world["author"]["headers"],
    )

    assert page.status_code == 200, page.text
    body = page.json()
    assert body["limit"] == 2 and body["offset"] == 1
    assert [item["id"] for item in body["items"]] == list(reversed(ids))[1:3]
    assert set(body["items"][0]) == {
        "id",
        "organization_id",
        "owner_id",
        "estimate_id",
        "visibility",
        "title",
        "created_at",
    }


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 101}, {"offset": -1}, {"offset": 50001}]
)
def test_list_validates_pagination(api_client: TestClient, world, params):
    response = api_client.get(
        REPORTS_PATH, params=params, headers=world["author"]["headers"]
    )

    assert response.status_code == 422, response.text


def test_inactive_membership_hides_organization_reports(api_client: TestClient, world):
    shared = _create(api_client, world).json()
    database.execute(
        "UPDATE public.memberships SET status = 'inactive' WHERE user_id = %s",
        (str(world["colleague"]["id"]),),
    )

    listed = api_client.get(REPORTS_PATH, headers=world["colleague"]["headers"])
    detail = api_client.get(
        f"{REPORTS_PATH}/{shared['id']}", headers=world["colleague"]["headers"]
    )

    assert listed.json()["items"] == []
    assert detail.status_code == 404


def test_get_visible_report_for_b4_and_b5(api_client: TestClient, world):
    private = _create(api_client, world, visibility="private").json()
    shared = _create(api_client, world).json()

    owner_sees = model_pilot_reports.get_visible_report(
        world["author"]["id"], private["id"]
    )
    with database.get_db_connection() as connection:
        colleague_private = model_pilot_reports.get_visible_report(
            world["colleague"]["id"], private["id"], connection=connection
        )
        colleague_shared = model_pilot_reports.get_visible_report(
            world["colleague"]["id"], shared["id"], connection=connection
        )

    assert owner_sees is not None and str(owner_sees["id"]) == private["id"]
    assert owner_sees["payload"]["schema"] == "aquabloom-pilot-report-v1"
    assert colleague_private is None
    assert colleague_shared is not None
    assert (
        model_pilot_reports.get_visible_report(world["outsider"]["id"], shared["id"])
        is None
    )
    assert (
        model_pilot_reports.get_visible_report(world["author"]["id"], uuid4()) is None
    )
