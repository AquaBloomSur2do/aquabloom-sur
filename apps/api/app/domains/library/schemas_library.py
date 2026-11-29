from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator


class LibraryPublicationResponse(BaseModel):
    version_id: UUID
    actor: UUID
    event_date: datetime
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


class ReviewDecisionInput(BaseModel):
    decision: Literal["approved", "changes_requested"]
    reason: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
    ]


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


class ResourceAuthor(BaseModel):
    status: Literal["known", "unknown"]
    name: str | None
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
    url: NonEmptyText | None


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
    license: ResourceLicense | None
    source: ResourceSource


class LibraryResourceVersionCreate(BaseModel):
    version: SemVer
    author: ResourceAuthor
    license: ResourceLicense | None
    source: ResourceSource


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
