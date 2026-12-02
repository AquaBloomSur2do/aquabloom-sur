"""Revisión, aprobación y estados de versiones de datasets sobre PostgreSQL (AQU-490).

Reglas:
- **Roles** sobre la organización DUEÑA del dataset, con la misma regla que
  `require_organization_role` (membresía efectiva; el rol global no cuenta):
  aprobador `admin`/`administrador`/`supervisor`; lector, además `investigador` y
  `auditor`.
- **Estados en MAYÚSCULAS** en `state` y `status`. Transiciones en
  `domain_dataset.ALLOWED_STATE_TRANSITIONS`; una inválida responde 400.
- **Publicar** (por `PATCH .../state` o `POST .../publish`) genera en la MISMA
  transacción el CSV de entrenamiento y su fila en `dataset.training_manifests`.
  El CSV se escribe por bloques a un temporal dentro de `STORAGE_ROOT` y se publica
  con `core.file_storage.save_stream`; nunca se arma completo en memoria. Si algo
  falla después de escribirlo, se borra el archivo y se revierte la transacción.

Bugs del contrato corregidos (avisados en el PR):
- `POST .../publish` respondía 500 (escribía `published` en minúsculas): ahora 200
  con `DatasetVersionResponse`.
- `POST .../versions/{id}/candidates` respondía 400 (faltaba `scene_provider`): ahora
  201 con `{message, count, inserted}`; cada candidato es el id de una escena
  satelital de la organización, de la que salen proveedor e identificador.
"""

from __future__ import annotations

import csv
import io
import logging
import tempfile
from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.core import file_storage
from apps.api.app.core.auth import verify_organization_role
from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.dataset import review_model_dataset as model
from apps.api.app.domains.dataset.domain_dataset import (
    APPROVAL_ROLES,
    MAX_TRAINING_FILE_SIZE,
    READ_ROLES,
    TRAINING_CSV_HEADER,
    TRAINING_SPECTRAL_INDEX,
    TRAINING_STORAGE_PREFIX,
    is_state_transition_allowed,
    is_version_content_locked,
)
from apps.api.app.domains.dataset.review_schemas_dataset import (
    DatasetDecisionInput,
    DatasetVersionStateUpdate,
    IncorporateCandidatesInput,
    VersionState,
)

logger = logging.getLogger(__name__)

AUDIT_REVIEW_DECISION = "REVIEW_DECISION"
AUDIT_STATE_CHANGE = "STATE_CHANGE"


class ReviewError(Exception):
    """Error de la operación con su código HTTP (el controlador lo traduce)."""

    def __init__(self, status_code: int, detail: str) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def validate_state_transition(
    current_state: VersionState, target_state: VersionState
) -> None:
    if not is_state_transition_allowed(current_state, target_state):
        raise ReviewError(
            400,
            f"Transición de estado no permitida desde '{current_state.value}' "
            f"hacia '{target_state.value}'.",
        )


def _require_approver(
    connection: psycopg.Connection, user_id: UUID | str, organization_id: Any
) -> None:
    """Rol aprobador, consultado en la MISMA transacción (sin pedir otra conexión)."""
    if organization_id is None:
        raise ReviewError(403, "El dataset no pertenece a ninguna organización.")
    verify_organization_role(
        user_id, organization_id, APPROVAL_ROLES, connection=connection
    )


def _require_content_editable(state: str, action: str) -> None:
    if is_version_content_locked(state):
        raise ReviewError(
            403,
            f"No se pueden {action} en una versión {state}. Devuélvala a IN_REVIEW "
            "o DRAFT, o genere una nueva versión.",
        )


def _require_review_complete(connection: psycopg.Connection, version_id: Any) -> None:
    """Para aprobar: al menos una escena, todas decididas y alguna aceptada."""
    summary = model.get_review_summary(connection, version_id)
    if summary["total"] == 0:
        raise ReviewError(409, "No se puede aprobar una versión sin escenas.")
    if summary["undecided"] > 0:
        raise ReviewError(
            409,
            f"No se puede aprobar: {summary['undecided']} escena(s) sin decisión.",
        )
    if summary["accepted"] == 0:
        raise ReviewError(409, "No se puede aprobar una versión sin escenas aceptadas.")


def _current_state(version: dict[str, Any]) -> VersionState:
    raw_state = version["current_state"]
    try:
        return VersionState(raw_state)
    except ValueError:
        raise ReviewError(
            400, f"Estado actual no reconocido en base de datos: '{raw_state}'."
        ) from None


# --- GET /review ----------------------------------------------------------------------


def _offset(page: int, page_size: int) -> int:
    return (page - 1) * page_size


def _page(rows: list[dict[str, Any]], page_size: int) -> tuple[list, bool]:
    return rows[:page_size], len(rows) > page_size


def list_review_datasets(
    *,
    user_id: UUID | str,
    page: int,
    page_size: int,
    version_page: int,
    version_page_size: int,
    membership_page: int,
    membership_page_size: int,
    decision_page: int,
    decision_page_size: int,
    org_membership_page: int,
    org_membership_page_size: int,
) -> dict[str, Any]:
    """Datasets de las organizaciones donde el usuario es lector, paginados por nivel.

    Cada nivel se pagina dentro de los resultados del anterior (sección "Revisión de
    datasets" del contrato). Se pide una fila extra para calcular `has_more_*`.
    """
    response: dict[str, Any] = {
        "items": [],
        "page": page,
        "page_size": page_size,
        "version_page": version_page,
        "version_page_size": version_page_size,
        "membership_page": membership_page,
        "membership_page_size": membership_page_size,
        "decision_page": decision_page,
        "decision_page_size": decision_page_size,
        "org_membership_page": org_membership_page,
        "org_membership_page_size": org_membership_page_size,
        "has_more": False,
        "has_more_versions": False,
        "has_more_memberships": False,
        "has_more_decisions": False,
        "has_more_org_memberships": False,
    }
    with get_db_connection() as connection:
        organizations = model.list_reader_organizations(
            connection,
            user_id,
            READ_ROLES,
            limit=org_membership_page_size + 1,
            offset=_offset(org_membership_page, org_membership_page_size),
        )
        organizations, response["has_more_org_memberships"] = _page(
            organizations, org_membership_page_size
        )
        if not organizations:
            return response

        datasets, response["has_more"] = _page(
            model.list_datasets(
                connection,
                organizations,
                limit=page_size + 1,
                offset=_offset(page, page_size),
            ),
            page_size,
        )
        datasets_by_id = {row["id"]: {**row, "versions": []} for row in datasets}
        response["items"] = list(datasets_by_id.values())
        if not datasets_by_id:
            return response

        versions, response["has_more_versions"] = _page(
            model.list_versions(
                connection,
                list(datasets_by_id),
                limit=version_page_size + 1,
                offset=_offset(version_page, version_page_size),
            ),
            version_page_size,
        )
        versions_by_id: dict[Any, dict[str, Any]] = {}
        for version in versions:
            item = {**version, "memberships": []}
            versions_by_id[item["id"]] = item
            datasets_by_id[item["dataset_id"]]["versions"].append(item)
        if not versions_by_id:
            return response

        memberships, response["has_more_memberships"] = _page(
            model.list_scene_memberships(
                connection,
                list(versions_by_id),
                limit=membership_page_size + 1,
                offset=_offset(membership_page, membership_page_size),
            ),
            membership_page_size,
        )
        memberships_by_id: dict[Any, dict[str, Any]] = {}
        for membership in memberships:
            item = {**membership, "decisions": []}
            memberships_by_id[item["id"]] = item
            versions_by_id[item["version_id"]]["memberships"].append(item)
        if not memberships_by_id:
            return response

        decisions, response["has_more_decisions"] = _page(
            model.list_decisions(
                connection,
                list(memberships_by_id),
                limit=decision_page_size + 1,
                offset=_offset(decision_page, decision_page_size),
            ),
            decision_page_size,
        )
        for decision in decisions:
            memberships_by_id[decision["membership_id"]]["decisions"].append(
                dict(decision)
            )
    return response


# --- Decisiones -----------------------------------------------------------------------


def create_membership_decision(
    membership_id: UUID,
    decision_input: DatasetDecisionInput,
    *,
    user_id: UUID | str,
    correlation_id: str,
) -> dict[str, Any]:
    """404 escena → 403 sin rol aprobador → 403 versión aprobada, publicada o
    archivada → 201."""
    with get_db_connection() as connection:
        scope = model.get_membership_scope(connection, membership_id)
        if scope is None:
            raise ReviewError(404, "La pertenencia de escena no existe.")
        _require_approver(connection, user_id, scope["organization_id"])
        _require_content_editable(scope["current_state"], "registrar decisiones")
        decision = model.insert_decision(
            connection,
            membership_id=membership_id,
            decision=decision_input.decision,
            reason=decision_input.reason,
            decided_by=user_id,
        )
        model.insert_audit_event(
            connection,
            actor=user_id,
            action=AUDIT_REVIEW_DECISION,
            dataset_id=scope["dataset_id"],
            organization_id=scope["organization_id"],
            metadata={
                "decision_id": str(decision["id"]),
                "membership_id": str(membership_id),
                "version_id": str(scope["version_id"]),
                "version_number": scope["version_number"],
                "decision": decision_input.decision,
                "correlation_id": correlation_id,
            },
        )
    return decision


# --- Candidatos -----------------------------------------------------------------------


def incorporate_candidates(
    version_id: UUID,
    input_data: IncorporateCandidatesInput,
    *,
    user_id: UUID | str,
) -> dict[str, Any]:
    """Agrega escenas satelitales de la organización a una versión editable.

    Cada `candidate_id` es el id de `satellite.scenes`; de la escena salen
    `scene_provider` y `scene_external_id` (las columnas NOT NULL de la tabla). Las
    escenas que ya estaban en la versión se omiten, así que `count` puede ser menor.
    """
    candidate_ids = list(dict.fromkeys(input_data.candidate_ids))
    with get_db_connection() as connection:
        version = model.lock_version(connection, version_id)
        if version is None:
            raise ReviewError(404, "La versión del dataset no existe.")
        _require_approver(connection, user_id, version["organization_id"])
        _require_content_editable(version["current_state"], "añadir candidatos")
        scenes = model.find_organization_scenes(
            connection, candidate_ids, version["organization_id"]
        )
        found = {scene["id"] for scene in scenes}
        missing = [str(item) for item in candidate_ids if item not in found]
        if missing:
            raise ReviewError(
                400,
                "Los candidatos deben ser escenas satelitales de lagos de la "
                "organización del dataset. No encontrados: " + ", ".join(missing),
            )
        inserted = model.insert_scene_memberships(connection, version_id, scenes)
    return {
        "message": "Candidatos incorporados exitosamente.",
        "count": len(inserted),
        "inserted": inserted,
    }


# --- Estados y publicación ------------------------------------------------------------


def _write_training_csv(
    connection: psycopg.Connection, version: dict[str, Any]
) -> tuple[file_storage.StoredFile, list[str], int]:
    """Escribe el CSV por bloques en un temporal de `STORAGE_ROOT` y lo publica."""
    root = file_storage.get_storage_root()
    root.mkdir(parents=True, exist_ok=True)
    sources: set[str] = set()
    rows = 0
    with tempfile.TemporaryFile(dir=root) as staging:
        text = io.TextIOWrapper(staging, encoding="utf-8", newline="")
        writer = csv.writer(text, lineterminator="\r\n")
        writer.writerow(TRAINING_CSV_HEADER)
        for row in model.iter_training_rows(
            connection,
            version_id=version["id"],
            organization_id=version["organization_id"],
            spectral_index=TRAINING_SPECTRAL_INDEX,
        ):
            writer.writerow(
                [
                    row["acquisition_date"].isoformat(),
                    repr(float(row["ndci"])),
                    repr(float(row["chlorophyll_a"])),
                ]
            )
            sources.add(f"{row['scene_provider']}:{row['scene_external_id']}")
            rows += 1
        text.flush()
        text.detach()
        staging.seek(0)
        stored = file_storage.save_stream(staging, prefix=TRAINING_STORAGE_PREFIX)
    return stored, sorted(sources), rows


def _ensure_training_manifest(
    connection: psycopg.Connection,
    version: dict[str, Any],
    written_files: list[str],
) -> dict[str, Any]:
    """Manifiesto de la versión; si no existe, genera el CSV y lo registra.

    La ruta del CSV nuevo se agrega a `written_files` ANTES de registrar la fila,
    para que quien abrió la transacción lo borre si algo falla (incluido el COMMIT).
    """
    existing = model.get_training_manifest(connection, version["id"])
    if existing is not None:
        return existing
    stored, sources, rows = _write_training_csv(connection, version)
    written_files.append(stored.storage_path)
    if stored.size > MAX_TRAINING_FILE_SIZE:
        raise ReviewError(
            409,
            f"El CSV de entrenamiento ({stored.size} bytes) supera el máximo de "
            f"{MAX_TRAINING_FILE_SIZE} bytes que acepta el worker.",
        )
    manifest = model.insert_training_manifest(
        connection,
        version_id=version["id"],
        storage_path=stored.storage_path,
        checksum=stored.sha256,
        variables=list(TRAINING_CSV_HEADER),
        sources=sources,
    )
    logger.info(
        "CSV de entrenamiento de la versión %s: %s filas, %s bytes.",
        version["id"],
        rows,
        stored.size,
    )
    return manifest


def _transition(
    connection: psycopg.Connection,
    version: dict[str, Any],
    target: VersionState,
    *,
    user_id: UUID | str,
    written_files: list[str],
) -> dict[str, Any]:
    """Aplica la transición (ya validada), genera el CSV al publicar y audita."""
    manifest = None
    if target is VersionState.APPROVED:
        _require_review_complete(connection, version["id"])
    if target is VersionState.PUBLISHED:
        manifest = _ensure_training_manifest(connection, version, written_files)
    updated = model.update_version_state(connection, version["id"], target.value)
    model.insert_audit_event(
        connection,
        actor=user_id,
        action=AUDIT_STATE_CHANGE,
        dataset_id=version["dataset_id"],
        organization_id=version["organization_id"],
        metadata={
            "version_id": str(version["id"]),
            "version_number": version["version_number"],
            "from": version["current_state"],
            "to": target.value,
            "training_manifest_id": str(manifest["id"]) if manifest else None,
        },
    )
    return updated


def _delete_written_files(written_files: list[str]) -> None:
    for storage_path in written_files:
        try:
            file_storage.delete_file(storage_path)
        except OSError as exc:  # el error original es el que importa
            logger.warning("No se pudo borrar el CSV %s: %s", storage_path, exc)


def update_version_state(
    version_id: UUID,
    state_input: DatasetVersionStateUpdate,
    *,
    user_id: UUID | str,
) -> dict[str, Any]:
    """404 → 403 sin rol aprobador → 400 transición inválida → 409 revisión incompleta
    (al aprobar) o CSV demasiado grande (al publicar) → 200 fila actualizada."""

    written_files: list[str] = []
    try:
        with get_db_connection() as connection:
            version = model.lock_version(connection, version_id)
            if version is None:
                raise ReviewError(404, "La versión del dataset no existe.")
            _require_approver(connection, user_id, version["organization_id"])
            validate_state_transition(_current_state(version), state_input.state)
            return _transition(
                connection,
                version,
                state_input.state,
                user_id=user_id,
                written_files=written_files,
            )
    except BaseException:
        _delete_written_files(written_files)
        raise


def publish_dataset_version(version_id: UUID, *, user_id: UUID | str) -> dict[str, Any]:
    """Publica una versión APPROVED (misma vía que `PATCH .../state`).

    404 → 403 sin rol aprobador → 409 archivada, sin aprobar o CSV demasiado grande
    → 200. Publicar una versión ya publicada es idempotente: devuelve la fila sin
    cambios (y genera el CSV solo si le faltaba).
    """

    written_files: list[str] = []
    try:
        with get_db_connection() as connection:
            version = model.lock_version(connection, version_id)
            if version is None:
                raise ReviewError(404, "La versión del dataset no existe.")
            _require_approver(connection, user_id, version["organization_id"])
            current = _current_state(version)
            if current is VersionState.PUBLISHED:
                # Idempotente, pero una versión publicada sin manifiesto (datos
                # viejos o cargados a mano) recibe aquí su CSV.
                _ensure_training_manifest(connection, version, written_files)
                return version
            if current is VersionState.ARCHIVED:
                raise ReviewError(409, "No se puede publicar una versión archivada.")
            if current is not VersionState.APPROVED:
                raise ReviewError(
                    409,
                    f"Solo se publica una versión APPROVED (estado actual: "
                    f"{current.value}).",
                )
            return _transition(
                connection,
                version,
                VersionState.PUBLISHED,
                user_id=user_id,
                written_files=written_files,
            )
    except BaseException:
        _delete_written_files(written_files)
        raise
