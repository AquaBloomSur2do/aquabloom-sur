from apps.api.app.core.auth import get_user_memberships
from apps.api.app.core.permissions import has_permission
from apps.api.app.domains.dashboard import model_dashboard


def get_summary(principal: dict) -> dict[str, int]:
    is_admin = has_permission(principal, "admin")
    counts = model_dashboard.count_summary(include_all_organizations=is_admin)
    if is_admin:
        visible_orgs = counts["visible_organizations_count"] or 0
    else:
        visible_orgs = len(get_user_memberships(principal["user_id"]))

    return {
        "active_lakes_count": counts["active_lakes_count"] or 0,
        "active_stations_count": counts["active_stations_count"] or 0,
        "visible_organizations_count": visible_orgs,
    }


def list_profiles() -> list[dict]:
    return model_dashboard.list_profiles()


def list_lake_activity(limit: int) -> list[dict]:
    return model_dashboard.list_lake_activity(limit)
