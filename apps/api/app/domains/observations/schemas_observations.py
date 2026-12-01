"""DTO de observaciones espectrales (`SpectralObservationCreate`,
`SpectralObservationResponse`) según `ENDPOINTS_API.md`.

Las columnas `spectral_index` y `unit` de `satellite.spectral_observations` son
`varchar(50)` y `quality` es `varchar(20)`: los límites se validan aquí (422) para que
nunca lleguen a la base como error de longitud.
"""

from __future__ import annotations

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

MAX_BANDS = 64


class QualityEnum(StrEnum):
    OPTIMA = "OPTIMA"
    ACEPTABLE = "ACEPTABLE"
    RECHAZADA = "RECHAZADA"


class SpectralObservationBase(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    scene_id: UUID
    sample_id: UUID
    bands: dict[str, float]
    spectral_index: str = Field(..., min_length=1, max_length=50)
    index_value: float
    unit: str = Field(..., min_length=1, max_length=50)
    quality: QualityEnum


class SpectralObservationCreate(SpectralObservationBase):
    # Comentario y no docstring, para no cambiar el esquema publicado en el OpenAPI:
    # `bands` no puede venir vacío, sus claves no pueden ser vacías y sus valores deben
    # ser números finitos (no booleanos); `spectral_index` y `unit` se recortan.

    @field_validator("bands", mode="before")
    @classmethod
    def reject_boolean_bands(cls, value: object) -> object:
        # Pydantic convierte `true` en 1.0: se rechaza antes de la conversión.
        if isinstance(value, dict) and any(isinstance(v, bool) for v in value.values()):
            raise ValueError("Los valores de bands deben ser números, no booleanos.")
        return value

    @field_validator("bands")
    @classmethod
    def validate_bands(cls, value: dict[str, float]) -> dict[str, float]:
        if not value:
            raise ValueError("bands debe incluir al menos una banda.")
        if len(value) > MAX_BANDS:
            raise ValueError(f"bands admite como máximo {MAX_BANDS} bandas.")
        if any(not key.strip() for key in value):
            raise ValueError("Los nombres de banda no pueden estar vacíos.")
        return value

    @field_validator("spectral_index", "unit")
    @classmethod
    def strip_not_empty(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("El campo no puede estar vacío.")
        return cleaned


class SpectralObservationResponse(SpectralObservationBase):
    id: UUID
