from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from apps.api.app.core import database
from apps.api.app.domains.library.access_service_library import (
    LIBRARY_WRITE_MAX_ATTEMPTS,
)

pytest_plugins = ("apps.api.tests.pg_fixtures",)

CUSTOM_CORRELATION_ID = "corr-aqu-497-moderation-test"


def _build_report(
    api_client,
    *,
    headers: dict[str, str],
    resource_id: UUID | str,
    version_id: UUID | str,
    reason: str = "Datos inconsistentes con la estación.",
    correlation_id: str | None = None,
):
    req_headers = dict(headers)
    if correlation_id is not None:
        req_headers["X-Correlation-ID"] = correlation_id
    return api_client.post(
        f"/api/v1/library/resources/{resource_id}/versions/{version_id}/reports",
        json={"reason": reason},
        headers=req_headers,
    )


def test_list_resource_audit_permissions_order_and_limit_100(
    api_client,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_library_resource,
):
    admin = create_pg_user(role="investigador")
    member = create_pg_user(role="investigador")
    outsider = create_pg_user(role="administrador")
    org = create_pg_organization(members=[(admin, "admin"), (member, "member")])
    lake = create_pg_lake(organization_id=org["id"])
    version = create_pg_library_resource(
        organization_id=org["id"],
        owner=member,
        lake_id=lake["id"],
        status="published",
        visibility="organization",
    )
    resource_id = version["resource_id"]

    assert (
        api_client.get(
            f"/api/v1/library/resources/{uuid4()}/audit", headers=admin["headers"]
        ).status_code
        == 404
    )
    assert (
        api_client.get(
            f"/api/v1/library/resources/{resource_id}/audit", headers=member["headers"]
        ).status_code
        == 403
    )
    assert (
        api_client.get(
            f"/api/v1/library/resources/{resource_id}/audit",
            headers=outsider["headers"],
        ).status_code
        == 403
    )

    base_time = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
    newest_id = None
    with database.get_db_connection() as connection:
        for index in range(105):
            audit_id = uuid4()
            newest_id = audit_id
            connection.execute(
                """
                INSERT INTO library.audit (
                    id, organization_id, resource_id, version_id,
                    actor_id, action, correlation_id, created_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    audit_id,
                    org["id"],
                    resource_id,
                    version["id"],
                    admin["id"],
                    f"synthetic_event_{index}",
                    uuid4(),
                    base_time + timedelta(seconds=index),
                ),
            )

    response = api_client.get(
        f"/api/v1/library/resources/{resource_id}/audit", headers=admin["headers"]
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 100
    assert items[0]["id"] == str(newest_id)
    assert items[0]["action"] == "synthetic_event_104"
    assert items[-1]["action"] == "synthetic_event_5"


def test_create_version_report_lifecycle_conflicts_and_visibility(
    api_client,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_library_resource,
    add_pg_library_version,
):
    owner = create_pg_user(role="investigador")
    reporter = create_pg_user(role="investigador")
    outsider = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(owner, "member"), (reporter, "member")])
    lake = create_pg_lake(organization_id=org["id"])

    org_published = create_pg_library_resource(
        organization_id=org["id"],
        owner=owner,
        lake_id=lake["id"],
        status="published",
        visibility="organization",
    )
    draft_version = add_pg_library_version(
        org_published["resource_id"],
        created_by=owner,
        lake_id=lake["id"],
        status="draft",
        visibility="organization",
        select=False,
    )
    private_published = create_pg_library_resource(
        organization_id=org["id"],
        owner=owner,
        lake_id=lake["id"],
        status="published",
        visibility="private",
    )

    assert (
        _build_report(
            api_client,
            headers=outsider["headers"],
            resource_id=org_published["resource_id"],
            version_id=org_published["id"],
        ).status_code
        == 404
    )
    assert (
        _build_report(
            api_client,
            headers=reporter["headers"],
            resource_id=private_published["resource_id"],
            version_id=private_published["id"],
        ).status_code
        == 404
    )

    # Un miembro sin visibilidad sobre el draft recibe 404
    assert (
        _build_report(
            api_client,
            headers=reporter["headers"],
            resource_id=org_published["resource_id"],
            version_id=draft_version["id"],
        ).status_code
        == 404
    )

    # Quien sí puede ver el draft (su propietario) recibe 409 version_conflict
    draft_resp = _build_report(
        api_client,
        headers=owner["headers"],
        resource_id=org_published["resource_id"],
        version_id=draft_version["id"],
    )
    assert draft_resp.status_code == 409
    assert draft_resp.json()["error"] == "version_conflict"

    ok_resp = _build_report(
        api_client,
        headers=reporter["headers"],
        resource_id=org_published["resource_id"],
        version_id=org_published["id"],
        reason="  Error en unidades de clorofila-a.  ",
        correlation_id=CUSTOM_CORRELATION_ID,
    )
    assert ok_resp.status_code == 201
    body = ok_resp.json()
    assert body["version_id"] == str(org_published["id"])
    assert body["reported_by"] == str(reporter["id"])
    assert body["reason"] == "Error en unidades de clorofila-a."
    assert body["status"] == "open"
    assert body["resolved_by"] is None
    assert body["resolution"] is None
    assert body["resolved_at"] is None

    audit_row = database.fetch_one(
        """
        SELECT action, actor_id, version_id, organization_id
        FROM library.audit
        WHERE resource_id = %s AND action = 'report_created'
        """,
        (org_published["resource_id"],),
    )
    assert audit_row is not None
    assert audit_row["actor_id"] == reporter["id"]
    assert audit_row["version_id"] == org_published["id"]
    assert audit_row["organization_id"] == org["id"]

    dup_resp = _build_report(
        api_client,
        headers=reporter["headers"],
        resource_id=org_published["resource_id"],
        version_id=org_published["id"],
        reason="Intento duplicado",
    )
    assert dup_resp.status_code == 409
    assert dup_resp.json()["error"] == "version_conflict"


def test_list_resource_reports_permissions_and_limit_100(
    api_client,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_library_resource,
):
    admin = create_pg_user(role="investigador")
    member = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(admin, "admin"), (member, "member")])
    lake = create_pg_lake(organization_id=org["id"])
    version = create_pg_library_resource(
        organization_id=org["id"],
        owner=member,
        lake_id=lake["id"],
        status="published",
        visibility="organization",
    )
    resource_id = version["resource_id"]

    assert (
        api_client.get(
            f"/api/v1/library/resources/{uuid4()}/reports", headers=admin["headers"]
        ).status_code
        == 404
    )
    assert (
        api_client.get(
            f"/api/v1/library/resources/{resource_id}/reports",
            headers=member["headers"],
        ).status_code
        == 403
    )

    base_time = datetime(2026, 11, 21, 10, 0, tzinfo=UTC)
    newest_report_id = None
    with database.get_db_connection() as connection:
        for index in range(105):
            report_id = uuid4()
            newest_report_id = report_id
            connection.execute(
                """
                INSERT INTO library.resource_reports (
                    id, version_id, reported_by, reason, status, created_at
                )
                VALUES (%s, %s, %s, %s, 'resolved', %s)
                """,
                (
                    report_id,
                    version["id"],
                    member["id"],
                    f"Reporte histórico {index}",
                    base_time + timedelta(seconds=index),
                ),
            )

    response = api_client.get(
        f"/api/v1/library/resources/{resource_id}/reports", headers=admin["headers"]
    )
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 100
    assert items[0]["id"] == str(newest_report_id)
    assert items[0]["reason"] == "Reporte histórico 104"


def test_resolve_report_mfa_permissions_audit_and_reopen_after_resolve(
    api_client,
    create_pg_user,
    create_pg_session,
    create_pg_organization,
    create_pg_lake,
    create_pg_library_resource,
):
    admin = create_pg_user(role="investigador")
    member = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(admin, "admin"), (member, "member")])
    lake = create_pg_lake(organization_id=org["id"])
    version = create_pg_library_resource(
        organization_id=org["id"],
        owner=member,
        lake_id=lake["id"],
        status="published",
        visibility="organization",
    )

    created = _build_report(
        api_client,
        headers=member["headers"],
        resource_id=version["resource_id"],
        version_id=version["id"],
        reason="Coordenadas invertidas en anexo.",
    )
    assert created.status_code == 201
    report_id = created.json()["id"]

    assert (
        api_client.post(
            f"/api/v1/library/resource-reports/{report_id}/resolve",
            json={"reason": "Intento sin sesión"},
            headers=admin["headers"],
        ).status_code
        == 401
    )
    no_mfa_session = create_pg_session(admin, mfa_verified=False)
    assert (
        api_client.post(
            f"/api/v1/library/resource-reports/{report_id}/resolve",
            json={"reason": "Intento sin MFA"},
            headers=no_mfa_session["headers"],
        ).status_code
        == 401
    )

    stale_mfa_session = create_pg_session(admin, mfa_verified=True)
    database.execute(
        "UPDATE public.auth_sessions SET created_at = now() - interval '10 minutes' WHERE id = %s",
        (stale_mfa_session["id"],),
    )
    assert (
        api_client.post(
            f"/api/v1/library/resource-reports/{report_id}/resolve",
            json={"reason": "MFA expirado"},
            headers=stale_mfa_session["headers"],
        ).status_code
        == 401
    )

    member_mfa_session = create_pg_session(member, mfa_verified=True)
    assert (
        api_client.post(
            f"/api/v1/library/resource-reports/{report_id}/resolve",
            json={"reason": "No soy admin"},
            headers=member_mfa_session["headers"],
        ).status_code
        == 403
    )

    admin_mfa_session = create_pg_session(admin, mfa_verified=True)
    assert (
        api_client.post(
            f"/api/v1/library/resource-reports/{uuid4()}/resolve",
            json={"reason": "No existe"},
            headers=admin_mfa_session["headers"],
        ).status_code
        == 404
    )

    resolved_resp = api_client.post(
        f"/api/v1/library/resource-reports/{report_id}/resolve",
        json={"reason": "Se corrigió la tabla de coordenadas."},
        headers=admin_mfa_session["headers"],
    )
    assert resolved_resp.status_code == 200
    resolved = resolved_resp.json()
    assert resolved["status"] == "resolved"
    assert resolved["resolved_by"] == str(admin["id"])
    assert resolved["resolution"] == "Se corrigió la tabla de coordenadas."
    assert resolved["resolved_at"] is not None

    audit_row = database.fetch_one(
        """
        SELECT action, actor_id, version_id
        FROM library.audit
        WHERE resource_id = %s AND action = 'report_resolved'
        """,
        (version["resource_id"],),
    )
    assert audit_row is not None
    assert audit_row["actor_id"] == admin["id"]
    assert audit_row["version_id"] == version["id"]

    again_resp = api_client.post(
        f"/api/v1/library/resource-reports/{report_id}/resolve",
        json={"reason": "Segundo intento"},
        headers=admin_mfa_session["headers"],
    )
    assert again_resp.status_code == 409
    assert again_resp.json()["error"] == "version_conflict"

    new_report = _build_report(
        api_client,
        headers=member["headers"],
        resource_id=version["resource_id"],
        version_id=version["id"],
        reason="Nuevo hallazgo tras la corrección.",
    )
    assert new_report.status_code == 201


def test_moderation_writes_rate_limit_and_legacy_reports_removed(
    api_client,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_library_resource,
):
    user = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(user, "admin")])
    lake = create_pg_lake(organization_id=org["id"])
    version = create_pg_library_resource(
        organization_id=org["id"],
        owner=user,
        lake_id=lake["id"],
        status="published",
        visibility="organization",
    )

    # `/api/v1/reports` ahora es de informes piloto (B3, AQU-498): la moderación vieja
    # ya no existe ahí. Su `resolve` desapareció y un reporte de moderación no se acepta.
    assert api_client.patch(
        f"/api/v1/reports/{uuid4()}/resolve",
        json={"resolution": "legacy"},
        headers=user["headers"],
    ).status_code in (404, 405)
    assert set(api_client.get("/api/v1/reports", headers=user["headers"]).json()) == {
        "items",
        "limit",
        "offset",
    }
    assert (
        api_client.post(
            "/api/v1/reports", json={"reason": "legacy"}, headers=user["headers"]
        ).status_code
        == 422
    )

    for _ in range(LIBRARY_WRITE_MAX_ATTEMPTS):
        resp = _build_report(
            api_client,
            headers=user["headers"],
            resource_id=version["resource_id"],
            version_id=uuid4(),
        )
        assert resp.status_code == 404

    limited = _build_report(
        api_client,
        headers=user["headers"],
        resource_id=version["resource_id"],
        version_id=version["id"],
    )
    assert limited.status_code == 429
    assert int(limited.headers["Retry-After"]) >= 1
