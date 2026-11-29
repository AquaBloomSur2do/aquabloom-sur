from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.main import app

client = TestClient(app)


class FakeQuery:
    def __init__(self, database, schema_name, table_name):
        self.database = database
        self.schema_name = schema_name
        self.table_name = table_name
        self.filters = {}
        self.neq_filters = {}
        self.updated = None
RESOURCE_ID = uuid4()
VERSION_ID = uuid4()
ORGANIZATION_ID = uuid4()


class FakeMembershipQuery:
    def __init__(self, memberships):
        self.memberships = memberships
        self.filters = {}

    def select(self, *_args, **_kwargs):
        return self

    def update(self, payload):
        self.updated = payload
        return self

    def eq(self, field, value):
        self.filters[field] = str(value)
        return self

    def neq(self, field, value):
        self.neq_filters[field] = str(value)
        return self

    def limit(self, _limit):
        return self

    def execute(self):
        rows = (
            self.database.review_requests
            if self.schema_name == "library"
            else self.database.memberships
        )
        matching = [
            row
            for row in rows
            if all(
                str(row.get(field)) == value for field, value in self.filters.items()
            )
            and all(
                str(row.get(field)) != value
                for field, value in self.neq_filters.items()
            )
        ]
        if self.updated is not None:
            for row in matching:
                row.update(self.updated)
            return SimpleNamespace(data=[row.copy() for row in matching])
        return SimpleNamespace(data=[row.copy() for row in matching])


class FakeDatabase:
    def __init__(self, review_request, memberships):
        self.review_requests = [review_request]
        self.memberships = memberships

    def schema(self, schema_name):
        return FakeSchema(self, schema_name)

    def table(self, table_name):
        return FakeQuery(self, "public", table_name)


class FakeSchema:
    def __init__(self, database, schema_name):
        self.database = database
        self.schema_name = schema_name

    def table(self, table_name):
        return FakeQuery(self.database, self.schema_name, table_name)


def make_review_request(author_id):
    return {
        "id": str(uuid4()),
        "resource_version_id": str(uuid4()),
        "organization_id": str(uuid4()),
        "author_id": str(author_id),
        "status": "submitted",
        "decision": None,
        "reason": None,
        "decided_by": None,
        "decided_at": None,
    }


@pytest.mark.parametrize("role", ["org_admin", "reviewer"])
def test_author_cannot_approve_own_version_with_review_role(monkeypatch, role):
    author_id = uuid4()
    review_request = make_review_request(author_id)
    database = FakeDatabase(
        review_request,
        [
            {
                "user_id": str(author_id),
                "organization_id": review_request["organization_id"],
                "status": "active",
                "role": role,
            }
        ],
        rows = [
            row
            for row in self.memberships
            if all(
                str(row.get(field)) == value for field, value in self.filters.items()
            )
        ]
        return SimpleNamespace(data=rows)


class FakeRpc:
    def __init__(self, resource_input, error=None):
        self.resource_input = resource_input
        self.error = error

    def execute(self):
        if self.error:
            raise APIError(self.error)

        created_at = datetime(2026, 11, 28, tzinfo=UTC).isoformat()
        return SimpleNamespace(
            data={
                "resource": {
                    "id": str(RESOURCE_ID),
                    "owner_organization_id": str(ORGANIZATION_ID),
                    "title": self.resource_input["p_title"],
                    "resource_type": self.resource_input["p_resource_type"],
                    "lake_id": self.resource_input["p_lake_id"],
                    "visibility": self.resource_input["p_visibility"],
                    "created_at": created_at,
                },
                "version": {
                    "id": str(VERSION_ID),
                    "version": self.resource_input["p_version"],
                    "status": "draft",
                    "created_at": created_at,
                },
            }
        )


class FakeLibraryClient:
    def __init__(self, error=None):
        self.error = error

    def rpc(self, function_name, params):
        assert function_name == "create_library_resource_with_initial_version"
        self.params = params
        return FakeRpc(params, self.error)


class FakeDatabase:
    def __init__(self, memberships, rpc_error=None):
        self.memberships = memberships
        self.library_client = FakeLibraryClient(rpc_error)

    def table(self, table_name):
        assert table_name == "memberships"
        return FakeMembershipQuery(self.memberships)

    def rpc(self, function_name, params):
        return self.library_client.rpc(function_name, params)


def valid_resource_payload():
    return {
        "title": "Guía del Lago Azul",
        "resource_type": "document",
        "version": "1.0.0",
        "author": {"status": "known", "name": "Equipo de monitoreo"},
        "license": {"spdx_id": "CC-BY-4.0", "url": None},
        "source": {"name": "Repositorio Lago Azul", "url": None},
    }


@pytest.mark.parametrize("role", ["author", "org_admin"])
def test_authorized_member_creates_resource_and_initial_draft(monkeypatch, role):
    user_id = uuid4()
    database = FakeDatabase(
        [
            {
                "user_id": str(user_id),
                "organization_id": str(ORGANIZATION_ID),
                "status": "active",
                "role": role,
            }
        ]
    )
    monkeypatch.setattr(
        "apps.api.app.domains.library.controller_library.supabase", database
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(author_id)},
    )

    response = client.post(
        f"/api/v1/library/review-requests/{review_request['id']}/decision",
        json={"decision": "approved", "reason": "Revisión completa."},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "SELF_REVIEW_FORBIDDEN"
    assert review_request["status"] == "submitted"
    assert review_request["decided_by"] is None


def test_second_authorized_reviewer_can_approve_request(monkeypatch):
    author_id = uuid4()
    reviewer_id = uuid4()
    review_request = make_review_request(author_id)
    database = FakeDatabase(
        review_request,
        [
            {
                "user_id": str(reviewer_id),
                "organization_id": review_request["organization_id"],
                "status": "active",
                "role": "reviewer",
            }
        ],
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        "/api/v1/library/resources",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
        json=valid_resource_payload(),
    )

    assert response.status_code == 201
    assert response.json()["id"] == str(RESOURCE_ID)
    assert response.json()["owner_organization_id"] == str(ORGANIZATION_ID)
    assert response.json()["initial_version"]["id"] == str(VERSION_ID)
    assert response.json()["initial_version"]["status"] == "draft"
    assert response.json()["visibility"] == "private"


def test_member_without_author_role_cannot_create_resource(monkeypatch):
    user_id = uuid4()
    database = FakeDatabase(
        [
            {
                "user_id": str(user_id),
                "organization_id": str(ORGANIZATION_ID),
                "status": "active",
                "role": "reviewer",
            }
        ]
    )
    monkeypatch.setattr(
        "apps.api.app.domains.library.controller_library.supabase", database
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        "/api/v1/library/resources",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
        json=valid_resource_payload(),
    )

    assert response.status_code == 403
    assert "membresía activa" in response.json()["message"]


def test_duplicate_resource_title_returns_conflict(monkeypatch):
    user_id = uuid4()
    database = FakeDatabase(
        [
            {
                "user_id": str(user_id),
                "organization_id": str(ORGANIZATION_ID),
                "status": "active",
                "role": "author",
            }
        ],
        rpc_error={
            "code": "23505",
            "message": "duplicate key value violates unique constraint",
        },
    )
    monkeypatch.setattr(
        "apps.api.app.domains.library.controller_library.supabase", database
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(reviewer_id)},
    )

    response = client.post(
        f"/api/v1/library/review-requests/{review_request['id']}/decision",
        json={"decision": "approved", "reason": "Criterios satisfechos."},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert response.json()["decided_by"] == str(reviewer_id)
    assert response.json()["author_id"] == str(author_id)
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        "/api/v1/library/resources",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
        json=valid_resource_payload(),
    )

    assert response.status_code == 409
    assert "Ya existe un recurso" in response.json()["message"]
