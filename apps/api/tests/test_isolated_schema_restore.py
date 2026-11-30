"""Pruebas de restauración aislada de esquema y cotejo de referencias (S3-75)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from scripts import verify_isolated_schema_restore as restore_mod
from scripts.verify_isolated_schema_restore import (
    _verify_restored_state,
    format_restore_markdown,
    run_isolated_restore_verification,
)


def test_run_isolated_restore_verifies_catalog_resource_and_references(
    tmp_path: Path,
):
    migrations_dir = Path("database/migrations")
    dump_path = tmp_path / "isolated-backup.sql"

    report = run_isolated_restore_verification(
        migrations_dir=migrations_dir,
        dump_file=dump_path,
    )

    assert report.passed is True
    assert report.ticket == "S3-75"
    assert report.catalog_record["name"] == "Lago Panguipulli"
    assert report.resource_record["lake_id"] == report.catalog_record["id"]
    assert len(report.resource_record["references"]) == 2
    assert dump_path.is_file()
    assert all(check.passed for check in report.reference_checks)

    md = format_restore_markdown(report)
    assert "Lago Panguipulli" in md
    assert report.resource_record["id"] in md


def test_verify_restored_state_detects_broken_reference():
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            "CREATE TABLE lakes (id TEXT PRIMARY KEY, name TEXT, "
            "region TEXT, status TEXT)"
        )
        conn.execute(
            "CREATE TABLE stations (id TEXT PRIMARY KEY, lake_id TEXT, "
            "name TEXT, status TEXT)"
        )
        conn.execute(
            "CREATE TABLE library_resources (id TEXT PRIMARY KEY, lake_id TEXT, "
            "station_id TEXT, title TEXT, resource_type TEXT, "
            "visibility TEXT, content_sha256 TEXT)"
        )
        conn.execute(
            "CREATE TABLE library_resource_references (id TEXT PRIMARY KEY, "
            "resource_id TEXT, lake_id TEXT, station_id TEXT, "
            "reference_type TEXT, reference_value TEXT)"
        )
        conn.execute(
            "INSERT INTO lakes VALUES "
            "('lake-1', 'Lago Panguipulli', 'Los Ríos', 'active')"
        )
        conn.execute(
            "INSERT INTO stations VALUES "
            "('st-1', 'lake-1', 'Estación 1', 'active')"
        )
        conn.execute(
            "INSERT INTO library_resources VALUES "
            "('res-1', 'lake-huerfano', 'st-1', 'Informe', "
            "'report', 'public', 'abc')"
        )
        conn.execute(
            "INSERT INTO library_resource_references VALUES "
            "('ref-1', 'res-1', 'lake-1', 'st-1', "
            "'lake_catalog', 'lake-1')"
        )

        checks = _verify_restored_state(
            conn,
            {
                "id": "lake-1",
                "name": "Lago Panguipulli",
                "region": "Los Ríos",
                "status": "active",
            },
            {
                "id": "res-1",
                "lake_id": "lake-1",
                "station_id": "st-1",
                "title": "Informe",
                "resource_type": "report",
                "visibility": "public",
                "content_sha256": "abc",
                "references": [
                    {
                        "id": "ref-1",
                        "reference_type": "lake_catalog",
                        "reference_value": "lake-1",
                    }
                ],
            },
        )
        ref_check = next(
            c
            for c in checks
            if c.check_name == "Referencia recurso -> catálogo de lago"
        )
        assert ref_check.passed is False
    finally:
        conn.close()


def test_cli_outputs_json_and_exits_zero(capsys: pytest.CaptureFixture[str]):
    exit_code = restore_mod.main(
        ["--migrations-dir", "database/migrations", "--format", "json"]
    )
    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert payload["catalog_record"]["name"] == "Lago Panguipulli"
