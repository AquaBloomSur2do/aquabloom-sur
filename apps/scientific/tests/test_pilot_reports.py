"""Pruebas de persistencia y consulta de informes vinculados al piloto (S3-59)."""

import copy
import os
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi import Header, HTTPException, status
from fastapi.testclient import TestClient

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "test-service-key")
os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "test-secret-token")

from apps.scientific.app.core.dependencies import require_authenticated_user
from apps.scientific.app.domains.execution import (
    controller_execution,
    service_execution,
)
from apps.scientific.app.main import app

client = TestClient(app)

USER_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
ORGANIZATION_ID = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
OTHER_ORGANIZATION_ID = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
JOB_ID = "11111111-1111-4111-8111-111111111111"
QUEUED_JOB_ID = "22222222-2222-4222-8222-222222222222"
DATASET_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
VERSION_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OTHER_VERSION_ID = "99999999-9999-4999-8999-999999999999"

AUTH_HEADERS = {
    "Authorization": "Bearer test-user-token",
    "X-Organization-ID": ORGANIZATION_ID,
}


def fake_authenticated_user(
    authorization: str | None = Header(default=None),
) -> dict:
    if authorization != "Bearer test-user-token":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario no autenticado",
        )
    return {"sub": USER_ID}


def sample_pilot_report(dataset_version_id: str = VERSION_ID) -> dict:
    return {
        "method": {
            "model": "baseline",
            "strategy": "mean_clorofila_a",
            "target_variable": "clorofila_a",
            "split_strategy": "sequential",
            "split_ratio": 0.8,
            "configuration": {"algorithm": "baseline"},
            "code_version": "dev",
            "environment": "test",
        },
        "results": {
            "prediction_value": 15.0,
            "unit": "ug/L",
            "predictions": [15.0],
            "metrics": {"mae": 15.0, "rmse": 15.0},
            "train_sample_count": 2,
            "validation_sample_count": 1,
        },
        "limitations": [
            "Modelo baseline de referencia; no incorpora variables espectrales ni espaciales."
        ],
        "provenance": {
            "dataset_id": DATASET_ID,
            "dataset_version_id": dataset_version_id,
            "scene_id": "No informado",
            "scene_identifier": "No informado",
            "model_version_id": "No informado",
            "execution_job_id": "No informado",
            "manifest": {
                "manifest_checksum": "a" * 64,
                "storage_path": f"datasets/{DATASET_ID}/v1/manifest.json",
                "sources": [
                    {
                        "id": "sentinel-2",
                        "name": "Sentinel-2",
                        "checksum": "b" * 64,
                    }
                ],
            },
        },
    }


class FakePilotReportQuery:
    def __init__(self, database, table_name: str):
        self.database = database
        self.table_name = table_name
        self.filters: dict[str, str] = {}
        self.insert_payload = None
        self.update_payload = None
        self._limit: int | None = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, column: str, value):
        self.filters[column] = str(value)
        return self

    def limit(self, limit_value: int):
        self._limit = limit_value
        return self

    def insert(self, payload: dict):
        self.insert_payload = payload
        return self

    def update(self, payload: dict):
        self.update_payload = payload
        return self

    def _target_rows(self) -> list[dict]:
        if self.table_name == "scientific_jobs":
            return self.database.jobs
        if self.table_name == "pilot_reports":
            return self.database.pilot_reports
        raise AssertionError(f"Tabla inesperada: {self.table_name}")

    def execute(self):
        rows = self._target_rows()

        if self.update_payload is not None:
            updated = []
            for row in rows:
                if all(str(row.get(col)) == val for col, val in self.filters.items()):
                    row.update(copy.deepcopy(self.update_payload))
                    updated.append(copy.deepcopy(row))
            return SimpleNamespace(data=updated)

        if self.insert_payload is not None:
            now_iso = datetime.now(UTC).isoformat()
            new_row = {
                "id": str(uuid.uuid4()),
                "created_at": now_iso,
                "updated_at": now_iso,
                **copy.deepcopy(self.insert_payload),
            }
            rows.append(new_row)
            return SimpleNamespace(data=[copy.deepcopy(new_row)])

        matched = [
            copy.deepcopy(row)
            for row in rows
            if all(str(row.get(col)) == val for col, val in self.filters.items())
        ]
        if self._limit is not None:
            matched = matched[: self._limit]
        return SimpleNamespace(data=matched)


class FakePilotReportDatabase:
    def __init__(self):
        now_iso = datetime.now(UTC).isoformat()
        self.memberships = [
            {
                "user_id": USER_ID,
                "organization_id": ORGANIZATION_ID,
                "status": "active",
                "organization_status": "active",
            },
            {
                "user_id": USER_ID,
                "organization_id": OTHER_ORGANIZATION_ID,
                "status": "active",
                "organization_status": "active",
            },
        ]
        self.jobs = [
            {
                "id": JOB_ID,
                "organization_id": ORGANIZATION_ID,
                "job_type": "training",
                "status": "completed",
                "dataset_version_id": VERSION_ID,
                "model_version_id": None,
                "config": {"dataset_id": DATASET_ID, "version_id": VERSION_ID},
                "result": {
                    "model": "baseline",
                    "dataset_version_id": VERSION_ID,
                    "pilot_report": sample_pilot_report(),
                },
                "created_at": now_iso,
            },
            {
                "id": QUEUED_JOB_ID,
                "organization_id": ORGANIZATION_ID,
                "job_type": "training",
                "status": "queued",
                "dataset_version_id": VERSION_ID,
                "config": {"dataset_id": DATASET_ID, "version_id": VERSION_ID},
                "result": None,
                "created_at": now_iso,
            },
        ]
        self.pilot_reports: list[dict] = []

    def table(self, table_name: str):
        return FakePilotReportQuery(self, table_name)


@pytest.fixture
def pilot_report_db(monkeypatch):
    database = FakePilotReportDatabase()
    monkeypatch.setattr(controller_execution, "supabase", database)
    monkeypatch.setattr(
        service_execution,
        "has_active_organization_membership",
        lambda user_id, organization_id: any(
            m["user_id"] == str(user_id)
            and m["organization_id"] == str(organization_id)
            and m["status"] == "active"
            and m["organization_status"] == "active"
            for m in database.memberships
        ),
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        require_authenticated_user,
        fake_authenticated_user,
    )
    return database


def test_save_and_retrieve_pilot_report_linked_to_job(pilot_report_db):
    """Guarda un informe vinculado al piloto completado y lo recupera por trabajo e ID."""
    save_response = client.post(
        f"/api/v1/executions/{JOB_ID}/pilot-report",
        json={"title": "Informe Piloto Villarrica v1"},
        headers=AUTH_HEADERS,
    )
    assert save_response.status_code == 201
    saved = save_response.json()
    report_id = saved["report_id"]
    assert saved["job_id"] == JOB_ID
    assert saved["organization_id"] == ORGANIZATION_ID
    assert saved["dataset_version_id"] == VERSION_ID
    assert saved["title"] == "Informe Piloto Villarrica v1"
    assert saved["report"]["job_type"] == "training"
    assert saved["report"]["status"] == "completed"
    assert saved["report"]["provenance"]["execution_job_id"] == JOB_ID
    assert saved["report"]["provenance"]["scene_id"] == "No informado"
    assert saved["report"]["provenance"]["manifest"]["manifest_checksum"] == "a" * 64
    assert saved["report"]["results"]["unit"] == "ug/L"
    assert any("preliminar" in item for item in saved["report"]["limitations"])
    assert any(
        "no confirma toxicidad" in item for item in saved["report"]["limitations"]
    )
    assert saved["report"]["provenance"]["manifest"]["sources"][0] == {
        "id": "sentinel-2",
        "name": "Sentinel-2",
        "checksum": "b" * 64,
    }
    assert len(pilot_report_db.pilot_reports) == 1

    by_job_response = client.get(
        f"/api/v1/executions/{JOB_ID}/pilot-report",
        headers=AUTH_HEADERS,
    )
    assert by_job_response.status_code == 200
    assert by_job_response.json()["report_id"] == report_id

    by_id_response = client.get(
        f"/api/v1/executions/pilot-reports/{report_id}",
        headers=AUTH_HEADERS,
    )
    assert by_id_response.status_code == 200
    assert by_id_response.json()["job_id"] == JOB_ID

    list_response = client.get(
        "/api/v1/executions/pilot-reports",
        params={"job_id": JOB_ID},
        headers=AUTH_HEADERS,
    )
    assert list_response.status_code == 200
    assert list_response.json()["total"] == 1
    assert list_response.json()["items"][0]["report_id"] == report_id


def test_save_pilot_report_is_idempotent_on_resave(pilot_report_db):
    """Guardar nuevamente el informe de un mismo piloto actualiza el registro (200)."""
    first = client.post(
        f"/api/v1/executions/{JOB_ID}/pilot-report",
        json={"title": "Versión inicial"},
        headers=AUTH_HEADERS,
    )
    assert first.status_code == 201
    report_id = first.json()["report_id"]

    second = client.post(
        f"/api/v1/executions/{JOB_ID}/pilot-report",
        json={"title": "Versión revisada"},
        headers=AUTH_HEADERS,
    )
    assert second.status_code == 200
    assert second.json()["report_id"] == report_id
    assert second.json()["title"] == "Versión revisada"
    assert len(pilot_report_db.pilot_reports) == 1


def test_save_pilot_report_rejects_incomplete_job_and_version_mismatch(pilot_report_db):
    """Rechaza trabajos no completados (409) e informes de otra versión (422)."""
    queued_response = client.post(
        f"/api/v1/executions/{QUEUED_JOB_ID}/pilot-report",
        json={},
        headers=AUTH_HEADERS,
    )
    assert queued_response.status_code == 409

    mismatched_report = sample_pilot_report(dataset_version_id=OTHER_VERSION_ID)
    mismatch_response = client.post(
        f"/api/v1/executions/{JOB_ID}/pilot-report",
        json={"report": mismatched_report},
        headers=AUTH_HEADERS,
    )
    assert mismatch_response.status_code == 422


def test_save_pilot_report_rejects_fabricated_manifest_reference(pilot_report_db):
    """No permite reemplazar la procedencia persistida por referencias inventadas."""
    report = sample_pilot_report()
    report["provenance"]["manifest"]["manifest_checksum"] = "c" * 64

    response = client.post(
        f"/api/v1/executions/{JOB_ID}/pilot-report",
        json={"report": report},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422
    assert pilot_report_db.pilot_reports == []


def test_pilot_report_enforces_organization_isolation(pilot_report_db):
    """Impide guardar o leer informes desde otra organización distinta a la del piloto."""
    other_org_headers = {
        "Authorization": "Bearer test-user-token",
        "X-Organization-ID": OTHER_ORGANIZATION_ID,
    }
    forbidden_save = client.post(
        f"/api/v1/executions/{JOB_ID}/pilot-report",
        json={},
        headers=other_org_headers,
    )
    assert forbidden_save.status_code == 404

    created = client.post(
        f"/api/v1/executions/{JOB_ID}/pilot-report",
        json={},
        headers=AUTH_HEADERS,
    )
    assert created.status_code == 201
    report_id = created.json()["report_id"]

    cross_org_get = client.get(
        f"/api/v1/executions/pilot-reports/{report_id}",
        headers=other_org_headers,
    )
    assert cross_org_get.status_code == 404


def test_get_pilot_report_by_id_requires_authentication(pilot_report_db):
    created = client.post(
        f"/api/v1/executions/{JOB_ID}/pilot-report",
        json={},
        headers=AUTH_HEADERS,
    )
    report_id = created.json()["report_id"]

    response = client.get(
        f"/api/v1/executions/pilot-reports/{report_id}",
        headers={"X-Organization-ID": ORGANIZATION_ID},
    )

    assert response.status_code == 401
