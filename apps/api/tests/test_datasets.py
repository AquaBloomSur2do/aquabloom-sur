import hashlib
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.domains.dataset.controller_dataset import router as datasets_router
from apps.api.app.domains.dataset.review_service_dataset import (
    ReviewError,
    validate_state_transition,
)
from apps.api.app.domains.dataset.schemas_dataset import (
    DatasetVersionStateUpdate,
    PilotFixtureMetadata,
    VersionState,
)
from apps.api.app.domains.library.controller_library import router as library_router

app = FastAPI()
app.include_router(datasets_router)
app.include_router(library_router)
client = TestClient(app)


# ==========================================
# Pruebas S2-134: Ciclo de vida y estados
# ==========================================


def test_schema_accepts_all_five_states():
    for state in ["DRAFT", "IN_REVIEW", "APPROVED", "PUBLISHED", "ARCHIVED"]:
        model = DatasetVersionStateUpdate(state=VersionState(state))
        assert model.state.value == state


def test_schema_rejects_invalid_state():
    with pytest.raises(ValidationError):
        DatasetVersionStateUpdate(state="INVALID_STATE")


def test_pilot_fixture_metadata_rejects_non_boolean_provenance():
    with pytest.raises(ValidationError):
        PilotFixtureMetadata(
            dataset_version="pilot-fixture-v1",
            dataset_is_synthetic=True,
            scene_identifier="SYNTHETIC_SENTINEL2_L2A_PILOT_20250115",
            scene_is_synthetic="true",
            random_seed=20250115,
            inputs=[{"name": "B04", "is_synthetic": True}],
        )


def test_valid_version_state_transitions():
    validate_state_transition(VersionState.DRAFT, VersionState.IN_REVIEW)
    validate_state_transition(VersionState.IN_REVIEW, VersionState.APPROVED)
    validate_state_transition(VersionState.APPROVED, VersionState.PUBLISHED)
    validate_state_transition(VersionState.DRAFT, VersionState.ARCHIVED)


def test_invalid_version_state_transitions_raise_400():
    with pytest.raises(ReviewError) as exc_info:
        validate_state_transition(VersionState.DRAFT, VersionState.PUBLISHED)
    assert exc_info.value.status_code == 400

    with pytest.raises(ReviewError) as exc_info:
        validate_state_transition(VersionState.PUBLISHED, VersionState.DRAFT)
    assert exc_info.value.status_code == 400

    with pytest.raises(ReviewError) as exc_info:
        validate_state_transition(VersionState.ARCHIVED, VersionState.DRAFT)
    assert exc_info.value.status_code == 400


# ==========================================
# Pruebas S2-105 / S2-134 / S2-136: Endpoints y Supabase Mock
# ==========================================

class FakeQuery:
    def __init__(self, database, schema_name, table_name):
        self.database = database
        self.schema_name = schema_name
        self.table_name = table_name
        self.filters = {}
        self.in_filters = {}
        self.inserted = None
        self.updated = None
        self._limit = None
        self._range = None
        self.is_count = False

    def select(self, *_args, **kwargs):
        if kwargs.get("count") == "exact":
            self.is_count = True
        return self

    def eq(self, field, value):
        self.filters[field] = str(value)
        return self

    def in_(self, field, values):
        self.in_filters[field] = [str(v) for v in values]
        return self

    def range(self, start, end):
        self._range = (start, end)
        return self

    def limit(self, count):
        self._limit = count
        return self

    def order(self, *_args, **_kwargs):
        return self

    def insert(self, row):
        self.inserted = row
        return self

    def update(self, payload):
        self.updated = payload
        return self

    def execute(self):
        if self.inserted is not None and self.database.database_error is not None:
            raise self.database.database_error

        if self.schema_name == "library":
            rows = self.database.library_rows.get(self.table_name, [])
            if self.updated is not None:
                updated_rows = []
                for row in rows:
                    match = all(str(row.get(f)) == v for f, v in self.filters.items())
                    if match:
                        row.update(self.updated)
                        updated_rows.append(row.copy())
                return SimpleNamespace(data=updated_rows)

            for field, value in self.filters.items():
                rows = [row for row in rows if str(row.get(field)) == value]
            if self._limit is not None:
                rows = rows[: self._limit]
            return SimpleNamespace(data=rows)

        if self.schema_name != "dataset":
            external_rows = self.database.external_rows.get(
                (self.schema_name, self.table_name)
            )
            if external_rows is not None:
                rows = external_rows
                for field, value in self.filters.items():
                    rows = [row for row in rows if str(row.get(field)) == value]
                if self._limit is not None:
                    rows = rows[: self._limit]
                return SimpleNamespace(data=rows)

            if self.table_name == "audit_events" and self.inserted is not None:
                if self.database.audit_error is not None:
                    raise self.database.audit_error
                event = {
                    **self.inserted,
                    "event_date": "2026-10-27T00:00:00+00:00",
                }
                self.database.audit_events.append(event)
                return SimpleNamespace(data=[event])

            rows = self.database.organization_memberships
            if self.filters.get("organization_id"):
                rows = [
                    row for row in rows
                    if str(row["organization_id"]) == self.filters["organization_id"]
                ]
            if self.filters.get("user_id"):
                rows = [
                    row for row in rows if str(row["user_id"]) == self.filters["user_id"]
                ]
            if self.filters.get("status"):
                rows = [row for row in rows if str(row["status"]) == self.filters["status"]]
            if self._range is not None:
                start, end = self._range
                rows = rows[start:end + 1]
            return SimpleNamespace(data=rows)

        rows = self.database.dataset_rows.get(self.table_name, [])
        if self.inserted is not None:
            if isinstance(self.inserted, list):
                new_rows = []
                for item in self.inserted:
                    new_row = {
                        **item,
                        "id": str(uuid4()),
                        "added_at": "2026-10-27T00:00:00+00:00"
                    }
                    self.database.dataset_rows.setdefault(self.table_name, []).append(new_row)
                    new_rows.append(new_row)
                return SimpleNamespace(data=new_rows)
            else:
                row = {
                    **self.inserted,
                    "id": "decision-new",
                    "decided_at": "2026-10-27T00:00:00+00:00",
                }
                self.database.dataset_rows.setdefault(self.table_name, []).append(row)
                return SimpleNamespace(data=[row])

        if self.updated is not None:
            updated_rows = []
            for row in rows:
                match = all(str(row.get(f)) == v for f, v in self.filters.items())
                if match:
                    row.update(self.updated)
                    updated_rows.append(row.copy())
            return SimpleNamespace(data=updated_rows)

        for field, value in self.filters.items():
            rows = [row for row in rows if str(row.get(field)) == value]
        for field, values in self.in_filters.items():
            rows = [row for row in rows if str(row.get(field)) in values]

        if self._limit is not None:
            rows = rows[:self._limit]

        if self._range is not None and self.table_name in ["datasets", "versions", "memberships", "decisions"]:
            start, end = self._range
            rows = rows[start:end + 1]

        count = len(rows) if self.is_count else None
        return SimpleNamespace(data=rows, count=count)


class FakeSchema:
    def __init__(self, database, schema_name):
        self.database = database
        self.schema_name = schema_name

    def table(self, table_name):
        if self.schema_name == "dataset" and self.database.track_dataset_accesses:
            self.database.dataset_table_accesses.append(table_name)
        return FakeQuery(self.database, self.schema_name, table_name)


class FakeSupabase:
    def __init__(self, user_id, organization_role):
        self.dataset_id = str(uuid4())
        self.dataset_id_2 = str(uuid4())
        self.organization_id = str(uuid4())
        self.version_id = str(uuid4())
        self.membership_id = str(uuid4())
        self.user_id = str(user_id)
        self.database_error = None
        self.audit_error = None
        self.audit_events = []
        self.dataset_table_accesses = []
        self.track_dataset_accesses = False
        self.external_rows = {}
        self.library_version_id = str(uuid4())
        self.library_resource_id = str(uuid4())
        self.library_rows = {
            "resources": [
                {
                    "id": self.library_resource_id,
                    "owner_organization_id": self.organization_id,
                }
            ],
            "resource_versions": [
                {
                    "id": self.library_version_id,
                    "resource_id": self.library_resource_id,
                    "version": "1.0.0",
                    "status": "approved",
                    "author": {"status": "known", "name": "Equipo científico"},
                    "license": {"spdx_id": "CC-BY-4.0", "url": None},
                    "source": {"name": "Repositorio científico", "url": None},
                    "created_at": "2026-10-28T00:00:00+00:00",
                    "published_by": None,
                    "published_at": None,
                }
            ]
        }
        self.organization_memberships = [
            {
                "user_id": self.user_id,
                "organization_id": self.organization_id,
                "role": organization_role,
                "status": "active",
            }
        ]
        self.dataset_rows = {
            "datasets": [
                {
                    "id": self.dataset_id,
                    "organization_id": self.organization_id,
                    "name": "Dataset piloto 1",
                    "description": None,
                    "created_at": "2026-10-27T00:00:00+00:00",
                },
                {
                    "id": self.dataset_id_2,
                    "organization_id": self.organization_id,
                    "name": "Dataset piloto 2",
                    "description": None,
                    "created_at": "2026-10-28T00:00:00+00:00",
                }
            ],
            "versions": [
                {
                    "id": self.version_id,
                    "dataset_id": self.dataset_id,
                    "version_number": 1,
                    "state": "DRAFT",
                    "status": "DRAFT",
                    "created_at": "2026-10-27T00:00:00+00:00",
                    "published_at": None,
                }
            ],
            "memberships": [
                {
                    "id": self.membership_id,
                    "version_id": self.version_id,
                    "scene_provider": "sentinel",
                    "scene_external_id": "scene-pilot",
                    "added_at": "2026-10-27T00:00:00+00:00",
                }
            ],
            "decisions": [],
        }

    def table(self, table_name):
        return FakeQuery(self, "public", table_name)

    def schema(self, name):
        return FakeSchema(self, name)

    def rpc(self, function_name, params):
        assert function_name == "publish_library_version"
        version = next(
            row
            for row in self.library_rows["resource_versions"]
            if row["id"] == params["p_version_id"]
        )
        assert version["status"] == "approved"
        version.update(
            status="published",
            published_by=params["p_published_by"],
            published_at="2026-10-29T00:00:00+00:00",
        )
        return SimpleNamespace(execute=lambda: SimpleNamespace(data=version))


def setup_request(monkeypatch, role):
    user_id = uuid4()
    database = FakeSupabase(user_id, role)
    monkeypatch.setattr("apps.api.app.domains.dataset.controller_dataset.supabase", database)
    monkeypatch.setattr("apps.api.app.domains.library.controller_library.supabase", database)
    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": str(user_id)}
    return database


# Revisión, decisiones, candidatos, estados y publicación ya leen PostgreSQL
# (AQU-490): se prueban sin mocks en `test_datasets_review_pg.py`.


# --- Pruebas S2-137: Descarga Estricta de Archivo de Entrenamiento ---

def test_training_file_generation_and_strict_download(monkeypatch):
    database = setup_request(monkeypatch, "investigador")

    csv_content = b"temperatura,clorofila_a,turbidez,ph\r\n15.5,2.1,0.5,7.2\r\n"
    real_sha256 = hashlib.sha256(csv_content).hexdigest()

    database.dataset_rows["versions"][0]["state"] = "PUBLISHED"
    database.dataset_rows["training_manifests"] = [{
        "id": "55555555-5555-5555-5555-555555555555",
        "version_id": database.version_id,
        "storage_path": f"versions/{database.version_id}/training.csv",
        "checksum": real_sha256,
        "variables": ["temperatura", "clorofila_a", "turbidez", "ph"]
    }]

    class FakeBucket:
        def download(self, path):
            return csv_content

    class FakeStorage:
        def from_(self, name):
            return FakeBucket()

    database.storage = FakeStorage()

    try:
        res_meta = client.get(f"/api/v1/datasets/versions/{database.version_id}/training-file")
        assert res_meta.status_code == 200
        data = res_meta.json()
        assert data["checksum"] == real_sha256
        assert data["manifest_id"] == "55555555-5555-5555-5555-555555555555"
        assert data["download_url"].endswith("/download")
        assert data["variables"] == [
            "temperatura",
            "clorofila_a",
            "turbidez",
            "ph",
        ]

        res_download = client.get(data["download_url"])
        assert res_download.status_code == 200
        assert res_download.content == csv_content
        assert hashlib.sha256(res_download.content).hexdigest() == real_sha256
        assert res_download.headers["Content-Disposition"] == f'attachment; filename="training_{database.version_id}.csv"'
    finally:
        app.dependency_overrides.clear()


def test_get_training_file_denied_if_not_published(monkeypatch):
    database = setup_request(monkeypatch, "investigador")
    database.dataset_rows["versions"][0]["state"] = "DRAFT"
    try:
        res = client.get(f"/api/v1/datasets/versions/{database.version_id}/training-file")
        res_down = client.get(f"/api/v1/datasets/versions/{database.version_id}/training-file/download")
    finally:
        app.dependency_overrides.clear()

    assert res.status_code == 403
    assert res_down.status_code == 403


def test_get_training_file_denied_wrong_org(monkeypatch):
    database = setup_request(monkeypatch, "admin")
    database.dataset_rows["versions"][0]["state"] = "PUBLISHED"
    database.dataset_rows["training_manifests"] = [
        {
            "id": str(uuid4()),
            "version_id": database.version_id,
            "storage_path": f"versions/{database.version_id}/training.csv",
            "checksum": "a" * 64,
            "variables": ["temperatura", "clorofila_a", "turbidez", "ph"],
        }
    ]
    downloaded_paths = []

    class FakeBucket:
        def download(self, path):
            downloaded_paths.append(path)
            return b"resultado del piloto"

    class FakeStorage:
        def from_(self, _bucket_name):
            return FakeBucket()

    database.storage = FakeStorage()
    database.organization_memberships[0]["organization_id"] = str(uuid4())
    try:
        res = client.get(f"/api/v1/datasets/versions/{database.version_id}/training-file")
        res_down = client.get(
            f"/api/v1/datasets/versions/{database.version_id}/training-file/download"
        )
    finally:
        app.dependency_overrides.clear()

    assert res.status_code == 403
    assert res_down.status_code == 403
    assert downloaded_paths == []


def test_get_training_file_denied_for_unapproved_role(monkeypatch):
    database = setup_request(monkeypatch, "member")
    database.dataset_rows["versions"][0]["state"] = "PUBLISHED"
    try:
        response = client.get(
            f"/api/v1/datasets/versions/{database.version_id}/training-file"
        )
        download_response = client.get(
            f"/api/v1/datasets/versions/{database.version_id}/training-file/download"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 403
    assert download_response.status_code == 403


def test_training_file_download_rejects_checksum_mismatch(monkeypatch):
    database = setup_request(monkeypatch, "investigador")
    database.dataset_rows["versions"][0]["state"] = "PUBLISHED"
    database.dataset_rows["training_manifests"] = [
        {
            "id": "55555555-5555-5555-5555-555555555555",
            "version_id": database.version_id,
            "storage_path": f"versions/{database.version_id}/training.csv",
            "checksum": "0" * 64,
            "variables": ["temperatura", "clorofila_a", "turbidez", "ph"],
        }
    ]

    class FakeBucket:
        def download(self, path):
            return b"temperatura,clorofila_a,turbidez,ph\r\n"

    class FakeStorage:
        def from_(self, name):
            return FakeBucket()

    database.storage = FakeStorage()
    try:
        response = client.get(
            f"/api/v1/datasets/versions/{database.version_id}/training-file/download"
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 502


# --- Pruebas S2-143: Manifiesto y Cheksums (Añadidas) ---

def test_publishing_test_resource_preserves_official_dataset(monkeypatch):
    # El manifiesto (`GET .../manifest`) ya lee PostgreSQL: se cubre en
    # `test_datasets_drafts_pg.py`. Aquí queda la parte que sigue en Supabase.
    database = setup_request(monkeypatch, "supervisor")
    official_version = database.dataset_rows["versions"][0]
    official_version.update(
        {
            "state": "PUBLISHED",
            "status": "published",
            "published_at": "2026-10-27T00:00:00+00:00",
        }
    )
    official_decisions = [{"id": str(uuid4()), "version_id": database.version_id}]
    database.dataset_rows["decisions"] = deepcopy(official_decisions)
    training_file = b"temperatura,clorofila_a,turbidez,ph\r\n12,4,2,7\r\n"
    database.dataset_rows["training_manifests"] = [
        {
            "id": str(uuid4()),
            "version_id": database.version_id,
            "storage_path": f"versions/{database.version_id}/training.csv",
            "checksum": hashlib.sha256(training_file).hexdigest(),
            "variables": ["temperatura", "clorofila_a", "turbidez", "ph"],
        }
    ]

    class FakeBucket:
        def download(self, path):
            assert path == database.dataset_rows["training_manifests"][0]["storage_path"]
            return training_file

    class FakeStorage:
        def from_(self, _bucket_name):
            return FakeBucket()

    database.storage = FakeStorage()

    training_file_path = (
        f"/api/v1/datasets/versions/{database.version_id}/training-file"
    )
    dataset_tables = (
        "datasets",
        "versions",
        "memberships",
        "decisions",
        "training_manifests",
    )
    dataset_tables_before = {
        table: deepcopy(database.dataset_rows.get(table, []))
        for table in dataset_tables
    }
    library_version_before = deepcopy(database.library_rows["resource_versions"][0])
    try:
        training_before_response = client.get(training_file_path)
        training_download_before_response = client.get(
            f"{training_file_path}/download"
        )
        database.track_dataset_accesses = True
        database.organization_memberships[0]["role"] = "org_admin"
        publish_library_response = client.post(
            f"/api/v1/library/versions/{database.library_version_id}/publish",
            headers={"X-Organization-ID": database.organization_id},
        )
        database.organization_memberships[0]["role"] = "supervisor"
        database.track_dataset_accesses = False
        training_after_response = client.get(training_file_path)
        training_download_after_response = client.get(
            f"{training_file_path}/download"
        )
    finally:
        app.dependency_overrides.clear()

    assert training_before_response.status_code == 200
    assert training_download_before_response.status_code == 200
    assert publish_library_response.status_code == 200
    assert publish_library_response.json()["status"] == "published"
    assert training_after_response.status_code == 200
    assert training_download_after_response.status_code == 200
    assert database.dataset_table_accesses == []

    training_before = training_before_response.json()
    training_after = training_after_response.json()
    assert database.library_rows["resource_versions"][0]["status"] == "published"
    assert library_version_before["status"] == "approved"
    assert training_before["checksum"] == dataset_tables_before[
        "training_manifests"
    ][0]["checksum"]
    assert hashlib.sha256(training_download_before_response.content).hexdigest() == (
        training_before["checksum"]
    )
    assert training_download_before_response.content == training_file
    assert training_after == training_before
    assert (
        training_download_after_response.content
        == training_download_before_response.content
    )
    assert {
        table: database.dataset_rows.get(table, []) for table in dataset_tables
    } == dataset_tables_before
