"""Referencias de evidencia de un informe piloto (B5).

El informe guarda en `payload.references` lo que la estimación informaba al crearlo
(B3). Estas reglas no agregan nada a esa foto: solo la confirman contra la base.

- El informe se busca con `get_visible_report` de B3: ausente o invisible es 404.
- Una referencia está disponible solo si el informe la trae con `available: true` y un
  `id`, y además:
  - `result`: su `id` es la estimación del informe y esa fila sigue en
    `scientific.backprop_estimates`;
  - `model`: existe en `public.model_artifacts` (artefacto de un trabajo de la
    organización del informe) o en `scientific.backprop_models` (el modelo de la
    estimación); en este último caso `version` se lee de la base;
  - `job`: existe en `scientific.jobs` y es de la organización del informe;
  - `scene`, `dataset` y `processing`: basta lo que guardó el informe.
- Lo que no cumple queda `{id: null, available: false, href: null}` en el índice y
  responde 404 en `references/{kind}`. Nunca se inventa una referencia.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

import psycopg

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.pilot_reports import references_model_pilot_reports as model
from apps.api.app.domains.pilot_reports.model_pilot_reports import get_visible_report
from apps.api.app.domains.pilot_reports.service_pilot_reports import (
    REFERENCE_KINDS,
    ReportNotFoundError,
)

# Campos que el contrato agrega a cada tipo ("Campos por referencia de informe piloto").
EXTRA_FIELDS: dict[str, tuple[str, ...]] = {
    "result": ("value", "unit", "observed_at", "variable"),
    "scene": ("acquired_at",),
    "dataset": ("version",),
    "model": ("version",),
    "processing": (),
    "job": (),
}

UNAVAILABLE: dict[str, Any] = {"id": None, "available": False, "href": None}


def reference_href(report_id: UUID | str, kind: str) -> str:
    return f"/api/v1/reports/{report_id}/references/{kind}"


def _as_uuid(value: Any) -> UUID | None:
    try:
        return UUID(str(value))
    except (TypeError, ValueError):
        return None


def _stored_reference(report: Mapping[str, Any], kind: str) -> Mapping[str, Any] | None:
    """Referencia guardada en el informe, solo si dice estar disponible y trae `id`."""
    payload = report["payload"] if isinstance(report["payload"], Mapping) else {}
    references = payload.get("references")
    stored = references.get(kind) if isinstance(references, Mapping) else None
    if not isinstance(stored, Mapping) or stored.get("available") is not True:
        return None
    ref_id = stored.get("id")
    if not isinstance(ref_id, str) or not ref_id.strip():
        return None
    return stored


def _confirm(
    connection: psycopg.Connection,
    report: Mapping[str, Any],
    kind: str,
    stored: Mapping[str, Any],
) -> dict[str, Any] | None:
    """Campos adicionales confirmados contra la base; `None` si la fila no existe."""
    extra = {field: stored.get(field) for field in EXTRA_FIELDS[kind]}
    if kind == "result":
        estimate_id = _as_uuid(stored["id"])
        if estimate_id is None or str(estimate_id) != str(report["estimate_id"]):
            return None
        return extra if model.estimate_exists(connection, estimate_id) else None
    if kind == "model":
        model_id = _as_uuid(stored["id"])
        if model_id is None:
            return None
        artifact = model.get_model_artifact(
            connection, artifact_id=model_id, organization_id=report["organization_id"]
        )
        if artifact is not None:
            return extra
        backprop = model.get_backprop_model(connection, model_id)
        return {"version": backprop["version"]} if backprop is not None else None
    if kind == "job":
        job_id = _as_uuid(stored["id"])
        if job_id is None:
            return None
        job = model.get_job(
            connection, job_id=job_id, organization_id=report["organization_id"]
        )
        return extra if job is not None else None
    return extra


def resolve_reference(
    connection: psycopg.Connection, report: Mapping[str, Any], kind: str
) -> dict[str, Any] | None:
    """`EvidenceReference` disponible de `kind`, o `None` si no se puede confirmar."""
    stored = _stored_reference(report, kind)
    if stored is None:
        return None
    extra = _confirm(connection, report, kind, stored)
    if extra is None:
        return None
    return {
        "id": stored["id"],
        "available": True,
        "href": reference_href(report["id"], kind),
        **extra,
    }


def _visible_report(
    connection: psycopg.Connection, report_id: UUID, principal: Mapping[str, Any]
) -> dict[str, Any]:
    report = get_visible_report(principal["user_id"], report_id, connection=connection)
    if report is None:
        raise ReportNotFoundError("El informe no existe o no tienes acceso a él.")
    return report


def get_reference_index(
    report_id: UUID, *, principal: Mapping[str, Any]
) -> dict[str, Any]:
    """`ReferenceIndex`: las seis referencias confirmadas y las versiones citadas."""
    with get_db_connection() as connection:
        report = _visible_report(connection, report_id, principal)
        references = {
            kind: resolve_reference(connection, report, kind) or dict(UNAVAILABLE)
            for kind in REFERENCE_KINDS
        }
    payload = report["payload"] if isinstance(report["payload"], Mapping) else {}
    resources = payload.get("resources")
    return {
        "report_id": report["id"],
        "estimate_id": report["estimate_id"],
        "references": references,
        "resources": resources if isinstance(resources, list) else [],
        "missing_references": [
            kind for kind in REFERENCE_KINDS if not references[kind]["available"]
        ],
    }


def get_reference(
    report_id: UUID, kind: str, *, principal: Mapping[str, Any]
) -> dict[str, Any]:
    """Una referencia disponible; 404 si el informe o la referencia no existen."""
    with get_db_connection() as connection:
        report = _visible_report(connection, report_id, principal)
        reference = resolve_reference(connection, report, kind)
    if reference is None:
        raise ReportNotFoundError(
            f"La referencia {kind} no está disponible para este informe."
        )
    return reference
