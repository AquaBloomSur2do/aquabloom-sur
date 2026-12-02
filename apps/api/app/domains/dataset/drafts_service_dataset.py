"""Manifiesto de una versión de dataset (`GET .../manifest`) sobre PostgreSQL.

Diferencias deliberadas con la implementación anterior (Supabase), avisadas en el PR:
- Lee **solo los datos de la versión pedida** (antes consultaba escenas, observaciones
  y muestras de forma global, de cualquier organización).
- **Nunca inventa valores**: si la base falla, el handler global responde 503 (antes
  devolvía filas "de demostración").
- Versión inexistente o que no pertenece al dataset: 404. Usuario sin membresía
  efectiva en la organización del dataset: 403 (el administrador global ve todas).

Checksums: SHA-256 determinístico del contenido de cada ítem (JSON con claves
ordenadas) y uno global del manifiesto completo.
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any
from uuid import UUID

from pydantic import ValidationError

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.dataset import drafts_model_dataset
from apps.api.app.domains.dataset.drafts_schemas_dataset import (
    DatasetManifest,
    ManifestItem,
    ManifestRule,
    PilotFixtureMetadata,
)

logger = logging.getLogger(__name__)

PILOT_METADATA_PATH = (
    Path(__file__).resolve().parents[4] / "satellite" / "data" / "metadata.json"
)
MANIFEST_RULES: tuple[dict[str, str], ...] = (
    {"id": "rule-01", "description": "Filtro de cobertura de nubes máxima 20%"},
    {"id": "rule-02", "description": "Validación de rango de clorofila-a [0-100]"},
)


class ManifestVersionNotFoundError(LookupError):
    """La versión no existe o no pertenece al dataset (404)."""


class ManifestAccessError(PermissionError):
    """Sin membresía efectiva en la organización del dataset (403)."""


def deterministic_checksum(data: Any) -> str:
    """SHA-256 de un JSON canónico (claves ordenadas; fechas y UUID como texto)."""
    serialized = json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def read_pilot_metadata(path: Path | None = None) -> dict[str, Any]:
    """Metadatos locales del piloto satelital (`{}` si no existen o no son válidos)."""
    metadata_path = path or PILOT_METADATA_PATH
    try:
        with metadata_path.open("r", encoding="utf-8") as handle:
            data = json.load(handle)
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("No se pudo leer metadata.json del piloto: %s", exc)
        return {}
    return data if isinstance(data, dict) else {}


def _pilot_fixture(metadata: dict[str, Any]) -> PilotFixtureMetadata | None:
    raw = metadata.get("pilot_fixture")
    if raw is None:
        return None
    try:
        return PilotFixtureMetadata.model_validate(raw)
    except ValidationError as exc:
        logger.warning("pilot_fixture de metadata.json no es válido: %s", exc)
        return None


def _pilot_identifiers(
    metadata: dict[str, Any], fixture: PilotFixtureMetadata | None
) -> set[str]:
    identifiers = {str(metadata["id"])} if metadata.get("id") else set()
    if fixture is not None:
        identifiers.add(fixture.scene_identifier)
    return identifiers


def _source_item(
    row: dict[str, Any], metadata: dict[str, Any], pilot_ids: set[str]
) -> tuple[ManifestItem, bool]:
    identifier = row["scene_identifier"] or row["scene_external_id"]
    is_pilot = identifier in pilot_ids
    content = {
        "scene_id": row["scene_id"],
        "provider": row["provider"] or row["scene_provider"],
        "scene_identifier": identifier,
        "acquisition_date": row["acquisition_date"],
    }
    if is_pilot:
        checksum = str(metadata.get("sha256") or deterministic_checksum(content))
        is_synthetic = bool(metadata.get("is_synthetic", False))
        source_name = metadata.get("provider") or content["provider"]
    else:
        checksum = deterministic_checksum(content)
        is_synthetic = bool(row["is_synthetic"])
        source_name = content["provider"]
    item = ManifestItem(
        id=str(row["scene_id"] or row["scene_external_id"]),
        source_name=source_name,
        checksum=checksum,
        is_synthetic=is_synthetic,
        is_experimental=bool(row["is_experimental"]),
    )
    return item, is_pilot


def build_version_manifest(
    dataset_id: UUID,
    version_id: str,
    *,
    user_id: UUID | str,
    is_global_admin: bool,
    pilot_metadata: dict[str, Any] | None = None,
) -> DatasetManifest:
    """Arma el manifiesto de la versión, en UNA transacción de solo lectura."""
    try:
        version_uuid = UUID(version_id)
    except ValueError:
        raise ManifestVersionNotFoundError(version_id) from None

    metadata = read_pilot_metadata() if pilot_metadata is None else pilot_metadata
    fixture = _pilot_fixture(metadata)
    pilot_ids = _pilot_identifiers(metadata, fixture)

    with get_db_connection() as connection:
        scope = drafts_model_dataset.get_version_scope(
            connection, dataset_id, version_uuid
        )
        if scope is None:
            raise ManifestVersionNotFoundError(version_id)
        organization_id = scope["organization_id"]
        if not is_global_admin and (
            organization_id is None
            or not drafts_model_dataset.has_active_membership(
                connection, user_id, organization_id
            )
        ):
            raise ManifestAccessError(version_id)

        source_rows = drafts_model_dataset.list_version_sources(
            connection, version_id=version_uuid, organization_id=organization_id
        )
        scene_ids = sorted(
            {str(row["scene_id"]) for row in source_rows if row["scene_id"]}
        )
        observation_rows = drafts_model_dataset.list_scene_observations(
            connection, scene_ids
        )
        sample_ids = sorted({str(row["sample_id"]) for row in observation_rows})
        record_rows = drafts_model_dataset.list_observed_samples(connection, sample_ids)

    sources: list[ManifestItem] = []
    includes_pilot = False
    for row in source_rows:
        item, is_pilot = _source_item(row, metadata, pilot_ids)
        sources.append(item)
        includes_pilot = includes_pilot or is_pilot
    observations = [
        ManifestItem(id=str(row["id"]), checksum=deterministic_checksum(row))
        for row in observation_rows
    ]
    records = [
        ManifestItem(id=str(row["id"]), checksum=deterministic_checksum(row))
        for row in record_rows
    ]
    rules = [
        ManifestRule(
            id=rule["id"],
            description=rule["description"],
            checksum=deterministic_checksum(rule),
        )
        for rule in MANIFEST_RULES
    ]
    pilot_fixture = fixture if includes_pilot else None

    payload: dict[str, Any] = {
        "dataset_id": str(dataset_id),
        "version_id": str(version_uuid),
        "version_number": str(scope["version_number"]),
        "records": [item.model_dump() for item in records],
        "sources": [item.model_dump() for item in sources],
        "observations": [item.model_dump() for item in observations],
        "rules": [rule.model_dump() for rule in rules],
    }
    if pilot_fixture is not None:
        payload["pilot_fixture"] = pilot_fixture.model_dump()

    return DatasetManifest(
        dataset_id=payload["dataset_id"],
        version_id=payload["version_id"],
        version_number=payload["version_number"],
        records=records,
        sources=sources,
        observations=observations,
        rules=rules,
        manifest_checksum=deterministic_checksum(payload),
        pilot_fixture=pilot_fixture,
    )
