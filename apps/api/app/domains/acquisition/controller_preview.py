"""Vista satelital del lago (Copernicus Sentinel-2 L2A).

- `GET /api/v1/lakes/{lake_id}/satellite-preview/scenes`: escenas del período y el
  rectángulo [oeste, sur, este, norte] que cubre cada imagen.
- `GET /api/v1/lakes/{lake_id}/satellite-preview/image`: PNG en color real o NDCI.

Ambas con sesión. 503 si no está habilitada, 404 lago inexistente o inactivo,
422 período o escena no válidos, 429 cupo por hora, 502/503 si Copernicus falla.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status

from apps.api.app.core.auth import get_current_principal
from apps.api.app.core.handlers import build_error_response
from apps.api.app.domains.acquisition import service_preview
from apps.api.app.domains.acquisition.domain_preview import PreviewError, PreviewKind
from apps.api.app.domains.acquisition.schemas_preview import PreviewSceneList

router = APIRouter(prefix="/api/v1/lakes", tags=["Satellite"])

DISABLED_DETAIL = (
    "La vista satelital de Copernicus no está habilitada en este servidor."
)
BUSY_DETAIL = "Copernicus no respondió a tiempo; intenta de nuevo en unos minutos."
REJECTED_DETAIL = "Copernicus no pudo generar la vista de esta escena."

PREVIEW_ERRORS: dict[int | str, dict[str, Any]] = {
    404: {"description": "Lago inexistente o inactivo"},
    422: {"description": "Período o escena no válidos"},
    429: {"description": "Se alcanzó el cupo por hora"},
    502: {"description": "Copernicus rechazó la solicitud"},
    503: {"description": "Vista no habilitada o Copernicus no disponible"},
}


UNPROCESSABLE = 422
NO_STORE = {"Cache-Control": "no-store"}


def _lake_not_found(lake_id: UUID) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_404_NOT_FOUND,
        detail=f"El lago con id {lake_id} no existe o no está activo.",
    )


def _unavailable(request: Request, message: str, *, retry: bool) -> Response:
    """5xx con mensaje propio: `HTTPException` 5xx se reescribe como error interno."""
    headers = {**NO_STORE, "Retry-After": "60"} if retry else dict(NO_STORE)
    return build_error_response(
        request,
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        error="ServiceUnavailable",
        message=message,
        headers=headers,
    )


def _provider_error(request: Request, error: PreviewError) -> Response:
    if error.code == "invalid_scene":
        raise HTTPException(
            status_code=UNPROCESSABLE,
            detail="Identificador de escena Sentinel-2 L2A no válido.",
        )
    if error.code == "invalid_lake_geometry":
        raise HTTPException(
            status_code=UNPROCESSABLE,
            detail="El contorno del lago no permite generar la vista.",
        )
    if error.retryable:
        return _unavailable(request, BUSY_DETAIL, retry=True)
    return build_error_response(
        request,
        status_code=status.HTTP_502_BAD_GATEWAY,
        error="BadGateway",
        message=REJECTED_DETAIL,
        headers=NO_STORE,
    )


@router.get(
    "/{lake_id}/satellite-preview/scenes",
    response_model=PreviewSceneList,
    responses=PREVIEW_ERRORS,
)
def list_preview_scenes(
    lake_id: UUID,
    request: Request,
    response: Response,
    start_date: Annotated[
        date, Query(description="Fecha inicial inclusiva (Santiago)")
    ],
    end_date: Annotated[date, Query(description="Fecha final inclusiva (Santiago)")],
    principal: dict = Depends(get_current_principal),  # noqa: B008
) -> Any:
    response.headers["Cache-Control"] = "no-store"
    try:
        return service_preview.list_scenes(
            lake_id, start_date=start_date, end_date=end_date, user_id=principal["sub"]
        )
    except service_preview.PreviewDisabledError:
        return _unavailable(request, DISABLED_DETAIL, retry=False)
    except service_preview.PreviewLakeNotFoundError:
        raise _lake_not_found(lake_id) from None
    except ValueError as exc:
        raise HTTPException(status_code=UNPROCESSABLE, detail=str(exc)) from None
    except PreviewError as exc:
        return _provider_error(request, exc)


@router.get(
    "/{lake_id}/satellite-preview/image",
    response_class=Response,
    responses={
        200: {"content": {"image/png": {}}, "description": "Imagen PNG del lago"},
        **PREVIEW_ERRORS,
    },
)
def get_preview_image(
    lake_id: UUID,
    request: Request,
    scene_id: Annotated[str, Query(min_length=20, max_length=160)],
    kind: Annotated[PreviewKind, Query(description="true_color o ndci")] = "true_color",
    principal: dict = Depends(get_current_principal),  # noqa: B008
) -> Response:
    try:
        image = service_preview.render_image(
            lake_id, scene_id=scene_id, kind=kind, user_id=principal["sub"]
        )
    except service_preview.PreviewDisabledError:
        return _unavailable(request, DISABLED_DETAIL, retry=False)
    except service_preview.PreviewLakeNotFoundError:
        raise _lake_not_found(lake_id) from None
    except PreviewError as exc:
        return _provider_error(request, exc)
    return Response(
        content=image,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=3600"},
    )
