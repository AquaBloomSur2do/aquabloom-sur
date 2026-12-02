"""Pruebas de integración sobre PostgreSQL real para adquisición satelital (AQU-492)."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database
from apps.api.app.domains.acquisition.schemas_acquisition import (
    MAX_JOBS_PER_ACCOUNT_PER_DAY,
    MAX_PERIOD_DAYS,
    MAX_SCENES_PER_STATION,
    MIN_START_DATE,
    SANTIAGO_TZ,
    WORKER_HEARTBEAT_MAX_AGE_SECONDS,
    today_in_santiago,
)
from apps.api.tests.pg_fixtures import PgCleanup
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

STATUS_PATH = "/api/v1/satellite-acquisition/status"
UNREACHABLE_DSN = "postgresql://nadie:nada@127.0.0.1:1/inexistente?connect_timeout=1"

STATUS_KEYS = {
    "available",
    "can_request",
    "reason",
    "max_period_days",
    "max_scenes_per_station",
    "max_jobs_per_account_per_day",
    "request_key",
    "suggested_start_date",
    "suggested_end_date",
}

JOB_KEYS = {
    "id",
    "lake_id",
    "start_date",
    "end_date",
    "status",
    "created_at",
    "finished_at",
    "error_code",
    "summary",
}


def _jobs_path(lake_id: Any) -> str:
    return f"/api/v1/lakes/{lake_id}/satellite-jobs"


@dataclass
class AcquisitionCleanup:
    """Elimina en orden de FKs los trabajos y eventos creados por cada prueba."""

    job_ids: list[str] = field(default_factory=list)
    lake_ids: list[str] = field(default_factory=list)

    def track_job(self, job_id: Any) -> None:
        self.job_ids.append(str(job_id))

    def track_lake(self, lake_id: Any) -> None:
        self.lake_ids.append(str(lake_id))

    def purge(self) -> None:
        with database.get_db_connection() as connection:
            collected_ids = set(self.job_ids)
            if self.lake_ids:
                rows = connection.execute(
                    """
                    SELECT id
                    FROM satellite.acquisition_jobs
                    WHERE lake_id = ANY(%s::uuid[])
                    """,
                    (self.lake_ids,),
                ).fetchall()
                collected_ids.update(str(row["id"]) for row in rows)

            all_job_ids = sorted(collected_ids)
            if all_job_ids:
                connection.execute(
                    """
                    DELETE FROM public.audit_events
                    WHERE resource_type = 'satellite_acquisition_job'
                      AND resource_id = ANY(%s::uuid[])
                    """,
                    (all_job_ids,),
                )
                connection.execute(
                    """
                    DELETE FROM satellite.acquisition_results
                    WHERE job_id = ANY(%s::uuid[])
                    """,
                    (all_job_ids,),
                )
                connection.execute(
                    """
                    DELETE FROM satellite.acquisition_jobs
                    WHERE id = ANY(%s::uuid[])
                    """,
                    (all_job_ids,),
                )


@pytest.fixture
def acq_cleanup(pg_cleanup: PgCleanup) -> Iterator[AcquisitionCleanup]:
    tracker = AcquisitionCleanup()
    yield tracker
    tracker.purge()


@pytest.fixture(autouse=True)
def restore_worker_heartbeat(pg_pool: None) -> Iterator[None]:
    """Preserva el estado previo de `satellite.acquisition_worker` (`id = 1`)."""
    previous = database.fetch_one(
        "SELECT id, heartbeat_at FROM satellite.acquisition_worker WHERE id = 1"
    )
    yield
    with database.get_db_connection() as connection:
        if previous is None:
            connection.execute("DELETE FROM satellite.acquisition_worker WHERE id = 1")
        else:
            connection.execute(
                """
                INSERT INTO satellite.acquisition_worker (id, heartbeat_at)
                VALUES (1, %s)
                ON CONFLICT (id) DO UPDATE SET heartbeat_at = EXCLUDED.heartbeat_at
                """,
                (previous["heartbeat_at"],),
            )


@pytest.fixture
def set_worker_heartbeat() -> Callable[[int | None], None]:
    """Configura `heartbeat_at` relativo a `now()` o elimina la fila si es `None`."""

    def _apply(age_seconds: int | None) -> None:
        with database.get_db_connection() as connection:
            if age_seconds is None:
                connection.execute(
                    "DELETE FROM satellite.acquisition_worker WHERE id = 1"
                )
            else:
                connection.execute(
                    """
                    INSERT INTO satellite.acquisition_worker (id, heartbeat_at)
                    VALUES (1, now() - make_interval(secs => %s))
                    ON CONFLICT (id)
                    DO UPDATE SET heartbeat_at = EXCLUDED.heartbeat_at
                    """,
                    (age_seconds,),
                )

    return _apply


def _insert_raw_job(
    acq_cleanup: AcquisitionCleanup,
    *,
    lake_id: UUID | str,
    user_id: UUID | str,
    start_date: date,
    end_date: date,
    status: str = "succeeded",
    created_at: datetime | None = None,
) -> UUID:
    job_id = uuid4()
    acq_cleanup.track_job(job_id)
    with database.get_db_connection() as connection:
        if created_at is None:
            connection.execute(
                """
                INSERT INTO satellite.acquisition_jobs (
                    id, lake_id, requested_by, idempotency_key, peer_hash,
                    start_date, end_date, status
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(job_id),
                    str(lake_id),
                    str(user_id),
                    str(uuid4()),
                    f"synthetic-hash-{job_id.hex}",
                    start_date,
                    end_date,
                    status,
                ),
            )
        else:
            connection.execute(
                """
                INSERT INTO satellite.acquisition_jobs (
                    id, lake_id, requested_by, idempotency_key, peer_hash,
                    start_date, end_date, status, created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    str(job_id),
                    str(lake_id),
                    str(user_id),
                    str(uuid4()),
                    f"synthetic-hash-{job_id.hex}",
                    start_date,
                    end_date,
                    status,
                    created_at,
                ),
            )
    return job_id


def _valid_period() -> tuple[date, date]:
    end_date = today_in_santiago()
    start_date = end_date - timedelta(days=6)
    return start_date, end_date


def test_status_worker_alive_and_dead(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    set_worker_heartbeat: Callable[[int | None], None],
) -> None:
    user = create_pg_user(role="investigador")

    set_worker_heartbeat(5)
    alive_resp = api_client.get(STATUS_PATH, headers=user["headers"])
    assert alive_resp.status_code == 200
    assert alive_resp.headers.get("Cache-Control") == "no-store"
    assert_response_matches_openapi(
        api_client, STATUS_PATH, "get", 200, alive_resp.json()
    )

    body = alive_resp.json()
    assert set(body.keys()) == STATUS_KEYS
    assert body["available"] is True
    assert body["can_request"] is True
    assert body["reason"] is None
    assert body["max_period_days"] == MAX_PERIOD_DAYS
    assert body["max_scenes_per_station"] == MAX_SCENES_PER_STATION
    assert body["max_jobs_per_account_per_day"] == MAX_JOBS_PER_ACCOUNT_PER_DAY

    expected_end = today_in_santiago()
    expected_start = expected_end - timedelta(days=6)
    assert body["suggested_end_date"] == expected_end.isoformat()
    assert body["suggested_start_date"] == expected_start.isoformat()
    assert (
        date.fromisoformat(body["suggested_end_date"])
        - date.fromisoformat(body["suggested_start_date"])
    ).days + 1 == 7

    second_resp = api_client.get(STATUS_PATH, headers=user["headers"])
    assert second_resp.status_code == 200
    assert UUID(body["request_key"]) != UUID(second_resp.json()["request_key"])

    set_worker_heartbeat(WORKER_HEARTBEAT_MAX_AGE_SECONDS + 15)
    stale_resp = api_client.get(STATUS_PATH, headers=user["headers"])
    assert stale_resp.status_code == 200
    assert stale_resp.headers.get("Cache-Control") == "no-store"
    stale_body = stale_resp.json()
    assert stale_body["available"] is False
    assert stale_body["can_request"] is False
    assert isinstance(stale_body["reason"], str) and stale_body["reason"]

    set_worker_heartbeat(None)
    missing_resp = api_client.get(STATUS_PATH, headers=user["headers"])
    assert missing_resp.status_code == 200
    assert missing_resp.json()["available"] is False
    assert missing_resp.json()["can_request"] is False


def test_status_can_request_false_for_auditor_and_exhausted_quota(
    api_client: TestClient,
    acq_cleanup: AcquisitionCleanup,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    set_worker_heartbeat: Callable[[int | None], None],
) -> None:
    set_worker_heartbeat(5)
    auditor = create_pg_user(role="auditor")
    auditor_resp = api_client.get(STATUS_PATH, headers=auditor["headers"])
    assert auditor_resp.status_code == 200
    assert auditor_resp.json()["available"] is True
    assert auditor_resp.json()["can_request"] is False
    assert auditor_resp.json()["reason"]

    researcher = create_pg_user(role="investigador")
    lake = create_pg_lake()
    acq_cleanup.track_lake(lake["id"])
    start_date, end_date = _valid_period()

    for _ in range(MAX_JOBS_PER_ACCOUNT_PER_DAY):
        _insert_raw_job(
            acq_cleanup,
            lake_id=lake["id"],
            user_id=researcher["id"],
            start_date=start_date,
            end_date=end_date,
            status="succeeded",
        )

    exhausted_resp = api_client.get(STATUS_PATH, headers=researcher["headers"])
    assert exhausted_resp.status_code == 200
    assert exhausted_resp.json()["available"] is True
    assert exhausted_resp.json()["can_request"] is False
    assert exhausted_resp.json()["reason"]


def test_status_requires_auth_and_handles_db_down(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    restore_pg_pool: None,
) -> None:
    unauth = api_client.get(STATUS_PATH)
    assert unauth.status_code == 401
    assert unauth.json()["error"] == "HTTP Error"
    assert "correlation_id" in unauth.json()

    user = create_pg_user(role="investigador")
    database.init_db_pool(UNREACHABLE_DSN)
    down = api_client.get(STATUS_PATH, headers=user["headers"])
    assert down.status_code == 503
    assert down.json()["error"] == "ServiceUnavailable"
    assert "correlation_id" in down.json()


def test_post_satellite_job_enqueues_and_is_idempotent(
    api_client: TestClient,
    acq_cleanup: AcquisitionCleanup,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    set_worker_heartbeat: Callable[[int | None], None],
) -> None:
    set_worker_heartbeat(5)
    user = create_pg_user(role="investigador")
    lake = create_pg_lake()
    acq_cleanup.track_lake(lake["id"])

    start_date, end_date = _valid_period()
    idem_key = str(uuid4())
    headers = {**user["headers"], "X-Idempotency-Key": idem_key}
    payload = {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
    }

    first = api_client.post(_jobs_path(lake["id"]), json=payload, headers=headers)
    assert first.status_code == 202
    assert first.headers.get("Cache-Control") == "no-store"
    assert_response_matches_openapi(
        api_client,
        "/api/v1/lakes/{lake_id}/satellite-jobs",
        "post",
        202,
        first.json(),
    )

    job_body = first.json()
    acq_cleanup.track_job(job_body["id"])
    assert set(job_body.keys()) == JOB_KEYS
    assert job_body["lake_id"] == str(lake["id"])
    assert job_body["start_date"] == start_date.isoformat()
    assert job_body["end_date"] == end_date.isoformat()
    assert job_body["status"] == "queued"
    assert job_body["finished_at"] is None
    assert job_body["error_code"] is None
    assert job_body["summary"] is None

    row = database.fetch_one(
        """
        SELECT id, lake_id, requested_by, idempotency_key, peer_hash,
               start_date, end_date, status, lease_token
        FROM satellite.acquisition_jobs
        WHERE id = %s
        """,
        (job_body["id"],),
    )
    assert row is not None
    assert row["status"] == "queued"
    assert str(row["requested_by"]) == str(user["id"])
    assert str(row["idempotency_key"]) == idem_key
    assert len(row["peer_hash"]) == 64
    assert row["lease_token"] is None

    replay = api_client.post(_jobs_path(lake["id"]), json=payload, headers=headers)
    assert replay.status_code == 202
    assert replay.headers.get("Cache-Control") == "no-store"
    assert replay.json()["id"] == job_body["id"]

    count_row = database.fetch_one(
        """
        SELECT count(*) AS total
        FROM satellite.acquisition_jobs
        WHERE requested_by = %s AND idempotency_key = %s
        """,
        (str(user["id"]), idem_key),
    )
    assert count_row["total"] == 1


def test_post_satellite_job_validation_422_cases(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    acq_cleanup: AcquisitionCleanup,
) -> None:
    auditor = create_pg_user(role="auditor")
    lake = create_pg_lake()
    acq_cleanup.track_lake(lake["id"])
    today = today_in_santiago()
    valid_headers = {**auditor["headers"], "X-Idempotency-Key": str(uuid4())}

    cases: list[tuple[dict[str, Any], dict[str, str]]] = [
        (
            {
                "start_date": today.isoformat(),
                "end_date": (today - timedelta(days=1)).isoformat(),
            },
            valid_headers,
        ),
        (
            {
                "start_date": (today - timedelta(days=31)).isoformat(),
                "end_date": today.isoformat(),
            },
            valid_headers,
        ),
        (
            {
                "start_date": (MIN_START_DATE - timedelta(days=1)).isoformat(),
                "end_date": MIN_START_DATE.isoformat(),
            },
            valid_headers,
        ),
        (
            {
                "start_date": today.isoformat(),
                "end_date": (today + timedelta(days=1)).isoformat(),
            },
            valid_headers,
        ),
        (
            {
                "start_date": (today - timedelta(days=1)).isoformat(),
                "end_date": today.isoformat(),
            },
            auditor["headers"],
        ),
        (
            {
                "start_date": (today - timedelta(days=1)).isoformat(),
                "end_date": today.isoformat(),
            },
            {**auditor["headers"], "X-Idempotency-Key": "no-es-un-uuid"},
        ),
        (
            {
                "start_date": (today - timedelta(days=1)).isoformat(),
                "end_date": today.isoformat(),
                "extra_field": "no-permitido",
            },
            valid_headers,
        ),
    ]

    for payload, headers in cases:
        resp = api_client.post(_jobs_path(lake["id"]), json=payload, headers=headers)
        assert resp.status_code == 422, f"Falló caso 422 con payload={payload}"
        body = resp.json()
        assert body["error"] == "Validation Error"
        assert "details" in body
        assert "correlation_id" in body


def test_post_satellite_job_errors_and_quota_429(
    api_client: TestClient,
    acq_cleanup: AcquisitionCleanup,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    set_worker_heartbeat: Callable[[int | None], None],
) -> None:
    start_date, end_date = _valid_period()
    payload = {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
    }

    auditor = create_pg_user(role="auditor")
    resp_403 = api_client.post(
        _jobs_path(uuid4()),
        json=payload,
        headers={**auditor["headers"], "X-Idempotency-Key": str(uuid4())},
    )
    assert resp_403.status_code == 403
    assert resp_403.headers.get("Cache-Control") == "no-store"
    assert resp_403.json()["error"] == "HTTP Error"

    researcher = create_pg_user(role="investigador")
    inactive_lake = create_pg_lake(status="inactive")
    acq_cleanup.track_lake(inactive_lake["id"])

    for bad_lake_id in (uuid4(), inactive_lake["id"], "lake-no-uuid"):
        resp_404 = api_client.post(
            _jobs_path(bad_lake_id),
            json=payload,
            headers={**researcher["headers"], "X-Idempotency-Key": str(uuid4())},
        )
        assert resp_404.status_code == 404
        assert resp_404.headers.get("Cache-Control") == "no-store"
        assert resp_404.json()["error"] == "Not Found"

    lake = create_pg_lake()
    acq_cleanup.track_lake(lake["id"])
    set_worker_heartbeat(WORKER_HEARTBEAT_MAX_AGE_SECONDS + 30)
    resp_503 = api_client.post(
        _jobs_path(lake["id"]),
        json=payload,
        headers={**researcher["headers"], "X-Idempotency-Key": str(uuid4())},
    )
    assert resp_503.status_code == 503
    assert resp_503.headers.get("Cache-Control") == "no-store"
    assert resp_503.json()["error"] == "ServiceUnavailable"

    set_worker_heartbeat(5)
    same_key = str(uuid4())
    ok_resp = api_client.post(
        _jobs_path(lake["id"]),
        json=payload,
        headers={**researcher["headers"], "X-Idempotency-Key": same_key},
    )
    assert ok_resp.status_code == 202
    acq_cleanup.track_job(ok_resp.json()["id"])

    other_payload = {
        "start_date": (end_date - timedelta(days=2)).isoformat(),
        "end_date": end_date.isoformat(),
    }
    resp_409_key = api_client.post(
        _jobs_path(lake["id"]),
        json=other_payload,
        headers={**researcher["headers"], "X-Idempotency-Key": same_key},
    )
    assert resp_409_key.status_code == 409
    assert resp_409_key.headers.get("Cache-Control") == "no-store"

    resp_409_overlap = api_client.post(
        _jobs_path(lake["id"]),
        json=other_payload,
        headers={**researcher["headers"], "X-Idempotency-Key": str(uuid4())},
    )
    assert resp_409_overlap.status_code == 409
    assert resp_409_overlap.headers.get("Cache-Control") == "no-store"

    # Liberar trabajo activo y completar 4 trabajos en el día de Santiago -> 5to da 429
    database.execute(
        "UPDATE satellite.acquisition_jobs SET status = 'succeeded' WHERE id = %s",
        (ok_resp.json()["id"],),
    )
    yesterday_santiago = datetime.combine(
        today_in_santiago() - timedelta(days=1), time(15, 0), tzinfo=SANTIAGO_TZ
    )
    _insert_raw_job(
        acq_cleanup,
        lake_id=lake["id"],
        user_id=researcher["id"],
        start_date=start_date,
        end_date=end_date,
        status="succeeded",
        created_at=yesterday_santiago,
    )
    for _ in range(MAX_JOBS_PER_ACCOUNT_PER_DAY - 1):
        _insert_raw_job(
            acq_cleanup,
            lake_id=lake["id"],
            user_id=researcher["id"],
            start_date=start_date,
            end_date=end_date,
            status="succeeded",
        )

    resp_429 = api_client.post(
        _jobs_path(lake["id"]),
        json=payload,
        headers={**researcher["headers"], "X-Idempotency-Key": str(uuid4())},
    )
    assert resp_429.status_code == 429
    assert resp_429.headers.get("Retry-After") == "3600"
    assert resp_429.headers.get("Cache-Control") == "no-store"


def test_post_five_concurrent_same_key_creates_single_row(
    api_client: TestClient,
    acq_cleanup: AcquisitionCleanup,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    set_worker_heartbeat: Callable[[int | None], None],
) -> None:
    set_worker_heartbeat(5)
    user = create_pg_user(role="investigador")
    lake = create_pg_lake()
    acq_cleanup.track_lake(lake["id"])

    start_date, end_date = _valid_period()
    idem_key = str(uuid4())
    headers = {**user["headers"], "X-Idempotency-Key": idem_key}
    payload = {
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
    }
    barrier = threading.Barrier(5)

    def _send_request() -> tuple[int, str]:
        barrier.wait()
        resp = api_client.post(_jobs_path(lake["id"]), json=payload, headers=headers)
        return resp.status_code, resp.json()["id"]

    with ThreadPoolExecutor(max_workers=5) as pool:
        results = list(pool.map(lambda _: _send_request(), range(5)))

    assert all(code == 202 for code, _ in results)
    returned_ids = {job_id for _, job_id in results}
    assert len(returned_ids) == 1
    acq_cleanup.track_job(next(iter(returned_ids)))

    count_row = database.fetch_one(
        """
        SELECT count(*) AS total
        FROM satellite.acquisition_jobs
        WHERE requested_by = %s AND idempotency_key = %s
        """,
        (str(user["id"]), idem_key),
    )
    assert count_row["total"] == 1


def test_get_lake_satellite_jobs_order_limit_and_missing_lakes(
    api_client: TestClient,
    acq_cleanup: AcquisitionCleanup,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
) -> None:
    user = create_pg_user(role="auditor")
    lake = create_pg_lake()
    inactive_lake = create_pg_lake(status="inactive")
    acq_cleanup.track_lake(lake["id"])
    acq_cleanup.track_lake(inactive_lake["id"])

    start_date, end_date = _valid_period()
    base_ts = datetime.now(SANTIAGO_TZ) - timedelta(hours=2)
    created_ids: list[str] = []
    for idx in range(25):
        job_id = _insert_raw_job(
            acq_cleanup,
            lake_id=lake["id"],
            user_id=user["id"],
            start_date=start_date,
            end_date=end_date,
            status="succeeded",
            created_at=base_ts + timedelta(seconds=idx),
        )
        created_ids.append(str(job_id))

    resp = api_client.get(_jobs_path(lake["id"]), headers=user["headers"])
    assert resp.status_code == 200
    assert resp.headers.get("Cache-Control") == "no-store"
    assert_response_matches_openapi(
        api_client,
        "/api/v1/lakes/{lake_id}/satellite-jobs",
        "get",
        200,
        resp.json(),
    )

    items = resp.json()["items"]
    assert len(items) == 20
    assert [item["id"] for item in items] == list(reversed(created_ids))[:20]

    for empty_target in (inactive_lake["id"], uuid4(), "no-es-uuid"):
        empty_resp = api_client.get(_jobs_path(empty_target), headers=user["headers"])
        assert empty_resp.status_code == 200
        assert empty_resp.headers.get("Cache-Control") == "no-store"
        assert empty_resp.json() == {"items": []}
