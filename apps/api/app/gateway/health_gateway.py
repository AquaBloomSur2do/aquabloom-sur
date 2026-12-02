"""Salud de la API y de su base de datos (S3-28): `/health/dependencies` y `/gateway/health`."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Literal, TypedDict

from fastapi import APIRouter, Depends, Security
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from apps.api.app.core.auth import get_current_user, verify_bearer_token
from apps.api.app.core.config import Settings, settings
from apps.api.app.core.database import (
    DatabaseNotConfiguredError,
    DatabaseUnavailableError,
    check_database_connection,
)
from apps.api.app.core.system import API_VERSION, SERVICE_NAME

DatabaseChecker = Callable[[], dict[str, Any]]

router = APIRouter(tags=["System"])


class DependencyHealth(BaseModel):
    """Estado estructurado de una dependencia individual del piloto."""

    status: Literal["ok", "degraded", "error"]
    healthy: bool
    detail: str

    model_config = ConfigDict(extra="forbid")


class GatewayHealthResponse(BaseModel):
    """Respuesta consolidada de salud del Gateway con desglose por dependencia."""

    service: str
    version: str
    commit: str
    status: Literal["ok", "degraded"]
    database: dict[str, Any]
    dependencies: dict[str, DependencyHealth]
    unhealthy_dependencies: list[str]

    model_config = ConfigDict(extra="forbid")


class GatewayDependenciesStatus(BaseModel):
    """Estado resumido de dependencias para `GET /api/v1/gateway/health`."""

    core_database: Literal["ok", "error"]

    model_config = ConfigDict(extra="forbid")


class GatewayStatusResponse(BaseModel):
    """Contrato de `GET /api/v1/gateway/health` (200 ok / 503 degraded)."""

    status: Literal["ok", "degraded"]
    revision: str
    dependencies: GatewayDependenciesStatus

    model_config = ConfigDict(extra="forbid")


class GatewayAuthContext(TypedDict):
    """Resultado de autenticación de `GET /api/v1/gateway/health`."""

    principal: dict[str, Any] | None
    database_down: bool


def get_health_settings() -> Settings:
    """Proveedor inyectable de configuración para aislar estado en pruebas."""
    return settings


def get_database_health_checker() -> DatabaseChecker:
    """Proveedor del diagnóstico de PostgreSQL real."""
    return check_database_connection


def _authenticate_gateway_health(
    payload: Annotated[dict[str, Any], Security(verify_bearer_token)],
) -> GatewayAuthContext:
    """Valida el Bearer token del endpoint de salud del Gateway.

    Comportamiento según disponibilidad de PostgreSQL:
    - Base de datos disponible: valida en PostgreSQL que el usuario exista, esté
      activo y que su sesión (`sid`) siga vigente mediante `get_current_user`
      (responde `401` si el usuario está inactivo o la sesión fue revocada).
    - Base de datos caída o no configurada (`DatabaseUnavailableError` /
      `DatabaseNotConfiguredError`): únicamente se valida la firma criptográfica
      y vigencia del JWT (`verify_bearer_token`) y se devuelve `database_down=True`
      para emitir de inmediato el `503` con la forma del contrato
      (`core_database: "error"`), evitando un segundo timeout contra el pool. Este
      atajo solo aplica a JWT con firma válida y la respuesta no expone datos de
      usuarios (únicamente el estado operativo de cada dependencia).
    """
    try:
        user = get_current_user(payload)
    except (DatabaseUnavailableError, DatabaseNotConfiguredError):
        return {"principal": None, "database_down": True}
    return {"principal": user, "database_down": False}


def _safe_check_database(
    db_checker: DatabaseChecker,
) -> dict[str, Any]:
    """Ejecuta el diagnóstico de base de datos sin fugas ni errores no capturados."""
    try:
        result = db_checker()
    except Exception:  # noqa: BLE001
        return {
            "status": "error",
            "detail": "Error inesperado al comprobar la base de datos.",
        }

    if not isinstance(result, dict):
        return {
            "status": "error",
            "detail": "Respuesta de diagnóstico de base de datos inválida.",
        }
    return result


def _build_database_dependency_health(
    db_status: dict[str, Any],
) -> DependencyHealth:
    if db_status.get("status") == "ok":
        return DependencyHealth(
            status="ok",
            healthy=True,
            detail="Base de datos operativa.",
        )

    detail = str(db_status.get("detail") or "Base de datos no disponible.")
    return DependencyHealth(
        status="error",
        healthy=False,
        detail=detail,
    )


def check_pilot_dependencies(
    *, db_checker: DatabaseChecker
) -> tuple[dict[str, Any], dict[str, DependencyHealth], list[str]]:
    """Comprueba PostgreSQL, la única dependencia externa de la API."""
    db_status = _safe_check_database(db_checker)
    dependencies = {"database": _build_database_dependency_health(db_status)}
    unhealthy = [name for name, state in dependencies.items() if not state.healthy]
    return db_status, dependencies, unhealthy


@router.get(
    "/api/v1/health/dependencies",
    response_model=GatewayHealthResponse,
    summary="Salud agregada de la API y PostgreSQL (S3-28)",
)
async def health_dependencies(
    config: Annotated[Settings, Depends(get_health_settings)],
    db_checker: Annotated[DatabaseChecker, Depends(get_database_health_checker)],
) -> GatewayHealthResponse:
    db_status, dependencies, unhealthy = await run_in_threadpool(
        check_pilot_dependencies, db_checker=db_checker
    )
    return GatewayHealthResponse(
        service=SERVICE_NAME,
        version=API_VERSION,
        commit=config.deployed_commit,
        status="ok" if not unhealthy else "degraded",
        database=db_status,
        dependencies=dependencies,
        unhealthy_dependencies=unhealthy,
    )


@router.get(
    "/api/v1/gateway/health",
    response_model=GatewayStatusResponse,
    summary="Estado del gateway y sus dependencias sobre PostgreSQL real",
    responses={
        503: {
            "model": GatewayStatusResponse,
            "description": "Una o más dependencias del gateway no están disponibles",
        }
    },
)
async def gateway_health(
    auth_context: Annotated[
        GatewayAuthContext, Depends(_authenticate_gateway_health)
    ],
    config: Annotated[Settings, Depends(get_health_settings)],
    db_checker: Annotated[DatabaseChecker, Depends(get_database_health_checker)],
) -> JSONResponse:
    effective_db_checker: DatabaseChecker = (
        (lambda: {"status": "error", "detail": "Base de datos no disponible."})
        if auth_context["database_down"]
        else db_checker
    )
    _db_status, dependencies, unhealthy = await run_in_threadpool(
        check_pilot_dependencies, db_checker=effective_db_checker
    )
    payload = GatewayStatusResponse(
        status="ok" if not unhealthy else "degraded",
        revision=config.deployed_commit,
        dependencies=GatewayDependenciesStatus(
            core_database="ok" if dependencies["database"].healthy else "error",
        ),
    )
    return JSONResponse(
        status_code=200 if payload.status == "ok" else 503,
        content=payload.model_dump(),
        headers={"Cache-Control": "no-store"},
    )
