import hashlib
import json
import zipfile
from datetime import UTC, datetime

import pytest

from apps.scientific.app.domains.execution.evidence_exporter import (
    EvidenceExportError,
    build_reference_evidence,
    export_reference_experiment_package,
)

JOB_ID = "77777777-7777-4777-8777-777777777777"


def completed_training(**overrides):
    execution = {
        "id": JOB_ID,
        "job_type": "training",
        "status": "completed",
        "config": {
            "algorithm": "baseline",
            "training_config": {"epochs": 1},
            "SUPABASE_KEY": "no-debe-exportarse",
        },
        "correlation_id": "s3-91-test",
        "result": {
            "metrics": {"mae": 1.25, "rmse": 1.5},
            "warnings": [
                "Tamaño de muestra reducido.",
            ],
            "limitations": [
                "No hay validación independiente con datos de campo.",
            ],
            "provenance": {
                "dataset_id": "11111111-1111-4111-8111-111111111111",
                "version_id": "22222222-2222-4222-8222-222222222222",
                "manifest_checksum": "a" * 64,
                "origin": "synthetic",
                "sources": [],
            },
            "pilot_report": {
                "limitations": ["No se calculó exactitud."],
                "provenance": {
                    "dataset_version_id": "22222222-2222-4222-8222-222222222222",
                    "manifest": {
                        "manifest_checksum": "a" * 64,
                        "storage_path": "datasets/dataset/manifest.json",
                        "sources": ["fixture-piloto"],
                    },
                },
            },
            "model_artifact": {
                "job_id": JOB_ID,
                "bucket": "model_artifacts",
                "storage_path": f"models/{JOB_ID}/model.pkl",
                "checksum": "b" * 64,
                "size_bytes": 12,
            },
        },
    }
    execution.update(overrides)
    return execution


def test_export_directory_contains_four_required_sections_and_local_checksum(tmp_path):
    artifact = tmp_path / "private-location-model.pkl"
    artifact.write_bytes(b"synthetic-model")

    destination = tmp_path / "evidence"
    result = export_reference_experiment_package(
        completed_training(),
        destination,
        local_artifacts={"model": artifact},
        exported_at_utc=datetime(2026, 11, 28, 19, 22, 57, tzinfo=UTC),
    )

    assert result == destination
    evidence_path = destination / "evidence.json"
    assert evidence_path.is_file()
    evidence = json.loads(evidence_path.read_text(encoding="utf-8"))

    assert {"manifest", "metrics", "warnings", "artifacts"}.issubset(evidence)
    assert evidence["manifest"]["experiment_id"] == JOB_ID
    assert evidence["manifest"]["schema_version"] == "reference-evidence-package-v1"
    assert evidence["manifest"]["exported_at_utc"] == "2026-11-28T19:22:57Z"
    assert evidence["metrics"] == {"mae": 1.25, "rmse": 1.5}
    assert evidence["warnings"]
    assert len(evidence["artifacts"]) >= 3

    local = next(
        item
        for item in evidence["artifacts"]
        if str(item["location"]).startswith("artifacts/")
    )
    copied = destination / local["location"]
    assert copied.read_bytes() == b"synthetic-model"
    assert local["checksum_sha256"] == hashlib.sha256(b"synthetic-model").hexdigest()
    assert "SUPABASE_KEY" not in evidence_path.read_text(encoding="utf-8")
    assert "no-debe-exportarse" not in evidence_path.read_text(encoding="utf-8")
    assert str(artifact) not in evidence_path.read_text(encoding="utf-8")


def test_export_zip_is_saved_and_is_readable(tmp_path):
    destination = tmp_path / "reference.zip"
    artifact = tmp_path / "model.bin"
    artifact.write_bytes(b"\x00synthetic")

    export_reference_experiment_package(
        completed_training(),
        destination,
        local_artifacts={"model_copy": artifact},
    )

    assert destination.is_file()
    with zipfile.ZipFile(destination) as package:
        assert set(package.namelist()) >= {
            "evidence.json",
            "artifacts/model.bin",
        }
        evidence = json.loads(package.read("evidence.json"))
        assert evidence["metrics"]["mae"] == 1.25
        assert package.read("artifacts/model.bin") == b"\x00synthetic"


def test_empty_warnings_are_explicit(tmp_path):
    execution = completed_training()
    execution["result"]["warnings"] = []
    execution["result"]["limitations"] = []
    execution["result"]["pilot_report"]["limitations"] = []

    evidence = build_reference_evidence(execution)

    assert evidence["warnings"] == []


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        ({"status": "failed"}, "completado"),
        ({"job_type": "estimation"}, "entrenamiento"),
    ],
)
def test_export_rejects_invalid_execution_state(mutation, message):
    with pytest.raises(EvidenceExportError, match=message):
        build_reference_evidence(completed_training(**mutation))


def test_export_rejects_missing_metrics_and_invalid_artifact_path(tmp_path):
    missing_metrics = completed_training()
    missing_metrics["result"].pop("metrics")
    with pytest.raises(EvidenceExportError, match="métricas reales"):
        build_reference_evidence(missing_metrics)

    missing_artifact = tmp_path / "missing.bin"
    with pytest.raises(EvidenceExportError, match="no existe"):
        export_reference_experiment_package(
            completed_training(),
            tmp_path / "package",
            local_artifacts={"model": missing_artifact},
        )
