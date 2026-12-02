"""Reglas de la vista satelital de un lago (imagen PNG desde Copernicus).

Es una VISTA para el visor del lago, no un dato científico: no se guarda en la
base ni alimenta estimaciones. La autenticación OAuth y el uso del catálogo
siguen el adaptador de 4.º año (pamtom02/aqua @ fc24894, `copernicus.py`).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

PreviewKind = Literal["true_color", "ndci"]

MIN_START_DATE = date(2017, 3, 28)
MAX_PERIOD_DAYS = 31
MAX_SCENES = 50
# Lado mayor de la imagen: ~10 m por píxel como mínimo (resolución de B02-B04).
MAX_SIDE_PX = 768
MIN_SIDE_PX = 64
METERS_PER_DEGREE = 111_320.0

SCENE_ID_PATTERN = re.compile(
    r"S2[ABC]_MSIL2A_(\d{8}T\d{6})_[A-Z0-9_]{10,120}(?:\.SAFE)?"
)

TRUE_COLOR_SCRIPT = """//VERSION=3
function setup() {
  return {input: ["B02", "B03", "B04", "dataMask"],
          output: {bands: 4, sampleType: "UINT8"}};
}
function evaluatePixel(s) {
  const gain = 2.5 * 255;
  return [s.B04 * gain, s.B03 * gain, s.B02 * gain, s.dataMask * 255];
}
"""

# NDCI = (B05 - B04) / (B05 + B04) solo sobre agua (SCL = 6); el resto transparente.
NDCI_SCRIPT = """//VERSION=3
const ramp = [[-0.2, 0x313695], [-0.05, 0x4575b4], [0.0, 0x74add1],
              [0.05, 0xfee090], [0.1, 0xfdae61], [0.2, 0xf46d43], [0.4, 0xa50026]];
const viz = new ColorRampVisualizer(ramp);
function setup() {
  return {input: ["B04", "B05", "SCL", "dataMask"],
          output: {bands: 4, sampleType: "UINT8"}};
}
function evaluatePixel(s) {
  const total = s.B05 + s.B04;
  if (!s.dataMask || s.SCL !== 6 || total <= 0) return [0, 0, 0, 0];
  const c = viz.process((s.B05 - s.B04) / total);
  return [c[0] * 255, c[1] * 255, c[2] * 255, 230];
}
"""

EVALSCRIPTS: dict[str, str] = {"true_color": TRUE_COLOR_SCRIPT, "ndci": NDCI_SCRIPT}

# Leyenda del NDCI que muestra la web (mismos cortes que la rampa).
NDCI_LEGEND: tuple[tuple[float, str], ...] = (
    (-0.2, "#313695"),
    (-0.05, "#4575b4"),
    (0.0, "#74add1"),
    (0.05, "#fee090"),
    (0.1, "#fdae61"),
    (0.2, "#f46d43"),
    (0.4, "#a50026"),
)


class PreviewError(Exception):
    """Código público y seguro; nunca el cuerpo ni la petición al proveedor."""

    def __init__(self, code: str, *, retryable: bool = False) -> None:
        self.code = code
        self.retryable = retryable
        super().__init__(code)


@dataclass(frozen=True)
class Bounds:
    west: float
    south: float
    east: float
    north: float

    def as_list(self) -> list[float]:
        return [self.west, self.south, self.east, self.north]


def lake_bounds(geom: dict[str, Any]) -> Bounds:
    """Rectángulo envolvente (lon/lat) del contorno GeoJSON del lago."""
    try:
        if geom["type"] == "Polygon":
            rings = geom["coordinates"]
        elif geom["type"] == "MultiPolygon":
            rings = [ring for polygon in geom["coordinates"] for ring in polygon]
        else:
            raise ValueError("Geometría no admitida")
        points = [(float(lon), float(lat)) for ring in rings for lon, lat, *_ in ring]
    except (KeyError, TypeError, ValueError):
        raise PreviewError("invalid_lake_geometry") from None
    if not points:
        raise PreviewError("invalid_lake_geometry")
    lons, lats = zip(*points, strict=True)
    bounds = Bounds(min(lons), min(lats), max(lons), max(lats))
    if not (
        -76 < bounds.west < bounds.east < -66
        and -56 < bounds.south < bounds.north < -17
    ):
        raise PreviewError("invalid_lake_geometry")
    return bounds


def image_size(bounds: Bounds) -> tuple[int, int]:
    """Ancho y alto en píxeles respetando la proporción real (en metros)."""
    mid_lat = math.radians((bounds.south + bounds.north) / 2)
    width_m = (bounds.east - bounds.west) * METERS_PER_DEGREE * math.cos(mid_lat)
    height_m = (bounds.north - bounds.south) * METERS_PER_DEGREE
    longest = max(width_m, height_m)
    side = max(MIN_SIDE_PX, min(MAX_SIDE_PX, round(longest / 10)))
    scale = side / longest
    return max(1, round(width_m * scale)), max(1, round(height_m * scale))


def validate_period(start: date, end: date, today: date) -> None:
    if start < MIN_START_DATE or start > end or end > today:
        raise ValueError(
            "El período debe ser desde el 2017-03-28 y sin fechas futuras."
        )
    if (end - start).days + 1 > MAX_PERIOD_DAYS:
        raise ValueError(f"El período no puede superar {MAX_PERIOD_DAYS} días.")


def scene_sensing_time(scene_id: str) -> datetime:
    """Inicio de la toma según el identificador Sentinel-2 L2A (UTC)."""
    match = SCENE_ID_PATTERN.fullmatch(scene_id)
    if match is None:
        raise ValueError("Identificador de escena Sentinel-2 L2A no válido.")
    return datetime.strptime(match.group(1), "%Y%m%dT%H%M%S").replace(tzinfo=UTC)


def scene_time_range(scene_id: str) -> tuple[datetime, datetime]:
    """Ventana que solo contiene la pasada de esa escena (la revisita es de días)."""
    start = scene_sensing_time(scene_id)
    return start - timedelta(minutes=1), start + timedelta(minutes=30)
