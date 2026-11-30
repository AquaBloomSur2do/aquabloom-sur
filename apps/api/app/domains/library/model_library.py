"""Persistencia, configuración y Storage del dominio de biblioteca."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, NoReturn
from uuid import UUID

from apps.api.app.core.config import Settings, settings
from apps.api.app.domains.library.domain_library import (
    LIBRARY_STORAGE_BUCKET,
    LibraryFileNotFoundError,
    LibraryIntegrityError,
    LibraryPersistenceError,
    LibraryResourceNotFoundError,
    LibraryStorageError,
    LibraryVersionConflictError,
    LibraryVersionNotFoundError,
)

LIBRARY_UPLOAD_BUCKET: str = LIBRARY_STORAGE_BUCKET


def upload_library_file_to_storage(
    client: Any,
    *,
    storage_path: str,
    content: bytes,
    content_type: str,
    bucket: str = LIBRARY_UPLOAD_BUCKET,
) -> dict[str, Any]:
    """Sube un archivo validado al bucket de biblioteca en Supabase Storage."""
    try:
        storage_api = client.storage.from_(bucket)
        result = storage_api.upload(
            path=storage_path,
            file=content,
            file_options={"content-type": content_type, "upsert": "false"},
        )
    except Exception as exc:
        raise LibraryStorageError(
            "No fue posible almacenar el archivo en el servicio de Storage."
        ) from exc

    return {
        "bucket": bucket,
        "storage_path": storage_path,
        "response": result,
    }

LIBRARY_RESOURCES_TABLE = "library_resources"
LIBRARY_VERSION_FILES_TABLE = "version_files"


@dataclass(frozen=True, slots=True)
class LibraryEnvironmentSnapshot:
    """Instantánea inmutable de la configuración de entorno del módulo."""

    enabled: bool
    environment: str


def get_library_environment_snapshot(
    config: Settings | None = None,
) -> LibraryEnvironmentSnapshot:
    """Lee el estado de habilitación y ambiente sin exponer credenciales."""
    active_config = settings if config is None else config
    return LibraryEnvironmentSnapshot(
        enabled=bool(active_config.library_module_enabled),
        environment=active_config.environment,
    )


def upload_library_version_file_to_storage(
    client: Any,
    storage_path: str,
    content: bytes,
    content_type: str = "text/csv",
    bucket: str = LIBRARY_STORAGE_BUCKET,
) -> str:
    """Guarda los bytes del archivo de biblioteca en el bucket de Storage."""
    try:
        client.storage.from_(bucket).upload(
            storage_path,
            content,
            file_options={
                "content-type": content_type or "application/octet-stream",
                "upsert": "false",
            },
        )
    except FileExistsError:
        raise
    except Exception as exc:
        raise LibraryStorageError(
            "No fue posible almacenar el archivo en el servicio de Storage."
        ) from exc
    return storage_path


def remove_library_file_from_storage(
    client: Any,
    storage_path: str,
    bucket: str = LIBRARY_STORAGE_BUCKET,
) -> None:
    """Elimina el objeto de Storage cuando no se pudieron guardar sus metadatos."""
    try:
        client.storage.from_(bucket).remove([storage_path])
    except Exception as exc:
        raise LibraryStorageError(
            "No fue posible eliminar el archivo del servicio de Storage."
        ) from exc


def insert_library_file_metadata(
    client: Any,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Persiste la referencia y el checksum del archivo en la biblioteca."""
    try:
        response = (
            client.schema("library")
            .table(LIBRARY_VERSION_FILES_TABLE)
            .insert(metadata)
            .execute()
        )
    except APIError as exc:
        translate_library_database_error(exc)

    rows = getattr(response, "data", None) or []
    if not rows or not isinstance(rows[0], dict):
        raise LibraryPersistenceError(
            "La base de datos no devolvió los metadatos del archivo."
        )
    return rows[0]


def get_library_file_metadata(
    client: Any,
    storage_path: str,
    bucket: str = LIBRARY_STORAGE_BUCKET,
) -> dict[str, Any]:
    """Recupera los metadatos persistidos para un objeto de Storage."""
    try:
        response = (
            client.schema("library")
            .table(LIBRARY_VERSION_FILES_TABLE)
            .select("*")
            .eq("bucket", bucket)
            .eq("storage_path", storage_path)
            .limit(1)
            .execute()
        )
    except APIError as exc:
        translate_library_database_error(exc)

    rows = getattr(response, "data", None) or []
    if not rows or not isinstance(rows[0], dict):
        raise LibraryFileNotFoundError(
            "No existen metadatos para el archivo de biblioteca."
        )
    return rows[0]


def get_library_file_metadata_by_version_id(
    client: Any,
    resource_version_id: UUID | str,
) -> dict[str, Any]:
    """Recupera los metadatos más recientes asociados a una versión de recurso."""
    normalized_version_id = str(UUID(str(resource_version_id)))
    try:
        response = (
            client.schema("library")
            .table(LIBRARY_VERSION_FILES_TABLE)
            .select("*")
            .eq("resource_version_id", normalized_version_id)
            .order("created_at", desc=True)
            .limit(1)
            .execute()
        )
    except APIError as exc:
        translate_library_database_error(exc)

    rows = getattr(response, "data", None) or []
    if not rows or not isinstance(rows[0], dict):
        raise LibraryFileNotFoundError(
            "No existen metadatos registrados para la versión de biblioteca."
        )
    return rows[0]


def download_library_file_from_storage(
    client: Any,
    storage_path: str,
    bucket: str = LIBRARY_STORAGE_BUCKET,
) -> bytes:
    """Descarga los bytes del archivo de biblioteca desde Storage."""
    try:
        downloaded = client.storage.from_(bucket).download(storage_path)
    except Exception as exc:
        raise LibraryStorageError(
            "No fue posible descargar el archivo desde el servicio de Storage."
        ) from exc
    if not isinstance(downloaded, bytes):
        raise LibraryIntegrityError(
            "El archivo descargado desde Storage no contiene bytes."
        )
    return downloaded


def fetch_library_version(client, version_id: str) -> dict | None:
    """Lee ids, estado y versión para publicar, sin cargar contenido privado."""
    rows = (
        client.schema("library")
        .table("resource_versions")
        .select("id, resource_id, version, status")
        .eq("id", version_id)
        .limit(1)
        .execute()
        .data
    )
    return rows[0] if rows else None


def fetch_library_resource(client, resource_id: str) -> dict | None:
    """Lee id y organización propietaria para autorizar, sin cargar contenido privado."""
    rows = (
        client.schema("library")
        .table("resources")
        .select("id, owner_organization_id")
        .eq("id", resource_id)
        .limit(1)
        .execute()
        .data
    )
    return rows[0] if rows else None


def fetch_active_memberships(
    client, user_id: str, organization_id: str
) -> list[dict]:
    """Lee solo roles activos necesarios para autorizar la publicación."""
    response = (
        client.table("memberships")
        .select("role")
        .eq("user_id", user_id)
        .eq("organization_id", organization_id)
        .eq("status", "active")
        .execute()
    )
    return response.data or []


def publish_approved_library_version(
    client, version_id: str, published_by: str, published_at: str
) -> list[dict]:
    response = (
        client.schema("library")
        .table("resource_versions")
        .update(
            {
                "status": "published",
                "published_by": published_by,
                "published_at": published_at,
            }
        )
        .eq("id", version_id)
        .eq("status", "approved")
        .execute()
    )
    return response.data or []


def insert_library_publication_event(client, event: dict) -> None:
    client.table("audit_events").insert(event).execute()


try:
    from postgrest.exceptions import APIError
except (ImportError, ModuleNotFoundError):
    try:
        from supabase.lib.client_options import APIError
    except (ImportError, ModuleNotFoundError):

        class APIError(Exception):
            code: str = "500"

            def __init__(self, error: object = None):
                super().__init__(error)
                if isinstance(error, dict):
                    self.code = str(error.get("code", self.code))


def translate_library_database_error(exc: APIError) -> NoReturn:
    error_code = str(getattr(exc, "code", ""))
    if error_code == "23505":
        raise LibraryVersionConflictError(
            "Ya existe esa versión SemVer para el recurso de biblioteca indicado."
        ) from exc
    if error_code == "23503":
        raise LibraryResourceNotFoundError(
            "No existe el recurso o usuario asociado a la versión."
        ) from exc
    if error_code == "23514":
        raise LibraryIntegrityError(
            "La atribución de la versión incumple las reglas de integridad."
        ) from exc
    if error_code == "PGRST116":
        raise LibraryVersionNotFoundError(
            "La versión de biblioteca solicitada no existe."
        ) from exc
    raise LibraryPersistenceError(
        "No se pudo completar la operación en el dominio de biblioteca."
    ) from exc


def fetch_library_resource_by_id(
    client: Any, resource_id: UUID
) -> dict[str, Any] | None:
    try:
        response = (
            client.schema("library")
            .table("resources")
            .select("id, owner_organization_id, visibility")
            .eq("id", str(resource_id))
            .limit(1)
            .execute()
        )
    except APIError as exc:
        translate_library_database_error(exc)

    rows = getattr(response, "data", None) or []
    return rows[0] if rows else None


def fetch_active_organization_membership(
    client: Any, organization_id: str, user_id: UUID
) -> dict[str, Any] | None:
    try:
        response = (
            client.table("memberships")
            .select("id, organization_id, user_id, role, status")
            .eq("organization_id", str(organization_id))
            .eq("user_id", str(user_id))
            .eq("status", "active")
            .limit(1)
            .execute()
        )
    except APIError as exc:
        translate_library_database_error(exc)

    rows = getattr(response, "data", None) or []
    return rows[0] if rows else None


def insert_library_resource_version(
    client: Any, record: dict[str, Any]
) -> dict[str, Any]:
    try:
        response = (
            client.schema("library")
            .table("resource_versions")
            .insert(record)
            .execute()
        )
    except APIError as exc:
        translate_library_database_error(exc)

    rows = getattr(response, "data", None) or []
    if not rows:
        raise LibraryPersistenceError(
            "La base de datos no devolvió la versión de biblioteca creada."
        )
    return rows[0]


def fetch_library_resource_version_by_id(
    client: Any, version_id: UUID
) -> dict[str, Any] | None:
    try:
        response = (
            client.schema("library")
            .table("resource_versions")
            .select(
                "id, resource_id, version, status, author, license, source, created_by, created_at"
            )
            .eq("id", str(version_id))
            .limit(1)
            .execute()
        )
    except APIError as exc:
        translate_library_database_error(exc)

    rows = getattr(response, "data", None) or []
    return rows[0] if rows else None
