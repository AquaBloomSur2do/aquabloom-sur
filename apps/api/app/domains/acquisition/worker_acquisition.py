"""Proceso del worker satelital (Copernicus → `satellite.acquisition_results`).

Se ejecuta con la MISMA imagen de la API, como proceso aparte:

    python -m apps.api.app.domains.acquisition.worker_acquisition

Necesita `DATABASE_URL`, `SATELLITE_ACQUISITION_ENABLED=true`,
`COPERNICUS_CLIENT_ID` y `COPERNICUS_CLIENT_SECRET`. Las credenciales solo viven
en este proceso. Mientras corre, su latido habilita `POST /lakes/{id}/satellite-jobs`.

Adaptado de pamtom02/aqua @ fc24894 (equipo de 4.º año), `apps/api/app/satellite_worker.py`.
"""

from __future__ import annotations

import logging
import time

from apps.api.app.core import database
from apps.api.app.core.config import settings
from apps.api.app.domains.acquisition import model_acquisition_worker
from apps.api.app.domains.acquisition.model_copernicus import CopernicusProvider
from apps.api.app.domains.acquisition.service_acquisition_worker import (
    consume_once,
    load_model,
)

logger = logging.getLogger("satellite-acquisition")
IDLE_SECONDS = 5


def _secret(value) -> str:
    return value.get_secret_value().strip() if value is not None else ""


def run() -> None:
    client_id = _secret(settings.copernicus_client_id)
    client_secret = _secret(settings.copernicus_client_secret)
    if not settings.satellite_acquisition_enabled or not client_id or not client_secret:
        raise SystemExit(
            "Descarga satelital sin habilitar o configuración privada incompleta "
            "(SATELLITE_ACQUISITION_ENABLED, COPERNICUS_CLIENT_ID, COPERNICUS_CLIENT_SECRET)."
        )
    database.init_db_pool(min_size=1, max_size=2)
    try:
        model, model_id = load_model()
        logger.info("Worker satelital listo con el modelo %s.", model.version)

        def provider() -> CopernicusProvider:
            return CopernicusProvider(client_id, client_secret)

        while True:
            try:
                worked = consume_once(
                    model_acquisition_worker, provider, model, model_id
                )
            except Exception:  # noqa: BLE001 - el worker sigue vivo y reintenta
                logger.error("Cola satelital no disponible; se reintentará.")
                worked = False
            if not worked:
                time.sleep(IDLE_SECONDS)
    finally:
        database.close_db_pool()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run()
