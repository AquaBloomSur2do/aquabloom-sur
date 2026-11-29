"""Capa de modelo/entorno del subdominio de biblioteca en Core (S3-04)."""

from __future__ import annotations

from dataclasses import dataclass

from apps.api.app.core.config import Settings, settings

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
