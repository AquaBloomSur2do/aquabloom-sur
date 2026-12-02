"""Pruebas reales contra PostgreSQL para ejecuciones científicas (Ticket B1)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from apps.api.app.core import config, database
from apps.api.tests.pg_fixtures import PgCleanup
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

INTERNAL_TOKEN = "internal-token-sintetico-ticket-b1"
EXECUTIONS_CREATE_PATH = "/api/v1/executions/"
EXECUTIONS_NO_SLASH_PATH = "/api/v1/executions"


@pytest.fixture
def internal_token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(
        config.settings,
        "internal_service_token",
        SecretStr(INTERNAL_TOKEN),
    )
    return INTERNAL_TOKEN


@pytest.fixture
def dataset_cleanup(pg_cleanup: PgCleanup) -> Iterator[dict[str, list[str]]]:
    tracked: dict[str, list[str]] = {"version_ids": [], "dataset_ids": []}
    yield tracked
    with database.get_db_connection() as connection:
        if tracked["version_ids"]:
            connection.execute(
                "DELETE FROM dataset.versions WHERE id = ANY(%s::uuid[])",
                (tracked["version_ids"],),
            )
        if tracked["dataset_ids"]:
            connection.execute(
                "DELETE FROM dataset.datasets WHERE id = ANY(%s::uuid[])",
                (tracked["dataset_ids"],),
            )


def _create_dataset_version(
    dataset_cleanup: dict[str, list[str]],
    *,
    organization_id: UUID | str,
    state: str = "PUBLISHED",
    dataset_id: UUID | str | None = None,
) -> dict[str, str]:
    with database.get_db_connection() as connection:
        if dataset_id is None:
            ds = connection.execute(
                """
                INSERT INTO dataset.datasets (name, organization_id)
                VALUES (%s, %s)
                RETURNING id
                """,
                (f"Dataset B1 {uuid4().hex[:8]}", str(organization_id)),
            ).fetchone()
            resolved_dataset_id = str(ds["id"])
            dataset_cleanup["dataset_ids"].append(resolved_dataset_id)
            version_number = 1
        else:
            resolved_dataset_id = str(dataset_id)
            version_number = int(uuid4().int % 10_000) + 2

        ver = connection.execute(
            """
            INSERT INTO dataset.versions (dataset_id, version_number, status, state)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (resolved_dataset_id, version_number, state, state),
        ).fetchone()
    resolved_version_id = str(ver["id"])
    dataset_cleanup["version_ids"].append(resolved_version_id)
    return {"dataset_id": resolved_dataset_id, "version_id": resolved_version_id}


def _track_created_job(pg_cleanup: PgCleanup, job_id: str) -> None:
    if job_id not in pg_cleanup.scientific_job_ids:
        pg_cleanup.scientific_job_ids.append(job_id)


def test_post_without_trailing_slash_returns_307(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_organization: Callable[..., dict[str, Any]],
    internal_token: str,
) -> None:
    user = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(user, "investigador")])

    response = api_client.post(
        EXECUTIONS_NO_SLASH_PATH,
        json={
            "job_type": "modeling",
            "config": {"model_name": "ols_ndci", "version": "1.0.0"},
        },
        headers={
            **user["headers"],
            "X-Organization-ID": str(org["id"]),
            "X-Internal-Token": internal_token,
        },
        follow_redirects=False,
    )

    assert response.status_code == 307
    assert response.headers["location"].endswith("/api/v1/executions/")


def test_post_requires_valid_internal_token_and_bearer_auth(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_organization: Callable[..., dict[str, Any]],
    internal_token: str,
) -> None:
    user = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(user, "investigador")])
    payload = {
        "job_type": "modeling",
        "config": {"model_name": "ols_ndci", "version": "1.0.0"},
    }
    base_headers = {
        **user["headers"],
        "X-Organization-ID": str(org["id"]),
    }

    missing_internal = api_client.post(
        EXECUTIONS_CREATE_PATH,
        json=payload,
        headers=base_headers,
    )
    assert missing_internal.status_code == 401
    assert missing_internal.headers["X-Correlation-ID"]

    wrong_internal = api_client.post(
        EXECUTIONS_CREATE_PATH,
        json=payload,
        headers={**base_headers, "X-Internal-Token": "token-interno-incorrecto"},
    )
    assert wrong_internal.status_code == 401
    assert wrong_internal.headers["X-Correlation-ID"]

    unauth_user = api_client.post(
        EXECUTIONS_CREATE_PATH,
        json=payload,
        headers={
            "X-Organization-ID": str(org["id"]),
            "X-Internal-Token": internal_token,
        },
    )
    assert unauth_user.status_code == 401


def test_post_and_get_require_active_organization_membership_403(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_organization: Callable[..., dict[str, Any]],
    create_pg_scientific_job: Callable[..., dict[str, Any]],
    internal_token: str,
) -> None:
    owner = create_pg_user(role="investigador")
    outsider_admin = create_pg_user(role="administrador")
    org = create_pg_organization(members=[(owner, "investigador")])
    job = create_pg_scientific_job(
        organization_id=org["id"],
        requested_by=owner["id"],
        job_type="modeling",
        status="queued",
        config={"model_name": "ols_ndci", "version": "1.0.0"},
    )

    post_forbidden = api_client.post(
        EXECUTIONS_CREATE_PATH,
        json={
            "job_type": "modeling",
            "config": {"model_name": "ols_ndci", "version": "1.0.0"},
        },
        headers={
            **outsider_admin["headers"],
            "X-Organization-ID": str(org["id"]),
            "X-Internal-Token": internal_token,
        },
    )
    assert post_forbidden.status_code == 403
    assert post_forbidden.headers["X-Correlation-ID"]

    get_forbidden = api_client.get(
        f"/api/v1/executions/{job['id']}",
        headers={
            **outsider_admin["headers"],
            "X-Organization-ID": str(org["id"]),
        },
    )
    assert get_forbidden.status_code == 403
    assert get_forbidden.headers["X-Correlation-ID"]


def test_post_validates_dataset_version_ownership_422_and_published_state_409(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_organization: Callable[..., dict[str, Any]],
    dataset_cleanup: dict[str, list[str]],
    internal_token: str,
) -> None:
    user = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(user, "investigador")])
    draft_ver = _create_dataset_version(
        dataset_cleanup, organization_id=org["id"], state="DRAFT"
    )
    published_ver = _create_dataset_version(
        dataset_cleanup, organization_id=org["id"], state="PUBLISHED"
    )
    other_dataset = _create_dataset_version(
        dataset_cleanup, organization_id=org["id"], state="PUBLISHED"
    )
    headers = {
        **user["headers"],
        "X-Organization-ID": str(org["id"]),
        "X-Internal-Token": internal_token,
    }

    unpublished = api_client.post(
        EXECUTIONS_CREATE_PATH,
        json={
            "job_type": "training",
            "config": {
                "dataset_id": draft_ver["dataset_id"],
                "version_id": draft_ver["version_id"],
            },
        },
        headers=headers,
    )
    assert unpublished.status_code == 409
    assert unpublished.headers["X-Correlation-ID"]

    wrong_dataset = api_client.post(
        EXECUTIONS_CREATE_PATH,
        json={
            "job_type": "training",
            "config": {
                "dataset_id": other_dataset["dataset_id"],
                "version_id": published_ver["version_id"],
            },
        },
        headers=headers,
    )
    assert wrong_dataset.status_code == 422
    assert (
        wrong_dataset.json()["message"]
        == "La versión no pertenece al dataset indicado."
    )

    missing_version = api_client.post(
        EXECUTIONS_CREATE_PATH,
        json={
            "job_type": "training",
            "config": {
                "dataset_id": published_ver["dataset_id"],
                "version_id": str(uuid4()),
            },
        },
        headers=headers,
    )
    assert missing_version.status_code == 404


def test_post_idempotency_blank_422_conflict_409_and_replay_202(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_organization: Callable[..., dict[str, Any]],
    dataset_cleanup: dict[str, list[str]],
    pg_cleanup: PgCleanup,
    internal_token: str,
) -> None:
    user = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(user, "investigador")])
    published = _create_dataset_version(
        dataset_cleanup, organization_id=org["id"], state="PUBLISHED"
    )
    base_headers = {
        **user["headers"],
        "X-Organization-ID": str(org["id"]),
        "X-Internal-Token": internal_token,
    }
    training_body = {
        "job_type": "training",
        "config": {
            "dataset_id": published["dataset_id"],
            "version_id": published["version_id"],
            "epochs": 25,
            "learning_rate": 0.005,
        },
    }

    for blank_key in ("", "   "):
        blank_resp = api_client.post(
            EXECUTIONS_CREATE_PATH,
            json=training_body,
            headers={**base_headers, "X-Idempotency-Key": blank_key},
        )
        assert blank_resp.status_code == 422

    too_long_resp = api_client.post(
        EXECUTIONS_CREATE_PATH,
        json=training_body,
        headers={**base_headers, "X-Idempotency-Key": "k" * 256},
    )
    assert too_long_resp.status_code == 422

    idem_key = f"idem-{uuid4()}"
    first = api_client.post(
        EXECUTIONS_CREATE_PATH,
        json=training_body,
        headers={**base_headers, "X-Idempotency-Key": idem_key},
    )
    assert first.status_code == 202
    first_data = first.json()
    _track_created_job(pg_cleanup, first_data["job_id"])
    assert first_data["status"] == "queued"
    assert first_data["status_url"] == f"/api/v1/executions/{first_data['job_id']}"
    assert_response_matches_openapi(
        api_client, EXECUTIONS_CREATE_PATH, "post", 202, first_data
    )

    replay = api_client.post(
        EXECUTIONS_CREATE_PATH,
        json=training_body,
        headers={**base_headers, "X-Idempotency-Key": idem_key},
    )
    assert replay.status_code == 202
    assert replay.json()["job_id"] == first_data["job_id"]

    conflict = api_client.post(
        EXECUTIONS_CREATE_PATH,
        json={
            "job_type": "training",
            "config": {
                "dataset_id": published["dataset_id"],
                "version_id": published["version_id"],
                "epochs": 99,
                "learning_rate": 0.005,
            },
        },
        headers={**base_headers, "X-Idempotency-Key": idem_key},
    )
    assert conflict.status_code == 409

    row = database.fetch_one(
        "SELECT id, job_type, status, idempotency_key FROM scientific.jobs WHERE id = %s",
        (first_data["job_id"],),
    )
    assert row is not None
    assert row["job_type"] == "training"
    assert row["status"] == "queued"
    assert row["idempotency_key"] == idem_key


def test_post_concurrent_same_idempotency_key_creates_single_job(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_organization: Callable[..., dict[str, Any]],
    pg_cleanup: PgCleanup,
    internal_token: str,
) -> None:
    user = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(user, "investigador")])
    idem_key = f"concurrent-{uuid4()}"
    headers = {
        **user["headers"],
        "X-Organization-ID": str(org["id"]),
        "X-Internal-Token": internal_token,
        "X-Idempotency-Key": idem_key,
    }
    body = {
        "job_type": "estimation",
        "config": {
            "model_id": str(uuid4()),
            "scene_id": str(uuid4()),
        },
    }

    def send_once(_idx: int):
        return api_client.post(EXECUTIONS_CREATE_PATH, json=body, headers=headers)

    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(pool.map(send_once, range(5)))

    assert all(resp.status_code == 202 for resp in responses)
    job_ids = {resp.json()["job_id"] for resp in responses}
    assert len(job_ids) == 1
    only_job_id = next(iter(job_ids))
    _track_created_job(pg_cleanup, only_job_id)

    count_row = database.fetch_one(
        """
        SELECT COUNT(*) AS total
        FROM scientific.jobs
        WHERE organization_id = %s AND idempotency_key = %s
        """,
        (str(org["id"]), idem_key),
    )
    assert count_row["total"] == 1


def test_get_execution_job_status_200_and_missing_404(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_organization: Callable[..., dict[str, Any]],
    create_pg_scientific_job: Callable[..., dict[str, Any]],
) -> None:
    user = create_pg_user(role="auditor")
    org = create_pg_organization(members=[(user, "auditor")])
    other_org = create_pg_organization()

    job = create_pg_scientific_job(
        organization_id=org["id"],
        requested_by=user["id"],
        job_type="modeling",
        status="completed",
        config={"model_name": "ols_ndci", "version": "1.0.0"},
        result={"slope": 12.4, "intercept": 3.1},
    )
    foreign_job = create_pg_scientific_job(
        organization_id=other_org["id"],
        job_type="estimation",
        status="queued",
        config={"model_id": str(uuid4()), "scene_id": str(uuid4())},
    )

    ok_resp = api_client.get(
        f"/api/v1/executions/{job['id']}",
        headers={**user["headers"], "X-Organization-ID": str(org["id"])},
    )
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["job_id"] == str(job["id"])
    assert body["job_type"] == "modeling"
    assert body["status"] == "completed"
    assert body["result"] == {"slope": 12.4, "intercept": 3.1}
    assert_response_matches_openapi(
        api_client, "/api/v1/executions/{job_id}", "get", 200, body
    )

    missing_resp = api_client.get(
        f"/api/v1/executions/{uuid4()}",
        headers={**user["headers"], "X-Organization-ID": str(org["id"])},
    )
    assert missing_resp.status_code == 404

    foreign_resp = api_client.get(
        f"/api/v1/executions/{foreign_job['id']}",
        headers={**user["headers"], "X-Organization-ID": str(org["id"])},
    )
    assert foreign_resp.status_code == 404
