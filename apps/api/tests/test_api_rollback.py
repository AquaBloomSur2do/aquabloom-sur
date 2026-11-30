"""Pruebas unitarias y de CLI para la reversión de versión de API (S3-50)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import verify_api_rollback as rollback_mod
from scripts.verify_api_rollback import (
    CATALOG_PATH,
    HEALTH_PATH,
    VERSION_PATH,
    verify_revision_endpoints,
)


class FakeHttpRequester:
    """Doble HTTP determinista para probar versión, salud y catálogo."""

    def __init__(self, responses: dict[str, tuple[int, str]]) -> None:
        self._responses = responses
        self.requested_urls: list[str] = []

    def get(
        self,
        url: str,
        *,
        timeout_seconds: float,
    ) -> tuple[int, str]:
        self.requested_urls.append(url)
        for suffix, response in self._responses.items():
            if url.endswith(suffix):
                return response
        return 404, json.dumps({"error": "Not Found"})


def test_verify_revision_endpoints_passes_when_version_health_and_catalog_ok():
    requester = FakeHttpRequester(
        {
            VERSION_PATH: (
                200,
                json.dumps(
                    {
                        "service": "AquaBloom Sur",
                        "version": "v1",
                        "commit": "ddf6ff1",
                    }
                ),
            ),
            HEALTH_PATH: (
                200,
                json.dumps(
                    {
                        "service": "AquaBloom Sur",
                        "version": "v1",
                        "commit": "ddf6ff1",
                        "status": "ok",
                        "database": {"status": "ok"},
                    }
                ),
            ),
            CATALOG_PATH: (
                200,
                json.dumps(
                    {
                        "data": [{"id": "lake-1", "name": "Lago Villarrica"}],
                        "meta": {"total": 1, "page": 1, "page_size": 5},
                    }
                ),
            ),
        }
    )

    summary = verify_revision_endpoints(
        phase="rollback",
        base_url="http://127.0.0.1:5000",
        expected_revision="ddf6ff1",
        requester=requester,
    )

    assert summary.passed is True
    assert summary.observed_commit == "ddf6ff1"
    assert [probe.name for probe in summary.probes] == [
        "version",
        "health",
        "catalog",
    ]
    assert all(probe.ok for probe in summary.probes)
    assert summary.probes[2].item_count == 1


def test_verify_revision_endpoints_fails_when_commit_did_not_revert():
    requester = FakeHttpRequester(
        {
            VERSION_PATH: (
                200,
                json.dumps(
                    {
                        "service": "AquaBloom Sur",
                        "version": "v1",
                        "commit": "a7c11bc",
                    }
                ),
            ),
            HEALTH_PATH: (
                200,
                json.dumps({"status": "ok", "commit": "a7c11bc"}),
            ),
            CATALOG_PATH: (
                200,
                json.dumps({"data": [], "meta": {"total": 0}}),
            ),
        }
    )

    summary = verify_revision_endpoints(
        phase="rollback",
        base_url="http://127.0.0.1:5000",
        expected_revision="ddf6ff1",
        requester=requester,
    )

    assert summary.passed is False
    assert summary.probes[0].ok is False
    assert "esperado=ddf6ff1" in summary.probes[0].detail
    assert summary.probes[1].ok is False
    assert summary.probes[2].ok is True


def test_verify_revision_endpoints_allows_catalog_503_only_when_configured():
    requester = FakeHttpRequester(
        {
            VERSION_PATH: (200, json.dumps({"commit": "ddf6ff1"})),
            HEALTH_PATH: (
                200,
                json.dumps({"status": "degraded", "commit": "ddf6ff1"}),
            ),
            CATALOG_PATH: (503, json.dumps({"detail": "DB no disponible"})),
        }
    )

    strict = verify_revision_endpoints(
        phase="probe",
        base_url="http://127.0.0.1:5000",
        expected_revision="ddf6ff1",
        requester=requester,
        allow_catalog_unavailable=False,
    )
    relaxed = verify_revision_endpoints(
        phase="probe",
        base_url="http://127.0.0.1:5000",
        expected_revision="ddf6ff1",
        requester=requester,
        allow_catalog_unavailable=True,
    )

    assert strict.passed is False
    assert strict.probes[2].ok is False
    assert relaxed.passed is True
    assert relaxed.probes[2].ok is True


def test_rehearse_rollback_rejects_identical_revisions(tmp_path: Path):
    requester = FakeHttpRequester({})

    with pytest.raises(ValueError, match="no pueden ser idénticas"):
        rollback_mod.rehearse_rollback(
            repo_root=tmp_path,
            candidate_revision="a7c11bc",
            previous_revision="a7c11bc",
            requester=requester,
        )


def test_cli_probe_returns_json_and_writes_output_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    fake = FakeHttpRequester(
        {
            VERSION_PATH: (200, json.dumps({"commit": "ddf6ff1"})),
            HEALTH_PATH: (
                200,
                json.dumps({"status": "ok", "commit": "ddf6ff1"}),
            ),
            CATALOG_PATH: (
                200,
                json.dumps({"data": [{"id": "lake-1"}]}),
            ),
        }
    )
    monkeypatch.setattr(rollback_mod, "UrllibHttpRequester", lambda: fake)
    output_file = tmp_path / "rollback.json"

    exit_code = rollback_mod.main(
        [
            "--mode",
            "probe",
            "--base-url",
            "http://127.0.0.1:5000",
            "--expected-revision",
            "ddf6ff1",
            "--format",
            "json",
            "--output-file",
            str(output_file),
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert payload["rollback"]["observed_commit"] == "ddf6ff1"
    assert output_file.is_file()


def test_cli_probe_returns_exit_code_2_without_expected_revision(
    capsys: pytest.CaptureFixture[str],
):
    exit_code = rollback_mod.main(["--mode", "probe"])

    assert exit_code == 2
    assert "ERROR:" in capsys.readouterr().err
