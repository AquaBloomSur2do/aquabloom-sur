"""Cliente CDSE para la vista satelital: Catalog (escenas) y Process (PNG).

Mismas salvaguardas que el adaptador de 4.º año (`model_copernicus.py`): HTTPS
fijo, sin redirecciones ni proxies heredados, respuesta acotada y errores con
código público (nunca el cuerpo del proveedor). El token OAuth vive solo en la
memoria del proceso de la API y se reutiliza hasta 30 s antes de vencer.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, date, datetime, timedelta
from datetime import time as day_time
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from apps.api.app.domains.acquisition.domain_preview import (
    EVALSCRIPTS,
    MAX_SCENES,
    SCENE_ID_PATTERN,
    Bounds,
    PreviewError,
    scene_time_range,
)
from apps.api.app.domains.acquisition.model_copernicus import BASE, TOKEN_URL

SANTIAGO_TZ = ZoneInfo("America/Santiago")
CRS84 = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_IMAGE_BYTES = 4 * 1024 * 1024
MAX_CATALOG_PAGES = 3


class CopernicusPreviewClient:
    """Un cliente por proceso; seguro para usarse desde varios hilos."""

    def __init__(
        self,
        client_id: str,
        client_secret: str,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not client_id or not client_secret:
            raise PreviewError("provider_not_configured")
        self._client_id, self._client_secret = client_id, client_secret
        self._http = httpx.Client(
            timeout=httpx.Timeout(45, connect=10),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
            headers={"Accept-Encoding": "identity"},
        )
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires = 0.0

    def close(self) -> None:
        self._http.close()

    # -- HTTP --------------------------------------------------------------

    def _post(
        self,
        url: str,
        *,
        json_body: Any = None,
        form: dict[str, str] | None = None,
        authenticated: bool = True,
        accept: str | None = None,
        limit: int = MAX_JSON_BYTES,
    ) -> tuple[bytes, str]:
        # Sin `accept` no se fuerza el encabezado (httpx envía `*/*`): el catálogo
        # responde `application/geo+json` y rechaza `Accept: application/json` con 406.
        headers = {"Accept": accept} if accept else {}
        if authenticated:
            headers["Authorization"] = "Bearer " + self._access_token()
        try:
            with self._http.stream(
                "POST", url, json=json_body, data=form, headers=headers
            ) as response:
                if response.status_code != 200:
                    retry = response.status_code in {429, 500, 502, 503, 504}
                    raise PreviewError(
                        "provider_busy" if retry else "provider_rejected",
                        retryable=retry,
                    )
                if (
                    response.headers.get("content-encoding", "identity").lower()
                    != "identity"
                ):
                    raise PreviewError("provider_response_limit")
                length = response.headers.get("content-length")
                if length and (not length.isdigit() or int(length) > limit):
                    raise PreviewError("provider_response_limit")
                chunks, size = [], 0
                for chunk in response.iter_bytes(65536):
                    size += len(chunk)
                    if size > limit:
                        raise PreviewError("provider_response_limit")
                    chunks.append(chunk)
                return b"".join(chunks), response.headers.get("content-type", "")
        except httpx.HTTPError:
            raise PreviewError("provider_network", retryable=True) from None

    def _access_token(self) -> str:
        with self._lock:
            if self._token and time.monotonic() < self._expires:
                return self._token
            raw, _ = self._post(
                TOKEN_URL,
                authenticated=False,
                form={
                    "grant_type": "client_credentials",
                    "client_id": self._client_id,
                    "client_secret": self._client_secret,
                },
            )
            try:
                data = json.loads(raw)
                token, lifetime = data["access_token"], int(data["expires_in"])
                if (
                    not isinstance(token, str)
                    or not 16 <= len(token) <= 16384
                    or not 60 <= lifetime <= 86400
                ):
                    raise ValueError("Token")
            except (ValueError, KeyError, TypeError):
                raise PreviewError("invalid_token_response") from None
            self._token, self._expires = token, time.monotonic() + lifetime - 30
            return token

    # -- Catalog -----------------------------------------------------------

    def search(self, bounds: Bounds, start: date, end: date) -> list[dict[str, Any]]:
        """Escenas L2A que tocan el lago en el período (días de Santiago), más recientes primero."""
        begin = datetime.combine(start, day_time(), SANTIAGO_TZ).astimezone(UTC)
        finish = datetime.combine(
            end + timedelta(days=1), day_time(), SANTIAGO_TZ
        ).astimezone(UTC)
        query: dict[str, Any] = {
            "collections": ["sentinel-2-l2a"],
            "bbox": bounds.as_list(),
            "datetime": begin.isoformat()
            + "/"
            + (finish - timedelta(seconds=1)).isoformat(),
            "limit": 100,
            "fields": {
                "include": ["id", "properties.datetime", "properties.eo:cloud_cover"]
            },
        }
        scenes: dict[str, dict[str, Any]] = {}
        seen_cursors: set[str] = set()
        for _ in range(MAX_CATALOG_PAGES):
            raw, _ = self._post(BASE + "/catalog/v1/search", json_body=query)
            try:
                data = json.loads(raw)
                features = data["features"]
                if not isinstance(features, list) or len(features) > 100:
                    raise ValueError("Página")
                for feature in features:
                    scene_id = str(feature["id"])
                    if not SCENE_ID_PATTERN.fullmatch(scene_id):
                        continue
                    props = feature["properties"]
                    acquired = datetime.fromisoformat(props["datetime"])
                    cloud = props.get("eo:cloud_cover")
                    scenes[scene_id] = {
                        "scene_id": scene_id,
                        "acquired_at": acquired.astimezone(UTC),
                        "cloud_cover": float(cloud) if cloud is not None else None,
                    }
                cursor = data.get("context", {}).get("next")
            except (ValueError, KeyError, TypeError, AttributeError):
                raise PreviewError("invalid_catalog") from None
            if cursor is None:
                break
            if (
                isinstance(cursor, bool)
                or not isinstance(cursor, (str, int))
                or len(str(cursor)) > 1000
                or str(cursor) in seen_cursors
            ):
                raise PreviewError("invalid_catalog")
            seen_cursors.add(str(cursor))
            query["next"] = cursor
        ordered = sorted(
            scenes.values(),
            key=lambda s: (s["acquired_at"], s["scene_id"]),
            reverse=True,
        )
        return ordered[:MAX_SCENES]

    # -- Process -----------------------------------------------------------

    def render(
        self, bounds: Bounds, scene_id: str, kind: str, width: int, height: int
    ) -> bytes:
        """PNG del rectángulo del lago para la pasada de esa escena."""
        try:
            start, end = scene_time_range(scene_id)
        except ValueError:
            raise PreviewError("invalid_scene") from None
        request = {
            "input": {
                "bounds": {"bbox": bounds.as_list(), "properties": {"crs": CRS84}},
                "data": [
                    {
                        "type": "sentinel-2-l2a",
                        "dataFilter": {
                            "timeRange": {
                                "from": start.isoformat(),
                                "to": end.isoformat(),
                            },
                            "mosaickingOrder": "leastCC",
                        },
                    }
                ],
            },
            "output": {
                "width": width,
                "height": height,
                "responses": [
                    {"identifier": "default", "format": {"type": "image/png"}}
                ],
            },
            "evalscript": EVALSCRIPTS[kind],
        }
        raw, _ = self._post(
            BASE + "/process/v1",
            json_body=request,
            accept="image/png",
            limit=MAX_IMAGE_BYTES,
        )
        if not raw.startswith(b"\x89PNG\r\n\x1a\n"):
            raise PreviewError("invalid_image")
        return raw
