import hashlib
import logging
import os
import uuid
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import Header, HTTPException, status
from fastapi.testclient import TestClient

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "test-service-key")
os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "test-secret-token")

from apps.api.app.core.dependencies import (
    require_internal_service as api_require_internal_service,
)
from apps.api.app.domains.internal import controller_internal
from apps.api.app.gateway import controller_gateway, service_gateway
from apps.api.app.main import app
from apps.scientific.app.core.dependencies import (
    require_authenticated_user,
    require_internal_service,
)
from apps.scientific.app.main import app as scientific_app

client = TestClient(app)

USER_ID = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
ORGANIZATION_ID = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
OTHER_ORGANIZATION_ID = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
DATASET_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
VERSION_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
OTHER_DATASET_ID = "99999999-9999-4999-8999-999999999999"
OTHER_VERSION_ID = "88888888-8888-4888-8888-888888888888"
MODEL_VERSION_ID = "ffffffff-ffff-4fff-8fff-ffffffffffff"
TRAINING_JOB_ID = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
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


class FakeQuery:
    def __init__(self, database, schema_name, table_name):
        self.database = database
        self.schema_name = schema_name
        self.table_name = table_name
        self.filters = {}
        self.insert_payload = None
        self.update_payload = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, column, value):
        self.filters[column] = str(value)
        return self

    def limit(self, _limit):
        return self

    def insert(self, payload):
        self.insert_payload = payload
        return self

    def update(self, payload):
        self.update_payload = payload
        return self

    def execute(self):
        if self.table_name == "memberships":
            rows = [
                membership
                for membership in self.database.memberships
                if all(
                    str(
                        membership.get("organization_status")
                        if key == "organizations.status"
                        else membership.get(key)
                    )
                    == str(value)
                    for key, value in self.filters.items()
                )
            ]
            return SimpleNamespace(data=rows)

        if self.schema_name == "dataset" and self.table_name == "versions":
            rows = [
                version
                for version in self.database.versions
                if all(
                    str(version.get(key)) == str(value)
                    for key, value in self.filters.items()
                )
            ]
            return SimpleNamespace(data=rows)

        if self.schema_name == "dataset" and self.table_name == "datasets":
            rows = [
                dataset
                for dataset in self.database.datasets
                if all(
                    str(dataset.get(key)) == str(value)
                    for key, value in self.filters.items()
                )
            ]
            return SimpleNamespace(data=rows)

        if self.table_name != "scientific_jobs":
            raise AssertionError(f"Unexpected table: {self.table_name}")

        if self.update_payload is not None:
            updated = []
            for row in self.database.jobs:
                if all(
                    str(row.get(column)) == value
                    for column, value in self.filters.items()
                ):
                    row.update(self.update_payload)
                    updated.append(row)
            return SimpleNamespace(data=updated)

        if self.insert_payload is not None:
            row = {
                **self.insert_payload,
                "id": str(uuid.uuid4()),
                "created_at": datetime.now(UTC).isoformat(),
                "result": None,
            }
            self.database.jobs.append(row)
            return SimpleNamespace(data=[row])

        rows = [
            dict(row)
            for row in self.database.jobs
            if all(
                str(row.get(column)) == value
                for column, value in self.filters.items()
            )
        ]
        return SimpleNamespace(data=rows)


class FakeStagingDatabase:
    def __init__(self):
        self.versions = [
            {
                "id": VERSION_ID,
                "dataset_id": DATASET_ID,
                "state": "PUBLISHED",
                "status": "published",
            }
        ]
        self.datasets = [{"id": DATASET_ID, "organization_id": ORGANIZATION_ID}]
        self.memberships = [
            {
                "user_id": USER_ID,
                "organization_id": ORGANIZATION_ID,
                "status": "active",
                "organization_status": "active",
            }
        ]
        self.jobs = []

    def schema(self, schema_name):
        return SimpleNamespace(
            table=lambda table_name: FakeQuery(self, schema_name, table_name)
        )

    def table(self, table_name):
        return FakeQuery(self, None, table_name)


@pytest.fixture(autouse=True)
def fake_staging_db(monkeypatch):
    database = FakeStagingDatabase()
    from apps.scientific.app.domains.execution import model_execution

    class FakeCoreServiceClient:
        def has_active_organization_membership(self, user_id, organization_id):
            return any(
                membership["user_id"] == str(user_id)
                and membership["organization_id"] == str(organization_id)
                and membership["status"] == "active"
                and membership["organization_status"] == "active"
                for membership in database.memberships
            )

        def get_dataset_version_for_training(self, version_id, organization_id):
            version = next(
                (
                    row
                    for row in database.versions
                    if row["id"] == str(version_id)
                    and row["state"] == "PUBLISHED"
                ),
                None,
            )
            if version is None:
                return None
            dataset = next(
                (
                    row
                    for row in database.datasets
                    if row["id"] == version["dataset_id"]
                    and row["organization_id"] == str(organization_id)
                ),
                None,
            )
            return {**version, "dataset_id": dataset["id"]} if dataset else None

        def get_dataset_provenance(self, version_id, organization_id):
            version = self.get_dataset_version_for_training(
                version_id, organization_id
            )
            if version is None:
                return None
            return {
                "dataset_id": str(version["dataset_id"]),
                "version_id": str(version["id"]),
                "version_number": str(version.get("version_number", "1")),
                "manifest_checksum": "a" * 64,
                "origin": "real",
                "sources": [],
                "pilot_fixture": None,
            }

    monkeypatch.setattr(
        model_execution,
        "CoreServiceClient",
        lambda: FakeCoreServiceClient(),
    )
    from apps.api.app.domains.dataset import training_service_dataset
    from apps.api.app.gateway import executions_bridge as _eb

    _fake_lookup = lambda _client, vid, oid: _fake_get_version(database, vid, oid)
    monkeypatch.setattr(_eb, "get_dataset_version_for_training", _fake_lookup)
    monkeypatch.setattr(controller_internal, "get_dataset_version_for_training", _fake_lookup)
    monkeypatch.setattr(training_service_dataset, "get_dataset_version_for_training", _fake_lookup)
    monkeypatch.setattr(
        "apps.api.app.gateway.executions_bridge.supabase", database
    )
    monkeypatch.setattr(
        "apps.scientific.app.domains.execution.controller_execution.supabase",
        database,
    )
    monkeypatch.setattr(
        "apps.scientific.app.domains.execution.service_execution.supabase",
        database,
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        require_authenticated_user,
        fake_authenticated_user,
    )
    return database


def _fake_get_version(db, version_id, organization_id):
    version = next(
        (row for row in db.versions if str(row["id"]) == str(version_id)),
        None,
    )
    if version is None:
        return None
    dataset = next(
        (
            row
            for row in db.datasets
            if str(row["id"]) == str(version["dataset_id"])
            and str(row["organization_id"]) == str(organization_id)
        ),
        None,
    )
    if dataset is None:
        return None
    return {
        "id": version["id"],
        "dataset_id": version["dataset_id"],
        "state": version["state"],
        "status": version["state"],
    }


@pytest.mark.parametrize(
    "incoming_correlation_id",
    ["trace-training-123", None],
)
def test_web_training_bridge_dispatches_worker_and_persists_result(
    fake_staging_db,
    monkeypatch,
    caplog,
    incoming_correlation_id,
):
    caplog.set_level(logging.INFO)
    csv_data = b"clorofila_a\n10.0\n20.0\n30.0\n"
    checksum = hashlib.sha256(csv_data).hexdigest()
    fetch_file = MagicMock(return_value=(csv_data, checksum))
    monkeypatch.setattr(
        "apps.scientific.app.domains.execution.service_execution.fetch_training_file",
        fetch_file,
    )

    request_headers = dict(AUTH_HEADERS)
    if incoming_correlation_id:
        request_headers["X-Correlation-ID"] = incoming_correlation_id

    submit_response = client.post(
        "/api/v1/executions/jobs",
        json={
            "dataset_version_id": VERSION_ID,
            "job_type": "TRAINING",
            "config": {
                "target_variable": "chlorophyll_a",
                "required_index": "NDCI",
            },
        },
        headers=request_headers,
    )

    assert submit_response.status_code == 202
    correlation_id = submit_response.headers["x-correlation-id"]
    if incoming_correlation_id:
        assert correlation_id == incoming_correlation_id
    else:
        uuid.UUID(correlation_id)
    assert any(
        record.name == "apps.api.app.main"
        and getattr(record, "correlation_id", None) == correlation_id
        for record in caplog.records
    )
    assert any(
        record.name == "apps.scientific.app.domains.execution.service_execution"
        and getattr(record, "correlation_id", None) == correlation_id
        and "Ejecución científica iniciada" in record.getMessage()
        for record in caplog.records
    )

    accepted = submit_response.json()
    job_id = accepted["job_id"]
    assert accepted["status"] == "queued"
    assert accepted["status_url"] == f"/api/v1/executions/{job_id}"

    status_response = client.get(
        f"/api/v1/executions/{job_id}", headers=AUTH_HEADERS
    )
    assert status_response.status_code == 200
    status_data = status_response.json()
    assert status_data["job_id"] == job_id
    assert status_data["job_type"] == "training"
    assert status_data["status"] == "completed"
    assert status_data["config"]["dataset_id"] == DATASET_ID
    assert status_data["config"]["version_id"] == VERSION_ID
    result = status_data["result"]
    assert result["model"] == "baseline"
    assert result["baseline"]["strategy"] == "mean_clorofila_a"
    assert result["baseline"]["train_sample_count"] == 2
    assert result["baseline"]["validation_sample_count"] == 1
    assert result["prediction_value"] == 15.0
    assert result["predictions"] == [15.0]
    assert result["metrics"] == {"mae": 15.0, "rmse": 15.0}
    assert result["version"] == VERSION_ID
    assert result["dataset_version_id"] == VERSION_ID
    assert result["model_version_id"] is None
    assert result["status"] == "completed"
    assert isinstance(result["warnings"], list)
    assert len(result["warnings"]) >= 1
    assert status_data["completed_at"] is not None
    fetch_file.assert_called_once_with(
        VERSION_ID,
        uuid.UUID(ORGANIZATION_ID),
        uuid.UUID(USER_ID),
    )


@pytest.mark.parametrize(
    "incoming_correlation_id",
    ["trace-recoverable-failure-90", None],
)
def test_web_execution_failure_is_safe_correlated_and_recoverable(
    fake_staging_db,
    monkeypatch,
    caplog,
    incoming_correlation_id,
):
    from apps.scientific.app.domains.execution import service_execution

    caplog.set_level(logging.INFO)
    csv_data = b"clorofila_a\n10.0\n20.0\n30.0\n"
    checksum = hashlib.sha256(csv_data).hexdigest()
    monkeypatch.setattr(
        service_execution,
        "fetch_training_file",
        MagicMock(return_value=(csv_data, checksum)),
    )
    run_algorithm = service_execution.run_scientific_algorithm
    failing_exception = (
        "Traceback: RuntimeError at C:\\private\\worker.py; "
        "connection=postgresql://synthetic-user:synthetic-password@db.invalid/test"
    )
    call_count = 0

    async def fail_once_then_run(*args, **kwargs):
        nonlocal call_count
        if call_count == 0:
            call_count += 1
            raise RuntimeError(failing_exception)
        return await run_algorithm(*args, **kwargs)

    monkeypatch.setattr(
        service_execution,
        "run_scientific_algorithm",
        fail_once_then_run,
    )

    failed_request_headers = dict(AUTH_HEADERS)
    if incoming_correlation_id:
        failed_request_headers["X-Correlation-ID"] = incoming_correlation_id

    failed_submit = client.post(
        "/api/v1/executions/jobs",
        json={
            "job_type": "TRAINING",
            "dataset_version_id": VERSION_ID,
            "config": {},
        },
        headers=failed_request_headers,
    )

    assert failed_submit.status_code == 202
    failed_correlation_id = failed_submit.headers["x-correlation-id"]
    if incoming_correlation_id:
        assert failed_correlation_id == incoming_correlation_id
    else:
        uuid.UUID(failed_correlation_id)

    failed_job_id = failed_submit.json()["job_id"]
    failed_status_response = client.get(
        f"/api/v1/executions/{failed_job_id}",
        headers=AUTH_HEADERS,
    )
    assert failed_status_response.status_code == 200
    failed_status = failed_status_response.json()
    assert failed_status["status"] == "failed"
    assert failed_status["result"] is None
    assert failed_status["started_at"] is not None
    assert failed_status["completed_at"] is not None
    started_at = datetime.fromisoformat(failed_status["started_at"])
    completed_at = datetime.fromisoformat(failed_status["completed_at"])
    assert started_at <= completed_at

    safe_error = failed_status["error_message"]
    assert safe_error == ("Error interno durante la ejecución del trabajo científico.")
    for sensitive_detail in (
        "Traceback",
        "RuntimeError",
        "C:\\private\\worker.py",
        "postgresql://",
        "synthetic-password",
    ):
        assert sensitive_detail not in safe_error

    failure_logs = [
        record
        for record in caplog.records
        if record.name == "apps.scientific.app.domains.execution.service_execution"
        and getattr(record, "correlation_id", None) == failed_correlation_id
        and getattr(record, "job_id", None) == failed_job_id
    ]
    assert any(
        "Fallo interno procesando" in record.getMessage() for record in failure_logs
    )

    successful_request_headers = dict(AUTH_HEADERS)
    successful_request_headers["X-Correlation-ID"] = "trace-recovery-90"
    successful_submit = client.post(
        "/api/v1/executions/jobs",
        json={
            "job_type": "TRAINING",
            "dataset_version_id": VERSION_ID,
            "config": {},
        },
        headers=successful_request_headers,
    )
    assert successful_submit.status_code == 202
    successful_job_id = successful_submit.json()["job_id"]
    successful_status_response = client.get(
        f"/api/v1/executions/{successful_job_id}",
        headers=AUTH_HEADERS,
    )
    assert successful_status_response.status_code == 200
    successful_status = successful_status_response.json()
    assert successful_status["status"] == "completed"
    assert successful_status["result"] is not None
    assert successful_status["started_at"] is not None
    assert successful_status["completed_at"] is not None
    assert call_count == 1


def test_web_estimation_result_includes_its_training_and_dataset_origin(
    fake_staging_db,
):
    scene_id = "44444444-4444-4444-8444-444444444444"
    fake_staging_db.jobs.append(
        {
            "id": TRAINING_JOB_ID,
            "organization_id": ORGANIZATION_ID,
            "job_type": "training",
            "status": "completed",
            "config": {"dataset_id": DATASET_ID, "version_id": VERSION_ID},
            "result": {
                "model": "baseline",
                "model_version_id": MODEL_VERSION_ID,
            },
            "dataset_version_id": VERSION_ID,
            "model_version_id": MODEL_VERSION_ID,
        }
    )

    submit_response = client.post(
        "/api/v1/executions/jobs",
        json={
            "job_type": "ESTIMATION",
            "config": {
                "model_id": MODEL_VERSION_ID,
                "model_name": "Baseline clorofila",
                "scene_id": scene_id,
                "training_job_id": TRAINING_JOB_ID,
            },
        },
        headers=AUTH_HEADERS,
    )

    assert submit_response.status_code == 202
    job_id = submit_response.json()["job_id"]
    status_response = client.get(
        f"/api/v1/executions/{job_id}", headers=AUTH_HEADERS
    )

    assert status_response.status_code == 200
    result = status_response.json()["result"]
    assert result["model_id"] == MODEL_VERSION_ID
    assert result["model_name"] == "Baseline clorofila"
    assert result["model_version_id"] == MODEL_VERSION_ID
    assert result["training_job_id"] == TRAINING_JOB_ID
    assert result["dataset_id"] == DATASET_ID
    assert result["dataset_version_id"] == VERSION_ID


@pytest.mark.parametrize(
    "incoming_correlation_id",
    ["trace-scientific-job-789", None],
)
def test_gateway_scientific_worker_execution_keeps_correlation_id(
    fake_staging_db,
    monkeypatch,
    caplog,
    incoming_correlation_id,
):
    caplog.set_level(logging.INFO)
    monkeypatch.setitem(
        scientific_app.dependency_overrides,
        require_authenticated_user,
        fake_authenticated_user,
    )
    monkeypatch.setitem(
        scientific_app.dependency_overrides,
        require_internal_service,
        lambda: None,
    )
    monkeypatch.setattr(
        controller_gateway.settings,
        "scientific_service_url",
        "http://scientific",
    )
    async_client_type = httpx.AsyncClient
    monkeypatch.setattr(
        service_gateway.httpx,
        "AsyncClient",
        lambda: async_client_type(
            transport=httpx.ASGITransport(app=scientific_app),
            base_url="http://scientific",
        ),
    )

    request_headers = {
        **AUTH_HEADERS,
        "X-Internal-Token": "test-secret-token",
    }
    if incoming_correlation_id:
        request_headers["X-Correlation-ID"] = incoming_correlation_id

    response = client.post(
        "/api/v1/scientific/api/v1/executions/",
        json={
            "job_type": "estimation",
            "config": {
                "model_id": "88888888-8888-4888-8888-888888888888",
                "scene_id": "44444444-4444-4444-8444-444444444444",
            },
        },
        headers=request_headers,
    )

    assert response.status_code == 202
    correlation_id = response.headers["x-correlation-id"]
    if incoming_correlation_id:
        assert correlation_id == incoming_correlation_id
    else:
        uuid.UUID(correlation_id)

    assert any(
        record.name == "apps.api.app.main"
        and getattr(record, "correlation_id", None) == correlation_id
        for record in caplog.records
    )
    assert any(
        record.name == "apps.scientific.app.main"
        and getattr(record, "correlation_id", None) == correlation_id
        for record in caplog.records
    )
    assert any(
        record.name == "apps.scientific.app.domains.execution.service_execution"
        and getattr(record, "correlation_id", None) == correlation_id
        and "Ejecución científica iniciada" in record.getMessage()
        for record in caplog.records
    )
    assert fake_staging_db.jobs[0]["status"] == "completed"


def test_web_estimation_job_links_model_version_scene_and_requester(
    fake_staging_db,
):
    model_version_id = "88888888-8888-4888-8888-888888888888"
    scene_id = "44444444-4444-4444-8444-444444444444"
    response = client.post(
        "/api/v1/executions/jobs",
        json={
            "job_type": "ESTIMATION",
            "config": {"model_id": model_version_id, "scene_id": scene_id},
        },
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    assert fake_staging_db.jobs[0]["model_version_id"] == model_version_id
    assert fake_staging_db.jobs[0]["scene_id"] == scene_id
    assert fake_staging_db.jobs[0]["requested_by"] == USER_ID


@pytest.mark.parametrize(
    "config",
    [
        {
            "model_id": "not-a-uuid",
            "scene_id": "44444444-4444-4444-8444-444444444444",
        },
        {
            "model_id": "88888888-8888-4888-8888-888888888888",
            "scene_id": "not-a-uuid",
        },
    ],
)
def test_web_estimation_rejects_non_uuid_model_or_scene(config, fake_staging_db):
    response = client.post(
        "/api/v1/executions/jobs",
        json={"job_type": "ESTIMATION", "config": config},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422
    assert fake_staging_db.jobs == []


@pytest.mark.parametrize("model_name", [123, {}, "   "])
def test_web_estimation_rejects_invalid_model_name(model_name, fake_staging_db):
    response = client.post(
        "/api/v1/executions/jobs",
        json={
            "job_type": "ESTIMATION",
            "config": {
                "model_id": "88888888-8888-4888-8888-888888888888",
                "scene_id": "44444444-4444-4444-8444-444444444444",
                "model_name": model_name,
            },
        },
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422
    assert fake_staging_db.jobs == []


def test_web_training_bridge_rejects_unpublished_version(fake_staging_db):
    fake_staging_db.versions[0]["state"] = "DRAFT"

    response = client.post(
        "/api/v1/executions/jobs",
        json={
            "dataset_version_id": VERSION_ID,
            "job_type": "TRAINING",
            "config": {},
        },
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 409
    assert fake_staging_db.jobs == []


def test_internal_dataset_version_is_isolated_bidirectionally(
    fake_staging_db, monkeypatch
):
    monkeypatch.setattr(controller_internal, "supabase", fake_staging_db)
    fake_staging_db.datasets.append(
        {"id": OTHER_DATASET_ID, "organization_id": OTHER_ORGANIZATION_ID}
    )
    fake_staging_db.versions.append(
        {
            "id": OTHER_VERSION_ID,
            "dataset_id": OTHER_DATASET_ID,
            "state": "PUBLISHED",
            "status": "published",
        }
    )
    app.dependency_overrides[api_require_internal_service] = lambda: None
    try:
        own_a = client.get(
            f"/internal/v1/datasets/versions/{VERSION_ID}",
            params={"organization_id": ORGANIZATION_ID},
        )
        assert own_a.status_code == 200
        assert own_a.json()["id"] == VERSION_ID

        cross_a = client.get(
            f"/internal/v1/datasets/versions/{OTHER_VERSION_ID}",
            params={"organization_id": ORGANIZATION_ID},
        )
        assert cross_a.status_code == 404
        assert OTHER_VERSION_ID not in cross_a.text
        assert cross_a.headers["x-correlation-id"]

        own_b = client.get(
            f"/internal/v1/datasets/versions/{OTHER_VERSION_ID}",
            params={"organization_id": OTHER_ORGANIZATION_ID},
        )
        assert own_b.status_code == 200
        assert own_b.json()["id"] == OTHER_VERSION_ID

        cross_b = client.get(
            f"/internal/v1/datasets/versions/{VERSION_ID}",
            params={"organization_id": OTHER_ORGANIZATION_ID},
        )
        assert cross_b.status_code == 404
        assert VERSION_ID not in cross_b.text
        assert cross_b.headers["x-correlation-id"]
    finally:
        app.dependency_overrides.pop(api_require_internal_service, None)


def test_cors_allows_organization_header_for_web_training():
    preflight = client.options(
        "/api/v1/executions/jobs",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type,x-organization-id",
        },
    )

    assert preflight.status_code == 200
    allowed_headers = preflight.headers.get(
        "access-control-allow-headers", ""
    ).lower()
    assert "x-organization-id" in allowed_headers

PROVENANCE_PATH = f"/internal/v1/datasets/versions/{VERSION_ID}/provenance"
PROVENANCE_PARAMS = {"organization_id": ORGANIZATION_ID}
INTERNAL_HEADERS = {"X-Internal-Token": "test-secret-token"}
OTHER_ORGANIZATION_ID = "99999999-9999-4999-8999-999999999999"


def _provenance_manifest(sources, pilot_fixture=None):
    from apps.api.app.domains.dataset.schemas_dataset import DatasetManifest

    return DatasetManifest(
        dataset_id=DATASET_ID,
        version_id=VERSION_ID,
        version_number="1",
        records=[],
        sources=sources,
        observations=[],
        rules=[],
        manifest_checksum="c" * 64,
        pilot_fixture=pilot_fixture,
    )


def _synthetic_source():
    from apps.api.app.domains.dataset.schemas_dataset import ManifestItem

    return ManifestItem(
        id="src-pilot",
        source_name="piloto-sintetico",
        checksum="a" * 64,
        is_synthetic=True,
    )


@pytest.fixture
def use_provenance_manifest(monkeypatch, fake_staging_db):
    from pydantic import SecretStr

    from apps.api.app.core.config import settings
    from apps.api.app.domains.dataset import (
        drafts_service_dataset,
        training_service_dataset,
    )
    from apps.api.app.domains.internal import controller_internal

    monkeypatch.setattr(
        settings, "internal_service_token", SecretStr("test-secret-token")
    )
    monkeypatch.setattr(controller_internal, "supabase", fake_staging_db)

    def _use(manifest):
        monkeypatch.setattr(
            drafts_service_dataset,
            "build_version_manifest",
            lambda _dataset_id, _version_id, **_kwargs: manifest,
        )
        monkeypatch.setattr(
            training_service_dataset,
            "get_dataset_version_for_training",
            lambda _client, vid, oid: _fake_get_version(fake_staging_db, vid, oid),
        )

    return _use


@pytest.mark.parametrize(
    ("flags", "expected"),
    [
        ([True], "synthetic"),
        ([False], "real"),
        ([True, False], "mixed"),
        ([], "unknown"),
    ],
)
def test_classify_dataset_origin_uses_manifest_flags(flags, expected):
    from apps.api.app.domains.dataset.schemas_dataset import ManifestItem
    from apps.api.app.domains.dataset.training_service_dataset import (
        classify_dataset_origin,
    )

    sources = [
        ManifestItem(id=f"src-{index}", checksum="a" * 64, is_synthetic=flag)
        for index, flag in enumerate(flags)
    ]

    assert classify_dataset_origin(sources) == expected


@pytest.mark.parametrize(
    ("source_flags", "dataset_is_synthetic", "input_is_synthetic", "expected"),
    [
        ([], True, True, "synthetic"),
        ([False], True, True, "mixed"),
        ([False], False, True, "mixed"),
    ],
)
def test_classify_dataset_origin_considers_pilot_fixture(
    source_flags, dataset_is_synthetic, input_is_synthetic, expected
):
    from apps.api.app.domains.dataset.schemas_dataset import (
        ManifestItem,
        PilotFixtureInput,
        PilotFixtureMetadata,
    )
    from apps.api.app.domains.dataset.training_service_dataset import (
        classify_dataset_origin,
    )

    sources = [
        ManifestItem(id=f"src-{index}", checksum="a" * 64, is_synthetic=flag)
        for index, flag in enumerate(source_flags)
    ]
    fixture = PilotFixtureMetadata(
        dataset_version="piloto-v1",
        dataset_is_synthetic=dataset_is_synthetic,
        scene_identifier="escena-piloto-01",
        scene_is_synthetic=dataset_is_synthetic,
        random_seed=42,
        inputs=[PilotFixtureInput(name="clorofila_a", is_synthetic=input_is_synthetic)],
    )
    assert classify_dataset_origin(sources, fixture) == expected


def test_internal_provenance_reports_synthetic_origin_and_pilot_fixture(
    use_provenance_manifest,
):
    from apps.api.app.domains.dataset.schemas_dataset import (
        PilotFixtureInput,
        PilotFixtureMetadata,
    )

    fixture = PilotFixtureMetadata(
        dataset_version="piloto-v1",
        dataset_is_synthetic=True,
        scene_identifier="escena-sintetica-01",
        scene_is_synthetic=True,
        random_seed=42,
        inputs=[PilotFixtureInput(name="clorofila_a", is_synthetic=True)],
    )
    use_provenance_manifest(_provenance_manifest([_synthetic_source()], fixture))

    response = client.get(
        PROVENANCE_PATH, params=PROVENANCE_PARAMS, headers=INTERNAL_HEADERS
    )

    assert response.status_code == 200
    body = response.json()
    assert body["origin"] == "synthetic"
    assert body["dataset_id"] == DATASET_ID
    assert body["version_id"] == VERSION_ID
    assert body["manifest_checksum"] == "c" * 64
    assert body["sources"][0]["is_synthetic"] is True
    assert body["pilot_fixture"]["dataset_version"] == "piloto-v1"
    assert body["pilot_fixture"]["random_seed"] == 42


def test_internal_provenance_requires_internal_token(use_provenance_manifest):
    use_provenance_manifest(_provenance_manifest([_synthetic_source()]))

    missing = client.get(PROVENANCE_PATH, params=PROVENANCE_PARAMS)
    wrong = client.get(
        PROVENANCE_PATH,
        params=PROVENANCE_PARAMS,
        headers={"X-Internal-Token": "otro-token"},
    )

    assert missing.status_code == 401
    assert wrong.status_code == 401


def test_internal_provenance_hides_other_organization(use_provenance_manifest):
    use_provenance_manifest(_provenance_manifest([_synthetic_source()]))

    response = client.get(
        PROVENANCE_PATH,
        params={"organization_id": OTHER_ORGANIZATION_ID},
        headers=INTERNAL_HEADERS,
    )

    assert response.status_code == 404
    assert "synthetic" not in response.text


def test_internal_provenance_requires_published_version(
    use_provenance_manifest, fake_staging_db
):
    fake_staging_db.versions[0]["state"] = "DRAFT"
    use_provenance_manifest(_provenance_manifest([_synthetic_source()]))

    response = client.get(
        PROVENANCE_PATH, params=PROVENANCE_PARAMS, headers=INTERNAL_HEADERS
    )

    assert response.status_code == 404
