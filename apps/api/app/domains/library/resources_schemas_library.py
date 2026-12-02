"""DTOs de recursos de biblioteca (`ResourceInput`, `VersionOutput`, `ResourceListOutput`).

Campos, tipos y límites de `ENDPOINTS_API.md`. `VersionOutput` describe UNA versión:
`id` es la versión y `resource_id` el recurso.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator

ResourceType = Literal["article", "report", "protocol", "data_reference"]
Visibility = Literal["private", "organization", "public"]
VersionStatus = Literal["draft", "in_review", "approved", "rejected", "published"]

Title = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
Author = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
License = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)
]
SourceUrl = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=8, max_length=2000)
]
Description = Annotated[str, StringConstraints(max_length=8000)]

ALLOWED_SOURCE_URL_SCHEMES = frozenset({"http", "https"})


def validate_source_url(value: str) -> str:
    """URL de procedencia absoluta `http(s)`, con host, sin credenciales ni espacios."""
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        raise ValueError(
            "La URL de procedencia no puede contener espacios ni caracteres de control."
        )
    try:
        parts = urlsplit(value)
        hostname = parts.hostname
        parts.port  # noqa: B018 - un puerto fuera de rango lanza ValueError
    except ValueError as exc:
        raise ValueError("La URL de procedencia no es válida.") from exc
    if parts.scheme.lower() not in ALLOWED_SOURCE_URL_SCHEMES:
        raise ValueError("La URL de procedencia debe usar http o https.")
    if not hostname:
        raise ValueError("La URL de procedencia debe incluir un dominio.")
    if parts.username is not None or parts.password is not None:
        raise ValueError(
            "La URL de procedencia no puede incluir usuario ni contraseña."
        )
    return value


class ResourceFields(BaseModel):
    """Ficha editable de una versión (común a la entrada y la salida)."""

    title: Title
    author: Author | None = None
    resource_type: ResourceType
    license: License
    source_url: SourceUrl
    lake_id: UUID
    visibility: Visibility = "private"
    description: Description = ""


class ResourceInput(ResourceFields):
    """Alta de un recurso y su primera versión en `draft`."""

    model_config = ConfigDict(extra="forbid")

    organization_id: UUID

    @field_validator("source_url")
    @classmethod
    def check_source_url(cls, value: str) -> str:
        return validate_source_url(value)


class FileOutput(BaseModel):
    filename: str
    content_type: str
    checksum: str
    size: int


class VersionOutput(ResourceFields):
    id: UUID
    resource_id: UUID
    number: int
    revision: int
    status: VersionStatus
    organization_id: UUID
    owner_id: UUID
    selected_version_id: UUID
    published_version_id: UUID | None
    is_official_dataset: bool
    attribution: str
    created_by: UUID
    created_at: datetime
    published_by: UUID | None
    published_at: datetime | None
    file: FileOutput | None


class ResourceListOutput(BaseModel):
    items: list[VersionOutput]
    total: int
    limit: int
    offset: int
