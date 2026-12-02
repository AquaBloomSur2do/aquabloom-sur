"""Recorrido completo del worker satelital sobre PostgreSQL real, sin red.

POST /lakes/{id}/satellite-jobs → `consume_once` (Copernicus simulado) →
`satellite.acquisition_results` → GET /lakes/{id}/estimates?include_satellite=true.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database
from apps.api.app.domains.acquisition import model_acquisition_worker
from apps.api.app.domains.acquisition.domain_acquisition import (
    PROCESSING_VERSION,
    AcquisitionError,
    Scene,
    stable_id,
)
from apps.api.app.domains.acquisition.domain_backprop import BackpropModel
from apps.api.app.domains.acquisition.schemas_acquisition import today_in_santiago
from apps.api.app.domains.acquisition.service_acquisition_worker import consume_once
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

MODEL_PATH = Path(__file__).parent / "fixtures" / "backprop_mlp_evaluado_127_v1.json"
MODEL_ID = stable_id("model/mlp-evaluado-127-v1")
BANDS = {f"{b}_mediana": 0.02 for b in ("B02", "B03", "B04", "B05", "B06")}


class FakeProvider:
    """Copernicus simulado: una escena por estación y bandas fijas."""

    def __init__(self, scene: Scene, error: AcquisitionError | None = None) -> None:
        self.scene, self.error = scene, error

    def search(self, station: dict, start: Any, end: Any) -> list[Scene]:
        if self.error is not None:
            raise self.error
        return [self.scene]

    def acquire(self, station: dict, scene: Scene) -> dict[str, Any]:
        return {
            "raster": b"II*\x00pytest",
            "raster_sha256": "b" * 64,
            "bands": dict(BANDS),
            "quality": {"accepted": True, "valid_pixels": 27, "total_pixels": 27},
            "provenance": {"provider": "pytest", "scene_id": scene.id},
        }

    def close(self) -> None:
        pass


@pytest.fixture
def model() -> BackpropModel:
    return BackpropModel(json.loads(MODEL_PATH.read_text(encoding="utf-8")))


@pytest.fixture
def lake_jobs(pg_pool: None) -> Iterator[list[str]]:
    """Lagos cuyos trabajos, resultados y eventos se borran al terminar."""
    lake_ids: list[str] = []
    previous = database.fetch_one(
        "SELECT heartbeat_at FROM satellite.acquisition_worker WHERE id = 1"
    )
    yield lake_ids
    with database.get_db_connection() as connection:
        if lake_ids:
            jobs = [
                str(row["id"])
                for row in connection.execute(
                    "SELECT id FROM satellite.acquisition_jobs WHERE lake_id = ANY(%s::uuid[])",
                    (lake_ids,),
                ).fetchall()
            ]
            connection.execute(
                """DELETE FROM public.audit_events
                WHERE resource_type = 'satellite_acquisition_job'
                  AND resource_id = ANY(%s::uuid[])""",
                (jobs,),
            )
            connection.execute(
                "DELETE FROM satellite.acquisition_results WHERE lake_id = ANY(%s::uuid[])",
                (lake_ids,),
            )
            connection.execute(
                "DELETE FROM satellite.acquisition_jobs WHERE lake_id = ANY(%s::uuid[])",
                (lake_ids,),
            )
        if previous is None:
            connection.execute("DELETE FROM satellite.acquisition_worker WHERE id = 1")
        else:
            connection.execute(
                "UPDATE satellite.acquisition_worker SET heartbeat_at = %s WHERE id = 1",
                (previous["heartbeat_at"],),
            )


def _scene(days_ago: int = 1) -> Scene:
    acquired = datetime.now(UTC).replace(microsecond=0) - timedelta(
        days=days_ago
    )
    stamp = acquired.strftime("%Y%m%dT%H%M%S")
    return Scene(f"S2B_MSIL2A_{stamp}_N0511_R053_T18HYG_{stamp}", acquired, 5.0)


def _enqueue(api_client: TestClient, user: dict, lake_id: Any) -> dict[str, Any]:
    end = today_in_santiago()
    response = api_client.post(
        f"/api/v1/lakes/{lake_id}/satellite-jobs",
        json={
            "start_date": (end - timedelta(days=6)).isoformat(),
            "end_date": end.isoformat(),
        },
        headers={**user["headers"], "X-Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 202, response.text
    return response.json()


def _job(job_id: str) -> dict[str, Any]:
    return database.fetch_one(
        """SELECT status, error_code, summary, finished_at, lease_token,
                  lease_until > now() AS leased
        FROM satellite.acquisition_jobs WHERE id = %s""",
        (job_id,),
    )


def test_worker_heartbeat_enables_requests_and_publishes_estimates(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    create_pg_station: Callable[..., dict[str, Any]],
    lake_jobs: list[str],
    model: BackpropModel,
) -> None:
    user = create_pg_user(role="investigador")
    lake = create_pg_lake()
    lake_jobs.append(str(lake["id"]))
    station = create_pg_station(lake["id"], code="PY-SAT-01")

    database.execute("DELETE FROM satellite.acquisition_worker WHERE id = 1")
    status = api_client.get(
        "/api/v1/satellite-acquisition/status", headers=user["headers"]
    )
    assert status.json()["available"] is False

    model_acquisition_worker.heartbeat()
    status = api_client.get(
        "/api/v1/satellite-acquisition/status", headers=user["headers"]
    )
    assert status.json()["available"] is True and status.json()["can_request"] is True

    job = _enqueue(api_client, user, lake["id"])
    scene = _scene()
    provider = FakeProvider(scene)
    assert consume_once(model_acquisition_worker, lambda: provider, model, MODEL_ID)

    stored = _job(job["id"])
    assert stored["status"] == "succeeded" and stored["error_code"] is None
    assert stored["lease_token"] is None and stored["finished_at"] is not None
    assert stored["summary"]["estimates_created"] == 1
    assert stored["summary"]["stations"] == 1

    rows = database.fetch_all(
        """SELECT id, station_id, scene_id, processing_version, prediction
        FROM satellite.acquisition_results WHERE lake_id = %s""",
        (str(lake["id"]),),
    )
    assert len(rows) == 1
    assert str(rows[0]["id"]) == stable_id(
        f"acquisition/{PROCESSING_VERSION}/{station['id']}/{scene.id}"
    )
    assert rows[0]["prediction"]["model_id"] == MODEL_ID

    listed = api_client.get(
        f"/api/v1/lakes/{lake['id']}/satellite-jobs", headers=user["headers"]
    )
    assert listed.status_code == 200
    assert listed.json()["items"][0]["status"] == "succeeded"

    estimates = api_client.get(
        f"/api/v1/lakes/{lake['id']}/estimates",
        params={"include_satellite": "true"},
        headers=user["headers"],
    )
    assert estimates.status_code == 200
    body = estimates.json()
    satellite = [
        item for item in body["items"] if item.get("source") == "satellite_acquisition"
    ]
    assert len(satellite) == 1
    assert satellite[0]["scene_id"] == scene.id
    assert satellite[0]["point_id"] == "PY-SAT-01"
    assert satellite[0]["status"] == "experimental"
    assert satellite[0]["value"] == pytest.approx(model.predict(BANDS).value)
    assert_response_matches_openapi(
        api_client, "/api/v1/lakes/{lake_id}/estimates", "get", 200, body
    )

    # Una segunda solicitud del mismo período no descarga de nuevo ni duplica filas.
    second = _enqueue(api_client, user, lake["id"])
    assert consume_once(model_acquisition_worker, lambda: provider, model, MODEL_ID)
    assert _job(second["id"])["summary"]["already_available"] == 1
    count = database.fetch_one(
        "SELECT count(*) AS n FROM satellite.acquisition_results WHERE lake_id = %s",
        (str(lake["id"]),),
    )
    assert count["n"] == 1


def test_worker_retries_transient_errors_and_fails_permanent_ones(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    create_pg_station: Callable[..., dict[str, Any]],
    lake_jobs: list[str],
    model: BackpropModel,
) -> None:
    user = create_pg_user(role="investigador")
    lake = create_pg_lake()
    lake_jobs.append(str(lake["id"]))
    create_pg_station(lake["id"])
    model_acquisition_worker.heartbeat()

    job = _enqueue(api_client, user, lake["id"])
    busy = FakeProvider(_scene(), AcquisitionError("provider_busy", retryable=True))
    assert consume_once(model_acquisition_worker, lambda: busy, model, MODEL_ID)
    stored = _job(job["id"])
    assert stored["status"] == "running" and stored["error_code"] == "provider_busy"
    assert stored["leased"] is True and stored["finished_at"] is None
    # Durante el enfriamiento de un minuto nadie más toma la cola.
    assert model_acquisition_worker.claim() is None

    database.execute(
        "UPDATE satellite.acquisition_jobs SET lease_until = now() - interval '1 second' WHERE id = %s",
        (job["id"],),
    )
    rejected = FakeProvider(_scene(), AcquisitionError("provider_rejected"))
    assert consume_once(model_acquisition_worker, lambda: rejected, model, MODEL_ID)
    stored = _job(job["id"])
    assert stored["status"] == "failed" and stored["error_code"] == "provider_rejected"
    assert stored["finished_at"] is not None


def test_finish_with_a_stale_lease_publishes_nothing(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    create_pg_station: Callable[..., dict[str, Any]],
    lake_jobs: list[str],
) -> None:
    user = create_pg_user(role="investigador")
    lake = create_pg_lake()
    lake_jobs.append(str(lake["id"]))
    create_pg_station(lake["id"])
    model_acquisition_worker.heartbeat()
    _enqueue(api_client, user, lake["id"])

    claimed = model_acquisition_worker.claim()
    assert claimed is not None and str(claimed["lake_id"]) == str(lake["id"])
    stale = {**claimed, "lease_token": uuid4()}
    with pytest.raises(AcquisitionError, match="lease_lost"):
        model_acquisition_worker.finish(stale, [], {})
    database.execute(
        "UPDATE satellite.acquisition_jobs SET status = 'failed', lease_until = NULL WHERE id = %s",
        (claimed["id"],),
    )
