"""Reglas de versiones de biblioteca sobre PostgreSQL (`ENDPOINTS_API.md`, Biblioteca).

- `GET /resources/{resource_id}/versions`: versiones visibles (`VISIBLE_VERSION_SQL`)
  ordenadas por `number DESC`; 404 si el recurso no existe o no hay ninguna visible.
- `POST /resources/{resource_id}/versions`: cuenta el intento (429), bloquea el recurso
  (`FOR UPDATE`), exige al menos una versión visible (404), propietario + `can_author`
  (403), lago activo (400), máximo `MAX_VERSIONS_PER_RESOURCE = 50` (409), inserta versión
  `draft` con `revision = 1` y `number = max(number) + 1`, actualiza
  `selected_version_id` y audita `version_created`.
- `GET /resources/{resource_id}/versions/{version_id}`: 404 si no pertenece al recurso o
  `can_read_version` la oculta.
- `PATCH /resources/{resource_id}/versions/{version_id}`: cuenta el intento (429), toma
  la versión con `FOR UPDATE`, valida visibilidad (404), propietario + `can_author`
  (403), lago activo (400), estado en `{draft, rejected}` y `expected_revision` (409
  indicando qué falló), actualiza ficha con `revision + 1` manteniendo el estado y audita
  `version_updated`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.library import access_service_library as access
from apps.api.app.domains.library import resources_model_library as resources_model
from apps.api.app.domains.library import versions_model_library as model
from apps.api.app.domains.library.resources_service_library import to_version_output
from apps.api.app.domains.library.versions_schemas_library import (
    VersionEdit,
    VersionInput,
)

# Límite propio por recurso (el contrato fija 409 por límite sin publicar número).
MAX_VERSIONS_PER_RESOURCE = 50

VERSION_CREATED_ACTION = "version_created"
VERSION_UPDATED_ACTION = "version_updated"
EDITABLE_VERSION_STATUSES = frozenset({"draft", "rejected"})


def _require_owner_and_author(
    actor: access.LibraryActor, *, organization_id: UUID | str, owner_id: UUID | str
) -> None:
    if UUID(str(owner_id)) != actor.user_id or not access.can_author(
        actor, organization_id
    ):
        raise access.LibraryForbiddenError(
            "Solo el propietario con permiso de autor de biblioteca puede modificar "
            "versiones de este recurso."
        )


def list_versions(resource_id: UUID, *, principal: Mapping[str, Any]) -> dict[str, Any]:
    actor = access.load_actor(principal)
    with get_db_connection() as connection:
        rows = model.list_visible_versions(
            connection, resource_id=resource_id, params=actor.sql_params()
        )
    if not rows:
        raise access.LibraryNotFoundError(
            "El recurso no existe o no tiene versiones visibles."
        )
    return {"items": [to_version_output(row) for row in rows]}


def create_version(
    resource_id: UUID,
    payload: VersionInput,
    *,
    principal: Mapping[str, Any],
    correlation_id: str,
) -> dict[str, Any]:
    actor = access.load_actor(principal)
    access.consume_library_write_attempt(actor.user_id)

    version_id = uuid4()
    with get_db_connection() as connection:
        resource = model.lock_resource(connection, resource_id)
        if resource is None or not model.has_visible_version(
            connection, resource_id=resource_id, params=actor.sql_params()
        ):
            raise access.LibraryNotFoundError(
                "El recurso no existe o no tienes acceso a él."
            )

        _require_owner_and_author(
            actor,
            organization_id=resource["organization_id"],
            owner_id=resource["owner_id"],
        )

        if resources_model.get_available_lake(connection, payload.lake_id) is None:
            raise access.LibraryInvalidRequestError("El lago no está disponible.")

        total_versions, max_number = model.get_version_stats(connection, resource_id)
        if total_versions >= MAX_VERSIONS_PER_RESOURCE:
            raise access.LibraryConflictError(
                f"El recurso alcanzó el límite de {MAX_VERSIONS_PER_RESOURCE} "
                "versiones."
            )

        resources_model.insert_version(
            connection,
            version_id=version_id,
            resource_id=resource_id,
            number=max_number + 1,
            fields=payload.model_dump(),
            created_by=actor.user_id,
        )
        model.set_selected_version(
            connection, resource_id=resource_id, version_id=version_id
        )
        resources_model.insert_audit_event(
            connection,
            event_id=uuid4(),
            organization_id=resource["organization_id"],
            resource_id=resource_id,
            version_id=version_id,
            actor_id=actor.user_id,
            action=VERSION_CREATED_ACTION,
            correlation_id=access.audit_correlation_uuid(correlation_id),
        )
        row = resources_model.get_version_output(connection, version_id)
    return to_version_output(row)


def get_version(
    resource_id: UUID, version_id: UUID, *, principal: Mapping[str, Any]
) -> dict[str, Any]:
    actor = access.load_actor(principal)
    with get_db_connection() as connection:
        row = resources_model.get_version_output(connection, version_id)
    if (
        row is None
        or UUID(str(row["resource_id"])) != resource_id
        or not access.can_read_version(actor, access.VersionAccess.from_row(row))
    ):
        raise access.LibraryNotFoundError(
            "La versión no existe o no tienes acceso a ella."
        )
    return to_version_output(row)


def update_version(
    resource_id: UUID,
    version_id: UUID,
    payload: VersionEdit,
    *,
    principal: Mapping[str, Any],
    correlation_id: str,
) -> dict[str, Any]:
    actor = access.load_actor(principal)
    access.consume_library_write_attempt(actor.user_id)

    with get_db_connection() as connection:
        locked = model.lock_version_for_update(
            connection, resource_id=resource_id, version_id=version_id
        )
        if locked is None or not access.can_read_version(
            actor, access.VersionAccess.from_row(locked)
        ):
            raise access.LibraryNotFoundError(
                "La versión no existe o no tienes acceso a ella."
            )

        _require_owner_and_author(
            actor,
            organization_id=locked["organization_id"],
            owner_id=locked["owner_id"],
        )

        if resources_model.get_available_lake(connection, payload.lake_id) is None:
            raise access.LibraryInvalidRequestError("El lago no está disponible.")

        invalid_status = locked["status"] not in EDITABLE_VERSION_STATUSES
        stale_revision = int(locked["revision"]) != payload.expected_revision
        if invalid_status and stale_revision:
            raise access.LibraryConflictError(
                "La versión no está en estado draft o rejected y expected_revision no "
                "coincide con la revisión actual."
            )
        if invalid_status:
            raise access.LibraryConflictError(
                "Solo se pueden editar versiones en estado draft o rejected."
            )
        if stale_revision:
            raise access.LibraryConflictError(
                "La revisión de la versión cambió respecto a expected_revision."
            )

        updated = model.update_version_fields(
            connection,
            resource_id=resource_id,
            version_id=version_id,
            fields=payload.model_dump(exclude={"expected_revision"}),
        )
        if updated != 1:
            raise access.LibraryConflictError(
                "La versión cambió antes de poder actualizarse."
            )

        resources_model.insert_audit_event(
            connection,
            event_id=uuid4(),
            organization_id=locked["organization_id"],
            resource_id=resource_id,
            version_id=version_id,
            actor_id=actor.user_id,
            action=VERSION_UPDATED_ACTION,
            correlation_id=access.audit_correlation_uuid(correlation_id),
        )
        row = resources_model.get_version_output(connection, version_id)
    return to_version_output(row)
