from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.domains.reports import controller_reports
from apps.api.app.main import app

client = TestClient(app)
CREATED_AT = "2026-11-27T12:00:00+00:00"


class FakeQuery:
    def __init__(self, database, table_name):
        self.database = database
        self.table_name = table_name
        self.filters = {}
        self.in_filters = {}
        self.insert_payload = None
        self.update_payload = None
        self.limit_count = None

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, field, value):
        self.filters[field] = str(value)
        return self

    def in_(self, field, values):
        self.in_filters[field] = {str(value) for value in values}
        return self

    def limit(self, count):
        self.limit_count = count
        return self

    def insert(self, payload):
        self.insert_payload = payload
        return self

    def update(self, payload):
        self.update_payload = payload
        return self

    def execute(self):
        self.database.queries.append(self.table_name)
        rows = self.database.tables.setdefault(self.table_name, [])
        if self.insert_payload is not None:
            row = {
                **self.insert_payload,
                "id": str(uuid4()),
                "created_at": CREATED_AT,
                "updated_at": CREATED_AT,
                "resolution_reason": None,
                "resolved_by": None,
                "resolved_at": None,
            }
            rows.append(row)
            return SimpleNamespace(data=[row.copy()])

        matches = [
            row
            for row in rows
            if all(str(row.get(field)) == value for field, value in self.filters.items())
            and all(
                str(row.get(field)) in values
                for field, values in self.in_filters.items()
            )
        ]
        if self.limit_count is not None:
            matches = matches[: self.limit_count]
        if self.update_payload is not None:
            for row in matches:
                row.update(self.update_payload)
            return SimpleNamespace(data=[row.copy() for row in matches])
        return SimpleNamespace(data=[row.copy() for row in matches])


class FakeSupabase:
    def __init__(self, lake_id, station_id):
        self.tables = {
            "lakes": [{"id": str(lake_id)}],
            "stations": [{"id": str(station_id)}],
            "resource_reports": [],
            "memberships": [],
            "organizations": [],
        }
        self.queries = []

    def table(self, table_name):
        return FakeQuery(self, table_name)


@pytest.fixture
def reports_context(monkeypatch):
    reporter_id = uuid4()
    moderator_id = uuid4()
    lake_id = uuid4()
    station_id = uuid4()
    organization_id = uuid4()
    database = FakeSupabase(lake_id, station_id)
    database.tables["organizations"].append(
        {"id": str(organization_id), "status": "active"}
    )
    auth_payload = {
        "sub": str(reporter_id),
        "user_metadata": {"role": "investigador"},
    }

    try:
        app.dependency_overrides.clear()
        monkeypatch.setattr(controller_reports, "supabase", database)
        app.dependency_overrides[verify_supabase_jwt] = lambda: auth_payload
        yield {
            "database": database,
            "reporter_id": reporter_id,
            "moderator_id": moderator_id,
            "lake_id": lake_id,
            "station_id": station_id,
            "organization_id": organization_id,
            "auth_payload": auth_payload,
        }
    finally:
        app.dependency_overrides.clear()


def _create_report(context, resource_type="lake", resource_id=None, **extra_fields):
    if resource_id is None:
        resource_id = context[f"{resource_type}_id"]
    return client.post(
        "/api/v1/reports",
        json={
            "resource_type": resource_type,
            "resource_id": str(resource_id),
            "reason": "Requiere revisión",
            **extra_fields,
        },
    )


def _add_moderator_membership(
    context, user_id=None, membership_status="active", organization_status="active"
):
    if user_id is None:
        user_id = context["moderator_id"]
    context["database"].tables["organizations"][0]["status"] = organization_status
    context["database"].tables["memberships"].append(
        {
            "user_id": str(user_id),
            "organization_id": str(context["organization_id"]),
            "role": "supervisor",
            "status": membership_status,
        }
    )


def test_complete_report_flow_uses_real_app_and_traces_resolution(reports_context):
    context = reports_context
    correlation_id = "s3-71-report-flow"

    created_response = client.post(
        "/api/v1/reports",
        headers={"X-Correlation-ID": correlation_id},
        json={
            "resource_type": "lake",
            "resource_id": str(context["lake_id"]),
            "reason": "Información de calidad incorrecta",
            "details": "El dato de turbidez requiere revisión.",
        },
    )

    assert created_response.status_code == 201
    assert created_response.headers["X-Correlation-ID"] == correlation_id
    created_report = created_response.json()
    initial_updated_at = created_report["updated_at"]
    assert created_report["status"] == "open"
    assert created_report["reported_by"] == str(context["reporter_id"])

    read_response = client.get(
        f"/api/v1/reports/{created_report['id']}",
        headers={"X-Correlation-ID": correlation_id},
    )
    assert read_response.status_code == 200
    assert read_response.headers["X-Correlation-ID"] == correlation_id

    context["auth_payload"]["sub"] = str(context["moderator_id"])
    _add_moderator_membership(context)
    resolved_response = client.patch(
        f"/api/v1/reports/{created_report['id']}/resolve",
        headers={"X-Correlation-ID": correlation_id},
        json={"resolution_reason": "Reporte verificado y corregido."},
    )

    assert resolved_response.status_code == 200
    assert resolved_response.headers["X-Correlation-ID"] == correlation_id
    resolved_report = resolved_response.json()
    assert resolved_report["status"] == "resolved"
    assert resolved_report["resolved_by"] == str(context["moderator_id"])
    assert resolved_report["resolved_at"] is not None
    assert resolved_report["updated_at"] != initial_updated_at
    assert resolved_report["updated_at"] == resolved_report["resolved_at"]


def test_foreign_report_access_returns_main_error_envelope_and_correlation_id(
    reports_context,
):
    context = reports_context
    created_response = _create_report(context)
    stranger_id = uuid4()
    context["auth_payload"]["sub"] = str(stranger_id)
    correlation_id = "s3-71-report-forbidden"

    response = client.get(
        f"/api/v1/reports/{created_response.json()['id']}",
        headers={"X-Correlation-ID": correlation_id},
    )

    assert response.status_code == 403
    assert set(response.json()) == {"error", "message"}
    assert response.json()["error"] == "HTTP Error"
    assert response.json()["message"] == (
        "No tienes permisos para consultar este reporte."
    )
    assert response.headers["X-Correlation-ID"] == correlation_id


def test_reports_require_authentication_when_token_is_missing(reports_context):
    app.dependency_overrides.clear()
    try:
        response = client.get(f"/api/v1/reports/{uuid4()}")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 401


def test_invalid_sub_is_rejected_before_get_queries_database(reports_context):
    context = reports_context
    context["database"].queries.clear()
    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": "not-a-uuid"}
    try:
        response = client.get(f"/api/v1/reports/{uuid4()}")
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 401
    assert context["database"].queries == []


def test_moderator_with_inactive_membership_cannot_resolve_report(reports_context):
    context = reports_context
    created_response = _create_report(context)
    context["auth_payload"]["sub"] = str(context["moderator_id"])
    _add_moderator_membership(context, membership_status="inactive")

    response = client.patch(
        f"/api/v1/reports/{created_response.json()['id']}/resolve",
        json={"resolution_reason": "Validación de moderación."},
    )

    assert response.status_code == 403
    assert context["database"].tables["resource_reports"][0]["status"] == "open"


def test_moderator_with_inactive_organization_cannot_resolve_report(reports_context):
    context = reports_context
    created_response = _create_report(context)
    context["auth_payload"]["sub"] = str(context["moderator_id"])
    _add_moderator_membership(context, organization_status="inactive")

    response = client.patch(
        f"/api/v1/reports/{created_response.json()['id']}/resolve",
        json={"resolution_reason": "Validación de moderación."},
    )

    assert response.status_code == 403
    assert context["database"].tables["resource_reports"][0]["status"] == "open"


def test_moderator_cannot_resolve_their_own_report(reports_context):
    context = reports_context
    context["auth_payload"]["sub"] = str(context["moderator_id"])
    _add_moderator_membership(context)
    created_response = _create_report(context)
    report_id = created_response.json()["id"]

    response = client.patch(
        f"/api/v1/reports/{report_id}/resolve",
        json={"resolution_reason": "No corresponde."},
    )

    assert response.status_code == 403
    stored_report = context["database"].tables["resource_reports"][0]
    assert stored_report["status"] == "open"
    assert stored_report["reported_by"] == str(context["moderator_id"])
    assert stored_report["resolved_by"] is None


@pytest.mark.parametrize("resource_type", ["lake", "station"])
def test_create_report_returns_404_for_missing_resource(reports_context, resource_type):
    response = _create_report(
        context=reports_context,
        resource_type=resource_type,
        resource_id=uuid4(),
    )

    assert response.status_code == 404


def test_get_report_returns_404_for_missing_report(reports_context):
    response = client.get(f"/api/v1/reports/{uuid4()}")

    assert response.status_code == 404


def test_resolve_report_returns_404_for_missing_report(reports_context):
    context = reports_context
    context["auth_payload"]["sub"] = str(context["moderator_id"])
    _add_moderator_membership(context)

    response = client.patch(
        f"/api/v1/reports/{uuid4()}/resolve",
        json={"resolution_reason": "Validación de moderación."},
    )

    assert response.status_code == 404


def test_resolve_report_returns_409_when_already_resolved(reports_context):
    context = reports_context
    created_response = _create_report(context)
    stored_report = context["database"].tables["resource_reports"][0]
    stored_report.update(
        {
            "status": "resolved",
            "resolution_reason": "Ya resuelto.",
            "resolved_by": str(context["moderator_id"]),
            "resolved_at": CREATED_AT,
        }
    )
    context["auth_payload"]["sub"] = str(context["moderator_id"])
    _add_moderator_membership(context)

    response = client.patch(
        f"/api/v1/reports/{created_response.json()['id']}/resolve",
        json={"resolution_reason": "Segundo intento."},
    )

    assert response.status_code == 409
    assert stored_report["resolution_reason"] == "Ya resuelto."


@pytest.mark.parametrize("reason", ["   ", "\t \n"])
def test_create_report_rejects_blank_reason(reports_context, reason):
    context = reports_context
    response = client.post(
        "/api/v1/reports",
        json={
            "resource_type": "lake",
            "resource_id": str(context["lake_id"]),
            "reason": reason,
        },
    )

    assert response.status_code == 422


@pytest.mark.parametrize("extra_field", ["status", "reported_by", "resolved_by"])
def test_create_report_rejects_extra_fields(reports_context, extra_field):
    context = reports_context
    response = _create_report(
        context,
        **{extra_field: str(context["reporter_id"])},
    )

    assert response.status_code == 422


def test_resolution_rejects_blank_reason(reports_context):
    context = reports_context
    created_response = _create_report(context)
    context["auth_payload"]["sub"] = str(context["moderator_id"])
    _add_moderator_membership(context)

    response = client.patch(
        f"/api/v1/reports/{created_response.json()['id']}/resolve",
        json={"resolution_reason": "   "},
    )

    assert response.status_code == 422


@pytest.mark.parametrize("extra_field", ["status", "reported_by", "resolved_by"])
def test_resolution_rejects_extra_fields(reports_context, extra_field):
    context = reports_context
    created_response = _create_report(context)
    context["auth_payload"]["sub"] = str(context["moderator_id"])
    _add_moderator_membership(context)

    response = client.patch(
        f"/api/v1/reports/{created_response.json()['id']}/resolve",
        json={
            "resolution_reason": "Resolución válida.",
            extra_field: str(context["moderator_id"]),
        },
    )

    assert response.status_code == 422


def test_reports_return_503_when_database_is_unavailable(
    reports_context, monkeypatch
):
    monkeypatch.setattr(controller_reports, "supabase", None)
    response = client.post(
        "/api/v1/reports",
        json={
            "resource_type": "lake",
            "resource_id": str(reports_context["lake_id"]),
            "reason": "Reporte válido.",
        },
    )

    assert response.status_code == 503
