from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status

from apps.api.app.domains.library.model_library import (
    fetch_active_memberships,
    fetch_library_resource,
    fetch_library_version,
    insert_library_publication_event,
    publish_approved_library_version,
)


def publish_library_version_service(client, version_id: UUID, actor_id: UUID) -> dict:
    try:
        version = fetch_library_version(client, str(version_id))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo consultar la versión de biblioteca.",
        ) from exc

    if version is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La versión de biblioteca no existe.",
        )

    if version.get("status") != "approved":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Solo se pueden publicar versiones aprobadas.",
        )

    try:
        resource = fetch_library_resource(client, version["resource_id"])
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo consultar el recurso de biblioteca.",
        ) from exc

    if resource is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="El recurso de biblioteca no existe.",
        )

    organization_id = str(resource["owner_organization_id"])
    try:
        memberships = fetch_active_memberships(client, str(actor_id), organization_id)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo comprobar la membresía de biblioteca.",
        ) from exc

    if not any(
        str(membership.get("role", "")).strip().lower() == "org_admin"
        for membership in memberships
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permisos para publicar esta versión.",
        )

    try:
        updated_versions = publish_approved_library_version(client, str(version_id))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo publicar la versión de biblioteca.",
        ) from exc

    if not updated_versions:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La versión cambió antes de poder publicarse.",
        )

    event_date = datetime.now(UTC)
    event = {
        "actor": str(actor_id),
        "action": "publish",
        "resource_type": "library_resource_version",
        "resource_id": str(version_id),
        "event_date": event_date.isoformat(),
        "organization_id": organization_id,
        "metadata": {"version": version["version"]},
    }

    try:
        insert_library_publication_event(client, event)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="La versión se publicó, pero no se pudo registrar su auditoría.",
        ) from exc

    return {
        "version_id": version_id,
        "actor": actor_id,
        "event_date": event_date,
        "version": version["version"],
        "operation": "publish",
        "status": "published",
    }
