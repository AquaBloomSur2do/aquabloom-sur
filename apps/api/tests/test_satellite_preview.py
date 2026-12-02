"""Vista satelital del lago: reglas, cliente CDSE simulado y endpoints sobre PostgreSQL."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from apps.api.app.core import database
from apps.api.app.core.config import settings
from apps.api.app.domains.acquisition import service_preview
from apps.api.app.domains.acquisition.domain_preview import (
    MAX_SIDE_PX,
    Bounds,
    PreviewError,
    image_size,
    lake_bounds,
    scene_sensing_time,
    validate_period,
)
from apps.api.app.domains.acquisition.model_copernicus import TOKEN_URL
from apps.api.app.domains.acquisition.model_copernicus_preview import (
    CopernicusPreviewClient,
)
from apps.api.app.domains.acquisition.schemas_acquisition import today_in_santiago
from apps.api.tests.pg_fixtures import SYNTHETIC_POLYGON
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

SCENE_ID = "S2B_MSIL2A_20261120T143739_N0511_R053_T18HYG_20261120T180001.SAFE"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
VILLARRICA = Bounds(-72.3, -39.33, -72.0, -39.2)
TOKEN = {"access_token": "test-token-" * 3, "expires_in": 300}


def catalog_feature(scene_id: str = SCENE_ID, cloud: float | None = 12.5) -> dict:
    props: dict[str, Any] = {"datetime": "2026-11-20T14:47:10.123Z"}
    if cloud is not None:
        props["eo:cloud_cover"] = cloud
    return {"id": scene_id, "properties": props}


def client_with(
    handler: Callable[[httpx.Request], httpx.Response],
) -> CopernicusPreviewClient:
    return CopernicusPreviewClient(
        "test-client", "test-provider-secret", transport=httpx.MockTransport(handler)
    )


# --- Reglas ----------------------------------------------------------------


def test_lake_bounds_from_polygon_and_rejects_outside_chile() -> None:
    geom = {
        "type": "Polygon",
        "coordinates": [
            [[-72.3, -39.3], [-72.0, -39.3], [-72.0, -39.2], [-72.3, -39.3]]
        ],
    }
    assert lake_bounds(geom).as_list() == [-72.3, -39.3, -72.0, -39.2]
    with pytest.raises(PreviewError, match="invalid_lake_geometry"):
        lake_bounds(
            {
                "type": "Polygon",
                "coordinates": [[[2.3, 48.8], [2.4, 48.9], [2.3, 48.8]]],
            }
        )
    with pytest.raises(PreviewError, match="invalid_lake_geometry"):
        lake_bounds({"type": "Point", "coordinates": [-72, -39]})


def test_image_size_keeps_real_proportions_and_caps_the_long_side() -> None:
    width, height = image_size(VILLARRICA)
    assert max(width, height) == MAX_SIDE_PX
    # 0,3° de longitud a -39° de latitud ≈ 25,9 km; 0,13° de latitud ≈ 14,5 km.
    assert width / height == pytest.approx(25.9 / 14.5, rel=0.02)
    small = image_size(Bounds(-72.001, -39.0005, -72.0, -39.0))
    assert max(small) == 64


@pytest.mark.parametrize(
    ("start", "end"),
    [
        (date(2016, 1, 1), date(2016, 1, 2)),
        (date(2026, 11, 21), date(2026, 11, 20)),
        (date(2026, 10, 1), date(2026, 11, 20)),
        (date(2026, 11, 20), date(2026, 12, 5)),
    ],
)
def test_validate_period_rejects_bad_ranges(start: date, end: date) -> None:
    with pytest.raises(ValueError):
        validate_period(start, end, date(2026, 12, 2))


def test_scene_sensing_time_from_identifier() -> None:
    assert scene_sensing_time(SCENE_ID) == datetime(
        2026, 11, 20, 14, 37, 39, tzinfo=UTC
    )
    with pytest.raises(ValueError):
        scene_sensing_time("../../etc/passwd")


# --- Cliente CDSE simulado -------------------------------------------------


def test_search_orders_scenes_reuses_token_and_skips_foreign_ids() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(str(request.url))
        if str(request.url) == TOKEN_URL:
            assert b"client_secret=test-provider-secret" in request.content
            return httpx.Response(200, json=TOKEN)
        # Como CDSE real: el catálogo responde GeoJSON y rechaza otro `Accept` con 406.
        if request.headers.get("accept", "*/*") not in {"*/*", "application/geo+json"}:
            return httpx.Response(406, json={"code": 406})
        body = json.loads(request.content)
        assert body["bbox"] == VILLARRICA.as_list()
        assert body["collections"] == ["sentinel-2-l2a"]
        older = SCENE_ID.replace("20261120T143739", "20261115T143741")
        return httpx.Response(
            200,
            json={
                "features": [
                    catalog_feature(older, cloud=None),
                    catalog_feature(),
                    {
                        "id": "LANDSAT_X",
                        "properties": {"datetime": "2026-11-20T00:00:00Z"},
                    },
                ]
            },
        )

    client = client_with(handler)
    scenes = client.search(VILLARRICA, date(2026, 11, 14), date(2026, 11, 21))
    client.search(VILLARRICA, date(2026, 11, 14), date(2026, 11, 21))
    assert scenes[0]["scene_id"] == SCENE_ID
    assert len(scenes) == 2 and scenes[1]["cloud_cover"] is None
    assert calls.count(TOKEN_URL) == 1
    client.close()


def test_render_requests_png_for_the_scene_pass_only() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json=TOKEN)
        body = json.loads(request.content)
        assert request.headers["accept"] == "image/png"
        time_range = body["input"]["data"][0]["dataFilter"]["timeRange"]
        assert time_range["from"].startswith("2026-11-20T14:36:39")
        assert time_range["to"].startswith("2026-11-20T15:07:39")
        assert body["output"]["width"] == 300 and body["output"]["height"] == 200
        assert "SCL !== 6" in body["evalscript"]
        return httpx.Response(200, content=PNG, headers={"content-type": "image/png"})

    client = client_with(handler)
    assert client.render(VILLARRICA, SCENE_ID, "ndci", 300, 200) == PNG
    client.close()


@pytest.mark.parametrize(
    ("status", "retryable"), [(401, False), (403, False), (429, True), (503, True)]
)
def test_provider_errors_are_codes_without_body(status: int, retryable: bool) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, text="secret-provider-diagnostic")

    client = client_with(handler)
    with pytest.raises(PreviewError) as error:
        client.search(VILLARRICA, date(2026, 11, 14), date(2026, 11, 21))
    assert "secret" not in str(error.value)
    assert error.value.retryable is retryable
    client.close()


def test_render_rejects_non_png_and_oversized_responses() -> None:
    def html(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json=TOKEN)
        return httpx.Response(200, content=b"<html>error</html>")

    client = client_with(html)
    with pytest.raises(PreviewError, match="invalid_image"):
        client.render(VILLARRICA, SCENE_ID, "true_color", 10, 10)
    client.close()

    def huge(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json=TOKEN)
        return httpx.Response(200, content=PNG + b"x" * (4 * 1024 * 1024))

    client = client_with(huge)
    with pytest.raises(PreviewError, match="provider_response_limit"):
        client.render(VILLARRICA, SCENE_ID, "true_color", 10, 10)
    client.close()


# --- Endpoints -------------------------------------------------------------


class FakePreviewClient:
    def __init__(self) -> None:
        self.renders = 0
        self.error: PreviewError | None = None

    def search(self, bounds: Bounds, start: date, end: date) -> list[dict]:
        if self.error is not None:
            raise self.error
        return [
            {
                "scene_id": SCENE_ID,
                "acquired_at": datetime(2026, 11, 20, 14, 47, tzinfo=UTC),
                "cloud_cover": 3.0,
            }
        ]

    def render(
        self, bounds: Bounds, scene_id: str, kind: str, width: int, height: int
    ) -> bytes:
        self.renders += 1
        return PNG

    def close(self) -> None:
        pass


@pytest.fixture
def preview_enabled(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakePreviewClient]:
    fake = FakePreviewClient()
    monkeypatch.setattr(settings, "satellite_preview_enabled", True)
    monkeypatch.setattr(settings, "copernicus_client_id", SecretStr("test-client"))
    monkeypatch.setattr(settings, "copernicus_client_secret", SecretStr("test-secret"))
    service_preview.reset_client(fake)  # type: ignore[arg-type]
    yield fake
    service_preview.reset_client(None)


@pytest.fixture
def clear_preview_limits(pg_pool: None) -> Iterator[None]:
    yield
    database.execute(
        "DELETE FROM public.login_attempts WHERE key LIKE 'satellite-preview-%'"
    )


def _period() -> dict[str, str]:
    end = today_in_santiago()
    return {
        "start_date": (end - timedelta(days=6)).isoformat(),
        "end_date": end.isoformat(),
    }


def test_preview_disabled_answers_503(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "satellite_preview_enabled", False)
    service_preview.reset_client(None)
    user, lake = create_pg_user(), create_pg_lake()
    response = api_client.get(
        f"/api/v1/lakes/{lake['id']}/satellite-preview/scenes",
        params=_period(),
        headers=user["headers"],
    )
    assert response.status_code == 503
    assert "no está habilitada" in response.json()["message"]


def test_preview_scenes_image_cache_and_errors(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    preview_enabled: FakePreviewClient,
    clear_preview_limits: None,
) -> None:
    user, lake = create_pg_user(role="auditor"), create_pg_lake()
    base = f"/api/v1/lakes/{lake['id']}/satellite-preview"

    assert api_client.get(base + "/scenes", params=_period()).status_code == 401

    scenes = api_client.get(base + "/scenes", params=_period(), headers=user["headers"])
    assert scenes.status_code == 200
    body = scenes.json()
    assert body["items"][0]["scene_id"] == SCENE_ID
    assert body["bounds"] == lake_bounds(SYNTHETIC_POLYGON).as_list()
    assert body["kinds"] == ["true_color", "ndci"]
    assert scenes.headers["cache-control"] == "no-store"
    assert_response_matches_openapi(
        api_client, "/api/v1/lakes/{lake_id}/satellite-preview/scenes", "get", 200, body
    )

    params = {"scene_id": SCENE_ID, "kind": "ndci"}
    first = api_client.get(base + "/image", params=params, headers=user["headers"])
    second = api_client.get(base + "/image", params=params, headers=user["headers"])
    assert first.status_code == second.status_code == 200
    assert first.headers["content-type"] == "image/png" and first.content == PNG
    assert first.headers["cache-control"] == "private, max-age=3600"
    assert preview_enabled.renders == 1

    bad_scene = api_client.get(
        base + "/image", params={"scene_id": "x" * 30}, headers=user["headers"]
    )
    assert bad_scene.status_code == 422
    bad_kind = api_client.get(
        base + "/image",
        params={"scene_id": SCENE_ID, "kind": "rgb"},
        headers=user["headers"],
    )
    assert bad_kind.status_code == 422
    too_long = api_client.get(
        base + "/scenes",
        params={"start_date": "2026-01-01", "end_date": "2026-03-01"},
        headers=user["headers"],
    )
    assert too_long.status_code == 422

    missing = api_client.get(
        "/api/v1/lakes/00000000-0000-0000-0000-000000000000/satellite-preview/scenes",
        params=_period(),
        headers=user["headers"],
    )
    assert missing.status_code == 404

    preview_enabled.error = PreviewError("provider_busy", retryable=True)
    busy = api_client.get(base + "/scenes", params=_period(), headers=user["headers"])
    assert busy.status_code == 503 and busy.headers["retry-after"] == "60"
    preview_enabled.error = PreviewError("provider_rejected")
    rejected = api_client.get(
        base + "/scenes", params=_period(), headers=user["headers"]
    )
    assert rejected.status_code == 502


def test_preview_image_quota_per_user(
    api_client: TestClient,
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    preview_enabled: FakePreviewClient,
    clear_preview_limits: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(service_preview, "IMAGES_PER_HOUR", 2)
    user, lake = create_pg_user(), create_pg_lake()
    base = f"/api/v1/lakes/{lake['id']}/satellite-preview/image"
    statuses = [
        api_client.get(
            base, params={"scene_id": SCENE_ID, "kind": kind}, headers=user["headers"]
        ).status_code
        for kind in ("true_color", "ndci")
    ]
    other = SCENE_ID.replace("20261120T143739", "20261115T143741")
    blocked = api_client.get(base, params={"scene_id": other}, headers=user["headers"])
    assert statuses == [200, 200]
    assert blocked.status_code == 429
