"""Formato uniforme y seguro de errores (RNF-25 / RNF-48 / RF-82).

Toda respuesta de error tiene la forma:

    {"error": "...", "message": "...", "details": ..., "correlation_id": "..."}

(`details` solo aparece cuando hay información adicional permitida)

y repite el `correlation_id` en el header `X-Correlation-ID`. Los 5xx nunca
exponen stack traces, SQL ni mensajes crudos de PostgreSQL.
"""

import logging
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg.errors import IntegrityError
from starlette.exceptions import HTTPException as StarletteHTTPException

from apps.api.app.core.auth import AuthException
from apps.api.app.core.correlation import resolve_correlation_id
from apps.api.app.core.database import (
    DatabaseNotConfiguredError,
    DatabaseUnavailableError,
    classify_constraint_violation,
)

logger = logging.getLogger(__name__)

INTERNAL_ERROR_MESSAGE = "Error interno del servidor."
DATABASE_UNAVAILABLE_MESSAGE = "La base de datos no está disponible. Intenta más tarde."
CORRELATION_HEADER = "X-Correlation-ID"
GENERIC_HTTP_ERROR = "HTTP Error"
HTTP_ERROR_NAMES: dict[int, str] = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    405: "Method Not Allowed",
    406: "Not Acceptable",
    408: "Request Timeout",
    409: "Conflict",
    410: "Gone",
    412: "Precondition Failed",
    413: "Content Too Large",
    415: "Unsupported Media Type",
    422: "Validation Error",
    428: "Precondition Required",
    429: "Too Many Requests",
}


def resolve_request_correlation_id(request: Request) -> str:
    correlation_id = getattr(request.state, "correlation_id", None)
    if correlation_id:
        return correlation_id
    return resolve_correlation_id(
        request.headers.get("X-Correlation-ID")
        or request.headers.get("X-Request-ID")
        or request.headers.get("correlation_id")
    )


def build_error_response(
    request: Request,
    *,
    status_code: int,
    error: str,
    message: str,
    details: Any = None,
    headers: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    """Construye el JSON de error estándar con `correlation_id` en body y header."""
    correlation_id = resolve_request_correlation_id(request)
    content: dict[str, Any] = {"error": error, "message": message}
    if details is not None:
        content["details"] = details
    content["correlation_id"] = correlation_id
    if extra:
        content.update(extra)
    response_headers = dict(headers or {})
    response_headers[CORRELATION_HEADER] = correlation_id
    return JSONResponse(
        status_code=status_code,
        content=jsonable_encoder(content),
        headers=response_headers,
    )


def _log_internal_error(request: Request, status_code: int, exc_type: str) -> None:
    correlation_id = resolve_request_correlation_id(request)
    logger.error(
        "Error interno | correlation_id=%s | status_code=%s | exception_type=%s"
        " | method=%s | path=%s",
        correlation_id,
        status_code,
        exc_type,
        request.method,
        request.url.path,
        extra={
            "correlation_id": correlation_id,
            "status_code": status_code,
            "exception_type": exc_type,
        },
    )


def http_error_name(status_code: int) -> str:
    """Nombre estable del código HTTP para el campo `error` (p. ej. 409 -> "Conflict").

    Se fija una tabla propia porque algunas frases de `http.HTTPStatus` cambiaron
    entre versiones de Python (413, 422). 422 usa "Validation Error", igual que el
    handler de validación y el de restricciones.
    """
    if status_code in HTTP_ERROR_NAMES:
        return HTTP_ERROR_NAMES[status_code]
    try:
        return HTTPStatus(status_code).phrase
    except ValueError:
        return GENERIC_HTTP_ERROR


async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if exc.status_code >= 500:
        _log_internal_error(request, exc.status_code, type(exc).__name__)
        return build_error_response(
            request,
            status_code=exc.status_code,
            error="InternalServerError",
            message=INTERNAL_ERROR_MESSAGE,
        )

    headers = dict(exc.headers or {})
    error_code = headers.get("X-Error-Code")
    return build_error_response(
        request,
        status_code=exc.status_code,
        error=http_error_name(exc.status_code),
        message=str(exc.detail),
        headers=headers,
        extra={"code": error_code} if error_code else None,
    )


async def validation_exception_handler(request: Request, exc: RequestValidationError):
    details = [
        {key: value for key, value in error.items() if key in {"type", "loc", "msg"}}
        for error in exc.errors()
    ]
    return build_error_response(
        request,
        status_code=422,
        error="Validation Error",
        message="Parámetros de entrada inválidos",
        details=details,
    )


async def auth_exception_handler(request: Request, exc: AuthException):
    return build_error_response(
        request,
        status_code=401,
        error="Unauthorized",
        message=exc.message,
        details=exc.details,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def database_unavailable_handler(
    request: Request, exc: DatabaseUnavailableError | DatabaseNotConfiguredError
):
    """PostgreSQL inalcanzable, pool agotado o `DATABASE_URL` ausente: 503 (no 500)."""
    _log_internal_error(request, 503, type(exc).__name__)
    return build_error_response(
        request,
        status_code=503,
        error="ServiceUnavailable",
        message=DATABASE_UNAVAILABLE_MESSAGE,
    )


async def integrity_error_handler(request: Request, exc: IntegrityError):
    """Respaldo para restricciones que el dominio no capturó: 409/422, nunca 503.

    Solo se publica un código estable; jamás SQL, parámetros ni el detalle de
    PostgreSQL (que puede incluir valores de la fila).
    """
    violation = classify_constraint_violation(exc)
    if violation is None:
        return await global_exception_handler(request, exc)
    return build_error_response(
        request,
        status_code=violation.http_status,
        error="Conflict" if violation.http_status == 409 else "Validation Error",
        message=violation.message,
        details={"code": violation.code},
    )


async def global_exception_handler(request: Request, exc: Exception):
    _log_internal_error(request, 500, type(exc).__name__)
    return build_error_response(
        request,
        status_code=500,
        error="InternalServerError",
        message=INTERNAL_ERROR_MESSAGE,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Registra los handlers del formato uniforme en la aplicación."""
    app.add_exception_handler(StarletteHTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    app.add_exception_handler(AuthException, auth_exception_handler)
    app.add_exception_handler(DatabaseUnavailableError, database_unavailable_handler)
    app.add_exception_handler(DatabaseNotConfiguredError, database_unavailable_handler)
    app.add_exception_handler(IntegrityError, integrity_error_handler)
    app.add_exception_handler(Exception, global_exception_handler)
