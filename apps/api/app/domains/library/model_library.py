"""Capa de modelo/entorno del subdominio de biblioteca en Core (S3-04)."""

from __future__ import annotations

from dataclasses import dataclass

from apps.api.app.core.config import Settings, settings

LIBRARY_RESOURCES_TABLE = "library_resources"


@dataclass(frozen=True, slots=True)
class LibraryEnvironmentSnapshot:
    """Instantánea inmutable de la configuración de entorno del módulo."""

    enabled: bool
    environment: str


def get_library_environment_snapshot(
    config: Settings | None = None,
) -> LibraryEnvironmentSnapshot:
    """Lee el estado de habilitación y ambiente sin exponer credenciales."""
    active_config = settings if config is None else config
    return LibraryEnvironmentSnapshot(
        enabled=bool(active_config.library_module_enabled),
        environment=active_config.environment,
    )


def fetch_library_version(client, version_id: str) -> dict | None:
    rows = (
        client.schema("library")
        .table("resource_versions")
        .select("id, resource_id, version, status")
        .eq("id", version_id)
        .limit(1)
        .execute()
        .data
    )
    return rows[0] if rows else None


def fetch_library_resource(client, resource_id: str) -> dict | None:
    rows = (
        client.schema("library")
        .table("resources")
        .select("id, owner_organization_id")
        .eq("id", resource_id)
        .limit(1)
        .execute()
        .data
    )
    return rows[0] if rows else None


def fetch_active_memberships(
    client, user_id: str, organization_id: str
) -> list[dict]:
    response = (
        client.table("memberships")
        .select("role")
        .eq("user_id", user_id)
        .eq("organization_id", organization_id)
        .eq("status", "active")
        .execute()
    )
    return response.data or []


def publish_approved_library_version(client, version_id: str) -> list[dict]:
    response = (
        client.schema("library")
        .table("resource_versions")
        .update({"status": "published"})
        .eq("id", version_id)
        .eq("status", "approved")
        .execute()
    )
    return response.data or []


def insert_library_publication_event(client, event: dict) -> None:
    client.table("audit_events").insert(event).execute()
