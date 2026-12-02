"""Pruebas unitarias para el ejecutor de CI y escaneo de secretos (S3-73)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import run_candidate_ci as ci_mod
from scripts.run_candidate_ci import (
    scan_files_for_secrets,
    scan_text_for_secrets,
)


def test_secret_scanner_detects_real_credentials_and_redacts_output():
    fake_aws = "AKIA" + "IOSFODNN7EXAMPLE"
    fake_gh = "ghp_" + ("A1b2C3d4E5f6" * 3)
    fake_key = "-----BEGIN " + "PRIVATE KEY-----"
    sample = (
        f"AWS_ACCESS_KEY_ID={fake_aws}\n"
        f"GITHUB_TOKEN={fake_gh}\n"
        f"{fake_key}\n"
    )

    findings = scan_text_for_secrets("apps/api/app/core/leak.py", sample)
    found_rules = {item.rule_id for item in findings}

    assert "aws_access_key" in found_rules
    assert "github_token" in found_rules
    assert "private_key_block" in found_rules
    for item in findings:
        assert fake_aws not in item.redacted_preview
        assert fake_gh not in item.redacted_preview


def test_secret_scanner_ignores_safe_placeholders_and_env_examples(tmp_path: Path):
    env_example = tmp_path / ".env.example"
    env_example.write_text(
        "DATABASE_URL=postgresql://<usuario>:<clave>@localhost:5432/aquabloom\n"
        "JWT_SECRET=<JWT_SECRET>\n"
        "INTERNAL_SERVICE_TOKEN=test-placeholder-token-value\n",
        encoding="utf-8",
    )
    real_env = tmp_path / ".env"
    real_env.write_text("JWT_SECRET=irrelevant\n", encoding="utf-8")

    scanned, findings = scan_files_for_secrets(tmp_path, [env_example, real_env])

    assert scanned == 2
    assert len(findings) == 1
    assert findings[0].rule_id == "tracked_env_file"
    assert findings[0].path == ".env"


def test_secret_scanner_passes_on_current_repository():
    repo_root = Path.cwd().resolve()
    tracked = ci_mod.list_tracked_files(repo_root)

    scanned, findings = scan_files_for_secrets(repo_root, tracked)

    assert scanned > 0
    assert findings == []


def test_execute_candidate_ci_aggregates_passed_and_failed_steps(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    safe_file = tmp_path / "README.md"
    safe_file.write_text("# AquaBloom Sur\n", encoding="utf-8")

    class FakeRunner:
        def __init__(self) -> None:
            self.calls = 0

        def run(self, args, *, cwd, env):
            self.calls += 1
            if "lint" in args:
                return 1, "", "ESLint error: unused var"
            return 0, "All checks passed!", ""

    monkeypatch.setattr(
        ci_mod,
        "resolve_git_commit_info",
        lambda _root: ("e9994e35fc48ffca2e4538beb5fbecfac9eb48a9", "e9994e3"),
    )
    monkeypatch.setattr(ci_mod, "list_tracked_files", lambda _root: [safe_file])

    report = ci_mod.execute_candidate_ci(tmp_path, runner=FakeRunner())

    assert report.commit_short == "e9994e3"
    assert report.passed is False
    assert any(
        check.name == "ESLint · Web" and check.status == "failed"
        for check in report.checks
    )
    assert any(
        check.category == "secret_scan" and check.status == "passed"
        for check in report.checks
    )


def test_cli_secrets_only_json_output_and_file(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    output_file = tmp_path / "ci-secrets.json"

    exit_code = ci_mod.main(
        [
            "--secrets-only",
            "--format",
            "json",
            "--output-file",
            str(output_file),
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ticket"] == "S3-73"
    assert payload["passed"] is True
    assert payload["secret_findings"] == []
    assert output_file.is_file()
