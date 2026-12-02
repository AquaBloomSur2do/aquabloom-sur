import hashlib
import logging
from uuid import UUID

from fastapi import HTTPException, status

from apps.api.app.domains.dataset import drafts_service_dataset
from apps.api.app.domains.dataset.domain_dataset import (
    MAX_TRAINING_FILE_SIZE,
    READ_ROLES,
    TRAINING_VARIABLES,
)
from apps.api.app.domains.dataset.model_dataset import fetch_rows
from apps.api.app.domains.dataset.schemas_dataset import (
    DatasetManifest,
    DatasetProvenance,
    ManifestItem,
    PilotFixtureMetadata,
)

logger = logging.getLogger(__name__)


def extract_valid_user_id(payload: dict) -> str:
    user_id = payload.get("sub")
    try:
        return str(UUID(str(user_id)))
    except (ValueError, TypeError, AttributeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token sin un identificador de usuario válido.",
        ) from exc


def validate_training_file_access(
    version_id: UUID,
    user_id: str,
    client,
    dataset_schema,
    organization_id: UUID | None = None,
) -> dict:
    version_rows = fetch_rows(
        dataset_schema.table("versions")
        .select("id, dataset_id, state")
        .eq("id", str(version_id))
        .limit(1)
    )
    if not version_rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Versión no encontrada."
        )

    if str(version_rows[0].get("state", "")).upper() != "PUBLISHED":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="La versión no está publicada.",
        )

    dataset_rows = fetch_rows(
        dataset_schema.table("datasets")
        .select("organization_id")
        .eq("id", version_rows[0]["dataset_id"])
        .limit(1)
    )
    if not dataset_rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Dataset no encontrado."
        )
    if organization_id is not None and str(dataset_rows[0]["organization_id"]) != str(
        organization_id
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Versión no encontrada.",
        )

    membership = fetch_rows(
        client.table("memberships")
        .select("role")
        .eq("user_id", user_id)
        .eq("organization_id", dataset_rows[0]["organization_id"])
        .eq("status", "active")
    )
    if (
        not membership
        or str(membership[0].get("role", "")).strip().lower() not in READ_ROLES
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes permisos para esta organización.",
        )

    manifest_rows = fetch_rows(
        dataset_schema.table("training_manifests")
        .select("id, storage_path, checksum, variables")
        .eq("version_id", str(version_id))
        .limit(1)
    )
    if not manifest_rows:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="El manifiesto no existe."
        )

    manifest = manifest_rows[0]
    if manifest.get("variables") != TRAINING_VARIABLES:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Las variables del manifiesto de entrenamiento no son válidas.",
        )
    if not isinstance(manifest.get("checksum"), str) or len(manifest["checksum"]) != 64:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="El checksum del manifiesto de entrenamiento no es válido.",
        )

    return manifest


def get_dataset_version_for_training(
    client, version_id: UUID, organization_id: UUID
) -> dict | None:
    dataset_schema = client.schema("dataset")
    version_rows = fetch_rows(
        dataset_schema.table("versions")
        .select("id, dataset_id, state")
        .eq("id", str(version_id))
        .limit(1)
    )
    if not version_rows:
        return None

    version = version_rows[0]
    dataset_rows = fetch_rows(
        dataset_schema.table("datasets")
        .select("organization_id")
        .eq("id", str(version["dataset_id"]))
        .limit(1)
    )
    if (
        not dataset_rows
        or str(dataset_rows[0].get("organization_id")) != str(organization_id)
    ):
        return None

    return {
        "id": version["id"],
        "dataset_id": version["dataset_id"],
        "state": version["state"],
        "status": version["state"],
    }


def download_and_verify_training_bytes(client, manifest: dict) -> bytes:
    try:
        file_bytes = client.storage.from_("training_files").download(
            manifest["storage_path"]
        )
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Error al descargar el archivo físico.",
        ) from exc

    if len(file_bytes) > MAX_TRAINING_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="El archivo de entrenamiento supera el límite permitido.",
        )
    if hashlib.sha256(file_bytes).hexdigest() != manifest["checksum"]:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="El checksum del archivo de entrenamiento no coincide con el manifiesto.",
        )
    return file_bytes


def build_version_manifest_service(
    client, dataset_id: UUID, version_id: str
) -> DatasetManifest:
    """Manifiesto de la versión desde PostgreSQL (sin Supabase ni datos de demostración).

    Reutiliza `drafts_service_dataset.build_version_manifest` (AQU-489 B), que lee
    `public.samples` con sus columnas reales (`station_id`, `collected_at`, `value`).
    Es una llamada interna: quien llama ya comprobó la organización de la versión,
    por eso no se exige membresía. `client` se conserva por compatibilidad.
    """
    del client
    try:
        return drafts_service_dataset.build_version_manifest(
            dataset_id, version_id, user_id="", is_global_admin=True
        )
    except drafts_service_dataset.ManifestVersionNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="La versión solicitada no existe o no tiene un número asignado.",
        ) from exc


def classify_dataset_origin(
    sources: list[ManifestItem],
    pilot_fixture: PilotFixtureMetadata | None = None,
) -> str:
    """Clasifica el origen según las marcas del manifiesto.

    "real" significa que ninguna fuente está marcada como sintética; no es una
    verificación independiente de la autenticidad de los datos.
    """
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
    client, version_id: UUID, organization_id: UUID
) -> DatasetProvenance | None:
    """Devuelve la procedencia de una versión publicada de la organización."""
    version = get_dataset_version_for_training(client, version_id, organization_id)
    if version is None or str(version.get("state", "")).upper() != "PUBLISHED":
        return None

    manifest = build_version_manifest_service(
        client, UUID(str(version["dataset_id"])), str(version_id)
    )
    return DatasetProvenance(
        dataset_id=manifest.dataset_id,
        version_id=manifest.version_id,
        version_number=manifest.version_number,
        manifest_checksum=manifest.manifest_checksum,
        origin=classify_dataset_origin(manifest.sources, manifest.pilot_fixture),
        sources=manifest.sources,
        pilot_fixture=manifest.pilot_fixture,
    )
