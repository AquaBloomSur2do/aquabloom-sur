"""Pruebas de solicitudes de revisión de recursos de biblioteca (S3-35)."""

import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "test-service-key")

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.domains.library import review_requests_controller_library
from apps.api.app.domains.library.review_requests_model_library import APIError
from apps.api.app.main import app

client = TestClient(app)

AUTHOR_ID = "11111111-1111-4111-8111-111111111111"
REVIEWER_ID = "22222222-2222-4222-8222-222222222222"
VIEWER_ID = "33333333-3333-4333-8333-333333333333"
OUTSIDER_ID = "44444444-4444-4444-8444-444444444444"
ORG_ID = "55555555-5555-4555-8555-555555555555"
RESOURCE_ID = "66666666-6666-4666-8666-666666666666"
DRAFT_VERSION_ID = "77777777-7777-4777-8777-777777777777"
SUBMITTED_VERSION_ID = "88888888-8888-4888-8888-888888888888"
PUBLISHED_VERSION_ID = "99999999-9999-4999-8999-999999999999"
MISSING_VERSION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"

AUTH_HEADERS = {"Authorization": "Bearer test-token"}


def _assert_matches_openapi(
    path_template: str,
    method: str,
    status_code: int,
    payload: Any,
) -> None:
    """Valida estructura y tipos de respuesta contra el contrato OpenAPI activo."""
    openapi_doc = app.openapi()
    assert path_template in openapi_doc["paths"]
    operation = openapi_doc["paths"][path_template][method.lower()]
    assert str(status_code) in operation["responses"]
    schema = operation["responses"][str(status_code)]["content"]["application/json"][
        "schema"
    ]

    def _resolve(node: dict[str, Any]) -> dict[str, Any]:
        if "$ref" in node:
            ref_path = node["$ref"].removeprefix("#/").split("/")
            target: Any = openapi_doc
            for part in ref_path:
                target = target[part]
            return _resolve(target)
        return node

    def _check(value: Any, node: dict[str, Any]) -> None:
        resolved = _resolve(node)
        if "anyOf" in resolved:
            for branch in resolved["anyOf"]:
                try:
                    _check(value, branch)
                    return
                except AssertionError:
                    continue
            raise AssertionError(f"Valor {value!r} no cumple anyOf en OpenAPI")
        expected_type = resolved.get("type")
        if expected_type == "null":
            assert value is None
        elif expected_type == "string":
            assert isinstance(value, str)
            if "enum" in resolved:
                assert value in resolved["enum"]
        elif expected_type == "array":
            assert isinstance(value, list)
            item_schema = resolved.get("items")
            if item_schema:
                for item in value:
                    _check(item, item_schema)
        elif expected_type == "object":
            assert isinstance(value, dict)
            for req in resolved.get("required", []):
                assert req in value, f"Falta campo requerido OpenAPI: {req}"
            props = resolved.get("properties", {})
            for key, prop_schema in props.items():
                if key in value:
                    _check(value[key], prop_schema)

    _check(payload, schema)


class FakeLibraryQuery:
    """Consulta simulada sobre esquema library y public.memberships."""

    def __init__(self, db: "FakeSupabaseClient", schema_name: str, table_name: str):
        self._db = db
        self._schema_name = schema_name
        self._table_name = table_name
        self._filters: dict[str, Any] = {}
        self._insert_payload: dict[str, Any] | None = None
        self._update_payload: dict[str, Any] | None = None
        self._delete_mode = False
        self._order_by: tuple[str, bool] | None = None
        self._limit: int | None = None

    def select(self, columns: str) -> "FakeLibraryQuery":
        assert columns.strip() != "*", "No se debe usar select('*')"
        return self

    def eq(self, column: str, value: Any) -> "FakeLibraryQuery":
        self._filters[column] = value
        return self

    def order(self, column: str, *, desc: bool = False) -> "FakeLibraryQuery":
        self._order_by = (column, desc)
        return self

    def limit(self, count: int) -> "FakeLibraryQuery":
        self._limit = count
        return self

    def insert(self, payload: dict[str, Any]) -> "FakeLibraryQuery":
        self._insert_payload = dict(payload)
        return self

    def update(self, payload: dict[str, Any]) -> "FakeLibraryQuery":
        self._update_payload = dict(payload)
        return self

    def delete(self) -> "FakeLibraryQuery":
        self._delete_mode = True
        return self

    def execute(self) -> SimpleNamespace:
        if self._db.db_error is not None:
            raise self._db.db_error

        table_rows = self._db.schemas.setdefault(self._schema_name, {}).setdefault(
            self._table_name, []
        )

        if self._insert_payload is not None:
            if (
                self._schema_name == "library"
                and self._table_name == "resource_review_requests"
            ):
                version_id = str(self._insert_payload["version_id"])
                status_val = self._insert_payload.get("status", "submitted")
                if status_val == "submitted" and any(
                    str(r["version_id"]) == version_id and r["status"] == "submitted"
                    for r in table_rows
                ):
                    raise APIError(
                        {"code": "23505", "message": "duplicate active request"}
                    )

            created = {
                "id": str(uuid4()),
                "notes": None,
                **self._insert_payload,
                "created_at": datetime.now(UTC).isoformat(),
            }
            table_rows.append(created)
            return SimpleNamespace(data=[dict(created)])

        matched = [
            row
            for row in table_rows
            if all(str(row.get(k)) == str(v) for k, v in self._filters.items())
        ]

        if self._update_payload is not None:
            updated_rows = []
            for row in matched:
                row.update(self._update_payload)
                updated_rows.append(dict(row))
            return SimpleNamespace(data=updated_rows)

        if self._delete_mode:
            remaining = [row for row in table_rows if row not in matched]
            self._db.schemas[self._schema_name][self._table_name] = remaining
            return SimpleNamespace(data=[dict(row) for row in matched])

        result = [dict(row) for row in matched]
        if self._order_by is not None:
            col, desc = self._order_by
            result.sort(key=lambda r: str(r.get(col, "")), reverse=desc)
        if self._limit is not None:
            result = result[: self._limit]
        return SimpleNamespace(data=result)


class FakeSchemaClient:
    def __init__(self, db: "FakeSupabaseClient", schema_name: str):
        self._db = db
        self._schema_name = schema_name

    def table(self, table_name: str) -> FakeLibraryQuery:
        return FakeLibraryQuery(self._db, self._schema_name, table_name)


class FakeSupabaseClient:
    """Cliente compuesto con esquema library y public.memberships."""

    def __init__(self):
        self.db_error: Exception | None = None
        self.schemas: dict[str, dict[str, list[dict[str, Any]]]] = {
            "library": {
                "resources": [
                    {
                        "id": RESOURCE_ID,
                        "owner_organization_id": ORG_ID,
                        "visibility": "private",
                    }
                ],
                "resource_versions": [
                    {
                        "id": DRAFT_VERSION_ID,
                        "resource_id": RESOURCE_ID,
                        "version": "1.0.0",
                        "status": "draft",
                        "author": {"status": "known", "name": "Elsa Durán"},
                        "license": {"spdx_id": "CC-BY-4.0"},
                        "source": {"name": "Laboratorio Limnología"},
                    },
                    {
                        "id": SUBMITTED_VERSION_ID,
                        "resource_id": RESOURCE_ID,
                        "version": "1.1.0",
                        "status": "submitted",
                        "author": {"status": "known", "name": "Elsa Durán"},
                        "license": {"spdx_id": "CC-BY-4.0"},
                        "source": {"name": "Laboratorio Limnología"},
                    },
                    {
                        "id": PUBLISHED_VERSION_ID,
                        "resource_id": RESOURCE_ID,
                        "version": "2.0.0",
                        "status": "published",
                        "author": {"status": "known", "name": "Elsa Durán"},
                        "license": {"spdx_id": "CC-BY-4.0"},
                        "source": {"name": "Laboratorio Limnología"},
                    },
                ],
                "resource_review_requests": [],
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
                        "user_id": VIEWER_ID,
                        "role": "viewer",
                        "status": "active",
                    },
                ]
            },
        }

    def schema(self, schema_name: str) -> FakeSchemaClient:
        return FakeSchemaClient(self, schema_name)

    def table(self, table_name: str) -> FakeLibraryQuery:
        return FakeLibraryQuery(self, "public", table_name)


@pytest.fixture
def fake_db(monkeypatch):
    db = FakeSupabaseClient()
    monkeypatch.setattr(review_requests_controller_library, "supabase", db)
    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": AUTHOR_ID}
    yield db
    app.dependency_overrides.pop(verify_supabase_jwt, None)


def test_creates_review_request_and_transitions_version_to_submitted(fake_db):
    response = client.post(
        "/api/v1/library/review-requests",
        json={
            "version_id": DRAFT_VERSION_ID,
            "notes": "  Lista para revisión técnica.  ",
        },
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 201
    body = response.json()
    assert body["version_id"] == DRAFT_VERSION_ID
    assert body["author_id"] == AUTHOR_ID
    assert body["status"] == "submitted"
    assert body["notes"] == "Lista para revisión técnica."
    parsed_date = datetime.fromisoformat(body["created_at"])
    assert parsed_date.tzinfo is not None

    _assert_matches_openapi("/api/v1/library/review-requests", "post", 201, body)

    persisted_requests = fake_db.schemas["library"]["resource_review_requests"]
    assert len(persisted_requests) == 1
    assert persisted_requests[0]["version_id"] == DRAFT_VERSION_ID
    assert persisted_requests[0]["author_id"] == AUTHOR_ID
    assert persisted_requests[0]["status"] == "submitted"

    versions = fake_db.schemas["library"]["resource_versions"]
    draft_version = next(v for v in versions if v["id"] == DRAFT_VERSION_ID)
    assert draft_version["status"] == "submitted"


def test_lists_review_requests_ordered_descending_and_supports_empty_list(fake_db):
    older_ts = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    newer_ts = datetime.now(UTC).isoformat()
    fake_db.schemas["library"]["resource_review_requests"].extend(
        [
            {
                "id": str(uuid4()),
                "version_id": SUBMITTED_VERSION_ID,
                "author_id": AUTHOR_ID,
                "status": "changes_requested",
                "notes": "Primera entrega",
                "created_at": older_ts,
            },
            {
                "id": str(uuid4()),
                "version_id": SUBMITTED_VERSION_ID,
                "author_id": AUTHOR_ID,
                "status": "submitted",
                "notes": "Segunda entrega corregida",
                "created_at": newer_ts,
            },
        ]
    )

    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": REVIEWER_ID}
    response = client.get(
        f"/api/v1/library/versions/{SUBMITTED_VERSION_ID}/review-requests",
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 200
    items = response.json()
    assert len(items) == 2
    assert items[0]["notes"] == "Segunda entrega corregida"
    assert items[1]["notes"] == "Primera entrega"
    _assert_matches_openapi(
        "/api/v1/library/versions/{version_id}/review-requests",
        "get",
        200,
        items,
    )

    empty_response = client.get(
        f"/api/v1/library/versions/{DRAFT_VERSION_ID}/review-requests",
        headers=AUTH_HEADERS,
    )
    assert empty_response.status_code == 200
    assert empty_response.json() == []


@pytest.mark.parametrize(
    "forbidden_field",
    [
        {"author_id": "22222222-2222-4222-8222-222222222222"},
        {"status": "approved"},
        {"created_at": "2026-11-28T12:00:00Z"},
    ],
)
def test_rejects_client_supplied_server_controlled_fields(
    fake_db, forbidden_field: dict[str, str]
):
    response = client.post(
        "/api/v1/library/review-requests",
        json={"version_id": DRAFT_VERSION_ID, **forbidden_field},
        headers=AUTH_HEADERS,
    )

    assert response.status_code == 422
    assert fake_db.schemas["library"]["resource_review_requests"] == []


def test_normalizes_whitespace_notes_and_rejects_notes_exceeding_max_length(fake_db):
    too_long = client.post(
        "/api/v1/library/review-requests",
        json={"version_id": DRAFT_VERSION_ID, "notes": "x" * 1001},
        headers=AUTH_HEADERS,
    )
    assert too_long.status_code == 422

    whitespace_only = client.post(
        "/api/v1/library/review-requests",
        json={"version_id": DRAFT_VERSION_ID, "notes": "   \t\n  "},
        headers=AUTH_HEADERS,
    )
    assert whitespace_only.status_code == 201
    assert whitespace_only.json()["notes"] is None


def test_rejects_unauthenticated_or_invalid_jwt_subject(fake_db):
    app.dependency_overrides.pop(verify_supabase_jwt, None)
    unauthenticated = client.post(
        "/api/v1/library/review-requests",
        json={"version_id": DRAFT_VERSION_ID},
    )
    assert unauthenticated.status_code == 401

    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": "not-a-uuid"}
    invalid_sub = client.get(
        f"/api/v1/library/versions/{DRAFT_VERSION_ID}/review-requests",
        headers=AUTH_HEADERS,
    )
    assert invalid_sub.status_code == 401


def test_hides_missing_or_cross_organization_versions_with_404(fake_db):
    missing_post = client.post(
        "/api/v1/library/review-requests",
        json={"version_id": MISSING_VERSION_ID},
        headers=AUTH_HEADERS,
    )
    assert missing_post.status_code == 404

    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": OUTSIDER_ID}
    outsider_post = client.post(
        "/api/v1/library/review-requests",
        json={"version_id": DRAFT_VERSION_ID},
        headers=AUTH_HEADERS,
    )
    assert outsider_post.status_code == 404

    outsider_get = client.get(
        f"/api/v1/library/versions/{DRAFT_VERSION_ID}/review-requests",
        headers=AUTH_HEADERS,
    )
    assert outsider_get.status_code == 404


def test_rejects_unauthorized_organization_roles_with_403(fake_db):
    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": REVIEWER_ID}
    reviewer_post = client.post(
        "/api/v1/library/review-requests",
        json={"version_id": DRAFT_VERSION_ID},
        headers=AUTH_HEADERS,
    )
    assert reviewer_post.status_code == 403

    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": VIEWER_ID}
    viewer_get = client.get(
        f"/api/v1/library/versions/{DRAFT_VERSION_ID}/review-requests",
        headers=AUTH_HEADERS,
    )
    assert viewer_get.status_code == 403


def test_rejects_non_draft_version_and_duplicate_active_request_with_409(fake_db):
    non_draft = client.post(
        "/api/v1/library/review-requests",
        json={"version_id": PUBLISHED_VERSION_ID},
        headers=AUTH_HEADERS,
    )
    assert non_draft.status_code == 409

    first_submit = client.post(
        "/api/v1/library/review-requests",
        json={"version_id": DRAFT_VERSION_ID},
        headers=AUTH_HEADERS,
    )
    assert first_submit.status_code == 201

    duplicate_submit = client.post(
        "/api/v1/library/review-requests",
        json={"version_id": DRAFT_VERSION_ID},
        headers=AUTH_HEADERS,
    )
    assert duplicate_submit.status_code == 409


def test_returns_503_when_database_is_unavailable_or_fails(monkeypatch, fake_db):
    fake_db.db_error = APIError({"code": "08006", "message": "connection failure"})
    db_failure = client.post(
        "/api/v1/library/review-requests",
        json={"version_id": DRAFT_VERSION_ID},
        headers=AUTH_HEADERS,
    )
    assert db_failure.status_code == 503

    monkeypatch.setattr(review_requests_controller_library, "supabase", None)
    no_db = client.get(
        f"/api/v1/library/versions/{DRAFT_VERSION_ID}/review-requests",
        headers=AUTH_HEADERS,
    )
    assert no_db.status_code == 503
