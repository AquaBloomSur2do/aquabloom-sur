from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.main import app

client = TestClient(app)
RESOURCE_ID = uuid4()
VERSION_ID = uuid4()
ORGANIZATION_ID = uuid4()


class FakeMembershipQuery:
    def __init__(self, memberships):
        self.memberships = memberships
        self.filters = {}

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, field, value):
        self.filters[field] = str(value)
        return self

    def limit(self, _limit):
        return self

    def execute(self):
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
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        "/api/v1/library/resources",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
        json=valid_resource_payload(),
    )

    assert response.status_code == 409
    assert "Ya existe un recurso" in response.json()["message"]
