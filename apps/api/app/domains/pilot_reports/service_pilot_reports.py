"""Reglas de informes piloto (`POST`/`GET /api/v1/reports`, `GET .../{report_id}`).

Alta, en este orden:
1. Cuenta la escritura (`consume_library_write_attempt`, 429): el contrato aplica un
   límite común a las escrituras de biblioteca e informes.
2. Autor de biblioteca en la organización del informe (`can_author` de A1): 403.
3. Estimación (`scientific.backprop_estimates`): inexistente 404; de un lago de otra
   organización 403 (cita incompatible).
4. `expected_dataset_version` distinta de la versión de dataset de la estimación: 409.
5. Hasta 10 versiones de biblioteca: invisibles para el usuario (`can_read_version`) o
   inexistentes 404; sin publicar 409; incompatibles con la visibilidad del informe 403
   (un informe `organization` solo cita versiones `public` o `organization` de su
   misma organización, para que todo lector del informe pueda ver la cita).
6. Límite de `MAX_REPORTS_PER_OWNER` informes por propietario y organización: 409.
7. Inserta el informe y su evento `CREATE`/`pilot_report` en una sola transacción.

El `payload` se arma solo con datos reales de la estimación y de las versiones: lo que
la estimación no informa queda `available: false` y se lista en `missing_references`.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID, uuid4

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.library import access_service_library as access
from apps.api.app.domains.library import resources_model_library as library_model
from apps.api.app.domains.library.resources_service_library import build_attribution
from apps.api.app.domains.pilot_reports import model_pilot_reports as model
from apps.api.app.domains.pilot_reports.schemas_pilot_reports import (
    PilotReportInput,
    ReferenceMetrics,
)

# El contrato fija un 409 por "límite de informes" sin publicar el valor.
MAX_REPORTS_PER_OWNER = 100

PAYLOAD_SCHEMA = "aquabloom-pilot-report-v1"
REFERENCE_KINDS = ("result", "scene", "dataset", "model", "processing", "job")
EXPERIMENTAL_WARNING = (
    "Clorofila-a experimental: no acredita toxicidad, agua segura ni pronóstico."
)
UNCERTAINTY_WARNING = (
    "Incertidumbre calibrada no disponible; la dispersión entre redes no es un "
    "intervalo de confianza."
)
METRICS_SCOPE_WITH = "Métricas de referencia informadas por el resultado."
METRICS_SCOPE_WITHOUT = (
    "No se informan métricas de una evaluación nueva en este resultado."
)


class ReportForbiddenError(PermissionError):
    """Sin permiso de autor o cita incompatible (403)."""


class ReportNotFoundError(LookupError):
    """Estimación, recurso o informe inexistente o invisible (404)."""


class ReportConflictError(ValueError):
    """Límite de informes, versión sin publicar o versión de dataset distinta (409)."""


# --- Armado del payload ------------------------------------------------------------------


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _reference(report_id: UUID, kind: str, ref_id: Any, **extra: Any) -> dict[str, Any]:
    available = ref_id is not None
    return {
        "id": str(ref_id) if available else None,
        "available": available,
        "href": f"/api/v1/reports/{report_id}/references/{kind}" if available else None,
        **extra,
    }


def _references(
    report_id: UUID, estimate: Mapping[str, Any], payload: Mapping[str, Any]
) -> dict[str, dict[str, Any]]:
    scene_id = _text(payload.get("scene_id"))
    observed_at = payload.get("observed_at")
    return {
        "result": _reference(
            report_id,
            "result",
            estimate["id"],
            value=payload.get("value"),
            unit=payload.get("unit"),
            observed_at=observed_at,
            variable=payload.get("variable"),
        ),
        "scene": _reference(
            report_id,
            "scene",
            scene_id,
            acquired_at=payload.get("scene_acquired_at", observed_at)
            if scene_id
            else None,
        ),
        "dataset": _reference(
            report_id,
            "dataset",
            _text(payload.get("dataset_id")),
            version=_text(payload.get("dataset_version")),
        ),
        "model": _reference(
            report_id, "model", estimate["model_id"], version=estimate["model_version"]
        ),
        "processing": _reference(
            report_id, "processing", _text(payload.get("processing_version"))
        ),
        "job": _reference(report_id, "job", _text(payload.get("job_id"))),
    }


def _measurement(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    measurements = payload.get("measurements")
    if not isinstance(measurements, list):
        return None
    candidates = [item for item in measurements if isinstance(item, dict)]
    sample_id = payload.get("sample_id")
    for item in candidates:
        if sample_id is not None and str(item.get("id")) == str(sample_id):
            return item
    return candidates[0] if candidates else None


def _metrics(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    raw = payload.get("metrics")
    if not isinstance(raw, dict):
        return None
    try:
        return ReferenceMetrics.model_validate(raw).model_dump()
    except ValueError:
        return None


def _warnings(payload: Mapping[str, Any], missing: list[str]) -> list[str]:
    warnings: list[str] = []
    for warning in [
        *(payload.get("warnings") if isinstance(payload.get("warnings"), list) else []),
        EXPERIMENTAL_WARNING,
        UNCERTAINTY_WARNING,
    ]:
        if isinstance(warning, str) and warning.strip() and warning not in warnings:
            warnings.append(warning)
    if missing:
        warnings.append(
            "Referencias no informadas por el resultado: " + ", ".join(missing) + "."
        )
    return warnings


def _resource(version: Mapping[str, Any]) -> dict[str, Any]:
    base = (
        f"/api/v1/library/resources/{version['resource_id']}/versions/{version['id']}"
    )
    has_file = version.get("file_checksum") is not None
    return {
        "id": str(version["id"]),
        "resource_id": str(version["resource_id"]),
        "version": version["number"],
        "license": version["license"],
        "source_url": version["source_url"],
        "attribution": build_attribution(version),
        "checksum": version.get("file_checksum"),
        "href": f"{base}/file" if has_file else base,
    }


def build_payload(
    report_id: UUID,
    data: PilotReportInput,
    estimate: Mapping[str, Any],
    versions: list[Mapping[str, Any]],
) -> dict[str, Any]:
    """`PilotReportPayload` con datos reales; nada se inventa."""
    payload = estimate["payload"] if isinstance(estimate["payload"], dict) else {}
    references = _references(report_id, estimate, payload)
    missing = [kind for kind in REFERENCE_KINDS if not references[kind]["available"]]
    metrics = _metrics(payload)
    quality = payload.get("quality")
    return {
        "schema": PAYLOAD_SCHEMA,
        "title": data.title,
        "method": data.method,
        "limitations": data.limitations,
        "content_format": "plain_text",
        "experimental": True,
        "warnings": _warnings(payload, missing),
        "references": references,
        "resources": [_resource(version) for version in versions],
        "quality": quality if isinstance(quality, dict) else None,
        "measurement": _measurement(payload),
        "metrics": metrics,
        "metrics_scope": METRICS_SCOPE_WITH if metrics else METRICS_SCOPE_WITHOUT,
        "missing_references": missing,
    }


# --- Reglas de las citas -------------------------------------------------------------------


def _cited_versions(
    connection: Any,
    actor: access.LibraryActor,
    data: PilotReportInput,
) -> list[dict[str, Any]]:
    versions = []
    for version_id in data.resource_version_ids:
        row = library_model.get_version_output(connection, version_id)
        if row is None or not access.can_read_version(
            actor, access.VersionAccess.from_row(row)
        ):
            raise ReportNotFoundError(
                f"La versión de biblioteca {version_id} no existe."
            )
        if row["status"] != access.PUBLISHED_STATUS:
            raise ReportConflictError(
                f"La versión de biblioteca {version_id} no está publicada."
            )
        if data.visibility == "organization" and not (
            row["visibility"] == access.PUBLIC_VISIBILITY
            or (
                row["visibility"] == access.ORGANIZATION_VISIBILITY
                and str(row["organization_id"]) == str(data.organization_id)
            )
        ):
            raise ReportForbiddenError(
                f"La versión {version_id} no es visible para todos los lectores de un "
                "informe de la organización."
            )
        versions.append(row)
    return versions


# --- Casos de uso ---------------------------------------------------------------------------


def create_report(
    data: PilotReportInput, *, principal: Mapping[str, Any]
) -> dict[str, Any]:
    actor = access.load_actor(principal)
    access.consume_library_write_attempt(actor.user_id)
    if not access.can_author(actor, data.organization_id):
        raise ReportForbiddenError(
            "No tienes permiso de autor de biblioteca en esta organización."
        )

    report_id = uuid4()
    with get_db_connection() as connection:
        estimate = model.get_estimate(connection, data.estimate_id)
        if estimate is None:
            raise ReportNotFoundError("La estimación no existe.")
        if str(estimate["lake_organization_id"]) != str(data.organization_id):
            raise ReportForbiddenError(
                "La estimación no pertenece a un lago de la organización del informe."
            )
        estimate_payload = (
            estimate["payload"] if isinstance(estimate["payload"], dict) else {}
        )
        if (
            data.expected_dataset_version is not None
            and data.expected_dataset_version != estimate_payload.get("dataset_version")
        ):
            raise ReportConflictError(
                "La versión de dataset de la estimación no coincide con "
                "expected_dataset_version."
            )
        versions = _cited_versions(connection, actor, data)

        model.lock_owner_reports(
            connection, organization_id=data.organization_id, owner_id=actor.user_id
        )
        if (
            model.count_owner_reports(
                connection, organization_id=data.organization_id, owner_id=actor.user_id
            )
            >= MAX_REPORTS_PER_OWNER
        ):
            raise ReportConflictError(
                f"Alcanzaste el límite de {MAX_REPORTS_PER_OWNER} informes en esta "
                "organización."
            )

        created = model.insert_report(
            connection,
            report_id=report_id,
            organization_id=data.organization_id,
            owner_id=actor.user_id,
            visibility=data.visibility,
            title=data.title,
            method=data.method,
            limitations=data.limitations,
            estimate_id=data.estimate_id,
            payload=build_payload(report_id, data, estimate, versions),
        )
        model.insert_report_audit_event(
            connection,
            actor_id=actor.user_id,
            report_id=report_id,
            organization_id=data.organization_id,
            metadata={
                "estimate_id": str(data.estimate_id),
                "visibility": data.visibility,
                "cited_versions": len(versions),
            },
        )
    return created


def list_reports(
    *, principal: Mapping[str, Any], limit: int, offset: int
) -> dict[str, Any]:
    with get_db_connection() as connection:
        items = model.list_visible_reports(
            connection, user_id=principal["user_id"], limit=limit, offset=offset
        )
    return {"items": items, "limit": limit, "offset": offset}


def get_report(report_id: UUID, *, principal: Mapping[str, Any]) -> dict[str, Any]:
    report = model.get_visible_report(principal["user_id"], report_id)
    if report is None:
        raise ReportNotFoundError("El informe no existe o no tienes acceso a él.")
    return report
