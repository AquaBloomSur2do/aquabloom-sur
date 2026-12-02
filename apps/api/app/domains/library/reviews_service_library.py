"""Revisión y publicación de versiones de biblioteca (`ENDPOINTS_API.md`, Biblioteca).

Ciclo de una versión: `draft`/`rejected` → `in_review` → `approved`/`rejected` →
`published`. Cada transición escribe su evento en `library.audit` en la MISMA
transacción y todas las escrituras cuentan el intento antes de validar (429).

- Solicitar revisión (`POST .../reviews`, `RevisionInput`): versión visible (404),
  propietario con permiso de autor (403), estado `draft`/`rejected`, `expected_revision`
  vigente y archivo adjunto (409). Pasa a `in_review` sin cambiar la revisión y crea una
  revisión `pending` de esa revisión. Evento `review_requested`.
- Listar revisiones (`GET .../reviews`): versión visible (404); propietario, `admin` de la
  organización o rol global `supervisor`/`administrador`/`admin` con membresía (403).
- Decidir (`POST /reviews/{review_id}/decision`, `ReviewDecision`): revisión y versión
  visibles (404); quien pidió la revisión no puede decidirla y el revisor necesita rol de
  revisión (403); la revisión debe estar `pending`, la versión `in_review` y
  `expected_revision` debe ser la revisión vigente y la revisada (409). La versión pasa a
  `approved` o `rejected` sin cambiar la revisión. Eventos `review_approved` o
  `review_rejected`.
- Retirar (`POST .../withdraw`, `RevisionInput`): versión visible (404), propietario con
  permiso de autor (403), estado `in_review`, `expected_revision` vigente y revisión
  `pending` de esa misma revisión (409). La revisión queda `withdrawn` y la versión vuelve
  a `draft` con `revision + 1`. Evento `review_withdrawn`.
- Publicar (`POST .../publish`, `PublishInput`): versión visible (404), `admin` de la
  organización (403); versión `approved`, seleccionada en el recurso e igual a
  `expected_selected_version_id`, `expected_revision` vigente y última revisión `approved`
  de esa revisión (409). Deja la versión `published` (inmutable desde ese momento) y la
  marca como publicada del recurso. Evento `version_published`.

La MFA reciente de decidir y publicar la exige el controlador.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

import psycopg

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.library import access_service_library as access
from apps.api.app.domains.library import resources_model_library as resources_model
from apps.api.app.domains.library import reviews_model_library as model
from apps.api.app.domains.library import versions_model_library as versions_model
from apps.api.app.domains.library.resources_service_library import to_version_output
from apps.api.app.domains.library.reviews_schemas_library import (
    PublishInput,
    ReviewDecision,
    RevisionInput,
)

REVIEW_REQUESTED_ACTION = "review_requested"
REVIEW_APPROVED_ACTION = "review_approved"
REVIEW_REJECTED_ACTION = "review_rejected"
REVIEW_WITHDRAWN_ACTION = "review_withdrawn"
VERSION_PUBLISHED_ACTION = "version_published"

REQUESTABLE_STATUSES = frozenset({"draft", "rejected"})
ORGANIZATION_ADMIN_ROLE = "admin"

NOT_FOUND_MESSAGE = "La versión no existe o no tienes acceso a ella."
STALE_REVISION_MESSAGE = (
    "La revisión de la versión cambió respecto a expected_revision. Recarga la versión."
)


# --- Ayudas ------------------------------------------------------------------------------


def _lock_visible_version(
    connection: psycopg.Connection,
    actor: access.LibraryActor,
    *,
    resource_id: UUID,
    version_id: UUID,
) -> dict[str, Any]:
    """Toma la versión con `FOR UPDATE`; 404 si no es del recurso o no es visible."""
    locked = versions_model.lock_version_for_update(
        connection, resource_id=resource_id, version_id=version_id
    )
    if locked is None or not access.can_read_version(
        actor, access.VersionAccess.from_row(locked)
    ):
        raise access.LibraryNotFoundError(NOT_FOUND_MESSAGE)
    return locked


def _require_owner_author(
    actor: access.LibraryActor, version: Mapping[str, Any]
) -> None:
    if UUID(str(version["owner_id"])) != actor.user_id or not access.can_author(
        actor, version["organization_id"]
    ):
        raise access.LibraryForbiddenError(
            "Solo el propietario con permiso de autor de biblioteca puede hacer esto."
        )


def _require_revision(version: Mapping[str, Any], expected_revision: int) -> None:
    if int(version["revision"]) != expected_revision:
        raise access.LibraryConflictError(STALE_REVISION_MESSAGE)


def _audit(
    connection: psycopg.Connection,
    version: Mapping[str, Any],
    *,
    actor: access.LibraryActor,
    action: str,
    correlation_id: str,
) -> None:
    resources_model.insert_audit_event(
        connection,
        event_id=uuid4(),
        organization_id=version["organization_id"],
        resource_id=version["resource_id"],
        version_id=version["id"],
        actor_id=actor.user_id,
        action=action,
        correlation_id=access.audit_correlation_uuid(correlation_id),
    )


def _transition(
    connection: psycopg.Connection,
    version: Mapping[str, Any],
    *,
    to_status: str,
    bump_revision: bool = False,
) -> None:
    changed = model.set_version_status(
        connection,
        version_id=version["id"],
        from_status=version["status"],
        to_status=to_status,
        bump_revision=bump_revision,
    )
    if changed != 1:
        raise access.LibraryConflictError(
            "La versión cambió antes de poder actualizarse."
        )


# --- Casos de uso ------------------------------------------------------------------------


def request_review(
    resource_id: UUID,
    version_id: UUID,
    payload: RevisionInput,
    *,
    principal: Mapping[str, Any],
    correlation_id: str,
) -> dict[str, Any]:
    actor = access.load_actor(principal)
    access.consume_library_write_attempt(actor.user_id)

    with get_db_connection() as connection:
        version = _lock_visible_version(
            connection, actor, resource_id=resource_id, version_id=version_id
        )
        _require_owner_author(actor, version)
        if version["status"] not in REQUESTABLE_STATUSES:
            raise access.LibraryConflictError(
                "Solo se puede pedir revisión de una versión en draft o rejected."
            )
        _require_revision(version, payload.expected_revision)
        if not model.version_has_file(connection, version_id):
            raise access.LibraryConflictError(
                "La versión necesita un archivo adjunto antes de pedir revisión."
            )

        _transition(connection, version, to_status="in_review")
        review = model.insert_review(
            connection,
            review_id=uuid4(),
            version_id=version_id,
            version_revision=int(version["revision"]),
            requested_by=actor.user_id,
        )
        _audit(
            connection,
            version,
            actor=actor,
            action=REVIEW_REQUESTED_ACTION,
            correlation_id=correlation_id,
        )
    return review


def list_reviews(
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
            raise access.LibraryNotFoundError(NOT_FOUND_MESSAGE)
        is_owner = UUID(str(row["owner_id"])) == actor.user_id
        if not (is_owner or access.is_reviewer_in(actor, row["organization_id"])):
            raise access.LibraryForbiddenError(
                "Solo el propietario o un revisor de la organización puede ver las "
                "revisiones de esta versión."
            )
        items = model.list_reviews(connection, version_id)
    return {"items": items}


def decide_review(
    review_id: UUID,
    payload: ReviewDecision,
    *,
    principal: Mapping[str, Any],
    correlation_id: str,
) -> dict[str, Any]:
    actor = access.load_actor(principal)
    access.consume_library_write_attempt(actor.user_id)

    with get_db_connection() as connection:
        target = model.get_review_target(connection, review_id)
        if target is None:
            raise access.LibraryNotFoundError("La revisión no existe.")
        version = _lock_visible_version(
            connection,
            actor,
            resource_id=target["resource_id"],
            version_id=target["version_id"],
        )
        review = model.lock_review(connection, review_id)
        if review is None:
            raise access.LibraryNotFoundError("La revisión no existe.")

        if UUID(str(review["requested_by"])) == actor.user_id:
            raise access.LibraryForbiddenError(
                "Quien pidió la revisión no puede decidirla."
            )
        if not access.can_review(
            actor,
            access.VersionAccess.from_row(version),
            requester_id=review["requested_by"],
        ):
            raise access.LibraryForbiddenError(
                "No tienes permiso de revisor en la organización de esta versión."
            )

        if review["status"] != "pending":
            raise access.LibraryConflictError("La revisión ya no está pendiente.")
        if version["status"] != "in_review":
            raise access.LibraryConflictError("La versión no está en revisión.")
        _require_revision(version, payload.expected_revision)
        if int(review["version_revision"]) != int(version["revision"]):
            raise access.LibraryConflictError(
                "La revisión pendiente corresponde a otra revisión de la versión."
            )

        decided = model.close_review(
            connection,
            review_id=review_id,
            status=payload.decision,
            decided_by=actor.user_id,
            reason=payload.reason,
        )
        _transition(connection, version, to_status=payload.decision)
        _audit(
            connection,
            version,
            actor=actor,
            action=REVIEW_APPROVED_ACTION
            if payload.decision == "approved"
            else REVIEW_REJECTED_ACTION,
            correlation_id=correlation_id,
        )
    return decided


def withdraw_review(
    resource_id: UUID,
    version_id: UUID,
    payload: RevisionInput,
    *,
    principal: Mapping[str, Any],
    correlation_id: str,
) -> dict[str, Any]:
    actor = access.load_actor(principal)
    access.consume_library_write_attempt(actor.user_id)

    with get_db_connection() as connection:
        version = _lock_visible_version(
            connection, actor, resource_id=resource_id, version_id=version_id
        )
        _require_owner_author(actor, version)
        if version["status"] != "in_review":
            raise access.LibraryConflictError("La versión no está en revisión.")
        _require_revision(version, payload.expected_revision)
        pending = model.lock_pending_review(connection, version_id)
        if pending is None or int(pending["version_revision"]) != int(
            version["revision"]
        ):
            raise access.LibraryConflictError(
                "No hay una revisión pendiente de la revisión vigente."
            )

        model.close_review(
            connection,
            review_id=pending["id"],
            status="withdrawn",
            decided_by=None,
            reason=None,
        )
        _transition(connection, version, to_status="draft", bump_revision=True)
        _audit(
            connection,
            version,
            actor=actor,
            action=REVIEW_WITHDRAWN_ACTION,
            correlation_id=correlation_id,
        )
        row = resources_model.get_version_output(connection, version_id)
    return to_version_output(row)


def publish_version(
    resource_id: UUID,
    version_id: UUID,
    payload: PublishInput,
    *,
    principal: Mapping[str, Any],
    correlation_id: str,
) -> dict[str, Any]:
    actor = access.load_actor(principal)
    access.consume_library_write_attempt(actor.user_id)

    with get_db_connection() as connection:
        resource = versions_model.lock_resource(connection, resource_id)
        if resource is None:
            raise access.LibraryNotFoundError(NOT_FOUND_MESSAGE)
        version = _lock_visible_version(
            connection, actor, resource_id=resource_id, version_id=version_id
        )
        if actor.membership_role(version["organization_id"]) != ORGANIZATION_ADMIN_ROLE:
            raise access.LibraryForbiddenError(
                "Solo un administrador de la organización puede publicar versiones."
            )

        if version["status"] != "approved":
            raise access.LibraryConflictError(
                "Solo se puede publicar una versión aprobada."
            )
        selected = resource["selected_version_id"]
        if selected is None or str(selected) != str(version_id):
            raise access.LibraryConflictError(
                "La versión no es la seleccionada del recurso."
            )
        if str(payload.expected_selected_version_id) != str(selected):
            raise access.LibraryConflictError(
                "La versión seleccionada del recurso no coincide con "
                "expected_selected_version_id."
            )
        _require_revision(version, payload.expected_revision)
        latest = model.get_latest_review(connection, version_id)
        if (
            latest is None
            or latest["status"] != "approved"
            or int(latest["version_revision"]) != int(version["revision"])
        ):
            raise access.LibraryConflictError(
                "La aprobación no corresponde a la revisión vigente de la versión."
            )

        if (
            model.publish_version(
                connection, version_id=version_id, published_by=actor.user_id
            )
            != 1
        ):
            raise access.LibraryConflictError(
                "La versión cambió antes de poder publicarse."
            )
        model.set_published_version(
            connection, resource_id=resource_id, version_id=version_id
        )
        _audit(
            connection,
            version,
            actor=actor,
            action=VERSION_PUBLISHED_ACTION,
            correlation_id=correlation_id,
        )
        row = resources_model.get_version_output(connection, version_id)
    return to_version_output(row)
