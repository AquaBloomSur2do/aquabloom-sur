import argparse
import hashlib
import json
import math
import shutil
import zipfile
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any
from uuid import UUID

SCHEMA_VERSION = "reference-evidence-package-v1"
SECRET_KEY_PARTS = (
    "secret",
    "token",
    "password",
    "credential",
    "authorization",
    "api_key",
    "apikey",
    "private_key",
    "key",
)


class EvidenceExportError(ValueError):
    """Error determinista al construir un paquete de evidencia incompleto."""


def _utc_timestamp(value: datetime | None = None) -> str:
    timestamp = value or datetime.now(UTC)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=UTC)
    return (
        timestamp.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    )


def _is_secret_key(key: object) -> bool:
    if not isinstance(key, str):
        return False
    normalized = key.lower().replace("-", "_")
    return any(part in normalized for part in SECRET_KEY_PARTS)


def sanitize_export_value(value: Any) -> Any:
    """Elimina credenciales y normaliza estructuras de datos antes de exportar."""
    if isinstance(value, Mapping):
        return {
            str(key): sanitize_export_value(item)
            for key, item in value.items()
            if not _is_secret_key(key)
        }
    if isinstance(value, (list, tuple)):
        return [sanitize_export_value(item) for item in value]
    if isinstance(value, Path):
        return str(value.name)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _require_uuid(value: Any, field_name: str) -> str:
    if value is None:
        raise EvidenceExportError(f"Falta {field_name} en el trabajo científico.")
    try:
        return str(UUID(str(value).strip()))
    except (AttributeError, TypeError, ValueError) as exc:
        raise EvidenceExportError(f"{field_name} debe ser un UUID válido.") from exc


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as artifact:
        for chunk in iter(lambda: artifact.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_artifact_name(value: str, fallback: str) -> str:
    if not isinstance(value, str) or not value.strip():
        return fallback
    name = PurePosixPath(value.replace("\\", "/")).name
    if name in {"", ".", ".."}:
        return fallback
    return name


def _safe_relative_location(value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        return None
    location = value.strip().replace("\\", "/")
    if location.startswith("/") or ":" in PurePosixPath(location).parts[0]:
        return None
    normalized = PurePosixPath(location)
    if ".." in normalized.parts:
        return None
    return str(normalized)


def _extract_metrics(result: Mapping[str, Any]) -> dict[str, Any]:
    metrics = result.get("metrics")
    pilot_report = result.get("pilot_report")
    if isinstance(pilot_report, Mapping):
        pilot_results = pilot_report.get("results")
        if isinstance(pilot_results, Mapping):
            pilot_metrics = pilot_results.get("metrics")
            if isinstance(pilot_metrics, Mapping):
                metrics = pilot_metrics
    if not isinstance(metrics, Mapping):
        raise EvidenceExportError(
            "El resultado no contiene métricas reales; no se puede exportar el paquete."
        )

    cleaned = sanitize_export_value(dict(metrics))
    required = ("mae", "rmse")
    if any(key not in cleaned for key in required):
        raise EvidenceExportError(
            "Las métricas deben incluir mae y rmse calculados por el experimento."
        )
    for key in required:
        value = cleaned[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise EvidenceExportError(f"La métrica {key} debe ser numérica.")
    return cleaned


def _extract_warnings(result: Mapping[str, Any]) -> list[str]:
    warnings: list[str] = []
    candidates: Sequence[Any] = (
        result.get("warnings"),
        result.get("limitations"),
    )
    pilot_report = result.get("pilot_report")
    if isinstance(pilot_report, Mapping):
        candidates = (*candidates, pilot_report.get("limitations"))

    for candidate in candidates:
        if not isinstance(candidate, list):
            continue
        for item in candidate:
            if isinstance(item, str) and item.strip() and item.strip() not in warnings:
                warnings.append(item.strip())
    return warnings


def build_reference_evidence(
    execution: Mapping[str, Any],
    *,
    exported_at_utc: datetime | None = None,
) -> dict[str, Any]:
    """Construye el documento evidence.json sin escribirlo en disco."""
    job_id = _require_uuid(
        execution.get("job_id") or execution.get("id"),
        "job_id",
    )
    job_type = execution.get("job_type")
    if job_type not in {"training", "estimation", "modeling"}:
        raise EvidenceExportError("El tipo de trabajo científico no es válido.")
    if execution.get("job_type") != "training":
        raise EvidenceExportError(
            "El exportador referencia solo experimentos de entrenamiento."
        )

    status_value = execution.get("status")
    if status_value != "completed":
        raise EvidenceExportError(
            "Solo se puede exportar un experimento de referencia completado."
        )

    result = execution.get("result")
    if not isinstance(result, Mapping):
        raise EvidenceExportError("El resultado del experimento no está disponible.")

    metrics = _extract_metrics(result)
    warnings = _extract_warnings(result)

    provenance = result.get("provenance")
    pilot_report = result.get("pilot_report")
    pilot_provenance = (
        pilot_report.get("provenance") if isinstance(pilot_report, Mapping) else None
    )
    manifest_link = (
        pilot_provenance.get("manifest")
        if isinstance(pilot_provenance, Mapping)
        else None
    )
    if not isinstance(provenance, Mapping) and not isinstance(
        pilot_provenance, Mapping
    ):
        raise EvidenceExportError(
            "El resultado no contiene procedencia del dataset de referencia."
        )

    source = sanitize_export_value(
        provenance if isinstance(provenance, Mapping) else pilot_provenance
    )
    configuration = sanitize_export_value(
        result.get("reproducibility", {}).get("configuration", {})
        if isinstance(result.get("reproducibility"), Mapping)
        else execution.get("config", {})
    )

    manifest: dict[str, Any] = {
        "experiment_id": job_id,
        "schema_version": SCHEMA_VERSION,
        "exported_at_utc": _utc_timestamp(exported_at_utc),
        "experiment_type": "reference_training",
        "status": status_value,
        "job_type": "training",
        "source": source,
        "configuration": configuration,
    }
    correlation_id = execution.get("correlation_id")
    if isinstance(correlation_id, str) and correlation_id.strip():
        manifest["correlation_id"] = correlation_id.strip()

    artifacts: list[dict[str, Any]] = []
    manifest_checksum = None
    if isinstance(provenance, Mapping):
        manifest_checksum = provenance.get("manifest_checksum")
    elif isinstance(manifest_link, Mapping):
        manifest_checksum = manifest_link.get("manifest_checksum")

    dataset_location = None
    if isinstance(manifest_link, Mapping):
        dataset_location = _safe_relative_location(manifest_link.get("storage_path"))
    if manifest_checksum or dataset_location:
        artifacts.append(
            {
                "name": "dataset-manifest.json",
                "role": "dataset_manifest",
                "type": "application/json",
                "location": dataset_location,
                "uri": dataset_location,
                "checksum_sha256": (
                    manifest_checksum.lower()
                    if isinstance(manifest_checksum, str)
                    else None
                ),
            }
        )

    model_artifact = result.get("model_artifact")
    if isinstance(model_artifact, Mapping):
        storage_path = _safe_relative_location(model_artifact.get("storage_path"))
        checksum = model_artifact.get("checksum")
        artifacts.append(
            {
                "name": _safe_artifact_name(
                    PurePosixPath(storage_path).name if storage_path else "",
                    "model.pkl",
                ),
                "role": "model",
                "type": "application/octet-stream",
                "location": storage_path,
                "uri": storage_path,
                "checksum_sha256": (
                    checksum.lower()
                    if isinstance(checksum, str) and len(checksum) == 64
                    else None
                ),
                "size_bytes": (
                    model_artifact.get("size_bytes")
                    if isinstance(model_artifact.get("size_bytes"), int)
                    else None
                ),
                "bucket": (
                    model_artifact.get("bucket")
                    if isinstance(model_artifact.get("bucket"), str)
                    and not _is_secret_key("bucket")
                    else None
                ),
            }
        )

    return {
        "manifest": manifest,
        "metrics": metrics,
        "warnings": warnings,
        "artifacts": artifacts,
    }


def export_reference_experiment_package(
    execution: Mapping[str, Any],
    destination: str | Path,
    *,
    local_artifacts: Mapping[str, str | Path] | None = None,
    exported_at_utc: datetime | None = None,
) -> Path:
    """Guarda evidence.json y copia artefactos locales como directorio o ZIP."""
    evidence = build_reference_evidence(
        execution,
        exported_at_utc=exported_at_utc,
    )
    destination_path = Path(destination)

    if destination_path.suffix.lower() == ".zip":
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(
            destination_path,
            "w",
            compression=zipfile.ZIP_DEFLATED,
            compresslevel=9,
        ) as package:
            for role, raw_path in (local_artifacts or {}).items():
                artifact_path = Path(raw_path)
                if not artifact_path.is_file():
                    raise EvidenceExportError(
                        f"El artefacto local no existe: {raw_path}"
                    )
                name = _safe_artifact_name(artifact_path.name, f"{role}.bin")
                data = artifact_path.read_bytes()
                package.writestr(f"artifacts/{name}", data)
                _append_local_artifact(
                    evidence,
                    role=str(role),
                    name=name,
                    location=f"artifacts/{name}",
                    checksum=hashlib.sha256(data).hexdigest(),
                    size_bytes=len(data),
                )
            package.writestr(
                "evidence.json",
                json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
            )
        return destination_path

    if destination_path.exists() and not destination_path.is_dir():
        raise EvidenceExportError("La ruta de destino existe y no es un directorio.")
    destination_path.mkdir(parents=True, exist_ok=True)
    artifact_directory = destination_path / "artifacts"
    artifact_directory.mkdir(parents=True, exist_ok=True)

    for role, raw_path in (local_artifacts or {}).items():
        artifact_path = Path(raw_path)
        if not artifact_path.is_file():
            raise EvidenceExportError(f"El artefacto local no existe: {raw_path}")
        name = _safe_artifact_name(artifact_path.name, f"{role}.bin")
        target = artifact_directory / name
        shutil.copyfile(artifact_path, target)
        digest = _sha256_file(target)
        _append_local_artifact(
            evidence,
            role=str(role),
            name=name,
            location=f"artifacts/{name}",
            checksum=digest,
            size_bytes=target.stat().st_size,
        )

    (destination_path / "evidence.json").write_text(
        json.dumps(evidence, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return destination_path


def _append_local_artifact(
    evidence: dict[str, Any],
    *,
    role: str,
    name: str,
    location: str,
    checksum: str,
    size_bytes: int,
) -> None:
    evidence["artifacts"].append(
        {
            "name": name,
            "role": role,
            "type": "application/octet-stream",
            "location": location,
            "uri": location,
            "checksum_sha256": checksum,
            "size_bytes": size_bytes,
        }
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Exporta el paquete de evidencia del experimento de referencia."
    )
    parser.add_argument(
        "job_json", type=Path, help="JSON con el estado completo del trabajo."
    )
    parser.add_argument(
        "destination", type=Path, help="Directorio o archivo .zip de destino."
    )
    parser.add_argument(
        "--artifact",
        action="append",
        default=[],
        metavar="ROL=RUTA",
        help="Artefacto local a incluir; puede repetirse.",
    )
    args = parser.parse_args()

    with args.job_json.open("r", encoding="utf-8") as source:
        execution = json.load(source)
    local_artifacts: dict[str, str] = {}
    for item in args.artifact:
        if "=" not in item:
            parser.error("--artifact debe tener formato ROL=RUTA")
        role, path = item.split("=", 1)
        if not role.strip() or not path.strip():
            parser.error("--artifact debe tener rol y ruta no vacíos")
        local_artifacts[role.strip()] = path.strip()

    destination = export_reference_experiment_package(
        execution,
        args.destination,
        local_artifacts=local_artifacts,
    )
    print(destination)


if __name__ == "__main__":
    main()
