"""Archivo de la versión de biblioteca sobre PostgreSQL (`ENDPOINTS_API.md`, Biblioteca).

- `PUT .../versions/{version_id}/file?filename=&expected_revision=`: cuerpo crudo
  `.md`/`.txt` UTF-8 de 1 B a 1 MiB (`text/markdown`, `text/plain` u
  `application/octet-stream`). 200 `VersionOutput`; 400, 403, 404, 409, 413, 415.
- `GET .../versions/{version_id}/file`: 200 `text/plain; charset=utf-8` con
  `Content-Disposition: attachment`, `X-Content-SHA256` y `no-store`; 404, 409.
- `DELETE .../versions/{version_id}/file?expected_revision=`: 204 sin cuerpo; MFA
  reciente en producción; 403, 404, 409.

Los errores de reglas responden `{"error": "<código>", "message", "correlation_id"}`
igual que el resto de la biblioteca.
"""

from __future__ import annotations

from typing import Annotated, Any
from urllib.parse import quote
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from apps.api.app.core.auth import get_current_principal, get_current_user
from apps.api.app.core.config import settings
from apps.api.app.core.handlers import (
    build_error_response,
    resolve_request_correlation_id,
)
from apps.api.app.core.security_guards import require_recent_mfa
from apps.api.app.domains.library import files_service_library as service
from apps.api.app.domains.library.access_service_library import LibraryRuleError
from apps.api.app.domains.library.files_model_library import STORED_CONTENT_TYPE
from apps.api.app.domains.library.resources_schemas_library import VersionOutput

router = APIRouter(prefix="/api/v1/library", tags=["Library"])

FILE_PATH = "/resources/{resource_id}/versions/{version_id}/file"
NO_STORE = "no-store"

_TEXT_BODY_SCHEMA = {"type": "string", "format": "binary"}
UPLOAD_OPENAPI = {
    "requestBody": {
        "required": True,
        "description": "Archivo `.md` o `.txt` UTF-8 de 1 byte a 1 MiB.",
        "content": {
            media_type: {"schema": _TEXT_BODY_SCHEMA}
            for media_type in (
                "text/markdown",
                "text/plain",
                "application/octet-stream",
            )
        },
    }
}


def _rule_error_body(description: str, code: str) -> dict[str, Any]:
    return {
        "description": description,
        "content": {
            "application/json": {
                "example": {
                    "error": code,
                    "message": description,
                    "correlation_id": "56b61000-9d1e-4c71-af3b-000000000032",
                }
            }
        },
    }


def _rule_error_response(request: Request, exc: LibraryRuleError) -> JSONResponse:
    return build_error_response(
        request, status_code=exc.status_code, error=exc.code, message=exc.message
    )


def is_production() -> bool:
    """`ENVIRONMENT=production`: el `DELETE` exige MFA reciente."""
    return settings.environment.strip().lower() == "production"


def require_recent_mfa_in_production(
    current_user: Annotated[dict[str, Any], Depends(get_current_user)],
) -> None:
    """Contrato: "MFA reciente en producción"; fuera de producción basta la sesión."""
    if is_production():
        require_recent_mfa()(current_user)


async def _read_body(request: Request) -> bytes:
    """Lee el cuerpo por bloques y corta con 413 apenas supera 1 MiB."""
    declared = request.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > service.MAX_FILE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="El archivo supera el máximo de 1 MiB.",
        )
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > service.MAX_FILE_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="El archivo supera el máximo de 1 MiB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _content_disposition(filename: str) -> str:
    ascii_name = filename.encode("ascii", "ignore").decode("ascii") or "archivo.txt"
    header = f'attachment; filename="{ascii_name}"'
    if ascii_name != filename:
        header += f"; filename*=UTF-8''{quote(filename)}"
    return header


@router.put(
    FILE_PATH,
    response_model=VersionOutput,
    openapi_extra=UPLOAD_OPENAPI,
    responses={
        400: _rule_error_body("Nombre o contenido inválido.", "invalid_request"),
        403: _rule_error_body(
            "Solo el propietario autor puede cambiar el archivo.", "forbidden"
        ),
        404: _rule_error_body("Versión ausente o sin visibilidad.", "not_found"),
        409: _rule_error_body("Estado, revisión o cuota.", "version_conflict"),
        413: {"description": "El archivo supera 1 MiB."},
        415: {
            "description": "Content-Type distinto de text/markdown, text/plain u application/octet-stream."
        },
        429: {
            "description": "Límite de escrituras de biblioteca; incluye Retry-After."
        },
    },
)
async def upload_library_version_file(
    resource_id: UUID,
    version_id: UUID,
    request: Request,
    filename: Annotated[str, Query(min_length=1, max_length=80)],
    expected_revision: Annotated[int, Query(ge=1)],
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Any:
    if service.media_type_of(request.headers.get("content-type")) not in (
        service.ALLOWED_MEDIA_TYPES
    ):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Content-Type debe ser text/markdown, text/plain u application/octet-stream.",
        )
    content = await _read_body(request)
    try:
        name = service.validate_filename(filename)
        service.validate_text(content)
        return await run_in_threadpool(
            service.upload_file,
            resource_id,
            version_id,
            filename=name,
            content=content,
            expected_revision=expected_revision,
            principal=principal,
            correlation_id=resolve_request_correlation_id(request),
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)


@router.get(
    FILE_PATH,
    response_class=Response,
    responses={
        200: {
            "description": "Bytes UTF-8 del archivo.",
            "content": {STORED_CONTENT_TYPE: {"schema": {"type": "string"}}},
        },
        404: _rule_error_body("Versión invisible o sin archivo.", "not_found"),
        409: _rule_error_body("El checksum guardado no coincide.", "version_conflict"),
    },
)
async def download_library_version_file(
    resource_id: UUID,
    version_id: UUID,
    request: Request,
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Response:
    try:
        download = await run_in_threadpool(
            service.download_file, resource_id, version_id, principal=principal
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)
    except service.FileIntegrityError:
        return build_error_response(
            request,
            status_code=status.HTTP_409_CONFLICT,
            error="version_conflict",
            message="El archivo guardado no coincide con su checksum.",
        )
    return Response(
        content=download.content,
        media_type=STORED_CONTENT_TYPE,
        headers={
            "Content-Disposition": _content_disposition(download.filename),
            "X-Content-SHA256": download.checksum,
            "Cache-Control": NO_STORE,
        },
    )


@router.delete(
    FILE_PATH,
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    dependencies=[Depends(require_recent_mfa_in_production)],
    responses={
        403: _rule_error_body(
            "Solo el propietario autor puede borrar el archivo.", "forbidden"
        ),
        404: _rule_error_body(
            "Versión ausente, sin visibilidad o sin archivo.", "not_found"
        ),
        409: _rule_error_body("Estado o revisión.", "version_conflict"),
        429: {
            "description": "Límite de escrituras de biblioteca; incluye Retry-After."
        },
    },
)
async def delete_library_version_file(
    resource_id: UUID,
    version_id: UUID,
    request: Request,
    expected_revision: Annotated[int, Query(ge=1)],
    principal: Annotated[dict[str, Any], Depends(get_current_principal)],
) -> Response:
    try:
        await run_in_threadpool(
            service.delete_file,
            resource_id,
            version_id,
            expected_revision=expected_revision,
            principal=principal,
            correlation_id=resolve_request_correlation_id(request),
        )
    except LibraryRuleError as exc:
        return _rule_error_response(request, exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
