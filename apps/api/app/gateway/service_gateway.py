import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any


import httpx
from fastapi import Request, Response, status
from fastapi.responses import JSONResponse

from apps.api.app.core.config import Settings, settings
from apps.api.app.core.correlation import resolve_correlation_id

logger = logging.getLogger(__name__)

PROXY_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "HEAD"]
HOP_BY_HOP_HEADERS = {
    "connection",
    "content-length",
    "host",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
}
RESPONSE_HEADERS_TO_DROP = HOP_BY_HOP_HEADERS | {"content-encoding"}

DEPENDENCY_UNAVAILABLE_ERROR = "ServiceUnavailable"
DEPENDENCY_UNAVAILABLE_MESSAGE = "La dependencia solicitada no está disponible."

GATEWAY_TIMEOUT_ERROR = "GatewayTimeout"
GATEWAY_TIMEOUT_MESSAGE = (
    "La dependencia excedió el tiempo límite configurado."
)

PAYLOAD_TOO_LARGE_ERROR = "PayloadTooLarge"
PAYLOAD_TOO_LARGE_MESSAGE = (
    "El cuerpo de la solicitud excede el límite configurado en el Gateway."
)
HTTP_413_STATUS_CODE = getattr(status, "HTTP_413_CONTENT_TOO_LARGE", 413)


@dataclass(frozen=True, slots=True)
class GatewayLimits:
    """Límites operativos vigentes para el reenvío de solicitudes del Gateway."""

    upstream_timeout_seconds: float
    connect_timeout_seconds: float
    max_request_body_bytes: int


def resolve_gateway_limits(config: Settings | None = None) -> GatewayLimits:
    """Resuelve los límites del Gateway garantizando invariantes seguras."""
    cfg = config or settings
    upstream_timeout = float(cfg.gateway_upstream_timeout_seconds)
    connect_timeout = min(
        float(cfg.gateway_connect_timeout_seconds),
        upstream_timeout,
    )
    max_body_bytes = int(cfg.gateway_max_request_body_bytes)
    return GatewayLimits(
        upstream_timeout_seconds=upstream_timeout,
        connect_timeout_seconds=connect_timeout,
        max_request_body_bytes=max_body_bytes,
    )


def _extract_declared_content_length(request: Request) -> int | None:
    raw_value = request.headers.get("content-length")
    if raw_value is None:
        return None
    try:
        parsed = int(raw_value.strip())
    except ValueError:
        return None
    return parsed if parsed >= 0 else None


def _build_payload_too_large_response(
    *,
    correlation_id: str,
    max_body_bytes: int,
) -> JSONResponse:
    return JSONResponse(
        status_code=HTTP_413_STATUS_CODE,
        content={
            "error": PAYLOAD_TOO_LARGE_ERROR,
            "message": PAYLOAD_TOO_LARGE_MESSAGE,
            "details": {
                "max_body_bytes": max_body_bytes,
                "correlation_id": correlation_id,
            },
        },
        headers={"X-Correlation-ID": correlation_id},
    )


def _build_gateway_timeout_response(
    *,
    correlation_id: str,
    timeout_seconds: float,
) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_504_GATEWAY_TIMEOUT,
        content={
            "error": GATEWAY_TIMEOUT_ERROR,
            "message": GATEWAY_TIMEOUT_MESSAGE,
            "details": {
                "timeout_seconds": timeout_seconds,
                "correlation_id": correlation_id,
            },
        },
        headers={"X-Correlation-ID": correlation_id},
    )


def _configure_client_timeout(
    client: Any,
    limits: GatewayLimits,
) -> None:
    if hasattr(client, "timeout"):
        client.timeout = httpx.Timeout(
            timeout=limits.upstream_timeout_seconds,
            connect=limits.connect_timeout_seconds,
        )


async def forward_proxy_request(
    request: Request,
    service_url: str,
    path: str = "",
) -> Response:
    correlation_id = getattr(request.state, "correlation_id", None) or (
        request.headers.get("x-correlation-id")
        or request.headers.get("x-request-id")
        or request.headers.get("correlation_id")
    )
    correlation_id = resolve_correlation_id(correlation_id)
    limits = resolve_gateway_limits()

    declared_length = _extract_declared_content_length(request)
    if (
        declared_length is not None
        and declared_length > limits.max_request_body_bytes
    ):
        logger.warning(
            "Solicitud rechazada por tamaño excedido en Gateway | "
            "correlation_id=%s | declared_bytes=%d | max_bytes=%d",
            correlation_id,
            declared_length,
            limits.max_request_body_bytes,
            extra={
                "correlation_id": correlation_id,
                "upstream_service": service_url,
                "request_method": request.method,
                "max_body_bytes": limits.max_request_body_bytes,
            },
        )
        return _build_payload_too_large_response(
            correlation_id=correlation_id,
            max_body_bytes=limits.max_request_body_bytes,
        )

    body = await request.body()
    if len(body) > limits.max_request_body_bytes:
        logger.warning(
            "Cuerpo de solicitud excede el límite del Gateway | "
            "correlation_id=%s | body_bytes=%d | max_bytes=%d",
            correlation_id,
            len(body),
            limits.max_request_body_bytes,
            extra={
                "correlation_id": correlation_id,
                "upstream_service": service_url,
                "request_method": request.method,
                "max_body_bytes": limits.max_request_body_bytes,
            },
        )
        return _build_payload_too_large_response(
            correlation_id=correlation_id,
            max_body_bytes=limits.max_request_body_bytes,
        )

    headers = {
        name: value
        for name, value in request.headers.items()
        if name.lower() not in HOP_BY_HOP_HEADERS
    }
    headers["X-Correlation-ID"] = correlation_id

    target_url = f"{service_url.rstrip('/')}/{path.lstrip('/')}"
    if request.url.query:
        target_url = f"{target_url}?{request.url.query}"

    started = time.perf_counter()
    try:
        async with httpx.AsyncClient() as client:
            _configure_client_timeout(client, limits)
            upstream_response = await asyncio.wait_for(
                client.request(
                    request.method,
                    target_url,
                    headers=headers,
                    content=body,
                ),
                timeout=limits.upstream_timeout_seconds,
            )
    except (
        TimeoutError,
        httpx.ReadTimeout,
        httpx.WriteTimeout,
        httpx.PoolTimeout,
    ):
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        logger.warning(
            "Tiempo límite excedido en Gateway | correlation_id=%s | "
            "timeout_seconds=%s | elapsed_ms=%.2f",
            correlation_id,
            limits.upstream_timeout_seconds,
            elapsed_ms,
            extra={
                "correlation_id": correlation_id,
                "upstream_service": service_url,
                "request_method": request.method,
                "timeout_seconds": limits.upstream_timeout_seconds,
                "elapsed_ms": elapsed_ms,
            },
        )
        return _build_gateway_timeout_response(
            correlation_id=correlation_id,
            timeout_seconds=limits.upstream_timeout_seconds,
        )
    except httpx.TransportError:
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        logger.warning(
            "Dependencia no disponible en Gateway | correlation_id=%s | "
            "elapsed_ms=%.2f",
            correlation_id,
            elapsed_ms,
            extra={
                "correlation_id": correlation_id,
                "upstream_service": service_url,
                "request_method": request.method,
                "elapsed_ms": elapsed_ms,
            },
        )
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content={
                "error": DEPENDENCY_UNAVAILABLE_ERROR,
                "message": DEPENDENCY_UNAVAILABLE_MESSAGE,
                "details": None,
            },
            headers={"X-Correlation-ID": correlation_id},
        )

    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
    logger.info(
        "Solicitud reenviada por Gateway | correlation_id=%s | "
        "status_code=%d | elapsed_ms=%.2f",
        correlation_id,
        upstream_response.status_code,
        elapsed_ms,
        extra={
            "correlation_id": correlation_id,
            "upstream_service": service_url,
            "request_method": request.method,
            "upstream_status_code": upstream_response.status_code,
            "elapsed_ms": elapsed_ms,
        },
    )

    response_headers = {
        name: value
        for name, value in upstream_response.headers.items()
        if name.lower() not in RESPONSE_HEADERS_TO_DROP
    }
    response_headers["X-Correlation-ID"] = correlation_id
    return Response(
        content=upstream_response.content,
        status_code=upstream_response.status_code,
        headers=response_headers,
    )
