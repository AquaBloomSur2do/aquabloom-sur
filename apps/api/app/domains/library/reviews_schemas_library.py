"""DTOs de revisión y publicación de biblioteca (`ENDPOINTS_API.md`: `RevisionInput`,
`ReviewDecision`, `PublishInput`, `ReviewOutput` y `ReviewListOutput`).

Los cuerpos de entrada rechazan campos adicionales (422). La salida de retirar y publicar
es `VersionOutput` de `resources_schemas_library.py`.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from apps.api.app.domains.library.resources_schemas_library import VersionOutput

__all__ = [
    "PublishInput",
    "ReviewDecision",
    "ReviewListOutput",
    "ReviewOutput",
    "RevisionInput",
    "VersionOutput",
]

ReviewStatus = Literal["pending", "approved", "rejected", "withdrawn"]
DecisionValue = Literal["approved", "rejected"]
Reason = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]


class RevisionInput(BaseModel):
    """`{expected_revision}`: la revisión de la versión que el usuario está viendo."""

    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)

    @field_validator("expected_revision", mode="before")
    @classmethod
    def reject_bool_revision(cls, value: object) -> object:
        if isinstance(value, bool):
            # Pydantic solo convierte ValueError en 422; un TypeError saldría como 500.
            raise ValueError("expected_revision debe ser un número entero.")  # noqa: TRY004
        return value


class ReviewDecision(RevisionInput):
    """Decisión del revisor sobre una revisión `pending`."""

    decision: DecisionValue
    reason: Reason


class PublishInput(RevisionInput):
    """Publicación de la versión seleccionada y aprobada."""

    expected_selected_version_id: UUID


class ReviewOutput(BaseModel):
    id: UUID
    version_id: UUID
    version_revision: int
    requested_by: UUID
    requested_at: datetime
    status: ReviewStatus
    decided_by: UUID | None
    decided_at: datetime | None
    reason: str | None


class ReviewListOutput(BaseModel):
    items: list[ReviewOutput]
