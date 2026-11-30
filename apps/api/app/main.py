import logging
from typing import Annotated

from fastapi import Depends, FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request

from apps.api.app.core.auth import AuthException
from apps.api.app.core.auth import router as auth_router
from apps.api.app.core.config import Settings, settings
from apps.api.app.core.correlation import resolve_correlation_id
from apps.api.app.core.dependencies import require_permission
from apps.api.app.core.handlers import (
    INTERNAL_ERROR_MESSAGE,
    auth_exception_handler,
    global_exception_handler,
    resolve_request_correlation_id,
)
from apps.api.app.core.system import API_VERSION, SERVICE_NAME
from apps.api.app.core.system import router as system_router
from apps.api.app.domains.catalog.controller_catalog import (
    router as catalog_router,
)
from apps.api.app.domains.dataset.controller_dataset import (
    router as dataset_router,
)
from apps.api.app.domains.identity.controller_identity import (
    router as identity_router,
)
from apps.api.app.domains.ingestion.controller_ingestion import (
    router as ingestion_router,
)
from apps.api.app.domains.internal.controller_internal import (
    router as internal_router,
)
from apps.api.app.domains.library.controller_library import (
    router as library_router,
)
from apps.api.app.domains.library.review_requests_controller_library import (
    router as library_review_requests_router,
)
from apps.api.app.domains.library.version_reviews_controller_library import (
    router as library_version_reviews_router,
)
from apps.api.app.domains.reports.controller_reports import router as reports_router
from apps.api.app.gateway.controller_gateway import router as gateway_router
from apps.api.app.gateway.executions_bridge import (
    router as executions_bridge_router,
)
from apps.api.app.gateway.health_gateway import (
    DatabaseChecker,
    GatewayHealthResponse,
    HttpClientFactory,
    check_pilot_dependencies,
    get_database_health_checker,
    get_health_http_client_factory,
    get_health_settings,
)
from apps.scientific.app.domains.execution.controller_execution import (
    router as execution_router,
)

tags_metadata = [
    {"name": "System", "description": "Endpoints del sistema."},
    {"name": "Auth", "description": "Autenticación de usuarios."},
    {"name": "Organizations", "description": "Gestión de organizaciones de usuarios."},
    {"name": "Catalog", "description": "Catálogo de lagos y estaciones."},
    {"name": "Dashboard", "description": "Resumen de métricas del dashboard."},
    {"name": "Imports", "description": "Importación idempotente de archivos."},
    {"name": "Ingestion", "description": "Registro de insumos preparados."},
    {"name": "Library", "description": "Carga y gestión de archivos de biblioteca."},
    {"name": "Samples", "description": "Consulta de muestras limnológicas."},
    {"name": "Observations", "description": "Observaciones espectrales."},
    {"name": "Datasets", "description": "Versionado y manifiestos de datasets."},
    {"name": "Manifests", "description": "Trazabilidad y validación criptográfica."},
    {
        "name": "Library",
        "description": (
            "Módulo habilitable y versionado de recursos de biblioteca, "
            "revisión, publicación y auditoría."
        ),
    },
    {
        "name": "Reports",
        "description": "Reportes privados sobre lagos y estaciones (S3-71 / S3-63).",
    },
]

logger = logging.getLogger(__name__)

app = FastAPI(
    title="AquaBloom Sur API",
    description="API REST para el manejo de usuarios, control de roles y catálogo de lagos.",
    version="v1",
    servers=[{"url": "http://localhost:8000"}],
    openapi_tags=tags_metadata,
)

COMMON_RESPONSES = {
    404: {
        "description": "Not Found",
        "content": {
            "application/json": {
                "example": {
                    "error": "Not Found",
                    "message": "Recurso no encontrado",
                }
            }
        },
    },
    422: {
        "description": "Validation Error",
        "content": {
            "application/json": {
                "example": {
                    "error": "Validation Error",
                    "message": "Parámetros inválidos",
                    "details": [],
                }
            }
        },
    },
    500: {
        "description": "Internal Server Error",
        "content": {
            "application/json": {
                "example": {
                    "error": "Internal Error",
                    "message": "Error inesperado",
                }
            }
        },
    },
}


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request, exc):
    if exc.status_code >= 500:
        correlation_id = resolve_request_correlation_id(request)
        logger.error(
            "Error HTTP interno | correlation_id=%s | status_code=%s | method=%s | path=%s",
            correlation_id,
            exc.status_code,
            request.method,
            request.url.path,
            extra={
                "correlation_id": correlation_id,
                "status_code": exc.status_code,
            },
        )
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": "InternalServerError",
                "message": INTERNAL_ERROR_MESSAGE,
            },
            headers={"X-Correlation-ID": correlation_id},
        )
    content = {
        "error": "Not Found" if exc.status_code == 404 else "HTTP Error",
        "message": str(exc.detail),
    }
    error_code = (exc.headers or {}).get("X-Error-Code")
    if error_code:
        content["code"] = error_code
    return JSONResponse(
        status_code=exc.status_code,
        content=content,
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request, exc):
    return JSONResponse(
        status_code=422,
        content={
            "error": "Validation Error",
            "message": "Parámetros de entrada inválidos",
            "details": jsonable_encoder(exc.errors()),
        },
    )


app.add_exception_handler(AuthException, auth_exception_handler)
app.add_exception_handler(Exception, global_exception_handler)

app.include_router(auth_router)
app.include_router(system_router)
app.include_router(gateway_router)
app.include_router(executions_bridge_router)
app.include_router(identity_router)
app.include_router(catalog_router)
app.include_router(ingestion_router)
app.include_router(library_router, responses=COMMON_RESPONSES)
app.include_router(dataset_router, responses=COMMON_RESPONSES)
app.include_router(execution_router)
app.include_router(reports_router, responses=COMMON_RESPONSES)
app.include_router(internal_router)
app.include_router(library_review_requests_router, responses=COMMON_RESPONSES)
app.include_router(library_version_reviews_router, responses=COMMON_RESPONSES)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Authorization",
        "Content-Type",
        "Accept",
        "X-Idempotency-Key",
        "X-Correlation-ID",
        "X-Request-ID",
        "X-Organization-ID",
    ],
    expose_headers=["X-Correlation-ID"],
)


@app.middleware("http")
async def correlation_middleware(request: Request, call_next):
    correlation_id = resolve_correlation_id(
        request.headers.get("X-Correlation-ID")
        or request.headers.get("X-Request-ID")
        or request.headers.get("correlation_id")
    )
    request.state.correlation_id = correlation_id
    logger.info(
        "Solicitud recibida por Gateway | correlation_id=%s",
        correlation_id,
        extra={
            "correlation_id": correlation_id,
            "request_method": request.method,
            "request_path": request.url.path,
        },
    )
    response = await call_next(request)
    response.headers["X-Correlation-ID"] = correlation_id
    return response


@app.get("/")
def read_root():
    return {"message": f"API inicializada en ambiente: {settings.environment}"}


@app.get("/api/v1/health", response_model=GatewayHealthResponse, tags=["System"])
async def health_check(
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


@app.get(
    "/api/test-permission",
    dependencies=[Depends(require_permission("admin"))],
    tags=["System"],
)
def test_permission_route() -> dict:
    return {"message": "Acceso permitido. Tienes el rol correcto."}
