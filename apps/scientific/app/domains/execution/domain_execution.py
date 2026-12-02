import csv
import hashlib
import io
import json
import math
import re
import secrets
from collections.abc import Hashable, Iterable, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from apps.scientific.app.domains.execution.schemas_execution import (
    BaselineInfo,
    EstimationRequestInput,
    JobCreate,
    ModelScopeSpec,
    PilotManifestLink,
    PilotMetricsResult,
    PilotReport,
    PilotReportMethod,
    PilotReportProvenance,
    PilotReportResults,
    PilotReportSource,
    ScientificJobStatusEnum,
    TrainingMetrics,
    TrainingResult,
    ValidatedEstimationInput,
    normalize_processing_revision,
)

JOB_TIMEOUT_SECONDS = 10.0
MAX_ERROR_MESSAGE_LENGTH = 1000
DEFAULT_JOB_ERROR_MESSAGE = "Error interno durante la ejecución del trabajo científico."
PILOT_REQUIRED_LIMITATIONS = (
    "Resultado piloto preliminar o experimental; requiere validación independiente antes de usarse para decisiones operativas.",
    "La clorofila_a es un indicador de biomasa algal y no confirma toxicidad ni floración nociva sin análisis complementario.",
)
PROCESSING_REVISION_MISSING_LIMITATION = (
    "No se informó la revisión del procesamiento (APP_VERSION); "
    "la evidencia no identifica la revisión del pipeline."
)


class JobLimitExceededError(RuntimeError):
    """Error determinista cuando un trabajo excede un límite operativo permitido."""


class InvalidFixtureVersionError(ValueError):
    """Error determinista cuando la referencia de versión de un fixture es inválida o discordante."""


def _normalize_version_reference(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (str, UUID)):
        raise InvalidFixtureVersionError(
            "La referencia de versión del fixture está ausente o no es válida."
        )
    normalized = str(value).strip()
    if not normalized:
        raise InvalidFixtureVersionError(
            "La referencia de versión del fixture está ausente o vacía."
        )
    try:
        return str(UUID(normalized))
    except (TypeError, ValueError):
        return normalized


def _is_uuid_reference(value: str) -> bool:
    try:
        UUID(value)
        return True
    except (TypeError, ValueError):
        return False


def validate_fixture_version_reference(
    requested_version: str | UUID,
    fixture: Any,
    *,
    requested_version_name: str | None = None,
    requested_version_number: str | None = None,
) -> None:
    """Valida IDs y etiquetas de versión antes de incorporar un fixture al informe."""
    if requested_version is None:
        raise InvalidFixtureVersionError(
            "La referencia de versión solicitada está ausente."
        )
    requested_id = _normalize_version_reference(requested_version)
    requested_is_uuid = _is_uuid_reference(requested_id)

    requested_name: str | None = None
    if requested_version_name is not None:
        if isinstance(requested_version_name, str):
            normalized_name = requested_version_name.strip()
            if not normalized_name:
                raise InvalidFixtureVersionError(
                    "La referencia de nombre de versión solicitada no puede estar vacía."
                )
            requested_name = _normalize_version_reference(normalized_name)
        else:
            requested_name = _normalize_version_reference(requested_version_name)
    requested_number = (
        _normalize_version_reference(requested_version_number)
        if requested_version_number is not None
        else None
    )

    if fixture is None:
        raise InvalidFixtureVersionError(
            "El fixture no contiene una referencia de versión válida."
        )
    if hasattr(fixture, "model_dump"):
        fixture_data = fixture.model_dump(mode="json", exclude_none=True)
    else:
        fixture_data = fixture
    if not isinstance(fixture_data, Mapping):
        raise InvalidFixtureVersionError(
            "El fixture no contiene una referencia de versión válida."
        )

    primary_reference_keys = (
        "dataset_version_id",
        "requested_version",
        "requested_version_id",
        "version_id",
        "version",
    )
    id_references_found = False
    for key in primary_reference_keys:
        if key not in fixture_data:
            continue
        try:
            normalized = _normalize_version_reference(fixture_data[key])
        except InvalidFixtureVersionError as exc:
            raise InvalidFixtureVersionError(
                f"El fixture contiene una referencia de versión inválida en '{key}'."
            ) from exc
        id_references_found = True
        if normalized != requested_id:
            raise InvalidFixtureVersionError(
                f"El fixture referencia la versión '{normalized}' "
                f"pero se solicitó '{requested_id}' (campo '{key}')."
            )

    if "dataset_version" in fixture_data:
        try:
            fixture_name = _normalize_version_reference(fixture_data["dataset_version"])
        except InvalidFixtureVersionError as exc:
            raise InvalidFixtureVersionError(
                "El fixture contiene una referencia de versión inválida "
                "en 'dataset_version'."
            ) from exc
        if requested_name is not None:
            if fixture_name not in (requested_name, requested_id):
                raise InvalidFixtureVersionError(
                    f"El fixture referencia la versión '{fixture_name}' "
                    f"pero se solicitó '{requested_name}' "
                    "(campo 'dataset_version')."
                )
        elif not requested_is_uuid or _is_uuid_reference(fixture_name):
            if fixture_name != requested_id:
                raise InvalidFixtureVersionError(
                    f"El fixture referencia la versión '{fixture_name}' "
                    f"pero se solicitó '{requested_id}' "
                    "(campo 'dataset_version')."
                )
        elif requested_number is not None:
            label_version = re.search(
                r"(?:^|[-_.])v?([0-9]+(?:\.[0-9]+)*)$",
                fixture_name,
                re.IGNORECASE,
            )
            if label_version is None:
                raise InvalidFixtureVersionError(
                    "El fixture contiene dataset_version no verificable "
                    f"('{fixture_name}') contra el número de versión solicitado "
                    f"'{requested_number}'."
                )
            if label_version.group(1) != requested_number:
                raise InvalidFixtureVersionError(
                    f"La etiqueta de versión '{fixture_name}' no corresponde "
                    f"al número de versión solicitado '{requested_number}'."
                )
        elif not id_references_found:
            raise InvalidFixtureVersionError(
                "El fixture contiene dataset_version no verificable "
                f"('{fixture_name}') contra el UUID solicitado '{requested_id}' "
                "sin una clave de ID concordante ni requested_version_name."
            )

    if not id_references_found and "dataset_version" not in fixture_data:
        raise InvalidFixtureVersionError(
            "El fixture no contiene una referencia de versión válida."
        )


def verify_and_deserialize_model_artifact(
    artifact_bytes: bytes, expected_checksum: str
) -> dict[str, Any]:
    """Verifica el SHA-256 y deserializa un artefacto JSON."""
    if not isinstance(artifact_bytes, bytes):
        raise TypeError("El artefacto del modelo debe ser bytes.")
    if (
        not isinstance(expected_checksum, str)
        or len(expected_checksum) != 64
        or any(
            character not in "0123456789abcdefABCDEF" for character in expected_checksum
        )
    ):
        raise ValueError("El checksum esperado del artefacto no es válido.")

    actual_checksum = hashlib.sha256(artifact_bytes).hexdigest()
    if not secrets.compare_digest(actual_checksum, expected_checksum.lower()):
        raise ValueError("Checksum del artefacto del modelo incorrecto.")

    try:
        artifact = json.loads(artifact_bytes)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("El artefacto del modelo contiene JSON inválido.") from exc
    if not isinstance(artifact, dict):
        raise TypeError("El artefacto del modelo debe ser un objeto JSON.")
    return artifact


def validate_and_normalize_inference_points(
    points: Any, max_points: int = 100
) -> list[dict[str, Any]]:
    """Valida y normaliza puntos de inferencia antes de realizar I/O."""
    if not isinstance(points, list):
        raise TypeError("points debe ser una lista.")
    if not points:
        raise ValueError("La lista de puntos no puede estar vacía.")
    if not isinstance(max_points, int) or isinstance(max_points, bool):
        raise TypeError("max_points debe ser un entero.")
    if max_points < 1:
        raise ValueError("max_points debe ser mayor a cero.")
    if len(points) > max_points:
        raise JobLimitExceededError(
            f"Límite de ejecución excedido: máximo {max_points} puntos."
        )

    normalized_points: list[dict[str, Any]] = []
    for point in points:
        if not isinstance(point, dict):
            raise TypeError("Cada punto debe ser un objeto.")
        point_id = point.get("point_id")
        if not isinstance(point_id, str) or not point_id.strip():
            raise ValueError("Cada punto debe contener point_id.")

        normalized_point = dict(point)
        normalized_point["point_id"] = point_id.strip()
        for coordinate, minimum, maximum in (
            ("latitude", -90, 90),
            ("longitude", -180, 180),
        ):
            value = point.get(coordinate)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise TypeError(f"{coordinate} debe ser un número finito válido.")
            if not math.isfinite(value) or not minimum <= value <= maximum:
                raise ValueError(f"{coordinate} está fuera de rango o no es finito.")

        features = point.get("features", {})
        if not isinstance(features, dict):
            raise TypeError("features del punto debe ser un objeto.")
        for feature_name, feature_value in features.items():
            if not isinstance(feature_name, str):
                raise TypeError("Los nombres de features deben ser texto.")
            if isinstance(feature_value, bool) or not isinstance(
                feature_value, (int, float)
            ):
                raise TypeError(f"El feature '{feature_name}' debe ser numérico.")
            if not math.isfinite(feature_value):
                raise ValueError(f"El feature '{feature_name}' no es finito.")
        normalized_point["features"] = dict(features)
        normalized_points.append(normalized_point)
    return normalized_points


def execute_point_inference(
    artifact: dict[str, Any],
    points: list[dict[str, Any]],
    max_points: int = 100,
) -> list[dict[str, Any]]:
    """Ejecuta inferencia por punto para artefactos baseline o de regresión lineal."""
    normalized_points = validate_and_normalize_inference_points(points, max_points)

    if "prediction_value" in artifact:
        prediction_value = artifact["prediction_value"]
        if isinstance(prediction_value, bool) or not isinstance(
            prediction_value, (int, float)
        ):
            raise TypeError("prediction_value del artefacto no es numérico.")
        prediction_value = float(prediction_value)
        if not math.isfinite(prediction_value):
            raise ValueError("prediction_value del artefacto no es finito.")
        predictions: list[dict[str, Any]] = []
        for point in normalized_points:
            predictions.append(
                {
                    "point_id": point["point_id"],
                    "latitude": point.get("latitude"),
                    "longitude": point.get("longitude"),
                    "predicted_value": prediction_value,
                }
            )
        return predictions

    intercept = artifact.get("intercept")
    coefficients = artifact.get("coefficients")
    if isinstance(intercept, bool) or not isinstance(intercept, (int, float)):
        raise TypeError("El artefacto lineal no contiene un intercept válido.")
    if not isinstance(coefficients, dict):
        single_coefficient = artifact.get("coefficient")
        if isinstance(single_coefficient, bool) or not isinstance(
            single_coefficient, (int, float)
        ):
            raise TypeError("El artefacto lineal no contiene coefficients válidos.")
        coefficients = {"ndci": single_coefficient}
    if not coefficients:
        raise ValueError("El artefacto lineal no contiene coefficients.")

    intercept_value = float(intercept)
    if not math.isfinite(intercept_value):
        raise ValueError("El intercept del artefacto no es finito.")

    validated_coefficients: dict[str, float] = {}
    for feature_name, raw_coefficient in coefficients.items():
        if isinstance(raw_coefficient, bool) or not isinstance(
            raw_coefficient, (int, float)
        ):
            raise TypeError(
                f"El coeficiente de {feature_name} del artefacto no es válido."
            )
        coefficient = float(raw_coefficient)
        if not math.isfinite(coefficient):
            raise ValueError(
                f"El coeficiente de {feature_name} del artefacto no es finito."
            )
        validated_coefficients[str(feature_name)] = coefficient

    predictions: list[dict[str, Any]] = []
    for point in normalized_points:
        point_id = point["point_id"]
        features = point["features"]

        predicted_value = intercept_value
        for feature_name, coefficient in validated_coefficients.items():
            raw_feature_value = features.get(feature_name)
            if isinstance(raw_feature_value, bool) or not isinstance(
                raw_feature_value, (int, float)
            ):
                raise TypeError(
                    f"El punto {point_id} no contiene el feature '{feature_name}'."
                )
            feature_value = float(raw_feature_value)
            if not math.isfinite(feature_value):
                raise ValueError(
                    f"El feature '{feature_name}' del punto {point_id} no es finito."
                )
            predicted_value += coefficient * feature_value
        if not math.isfinite(predicted_value):
            raise ValueError(f"La predicción del punto {point_id} no es finita.")

        predictions.append(
            {
                "point_id": point_id,
                "latitude": point.get("latitude"),
                "longitude": point.get("longitude"),
                "predicted_value": predicted_value,
            }
        )
    return predictions


def resolve_job_timeout(timeout_seconds: float | None) -> float:
    """Valida y resuelve el tiempo máximo permitido para un trabajo científico."""
    resolved = JOB_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds
    if not isinstance(resolved, (int, float)) or isinstance(resolved, bool):
        raise TypeError("El tiempo máximo de ejecución debe ser numérico.")
    if not math.isfinite(resolved) or resolved <= 0:
        raise ValueError(
            "El tiempo máximo de ejecución debe ser un número finito mayor a 0."
        )
    return float(resolved)


def sanitize_error_message(
    message: str | None,
    *,
    fallback: str = DEFAULT_JOB_ERROR_MESSAGE,
    max_length: int = MAX_ERROR_MESSAGE_LENGTH,
) -> str:
    """Normaliza espacios, garantiza texto no vacío y acota el largo del error."""
    normalized = " ".join((message or "").split())
    if not normalized:
        normalized = fallback
    if len(normalized) <= max_length:
        return normalized
    return f"{normalized[: max_length - 3].rstrip()}..."


def build_timeout_error_message(timeout_seconds: float) -> str:
    return sanitize_error_message(
        f"Tiempo máximo de ejecución excedido (Timeout de {timeout_seconds}s)."
    )


def format_limit_exceeded_error_message(exc: JobLimitExceededError) -> str:
    detail = str(exc).strip()
    if not detail:
        return "Límite operativo de ejecución excedido."
    if detail.lower().startswith("límite"):
        return sanitize_error_message(detail)
    return sanitize_error_message(f"Límite de ejecución excedido: {detail}")


def format_exception_error_message(exc: Exception) -> str:
    if isinstance(exc, InvalidFixtureVersionError):
        return sanitize_error_message(
            "Se rechazó el fixture por una referencia de versión inválida o discordante."
        )
    return sanitize_error_message(DEFAULT_JOB_ERROR_MESSAGE)


def build_running_update_payload(started_at: str) -> dict[str, Any]:
    return {
        "status": "running",
        "started_at": started_at,
    }


def build_training_limitations(
    provenance: dict[str, Any] | None,
    *,
    train_sample_count: int,
    validation_sample_count: int,
) -> list[str]:
    """Limitaciones científicas de un entrenamiento, sin atribuir precisión no medida."""
    origin = provenance.get("origin") if provenance else None
    limitations: list[str] = list(PILOT_REQUIRED_LIMITATIONS)
    if origin == "synthetic":
        limitations.append(
            "Los datos de entrenamiento son sintéticos (piloto): el resultado "
            "demuestra el flujo técnico y no describe el estado real del lago."
        )
    elif origin == "mixed":
        limitations.append(
            "El dataset combina fuentes sintéticas y no sintéticas: el resultado "
            "no puede atribuirse solo a mediciones reales."
        )
    elif origin == "real":
        limitations.append(
            "El manifiesto no marca fuentes sintéticas, pero este proceso no "
            "verificó de forma independiente la autenticidad de los datos."
        )
    else:
        limitations.append(
            "El origen del dataset no está disponible: no se puede afirmar si "
            "es real o sintético."
        )
    limitations.extend(
        [
            (
                "El modelo es una línea base (promedio de clorofila_a) que no usa "
                "variables explicativas ni imágenes satelitales."
            ),
            (
                "MAE y RMSE se calculan sobre una partición de validación "
                "secuencial del mismo dataset "
                f"({train_sample_count} muestras de entrenamiento y "
                f"{validation_sample_count} de validación); no hay validación "
                "independiente con mediciones de campo."
            ),
            (
                "No se calculó exactitud (accuracy) contra valores de referencia "
                "independientes: no debe atribuirse precisión al resultado."
            ),
        ]
    )
    return limitations


def build_completed_update_payload(
    result: dict[str, Any], completed_at: str
) -> dict[str, Any]:
    return {
        "status": "completed",
        "result": result,
        "error_message": None,
        "completed_at": completed_at,
    }


def build_failure_update_payload(
    error_message: str, completed_at: str
) -> dict[str, Any]:
    return {
        "status": "failed",
        "result": None,
        "error_message": sanitize_error_message(error_message),
        "completed_at": completed_at,
    }


def parse_training_csv(
    file_bytes: bytes, expected_checksum: str
) -> list[dict[str, Any]]:
    """Verifica y convierte el CSV de entrenamiento en filas numéricas."""
    if not file_bytes:
        raise ValueError("El archivo CSV está vacío.")

    actual_checksum = hashlib.sha256(file_bytes).hexdigest()
    if actual_checksum != expected_checksum:
        raise ValueError("Checksum del archivo de entrenamiento incorrecto.")

    try:
        csv_text = file_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(
            "El archivo de entrenamiento no está codificado en UTF-8."
        ) from exc

    reader = csv.DictReader(io.StringIO(csv_text))
    fieldnames = reader.fieldnames or []
    target_column = (
        "chlorophyll_a"
        if "chlorophyll_a" in fieldnames
        else "clorofila_a"
        if "clorofila_a" in fieldnames
        else None
    )
    if target_column is None:
        raise ValueError(
            "El archivo CSV no contiene la columna objetivo 'chlorophyll_a' ni 'clorofila_a'."
        )

    rows = list(reader)
    if not rows:
        raise ValueError("El archivo CSV está vacío.")

    validated_rows: list[dict[str, Any]] = []
    for row in rows:
        value = row.get(target_column)
        if value is None or value.strip() == "":
            raise ValueError(f"Valor faltante en la columna '{target_column}'.")
        try:
            target = float(value)
        except ValueError as exc:
            raise ValueError(
                f"Valor no numérico o inválido en '{target_column}': {value}"
            ) from exc
        if not math.isfinite(target):
            raise ValueError(
                f"Valor no numérico o inválido en '{target_column}': {value}"
            )
        row["clorofila_a"] = target
        row["chlorophyll_a"] = target
        validated_rows.append(row)

    return validated_rows


def split_training_validation(
    data: list[dict[str, Any]], split_ratio: float = 0.8
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Divide secuencialmente los datos y reserva observaciones para evaluación."""
    if not math.isfinite(split_ratio) or not 0 < split_ratio < 1:
        raise ValueError("La proporción de entrenamiento debe estar entre 0 y 1.")
    if len(data) < 2:
        raise ValueError(
            "Se requieren al menos 2 observaciones para evaluar el modelo."
        )

    train_size = max(1, int(len(data) * split_ratio))
    if train_size == len(data):
        train_size = len(data) - 1
    return data[:train_size], data[train_size:]


def calculate_baseline(
    train_data: list[dict[str, Any]],
    val_data: list[dict[str, Any]],
    version: str | None = None,
    dataset_version_id: str | None = None,
    model_version_id: str | None = None,
) -> dict[str, Any]:
    if not train_data:
        raise ValueError(
            "Conjunto de entrenamiento vacío. Imposible calcular baseline."
        )
    if not val_data:
        raise ValueError("Conjunto de evaluación vacío. Imposible calcular métricas.")

    train_targets = [row["clorofila_a"] for row in train_data]
    prediction_value = sum(train_targets) / len(train_targets)
    val_targets = [row["clorofila_a"] for row in val_data]
    predictions = [prediction_value] * len(val_data)
    mae = sum(
        abs(actual - prediction)
        for actual, prediction in zip(val_targets, predictions, strict=True)
    ) / len(val_targets)
    rmse = math.sqrt(
        sum(
            (actual - prediction) ** 2
            for actual, prediction in zip(val_targets, predictions, strict=True)
        )
        / len(val_targets)
    )

    resolved_version = version or model_version_id or dataset_version_id
    warnings = [
        "Modelo baseline de referencia basado en la media de clorofila_a de entrenamiento; no incorpora variables espectrales ni espaciales."
    ]
    if len(train_data) < 10 or len(val_data) < 5:
        warnings.append(
            f"Tamaño de muestra reducido (entrenamiento={len(train_data)}, validación={len(val_data)}); interpretar métricas con precaución."
        )
    if not resolved_version:
        warnings.append(
            "Versión de dataset o modelo no informada durante la ejecución del baseline."
        )

    result = TrainingResult(
        model="baseline",
        baseline=BaselineInfo(
            strategy="mean_clorofila_a",
            target_variable="clorofila_a",
            prediction_value=prediction_value,
            train_sample_count=len(train_data),
            validation_sample_count=len(val_data),
        ),
        prediction_value=prediction_value,
        predictions=predictions,
        metrics=TrainingMetrics(mae=mae, rmse=rmse),
        version=resolved_version,
        dataset_version_id=dataset_version_id,
        model_version_id=model_version_id,
        status=ScientificJobStatusEnum.COMPLETED,
        warnings=warnings,
    )
    return result.model_dump(mode="json")


def build_pilot_report_method(
    *,
    model: str,
    strategy: str,
    target_variable: str,
    split_strategy: str = "sequential",
    split_ratio: float = 0.8,
    configuration: dict[str, Any] | None = None,
    code_version: str = "dev",
    environment: str = "development",
) -> PilotReportMethod:
    """Construye la sección method del informe piloto (S3-09)."""
    return PilotReportMethod(
        model=model,
        strategy=strategy,
        target_variable=target_variable,
        split_strategy=split_strategy,
        split_ratio=split_ratio,
        configuration=configuration or {},
        code_version=code_version,
        environment=environment,
    )


def build_pilot_report_results(
    *,
    prediction_value: float,
    predictions: list[float],
    mae: float,
    rmse: float,
    train_sample_count: int,
    validation_sample_count: int,
    unit: str = "ug/L",
) -> PilotReportResults:
    """Construye la sección results del informe piloto (S3-09 / S3-57)."""
    normalized_unit = unit.strip() if isinstance(unit, str) and unit.strip() else "ug/L"
    return PilotReportResults(
        prediction_value=prediction_value,
        predictions=predictions,
        unit=normalized_unit,
        metrics=TrainingMetrics(mae=mae, rmse=rmse),
        train_sample_count=train_sample_count,
        validation_sample_count=validation_sample_count,
    )


def build_pilot_report(
    *,
    method: PilotReportMethod,
    results: PilotReportResults,
    limitations: list[str],
    dataset_version_id: str,
    manifest_checksum: str,
    processing_revision: str | None = None,
    dataset_id: str | None = None,
    requested_version_name: str | None = None,
    requested_version_number: str | None = None,
    model_version_id: str | None = None,
    storage_path: str | None = None,
    sources: list[dict[str, Any] | PilotReportSource] | None = None,
    pilot_fixture: Any = None,
) -> dict[str, Any]:
    """Valida y serializa el informe piloto con método, resultados, limitaciones y procedencia."""
    if pilot_fixture is not None:
        validate_fixture_version_reference(
            dataset_version_id,
            pilot_fixture,
            requested_version_name=requested_version_name,
            requested_version_number=requested_version_number,
        )
    processing_revision = normalize_processing_revision(processing_revision)
    report_limitations = list(limitations)
    missing_revision_notice_present = any(
        limitation.strip() == PROCESSING_REVISION_MISSING_LIMITATION
        for limitation in report_limitations
        if isinstance(limitation, str)
    )
    if processing_revision is None and not missing_revision_notice_present:
        report_limitations.append(PROCESSING_REVISION_MISSING_LIMITATION)
    normalized_sources = (
        [
            source
            if isinstance(source, PilotReportSource)
            else PilotReportSource.model_validate(source)
            for source in sources
        ]
        if sources
        else "No informado"
    )
    report = PilotReport(
        method=method,
        results=results,
        limitations=report_limitations,
        provenance=PilotReportProvenance(
            dataset_id=dataset_id or "No informado",
            dataset_version_id=dataset_version_id,
            model_version_id=model_version_id or "No informado",
            processing_revision=processing_revision,
            manifest=PilotManifestLink(
                manifest_checksum=manifest_checksum,
                storage_path=storage_path,
                sources=normalized_sources,
            ),
        ),
    )
    return report.model_dump(mode="json")


def validate_group_partition_disjointness(
    training_groups: Iterable[Hashable],
    evaluation_groups: Iterable[Hashable],
) -> None:
    """Rechaza particiones que compartan grupos entre entrenamiento y evaluación."""
    overlap = set(training_groups).intersection(evaluation_groups)
    if overlap:
        groups = ", ".join(sorted(map(repr, overlap)))
        raise ValueError(
            f"Fuga de datos: grupos compartidos entre entrenamiento y evaluación: {groups}."
        )


def job_matches_request(
    job: dict[str, Any], payload: JobCreate, config: dict[str, Any]
) -> bool:
    return job.get("job_type") == payload.job_type and job.get("config") == config


def build_job_accepted_response(job: dict[str, Any]) -> dict[str, Any]:
    job_id = job.get("id") or job.get("job_id")
    return {
        "job_id": str(job_id),
        "status": job.get("status", "queued"),
        "message": "Trabajo encolado y en procesamiento.",
        "status_url": f"/api/v1/executions/{job_id}",
    }


PILOT_ALLOWED_VARIABLES = {
    "chlorophyll_a": "chlorophyll_a",
    "clorofila_a": "chlorophyll_a",
}
PILOT_ALLOWED_UNITS = {
    "ug/l": "ug/L",
    "µg/l": "ug/L",
    "μg/l": "ug/L",
    "mg/m3": "ug/L",
}
PILOT_ALLOWED_INDICES = {"ndci": "NDCI"}
INVALID_QUALITY_FLAGS = {"CLOUDY", "INVALID", "MASKED", "QUARANTINED", "REJECTED"}


class EstimationInputValidationError(ValueError):
    """Error determinista cuando el modelo o las observaciones son incompatibles para estimación."""


def _normalize_variable(value: str) -> str:
    key = value.strip().lower()
    if key not in PILOT_ALLOWED_VARIABLES:
        raise EstimationInputValidationError(
            f"Variable objetivo incompatible '{value}'. El piloto solo admite chlorophyll_a / clorofila_a."
        )
    return PILOT_ALLOWED_VARIABLES[key]


def _normalize_unit(value: str) -> str:
    key = value.strip().lower()
    if key not in PILOT_ALLOWED_UNITS:
        raise EstimationInputValidationError(
            f"Unidad incompatible '{value}'. Unidades admitidas: ug/L o mg/m3."
        )
    return PILOT_ALLOWED_UNITS[key]


def _normalize_index(value: str) -> str:
    key = value.strip().lower()
    if key not in PILOT_ALLOWED_INDICES:
        raise EstimationInputValidationError(
            f"Índice espectral incompatible '{value}'. El alcance piloto exige NDCI."
        )
    return PILOT_ALLOWED_INDICES[key]


def validate_estimation_inputs(
    model_spec: ModelScopeSpec,
    request: EstimationRequestInput,
) -> ValidatedEstimationInput:
    """
    Valida que el modelo y las observaciones espectrales sean compatibles (S2-169 / RN-06, RN-07, RN-08).
    Rechaza variable, unidad, lago, calidad o índice incompatibles antes de ejecutar la inferencia.
    """
    model_status = model_spec.status.strip().upper()
    if model_status in {"DEPRECATED", "REJECTED", "ARCHIVED", "DRAFT"}:
        raise EstimationInputValidationError(
            f"El modelo {model_spec.model_version_id} se encuentra en estado '{model_status}' y no puede usarse para estimación."
        )

    if model_spec.lake_id != request.lake_id:
        raise EstimationInputValidationError(
            f"Incompatibilidad geográfica: el modelo pertenece al lago {model_spec.lake_id}, pero la solicitud es para el lago {request.lake_id}."
        )

    req_variable = _normalize_variable(request.target_variable)
    mod_variable = _normalize_variable(model_spec.target_variable)
    if req_variable != mod_variable:
        raise EstimationInputValidationError(
            f"Variable solicitada ({req_variable}) incompatible con la variable del modelo ({mod_variable})."
        )

    req_unit = _normalize_unit(request.unit)
    mod_unit = _normalize_unit(model_spec.unit)
    if req_unit != mod_unit:
        raise EstimationInputValidationError(
            f"Unidad solicitada ({req_unit}) incompatible con la unidad del modelo ({mod_unit})."
        )

    req_index = _normalize_index(request.required_index)
    mod_index = _normalize_index(model_spec.required_index)
    if req_index != mod_index:
        raise EstimationInputValidationError(
            f"Índice solicitado ({req_index}) incompatible con el índice requerido por el modelo ({mod_index})."
        )

    if not request.observations:
        raise EstimationInputValidationError(
            "La solicitud de estimación no contiene observaciones espectrales."
        )

    warnings: list[str] = []
    if model_status == "EXPERIMENTAL":
        warnings.append(
            "El modelo se encuentra en condición EXPERIMENTAL; los resultados son preliminares y requieren validación local."
        )

    extrapolated_count = 0
    for obs in request.observations:
        if obs.lake_id != request.lake_id:
            raise EstimationInputValidationError(
                f"La observación {obs.observation_id} pertenece a otro lago ({obs.lake_id} != {request.lake_id})."
            )
        if obs.scene_id != request.scene_id:
            raise EstimationInputValidationError(
                f"La observación {obs.observation_id} pertenece a otra escena ({obs.scene_id} != {request.scene_id})."
            )

        obs_index = _normalize_index(obs.spectral_index)
        if obs_index != mod_index:
            raise EstimationInputValidationError(
                f"La observación {obs.observation_id} posee índice '{obs.spectral_index}', incompatible con '{mod_index}'."
            )

        quality_flag = obs.quality.strip().upper()
        if quality_flag in INVALID_QUALITY_FLAGS or quality_flag != "VALID":
            raise EstimationInputValidationError(
                f"La observación {obs.observation_id} tiene bandera de calidad inválida ('{obs.quality}')."
            )

        if (
            not math.isfinite(obs.index_value)
            or obs.index_value < -1.0
            or obs.index_value > 1.0
        ):
            raise EstimationInputValidationError(
                f"El valor del índice ({obs.index_value}) en la observación {obs.observation_id} está fuera del dominio físico [-1.0, 1.0]."
            )

        if (
            obs.index_value < model_spec.min_index_value
            or obs.index_value > model_spec.max_index_value
        ):
            extrapolated_count += 1

    if extrapolated_count > 0:
        warnings.append(
            f"Se detectaron {extrapolated_count} observaciones fuera del rango de entrenamiento [{model_spec.min_index_value}, {model_spec.max_index_value}] (extrapolación)."
        )

    return ValidatedEstimationInput(
        model_version_id=model_spec.model_version_id,
        lake_id=request.lake_id,
        scene_id=request.scene_id,
        target_variable=mod_variable,
        unit=mod_unit,
        required_index=mod_index,
        valid_observation_count=len(request.observations),
        warnings=warnings,
    )


def calculate_pilot_metrics(
    y_true: list[float], y_pred: list[float]
) -> PilotMetricsResult:
    """Calcula MAE, RMSE, sesgo y R² condicional cumpliendo RNF-26 (S2-157)."""
    if not y_true or not y_pred:
        raise ValueError(
            "Las listas de observaciones y predicciones no pueden estar vacías."
        )
    if len(y_true) != len(y_pred):
        raise ValueError("Las listas deben tener exactamente la misma longitud.")

    n = len(y_true)
    mean_y_true = sum(y_true) / n
    sum_error = 0.0
    sum_abs_error = 0.0
    sum_sq_error = 0.0
    ss_tot = 0.0

    for true_val, pred_val in zip(y_true, y_pred, strict=True):
        if not (math.isfinite(true_val) and math.isfinite(pred_val)):
            raise ValueError("Los valores deben ser finitos (sin NaN ni Inf).")
        error = pred_val - true_val
        sum_error += error
        sum_abs_error += abs(error)
        sum_sq_error += error**2
        ss_tot += (true_val - mean_y_true) ** 2

    mae = sum_abs_error / n
    rmse = math.sqrt(sum_sq_error / n)
    bias = sum_error / n

    limitations = [
        "R² no debe interpretarse de manera aislada; evalúe conjuntamente MAE, RMSE y sesgo (RNF-26)."
    ]
    if n < 10:
        limitations.append(
            f"Tamaño de muestra pequeño (n={n}). Interpretar con precaución."
        )

    r2_computable = False
    r2_val = None

    if n >= 2 and not math.isclose(ss_tot, 0.0, abs_tol=1e-12):
        r2_computable = True
        r2_val = round(1.0 - (sum_sq_error / ss_tot), 4)
    elif n < 2:
        limitations.append("R² no calculable: se requieren al menos 2 observaciones.")
    else:
        limitations.append(
            "R² no calculable: varianza de observaciones reales es cero."
        )

    return PilotMetricsResult(
        sample_count=n,
        mae=round(mae, 4),
        rmse=round(rmse, 4),
        bias=round(bias, 4),
        r2_computable=r2_computable,
        r2=r2_val,
        limitations=limitations,
    )


class PilotReportConflictError(RuntimeError):
    """Error de dominio cuando el trabajo piloto no admite persistir un informe."""


def _optional_uuid_string(value: Any) -> str | None:
    if value is None:
        return None
    try:
        return str(UUID(str(value).strip()))
    except (TypeError, ValueError):
        return None


def prepare_pilot_report_persistence_payload(
    *,
    job: dict[str, Any],
    organization_id: str,
    created_by: str | None,
    requested_report: PilotReport | dict[str, Any] | None = None,
    requested_title: str | None = None,
) -> dict[str, Any]:
    """Valida el estado del trabajo piloto y prepara el registro persistible (S3-59)."""
    if not isinstance(job, dict):
        raise TypeError("job debe ser un diccionario.")

    job_id = _optional_uuid_string(job.get("id") or job.get("job_id"))
    if job_id is None:
        raise ValueError("El trabajo científico no posee un identificador UUID válido.")

    job_status = str(job.get("status", "")).strip().lower()
    if job_status != ScientificJobStatusEnum.COMPLETED.value:
        raise PilotReportConflictError(
            "Solo se pueden guardar informes vinculados a trabajos piloto completados."
        )

    job_result = job.get("result") if isinstance(job.get("result"), dict) else {}
    job_config = job.get("config") if isinstance(job.get("config"), dict) else {}
    raw_report = job_result.get("pilot_report")
    if raw_report is None:
        raise PilotReportConflictError(
            "El trabajo completado no contiene un informe piloto para guardar."
        )
    canonical_report = (
        raw_report
        if isinstance(raw_report, PilotReport)
        else PilotReport.model_validate(raw_report)
    )
    validated_report = canonical_report
    if requested_report is not None:
        validated_report = (
            requested_report
            if isinstance(requested_report, PilotReport)
            else PilotReport.model_validate(requested_report)
        )
        canonical_references = canonical_report.provenance.model_dump(mode="json")
        requested_references = validated_report.provenance.model_dump(mode="json")
        for field in (
            "dataset_id",
            "dataset_version_id",
            "scene_id",
            "scene_identifier",
            "model_version_id",
            "manifest",
        ):
            if requested_references[field] != canonical_references[field]:
                raise ValueError(
                    f"La referencia '{field}' no coincide con la ejecución piloto."
                )
        requested_execution_id = requested_references["execution_job_id"]
        if requested_execution_id not in ("No informado", job_id):
            raise ValueError(
                "execution_job_id no coincide con la ejecución piloto vinculada."
            )

    job_dataset_version_id = _optional_uuid_string(
        job.get("dataset_version_id")
        or job_result.get("dataset_version_id")
        or job_config.get("version_id")
        or job_config.get("dataset_version_id")
    )
    report_dataset_version_id = _optional_uuid_string(
        validated_report.provenance.dataset_version_id
    )
    if (
        job_dataset_version_id is not None
        and report_dataset_version_id is not None
        and job_dataset_version_id != report_dataset_version_id
    ):
        raise ValueError(
            "La versión del dataset del informe no coincide con la ejecución piloto vinculada."
        )

    job_provenance = job_result.get("provenance")
    job_provenance = job_provenance if isinstance(job_provenance, dict) else {}
    job_dataset_id = _optional_uuid_string(
        job_config.get("dataset_id") or job_provenance.get("dataset_id")
    )
    report_dataset_id = _optional_uuid_string(validated_report.provenance.dataset_id)
    if (
        job_dataset_id is not None
        and report_dataset_id is not None
        and job_dataset_id != report_dataset_id
    ):
        raise ValueError(
            "El dataset del informe no coincide con la ejecución piloto vinculada."
        )

    job_model_version_id = _optional_uuid_string(
        job.get("model_version_id")
        or job_result.get("model_version_id")
        or job_config.get("model_version_id")
    )
    report_model_version_id = _optional_uuid_string(
        validated_report.provenance.model_version_id
    )
    if (
        job_model_version_id is not None
        and report_model_version_id is not None
        and job_model_version_id != report_model_version_id
    ):
        raise ValueError(
            "La versión del modelo del informe no coincide con la ejecución piloto vinculada."
        )

    resolved_dataset_version_id = report_dataset_version_id or job_dataset_version_id
    resolved_model_version_id = report_model_version_id or job_model_version_id
    resolved_dataset_id = report_dataset_id or job_dataset_id

    raw_scene_id = (
        job.get("scene_id") or job_result.get("scene_id") or job_config.get("scene_id")
    )
    resolved_scene_id = _optional_uuid_string(raw_scene_id)
    if raw_scene_id is not None and resolved_scene_id is None:
        raise ValueError("scene_id de la ejecución no es un UUID válido.")
    raw_scene_identifier = (
        job_result.get("scene_identifier")
        or job_config.get("scene_identifier")
        or validated_report.provenance.scene_identifier
    )
    scene_identifier = (
        raw_scene_identifier.strip()
        if isinstance(raw_scene_identifier, str) and raw_scene_identifier.strip()
        else "No informado"
    )
    job_type = str(job.get("job_type", "")).strip().lower()
    if job_type not in {"training", "estimation"}:
        raise ValueError(
            "El informe piloto solo admite trabajos training o estimation."
        )

    persisted_report = PilotReport(
        job_type=job_type,
        status=job_status,
        generated_at=datetime.now(UTC),
        method=validated_report.method,
        results=validated_report.results,
        limitations=list(
            dict.fromkeys(
                [
                    *canonical_report.limitations,
                    *validated_report.limitations,
                    *PILOT_REQUIRED_LIMITATIONS,
                ]
            )
        ),
        provenance=PilotReportProvenance(
            dataset_id=resolved_dataset_id or "No informado",
            dataset_version_id=resolved_dataset_version_id
            or validated_report.provenance.dataset_version_id,
            scene_id=resolved_scene_id or "No informado",
            scene_identifier=scene_identifier,
            model_version_id=resolved_model_version_id or "No informado",
            execution_job_id=job_id,
            manifest=validated_report.provenance.manifest,
        ),
    )

    normalized_title = (
        requested_title.strip()
        if isinstance(requested_title, str) and requested_title.strip()
        else f"Informe piloto — {validated_report.method.model} ({validated_report.provenance.dataset_version_id})"
    )
    if len(normalized_title) > 200:
        normalized_title = normalized_title[:200].rstrip()

    return {
        "organization_id": str(organization_id),
        "job_id": job_id,
        "dataset_version_id": resolved_dataset_version_id,
        "model_version_id": resolved_model_version_id,
        "title": normalized_title,
        "report": persisted_report.model_dump(mode="json"),
        "created_by": _optional_uuid_string(created_by),
    }
