from uuid import UUID

from supabase import Client


def get_active_memberships(client: Client, user_id: UUID) -> list[dict]:
    """Return only active memberships belonging to active organizations."""
    response = (
        client.table("memberships")
        .select("id, role, status, organization:organizations!inner(id, name, status)")
        .eq("user_id", str(user_id))
        .eq("status", "active")
        .eq("organizations.status", "active")
        .execute()
    )
    return response.data or []


def get_active_organization_membership(
    client: Client, user_id: UUID, organization_id: UUID
) -> dict | None:
    response = (
        client.table("memberships")
        .select("organization_id, role, status, organizations!inner(id, status)")
        .eq("user_id", str(user_id))
        .eq("organization_id", str(organization_id))
        .eq("status", "active")
        .eq("organizations.status", "active")
        .limit(1)
        .execute()
    )
    rows = response.data or []
    return rows[0] if rows else None


def upsert_user_profile(client: Client, user_id: UUID, email: str | None) -> None:
    client.table("profiles").upsert(
        {"id": str(user_id), "email": email},
        on_conflict="id",
        ignore_duplicates=True,
    ).execute()
