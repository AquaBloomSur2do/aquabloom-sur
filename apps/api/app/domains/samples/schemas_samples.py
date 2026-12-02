"""DTO de muestras in situ (`public.samples`).

Columnas reales: `id`, `station_id`, `collected_at`, `value` (admite NULL) y
`metadata` (jsonb). La API conserva los nombres publicados en la OpenAPI candidata
(`sample_datetime_utc`, `chlorophyll_a_ug_l`); son alias de `collected_at` y `value`.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    JsonValue,
    model_validator,
)

MAX_PHOTOS = 10
MAX_METADATA_BYTES = 16 * 1024
MAX_FUTURE_SKEW = timedelta(minutes=5)

# Claves de `metadata` que pone el servidor (o que solo cambia la moderación).
# Si el cliente las envía, la respuesta es 422.
SERVER_METADATA_KEYS = frozenset(
    {
        "created_by",
        "photo_import_ids",
        "idempotency_key",
        "idempotency_fingerprint",
        "is_quarantined",
        "quarantine_reason",
    }
)


def serialized_metadata_size(metadata: dict[str, Any]) -> int:
    """Tamaño en bytes de `metadata` serializada como JSON compacto en UTF-8."""
    return len(
        json.dumps(
            metadata,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    )


# Alta de una muestra in situ (APK de 4to). `extra="forbid"`: cualquier campo no
# declarado da 422. `chlorophyll_a_ug_l` se guarda en `public.samples.value`.
class SampleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    station_id: UUID = Field(..., description="Estación donde se tomó la muestra")
    chlorophyll_a_ug_l: FiniteFloat = Field(
        ...,
        ge=0,
        description="Concentración de clorofila-a medida (µg/L), finita y ≥ 0",
    )
    collected_at: AwareDatetime | None = Field(
        None,
        description=(
            "Fecha y hora de la toma, con zona horaria. Si se omite, se usa la hora "
            "del servidor. No puede estar más de 5 minutos en el futuro."
        ),
    )
    photo_import_ids: list[UUID] = Field(
        default_factory=list,
        max_length=MAX_PHOTOS,
        description=(
            "IDs de fotos subidas con POST /api/v1/imports (image/jpeg o image/png), "
            "hasta 10 y sin repetir."
        ),
    )
    metadata: dict[str, JsonValue] = Field(
        default_factory=dict,
        description=(
            "Datos adicionales de la toma (por ejemplo profundidad o notas), hasta "
            "16 KiB. No admite claves reservadas del servidor."
        ),
    )

    @model_validator(mode="after")
    def validate_business_limits(self) -> SampleCreate:
        if (
            self.collected_at is not None
            and self.collected_at > datetime.now(UTC) + MAX_FUTURE_SKEW
        ):
            raise ValueError(
                "collected_at no puede estar más de 5 minutos en el futuro."
            )
        if len(set(self.photo_import_ids)) != len(self.photo_import_ids):
            raise ValueError("photo_import_ids no puede tener IDs repetidos.")
        reserved = sorted(SERVER_METADATA_KEYS.intersection(self.metadata))
        if reserved:
            raise ValueError(
                "metadata no puede incluir claves reservadas del servidor: "
                + ", ".join(reserved)
                + "."
            )
        try:
            metadata_size = serialized_metadata_size(self.metadata)
        except ValueError as exc:
            raise ValueError("metadata no admite NaN ni Infinity.") from exc
        if metadata_size > MAX_METADATA_BYTES:
            raise ValueError("metadata supera el máximo de 16 KiB.")
        return self


class SampleResponse(BaseModel):
    id: UUID = Field(..., description="Identificador interno de la muestra")
    station_id: UUID = Field(..., description="Estación donde se tomó la muestra")
    sample_datetime_utc: datetime = Field(..., description="Fecha y hora en UTC")
    chlorophyll_a_ug_l: float | None = Field(
        ..., description="Concentración de clorofila-a"
    )
    is_quarantined: bool = Field(
        ..., description="Indica si la muestra está en cuarentena"
    )
    quarantine_reason: str | None = Field(
        None, description="Motivo de la cuarentena si aplica"
    )
    photo_import_ids: list[UUID] = Field(
        default_factory=list,
        description="IDs de las fotos (importaciones) vinculadas a la muestra",
    )
    metadata: dict[str, Any] = Field(
        default_factory=dict,
        description="Datos adicionales de la toma, sin las claves internas del servidor",
    )


class SampleListResponse(BaseModel):
    items: list[SampleResponse]
    total: int
    page: int
    page_size: int
