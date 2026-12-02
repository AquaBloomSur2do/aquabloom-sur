"""Servicio de manifiesto y descarga por streaming del CSV de entrenamiento (AQU-491)."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator
from typing import Any, BinaryIO
from uuid import UUID

from fastapi import HTTPException, status

from apps.api.app.core import file_storage
from apps.api.app.core.auth import verify_organization_role
from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.dataset import (
    drafts_service_dataset,
)
from apps.api.app.domains.dataset import (
    training_model_dataset as model,
)
from apps.api.app.domains.dataset.domain_dataset import (
    MAX_TRAINING_FILE_SIZE,
    READ_ROLES,
    TRAINING_CSV_HEADER,
)
from apps.api.app.domains.dataset.schemas_dataset import (
    DatasetProvenance,
    ManifestItem,
    PilotFixtureMetadata,
)
from apps.api.app.domains.dataset.training_schemas_dataset import (
    TrainingManifestResponse,
)

STREAM_CHUNK_SIZE = 64 * 1024  # 64 KiB
_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")
EXPECTED_TRAINING_HEADER = ",".join(TRAINING_CSV_HEADER)


def _parse_uuid_or_404(raw_id: str | UUID, not_found_detail: str) -> UUID:
    if isinstance(raw_id, UUID):
        return raw_id
    try:
        return UUID(str(raw_id))
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=not_found_detail,
        ) from None


def _validate_manifest_fields(manifest: dict[str, Any]) -> None:
    checksum = manifest.get("checksum")
    if not isinstance(checksum, str) or not _SHA256_RE.fullmatch(checksum.lower()):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="El checksum del manifiesto de entrenamiento no es válido.",
        )
    variables = manifest.get("variables")
    if (
        not isinstance(variables, list)
        or not variables
        or not all(isinstance(v, str) and v.strip() for v in variables)
    ):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Las variables del manifiesto de entrenamiento no son válidas.",
        )


def resolve_training_manifest_for_principal(
    raw_version_id: str | UUID,
    principal: dict[str, Any],
    *,
    organization_id: UUID | None = None,
) -> dict[str, Any]:
    """Valida membresía activa con rol lector, estado PUBLISHED y existencia del manifiesto."""
    version_id = _parse_uuid_or_404(raw_version_id, "Versión no encontrada.")

    with get_db_connection() as connection:
        version = model.get_version_with_dataset(connection, version_id)
        if version is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Versión no encontrada.",
            )
        if organization_id is not None and str(version["organization_id"]) != str(
            organization_id
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Versión no encontrada.",
            )

        if version["organization_id"] is None:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes permisos para esta organización.",
            )
        verify_organization_role(
            principal["user_id"],
            version["organization_id"],
            READ_ROLES,
            connection=connection,
        )

        if version["current_state"] != "PUBLISHED":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="La versión no está publicada.",
            )

        manifest = model.get_training_manifest_by_version(connection, version_id)
        if manifest is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="El manifiesto no existe.",
            )

    _validate_manifest_fields(manifest)
    return manifest


def get_training_manifest_metadata(
    raw_version_id: str | UUID, principal: dict[str, Any]
) -> TrainingManifestResponse:
    manifest = resolve_training_manifest_for_principal(raw_version_id, principal)
    version_id = manifest["version_id"]
    raw_sources = manifest.get("sources")
    sources = list(raw_sources) if isinstance(raw_sources, list) else []
    return TrainingManifestResponse(
        version_id=version_id,
        manifest_id=manifest["id"],
        variables=list(manifest["variables"]),
        checksum=manifest["checksum"],
        download_url=f"/api/v1/datasets/versions/{version_id}/training-file/download",
        manifest_version="1.0.0",
        sources=sources,
        is_experimental=False,
        is_synthetic=False,
    )


def open_verified_training_file(
    storage_path: str,
    expected_checksum: str,
    *,
    expected_header: str | None = None,
) -> BinaryIO:
    """Abre el archivo una sola vez, verifica integridad por bloques de 64 KiB y hace seek(0)."""
    digest = hashlib.sha256()
    total_size = 0
    header_buf = bytearray()
    header_checked = expected_header is None

    try:
        handle = file_storage.resolve_storage_path(storage_path).open("rb")
    except (file_storage.InvalidStoragePathError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al leer el archivo físico de entrenamiento.",
        ) from exc

    try:
        while chunk := handle.read(STREAM_CHUNK_SIZE):
            total_size += len(chunk)
            if total_size > MAX_TRAINING_FILE_SIZE:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="El archivo de entrenamiento supera el límite permitido.",
                )
            digest.update(chunk)
            if not header_checked:
                header_buf.extend(chunk)
                if b"\n" in header_buf or len(header_buf) > 512:
                    first_line = header_buf.split(b"\n", 1)[0].rstrip(b"\r")
                    if first_line.decode("utf-8", errors="replace") != expected_header:
                        raise HTTPException(
                            status_code=status.HTTP_502_BAD_GATEWAY,
                            detail="El encabezado del CSV de entrenamiento no es válido.",
                        )
                    header_checked = True

        if not header_checked:
            first_line = header_buf.rstrip(b"\r\n")
            if first_line.decode("utf-8", errors="replace") != expected_header:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="El encabezado del CSV de entrenamiento no es válido.",
                )

        if total_size == 0 or digest.hexdigest() != expected_checksum.lower():
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="El checksum o tamaño del archivo de entrenamiento no coincide con el manifiesto.",
            )

        handle.seek(0)
        return handle
    except HTTPException:
        handle.close()
        raise
    except OSError as exc:
        handle.close()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al leer el archivo físico de entrenamiento.",
        ) from exc


def iter_opened_training_file(handle: BinaryIO) -> Iterator[bytes]:
    """Generador por bloques de 64 KiB sobre un handle ya verificado; siempre lo cierra."""
    try:
        while chunk := handle.read(STREAM_CHUNK_SIZE):
            yield chunk
    finally:
        handle.close()


def resolve_running_training_job_file(
    raw_job_id: str | UUID,
) -> tuple[dict[str, Any], BinaryIO]:
    job_id = _parse_uuid_or_404(raw_job_id, "Trabajo no encontrado.")
    with get_db_connection() as connection:
        row = model.get_running_training_job_manifest(connection, job_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Trabajo de entrenamiento activo o manifiesto no encontrado.",
        )
    _validate_manifest_fields(row)
    handle = open_verified_training_file(
        row["storage_path"],
        row["checksum"],
        expected_header=EXPECTED_TRAINING_HEADER,
    )
    return row, handle


# --- Funciones internas (controller_internal.py y executions_bridge.py) ---------------


def get_dataset_version_for_training(
    _client_or_unused: Any, version_id: UUID, organization_id: UUID
) -> dict[str, Any] | None:
    """Obtiene una versión de dataset de la organización desde PostgreSQL."""
    with get_db_connection() as connection:
        version = model.get_version_with_dataset(connection, version_id)
    if version is None or str(version["organization_id"]) != str(organization_id):
        return None
    return {
        "id": str(version["id"]),
        "dataset_id": str(version["dataset_id"]),
        "state": version["current_state"],
        "status": version["current_state"],
    }


def classify_dataset_origin(
    sources: list[ManifestItem],
    pilot_fixture: PilotFixtureMetadata | None = None,
) -> str:
    flags = {source.is_synthetic for source in sources}
    if pilot_fixture is not None:
        flags.add(pilot_fixture.dataset_is_synthetic)
        flags.add(pilot_fixture.scene_is_synthetic)
        flags.update(item.is_synthetic for item in pilot_fixture.inputs)
    if not flags:
        return "unknown"
    if flags == {True}:
        return "synthetic"
    if flags == {False}:
        return "real"
    return "mixed"


def get_dataset_provenance_for_training(
    _client_or_unused: Any, version_id: UUID, organization_id: UUID
) -> DatasetProvenance | None:
    version = get_dataset_version_for_training(None, version_id, organization_id)
    if version is None or str(version.get("state", "")).upper() != "PUBLISHED":
        return None
    try:
        manifest = drafts_service_dataset.build_version_manifest(
            UUID(str(version["dataset_id"])),
            str(version_id),
            user_id="",
            is_global_admin=True,
        )
    except drafts_service_dataset.ManifestVersionNotFoundError:
        return None
    return DatasetProvenance(
        dataset_id=manifest.dataset_id,
        version_id=manifest.version_id,
        version_number=manifest.version_number,
        manifest_checksum=manifest.manifest_checksum,
        origin=classify_dataset_origin(manifest.sources, manifest.pilot_fixture),
        sources=manifest.sources,
        pilot_fixture=manifest.pilot_fixture,
    )


def resolve_training_manifest_for_internal(
    version_id: UUID, organization_id: UUID, user_id: UUID
) -> tuple[dict[str, Any], BinaryIO]:
    """Resuelve manifiesto y abre el CSV verificado validando membresía activa en PG."""
    with get_db_connection() as connection:
        user = connection.execute(
            "SELECT id, role, status FROM public.users WHERE id = %s",
            (str(user_id),),
        ).fetchone()
        if user is None or user["status"] != "active":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="No tienes permisos para esta organización.",
            )
    principal = {"user_id": user["id"], "role": user["role"]}
    manifest = resolve_training_manifest_for_principal(
        version_id, principal, organization_id=organization_id
    )
    handle = open_verified_training_file(manifest["storage_path"], manifest["checksum"])
    return manifest, handle
