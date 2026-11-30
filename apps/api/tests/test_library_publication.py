import logging
from datetime import datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.domains.library import controller_library

app = FastAPI()
app.include_router(controller_library.router)
client = TestClient(app)


class FakeQuery:
    def __init__(self, database, schema_name, table_name):
        self.database = database
        self.schema_name = schema_name
        self.table_name = table_name
        self.filters = {}
        self.columns = None
        self.inserted = None
        self.updated = None
        self.limit_value = None

    def select(self, columns):
        self.columns = columns
        return self

    def eq(self, field, value):
        self.filters[field] = str(value)
        return self

    def limit(self, value):
        self.limit_value = value
        return self

    def update(self, payload):
        self.updated = payload
        return self

    def insert(self, payload):
        self.inserted = payload
        return self

    def execute(self):
        if self.inserted is not None:
            if self.database.fail_audit_insert:
                raise RuntimeError("synthetic audit insert failure")
            self.database.audit_events.append(self.inserted.copy())
            return SimpleNamespace(data=[self.inserted.copy()])

        rows = self.database.rows(self.schema_name, self.table_name)
        matching = [
            row
            for row in rows
            if all(
                str(row.get(field)) == value for field, value in self.filters.items()
            )
        ]
        if self.limit_value is not None:
            matching = matching[: self.limit_value]

        if self.updated is not None:
            self.database.update_attempts += 1
            if self.database.force_empty_update:
                return SimpleNamespace(data=[])
            for row in matching:
                row.update(self.updated)
            return SimpleNamespace(data=[row.copy() for row in matching])

        if self.columns:
            fields = [field.strip() for field in self.columns.split(",")]
            matching = [
                {field: row[field] for field in fields if field in row}
                for row in matching
            ]
        return SimpleNamespace(data=matching)


class FakeSchema:
    def __init__(self, database, schema_name):
        self.database = database
        self.schema_name = schema_name

    def table(self, table_name):
        return FakeQuery(self.database, self.schema_name, table_name)


class FakeSupabase:
    def __init__(
        self,
        role="org_admin",
        status="approved",
        membership_scope="same_org",
        force_empty_update=False,
    ):
        self.actor_id = str(uuid4())
        self.organization_id = str(uuid4())
        self.resource_id = str(uuid4())
        self.version_id = str(uuid4())
        self.fail_audit_insert = False
        self.force_empty_update = force_empty_update
        self.update_attempts = 0
        self.audit_events = []
        memberships = []
        if membership_scope != "none":
            membership_organization_id = (
                self.organization_id
                if membership_scope == "same_org"
                else str(uuid4())
            )
            memberships.append(
                {
                    "user_id": self.actor_id,
                    "organization_id": membership_organization_id,
                    "role": role,
                    "status": "active",
                }
            )
        self.tables = {
            "memberships": memberships,
            "audit_events": self.audit_events,
        }
        self.library_tables = {
            "resources": [
                {
                    "id": self.resource_id,
                    "owner_organization_id": self.organization_id,
                    "title": "Synthetic private resource",
                    "visibility": "private",
                }
            ],
            "resource_versions": [
                {
                    "id": self.version_id,
                    "resource_id": self.resource_id,
                    "version": "1.2.3-beta.1",
                    "status": status,
                    "author": {"name": "SYNTHETIC_PRIVATE_AUTHOR"},
                    "source": {"url": "SYNTHETIC_PRIVATE_SOURCE"},
                    "license": {"url": "SYNTHETIC_PRIVATE_LICENSE"},
                    "private_body": "SYNTHETIC_PRIVATE_BODY",
                    "access_token": "SYNTHETIC_PRIVATE_TOKEN",
                }
            ],
        }

    def table(self, table_name):
        return FakeQuery(self, "public", table_name)

    def schema(self, schema_name):
        return FakeSchema(self, schema_name)

    def rows(self, schema_name, table_name):
        if schema_name == "library":
            return self.library_tables.get(table_name, [])
        return self.tables.get(table_name, [])


@pytest.fixture
def library_request(monkeypatch):
    database = FakeSupabase()
    monkeypatch.setattr(controller_library, "supabase", database)
    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": database.actor_id}
    try:
        yield database
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def configure_publication_request(monkeypatch):
    def configure(database):
        monkeypatch.setattr(controller_library, "supabase", database)
        app.dependency_overrides[verify_supabase_jwt] = lambda: {
            "sub": database.actor_id
        }

    yield configure
    app.dependency_overrides.clear()


def test_publish_records_required_audit_fields_without_private_content(
    library_request,
):
    database = library_request
    response = client.post(f"/api/v1/library/versions/{database.version_id}/publish")

    assert response.status_code == 200
    result = response.json()
    assert result["actor"] == database.actor_id
    assert result["version"] == "1.2.3-beta.1"
    assert result["published_by"] == database.actor_id
    assert result["published_at"] == result["event_date"]
    assert result["operation"] == "publish"
    assert result["status"] == "published"
    assert set(result) == {
        "version_id",
        "actor",
        "event_date",
        "published_by",
        "published_at",
        "version",
        "operation",
        "status",
    }
    assert datetime.fromisoformat(result["event_date"]).tzinfo is not None

    assert len(database.audit_events) == 1
    event = database.audit_events[0]
    assert {key: value for key, value in event.items() if key != "event_date"} == {
        "actor": database.actor_id,
        "action": "publish",
        "resource_type": "library_resource_version",
        "resource_id": database.version_id,
        "organization_id": database.organization_id,
        "metadata": {"version": "1.2.3-beta.1"},
    }
    assert datetime.fromisoformat(event["event_date"]) == datetime.fromisoformat(
        result["event_date"]
    )
    published_version = database.library_tables["resource_versions"][0]
    assert published_version["published_by"] == database.actor_id
    assert datetime.fromisoformat(published_version["published_at"]) == (
        datetime.fromisoformat(result["published_at"])
    )
    assert "SYNTHETIC_PRIVATE" not in repr(event)
    assert "SYNTHETIC_PRIVATE" not in response.text
    assert published_version["status"] == "published"


def test_publish_rejects_non_admin_and_unapproved_versions(monkeypatch):
    unauthorized = FakeSupabase(role="author")
    monkeypatch.setattr(controller_library, "supabase", unauthorized)
    app.dependency_overrides[verify_supabase_jwt] = lambda: {
        "sub": unauthorized.actor_id
    }
    try:
        unauthorized_response = client.post(
            f"/api/v1/library/versions/{unauthorized.version_id}/publish"
        )
    finally:
        app.dependency_overrides.clear()

    assert unauthorized_response.status_code == 403
    assert unauthorized.audit_events == []
    assert unauthorized.library_tables["resource_versions"][0]["status"] == "approved"

    unapproved = FakeSupabase(status="draft")
    monkeypatch.setattr(controller_library, "supabase", unapproved)
    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": unapproved.actor_id}
    try:
        unapproved_response = client.post(
            f"/api/v1/library/versions/{unapproved.version_id}/publish"
        )
    finally:
        app.dependency_overrides.clear()

    assert unapproved_response.status_code == 409
    assert unapproved.audit_events == []
    assert unapproved.library_tables["resource_versions"][0]["status"] == "draft"


def test_audit_insert_failure_is_reported_without_claiming_success(
    library_request, caplog
):
    database = library_request
    database.fail_audit_insert = True
    caplog.set_level(
        logging.ERROR,
        logger="apps.api.app.domains.library.service_library",
    )

    response = client.post(f"/api/v1/library/versions/{database.version_id}/publish")

    assert response.status_code == 500
    assert "no se pudo registrar su auditoría" in response.json()["detail"]
    assert database.audit_events == []
    assert database.library_tables["resource_versions"][0]["status"] == "published"
    assert database.version_id in caplog.text
    assert database.organization_id in caplog.text
    assert "SYNTHETIC_PRIVATE" not in caplog.text
    assert "SYNTHETIC_PRIVATE_TOKEN" not in caplog.text


def test_publish_returns_404_for_missing_version_without_mutation(
    configure_publication_request,
):
    database = FakeSupabase()
    configure_publication_request(database)

    response = client.post(f"/api/v1/library/versions/{uuid4()}/publish")

    assert response.status_code == 404
    assert response.json()["detail"] == "La versión de biblioteca no existe."
    assert database.update_attempts == 0
    assert database.audit_events == []
    assert database.library_tables["resource_versions"][0]["status"] == "approved"


@pytest.mark.parametrize(
    ("membership_scope", "version_status"),
    [
        ("none", "draft"),
        ("none", "approved"),
        ("other_org", "draft"),
        ("other_org", "approved"),
    ],
)
def test_publish_hides_version_from_non_membership(
    configure_publication_request,
    membership_scope,
    version_status,
):
    database = FakeSupabase(
        status=version_status,
        membership_scope=membership_scope,
    )
    configure_publication_request(database)

    response = client.post(
        f"/api/v1/library/versions/{database.version_id}/publish"
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "La versión de biblioteca no existe."
    assert database.update_attempts == 0
    assert database.audit_events == []
    assert database.library_tables["resource_versions"][0]["status"] == version_status


def test_publish_checks_membership_role_before_version_status(
    configure_publication_request,
):
    database = FakeSupabase(role="author", status="draft")
    configure_publication_request(database)

    response = client.post(
        f"/api/v1/library/versions/{database.version_id}/publish"
    )

    assert response.status_code == 403
    assert response.json()["detail"] == (
        "No tienes permisos para publicar esta versión."
    )
    assert database.update_attempts == 0
    assert database.audit_events == []
    assert database.library_tables["resource_versions"][0]["status"] == "draft"


def test_publish_returns_conflict_when_approved_update_loses_race(
    configure_publication_request,
):
    database = FakeSupabase(force_empty_update=True)
    configure_publication_request(database)

    response = client.post(
        f"/api/v1/library/versions/{database.version_id}/publish"
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "La versión cambió antes de poder publicarse."
    )
    assert database.update_attempts == 1
    assert database.audit_events == []
    assert database.library_tables["resource_versions"][0]["status"] == "approved"
