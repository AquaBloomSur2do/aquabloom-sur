import hashlib
import hmac
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

from apps.api.app.core.permissions import CATALOG_ACTIONS
from apps.api.app.domains.library.schemas_library import (
    LibraryAttribution,
    LibraryVersionCreate,
)

MAX_LIBRARY_FILE_BYTES: int = 10 * 1024 * 1024

ALLOWED_LIBRARY_EXTENSIONS: dict[str, set[str]] = {
    ".csv": {"text/csv", "application/csv", "text/plain"},
    ".pdf": {"application/pdf"},
    ".json": {"application/json", "text/plain"},
}


class LibraryDomainError(Exception):
    """Error base del dominio de biblioteca independiente del transporte HTTP."""


class LibraryFileValidationError(LibraryDomainError):
    """Error de validación de archivo para la biblioteca."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def normalize_library_filename(raw_filename: str | None) -> str:
    """Extrae el nombre base del archivo sin rutas de directorio."""
    cleaned = (raw_filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    return cleaned


def extract_file_extension(filename: str) -> str:
    """Retorna la extensión en minúsculas si existe un nombre base válido."""
    if not filename or filename.startswith(".") and filename.count(".") == 1:
        return ""
    dot_index = filename.rfind(".")
    if dot_index <= 0:
        return ""
    return filename[dot_index:].lower()


def validate_library_upload(
    *,
    filename: str | None,
    content_type: str | None,
    size_bytes: int,
    max_bytes: int = MAX_LIBRARY_FILE_BYTES,
) -> tuple[str, str, str]:
    """Valida nombre, extensión, MIME y tamaño del archivo antes de subirlo."""
    safe_name = normalize_library_filename(filename)
    if not safe_name:
        raise LibraryFileValidationError(
            422,
            "Debe indicar un nombre de archivo válido para la biblioteca.",
        )

    extension = extract_file_extension(safe_name)
    allowed_mimes = ALLOWED_LIBRARY_EXTENSIONS.get(extension)
    if allowed_mimes is None:
        allowed_list = ", ".join(sorted(ALLOWED_LIBRARY_EXTENSIONS.keys()))
        raise LibraryFileValidationError(
            422,
            f"Extensión de archivo no permitida ('{extension or 'sin extensión'}'). "
            f"Extensiones permitidas: {allowed_list}.",
        )

    normalized_mime = (
        (content_type or "").split(";", 1)[0].strip().lower()
    )
    if normalized_mime and normalized_mime not in allowed_mimes:
        raise LibraryFileValidationError(
            422,
            f"Tipo de contenido MIME no permitido ('{normalized_mime}') "
            f"para la extensión '{extension}'.",
        )

    if size_bytes <= 0:
        raise LibraryFileValidationError(
            422,
            "El archivo de biblioteca está vacío y no puede cargarse.",
        )

    if size_bytes > max_bytes:
        raise LibraryFileValidationError(
            413,
            f"El archivo excede el tamaño máximo permitido de {max_bytes} bytes.",
        )

    resolved_mime = normalized_mime or next(iter(sorted(allowed_mimes)))
    return safe_name, extension, resolved_mime

ALLOWED_VERSION_CREATOR_ROLES = frozenset({"author", "org_admin"})

LIBRARY_STORAGE_BUCKET = "library"
SHA256_HEX_LENGTH = 64
HEX_CHARS = frozenset("0123456789abcdef")

RESOURCE_CREATE_ROLES = {"author", "org_admin"}
REVIEW_ROLES = {"reviewer", "org_admin"}

LIBRARY_MODULE_NAME = "library"
LIBRARY_ROUTE_PREFIX = "/api/v1/library"
LIBRARY_STATUS_ROUTE = f"{LIBRARY_ROUTE_PREFIX}/status"
LIBRARY_READ_PERMISSION = CATALOG_ACTIONS["READ"]
LIBRARY_AUTH_PROVIDER = "core_supabase_jwt_rbac"


class LibraryResourceNotFoundError(LibraryDomainError):
    """El recurso padre no existe o no es visible para la organización del usuario."""


class LibraryVersionNotFoundError(LibraryDomainError):
    """La versión solicitada no existe o el usuario no tiene acceso a ella."""


class LibraryAccessDeniedError(LibraryDomainError):
    """El usuario pertenece a la organización pero carece de rol autorizado."""


class LibraryVersionConflictError(LibraryDomainError):
    """Ya existe una versión con el mismo identificador SemVer para el recurso."""


class LibraryIntegrityError(LibraryDomainError):
    """Los datos incumplen las restricciones de integridad del dominio."""


class LibraryPersistenceError(LibraryDomainError):
    """Error inesperado al persistir o recuperar datos de biblioteca."""


class LibraryFileNotFoundError(LibraryDomainError):
    """No existen metadatos o archivo registrado para la consulta solicitada."""


class LibraryStorageError(LibraryDomainError):
    """Error al interactuar con el almacenamiento de archivos de biblioteca."""


class SelfReviewForbiddenError(ValueError):
    """Raised when a version author attempts to review their own request."""


def ensure_not_self_review(reviewer_id: str, author_id: str) -> None:
    if reviewer_id == author_id:
        raise SelfReviewForbiddenError(
            "No puedes revisar ni aprobar tu propia versión."
        )


def can_create_library_version(role: str | None) -> bool:
    """Verifica si el rol organizacional puede crear borradores de versión (S3-05)."""
    if not role:
        return False
    return role.strip().lower() in ALLOWED_VERSION_CREATOR_ROLES


def can_read_library_version(
    *,
    resource_visibility: str | None,
    version_status: str | None,
    has_active_membership: bool,
) -> bool:
    """Determina si el usuario autenticado puede consultar una versión de biblioteca."""
    if has_active_membership:
        return True
    return (
        str(resource_visibility or "").strip().lower() == "public"
        and str(version_status or "").strip().lower() == "published"
    )


def build_library_version_record(
    payload: LibraryVersionCreate,
    user_id: UUID,
) -> dict[str, Any]:
    """Mapea el payload de creación a las columnas oficiales de library.resource_versions (S3-08)."""
    attribution_data = payload.attribution.model_dump(mode="json")
    return {
        "resource_id": str(payload.resource_id),
        "version": attribution_data["version"],
        "status": "draft",
        "author": attribution_data["author"],
        "license": attribution_data["license"],
        "source": attribution_data["source"],
        "created_by": str(user_id),
    }


def reconstruct_library_version_response(row: dict[str, Any]) -> dict[str, Any]:
    """Reconstruye la respuesta HTTP desde las columnas relacionales de library.resource_versions."""
    try:
        validated_attribution = LibraryAttribution.model_validate(
            {
                "author": row.get("author"),
                "license": row.get("license"),
                "version": row.get("version"),
                "source": row.get("source"),
            }
        )
    except ValueError as exc:
        raise LibraryIntegrityError(
            "La versión persistida no conserva una atribución válida."
        ) from exc

    return {
        "id": row["id"],
        "resource_id": row["resource_id"],
        "status": row.get("status", "draft"),
        "attribution": validated_attribution.model_dump(mode="json"),
        "created_by": row.get("created_by"),
        "created_at": row["created_at"],
    }


def extract_authenticated_subject(user_payload: dict | None) -> str | None:
    """Extrae el identificador del sujeto autenticado desde el JWT de Core."""
    if not isinstance(user_payload, dict):
        return None
    for key in ("sub", "id"):
        value = user_payload.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def is_library_route_registered(route_paths: list[str]) -> bool:
    """Comprueba que la ruta verificable del módulo de biblioteca esté montada."""
    return LIBRARY_STATUS_ROUTE in route_paths


def compute_library_file_checksum(content: bytes) -> str:
    if not isinstance(content, bytes) or len(content) == 0:
        raise ValueError("El contenido del archivo de biblioteca no puede estar vacío.")
    return hashlib.sha256(content).hexdigest()


def validate_library_checksum(checksum: str) -> str:
    if not isinstance(checksum, str):
        raise TypeError("El checksum SHA-256 debe ser una cadena de texto.")
    normalized = checksum.strip().lower()
    if len(normalized) != SHA256_HEX_LENGTH or any(
        char not in HEX_CHARS for char in normalized
    ):
        raise ValueError("El checksum SHA-256 debe tener 64 caracteres hexadecimales.")
    return normalized


def build_library_storage_path(
    resource_id: UUID | str,
    version_id: UUID | str,
    filename: str,
) -> str:
    normalized_resource = str(UUID(str(resource_id)))
    normalized_version = str(UUID(str(version_id)))
    if not isinstance(filename, str) or not filename.strip():
        raise ValueError("El nombre de archivo de biblioteca es obligatorio.")
    raw_name = filename.strip()
    if "/" in raw_name or "\\" in raw_name or raw_name in {".", ".."}:
        raise ValueError("El nombre de archivo contiene segmentos de ruta no válidos.")
    clean_name = PurePosixPath(raw_name).name
    if not clean_name or clean_name in {".", ".."}:
        raise ValueError("El nombre de archivo de biblioteca no es válido.")
    return f"{normalized_resource}/{normalized_version}/{clean_name}"


def verify_library_file_integrity(content: bytes, expected_checksum: str) -> bool:
    normalized_expected = validate_library_checksum(expected_checksum)
    actual_checksum = compute_library_file_checksum(content)
    return hmac.compare_digest(actual_checksum, normalized_expected)
