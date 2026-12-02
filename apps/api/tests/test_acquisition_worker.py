"""Pruebas unitarias del worker satelital (sin red ni base de datos).

Adaptadas de pamtom02/aqua @ fc24894 (equipo de 4.º año),
`apps/api/tests/test_satellite_acquisition.py`. Copernicus se simula con
`httpx.MockTransport`; la cola y el proveedor del caso de uso son dobles en memoria.
"""

from __future__ import annotations

import io
import json
import tarfile
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import numpy as np
import pytest
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from apps.api.app.domains.acquisition.domain_acquisition import (
    AcquisitionError,
    Scene,
    screen_pixels,
    stable_id,
)
from apps.api.app.domains.acquisition.domain_backprop import BackpropModel
from apps.api.app.domains.acquisition.model_copernicus import (
    BASE,
    TOKEN_URL,
    CopernicusProvider,
    grid,
    unpack_response,
)
from apps.api.app.domains.acquisition.service_acquisition_worker import (
    MODEL_VERSION,
    consume_once,
    load_model,
    process_acquisition,
)

MODEL_PATH = Path(__file__).parent / "fixtures" / "backprop_mlp_evaluado_127_v1.json"
SCENE_ID = "S2B_MSIL2A_20261120T143739_N0511_R053_T18HYG_20261120T180001"
SCENE = Scene(SCENE_ID, datetime(2026, 11, 20, 14, 37, 39, tzinfo=UTC), 5)
STATION = {
    "id": str(uuid4()),
    "lake_id": str(uuid4()),
    "code": "DGA-1",
    "point": {"type": "Point", "coordinates": [-72.3, -39.7]},
}
TOKEN_RESPONSE = {"access_token": "test-token-" * 3, "expires_in": 300}


def model_artifact() -> dict[str, Any]:
    return json.loads(MODEL_PATH.read_text(encoding="utf-8"))


def raster() -> np.ndarray:
    pixels = np.full((12, 41, 41), 0.02, dtype="float32")
    pixels[10], pixels[11] = 6, 1
    return pixels


def raster_bytes(station: dict[str, Any] = STATION) -> bytes:
    _, _, bounds = grid(*station["point"]["coordinates"])
    with MemoryFile() as memory:
        with memory.open(
            driver="GTiff",
            width=41,
            height=41,
            count=12,
            dtype="float32",
            crs="EPSG:32718",
            transform=from_origin(bounds[0], bounds[3], 20, 20),
        ) as dataset:
            dataset.write(raster())
        return memory.read()


def response_archive(*, product: str = SCENE_ID, tif: bytes | None = None) -> bytes:
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        for name, data in [
            ("default.tif", tif if tif is not None else raster_bytes()),
            ("userdata.json", json.dumps({"tiles": [{"productId": product}]}).encode()),
        ]:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
    return output.getvalue()


def provider_with(handler) -> CopernicusProvider:
    return CopernicusProvider(
        "test-client", "test-provider-secret", transport=httpx.MockTransport(handler)
    )


# --- Reglas de calidad (domain_acquisition) --------------------------------


def test_water_mask_medians_and_cloud_buffer_match_reference() -> None:
    pixels = raster()
    transform = from_origin(-410, 410, 20, 20)
    bands, quality = screen_pixels(pixels, 0, 0, transform)
    assert quality["accepted"] and quality["valid_pixels"] == quality["total_pixels"]
    assert bands["B02_mediana"] == pytest.approx(0.02)
    pixels[10, 20, 20] = 9
    _, rejected = screen_pixels(pixels, 0, 0, transform)
    assert not rejected["accepted"]
    assert "center_not_water" in rejected["reasons"]
    assert rejected["valid_fraction"] < 0.8


def test_reference_distance_transform_equivalence_and_negatives() -> None:
    # Calcula por separado la distancia de cada píxel de muestra a cada celda excluida.
    pixels = raster()
    pixels[0] = -0.002
    pixels[10, 17, 17] = 3
    pixels[11, 15, 22] = 0
    _, quality = screen_pixels(pixels, 0, 0, from_origin(-410, 410, 20, 20))
    invalid = np.argwhere((pixels[10] != 6) | (pixels[11] != 1))
    expected = 0
    for row in range(41):
        for col in range(41):
            if (row - 20) ** 2 + (col - 20) ** 2 <= 9 and all(
                (row - r) ** 2 + (col - c) ** 2 >= 9 for r, c in invalid
            ):
                expected += 1
    assert quality["valid_pixels"] == expected
    assert quality["negative_reflectance_count"] == expected


def test_nodata_and_unstable_spectral_denominators_never_estimate() -> None:
    for value in [float("nan"), 0.0]:
        pixels = raster()
        pixels[:10] = value
        _, quality = screen_pixels(pixels, 0, 0, from_origin(-410, 410, 20, 20))
        assert not quality["accepted"]


def test_even_pixel_medians_preserve_float64_training_precision() -> None:
    pixels = raster()
    gx, gy = np.meshgrid(np.arange(41), np.arange(41))
    radius = np.hypot(gx * 20 - 400 - 10, 400 - gy * 20 - 10) <= 60
    count = int(radius.sum())
    assert count % 2 == 0
    low, high = np.float32(0.12345678), np.float32(0.12345679)
    values = np.full(count, low, dtype="float32")
    values[count // 2 :] = high
    pixels[0, radius] = values
    bands, quality = screen_pixels(pixels, 10, 10, from_origin(-410, 410, 20, 20))
    assert quality["accepted"]
    assert bands["B02_mediana"] == (float(low) + float(high)) / 2


def test_stable_id_matches_the_model_row_loaded_in_kubero() -> None:
    assert (
        stable_id("model/mlp-evaluado-127-v1") == "ed30730a-d7f0-58e2-801c-eab1af6f51de"
    )


def test_published_model_predicts_finite_non_negative_values() -> None:
    model = BackpropModel(model_artifact())
    assert model.version == MODEL_VERSION
    result = model.predict(
        {f"{b}_mediana": 0.02 for b in ("B02", "B03", "B04", "B05", "B06")}
    )
    assert result.value >= 0 and np.isfinite(result.value)
    with pytest.raises(ValueError, match="reflectancia BOA"):
        model.predict(
            {f"{b}_mediana": 1500 for b in ("B02", "B03", "B04", "B05", "B06")}
        )


# --- Cliente Copernicus (model_copernicus) ---------------------------------


def test_catalog_download_scene_check_and_cached_token() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if str(request.url) == TOKEN_URL:
            assert request.headers.get("authorization") is None
            return httpx.Response(200, json=TOKEN_RESPONSE)
        assert request.headers["authorization"].startswith("Bearer ")
        if request.url.path.endswith("search"):
            return httpx.Response(
                200,
                json={
                    "features": [
                        {
                            "id": SCENE_ID,
                            "properties": {
                                "datetime": SCENE.acquired_at.isoformat(),
                                "eo:cloud_cover": 5,
                            },
                            "geometry": {
                                "type": "Polygon",
                                "coordinates": [
                                    [
                                        [-73, -40],
                                        [-72, -40],
                                        [-72, -39],
                                        [-73, -39],
                                        [-73, -40],
                                    ]
                                ],
                            },
                        }
                    ]
                },
            )
        body = json.loads(request.content)
        assert request.headers["accept"] == "application/tar"
        assert body["input"]["data"][0]["processing"]["harmonizeValues"] is False
        assert 'mosaicking:"TILE"' in body["evalscript"]
        return httpx.Response(
            200, content=response_archive(), headers={"content-type": "application/tar"}
        )

    provider = provider_with(handler)
    scenes = provider.search(STATION, date(2026, 11, 19), date(2026, 11, 21))
    actual = provider.acquire(STATION, scenes[0])
    assert actual["quality"]["accepted"]
    assert len(actual["raster_sha256"]) == 64
    assert actual["provenance"]["scene_id"] == SCENE_ID
    assert seen.count(TOKEN_URL) == 1
    assert "test-provider-secret" not in json.dumps(actual["provenance"])
    provider.close()


def test_raster_without_scene_metadata_cannot_produce_an_estimate() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json=TOKEN_RESPONSE)
        return httpx.Response(
            200, content=raster_bytes(), headers={"content-type": "image/tiff"}
        )

    provider = provider_with(handler)
    try:
        with pytest.raises(AcquisitionError, match="invalid_provider_response"):
            provider.acquire(STATION, SCENE)
    finally:
        provider.close()


@pytest.mark.parametrize("status", [302, 401, 403, 429, 503])
def test_provider_errors_never_leak_body_or_follow_redirects(status: int) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            status,
            text="secret-provider-diagnostic",
            headers={"Location": "http://127.0.0.1"},
        )

    provider = provider_with(handler)
    with pytest.raises(AcquisitionError) as error:
        provider.search(STATION, date(2026, 11, 19), date(2026, 11, 21))
    assert "secret" not in str(error.value)
    assert error.value.retryable is (status in {429, 503})
    provider.close()


@pytest.mark.parametrize(
    ("size", "headers"), [(2 * 1024 * 1024 + 1, {}), (10, {"content-encoding": "gzip"})]
)
def test_provider_response_limits(size: int, headers: dict[str, str]) -> None:
    provider = provider_with(
        lambda request: httpx.Response(200, content=b"x" * size, headers=headers)
    )
    with pytest.raises(AcquisitionError):
        provider._request(
            BASE + "/catalog/v1/search", authenticated=False, json_body={}
        )
    provider.close()


def test_mismatched_scene_and_hostile_tar_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json=TOKEN_RESPONSE)
        return httpx.Response(200, content=response_archive(product="wrong-product"))

    provider = provider_with(handler)
    with pytest.raises(AcquisitionError, match="scene_mismatch"):
        provider.acquire(STATION, SCENE)
    provider.close()
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w") as archive:
        member = tarfile.TarInfo("../../outside")
        member.type = tarfile.SYMTYPE
        member.linkname = "/etc/passwd"
        archive.addfile(member)
    with pytest.raises(AcquisitionError):
        unpack_response(output.getvalue(), "application/tar")


def test_catalog_bounds_pagination_and_non_tiff_content() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == TOKEN_URL:
            return httpx.Response(200, json=TOKEN_RESPONSE)
        if request.url.path.endswith("search"):
            return httpx.Response(
                200, json={"features": [], "context": {"next": "repeated-cursor"}}
            )
        return httpx.Response(200, content=response_archive(tif=b"<VRTDataset/>"))

    provider = provider_with(handler)
    with pytest.raises(AcquisitionError, match="invalid_catalog"):
        provider.search(STATION, date(2026, 11, 19), date(2026, 11, 21))
    with pytest.raises(AcquisitionError, match="invalid_raster"):
        provider.acquire(STATION, SCENE)
    provider.close()


def test_provider_requires_credentials() -> None:
    with pytest.raises(AcquisitionError, match="provider_not_configured"):
        CopernicusProvider("", "secret")


# --- Caso de uso (service_acquisition_worker) ------------------------------


class FakeRepository:
    def __init__(self, job: dict[str, Any] | None = None) -> None:
        self.results: list[dict[str, Any]] = []
        self.job = job
        self.failures: list[str] = []
        self.heartbeats = 0

    def heartbeat(self) -> None:
        self.heartbeats += 1

    def claim(self) -> dict[str, Any] | None:
        job, self.job = self.job, None
        return job

    def stations(self, lake_id: Any) -> list[dict[str, Any]]:
        return [STATION]

    def exists(self, station_id: Any, scene_id: str) -> bool:
        return bool(self.results)

    def finish(self, job: dict, results: list[dict], summary: dict) -> None:
        self.results.extend(results)

    def fail(self, job: dict, error: AcquisitionError) -> None:
        self.failures.append(error.code)

    def get_model_artifact(self, version: str) -> dict[str, Any] | None:
        if version != MODEL_VERSION:
            return None
        return {"id": stable_id("model/" + version), "artifact": model_artifact()}


class FakeProvider:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.closed = False

    def search(self, station: dict, start: Any, end: Any) -> list[Scene]:
        if self.error is not None:
            raise self.error
        return [SCENE]

    def acquire(self, station: dict, scene: Scene) -> dict[str, Any]:
        return {
            "bands": {
                f"{b}_mediana": 0.02 for b in ["B02", "B03", "B04", "B05", "B06"]
            },
            "quality": {"accepted": True},
            "raster": b"tiff",
            "raster_sha256": "a" * 64,
            "provenance": {"scene_id": scene.id},
        }

    def close(self) -> None:
        self.closed = True


JOB = {
    "id": str(uuid4()),
    "lake_id": STATION["lake_id"],
    "start_date": date(2026, 11, 19),
    "end_date": date(2026, 11, 21),
    "attempts": 1,
    "lease_token": str(uuid4()),
}


def test_application_never_invents_field_measurements_and_skips_duplicates() -> None:
    repository = FakeRepository()
    model, model_id = load_model(repository)
    result = process_acquisition(JOB, repository, FakeProvider(), model, model_id)
    assert result["estimates_created"] == 1
    saved = repository.results[0]
    assert saved["prediction"]["source"] == "satellite_acquisition"
    assert saved["prediction"]["model_id"] == "ed30730a-d7f0-58e2-801c-eab1af6f51de"
    assert "measurement" not in saved
    assert saved["prediction"]["observed_at"] == "2026-11-20T14:37:39Z"
    again = process_acquisition(JOB, repository, FakeProvider(), model, model_id)
    assert again["already_available"] == 1


def test_load_model_requires_the_published_row() -> None:
    class Empty(FakeRepository):
        def get_model_artifact(self, version: str) -> None:
            return None

    with pytest.raises(RuntimeError, match="mlp-evaluado-127-v1"):
        load_model(Empty())


def test_consume_once_empty_queue_and_success() -> None:
    model, model_id = load_model(FakeRepository())
    assert consume_once(FakeRepository(), FakeProvider, model, model_id) is False

    repository = FakeRepository(job=dict(JOB))
    provider = FakeProvider()
    assert consume_once(repository, lambda: provider, model, model_id) is True
    assert len(repository.results) == 1 and not repository.failures
    assert provider.closed and repository.heartbeats >= 2


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (AcquisitionError("provider_busy", retryable=True), "provider_busy"),
        (AcquisitionError("provider_rejected"), "provider_rejected"),
        (RuntimeError("dsn=postgresql://usuario:clave@host"), "processing_failed"),
    ],
)
def test_consume_once_records_safe_error_codes(error: Exception, code: str) -> None:
    model, model_id = load_model(FakeRepository())
    repository = FakeRepository(job=dict(JOB))
    provider = FakeProvider(error=error)
    assert consume_once(repository, lambda: provider, model, model_id) is True
    assert repository.failures == [code]
    assert repository.results == [] and provider.closed
