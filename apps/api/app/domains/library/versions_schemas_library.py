"""DTOs de versiones de recursos de biblioteca (`VersionInput`, `VersionEdit`, `VersionListOutput`).

Campos, tipos y límites de `ENDPOINTS_API.md`. La salida reutiliza `VersionOutput` de
`resources_schemas_library.py` (`id` es la versión y `resource_id` es el recurso).
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from apps.api.app.domains.library.resources_schemas_library import (
    ResourceFields,
    VersionOutput,
    validate_source_url,
)

__all__ = [
    "VersionEdit",
    "VersionInput",
    "VersionListOutput",
    "VersionOutput",
]


class VersionInput(ResourceFields):
    """Alta de una versión nueva en `draft` para un recurso existente."""

    model_config = ConfigDict(extra="forbid")

    @field_validator("source_url")
    @classmethod
    def check_source_url(cls, value: str) -> str:
        return validate_source_url(value)


class VersionEdit(VersionInput):
    """Edición de la ficha de una versión en `draft` o `rejected`."""

    expected_revision: int = Field(ge=1)

    @field_validator("expected_revision", mode="before")
    @classmethod
    def reject_bool_revision(cls, value: object) -> object:
        if isinstance(value, bool):
            # Pydantic solo convierte ValueError en 422; un TypeError saldría como 500.
            raise ValueError("expected_revision debe ser un número entero.")  # noqa: TRY004
        return value


class VersionListOutput(BaseModel):
    """Listado de versiones visibles de un recurso (sin paginación)."""

    items: list[VersionOutput]
