"""Contratos y endpoint de versión del sistema expuestos por Gateway (S3-27)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict

from apps.api.app.core.config import Settings, settings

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


router = APIRouter(tags=["System"])


@router.get(
    "/api/v1/version",
    response_model=VersionResponse,
    summary="Exponer versión y commit desplegado del Gateway",
)
def get_version(
    config: Annotated[Settings, Depends(get_system_settings)],
) -> VersionResponse:
    return build_version_response(config)
