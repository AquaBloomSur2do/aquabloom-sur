"""SQL del worker satelital: cola durable, leases, latido y publicación atómica.

Adaptado de pamtom02/aqua @ fc24894 (equipo de 4.º año),
`apps/api/infrastructure/satellite_jobs.py`: mismas sentencias, sobre
`get_db_connection()` (una transacción por llamada). El encolado HTTP vive en
`model_acquisition.py`; aquí solo está lo que usa el worker.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from psycopg.types.json import Jsonb

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.acquisition.domain_acquisition import (
    PROCESSING_VERSION,
    AcquisitionError,
)

# Candado consultivo de la cola: el mismo valor que usa 4.º año, para que dos
# workers (de cualquiera de los dos proyectos) nunca tomen trabajos a la vez.
QUEUE_LOCK = 761229006
MAX_ATTEMPTS = 3
MAX_STATIONS = 20
MAX_EVIDENCE_BYTES = 1024**3


def heartbeat() -> None:
    """Latido del worker (`id = 1`) y limpieza de retención de datos."""
    with get_db_connection() as connection:
        connection.execute(
            """UPDATE satellite.acquisition_results SET raster=NULL
            WHERE created_at<now()-interval '30 days' AND raster IS NOT NULL"""
        )
        connection.execute(
            """UPDATE satellite.acquisition_jobs SET peer_hash=''
            WHERE created_at<now()-interval '1 day' AND peer_hash<>''"""
        )
        connection.execute(
            """UPDATE satellite.acquisition_jobs SET requested_by=NULL
            WHERE created_at<now()-interval '90 days' AND requested_by IS NOT NULL"""
        )
        connection.execute(
            """INSERT INTO satellite.acquisition_worker(id,heartbeat_at) VALUES(1,now())
            ON CONFLICT(id) DO UPDATE SET heartbeat_at=now()"""
        )


def claim() -> dict[str, Any] | None:
    """Toma el trabajo más antiguo en cola (o uno con lease vencido) con un lease nuevo."""
    with get_db_connection() as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", (QUEUE_LOCK,))
        connection.execute(
            """UPDATE satellite.acquisition_jobs SET status='failed',
            error_code='worker_interrupted',finished_at=now(),lease_token=NULL,lease_until=NULL
            WHERE status='running' AND lease_until<now() AND attempts>=%s""",
            (MAX_ATTEMPTS,),
        )
        if connection.execute(
            """SELECT 1 FROM satellite.acquisition_jobs
            WHERE status='running' AND lease_until>=now()"""
        ).fetchone():
            return None
        row = connection.execute(
            """SELECT * FROM satellite.acquisition_jobs
            WHERE status='queued' OR (status='running' AND lease_until<now() AND attempts<%s)
            ORDER BY created_at FOR UPDATE SKIP LOCKED LIMIT 1""",
            (MAX_ATTEMPTS,),
        ).fetchone()
        if row is None:
            return None
        return connection.execute(
            """UPDATE satellite.acquisition_jobs SET status='running',
            attempts=attempts+1,lease_token=%s,lease_until=now()+interval '15 minutes'
            WHERE id=%s RETURNING *""",
            (str(uuid4()), row["id"]),
        ).fetchone()


def stations(lake_id: Any) -> list[dict[str, Any]]:
    """Estaciones activas del lago (máximo 20) con su punto GeoJSON validado."""
    with get_db_connection() as connection:
        rows = connection.execute(
            """SELECT s.id,s.lake_id,s.code,s.point,l.name AS lake_name
            FROM public.stations s JOIN public.lakes l ON l.id=s.lake_id
            WHERE s.lake_id=%s AND s.status='active' AND l.status='active'
            ORDER BY s.id LIMIT %s""",
            (str(lake_id), MAX_STATIONS + 1),
        ).fetchall()
    if not rows or len(rows) > MAX_STATIONS:
        raise AcquisitionError("station_count_limit")
    for row in rows:
        try:
            lon, lat = row["point"]["coordinates"]
            if (
                row["point"]["type"] != "Point"
                or not -76 < lon < -66
                or not -56 < lat < -17
            ):
                raise ValueError("Coordinates")
        except (ValueError, TypeError, KeyError):
            raise AcquisitionError("invalid_station") from None
    return rows


def exists(station_id: Any, scene_id: str) -> bool:
    """¿Ya hay resultado para esta estación, escena y versión de procesamiento?"""
    with get_db_connection() as connection:
        return bool(
            connection.execute(
                """SELECT 1 FROM satellite.acquisition_results
                WHERE station_id=%s AND scene_id=%s AND processing_version=%s""",
                (str(station_id), scene_id, PROCESSING_VERSION),
            ).fetchone()
        )


def finish(job: dict[str, Any], results: list[dict[str, Any]], summary: dict) -> None:
    """Publica todos los resultados y cierra el trabajo en UNA transacción."""
    with get_db_connection() as connection:
        lease = connection.execute(
            """SELECT 1 FROM satellite.acquisition_jobs
            WHERE id=%s AND status='running' AND lease_token=%s AND lease_until>now()
            FOR UPDATE""",
            (job["id"], job["lease_token"]),
        ).fetchone()
        if not lease:
            raise AcquisitionError("lease_lost")
        lake = connection.execute(
            "SELECT status FROM public.lakes WHERE id=%s", (job["lake_id"],)
        ).fetchone()
        if not lake or lake["status"] != "active":
            raise AcquisitionError("lake_unavailable")
        # Todos los escritores pasan por el lease único: se vencen los bytes de más
        # de 30 días y se respeta un techo de 1 GiB de evidencia raster.
        connection.execute(
            """UPDATE satellite.acquisition_results SET raster=NULL
            WHERE created_at<now()-interval '30 days' AND raster IS NOT NULL"""
        )
        used = connection.execute(
            """SELECT coalesce(sum(octet_length(raster)),0) AS bytes
            FROM satellite.acquisition_results"""
        ).fetchone()["bytes"]
        if used + sum(len(result["raster"]) for result in results) > MAX_EVIDENCE_BYTES:
            raise AcquisitionError("storage_limit")
        for result in results:
            valid_station = connection.execute(
                """SELECT 1 FROM public.stations
                WHERE id=%s AND lake_id=%s AND status='active'""",
                (str(result["station_id"]), job["lake_id"]),
            ).fetchone()
            if not valid_station:
                raise AcquisitionError("station_unavailable")
            connection.execute(
                """INSERT INTO satellite.acquisition_results
                (id,job_id,station_id,lake_id,scene_id,processing_version,acquired_at,
                 raster_sha256,raster,provenance,quality,prediction)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT(station_id,scene_id,processing_version) DO NOTHING""",
                (
                    result["id"],
                    job["id"],
                    str(result["station_id"]),
                    job["lake_id"],
                    result["scene"].id,
                    PROCESSING_VERSION,
                    result["scene"].acquired_at,
                    result["raster_sha256"],
                    result["raster"],
                    Jsonb(result["provenance"]),
                    Jsonb(result["quality"]),
                    Jsonb(result["prediction"]) if result["prediction"] else None,
                ),
            )
        connection.execute(
            """UPDATE satellite.acquisition_jobs SET status='succeeded',summary=%s,
            finished_at=now(),error_code=NULL,lease_token=NULL,lease_until=NULL WHERE id=%s""",
            (Jsonb(summary), job["id"]),
        )


def fail(job: dict[str, Any], error: AcquisitionError) -> None:
    """Marca el intento fallido; si es reintentable, deja un enfriamiento de 1 minuto."""
    retry = error.retryable and job["attempts"] < MAX_ATTEMPTS
    with get_db_connection() as connection:
        # Un worker atrasado no puede pisar un lease más nuevo: se exige su token.
        connection.execute(
            """UPDATE satellite.acquisition_jobs SET
            status=%s,error_code=%s,finished_at=CASE WHEN %s THEN NULL ELSE now() END,
            lease_until=CASE WHEN %s THEN now()+interval '1 minute' ELSE NULL END
            WHERE id=%s AND status='running' AND lease_token=%s""",
            (
                "running" if retry else "failed",
                error.code,
                retry,
                retry,
                job["id"],
                job["lease_token"],
            ),
        )


def get_model_artifact(version: str) -> dict[str, Any] | None:
    """Artefacto JSON del modelo publicado en `scientific.backprop_models`."""
    with get_db_connection() as connection:
        return connection.execute(
            """SELECT id, version, artifact, checksum
            FROM scientific.backprop_models WHERE version=%s""",
            (version,),
        ).fetchone()
