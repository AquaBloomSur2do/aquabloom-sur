"""Caso de uso del worker satelital: descargar, filtrar por calidad y estimar.

Adaptado de pamtom02/aqua @ fc24894 (equipo de 4.º año),
`apps/api/application/acquire_satellite.py` y `consume_once` de
`apps/api/app/satellite_worker.py`. La cola (`repository`), el proveedor y el
modelo se inyectan: las pruebas no tocan la red ni requieren Copernicus.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Any, Protocol

from apps.api.app.domains.acquisition import model_acquisition_worker
from apps.api.app.domains.acquisition.domain_acquisition import (
    PROCESSING_VERSION,
    AcquisitionError,
    new_estimate,
    stable_id,
)
from apps.api.app.domains.acquisition.domain_backprop import BackpropModel

logger = logging.getLogger("satellite-acquisition")

MODEL_VERSION = "mlp-evaluado-127-v1"


class Provider(Protocol):
    def search(self, station: dict, start: Any, end: Any) -> list: ...

    def acquire(self, station: dict, scene: Any) -> dict: ...

    def close(self) -> None: ...


def load_model(repository: Any = model_acquisition_worker) -> tuple[BackpropModel, str]:
    """Modelo auditado desde `scientific.backprop_models` y su id en la base."""
    row = repository.get_model_artifact(MODEL_VERSION)
    if row is None:
        raise RuntimeError(
            f"No existe el modelo {MODEL_VERSION} en scientific.backprop_models."
        )
    model = BackpropModel(row["artifact"])
    if model.version != MODEL_VERSION:
        raise RuntimeError("La versión del artefacto no coincide con su registro.")
    return model, str(row["id"])


def process_acquisition(
    job: dict[str, Any],
    repository: Any,
    provider: Provider,
    model: BackpropModel,
    model_id: str | None = None,
) -> dict[str, int]:
    results = []
    summary = {
        "stations": 0,
        "scenes_checked": 0,
        "estimates_created": 0,
        "quality_rejected": 0,
        "already_available": 0,
        "stations_without_scenes": 0,
    }
    resolved_model_id = model_id or stable_id("model/" + model.version)
    for station in repository.stations(job["lake_id"]):
        repository.heartbeat()
        summary["stations"] += 1
        scenes = provider.search(station, job["start_date"], job["end_date"])
        if not scenes:
            summary["stations_without_scenes"] += 1
        for scene in scenes:
            repository.heartbeat()
            summary["scenes_checked"] += 1
            if repository.exists(station["id"], scene.id):
                summary["already_available"] += 1
                continue
            result = provider.acquire(station, scene)
            identity = stable_id(
                f"acquisition/{PROCESSING_VERSION}/{station['id']}/{scene.id}"
            )
            prediction = None
            if result["quality"]["accepted"]:
                prediction = new_estimate(
                    model,
                    station,
                    scene,
                    result["bands"],
                    result["quality"],
                    result["raster_sha256"],
                    resolved_model_id,
                    identity,
                )
                summary["estimates_created"] += 1
            else:
                summary["quality_rejected"] += 1
            results.append(
                {
                    **result,
                    "id": identity,
                    "station_id": station["id"],
                    "scene": scene,
                    "prediction": prediction,
                }
            )
    repository.finish(job, results, summary)
    return summary


def consume_once(
    repository: Any,
    provider_factory: Callable[[], Provider],
    model: BackpropModel,
    model_id: str | None = None,
) -> bool:
    """Procesa a lo más un trabajo. Devuelve False si la cola estaba vacía."""
    repository.heartbeat()
    job = repository.claim()
    if job is None:
        return False
    provider = None
    started = time.monotonic()
    outcome = "failed"
    error_code = None
    try:
        provider = provider_factory()
        summary = process_acquisition(job, repository, provider, model, model_id)
        outcome = "succeeded"
        logger.info(
            "Trabajo %s completado: %d estimaciones, %d rechazos de calidad.",
            job["id"],
            summary["estimates_created"],
            summary["quality_rejected"],
        )
    except AcquisitionError as error:
        repository.fail(job, error)
        outcome = (
            "retry_pending"
            if error.retryable
            and job["attempts"] < model_acquisition_worker.MAX_ATTEMPTS
            else "failed"
        )
        error_code = error.code
        logger.warning("Trabajo %s: %s.", job["id"], error.code)
    except Exception:  # noqa: BLE001 - el trabajo se marca fallido sin filtrar detalles
        # Las excepciones del proveedor o de la base pueden contener datos de la
        # petición o de la conexión: nunca se registran completas.
        repository.fail(job, AcquisitionError("processing_failed"))
        error_code = "processing_failed"
        logger.error("Trabajo %s falló durante el procesamiento.", job["id"])
    finally:
        if provider is not None:
            provider.close()
        logger.info(
            json.dumps(
                {
                    "event": "satellite_job_attempt_finished",
                    "job_id": str(job["id"]),
                    "status": outcome,
                    "error_code": error_code,
                    "duration_ms": round((time.monotonic() - started) * 1000, 3),
                },
                allow_nan=False,
            )
        )
    return True
