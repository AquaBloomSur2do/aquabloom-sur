import hashlib
import json

from apps.api.app.domains.dataset.review_schemas_dataset import VersionState

TRAINING_VARIABLES = ["temperatura", "clorofila_a", "turbidez", "ph"]
MAX_TRAINING_FILE_SIZE = 1024 * 1024

# Encabezado del CSV de entrenamiento que genera la publicación (AQU-490) y que
# consume el worker científico (`apps/scientific/.../regression.py`).
TRAINING_CSV_HEADER: tuple[str, ...] = ("acquisition_date", "ndci", "chlorophyll_a")
# Índice espectral que entra al CSV (columna `ndci`).
TRAINING_SPECTRAL_INDEX = "NDCI"
# Prefijo del `storage_path` de los CSV dentro de `STORAGE_ROOT`.
TRAINING_STORAGE_PREFIX = "training"

READ_ROLES = {
    "admin",
    "administrador",
    "supervisor",
    "investigador",
    "auditor",
}
APPROVAL_ROLES = {"admin", "administrador", "supervisor"}

ALLOWED_STATE_TRANSITIONS: dict[VersionState, list[VersionState]] = {
    VersionState.DRAFT: [VersionState.IN_REVIEW, VersionState.ARCHIVED],
    VersionState.IN_REVIEW: [
        VersionState.APPROVED,
        VersionState.DRAFT,
        VersionState.ARCHIVED,
    ],
    VersionState.APPROVED: [
        VersionState.PUBLISHED,
        VersionState.DRAFT,
        VersionState.ARCHIVED,
    ],
    VersionState.PUBLISHED: [VersionState.ARCHIVED],
    VersionState.ARCHIVED: [],
}


def is_state_transition_allowed(
    current_state: VersionState, target_state: VersionState
) -> bool:
    allowed = ALLOWED_STATE_TRANSITIONS.get(current_state, [])
    return target_state in allowed


def is_version_content_locked(raw_state: str | None) -> bool:
    """Contenido (escenas y decisiones) fijo: lo aprobado es lo que se publica.

    Una versión APPROVED tampoco admite cambios; para modificarla se devuelve a
    IN_REVIEW o DRAFT y se vuelve a aprobar.
    """
    state_upper = str(raw_state or "DRAFT").upper()
    return state_upper in {"APPROVED", "PUBLISHED", "ARCHIVED"}


def generate_deterministic_checksum(data: dict) -> str:
    """Genera un SHA-256 determinístico basado en el contenido del diccionario."""
    serialized = json.dumps(data, sort_keys=True).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()
