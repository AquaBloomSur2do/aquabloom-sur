pytest_plugins = ("apps.api.tests.pg_fixtures",)

from uuid import uuid4

import psycopg
import pytest

from apps.api.app.core import database
from apps.api.app.core.auth import create_access_token
from apps.api.app.domains.identity import model_organizations
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

UNREACHABLE_DSN = "postgresql://nadie:nada@127.0.0.1:1/inexistente?connect_timeout=1"


def _assert_correlation(response) -> dict:
    body = response.json()
    assert "x-correlation-id" in response.headers
    assert response.headers["x-correlation-id"] == body["correlation_id"]
    return body


def _cleanup_org_audit(org_id: str) -> None:
    database.execute(
        """
        DELETE FROM public.audit_events
        WHERE resource_type = 'organization' AND resource_id = %s::uuid
        """,
        (org_id,),
    )


def test_create_organization_atomic_transaction_and_audit(
    api_client, pg_cleanup, create_pg_user
) -> None:
    admin = create_pg_user(role="administrador")
    identifier = f"org-pg-{uuid4().hex[:10]}"
    payload = {
        "name": "Organización Cuenca Sur",
        "identifier": identifier,
        "description": "Organización de monitoreo hídrico",
    }

    response = api_client.post(
        "/api/v1/organizations",
        json=payload,
        headers=admin["headers"],
    )
    assert response.status_code == 201
    body = response.json()
    org_id = body["id"]
    pg_cleanup.organization_ids.append(org_id)

    try:
        assert body["name"] == payload["name"]
        assert body["identifier"] == identifier
        assert body["description"] == payload["description"]
        assert body["status"] == "active"
        assert_response_matches_openapi(
            api_client, "/api/v1/organizations", "post", 201, body
        )

        org_row = database.fetch_one(
            "SELECT id, name, identifier, status FROM public.organizations WHERE id = %s",
            (org_id,),
        )
        assert org_row is not None
        assert org_row["status"] == "active"

        membership_row = database.fetch_one(
            """
            SELECT user_id, organization_id, role, status
            FROM public.memberships
            WHERE organization_id = %s AND user_id = %s
            """,
            (org_id, admin["id"]),
        )
        assert membership_row is not None
        assert membership_row["role"] == "admin"
        assert membership_row["status"] == "active"

        audit_row = database.fetch_one(
            """
            SELECT actor, action, resource_type, resource_id, organization_id, metadata
            FROM public.audit_events
            WHERE resource_type = 'organization' AND resource_id = %s
            """,
            (org_id,),
        )
        assert audit_row is not None
        assert str(audit_row["actor"]) == str(admin["id"])
        assert audit_row["action"] == "organization.created"
        assert str(audit_row["organization_id"]) == org_id
        assert audit_row["metadata"]["identifier"] == identifier
    finally:
        _cleanup_org_audit(org_id)


def test_create_organization_rolls_back_if_admin_membership_insert_fails() -> None:
    identifier = f"rollback-org-{uuid4().hex[:10]}"
    missing_user_id = uuid4()

    try:
        with pytest.raises(psycopg.errors.ForeignKeyViolation):
            model_organizations.create_organization_with_admin_and_audit(
                name="Organización revertida",
                identifier=identifier,
                description=None,
                creator_user_id=missing_user_id,
            )

        organization = database.fetch_one(
            "SELECT id FROM public.organizations WHERE identifier = %s",
            (identifier,),
        )
        assert organization is None

        audit_event = database.fetch_one(
            """
            SELECT id
            FROM public.audit_events
            WHERE metadata ->> 'identifier' = %s
            """,
            (identifier,),
        )
        assert audit_event is None
    finally:
        persisted_organization = database.fetch_one(
            "SELECT id FROM public.organizations WHERE identifier = %s",
            (identifier,),
        )
        if persisted_organization is not None:
            organization_id = str(persisted_organization["id"])
            _cleanup_org_audit(organization_id)
            database.execute(
                "DELETE FROM public.organizations WHERE id = %s",
                (organization_id,),
            )


def test_create_organization_duplicate_identifier_returns_409_and_rolls_back(
    api_client, pg_cleanup, create_pg_user
) -> None:
    admin_a = create_pg_user(role="administrador")
    admin_b = create_pg_user(role="administrador")
    identifier = f"dup-org-{uuid4().hex[:10]}"

    first = api_client.post(
        "/api/v1/organizations",
        json={"name": "Org Inicial", "identifier": identifier},
        headers=admin_a["headers"],
    )
    assert first.status_code == 201
    org_id = first.json()["id"]
    pg_cleanup.organization_ids.append(org_id)

    try:
        second = api_client.post(
            "/api/v1/organizations",
            json={"name": "Org Duplicada", "identifier": identifier},
            headers=admin_b["headers"],
        )
        assert second.status_code == 409
        body = _assert_correlation(second)
        assert "organizations_identifier_key" not in second.text

        b_membership = database.fetch_one(
            "SELECT id FROM public.memberships WHERE user_id = %s",
            (admin_b["id"],),
        )
        assert b_membership is None

        audit_count = database.fetch_one(
            """
            SELECT COUNT(*) AS total
            FROM public.audit_events
            WHERE resource_type = 'organization' AND resource_id = %s
            """,
            (org_id,),
        )
        assert audit_count["total"] == 1
        assert body["error"] == "HTTP Error"
    finally:
        _cleanup_org_audit(org_id)


def test_create_organization_uppercase_identifier_returns_422(
    api_client, create_pg_user
) -> None:
    admin = create_pg_user(role="administrador")
    response = api_client.post(
        "/api/v1/organizations",
        json={"name": "Org Mayúsculas", "identifier": "Con_Mayusculas"},
        headers=admin["headers"],
    )
    assert response.status_code == 422
    body = _assert_correlation(response)
    assert body["error"] == "Validation Error"


@pytest.mark.parametrize("non_admin_role", ["auditor", "investigador", "supervisor"])
def test_create_organization_requires_global_admin(
    api_client, create_pg_user, non_admin_role: str
) -> None:
    user = create_pg_user(role=non_admin_role)
    response = api_client.post(
        "/api/v1/organizations",
        json={"name": "Org No Autorizada", "identifier": f"no-auth-{uuid4().hex[:8]}"},
        headers=user["headers"],
    )
    assert response.status_code == 403
    _assert_correlation(response)


def test_create_organization_ignores_forged_admin_claim_in_jwt(
    api_client, create_pg_user
) -> None:
    auditor = create_pg_user(role="auditor")
    forged_token = create_access_token(auditor["id"], auditor["email"], "administrador")

    response = api_client.post(
        "/api/v1/organizations",
        json={"name": "Org Forged", "identifier": f"forged-{uuid4().hex[:8]}"},
        headers={"Authorization": f"Bearer {forged_token}"},
    )
    assert response.status_code == 403
    _assert_correlation(response)


def test_list_organization_profiles_requires_admin_and_orders_by_name(
    api_client, create_pg_user
) -> None:
    tag = uuid4().hex[:8]
    admin = create_pg_user(role="administrador", full_name=f"Admin {tag}")
    user_z = create_pg_user(role="investigador", full_name=f"Zeta Perfil {tag}")
    user_a = create_pg_user(role="auditor", full_name=f"Alfa Perfil {tag}")

    forbidden = api_client.get(
        "/api/v1/organizations/profiles", headers=user_a["headers"]
    )
    assert forbidden.status_code == 403
    _assert_correlation(forbidden)

    response = api_client.get(
        "/api/v1/organizations/profiles", headers=admin["headers"]
    )
    assert response.status_code == 200
    body = response.json()
    assert_response_matches_openapi(
        api_client, "/api/v1/organizations/profiles", "get", 200, body
    )
    for item in body:
        assert set(item.keys()) == {"id", "email", "name"}

    ids = [item["id"] for item in body]
    assert str(user_a["id"]) in ids
    assert str(user_z["id"]) in ids
    assert ids.index(str(user_a["id"])) < ids.index(str(user_z["id"]))


def test_list_organization_members_includes_inactive_and_profile_name(
    api_client, create_pg_user, create_pg_organization
) -> None:
    requester = create_pg_user(full_name="Ana Solicitante")
    inactive_member = create_pg_user(full_name="Bruno Inactivo")
    org = create_pg_organization(
        members=[
            (requester, "member", "active"),
            (inactive_member, "member", "inactive"),
        ]
    )

    response = api_client.get(
        f"/api/v1/organizations/{org['id']}/members",
        headers=requester["headers"],
    )
    assert response.status_code == 200
    body = response.json()
    assert_response_matches_openapi(
        api_client,
        "/api/v1/organizations/{organization_id}/members",
        "get",
        200,
        body,
    )

    by_user = {item["user_id"]: item for item in body}
    assert set(by_user.keys()) == {str(requester["id"]), str(inactive_member["id"])}
    assert by_user[str(requester["id"])]["full_name"] == "Ana Solicitante"
    assert by_user[str(requester["id"])]["status"] == "active"
    assert by_user[str(inactive_member["id"])]["full_name"] == "Bruno Inactivo"
    assert by_user[str(inactive_member["id"])]["status"] == "inactive"


def test_list_organization_members_404_and_403(
    api_client, create_pg_user, create_pg_organization
) -> None:
    outsider = create_pg_user(role="administrador")
    inactive_requester = create_pg_user()
    org = create_pg_organization(members=[(inactive_requester, "admin", "inactive")])

    not_found = api_client.get(
        f"/api/v1/organizations/{uuid4()}/members",
        headers=outsider["headers"],
    )
    assert not_found.status_code == 404
    _assert_correlation(not_found)

    forbidden_outsider = api_client.get(
        f"/api/v1/organizations/{org['id']}/members",
        headers=outsider["headers"],
    )
    assert forbidden_outsider.status_code == 403
    _assert_correlation(forbidden_outsider)

    forbidden_inactive = api_client.get(
        f"/api/v1/organizations/{org['id']}/members",
        headers=inactive_requester["headers"],
    )
    assert forbidden_inactive.status_code == 403
    _assert_correlation(forbidden_inactive)


def test_list_organization_members_inactive_organization_returns_403(
    api_client, create_pg_user, create_pg_organization
) -> None:
    member = create_pg_user()
    org = create_pg_organization(members=[(member, "member", "active")])
    database.execute(
        "UPDATE public.organizations SET status = 'inactive' WHERE id = %s",
        (org["id"],),
    )

    response = api_client.get(
        f"/api/v1/organizations/{org['id']}/members",
        headers=member["headers"],
    )
    assert response.status_code == 403
    _assert_correlation(response)


def test_add_organization_member_returns_200_and_validates_business_rules(
    api_client, create_pg_user, create_pg_organization
) -> None:
    org_admin = create_pg_user()
    new_member = create_pg_user()
    other_org_admin = create_pg_user()

    org = create_pg_organization(members=[(org_admin, "admin", "active")])
    create_pg_organization(members=[(other_org_admin, "admin", "active")])

    created = api_client.post(
        f"/api/v1/organizations/{org['id']}/members",
        json={"profile_id": str(new_member["id"]), "role": "member"},
        headers=org_admin["headers"],
    )
    assert created.status_code == 200
    created_body = created.json()
    assert created_body["organization_id"] == str(org["id"])
    assert created_body["user_id"] == str(new_member["id"])
    assert created_body["role"] == "member"
    assert created_body["status"] == "active"
    assert set(created_body) == {
        "id",
        "organization_id",
        "user_id",
        "role",
        "status",
        "created_at",
        "updated_at",
    }
    assert_response_matches_openapi(
        api_client,
        "/api/v1/organizations/{id}/members",
        "post",
        200,
        created_body,
    )

    missing_profile = api_client.post(
        f"/api/v1/organizations/{org['id']}/members",
        json={"profile_id": str(uuid4()), "role": "member"},
        headers=org_admin["headers"],
    )
    assert missing_profile.status_code == 404
    _assert_correlation(missing_profile)

    duplicate = api_client.post(
        f"/api/v1/organizations/{org['id']}/members",
        json={"profile_id": str(new_member["id"]), "role": "member"},
        headers=org_admin["headers"],
    )
    assert duplicate.status_code == 400
    _assert_correlation(duplicate)

    already_admin_elsewhere = api_client.post(
        f"/api/v1/organizations/{org['id']}/members",
        json={"profile_id": str(other_org_admin["id"]), "role": "admin"},
        headers=org_admin["headers"],
    )
    assert already_admin_elsewhere.status_code == 400
    _assert_correlation(already_admin_elsewhere)


def test_add_organization_member_invalid_path_uuid_returns_422_validation_error(
    api_client, create_pg_user, create_pg_organization
) -> None:
    org_admin = create_pg_user()
    target = create_pg_user()
    create_pg_organization(members=[(org_admin, "admin", "active")])

    response = api_client.post(
        "/api/v1/organizations/no-es-uuid/members",
        json={"profile_id": str(target["id"]), "role": "member"},
        headers=org_admin["headers"],
    )
    assert response.status_code == 422
    body = _assert_correlation(response)
    assert body["error"] == "Validation Error"
    assert body["details"][0]["loc"] == ["path", "id"]


def test_add_organization_member_invalid_role_returns_422(
    api_client, create_pg_user, create_pg_organization
) -> None:
    org_admin = create_pg_user()
    target = create_pg_user()
    org = create_pg_organization(members=[(org_admin, "admin", "active")])

    response = api_client.post(
        f"/api/v1/organizations/{org['id']}/members",
        json={"profile_id": str(target["id"]), "role": "owner"},
        headers=org_admin["headers"],
    )
    assert response.status_code == 422
    body = _assert_correlation(response)
    assert body["error"] == "Validation Error"


def test_add_organization_member_requires_org_admin_403(
    api_client, create_pg_user, create_pg_organization
) -> None:
    member_user = create_pg_user()
    other_admin = create_pg_user(role="administrador")
    target = create_pg_user()

    org_target = create_pg_organization(members=[(member_user, "member", "active")])
    org_other = create_pg_organization(members=[(other_admin, "admin", "active")])

    resp_member = api_client.post(
        f"/api/v1/organizations/{org_target['id']}/members",
        json={"profile_id": str(target["id"]), "role": "member"},
        headers=member_user["headers"],
    )
    assert resp_member.status_code == 403
    _assert_correlation(resp_member)

    resp_cross_org = api_client.post(
        f"/api/v1/organizations/{org_target['id']}/members",
        json={"profile_id": str(target["id"]), "role": "member"},
        headers={
            **other_admin["headers"],
            "X-Organization-ID": str(org_other["id"]),
        },
    )
    assert resp_cross_org.status_code == 403
    _assert_correlation(resp_cross_org)


def test_add_organization_member_rejects_revoked_session(
    api_client, create_pg_user, create_pg_session, create_pg_organization
) -> None:
    org_admin = create_pg_user()
    session = create_pg_session(org_admin)
    target = create_pg_user()
    org = create_pg_organization(members=[(org_admin, "admin", "active")])
    database.execute(
        "DELETE FROM public.auth_sessions WHERE id = %s",
        (session["id"],),
    )

    response = api_client.post(
        f"/api/v1/organizations/{org['id']}/members",
        json={"profile_id": str(target["id"]), "role": "member"},
        headers=session["headers"],
    )

    assert response.status_code == 401
    assert response.json()["details"] == {"code": "SESSION_REVOKED"}
    _assert_correlation(response)


def test_organizations_endpoints_require_authentication_401(
    api_client, create_pg_organization
) -> None:
    org = create_pg_organization()

    r1 = api_client.post(
        "/api/v1/organizations",
        json={"name": "Sin Token", "identifier": f"no-tok-{uuid4().hex[:8]}"},
    )
    assert r1.status_code == 401
    _assert_correlation(r1)

    r2 = api_client.get("/api/v1/organizations/profiles")
    assert r2.status_code == 401
    _assert_correlation(r2)

    r3 = api_client.get(f"/api/v1/organizations/{org['id']}/members")
    assert r3.status_code == 401
    _assert_correlation(r3)

    r4 = api_client.post(
        f"/api/v1/organizations/{org['id']}/members",
        json={"profile_id": str(uuid4()), "role": "member"},
    )
    assert r4.status_code == 401
    _assert_correlation(r4)


def test_create_organization_database_unavailable_returns_503(
    api_client, create_pg_user, restore_pg_pool
) -> None:
    admin = create_pg_user(role="administrador")
    database.init_db_pool(UNREACHABLE_DSN, timeout=1)

    response = api_client.post(
        "/api/v1/organizations",
        json={"name": "Org Sin BD", "identifier": f"no-db-{uuid4().hex[:8]}"},
        headers=admin["headers"],
    )
    assert response.status_code == 503
    body = _assert_correlation(response)
    assert body["error"] == "ServiceUnavailable"
    assert "postgresql://" not in response.text
