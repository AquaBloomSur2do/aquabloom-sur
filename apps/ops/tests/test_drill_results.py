import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest

from apps.ops.drill_results import (
    DrillRecordError,
    append_record,
    main,
    prepare_record,
    read_records,
    validate_record,
)


def valid_record() -> dict[str, object]:
    return {
        "schema_version": "1",
        "executed_at": "2026-01-15T12:30:45Z",
        "system_revision": {
            "revision": "abcdef0123456789abcdef0123456789abcdef01",
            "environment": "test",
        },
        "deployment": {
            "status": "passed",
            "evidence_ref": "https://evidence.example/deployment/run-1",
            "observations": "Healthchecks sintéticos respondieron correctamente.",
        },
        "restoration": {
            "status": "passed",
            "evidence_ref": "artifact://ci/restore/run-1",
            "observations": "La evidencia de restauración es sintética.",
        },
        "recovery": {
            "status": "passed",
            "evidence_ref": "s3://evidence-bucket/recovery/run-1",
            "observations": "La evidencia de recuperación es sintética.",
        },
    }


def test_registers_drill_and_reads_it_back(tmp_path: Path):
    ledger = tmp_path / "records" / "drills.jsonl"

    record = append_record(ledger, valid_record())

    assert read_records(ledger) == [record]
    assert record["deployment"]["status"] == "passed"
    assert record["restoration"]["status"] == "passed"
    assert record["recovery"]["status"] == "passed"
    assert record["executed_at"] == "2026-01-15T12:30:45Z"
    assert record["system_revision"]["revision"].startswith("abcdef0")


@pytest.mark.parametrize("test_name", ["deployment", "restoration", "recovery"])
def test_rejects_missing_operational_test(test_name: str, tmp_path: Path):
    record = valid_record()
    del record[test_name]
    ledger = tmp_path / "drills.jsonl"

    with pytest.raises(DrillRecordError, match="Faltan campos requeridos"):
        append_record(ledger, record)
    assert not ledger.exists()


@pytest.mark.parametrize("field", ["executed_at", "system_revision"])
def test_rejects_missing_timestamp_or_revision(field: str, tmp_path: Path):
    record = valid_record()
    del record[field]
    ledger = tmp_path / "drills.jsonl"

    with pytest.raises(DrillRecordError, match="Faltan campos requeridos"):
        append_record(ledger, record)
    assert not ledger.exists()


@pytest.mark.parametrize(
    "timestamp",
    [
        "2026-01-15T12:30:45",
        "2026-01-15T12:30:45-03:00",
        "not-a-date",
    ],
)
def test_rejects_non_utc_or_invalid_timestamp(timestamp: str):
    record = valid_record()
    record["executed_at"] = timestamp

    with pytest.raises(DrillRecordError, match="ISO-8601"):
        validate_record(record)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("observations", "password=example-value"),
        ("evidence_ref", "https://user:password@evidence.example/run/1"),
        ("observations", "postgresql://user:password@database.example/aqua"),
        ("observations", "https://evidence.example/run?access_token=synthetic"),
        ("evidence_ref", "https://evidence.example/run?X-Amz-Signature=synthetic"),
        ("observations", "Authorization: Bearer abc.def.ghi"),
        (
            "observations",
            "github_pat_" + "0123456789" + "abcdefghij0123456789",
        ),
        (
            "observations",
            "eyJabcdefghijk.eyJabcdefghijk.eyJabcdefghijk",
        ),
    ],
)
def test_rejects_secret_values(field: str, value: str, tmp_path: Path):
    ledger = tmp_path / "drills.jsonl"
    record = valid_record()
    record["deployment"][field] = value

    with pytest.raises(DrillRecordError, match="secreto|credencial"):
        append_record(ledger, record)
    assert not ledger.exists()


def test_rejects_secret_fields(tmp_path: Path):
    record = valid_record()
    record["deployment"]["api_token"] = "synthetic-token"
    ledger = tmp_path / "drills.jsonl"

    with pytest.raises(DrillRecordError, match="secretos"):
        append_record(ledger, record)
    assert not ledger.exists()


def test_rejects_malformed_evidence_uri():
    record = valid_record()
    record["deployment"]["evidence_ref"] = "https://[invalid]/run"

    with pytest.raises(DrillRecordError, match="URI de evidencia válida"):
        validate_record(record)


def test_appends_in_order_without_modifying_prior_records(tmp_path: Path):
    ledger = tmp_path / "drills.jsonl"
    first = valid_record()
    second = valid_record()
    second["executed_at"] = "2026-01-16T12:30:45Z"
    second["deployment"]["status"] = "failed"

    append_record(ledger, first)
    original_line = ledger.read_text(encoding="utf-8")
    append_record(ledger, second)

    lines = ledger.read_text(encoding="utf-8").splitlines()
    records = read_records(ledger)
    assert len(lines) == 2
    assert lines[0] == original_line.rstrip("\n")
    assert [record["executed_at"] for record in records] == [
        "2026-01-15T12:30:45Z",
        "2026-01-16T12:30:45Z",
    ]
    assert records[1]["deployment"]["status"] == "failed"


def test_does_not_append_after_detecting_corrupt_existing_record(tmp_path: Path):
    ledger = tmp_path / "drills.jsonl"
    ledger.write_text("{invalid json}\n", encoding="utf-8")
    original = ledger.read_bytes()

    with pytest.raises(DrillRecordError, match="línea 1"):
        append_record(ledger, valid_record())

    assert ledger.read_bytes() == original


def test_appends_after_valid_record_without_final_newline(tmp_path: Path):
    ledger = tmp_path / "drills.jsonl"
    first = valid_record()
    ledger.write_text(json.dumps(first), encoding="utf-8")
    second = valid_record()
    second["executed_at"] = "2026-01-16T12:30:45Z"

    append_record(ledger, second)

    assert len(ledger.read_text(encoding="utf-8").splitlines()) == 2
    assert [record["executed_at"] for record in read_records(ledger)] == [
        "2026-01-15T12:30:45Z",
        "2026-01-16T12:30:45Z",
    ]


def test_prepare_record_resolves_utc_time_and_git_revision(tmp_path: Path):
    subprocess.run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "--allow-empty",
            "-m",
            "synthetic test commit",
        ],
        check=True,
        capture_output=True,
    )
    draft = valid_record()
    del draft["executed_at"]
    draft["system_revision"] = {"environment": "test"}
    before = datetime.now(UTC)

    prepared = prepare_record(
        draft,
        repository_root=tmp_path,
    )
    after = datetime.now(UTC)

    executed_at = datetime.fromisoformat(prepared["executed_at"])
    revision = subprocess.run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    assert before <= executed_at <= after
    assert executed_at.utcoffset() == UTC.utcoffset(executed_at)
    assert prepared["system_revision"]["revision"] == revision


def test_cli_records_a_draft_and_lists_records(tmp_path: Path, capsys):
    source = tmp_path / "draft.json"
    ledger = tmp_path / "drills.jsonl"
    draft = valid_record()
    del draft["executed_at"]
    draft["system_revision"] = {"environment": "test"}
    source.write_text(json.dumps(draft), encoding="utf-8")

    assert (
        main(
            [
                "record",
                "--input",
                str(source),
                "--ledger",
                str(ledger),
                "--environment",
                "test",
                "--system-revision",
                "abcdef0123456789abcdef0123456789abcdef01",
            ]
        )
        == 0
    )
    recorded = json.loads(capsys.readouterr().out)
    assert recorded["system_revision"]["revision"] == (
        "abcdef0123456789abcdef0123456789abcdef01"
    )

    assert main(["list", "--ledger", str(ledger)]) == 0
    assert json.loads(capsys.readouterr().out) == [recorded]
