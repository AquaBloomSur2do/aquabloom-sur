"""Pruebas de integración contra PostgreSQL real para organizaciones y dashboard."""

from __future__ import annotations

from uuid import uuid4

import pytest

from apps.api.app.core import database
from apps.api.app.core.auth import create_access_token
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)


def _assert_correlation(response) -> dict:
    body = response.json()
    assert "x-correlation-id" in response.headers
    assert response.headers["x-correlation-id"] == body["correlation_id"]
    return body


# --- GET /api/v1/organizations/ ---


def test_list_user_organizations_returns_all_statuses_ordered(
    api_client, create_pg_user, create_pg_organization
) -> None:
    tag = uuid4().hex[:8]
    user = create_pg_user()
    org_alpha = create_pg_organization(
        name=f"Alpha Org {tag}",
        status="active",
        members=[(user, "admin", "active")],
    )
    org_beta = create_pg_organization(
        name=f"Beta Org {tag}",
        status="active",
        members=[(user, "member", "inactive")],
    )
    org_gamma = create_pg_organization(
        name=f"Gamma Org {tag}",
        status="inactive",
        members=[(user, "member", "active")],
    )

    response = api_client.get("/api/v1/organizations/", headers=user["headers"])
    assert response.status_code == 200
    body = response.json()
    assert body == [
        {"id": str(org_alpha["id"]), "name": org_alpha["name"], "role": "admin"},
        {"id": str(org_beta["id"]), "name": org_beta["name"], "role": "member"},
        {"id": str(org_gamma["id"]), "name": org_gamma["name"], "role": "member"},
    ]
    assert_response_matches_openapi(
        api_client, "/api/v1/organizations/", "get", 200, body
    )


def test_list_user_organizations_excludes_other_users_orgs(
    api_client, create_pg_user, create_pg_organization
) -> None:
    user_a = create_pg_user()
    user_b = create_pg_user()
    org_a = create_pg_organization(members=[(user_a, "member")])
    create_pg_organization(members=[(user_b, "admin")])

    response = api_client.get("/api/v1/organizations/", headers=user_a["headers"])
    assert response.status_code == 200
    body = response.json()
    assert [item["id"] for item in body] == [str(org_a["id"])]


def test_list_user_organizations_empty_for_user_without_memberships(
    api_client, create_pg_user
) -> None:
    user = create_pg_user()
    response = api_client.get("/api/v1/organizations/", headers=user["headers"])
    assert response.status_code == 200
    assert response.json() == []


def test_list_user_organizations_auth_errors(api_client, create_pg_user) -> None:
    resp_no_token = api_client.get("/api/v1/organizations/")
    assert resp_no_token.status_code == 401
    body_no_token = _assert_correlation(resp_no_token)
    assert body_no_token["error"] == "HTTP Error"

    resp_bad_token = api_client.get(
        "/api/v1/organizations/",
        headers={"Authorization": "Bearer token-alterado"},
    )
    assert resp_bad_token.status_code == 401
    body_bad_token = _assert_correlation(resp_bad_token)
    assert body_bad_token["error"] == "Unauthorized"

    inactive_user = create_pg_user(status="inactive")
    resp_inactive = api_client.get(
        "/api/v1/organizations/", headers=inactive_user["headers"]
    )
    assert resp_inactive.status_code == 401
    body_inactive = _assert_correlation(resp_inactive)
    assert body_inactive["error"] == "Unauthorized"
    assert body_inactive["details"]["code"] == "INACTIVE_USER"


# --- GET /api/v1/dashboard/summary ---


def test_dashboard_summary_lakes_delta(
    api_client, create_pg_user, create_pg_lake
) -> None:
    user = create_pg_user()
    before = api_client.get(
        "/api/v1/dashboard/summary", headers=user["headers"]
    ).json()

    create_pg_lake(status="active")
    create_pg_lake(status="active")
    create_pg_lake(status="inactive")

    response = api_client.get("/api/v1/dashboard/summary", headers=user["headers"])
    assert response.status_code == 200
    after = response.json()
    assert after["active_lakes_count"] == before["active_lakes_count"] + 2
    assert_response_matches_openapi(
        api_client, "/api/v1/dashboard/summary", "get", 200, after
    )


def test_dashboard_summary_stations_delta(
    api_client, create_pg_user, create_pg_lake, create_pg_station
) -> None:
    user = create_pg_user()
    before = api_client.get(
        "/api/v1/dashboard/summary", headers=user["headers"]
    ).json()

    lake = create_pg_lake(status="active")
    create_pg_station(lake["id"])
    create_pg_station(lake["id"])
    inactive_station = create_pg_station(lake["id"])
    database.execute(
        "UPDATE public.stations SET status = 'inactive' WHERE id = %s",
        (inactive_station["id"],),
    )

    response = api_client.get("/api/v1/dashboard/summary", headers=user["headers"])
    assert response.status_code == 200
    after = response.json()
    assert after["active_stations_count"] == before["active_stations_count"] + 2


def test_dashboard_summary_ignores_active_stations_of_inactive_lakes(
    api_client, create_pg_user, create_pg_lake, create_pg_station
) -> None:
    user = create_pg_user()
    before = api_client.get(
        "/api/v1/dashboard/summary", headers=user["headers"]
    ).json()

    lake = create_pg_lake(status="active")
    create_pg_station(lake["id"])
    database.execute(
        "UPDATE public.lakes SET status = 'inactive' WHERE id = %s", (lake["id"],)
    )

    response = api_client.get("/api/v1/dashboard/summary", headers=user["headers"])
    assert response.status_code == 200
    after = response.json()
    assert after["active_stations_count"] == before["active_stations_count"]
    assert after["active_lakes_count"] == before["active_lakes_count"]


def test_dashboard_summary_non_admin_counts_only_effective_memberships(
    api_client, create_pg_user, create_pg_organization
) -> None:
    user = create_pg_user(role="investigador")
    create_pg_organization(status="active", members=[(user, "admin", "active")])
    create_pg_organization(status="active", members=[(user, "member", "inactive")])
    create_pg_organization(status="inactive", members=[(user, "member", "active")])

    response = api_client.get("/api/v1/dashboard/summary", headers=user["headers"])
    assert response.status_code == 200
    assert response.json()["visible_organizations_count"] == 1


def test_dashboard_summary_admin_counts_all_active_organizations_delta(
    api_client, create_pg_user, create_pg_organization
) -> None:
    admin = create_pg_user(role="administrador")
    before = api_client.get(
        "/api/v1/dashboard/summary", headers=admin["headers"]
    ).json()

    create_pg_organization(status="active")
    create_pg_organization(status="active")
    create_pg_organization(status="inactive")

    response = api_client.get("/api/v1/dashboard/summary", headers=admin["headers"])
    assert response.status_code == 200
    after = response.json()
    assert (
        after["visible_organizations_count"]
        == before["visible_organizations_count"] + 2
    )


def test_dashboard_summary_ignores_forged_admin_claim_in_token(
    api_client, create_pg_user, create_pg_organization
) -> None:
    auditor = create_pg_user(role="auditor")
    create_pg_organization(status="active", members=[(auditor, "member", "active")])
    # Otras organizaciones activas donde el auditor NO participa
    create_pg_organization(status="active")
    create_pg_organization(status="active")

    forged = create_access_token(auditor["id"], auditor["email"], "administrador")
    response = api_client.get(
        "/api/v1/dashboard/summary",
        headers={"Authorization": f"Bearer {forged}"},
    )
    assert response.status_code == 200
    assert response.json()["visible_organizations_count"] == 1


def test_dashboard_summary_reflects_role_downgrade_in_db_with_same_token(
    api_client, create_pg_user, create_pg_organization
) -> None:
    admin = create_pg_user(role="administrador")
    create_pg_organization(status="active")

    resp_as_admin = api_client.get(
        "/api/v1/dashboard/summary", headers=admin["headers"]
    )
    assert resp_as_admin.status_code == 200
    assert resp_as_admin.json()["visible_organizations_count"] >= 1

    database.execute(
        "UPDATE public.users SET role = 'auditor' WHERE id = %s",
        (admin["id"],),
    )

    resp_after_downgrade = api_client.get(
        "/api/v1/dashboard/summary", headers=admin["headers"]
    )
    assert resp_after_downgrade.status_code == 200
    assert resp_after_downgrade.json()["visible_organizations_count"] == 0


def test_dashboard_summary_auth_errors(api_client) -> None:
    resp_no_token = api_client.get("/api/v1/dashboard/summary")
    assert resp_no_token.status_code == 401
    body_no_token = _assert_correlation(resp_no_token)
    assert body_no_token["error"] == "HTTP Error"

    resp_bad_token = api_client.get(
        "/api/v1/dashboard/summary",
        headers={"Authorization": "Bearer token-alterado"},
    )
    assert resp_bad_token.status_code == 401
    body_bad_token = _assert_correlation(resp_bad_token)
    assert body_bad_token["error"] == "Unauthorized"


# --- GET /api/v1/dashboard/profiles ---


def test_dashboard_profiles_returns_ordered_profiles_with_exact_keys(
    api_client, create_pg_user
) -> None:
    tag = uuid4().hex[:8]
    user_zeta = create_pg_user(full_name=f"Zeta Pytest {tag}")
    user_alfa = create_pg_user(full_name=f"Alfa Pytest {tag}")

    response = api_client.get(
        "/api/v1/dashboard/profiles", headers=user_alfa["headers"]
    )
    assert response.status_code == 200
    body = response.json()
    assert_response_matches_openapi(
        api_client, "/api/v1/dashboard/profiles", "get", 200, body
    )

    for item in body:
        assert set(item.keys()) == {"id", "email", "name"}

    ids = [item["id"] for item in body]
    assert str(user_alfa["id"]) in ids
    assert str(user_zeta["id"]) in ids
    assert ids.index(str(user_alfa["id"])) < ids.index(str(user_zeta["id"]))


def test_dashboard_profiles_auth_error(api_client) -> None:
    response = api_client.get("/api/v1/dashboard/profiles")
    assert response.status_code == 401
    body = _assert_correlation(response)
    assert body["error"] == "HTTP Error"


# --- Base de datos caída (503) ---


def test_database_unavailable_returns_503(
    api_client, create_pg_user, restore_pg_pool
) -> None:
    user = create_pg_user()
    database.init_db_pool(
        "postgresql://nadie:nada@127.0.0.1:1/inexistente?connect_timeout=1",
        timeout=1,
    )

    response = api_client.get("/api/v1/dashboard/summary", headers=user["headers"])
    assert response.status_code == 503
    body = _assert_correlation(response)
    assert body["error"] == "ServiceUnavailable"
    assert "postgresql://" not in response.text


# --- GET /api/v1/dashboard/lake-activity ---


@pytest.fixture
def activity_cleanup(pg_cleanup):
    """Muestras y escenas creadas por la prueba; se borran antes que lagos y estaciones."""
    tracked: dict[str, list[str]] = {"samples": [], "scenes": []}
    yield tracked
    if tracked["samples"]:
        database.execute(
            "DELETE FROM public.samples WHERE id = ANY(%s::uuid[])",
            (tracked["samples"],),
        )
    if tracked["scenes"]:
        database.execute(
            "DELETE FROM satellite.scenes WHERE id = ANY(%s::uuid[])",
            (tracked["scenes"],),
        )


def _add_sample(activity_cleanup, station_id, hours_ago: int) -> None:
    row = database.fetch_one(
        """
        INSERT INTO public.samples (station_id, collected_at, value)
        VALUES (%s, now() - make_interval(hours => %s), 1.5)
        RETURNING id
        """,
        (station_id, hours_ago),
    )
    activity_cleanup["samples"].append(str(row["id"]))


def _add_scene(activity_cleanup, lake_id, hours_ago: int) -> None:
    row = database.fetch_one(
        """
        INSERT INTO satellite.scenes (lake_id, scene_identifier, acquisition_date, created_at)
        VALUES (%s, %s, current_date, now() - make_interval(hours => %s))
        RETURNING id
        """,
        (lake_id, f"S2_PYTEST_{uuid4().hex[:10]}", hours_ago),
    )
    activity_cleanup["scenes"].append(str(row["id"]))


def test_dashboard_lake_activity_orders_by_last_upload(
    api_client, create_pg_user, create_pg_lake, create_pg_station, activity_cleanup
) -> None:
    user = create_pg_user()
    with_sample = create_pg_lake()
    with_scene = create_pg_lake()
    without_records = create_pg_lake()
    inactive = create_pg_lake(status="inactive")

    station = create_pg_station(with_sample["id"])
    inactive_station = create_pg_station(with_sample["id"])
    database.execute(
        "UPDATE public.stations SET status = 'inactive' WHERE id = %s",
        (inactive_station["id"],),
    )
    _add_sample(activity_cleanup, station["id"], hours_ago=48)
    _add_sample(activity_cleanup, station["id"], hours_ago=24)  # la más reciente manda
    _add_scene(activity_cleanup, with_scene["id"], hours_ago=1)
    _add_scene(activity_cleanup, inactive["id"], hours_ago=0)  # lago inactivo: fuera

    response = api_client.get(
        "/api/v1/dashboard/lake-activity", params={"limit": 50}, headers=user["headers"]
    )

    assert response.status_code == 200
    assert_response_matches_openapi(
        api_client, "/api/v1/dashboard/lake-activity", "get", 200, response.json()
    )
    items = {item["id"]: item for item in response.json()}
    order = [item["id"] for item in response.json()]
    assert str(inactive["id"]) not in items
    assert order.index(str(with_scene["id"])) < order.index(str(with_sample["id"]))
    assert order.index(str(with_sample["id"])) < order.index(str(without_records["id"]))

    assert items[str(with_scene["id"])]["last_activity_source"] == "scene"
    sample_item = items[str(with_sample["id"])]
    assert sample_item["last_activity_source"] == "sample"
    assert sample_item["active_stations_count"] == 1
    assert sample_item["name"] == with_sample["name"]
    assert sample_item["region"] == with_sample["region"]
    assert items[str(without_records["id"])]["last_activity_at"] is None
    assert items[str(without_records["id"])]["last_activity_source"] is None


def test_dashboard_lake_activity_respects_limit(
    api_client, create_pg_user, create_pg_lake, activity_cleanup
) -> None:
    user = create_pg_user()
    for _ in range(3):
        _add_scene(activity_cleanup, create_pg_lake()["id"], hours_ago=0)

    response = api_client.get(
        "/api/v1/dashboard/lake-activity", params={"limit": 2}, headers=user["headers"]
    )
    assert response.status_code == 200
    assert len(response.json()) == 2


def test_dashboard_lake_activity_auth_and_validation(
    api_client, create_pg_user
) -> None:
    missing = api_client.get("/api/v1/dashboard/lake-activity")
    assert missing.status_code == 401
    _assert_correlation(missing)

    user = create_pg_user()
    for bad_limit in (0, 51):
        response = api_client.get(
            "/api/v1/dashboard/lake-activity",
            params={"limit": bad_limit},
            headers=user["headers"],
        )
        assert response.status_code == 422
        _assert_correlation(response)
