"""Comprobación de salud de dependencias del piloto desde el Gateway (S3-28)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Annotated, Any, Literal, TypedDict

import httpx
from fastapi import APIRouter, Depends, Request, Security
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict

from apps.api.app.core.auth import get_current_user, verify_supabase_jwt
from apps.api.app.core.config import Settings, settings
from apps.api.app.core.database import (
    DatabaseNotConfiguredError,
    DatabaseUnavailableError,
    check_database_connection,
)
from apps.api.app.core.system import API_VERSION, SERVICE_NAME

HEALTH_CHECK_TIMEOUT_SECONDS = 2.0
SATELLITE_HEALTH_PATH = "/health"
SCIENTIFIC_HEALTH_PATH = "/api/v1/health"

DatabaseChecker = Callable[[], dict[str, Any]]
HttpClientFactory = Callable[[float], httpx.AsyncClient]

router = APIRouter(tags=["System"])


class DependencyHealth(BaseModel):
    """Estado estructurado de una dependencia individual del piloto."""

    status: Literal["ok", "degraded", "error"]
    healthy: bool
    detail: str
    http_status: int | None = None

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
    satellite: Literal["ok", "unavailable"]
    scientific: Literal["ok", "unavailable"]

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


def _default_http_client_factory(timeout_seconds: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=timeout_seconds)


def get_health_http_client_factory() -> HttpClientFactory:
    """Proveedor inyectable del cliente HTTP asíncrono para sondeos de salud."""
    return _default_http_client_factory


def _authenticate_gateway_health(
    payload: Annotated[dict[str, Any], Security(verify_supabase_jwt)],
) -> GatewayAuthContext:
    """Valida el Bearer token del endpoint de salud del Gateway.

    Comportamiento según disponibilidad de PostgreSQL:
    - Base de datos disponible: valida en PostgreSQL que el usuario exista, esté
      activo y que su sesión (`sid`) siga vigente mediante `get_current_user`
      (responde `401` si el usuario está inactivo o la sesión fue revocada).
    - Base de datos caída o no configurada (`DatabaseUnavailableError` /
      `DatabaseNotConfiguredError`): únicamente se valida la firma criptográfica
      y vigencia del JWT (`verify_supabase_jwt`) y se devuelve `database_down=True`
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


def _evaluate_http_health_response(
    response: httpx.Response,
) -> DependencyHealth:
    """Evalúa la respuesta HTTP de un microservicio sin exponer datos internos."""
    if response.status_code != 200:
        return DependencyHealth(
            status="error",
            healthy=False,
            detail=f"Respuesta HTTP inesperada ({response.status_code}).",
            http_status=response.status_code,
        )

    try:
        payload = response.json()
    except ValueError:
        return DependencyHealth(
            status="error",
            healthy=False,
            detail="Respuesta de salud con formato inválido.",
            http_status=response.status_code,
        )

    if not isinstance(payload, dict):
        return DependencyHealth(
            status="error",
            healthy=False,
            detail="Respuesta de salud con formato inválido.",
            http_status=response.status_code,
        )

    reported_status = str(payload.get("status", "")).strip().lower()
    if reported_status == "ok":
        return DependencyHealth(
            status="ok",
            healthy=True,
            detail="Servicio operativo.",
            http_status=response.status_code,
        )

    status_label = reported_status or "desconocido"
    return DependencyHealth(
        status="degraded",
        healthy=False,
        detail=f"El servicio reportó estado '{status_label}'.",
        http_status=response.status_code,
    )


async def probe_http_dependency(
    client: httpx.AsyncClient,
    *,
    base_url: str,
    health_path: str,
    headers: dict[str, str],
) -> DependencyHealth:
    """Consulta el endpoint de salud de un microservicio con error controlado."""
    normalized_base = base_url.strip().rstrip("/")
    if not normalized_base:
        return DependencyHealth(
            status="error",
            healthy=False,
            detail="URL del servicio no configurada.",
        )

    target_url = f"{normalized_base}{health_path}"
    try:
        response = await client.get(target_url, headers=headers)
    except httpx.TimeoutException:
        return DependencyHealth(
            status="error",
            healthy=False,
            detail="Tiempo de espera agotado al consultar el servicio.",
        )
    except httpx.RequestError:
        return DependencyHealth(
            status="error",
            healthy=False,
            detail="Servicio no disponible o error de conexión.",
        )

    return _evaluate_http_health_response(response)


async def check_pilot_dependencies(
    *,
    db_checker: DatabaseChecker,
    satellite_url: str,
    scientific_url: str,
    correlation_id: str | None = None,
    timeout_seconds: float = HEALTH_CHECK_TIMEOUT_SECONDS,
    http_client_factory: HttpClientFactory | None = None,
) -> tuple[dict[str, Any], dict[str, DependencyHealth], list[str]]:
    """Comprueba database, satellite y scientific en paralelo."""
    headers: dict[str, str] = {}
    if correlation_id:
        headers["X-Correlation-ID"] = correlation_id

    factory = (
        _default_http_client_factory
        if http_client_factory is None
        else http_client_factory
    )
    async with factory(timeout_seconds) as client:
        db_status, satellite_health, scientific_health = await asyncio.gather(
            asyncio.to_thread(_safe_check_database, db_checker),
            probe_http_dependency(
                client,
                base_url=satellite_url,
                health_path=SATELLITE_HEALTH_PATH,
                headers=headers,
            ),
            probe_http_dependency(
                client,
                base_url=scientific_url,
                health_path=SCIENTIFIC_HEALTH_PATH,
                headers=headers,
            ),
        )

    dependencies: dict[str, DependencyHealth] = {
        "database": _build_database_dependency_health(db_status),
        "satellite": satellite_health,
        "scientific": scientific_health,
    }
    unhealthy_dependencies = [
        name for name, state in dependencies.items() if not state.healthy
    ]
    return db_status, dependencies, unhealthy_dependencies


@router.get(
    "/api/v1/health/dependencies",
    response_model=GatewayHealthResponse,
    summary="Salud agregada: PostgreSQL, satellite y scientific (S3-28)",
)
async def health_dependencies(
    request: Request,
    config: Annotated[Settings, Depends(get_health_settings)],
    db_checker: Annotated[DatabaseChecker, Depends(get_database_health_checker)],
    http_client_factory: Annotated[
        HttpClientFactory, Depends(get_health_http_client_factory)
    ],
) -> GatewayHealthResponse:
    correlation_id = getattr(request.state, "correlation_id", None)
    db_status, dependencies, unhealthy = await check_pilot_dependencies(
        db_checker=db_checker,
        satellite_url=config.satellite_service_url,
        scientific_url=config.scientific_service_url,
        correlation_id=correlation_id,
        http_client_factory=http_client_factory,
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
    request: Request,
    auth_context: Annotated[
        GatewayAuthContext, Depends(_authenticate_gateway_health)
    ],
    config: Annotated[Settings, Depends(get_health_settings)],
    db_checker: Annotated[DatabaseChecker, Depends(get_database_health_checker)],
    http_client_factory: Annotated[
        HttpClientFactory, Depends(get_health_http_client_factory)
    ],
) -> JSONResponse:
    correlation_id = getattr(request.state, "correlation_id", None)
    effective_db_checker: DatabaseChecker = (
        (lambda: {"status": "error", "detail": "Base de datos no disponible."})
        if auth_context["database_down"]
        else db_checker
    )
    _db_status, dependencies, unhealthy = await check_pilot_dependencies(
        db_checker=effective_db_checker,
        satellite_url=config.satellite_service_url,
        scientific_url=config.scientific_service_url,
        correlation_id=correlation_id,
        http_client_factory=http_client_factory,
    )
    payload = GatewayStatusResponse(
        status="ok" if not unhealthy else "degraded",
        revision=config.deployed_commit,
        dependencies=GatewayDependenciesStatus(
            core_database="ok" if dependencies["database"].healthy else "error",
            satellite="ok" if dependencies["satellite"].healthy else "unavailable",
            scientific="ok" if dependencies["scientific"].healthy else "unavailable",
        ),
    )
    return JSONResponse(
        status_code=200 if payload.status == "ok" else 503,
        content=payload.model_dump(),
        headers={"Cache-Control": "no-store"},
    )
