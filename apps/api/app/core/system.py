"""Endpoints del sistema: raíz, liveness, salud PostgreSQL y versión (S3-27)."""

from __future__ import annotations

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from apps.api.app.core.config import Settings, settings
from apps.api.app.core.database import check_database_connection

SERVICE_NAME = "AquaBloom Sur"
API_VERSION = "v1"


class VersionResponse(BaseModel):
    """Contrato estricto de versión y commit desplegado."""

    service: str
    version: str
    commit: str

    model_config = ConfigDict(extra="forbid")


def get_system_settings() -> Settings:
    """Proveedor inyectable de configuración para aislar estado en pruebas."""
    return settings


def build_version_response(config: Settings) -> VersionResponse:
    """Construye la respuesta pública de versión sin exponer configuración interna."""
    return VersionResponse(
        service=SERVICE_NAME,
        version=API_VERSION,
        commit=config.deployed_commit,
    )


class LivenessResponse(BaseModel):
    status: Literal["ok"]
    service: str

    model_config = ConfigDict(extra="forbid")


class DatabaseHealth(BaseModel):
    status: Literal["ok", "error"]
    engine: Literal["postgresql"] = "postgresql"

    model_config = ConfigDict(extra="forbid")


class HealthResponse(BaseModel):
    """Contrato exacto de `GET /api/v1/health` (200 ok / 503 degraded)."""

    service: str
    version: str
    revision: str
    status: Literal["ok", "degraded"]
    database: DatabaseHealth

    model_config = ConfigDict(extra="forbid")


def build_health_response(config: Settings) -> HealthResponse:
    """Consulta PostgreSQL con `SELECT 1`; el detalle interno no se publica."""
    database = check_database_connection()
    database_ok = database.get("status") == "ok"
    return HealthResponse(
        service=SERVICE_NAME,
        version=API_VERSION,
        revision=config.deployed_commit,
        status="ok" if database_ok else "degraded",
        database=DatabaseHealth(status="ok" if database_ok else "error"),
    )


router = APIRouter(tags=["System"])


@router.get("/", summary="Confirmar que la API está inicializada")
def read_root(
    config: Annotated[Settings, Depends(get_system_settings)],
) -> dict[str, str]:
    return {"message": f"API inicializada en ambiente: {config.environment}"}


@router.get(
    "/health/live",
    response_model=LivenessResponse,
    summary="Liveness: el proceso responde (no consulta dependencias)",
)
def health_live() -> LivenessResponse:
    return LivenessResponse(status="ok", service=SERVICE_NAME)


@router.get(
    "/api/v1/health",
    response_model=HealthResponse,
    summary="Salud de la API contra PostgreSQL real",
    responses={
        503: {"model": HealthResponse, "description": "PostgreSQL no disponible"}
    },
)
async def health_check(
    config: Annotated[Settings, Depends(get_system_settings)],
) -> JSONResponse:
    health = await run_in_threadpool(build_health_response, config)
    return JSONResponse(
        status_code=200 if health.status == "ok" else 503,
        content=health.model_dump(),
    )


@router.get(
    "/api/v1/version",
    response_model=VersionResponse,
    summary="Exponer versión y commit desplegado del Gateway",
)
def get_version(
    config: Annotated[Settings, Depends(get_system_settings)],
) -> VersionResponse:
    return build_version_response(config)
