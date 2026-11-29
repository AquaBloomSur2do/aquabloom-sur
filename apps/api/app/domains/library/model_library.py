"""Capa de modelo/entorno y Storage del subdominio de biblioteca en Core."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from apps.api.app.core.config import Settings, settings
from apps.api.app.domains.library.domain_library import LIBRARY_STORAGE_BUCKET

LIBRARY_RESOURCES_TABLE = "library_resources"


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


def upload_library_file_to_storage(
    client: Any,
    storage_path: str,
    content: bytes,
    content_type: str = "text/csv",
    bucket: str = LIBRARY_STORAGE_BUCKET,
) -> str:
    """Guarda los bytes del archivo de biblioteca en el bucket de Storage."""
    client.storage.from_(bucket).upload(
        storage_path,
        content,
        file_options={
            "content-type": content_type or "application/octet-stream",
            "upsert": "true",
        },
    )
    return storage_path


def download_library_file_from_storage(
    client: Any,
    storage_path: str,
    bucket: str = LIBRARY_STORAGE_BUCKET,
) -> bytes:
    """Descarga los bytes del archivo de biblioteca desde Storage."""
    downloaded = client.storage.from_(bucket).download(storage_path)
    if not isinstance(downloaded, bytes):
        raise TypeError("El archivo descargado desde Storage no contiene bytes.")
    return downloaded
