"""Pruebas de decisiones de revisión de versiones de biblioteca (S3-36)."""

import os
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "test-service-key")

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.domains.library import version_reviews_controller_library
from apps.api.app.main import app

client = TestClient(app)

AUTHOR_ID = "11111111-1111-4111-8111-111111111111"
REVIEWER_ID = "22222222-2222-4222-8222-222222222222"
ORG_ADMIN_ID = "33333333-3333-4333-8333-333333333333"
VIEWER_ID = "44444444-4444-4444-8444-444444444444"
ORG_ID = "55555555-5555-4555-8555-555555555555"
RESOURCE_ID = "66666666-6666-4666-8666-666666666666"
SUBMITTED_VERSION_ID = "77777777-7777-4777-8777-777777777777"
SUBMITTED_BY_ADMIN_ID = "88888888-8888-4888-8888-888888888888"
DRAFT_VERSION_ID = "99999999-9999-4999-8999-999999999999"

AUTH_HEADERS = {"Authorization": "Bearer test-token"}


class FakeVersionReviewQuery:
    """Consulta simulada sobre esquema library y public.memberships."""

    def __init__(self, db: "FakeVersionReviewDB", schema_name: str, table_name: str):
        self._db = db
        self._schema_name = schema_name
        self._table_name = table_name
        self._filters: dict[str, Any] = {}
        self._insert_payload: dict[str, Any] | None = None
        self._update_payload: dict[str, Any] | None = None
        self._order_by: tuple[str, bool] | None = None
        self._limit: int | None = None

    def select(self, columns: str) -> "FakeVersionReviewQuery":
        assert columns.strip() != "*", "No se debe usar select('*')"
        return self

    def eq(self, column: str, value: Any) -> "FakeVersionReviewQuery":
        self._filters[column] = value
        return self

    def order(self, column: str, *, desc: bool = False) -> "FakeVersionReviewQuery":
        self._order_by = (column, desc)
        return self

    def limit(self, count: int) -> "FakeVersionReviewQuery":
        self._limit = count
        return self

    def insert(self, payload: dict[str, Any]) -> "FakeVersionReviewQuery":
        self._insert_payload = dict(payload)
        return self

    def update(self, payload: dict[str, Any]) -> "FakeVersionReviewQuery":
        self._update_payload = dict(payload)
        return self

    def execute(self) -> SimpleNamespace:
        rows = self._db.schemas.setdefault(self._schema_name, {}).setdefault(
            self._table_name, []
        )

        if self._insert_payload is not None:
            created = {
                "id": str(uuid4()),
                **self._insert_payload,
                "reviewed_at": datetime.now(UTC).isoformat(),
            }
            rows.append(created)
            return SimpleNamespace(data=[dict(created)])

        matched = [
            row
            for row in rows
            if all(str(row.get(k)) == str(v) for k, v in self._filters.items())
        ]

        if self._update_payload is not None:
            updated = []
            for row in matched:
                row.update(self._update_payload)
                updated.append(dict(row))
            return SimpleNamespace(data=updated)

        result = [dict(row) for row in matched]
        if self._order_by is not None:
            col, desc = self._order_by
            result.sort(key=lambda r: str(r.get(col, "")), reverse=desc)
        if self._limit is not None:
            result = result[: self._limit]
        return SimpleNamespace(data=result)


class FakeVersionReviewSchema:
    def __init__(self, db: "FakeVersionReviewDB", schema_name: str):
        self._db = db
        self._schema_name = schema_name

    def table(self, table_name: str) -> FakeVersionReviewQuery:
        return FakeVersionReviewQuery(self._db, self._schema_name, table_name)


class FakeVersionReviewRPC:
    def __init__(self, db: "FakeVersionReviewDB", params: dict[str, Any]):
        self._db = db
        self._params = params

    def execute(self) -> SimpleNamespace:
        version_id = self._params["p_version_id"]
        version = next(
            (
                row
                for row in self._db.schemas["library"]["resource_versions"]
                if row["id"] == version_id and row["status"] == "submitted"
            ),
            None,
        )
        request = next(
            (
                row
                for row in self._db.schemas["library"]["resource_review_requests"]
                if row["version_id"] == version_id
                and row["status"] == "submitted"
            ),
            None,
        )
        if version is None or request is None:
            raise AssertionError("La decisión RPC requiere versión y solicitud activas.")
        if request["author_id"] == self._params["p_reviewer_id"]:
            raise AssertionError("La decisión RPC no debe permitir auto-revisión.")

        resulting_status = (
            "approved"
            if self._params["p_decision"] == "approved"
            else "draft"
        )
        version["status"] = resulting_status
        request["status"] = self._params["p_decision"]
        review = {
            "id": str(uuid4()),
            "version_id": version_id,
            "reviewer_id": self._params["p_reviewer_id"],
            "decision": self._params["p_decision"],
            "reason": self._params["p_reason"],
            "previous_status": "submitted",
            "resulting_status": resulting_status,
            "reviewed_at": datetime.now(UTC).isoformat(),
        }
        self._db.schemas["library"]["version_reviews"].append(review)
        return SimpleNamespace(data=[dict(review)])


class FakeVersionReviewDB:
    def __init__(self):
        self.schemas: dict[str, dict[str, list[dict[str, Any]]]] = {
            "library": {
                "resources": [
                    {"id": RESOURCE_ID, "owner_organization_id": ORG_ID},
                ],
                "resource_versions": [
                    {
                        "id": SUBMITTED_VERSION_ID,
                        "resource_id": RESOURCE_ID,
                        "status": "submitted",
                        "created_by": AUTHOR_ID,
                    },
                    {
                        "id": SUBMITTED_BY_ADMIN_ID,
                        "resource_id": RESOURCE_ID,
                        "status": "submitted",
                        "created_by": ORG_ADMIN_ID,
                    },
                    {
                        "id": DRAFT_VERSION_ID,
                        "resource_id": RESOURCE_ID,
                        "status": "draft",
                        "created_by": AUTHOR_ID,
                    },
                ],
                "resource_review_requests": [
                    {
                        "id": str(uuid4()),
                        "version_id": SUBMITTED_VERSION_ID,
                        "author_id": AUTHOR_ID,
                        "status": "submitted",
                        "created_at": datetime.now(UTC).isoformat(),
                    },
                    {
                        "id": str(uuid4()),
                        "version_id": SUBMITTED_BY_ADMIN_ID,
                        "author_id": ORG_ADMIN_ID,
                        "status": "submitted",
                        "created_at": datetime.now(UTC).isoformat(),
                    },
                ],
                "version_reviews": [],
            },
            "public": {
                "memberships": [
                    {
                        "id": str(uuid4()),
                        "organization_id": ORG_ID,
                        "user_id": AUTHOR_ID,
                        "role": "author",
                        "status": "active",
                    },
                    {
                        "id": str(uuid4()),
                        "organization_id": ORG_ID,
                        "user_id": REVIEWER_ID,
                        "role": "reviewer",
                        "status": "active",
                    },
                    {
                        "id": str(uuid4()),
                        "organization_id": ORG_ID,
                        "user_id": ORG_ADMIN_ID,
                        "role": "org_admin",
                        "status": "active",
                    },
                    {
                        "id": str(uuid4()),
                        "organization_id": ORG_ID,
                        "user_id": VIEWER_ID,
                        "role": "viewer",
                        "status": "active",
                    },
                ]
            },
        }

    def schema(self, schema_name: str) -> FakeVersionReviewSchema:
        return FakeVersionReviewSchema(self, schema_name)

    def table(self, table_name: str) -> FakeVersionReviewQuery:
        return FakeVersionReviewQuery(self, "public", table_name)

    def rpc(self, function_name: str, params: dict[str, Any]) -> FakeVersionReviewRPC:
        assert function_name == "decide_library_version_review"
        return FakeVersionReviewRPC(self, params)


@pytest.fixture
def review_db(monkeypatch):
    db = FakeVersionReviewDB()
    monkeypatch.setattr(version_reviews_controller_library, "supabase", db)
    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": REVIEWER_ID}
    yield db
    app.dependency_overrides.pop(verify_supabase_jwt, None)


def test_approve_transitions_submitted_to_approved_and_preserves_metadata(review_db):
    response = client.post(
        f"/api/v1/library/versions/{SUBMITTED_VERSION_ID}/reviews",
        json={
            "decision": "approved",
            "reason": "  Atribución y metadatos completos.  ",
        },
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["review_id"]
    assert body["version_id"] == SUBMITTED_VERSION_ID
    assert body["reviewer_id"] == REVIEWER_ID
    assert body["decision"] == "approved"
    assert body["reason"] == "Atribución y metadatos completos."
    assert body["previous_status"] == "submitted"
    assert body["resulting_status"] == "approved"
    assert datetime.fromisoformat(body["reviewed_at"]).tzinfo is not None

    version = next(
        v
        for v in review_db.schemas["library"]["resource_versions"]
        if v["id"] == SUBMITTED_VERSION_ID
    )
    assert version["status"] == "approved"
    assert len(review_db.schemas["library"]["version_reviews"]) == 1
    assert (
        review_db.schemas["library"]["resource_review_requests"][0]["status"]
        == "approved"
    )


def test_changes_requested_transitions_submitted_to_draft(review_db):
    response = client.post(
        f"/api/v1/library/versions/{SUBMITTED_VERSION_ID}/reviews",
        json={
            "decision": "changes_requested",
            "reason": "Falta indicar unidad en columna de clorofila.",
        },
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["reviewer_id"] == REVIEWER_ID
    assert body["decision"] == "changes_requested"
    assert body["reason"] == "Falta indicar unidad en columna de clorofila."
    assert body["previous_status"] == "submitted"
    assert body["resulting_status"] == "draft"
    assert datetime.fromisoformat(body["reviewed_at"]).tzinfo is not None

    version = next(
        v
        for v in review_db.schemas["library"]["resource_versions"]
        if v["id"] == SUBMITTED_VERSION_ID
    )
    assert version["status"] == "draft"
    assert (
        review_db.schemas["library"]["resource_review_requests"][0]["status"]
        == "changes_requested"
    )


def test_rejects_unauthorized_role_with_403(review_db):
    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": VIEWER_ID}
    response = client.post(
        f"/api/v1/library/versions/{SUBMITTED_VERSION_ID}/reviews",
        json={"decision": "approved", "reason": "Intento sin rol"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 403
    assert review_db.schemas["library"]["version_reviews"] == []


def test_rejects_self_review_even_for_org_admin_with_403(review_db):
    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": ORG_ADMIN_ID}
    response = client.post(
        f"/api/v1/library/versions/{SUBMITTED_BY_ADMIN_ID}/reviews",
        json={"decision": "approved", "reason": "Autoaprobación no permitida"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 403
    assert review_db.schemas["library"]["version_reviews"] == []


def test_rejects_non_submitted_version_with_409(review_db):
    response = client.post(
        f"/api/v1/library/versions/{DRAFT_VERSION_ID}/reviews",
        json={"decision": "approved", "reason": "Aún está en borrador"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 409
    assert review_db.schemas["library"]["version_reviews"] == []


def test_rejects_submitted_version_without_active_review_request_with_409(review_db):
    review_db.schemas["library"]["resource_review_requests"] = []

    response = client.post(
        f"/api/v1/library/versions/{SUBMITTED_VERSION_ID}/reviews",
        json={"decision": "approved", "reason": "No hay solicitud abierta"},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 409
    assert (
        review_db.schemas["library"]["resource_versions"][0]["status"]
        == "submitted"
    )
    assert review_db.schemas["library"]["version_reviews"] == []


@pytest.mark.parametrize("bad_reason", ["", "   \t\n  ", "x" * 1001])
def test_validates_reason_content_and_length_with_422(review_db, bad_reason: str):
    response = client.post(
        f"/api/v1/library/versions/{SUBMITTED_VERSION_ID}/reviews",
        json={"decision": "approved", "reason": bad_reason},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422
    assert review_db.schemas["library"]["version_reviews"] == []


def test_rejects_client_supplied_reviewer_id_with_422(review_db):
    response = client.post(
        f"/api/v1/library/versions/{SUBMITTED_VERSION_ID}/reviews",
        json={
            "decision": "approved",
            "reason": "Motivo válido",
            "reviewer_id": ORG_ADMIN_ID,
        },
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422
    assert review_db.schemas["library"]["version_reviews"] == []
