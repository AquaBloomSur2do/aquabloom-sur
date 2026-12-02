"""Vista satelital de un lago: escenas disponibles e imagen PNG desde Copernicus.

Requiere `SATELLITE_PREVIEW_ENABLED=true` y las credenciales CDSE en la API.
Cada usuario tiene un cupo por hora (Copernicus descuenta unidades de proceso de
la cuenta) y las imágenes ya pedidas se sirven desde una caché en memoria.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from datetime import date
from typing import Any
from uuid import UUID

from apps.api.app.core.config import settings
from apps.api.app.core.security_guards import consume_attempt
from apps.api.app.domains.acquisition.domain_preview import (
    EVALSCRIPTS,
    NDCI_LEGEND,
    Bounds,
    PreviewError,
    image_size,
    lake_bounds,
    scene_sensing_time,
    validate_period,
)
from apps.api.app.domains.acquisition.model_copernicus_preview import (
    CopernicusPreviewClient,
)
from apps.api.app.domains.acquisition.schemas_acquisition import today_in_santiago
from apps.api.app.domains.acquisition.schemas_preview import PREVIEW_NOTICE
from apps.api.app.domains.catalog import model_lakes

SEARCHES_PER_HOUR = 30
IMAGES_PER_HOUR = 60
CACHE_ENTRIES = 32


class PreviewDisabledError(RuntimeError):
    """La vista satelital no está habilitada o faltan credenciales (503)."""


class PreviewLakeNotFoundError(LookupError):
    """Lago inexistente o inactivo (404)."""


_client: CopernicusPreviewClient | None = None
_client_lock = threading.Lock()
_cache: OrderedDict[tuple[str, str, str], bytes] = OrderedDict()
_cache_lock = threading.Lock()


def _secret(value: Any) -> str:
    return value.get_secret_value().strip() if value is not None else ""


def _get_client() -> CopernicusPreviewClient:
    global _client
    client_id = _secret(settings.copernicus_client_id)
    client_secret = _secret(settings.copernicus_client_secret)
    if not settings.satellite_preview_enabled or not client_id or not client_secret:
        raise PreviewDisabledError
    with _client_lock:
        if _client is None:
            _client = CopernicusPreviewClient(client_id, client_secret)
        return _client


def reset_client(client: CopernicusPreviewClient | None = None) -> None:
    """Reemplaza el cliente y vacía la caché (pruebas y cambio de credenciales)."""
    global _client
    with _client_lock:
        if _client is not None and _client is not client:
            _client.close()
        _client = client
    with _cache_lock:
        _cache.clear()


def is_available() -> bool:
    try:
        _get_client()
    except PreviewDisabledError:
        return False
    return True


def _lake_bounds(lake_id: UUID) -> Bounds:
    lake = model_lakes.get_active_lake(lake_id)
    if lake is None:
        raise PreviewLakeNotFoundError(str(lake_id))
    return lake_bounds(lake["geom"])


def list_scenes(
    lake_id: UUID, *, start_date: date, end_date: date, user_id: str
) -> dict[str, Any]:
    """Escenas L2A del período sobre el lago. `ValueError` si el período no es válido."""
    client = _get_client()
    bounds = _lake_bounds(lake_id)
    validate_period(start_date, end_date, today_in_santiago())
    consume_attempt(
        f"satellite-preview-search:{user_id}",
        max_attempts=SEARCHES_PER_HOUR,
        window_seconds=3600,
    )
    return {
        "lake_id": lake_id,
        "bounds": bounds.as_list(),
        "items": client.search(bounds, start_date, end_date),
        "kinds": list(EVALSCRIPTS),
        "ndci_legend": [
            {"value": value, "color": color} for value, color in NDCI_LEGEND
        ],
        "notice": PREVIEW_NOTICE,
    }


def render_image(lake_id: UUID, *, scene_id: str, kind: str, user_id: str) -> bytes:
    """PNG del lago para esa escena. `PreviewError("invalid_scene")` si el id no es L2A."""
    client = _get_client()
    try:
        scene_sensing_time(scene_id)
    except ValueError:
        raise PreviewError("invalid_scene") from None
    bounds = _lake_bounds(lake_id)
    key = (str(lake_id), scene_id, kind)
    with _cache_lock:
        cached = _cache.get(key)
        if cached is not None:
            _cache.move_to_end(key)
            return cached
    consume_attempt(
        f"satellite-preview-image:{user_id}",
        max_attempts=IMAGES_PER_HOUR,
        window_seconds=3600,
    )
    width, height = image_size(bounds)
    image = client.render(bounds, scene_id, kind, width, height)
    with _cache_lock:
        _cache[key] = image
        _cache.move_to_end(key)
        while len(_cache) > CACHE_ENTRIES:
            _cache.popitem(last=False)
    return image
