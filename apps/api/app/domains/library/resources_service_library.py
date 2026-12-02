"""Reglas de recursos de biblioteca (`POST/GET /api/v1/library/resources`).

Alta (`POST`), en este orden:
1. Cuenta la escritura (`consume_attempt`, 429) ANTES de validar.
2. Autor de biblioteca en la organización del cuerpo (403 `forbidden`).
3. En UNA transacción: lago activo (400 `invalid_request`), límite de recursos del autor
   en esa organización (409 `version_conflict`, serializado con un bloqueo por autor),
   recurso + versión 1 en `draft` seleccionada, y el evento `resource_created` en
   `library.audit`. Si algo falla, no queda nada escrito.

Lectura: el detalle entrega la versión seleccionada si el usuario puede verla y, si no,
la publicada; el listado filtra la visibilidad en el SQL antes de paginar, con la misma
regla (`access_model_library.VISIBLE_VERSION_SQL`).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.library import access_service_library as access
from apps.api.app.domains.library import resources_model_library as model
from apps.api.app.domains.library.resources_schemas_library import ResourceInput

# El contrato fija un 409 por "límite de recursos" sin publicar el valor. Se limita por
# autor y organización; el valor se puede ajustar aquí sin cambiar el contrato.
MAX_RESOURCES_PER_OWNER = 100

RESOURCE_CREATED_ACTION = "resource_created"


def build_attribution(row: Mapping[str, Any]) -> str:
    """`Autor; Licencia; versión N; URL` (sin autor si no se declaró)."""
    parts = [row["author"]] if row.get("author") else []
    parts += [row["license"], f"versión {row['number']}", row["source_url"]]
    return "; ".join(parts)


def to_version_output(row: Mapping[str, Any]) -> dict[str, Any]:
    """Fila de `resources_model_library` → `VersionOutput`."""
    file_output = None
    if row.get("file_checksum") is not None:
        file_output = {
            "filename": row["file_filename"],
            "content_type": row["file_content_type"],
            "checksum": row["file_checksum"],
            "size": row["file_size"],
        }
    return {
        "title": row["title"],
        "author": row["author"],
        "resource_type": row["resource_type"],
        "license": row["license"],
        "source_url": row["source_url"],
        "lake_id": row["lake_id"],
        "visibility": row["visibility"],
        "description": row["description"],
        "id": row["id"],
        "resource_id": row["resource_id"],
        "number": row["number"],
        "revision": row["revision"],
        "status": row["status"],
        "organization_id": row["organization_id"],
        "owner_id": row["owner_id"],
        "selected_version_id": row["selected_version_id"],
        "published_version_id": row["published_version_id"],
        # La biblioteca nunca incorpora recursos al dataset oficial (RN-04).
        "is_official_dataset": False,
        "attribution": build_attribution(row),
        "created_by": row["created_by"],
        "created_at": row["created_at"],
        "published_by": row["published_by"],
        "published_at": row["published_at"],
        "file": file_output,
    }


def create_resource(
    payload: ResourceInput,
    *,
    principal: Mapping[str, Any],
    correlation_id: str,
) -> dict[str, Any]:
    actor = access.load_actor(principal)
    access.consume_library_write_attempt(actor.user_id)
    if not access.can_author(actor, payload.organization_id):
        raise access.LibraryForbiddenError(
            "No tienes permiso de autor de biblioteca en esta organización."
        )

    resource_id = uuid4()
    version_id = uuid4()
    with get_db_connection() as connection:
        if model.get_available_lake(connection, payload.lake_id) is None:
            raise access.LibraryInvalidRequestError("El lago no está disponible.")

        model.lock_owner_resources(
            connection, organization_id=payload.organization_id, owner_id=actor.user_id
        )
        owned = model.count_owner_resources(
            connection, organization_id=payload.organization_id, owner_id=actor.user_id
        )
        if owned >= MAX_RESOURCES_PER_OWNER:
            raise access.LibraryConflictError(
                f"Alcanzaste el límite de {MAX_RESOURCES_PER_OWNER} recursos en esta "
                "organización."
            )

        model.insert_resource(
            connection,
            resource_id=resource_id,
            organization_id=payload.organization_id,
            owner_id=actor.user_id,
            selected_version_id=version_id,
        )
        model.insert_version(
            connection,
            version_id=version_id,
            resource_id=resource_id,
            number=1,
            fields=payload.model_dump(exclude={"organization_id"}),
            created_by=actor.user_id,
        )
        model.insert_audit_event(
            connection,
            event_id=uuid4(),
            organization_id=payload.organization_id,
            resource_id=resource_id,
            version_id=version_id,
            actor_id=actor.user_id,
            action=RESOURCE_CREATED_ACTION,
            correlation_id=access.audit_correlation_uuid(correlation_id),
        )
        row = model.get_version_output(connection, version_id)
    return to_version_output(row)


def list_resources(
    *,
    principal: Mapping[str, Any],
    lake_id: UUID | None,
    limit: int,
    offset: int,
) -> dict[str, Any]:
    actor = access.load_actor(principal)
    params = {
        **actor.sql_params(),
        "lake_id": str(lake_id) if lake_id else None,
        "limit": limit,
        "offset": offset,
    }
    # Conteo y página en la misma transacción: `total` describe el mismo conjunto.
    with get_db_connection() as connection:
        total = model.count_visible_resources(connection, params)
        rows = model.list_visible_resources(connection, params) if total else []
    return {
        "items": [to_version_output(row) for row in rows],
        "total": total,
        "limit": limit,
        "offset": offset,
    }


def get_resource(resource_id: UUID, *, principal: Mapping[str, Any]) -> dict[str, Any]:
    actor = access.load_actor(principal)
    with get_db_connection() as connection:
        pointers = model.get_resource_pointers(connection, resource_id)
        if pointers is not None:
            for version_id in (
                pointers["selected_version_id"],
                pointers["published_version_id"],
            ):
                if version_id is None:
                    continue
                row = model.get_version_output(connection, version_id)
                if row is not None and access.can_read_version(
                    actor, access.VersionAccess.from_row(row)
                ):
                    return to_version_output(row)
    raise access.LibraryNotFoundError("El recurso no existe o no tienes acceso a él.")
