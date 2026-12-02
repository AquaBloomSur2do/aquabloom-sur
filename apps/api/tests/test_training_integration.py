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

from contextlib import nullcontext

from pydantic import SecretStr

from apps.api.app.core.auth import get_current_user
from apps.api.app.core.config import settings as api_settings
from apps.api.app.core.dependencies import (
    require_internal_service as api_require_internal_service,
)
from apps.api.app.domains.executions import model_executions, service_executions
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
    "X-Internal-Token": "test-secret-token",
}


def fake_authenticated_user(
    authorization: str | None = Header(default=None),
) -> dict:
    if authorization != "Bearer test-user-token":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario no autenticado",
        )
    return {
        "id": USER_ID,
        "sub": USER_ID,
        "role": "investigador",
        "status": "active",
    }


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
                str(row.get(column)) == value for column, value in self.filters.items()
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
                    if row["id"] == str(version_id) and row["state"] == "PUBLISHED"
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
            version = self.get_dataset_version_for_training(version_id, organization_id)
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

    monkeypatch.setattr(
        api_settings,
        "internal_service_token",
        SecretStr("test-secret-token"),
    )
    _fake_lookup = lambda _client, vid, oid: _fake_get_version(database, vid, oid)
    monkeypatch.setattr(
        controller_internal, "get_dataset_version_for_training", _fake_lookup
    )
    monkeypatch.setattr(
        training_service_dataset, "get_dataset_version_for_training", _fake_lookup
    )
    monkeypatch.setattr(
        service_executions,
        "get_db_connection",
        lambda: nullcontext(MagicMock()),
    )
    monkeypatch.setattr(
        model_executions,
        "has_active_organization_membership",
        lambda _conn, *, user_id, organization_id: any(
            m["user_id"] == str(user_id)
            and m["organization_id"] == str(organization_id)
            and m["status"] == "active"
            and m["organization_status"] == "active"
            for m in database.memberships
        ),
    )
    monkeypatch.setattr(
        model_executions,
        "get_dataset_version_in_organization",
        lambda _conn, *, version_id, organization_id: next(
            (
                {
                    "id": v["id"],
                    "dataset_id": v["dataset_id"],
                    "status": v["status"],
                    "current_state": v["state"],
                    "organization_id": str(organization_id),
                }
                for v in database.versions
                if str(v["id"]) == str(version_id)
                and any(
                    str(d["id"]) == str(v["dataset_id"])
                    and str(d["organization_id"]) == str(organization_id)
                    for d in database.datasets
                )
            ),
            None,
        ),
    )
    monkeypatch.setattr(
        model_executions,
        "lock_execution_idempotency_scope",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        model_executions,
        "find_job_by_idempotency_key",
        lambda _conn, *, organization_id, idempotency_key: next(
            (
                row
                for row in database.jobs
                if str(row.get("organization_id")) == str(organization_id)
                and row.get("idempotency_key") == idempotency_key
            ),
            None,
        ),
    )
    monkeypatch.setattr(
        model_executions,
        "find_job_by_id_in_organization",
        lambda _conn, *, job_id, organization_id: next(
            (
                row
                for row in database.jobs
                if str(row.get("id")) == str(job_id)
                and str(row.get("organization_id")) == str(organization_id)
            ),
            None,
        ),
    )

    def _fake_insert_job(
        _conn,
        *,
        job_id,
        job_type,
        dataset_version_id,
        model_version_id,
        requested_by,
        organization_id,
        config,
        idempotency_key,
    ):
        now = datetime.now(UTC)
        row = {
            "id": str(job_id),
            "job_type": job_type,
            "status": "queued",
            "dataset_version_id": str(dataset_version_id)
            if dataset_version_id
            else None,
            "model_version_id": str(model_version_id) if model_version_id else None,
            "requested_by": str(requested_by),
            "organization_id": str(organization_id),
            "config": config,
            "idempotency_key": idempotency_key,
            "result": None,
            "result_metadata": {},
            "error_message": None,
            "created_at": now,
            "started_at": None,
            "completed_at": None,
            "updated_at": now,
        }
        database.jobs.append(row)
        return row

    monkeypatch.setattr(model_executions, "insert_scientific_job", _fake_insert_job)
    monkeypatch.setattr(
        model_executions,
        "insert_execution_audit_event",
        lambda *_args, **_kwargs: None,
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
        get_current_user,
        fake_authenticated_user,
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
def test_gateway_training_enqueue_keeps_correlation_id_and_persists_job(
    fake_staging_db,
    caplog,
    incoming_correlation_id,
):
    caplog.set_level(logging.INFO)
    request_headers = dict(AUTH_HEADERS)
    if incoming_correlation_id:
        request_headers["X-Correlation-ID"] = incoming_correlation_id

    submit_response = client.post(
        "/api/v1/executions/",
        json={
            "job_type": "training",
            "config": {
                "dataset_id": DATASET_ID,
                "version_id": VERSION_ID,
                "epochs": 50,
                "learning_rate": 0.001,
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

    accepted = submit_response.json()
    job_id = accepted["job_id"]
    assert accepted["status"] == "queued"
    assert accepted["status_url"] == f"/api/v1/executions/{job_id}"

    status_response = client.get(f"/api/v1/executions/{job_id}", headers=AUTH_HEADERS)
    assert status_response.status_code == 200
    status_data = status_response.json()
    assert status_data["job_id"] == job_id
    assert status_data["job_type"] == "training"
    assert status_data["status"] == "queued"
    assert status_data["dataset_version_id"] == VERSION_ID
    assert status_data["config"]["dataset_id"] == DATASET_ID
    assert status_data["config"]["version_id"] == VERSION_ID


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


def test_gateway_estimation_job_links_model_version_scene_and_requester(
    fake_staging_db,
):
    model_version_id = "88888888-8888-4888-8888-888888888888"
    scene_id = "44444444-4444-4444-8444-444444444444"
    response = client.post(
        "/api/v1/executions/",
        json={
            "job_type": "estimation",
            "config": {"model_id": model_version_id, "scene_id": scene_id},
        },
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 202
    assert response.json()["status"] == "queued"
    assert fake_staging_db.jobs[0]["model_version_id"] == model_version_id
    assert fake_staging_db.jobs[0]["config"]["scene_id"] == scene_id
    assert fake_staging_db.jobs[0]["requested_by"] == USER_ID


@pytest.mark.parametrize("model_name", [123, {}, "   "])
def test_gateway_estimation_rejects_invalid_model_name(model_name, fake_staging_db):
    response = client.post(
        "/api/v1/executions/",
        json={
            "job_type": "estimation",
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


def test_gateway_training_rejects_unpublished_version(fake_staging_db):
    fake_staging_db.versions[0]["state"] = "DRAFT"

    response = client.post(
        "/api/v1/executions/",
        json={
            "job_type": "training",
            "config": {
                "dataset_id": DATASET_ID,
                "version_id": VERSION_ID,
            },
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
        "/api/v1/executions/",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type,x-organization-id",
        },
    )

    assert preflight.status_code == 200
    allowed_headers = preflight.headers.get("access-control-allow-headers", "").lower()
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
