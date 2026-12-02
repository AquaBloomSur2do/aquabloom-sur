"""Pruebas de recuperación de S3-81 coordinadas con la restauración de S3-75."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen

import pytest

REQUIRED_REPORT_LINKS = (
    "dataset_version_id",
    "scene_id",
    "model_version_id",
    "job_id",
)

# Expected values from the sample library manifest (its fixture lived in the removed scientific service).
# Pinning them avoids trusting a checksum calculated from the downloaded content.
SAMPLE_LIBRARY_SHA256 = "c2a25f7fb98e601422a5a774fb127e03be3cd9363f17ac5a09e0f3d456133e3b"
SAMPLE_LIBRARY_SIZE_BYTES = 238


@dataclass(frozen=True)
class RestoredReportReferences:
    report_id: str
    dataset_version_id: str
    scene_id: str
    model_version_id: str
    job_id: str


def verify_restored_file_integrity(
    downloaded_bytes: bytes,
    expected_sha256: str,
    expected_size_bytes: int | None = None,
) -> str:
    """Comprueba tamaño (si se informa) y digest SHA-256 en tiempo constante."""
    normalized_expected = expected_sha256.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", normalized_expected):
        raise ValueError('El SHA-256 esperado debe tener 64 caracteres hexadecimales.')

    if expected_size_bytes is not None and len(downloaded_bytes) != expected_size_bytes:
        raise AssertionError(
            f'Tamaño inesperado tras restaurar: {len(downloaded_bytes)} != {expected_size_bytes}'
        )

    actual_sha256 = hashlib.sha256(downloaded_bytes).hexdigest()
    if not hmac.compare_digest(actual_sha256, normalized_expected):
        raise AssertionError(
            f'Checksum SHA-256 alterado tras restaurar: {actual_sha256} != {normalized_expected}'
        )
    return actual_sha256


def extract_pilot_report_references(payload: dict[str, Any]) -> RestoredReportReferences:
    """Extrae y valida las cuatro referencias obligatorias desde la respuesta del informe."""
    report_id = str(payload.get("report_id") or payload.get("id") or "").strip()
    if not report_id:
        raise AssertionError("El informe recuperado no expone report_id/id.")

    nested_report = (
        payload.get("report") if isinstance(payload.get("report"), dict) else {}
    )
    provenance = (
        nested_report.get("provenance")
        if isinstance(nested_report.get("provenance"), dict)
        else {}
    )

    def _pick(field: str, *aliases: str) -> str:
        candidates = [
            payload.get(field),
            nested_report.get(field),
            provenance.get(field),
        ]
        for alias in aliases:
            candidates.extend(
                [
                    payload.get(alias),
                    nested_report.get(alias),
                    provenance.get(alias),
                ]
            )
        for value in candidates:
            if (
                isinstance(value, str)
                and value.strip()
                and value.strip() != "No informado"
            ):
                return value.strip()
        return ''

    resolved = {
        "dataset_version_id": _pick("dataset_version_id"),
        "scene_id": _pick("scene_id"),
        "model_version_id": _pick("model_version_id"),
        "job_id": _pick("job_id", "execution_job_id"),
    }

    missing = [field for field in REQUIRED_REPORT_LINKS if not resolved[field]]
    if missing:
        raise AssertionError(
            "Faltan referencias obligatorias en el informe restaurado: "
            f"{', '.join(missing)}"
        )

    return RestoredReportReferences(
        report_id=report_id,
        dataset_version_id=resolved['dataset_version_id'],
        scene_id=resolved['scene_id'],
        model_version_id=resolved['model_version_id'],
        job_id=resolved['job_id'],
    )


def verify_restored_pilot_report_links(
    payload: dict[str, Any],
    expected: RestoredReportReferences,
) -> RestoredReportReferences:
    """Verifica que el informe recuperado conserve el ID y los cuatro enlaces esperados."""
    actual = extract_pilot_report_references(payload)
    if actual != expected:
        raise AssertionError(
            f"Referencias del informe alteradas tras restaurar: {actual!r} != {expected!r}"
        )
    return actual


def _http_get(url: str, headers: dict[str, str]) -> tuple[bytes, dict[str, str]]:
    req = Request(url, headers=headers, method='GET')
    try:
        with urlopen(req, timeout=15) as resp:
            body = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return body, resp_headers
    except (HTTPError, URLError) as exc:
        raise AssertionError(
            f"Error HTTP consultando el endpoint del entorno restaurado: {exc}"
        ) from exc


def _build_endpoint_url(base_url: str, endpoint: str) -> str:
    if endpoint.startswith(("http://", "https://")):
        return endpoint
    return urljoin(f"{base_url.rstrip('/')}/", endpoint.lstrip("/"))


def test_verify_restored_file_integrity_accepts_exact_bytes_and_rejects_corruption():
    sample_bytes = b"abc"
    expected_sha256 = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    digest = verify_restored_file_integrity(
        sample_bytes,
        expected_sha256=expected_sha256,
        expected_size_bytes=len(sample_bytes),
    )
    assert digest == expected_sha256

    corrupted = b"abd"
    with pytest.raises(AssertionError, match='SHA-256'):
        verify_restored_file_integrity(
            corrupted,
            expected_sha256=expected_sha256,
        )


def test_verify_restored_pilot_report_links_validates_all_four_references():
    expected = RestoredReportReferences(
        report_id="44444444-4444-4444-8444-444444444444",
        dataset_version_id="bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb",
        scene_id="33333333-3333-4333-8333-333333333333",
        model_version_id="55555555-5555-4555-8555-555555555555",
        job_id="11111111-1111-4111-8111-111111111111",
    )
    payload = {
        "report_id": expected.report_id,
        "job_id": expected.job_id,
        "dataset_version_id": expected.dataset_version_id,
        "model_version_id": expected.model_version_id,
        "report": {
            "provenance": {
                "dataset_version_id": expected.dataset_version_id,
                "scene_id": expected.scene_id,
                "model_version_id": expected.model_version_id,
                "execution_job_id": expected.job_id,
            }
        },
    }

    verified = verify_restored_pilot_report_links(payload, expected)
    assert verified == expected

    broken_payload = {
        **payload,
        "report": {"provenance": {"dataset_version_id": expected.dataset_version_id}},
    }
    with pytest.raises(AssertionError, match="scene_id"):
        verify_restored_pilot_report_links(broken_payload, expected)


def test_s3_81_recovery_against_restored_s3_75_environment():
    """Ejecuta la comprobación E2E contra el entorno aislado restaurado por S3-75."""
    base_url = os.getenv("RECOVERY_API_BASE_URL", "").strip().rstrip("/")
    token = os.getenv("RECOVERY_AUTH_TOKEN", "").strip()
    org_id = os.getenv("RECOVERY_ORG_ID", "").strip()
    version_id = os.getenv("RECOVERY_LIBRARY_VERSION_ID", "").strip()
    report_id = os.getenv("RECOVERY_PILOT_REPORT_ID", "").strip()

    required_env = {
        "RECOVERY_API_BASE_URL": base_url,
        "RECOVERY_AUTH_TOKEN": token,
        "RECOVERY_ORG_ID": org_id,
        "RECOVERY_LIBRARY_VERSION_ID": version_id,
        "RECOVERY_PILOT_REPORT_ID": report_id,
        "RECOVERY_EXPECTED_DATASET_VERSION_ID": os.getenv(
            "RECOVERY_EXPECTED_DATASET_VERSION_ID", ""
        ).strip(),
        "RECOVERY_EXPECTED_SCENE_ID": os.getenv(
            "RECOVERY_EXPECTED_SCENE_ID", ""
        ).strip(),
        "RECOVERY_EXPECTED_MODEL_VERSION_ID": os.getenv(
            "RECOVERY_EXPECTED_MODEL_VERSION_ID", ""
        ).strip(),
        "RECOVERY_EXPECTED_JOB_ID": os.getenv(
            "RECOVERY_EXPECTED_JOB_ID", ""
        ).strip(),
    }
    missing_env = [key for key, value in required_env.items() if not value]
    if missing_env:
        pytest.skip(
            "Entorno aislado restaurado de S3-75 no configurado en esta sesión "
            f"(faltan: {', '.join(missing_env)})."
        )

    headers = {
        "Authorization": f"Bearer {token}",
        "X-Organization-ID": org_id,
    }

    file_endpoint = os.getenv(
        "RECOVERY_LIBRARY_FILE_PATH",
        f"/api/v1/library/versions/{version_id}/file",
    )
    downloaded_bytes, _ = _http_get(
        _build_endpoint_url(base_url, file_endpoint), headers=headers
    )
    verify_restored_file_integrity(
        downloaded_bytes,
        expected_sha256=SAMPLE_LIBRARY_SHA256,
        expected_size_bytes=SAMPLE_LIBRARY_SIZE_BYTES,
    )

    report_endpoint = os.getenv(
        "RECOVERY_PILOT_REPORT_PATH",
        f"/api/v1/pilot-reports/{report_id}",
    )
    raw_report, _ = _http_get(
        _build_endpoint_url(base_url, report_endpoint), headers=headers
    )
    report_payload = json.loads(raw_report.decode("utf-8"))

    expected_refs = RestoredReportReferences(
        report_id=report_id,
        dataset_version_id=required_env["RECOVERY_EXPECTED_DATASET_VERSION_ID"],
        scene_id=required_env["RECOVERY_EXPECTED_SCENE_ID"],
        model_version_id=required_env["RECOVERY_EXPECTED_MODEL_VERSION_ID"],
        job_id=required_env["RECOVERY_EXPECTED_JOB_ID"],
    )
    verify_restored_pilot_report_links(report_payload, expected_refs)
