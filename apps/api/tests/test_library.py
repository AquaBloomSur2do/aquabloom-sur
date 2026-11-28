from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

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
