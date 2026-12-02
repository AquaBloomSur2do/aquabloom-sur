"""DTOs y constantes de adquisición satelital (`satellite.acquisition_jobs`)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, model_validator

SANTIAGO_TZ = ZoneInfo("America/Santiago")

MAX_PERIOD_DAYS = 31
MIN_START_DATE = date(2017, 3, 28)
MAX_SCENES_PER_STATION = 3
MAX_JOBS_PER_ACCOUNT_PER_DAY = 4
WORKER_HEARTBEAT_MAX_AGE_SECONDS = 120
JOB_LIST_LIMIT = 20


def today_in_santiago() -> date:
    """Fecha local vigente en America/Santiago."""
    return datetime.now(SANTIAGO_TZ).date()


def suggested_date_window(reference_today: date | None = None) -> tuple[date, date]:
    """Ventana inclusiva de 7 días que termina hoy en America/Santiago."""
    end_date = reference_today or today_in_santiago()
    start_date = end_date - timedelta(days=6)
    return start_date, end_date


class AcquisitionInput(BaseModel):
    """Solicitud de encolado de adquisición satelital para un lago."""

    model_config = ConfigDict(extra="forbid")

    start_date: date = Field(
        ...,
        description="Fecha inicial inclusiva de búsqueda satelital (YYYY-MM-DD).",
    )
    end_date: date = Field(
        ...,
        description="Fecha final inclusiva de búsqueda satelital (YYYY-MM-DD).",
    )

    @model_validator(mode="after")
    def validate_period(self) -> AcquisitionInput:
        if self.end_date < self.start_date:
            raise ValueError("end_date no puede ser anterior a start_date.")
        inclusive_days = (self.end_date - self.start_date).days + 1
        if inclusive_days > MAX_PERIOD_DAYS:
            raise ValueError(
                f"El período solicitado no puede superar {MAX_PERIOD_DAYS} días."
            )
        if self.start_date < MIN_START_DATE:
            raise ValueError(
                f"start_date no puede ser anterior a {MIN_START_DATE.isoformat()}."
            )
        if self.end_date > today_in_santiago():
            raise ValueError(
                "end_date no puede ser posterior a la fecha actual en Santiago."
            )
        return self


class AcquisitionStatusOutput(BaseModel):
    """Estado de disponibilidad y cuota del servicio de adquisición satelital."""

    available: bool
    can_request: bool
    reason: str | None = None
    max_period_days: int
    max_scenes_per_station: int
    max_jobs_per_account_per_day: int
    request_key: UUID
    suggested_start_date: date
    suggested_end_date: date


class AcquisitionJobOutput(BaseModel):
    """Representación de un trabajo de adquisición satelital."""

    id: UUID
    lake_id: UUID
    start_date: date
    end_date: date
    status: str
    created_at: datetime
    finished_at: datetime | None = None
    error_code: str | None = None
    summary: dict[str, Any] | None = None


class AcquisitionListOutput(BaseModel):
    """Listado de trabajos recientes de adquisición satelital de un lago."""

    items: list[AcquisitionJobOutput] = Field(default_factory=list)
