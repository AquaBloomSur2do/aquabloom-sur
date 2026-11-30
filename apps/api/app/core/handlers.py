import logging

from fastapi import Request
from fastapi.responses import JSONResponse

from apps.api.app.core.auth import AuthException
from apps.api.app.core.correlation import resolve_correlation_id
from apps.api.app.domains.identity.schemas_identity import ErrorResponse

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


async def global_exception_handler(request: Request, exc: Exception):
    correlation_id = resolve_request_correlation_id(request)
    logger.error(
        "Error no controlado | correlation_id=%s | exception_type=%s | method=%s | path=%s",
        correlation_id,
        type(exc).__name__,
        request.method,
        request.url.path,
        extra={
            "correlation_id": correlation_id,
            "exception_type": type(exc).__name__,
        },
    )
    error_content = ErrorResponse(
        error="InternalServerError", message=INTERNAL_ERROR_MESSAGE
    )
    return JSONResponse(
        status_code=500,
        content=error_content.model_dump(),
        headers={"X-Correlation-ID": correlation_id},
    )


async def auth_exception_handler(request: Request, exc: AuthException):
    error_content = ErrorResponse(
        error="Unauthorized", message=exc.message, details=exc.details
    )
    return JSONResponse(status_code=401, content=error_content.model_dump())
