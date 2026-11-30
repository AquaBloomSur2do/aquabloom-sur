import logging

from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request

from apps.scientific.app.core.config import settings
from apps.scientific.app.core.correlation import resolve_correlation_id
from apps.scientific.app.domains.execution.controller_execution import (
    router as execution_router,
)
from apps.scientific.app.domains.model_scope.controller_model_scope import (
    router as model_scope_router,
)
from apps.scientific.app.domains.prediction.controller_prediction import (
    router as prediction_router,
)

tags_metadata = [
    {"name": "System", "description": "Endpoints del sistema."},
    {"name": "Scientific", "description": "Entrenamiento de modelos y estimaciones."},
    {
        "name": "Executions",
        "description": "Ejecución y estado de trabajos científicos.",
    },
]

logger = logging.getLogger(__name__)

INTERNAL_ERROR_MESSAGE = "Error interno del servidor."


def resolve_request_correlation_id(request: Request) -> str:
    correlation_id = getattr(request.state, "correlation_id", None)
    if correlation_id:
        return correlation_id
    return resolve_correlation_id(
        request.headers.get("X-Correlation-ID")
        or request.headers.get("X-Request-ID")
        or request.headers.get("correlation_id")
    )


def create_app() -> FastAPI:
    application = FastAPI(
        title="AquaBloom Sur Scientific API",
        description="Microservicio científico para el piloto de estimaciones de Clorofila-a.",
        version="v1",
        servers=[{"url": "http://localhost:8003"}],
        openapi_tags=tags_metadata,
    )

    @application.middleware("http")
    async def correlation_middleware(request: Request, call_next):
        correlation_id = resolve_correlation_id(
            request.headers.get("X-Correlation-ID")
            or request.headers.get("X-Request-ID")
            or request.headers.get("correlation_id")
        )
        request.state.correlation_id = correlation_id
        logger.info(
            "Solicitud recibida por Scientific | correlation_id=%s",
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

    @application.exception_handler(StarletteHTTPException)
    async def http_exception_handler(request, exc):
        if exc.status_code >= 500:
            correlation_id = resolve_request_correlation_id(request)
            logger.error(
                "Error HTTP interno en Scientific | correlation_id=%s | status_code=%s | method=%s | path=%s",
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
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": "Not Found" if exc.status_code == 404 else "HTTP Error",
                "message": str(exc.detail),
            },
        )

    @application.exception_handler(Exception)
    async def global_exception_handler(request, exc):
        correlation_id = resolve_request_correlation_id(request)
        logger.error(
            "Error no controlado en Scientific | correlation_id=%s | exception_type=%s | method=%s | path=%s",
            correlation_id,
            type(exc).__name__,
            request.method,
            request.url.path,
            extra={
                "correlation_id": correlation_id,
                "exception_type": type(exc).__name__,
            },
        )
        return JSONResponse(
            status_code=500,
            content={
                "error": "InternalServerError",
                "message": INTERNAL_ERROR_MESSAGE,
            },
            headers={"X-Correlation-ID": correlation_id},
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(request, exc):
        return JSONResponse(
            status_code=422,
            content={
                "error": "Validation Error",
                "message": "Parámetros de entrada inválidos",
                "details": jsonable_encoder(exc.errors()),
            },
        )

    application.include_router(execution_router)
    application.include_router(model_scope_router)
    application.include_router(prediction_router)

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "Accept",
            "X-Idempotency-Key",
            "X-Internal-Token",
            "X-Organization-ID",
            "X-Correlation-ID",
            "X-Request-ID",
        ],
        expose_headers=["X-Correlation-ID"],
    )

    @application.get("/")
    def read_root():
        return {
            "message": f"Servicio Scientific inicializado en ambiente: {settings.environment}"
        }

    @application.get("/api/v1/health", tags=["System"])
    def health_check():
        return {
            "service": "AquaBloom Sur Scientific API",
            "version": "v1",
            "status": "ok",
        }

    return application


app = create_app()
