from pydantic import BaseModel, ConfigDict, Field


class LibraryFileUploadResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1)
    extension: str = Field(min_length=2)
    content_type: str = Field(min_length=1)
    size_bytes: int = Field(gt=0)
    bucket: str = Field(min_length=1)
    storage_path: str = Field(min_length=1)
    uploaded_by: str = Field(min_length=1)

import re
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

SEMVER_PATTERN = re.compile(
    r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
    r"(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?$"
)
ORCID_PATTERN = re.compile(r"^[0-9]{4}-[0-9]{4}-[0-9]{4}-[0-9]{3}[0-9X]$")


class LibraryPublicationResponse(BaseModel):
    version_id: UUID
    actor: UUID
    event_date: datetime
    published_by: UUID
    published_at: datetime
    version: str
    operation: Literal["publish"]
    status: Literal["published"]


class LibraryAuthorizationInfo(BaseModel):
    provider: Literal["core_supabase_jwt_rbac"] = "core_supabase_jwt_rbac"
    required_permission: str
    authenticated_subject: str | None = None

    model_config = ConfigDict(extra="forbid")


class LibraryStartupStatus(BaseModel):
    module: Literal["library"] = "library"
    status: Literal["ready", "disabled"]
    enabled: bool
    environment: str
    authorization: LibraryAuthorizationInfo
    routes: list[str]

    model_config = ConfigDict(extra="forbid")


NonEmptyText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1)
]
SemVer = Annotated[
    str,
    StringConstraints(
        pattern=r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(-[0-9A-Za-z-]+(\.[0-9A-Za-z-]+)*)?$"
    ),
]
LibraryVersionStatus = Literal[
    "draft", "submitted", "approved", "published", "withdrawn"
]


def _validate_optional_http_url(value: str | None, field_label: str) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_label} no puede ser una cadena vacía.")
    if len(cleaned) > 2048:
        raise ValueError(f"{field_label} excede el máximo de 2048 caracteres.")
    if any(ch.isspace() for ch in cleaned):
        raise ValueError(f"{field_label} no puede contener espacios.")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"{field_label} debe ser una URL http:// o https:// válida.")
    return cleaned


class LibraryAuthor(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["known", "unknown"]
    name: str | None = Field(default=None, max_length=200)
    orcid: str | None = Field(default=None, max_length=32)

    @field_validator("name", "orcid")
    @classmethod
    def normalize_optional_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("El campo de texto no puede estar vacío.")
        return cleaned

    @model_validator(mode="after")
    def validate_author_consistency(self) -> "LibraryAuthor":
        if self.status == "known":
            if not self.name:
                raise ValueError(
                    "Cuando author.status es 'known', author.name es obligatorio."
                )
            if self.orcid is not None and not ORCID_PATTERN.match(self.orcid):
                raise ValueError(
                    "author.orcid debe cumplir el formato estándar 0000-0000-0000-000X."
                )
        else:
            if self.name is not None:
                raise ValueError(
                    "Cuando author.status es 'unknown', author.name debe ser null."
                )
            if self.orcid is not None:
                raise ValueError(
                    "Cuando author.status es 'unknown', author.orcid debe ser null."
                )
        return self


class LibraryLicense(BaseModel):
    model_config = ConfigDict(extra="forbid")

    spdx_id: str = Field(..., max_length=100)
    url: str | None = Field(default=None, max_length=2048)

    @field_validator("spdx_id")
    @classmethod
    def validate_spdx_id(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("license.spdx_id es obligatorio.")
        return cleaned

    @field_validator("url")
    @classmethod
    def normalize_url(cls, value: str | None) -> str | None:
        return _validate_optional_http_url(value, "license.url")


class LibrarySource(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., max_length=255)
    url: str | None = Field(default=None, max_length=2048)

    @field_validator("name")
    @classmethod
    def validate_source_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("source.name es obligatorio.")
        return cleaned

    @field_validator("url")
    @classmethod
    def normalize_source_url(cls, value: str | None) -> str | None:
        return _validate_optional_http_url(value, "source.url")


class LibraryAttribution(BaseModel):
    model_config = ConfigDict(extra="forbid")

    author: LibraryAuthor
    license: LibraryLicense | None
    version: str = Field(..., max_length=64)
    source: LibrarySource

    @field_validator("version")
    @classmethod
    def validate_semver(cls, value: str) -> str:
        cleaned = value.strip()
        if not SEMVER_PATTERN.match(cleaned):
            raise ValueError(
                "version debe cumplir formato SemVer MAJOR.MINOR.PATCH sin ceros a la izquierda."
            )
        return cleaned


class LibraryVersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    resource_id: UUID
    attribution: LibraryAttribution


class LibraryVersionResponse(BaseModel):
    id: UUID
    resource_id: UUID
    status: LibraryVersionStatus = "draft"
    attribution: LibraryAttribution
    created_by: str | None = None
    created_at: datetime


class ReviewDecisionInput(BaseModel):
    decision: Literal["approved", "changes_requested"]
    reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
    ]

    model_config = ConfigDict(extra="forbid")


class ResourceAuthor(BaseModel):
    status: Literal["known", "unknown"]
    name: str | None = None
    orcid: NonEmptyText | None = None

    @model_validator(mode="after")
    def validate_author(self) -> "ResourceAuthor":
        if self.status == "known" and (
            self.name is None or not self.name.strip()
        ):
            raise ValueError("Un autor conocido requiere un nombre no vacío.")
        if self.status == "unknown" and (
            self.name is not None or self.orcid is not None
        ):
            raise ValueError(
                "Un autor desconocido debe tener nombre y ORCID nulos."
            )
        return self


class ResourceLicense(BaseModel):
    spdx_id: NonEmptyText
    url: NonEmptyText | None = None


class ResourceSource(BaseModel):
    name: NonEmptyText
    url: NonEmptyText | None = None


class LibraryResourceCreate(BaseModel):
    title: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=200),
    ]
    resource_type: Annotated[
        str,
        StringConstraints(
            pattern=r"^[a-z][a-z0-9_-]{0,63}$", min_length=1, max_length=64
        ),
    ]
    lake_id: UUID | None = None
    visibility: Literal["private", "public"] = "private"
    version: SemVer = "1.0.0"
    author: ResourceAuthor
    license: ResourceLicense | None = None
    source: ResourceSource


class LibraryResourceVersionCreate(BaseModel):
    version: SemVer
    author: ResourceAuthor
    license: ResourceLicense | None
    source: ResourceSource


class LibraryResourceVersionUpdate(BaseModel):
    version: SemVer | None = None
    author: ResourceAuthor | None = None
    license: ResourceLicense | None = None
    source: ResourceSource | None = None

    model_config = ConfigDict(extra="forbid")

    @model_validator(mode="after")
    def validate_non_empty_update(self) -> "LibraryResourceVersionUpdate":
        if not self.model_fields_set:
            raise ValueError(
                "Debe enviarse al menos un campo para actualizar."
            )
        if "version" in self.model_fields_set and self.version is None:
            raise ValueError("La versión no puede ser nula.")
        if "author" in self.model_fields_set and self.author is None:
            raise ValueError("El autor no puede ser nulo.")
        if "source" in self.model_fields_set and self.source is None:
            raise ValueError("La fuente no puede ser nula.")
        return self


class LibraryResourceVersionCreated(BaseModel):
    id: UUID
    version: str
    status: Literal["draft"]
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class LibraryResourceVersionDetails(BaseModel):
    id: UUID
    resource_id: UUID
    version: str
    status: LibraryVersionStatus
    author: ResourceAuthor
    license: ResourceLicense | None
    source: ResourceSource
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class LibraryResourceListItem(BaseModel):
    id: UUID
    owner_organization_id: UUID
    title: str
    resource_type: str
    lake_id: UUID | None
    visibility: Literal["private", "public"]
    created_at: datetime
    version: LibraryResourceVersionDetails | None

    model_config = ConfigDict(from_attributes=True)


class LibraryResourceCreated(BaseModel):
    id: UUID
    owner_organization_id: UUID
    title: str
    resource_type: str
    lake_id: UUID | None
    visibility: Literal["private", "public"]
    created_at: datetime
    initial_version: LibraryResourceVersionCreated

    model_config = ConfigDict(from_attributes=True)
