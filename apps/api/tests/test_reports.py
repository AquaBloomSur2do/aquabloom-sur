"""Reportes privados de recursos (S3-71 / S3-63 · AQU-401).

Se ejecutan contra la `app` real de `apps/api/app/main.py` (handlers de error,
middleware de correlación y OpenAPI reales) con un Supabase en memoria.
"""

from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.domains.reports import controller_reports
from apps.api.app.domains.reports.model_reports import REPORT_COLUMNS, REPORT_SELECT
from apps.api.app.domains.reports.schemas_reports import ResourceReportResponse
from apps.api.app.main import app
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

CORRELATION_ID = "s3-63-reports"
UNKNOWN_REPORT_ID = "00000000-0000-4000-8000-000000000404"
NOT_FOUND_BODY = {"error": "Not Found", "message": "El reporte no existe."}


def _without_correlation_id(response) -> dict:
    """Cuerpo de error sin `correlation_id`, verificando que coincide con el header."""
    body = response.json()
    assert body.pop("correlation_id") == response.headers["X-Correlation-ID"]
    return body


class FakeQuery:
    def __init__(self, database, table_name):
        self.database = database
        self.table_name = table_name
        self.selected = None
        self.filters = {}
        self.in_filters = {}
        self.order_by = None
        self.row_range = None
        self.insert_payload = None
        self.update_payload = None

    def select(self, columns="*", *_args, **_kwargs):
        self.selected = columns
        return self

    def eq(self, field, value):
        self.filters[field] = str(value)
        return self

    def in_(self, field, values):
        self.in_filters[field] = {str(value) for value in values}
        return self

    def order(self, field, *, desc=False):
        self.order_by = (field, desc)
        return self

    def range(self, start, end):
        self.row_range = (start, end)
        return self

    def limit(self, _count):
        return self

    def insert(self, payload):
        self.insert_payload = payload
        return self

    def update(self, payload):
        self.update_payload = payload
        return self

    def execute(self):
        self.database.executed.append(self)
        if self.database.fail_with is not None:
            raise self.database.fail_with

        rows = self.database.tables.setdefault(self.table_name, [])
        if self.insert_payload is not None:
            row = {
                **self.insert_payload,
                "id": str(uuid4()),
                "created_at": "2026-11-27T12:00:00+00:00",
                "updated_at": "2026-11-27T12:00:00+00:00",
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
        if self.update_payload is not None:
            for row in matches:
                row.update(self.update_payload)
            return SimpleNamespace(data=[row.copy() for row in matches])
        if self.order_by is not None:
            field, desc = self.order_by
            matches.sort(key=lambda row: str(row.get(field)), reverse=desc)
        if self.row_range is not None:
            start, end = self.row_range
            matches = matches[start : end + 1]
        return SimpleNamespace(data=[row.copy() for row in matches])


class FakeSupabase:
    def __init__(self):
        self.tables = {
            "lakes": [],
            "stations": [],
            "resource_reports": [],
            "memberships": [],
            "organizations": [],
        }
        self.executed = []
        self.fail_with = None

    def table(self, table_name):
        return FakeQuery(self, table_name)

    def queries(self, table_name):
        return [query for query in self.executed if query.table_name == table_name]


@pytest.fixture
def ctx(monkeypatch):
    database = FakeSupabase()
    org_a, org_b = str(uuid4()), str(uuid4())
    people = {name: uuid4() for name in ("reporter", "moderator", "outsider", "foreign_admin")}
    lake_id, station_id = uuid4(), uuid4()

    database.tables["lakes"].append({"id": str(lake_id)})
    database.tables["stations"].append({"id": str(station_id)})
    database.tables["organizations"] += [
        {"id": org_a, "status": "active"},
        {"id": org_b, "status": "active"},
    ]
    database.tables["memberships"] += [
        {"user_id": str(people["reporter"]), "organization_id": org_a, "role": "investigador", "status": "active"},
        {"user_id": str(people["moderator"]), "organization_id": org_a, "role": "supervisor", "status": "active"},
        {"user_id": str(people["outsider"]), "organization_id": org_b, "role": "investigador", "status": "active"},
        {"user_id": str(people["foreign_admin"]), "organization_id": org_b, "role": "administrador", "status": "active"},
    ]

    auth_payload = {"sub": str(people["reporter"]), "user_metadata": {"role": "investigador"}}
    monkeypatch.setattr(controller_reports, "supabase", database)
    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[verify_supabase_jwt] = lambda: auth_payload
    try:
        with TestClient(app) as test_client:
            yield SimpleNamespace(
                client=test_client,
                db=database,
                auth=auth_payload,
                org_a=org_a,
                org_b=org_b,
                lake_id=lake_id,
                station_id=station_id,
                **people,
            )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)


def act_as(ctx, user_id, role="investigador"):
    ctx.auth.clear()
    ctx.auth.update({"sub": str(user_id), "user_metadata": {"role": role}})


def create_private_report(ctx, **overrides):
    act_as(ctx, ctx.reporter)
    response = ctx.client.post(
        "/api/v1/reports",
        json={
            "resource_type": "lake",
            "resource_id": str(ctx.lake_id),
            "reason": "Información privada del reporte",
            "details": "Detalle sensible que no debe filtrarse.",
            **overrides,
        },
    )
    assert response.status_code == 201
    return response.json()


def get(ctx, path, **params):
    return ctx.client.get(path, params=params, headers={"X-Correlation-ID": CORRELATION_ID})


def assert_hidden(ctx, report):
    """La cuenta actual no ve el reporte privado ni en listado ni en detalle."""
    listed = get(ctx, "/api/v1/reports")
    assert listed.status_code == 200
    assert report["id"] not in [item["id"] for item in listed.json()]

    detail = get(ctx, f"/api/v1/reports/{report['id']}")
    assert detail.status_code == 404
    assert _without_correlation_id(detail) == NOT_FOUND_BODY
    assert detail.headers["X-Correlation-ID"] == CORRELATION_ID
    for sensitive in (report["reason"], "Detalle sensible", "reported_by", str(ctx.reporter)):
        assert sensitive not in detail.text


# --- Criterio de aceptación: informe privado oculto a cuenta ajena -------------


def test_private_report_is_hidden_from_unrelated_account_in_list_and_detail(ctx):
    private_report = create_private_report(ctx)
    outsider_report_id = str(uuid4())
    ctx.db.tables["resource_reports"].append(
        {
            "id": outsider_report_id,
            "resource_type": "station",
            "resource_id": str(ctx.station_id),
            "reported_by": str(ctx.outsider),
            "reason": "Reporte propio de la cuenta ajena",
            "details": None,
            "status": "open",
            "resolution_reason": None,
            "resolved_by": None,
            "resolved_at": None,
            "created_at": "2026-11-27T13:00:00+00:00",
            "updated_at": "2026-11-27T13:00:00+00:00",
        }
    )

    act_as(ctx, ctx.outsider)
    assert [item["id"] for item in get(ctx, "/api/v1/reports").json()] == [outsider_report_id]
    assert_hidden(ctx, private_report)
    assert get(ctx, f"/api/v1/reports/{outsider_report_id}").status_code == 200

    act_as(ctx, ctx.reporter)
    assert [item["id"] for item in get(ctx, "/api/v1/reports").json()] == [private_report["id"]]
    assert get(ctx, f"/api/v1/reports/{private_report['id']}").status_code == 200


def test_unrelated_account_without_own_reports_lists_empty(ctx):
    create_private_report(ctx)
    act_as(ctx, ctx.outsider)

    response = get(ctx, "/api/v1/reports")

    assert response.status_code == 200
    assert response.json() == []
    assert response.headers["X-Correlation-ID"] == CORRELATION_ID


def test_hidden_and_missing_reports_are_indistinguishable(ctx):
    private_report = create_private_report(ctx)
    act_as(ctx, ctx.outsider)

    hidden = get(ctx, f"/api/v1/reports/{private_report['id']}")
    missing = get(ctx, f"/api/v1/reports/{uuid4()}")

    assert hidden.status_code == missing.status_code == 404
    assert (
        _without_correlation_id(hidden)
        == _without_correlation_id(missing)
        == NOT_FOUND_BODY
    )


# --- RF-04: moderación validada en BD, no en claims del JWT ------------------------


def test_forged_supervisor_claim_without_membership_cannot_see_foreign_report(ctx):
    private_report = create_private_report(ctx)
    impostor = uuid4()  # sin ninguna membresía en BD
    act_as(ctx, impostor, role="supervisor")

    assert get(ctx, "/api/v1/reports").json() == []
    assert_hidden(ctx, private_report)


def test_moderator_with_inactive_membership_cannot_see_foreign_report(ctx):
    private_report = create_private_report(ctx)
    for membership in ctx.db.tables["memberships"]:
        if membership["user_id"] == str(ctx.moderator):
            membership["status"] = "inactive"
    act_as(ctx, ctx.moderator, role="supervisor")

    assert_hidden(ctx, private_report)


def test_moderator_of_inactive_organization_cannot_see_foreign_report(ctx):
    private_report = create_private_report(ctx)
    for organization in ctx.db.tables["organizations"]:
        if organization["id"] == ctx.org_a:
            organization["status"] = "inactive"
    act_as(ctx, ctx.moderator, role="supervisor")

    assert_hidden(ctx, private_report)


def test_admin_of_another_organization_has_no_global_access(ctx):
    private_report = create_private_report(ctx)
    act_as(ctx, ctx.foreign_admin, role="administrador")

    assert_hidden(ctx, private_report)
    resolve = ctx.client.patch(
        f"/api/v1/reports/{private_report['id']}/resolve",
        json={"resolution_reason": "Intento fuera de alcance."},
    )
    assert resolve.status_code == 404
    assert ctx.db.tables["resource_reports"][0]["status"] == "open"


def test_moderator_of_reporter_organization_lists_reads_and_resolves(ctx):
    private_report = create_private_report(ctx)
    act_as(ctx, ctx.moderator, role="supervisor")

    listed = get(ctx, "/api/v1/reports")
    assert private_report["id"] in [item["id"] for item in listed.json()]
    detail = get(ctx, f"/api/v1/reports/{private_report['id']}")
    assert detail.status_code == 200
    assert detail.json()["reported_by"] == str(ctx.reporter)

    resolved = ctx.client.patch(
        f"/api/v1/reports/{private_report['id']}/resolve",
        json={"resolution_reason": "Reporte verificado y corregido."},
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolved_by"] == str(ctx.moderator)

    act_as(ctx, ctx.reporter)
    traced = get(ctx, f"/api/v1/reports/{private_report['id']}").json()
    assert traced["resolution_reason"] == "Reporte verificado y corregido."


def test_reporter_with_forged_claim_cannot_resolve_own_report(ctx):
    private_report = create_private_report(ctx)
    act_as(ctx, ctx.reporter, role="supervisor")

    response = ctx.client.patch(
        f"/api/v1/reports/{private_report['id']}/resolve",
        json={"resolution_reason": "No corresponde."},
    )

    assert response.status_code == 403
    assert _without_correlation_id(response) == {
        "error": "Forbidden",
        "message": "Solo un moderador puede resolver reportes.",
    }
    stored = ctx.db.tables["resource_reports"][0]
    assert (stored["status"], stored["resolved_by"], stored["resolution_reason"]) == ("open", None, None)


# --- 401 antes de consultar la base de datos ---------------------------------------


@pytest.mark.parametrize(
    "payload", [{}, {"sub": None}, {"sub": "no-es-uuid"}], ids=["sin-sub", "sub-nulo", "sub-invalido"]
)
@pytest.mark.parametrize(
    "path", ["/api/v1/reports", f"/api/v1/reports/{UNKNOWN_REPORT_ID}"], ids=["listado", "detalle"]
)
def test_missing_or_invalid_subject_returns_401_without_querying_database(ctx, payload, path):
    ctx.auth.clear()
    ctx.auth.update(payload)

    response = get(ctx, path)

    assert response.status_code == 401
    assert _without_correlation_id(response) == {
        "error": "Unauthorized",
        "message": "Token sin un identificador de usuario válido.",
    }
    assert response.headers["X-Correlation-ID"] == CORRELATION_ID
    assert ctx.db.executed == []


def test_invalid_subject_takes_precedence_over_unavailable_database(ctx, monkeypatch):
    monkeypatch.setattr(controller_reports, "supabase", None)
    ctx.auth.clear()

    assert get(ctx, f"/api/v1/reports/{uuid4()}").status_code == 401


@pytest.mark.parametrize(
    ("headers", "expected_error"),
    [({}, "Unauthorized"), ({"Authorization": "Bearer token-alterado"}, "Unauthorized")],
    ids=["sin-token", "token-alterado"],
)
def test_real_jwt_dependency_rejects_unauthenticated_requests(ctx, headers, expected_error):
    app.dependency_overrides.pop(verify_supabase_jwt)

    for path in ("/api/v1/reports", f"/api/v1/reports/{uuid4()}"):
        response = ctx.client.get(path, headers={**headers, "X-Correlation-ID": CORRELATION_ID})
        assert response.status_code == 401
        assert response.json()["error"] == expected_error
        assert response.headers["X-Correlation-ID"] == CORRELATION_ID
    assert ctx.db.executed == []


# --- 503 ---------------------------------------------------------------------------


def test_missing_database_client_returns_503(ctx, monkeypatch):
    monkeypatch.setattr(controller_reports, "supabase", None)

    for path in ("/api/v1/reports", f"/api/v1/reports/{uuid4()}"):
        response = get(ctx, path)
        assert response.status_code == 503
        assert _without_correlation_id(response) == {
            "error": "InternalServerError",
            "message": "Error interno del servidor.",
        }


@pytest.mark.parametrize(
    "failure",
    [
        APIError({"message": "relation secreta no existe", "code": "42P01"}),
        httpx.ConnectError("[Errno -2] secreta: Name or service not known"),
    ],
    ids=["postgrest", "red"],
)
def test_database_failure_is_translated_to_503_without_leaking_details(ctx, failure):
    ctx.db.fail_with = failure

    for path in ("/api/v1/reports", f"/api/v1/reports/{uuid4()}"):
        response = get(ctx, path)
        assert response.status_code == 503
        assert "secreta" not in response.text
        assert "42P01" not in response.text
        assert "Errno" not in response.text


# --- Consulta: columnas explícitas, orden y paginación ---------------------------


def test_list_selects_contract_columns_orders_by_created_at_desc_and_paginates(ctx):
    act_as(ctx, ctx.reporter)
    for day in ("01", "03", "02"):
        ctx.db.tables["resource_reports"].append(
            {
                "id": str(uuid4()),
                "resource_type": "lake",
                "resource_id": str(ctx.lake_id),
                "reported_by": str(ctx.reporter),
                "reason": f"Reporte del día {day}",
                "details": None,
                "status": "open",
                "resolution_reason": None,
                "resolved_by": None,
                "resolved_at": None,
                "created_at": f"2026-11-{day}T12:00:00+00:00",
                "updated_at": f"2026-11-{day}T12:00:00+00:00",
            }
        )

    first_page = get(ctx, "/api/v1/reports", limit=2, offset=0).json()
    second_page = get(ctx, "/api/v1/reports", limit=2, offset=2).json()

    assert [item["reason"] for item in first_page] == ["Reporte del día 03", "Reporte del día 02"]
    assert [item["reason"] for item in second_page] == ["Reporte del día 01"]
    list_query = ctx.db.queries("resource_reports")[-1]
    assert list_query.selected == REPORT_SELECT
    assert "*" not in list_query.selected
    assert list_query.order_by == ("created_at", True)
    assert list_query.row_range == (2, 3)


@pytest.mark.parametrize(
    "params", [{"limit": 0}, {"limit": 101}, {"offset": -1}], ids=["limit-0", "limit-101", "offset-negativo"]
)
def test_list_rejects_out_of_bounds_pagination(ctx, params):
    assert get(ctx, "/api/v1/reports", **params).status_code == 422


def test_report_columns_match_response_contract():
    assert set(REPORT_COLUMNS) == set(ResourceReportResponse.model_fields)


def test_create_rejects_unknown_fields(ctx):
    response = ctx.client.post(
        "/api/v1/reports",
        json={
            "resource_type": "lake",
            "resource_id": str(ctx.lake_id),
            "reason": "Motivo",
            "reported_by": str(uuid4()),
        },
    )
    assert response.status_code == 422
    assert ctx.db.tables["resource_reports"] == []


# --- Contrato OpenAPI ----------------------------------------------------------------


def test_reports_responses_match_openapi_contract(ctx):
    private_report = create_private_report(ctx)

    listed = get(ctx, "/api/v1/reports")
    detail = get(ctx, f"/api/v1/reports/{private_report['id']}")

    assert_response_matches_openapi(ctx.client, "/api/v1/reports", "get", 200, listed.json())
    assert_response_matches_openapi(
        ctx.client, "/api/v1/reports/{report_id}", "get", 200, detail.json()
    )
    openapi = ctx.client.get("/openapi.json").json()
    assert "Reports" in [tag["name"] for tag in openapi["tags"]]
    assert "404" in openapi["paths"]["/api/v1/reports/{report_id}"]["get"]["responses"]
    list_params = {param["name"] for param in openapi["paths"]["/api/v1/reports"]["get"]["parameters"]}
    assert {"limit", "offset"} <= list_params


# --- S3-64: sanitización (contenido literal, nunca ejecutado ni interpretado) -----

SCRIPT_PAYLOAD = "<script>alert('s3-64')</script> {{ 7 * 7 }}"
ACTIVE_MARKUP_PAYLOAD = (
    '<img src=x onerror="window.__s3_64=1">'
    '<iframe src="javascript:alert(1)"></iframe>'
    "<svg onload=alert('s3-64')></svg>"
)


def assert_json_response(response):
    content_type = response.headers["content-type"]
    assert content_type.startswith("application/json")
    assert "text/html" not in content_type


def test_report_html_and_code_payloads_are_returned_as_literal_json_text(ctx, tmp_path):
    execution_marker = tmp_path / "s3_64_code_executed"
    shell_marker = tmp_path / "s3_64_shell_executed"
    details = (
        f"{ACTIVE_MARKUP_PAYLOAD} "
        f"$(touch '{shell_marker}') `touch '{shell_marker}'` "
        f"__import__('pathlib').Path({str(execution_marker)!r}).write_text('x')"
    )

    created = ctx.client.post(
        "/api/v1/reports",
        json={
            "resource_type": "lake",
            "resource_id": str(ctx.lake_id),
            "reason": SCRIPT_PAYLOAD,
            "details": details,
        },
    )

    assert created.status_code == 201
    assert_json_response(created)
    report = created.json()
    assert (report["reason"], report["details"]) == (SCRIPT_PAYLOAD, details)
    assert "49" not in report["reason"]
    assert not execution_marker.exists()
    assert not shell_marker.exists()
    stored = ctx.db.tables["resource_reports"][0]
    assert (stored["reason"], stored["details"]) == (SCRIPT_PAYLOAD, details)

    detail = get(ctx, f"/api/v1/reports/{report['id']}")
    listed = get(ctx, "/api/v1/reports")
    for response in (detail, listed):
        assert response.status_code == 200
        assert_json_response(response)
    assert (detail.json()["reason"], detail.json()["details"]) == (SCRIPT_PAYLOAD, details)
    listed_by_id = {item["id"]: item for item in listed.json()}
    assert listed_by_id[report["id"]]["details"] == details

    # El moderador autorizado también recibe el texto literal.
    act_as(ctx, ctx.moderator, role="supervisor")
    moderated = get(ctx, f"/api/v1/reports/{report['id']}")
    assert moderated.status_code == 200
    assert moderated.json()["reason"] == SCRIPT_PAYLOAD


def test_resolution_reason_with_html_and_code_is_preserved_as_text(ctx):
    report = create_private_report(ctx, reason="Reporte para probar la resolución segura")
    resolution_reason = f"{ACTIVE_MARKUP_PAYLOAD} {{{{ 7 * 7 }}}} ${{7*7}} <%= 7*7 %>"

    act_as(ctx, ctx.moderator, role="supervisor")
    resolved = ctx.client.patch(
        f"/api/v1/reports/{report['id']}/resolve",
        json={"resolution_reason": resolution_reason},
    )

    assert resolved.status_code == 200
    assert_json_response(resolved)
    assert resolved.json()["resolution_reason"] == resolution_reason
    assert "49" not in resolved.json()["resolution_reason"]
    assert ctx.db.tables["resource_reports"][0]["resolution_reason"] == resolution_reason

    act_as(ctx, ctx.reporter)
    traced = get(ctx, f"/api/v1/reports/{report['id']}")
    assert traced.status_code == 200
    assert_json_response(traced)
    assert traced.json()["resolution_reason"] == resolution_reason


@pytest.mark.parametrize(
    "payload",
    [
        "'; DROP TABLE resource_reports; --",
        "${7*7} #{7*7} <%= 7*7 %> {{config}}",
        "../../../../etc/passwd",
        "&lt;script&gt;alert(1)&lt;/script&gt; &amp; &#x3C;b&#x3E;",
        "\u202eRTL\u202c y emoji \U0001f9ea \u00b7 \u00e1\u00e9\u00ed\u00f3\u00fa \u00f1",
    ],
    ids=["sql", "plantillas", "ruta", "entidades-html", "unicode"],
)
def test_report_reason_is_stored_and_returned_byte_for_byte(ctx, payload):
    created = create_private_report(ctx, reason=payload)

    detail = get(ctx, f"/api/v1/reports/{created['id']}")

    assert created["reason"] == payload
    assert detail.json()["reason"] == payload
    assert ctx.db.tables["resource_reports"][0]["reason"] == payload
    assert {row["id"] for row in ctx.db.tables["resource_reports"]} == {created["id"]}


def test_rejected_payload_is_answered_as_json_error_not_markup(ctx):
    response = ctx.client.post(
        "/api/v1/reports",
        json={
            "resource_type": "lake",
            "resource_id": str(ctx.lake_id),
            "reason": "<script>alert(1)</script>" + "x" * 2000,
        },
    )

    assert response.status_code == 422
    assert_json_response(response)
    assert response.json()["error"] == "Validation Error"
    assert ctx.db.tables["resource_reports"] == []


def test_hidden_report_with_active_markup_does_not_leak_payload(ctx):
    report = create_private_report(ctx, reason=SCRIPT_PAYLOAD, details=ACTIVE_MARKUP_PAYLOAD)
    act_as(ctx, ctx.outsider)

    detail = get(ctx, f"/api/v1/reports/{report['id']}")

    assert detail.status_code == 404
    assert_json_response(detail)
    assert "<script>" not in detail.text
    assert "onerror" not in detail.text
