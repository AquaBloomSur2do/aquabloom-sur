from typing import Any

from apps.api.app.domains.catalog.schemas_catalog import (
    GeoJSONFeature,
    GeoJSONFeatureCollection,
)

# La edición y desactivación de lagos viven en `service_lakes.py` (PostgreSQL).


def to_geojson_feature_collection(
    data: list[dict[str, Any]], geom_key: str = "geom"
) -> GeoJSONFeatureCollection:
    features = []

    for item in data:
        record = item.copy()
        geometry = record.pop(geom_key, None)
        features.append(
            GeoJSONFeature(type="Feature", geometry=geometry, properties=record)
        )

    return GeoJSONFeatureCollection(type="FeatureCollection", features=features)
