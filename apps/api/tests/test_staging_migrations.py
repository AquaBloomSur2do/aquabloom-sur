"""Pruebas unitarias y de CLI de migración reproducible de staging (S3-49)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.run_staging_migrations import (
    DEFAULT_BOOTSTRAP_PATH,
    DEFAULT_MIGRATIONS_DIR,
    MigrationFile,
    discover_migrations,
    execute_migrations,
    find_duplicate_prefixes,
)
from scripts.run_staging_migrations import (
    main as cli_main,
)


class FakeSqlExecutor:
    """Doble en memoria de SqlExecutor para validar orden, historial y deriva."""

    def __init__(self, *, fail_on_label: str | None = None) -> None:
        self.fail_on_label = fail_on_label
        self.executed_labels: list[str] = []
        self.history: dict[str, tuple[int, str, str]] = {}

    def execute_sql(self, sql: str, *, label: str) -> str:
        if self.fail_on_label == label:
            raise RuntimeError(f"Error simulado en {label}")
        self.executed_labels.append(label)
        return ""

    def fetch_applied_migrations(self) -> dict[str, str]:
        return {
            filename: sha256
            for filename, (_order, sha256, _rev) in self.history.items()
        }

    def record_applied_migration(
        self,
        migration: MigrationFile,
        *,
        git_revision: str,
    ) -> None:
        self.history[migration.filename] = (
            migration.order_index,
            migration.sha256,
            git_revision,
        )


def test_discover_migrations_orders_numerically_and_breaks_ties_by_name(
    tmp_path: Path,
):
    (tmp_path / "013_z_second.sql").write_text("SELECT 2;", encoding="utf-8")
    (tmp_path / "002_first.sql").write_text("SELECT 1;", encoding="utf-8")
    (tmp_path / "013_a_first.sql").write_text("SELECT 3;", encoding="utf-8")
    (tmp_path / ".gitkeep").write_text("", encoding="utf-8")

    discovered = discover_migrations(tmp_path, repo_root=tmp_path)

    assert [item.filename for item in discovered] == [
        "002_first.sql",
        "013_a_first.sql",
        "013_z_second.sql",
    ]
    assert [item.order_index for item in discovered] == [1, 2, 3]
    assert all(len(item.sha256) == 64 for item in discovered)
    assert find_duplicate_prefixes(discovered) == {
        "013": ["013_a_first.sql", "013_z_second.sql"]
    }


def test_discover_migrations_rejects_invalid_sql_filenames(tmp_path: Path):
    (tmp_path / "bad_name.sql").write_text("SELECT 1;", encoding="utf-8")

    with pytest.raises(ValueError, match="Nombre de migración inválido"):
        discover_migrations(tmp_path)


def test_execute_migrations_records_revision_order_and_is_idempotent(
    tmp_path: Path,
):
    migrations_dir = tmp_path / "migrations"
    migrations_dir.mkdir()
    (migrations_dir / "000_init.sql").write_text("SELECT 0;", encoding="utf-8")
    (migrations_dir / "001_users.sql").write_text("SELECT 1;", encoding="utf-8")

    bootstrap_file = tmp_path / "bootstrap.sql"
    bootstrap_file.write_text("-- bootstrap", encoding="utf-8")

    sql_tests_dir = tmp_path / "tests"
    sql_tests_dir.mkdir()
    (sql_tests_dir / "001_check.sql").write_text("SELECT 1;", encoding="utf-8")

    migrations = discover_migrations(migrations_dir, repo_root=tmp_path)
    executor = FakeSqlExecutor()

    first_run = execute_migrations(
        migrations,
        migrations_dir=migrations_dir,
        executor=executor,
        git_revision="abc1234",
        mode="docker-ephemeral",
        database_target="docker://isolated/test",
        bootstrap_path=bootstrap_file,
        sql_tests_dir=sql_tests_dir,
        verify_idempotency=True,
    )

    assert first_run.git_revision == "abc1234"
    assert first_run.bootstrap_applied is True
    assert first_run.applied_count == 2
    assert first_run.skipped_count == 0
    assert first_run.idempotency_verified is True
    assert [r.filename for r in first_run.records] == [
        "000_init.sql",
        "001_users.sql",
    ]
    assert executor.executed_labels == [
        "bootstrap.sql",
        "000_init.sql",
        "001_users.sql",
        "test:001_check.sql",
    ]
    assert executor.history["000_init.sql"][0] == 1
    assert executor.history["000_init.sql"][2] == "abc1234"
    assert first_run.sql_test_results[0].status == "passed"

    second_run = execute_migrations(
        migrations,
        migrations_dir=migrations_dir,
        executor=executor,
        git_revision="abc1234",
        mode="docker-ephemeral",
        database_target="docker://isolated/test",
        verify_idempotency=True,
    )

    assert second_run.applied_count == 0
    assert second_run.skipped_count == 2
    assert all(rec.status == "skipped" for rec in second_run.records)


def test_execute_migrations_detects_checksum_drift_on_applied_migration(
    tmp_path: Path,
):
    migrations_dir = tmp_path / "migrations"
    migrations_dir.mkdir()
    sql_file = migrations_dir / "000_init.sql"
    sql_file.write_text("SELECT 0;", encoding="utf-8")

    executor = FakeSqlExecutor()
    initial = discover_migrations(migrations_dir, repo_root=tmp_path)
    execute_migrations(
        initial,
        migrations_dir=migrations_dir,
        executor=executor,
        git_revision="rev1",
        mode="docker-ephemeral",
        database_target="docker://isolated/test",
    )

    sql_file.write_text("SELECT 999;", encoding="utf-8")
    modified = discover_migrations(migrations_dir, repo_root=tmp_path)

    with pytest.raises(RuntimeError, match="Deriva detectada"):
        execute_migrations(
            modified,
            migrations_dir=migrations_dir,
            executor=executor,
            git_revision="rev2",
            mode="docker-ephemeral",
            database_target="docker://isolated/test",
        )


def test_repository_migrations_plan_via_cli_outputs_valid_json(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    output_file = tmp_path / "plan.json"
    exit_code = cli_main(
        [
            "--mode",
            "plan",
            "--migrations-dir",
            str(DEFAULT_MIGRATIONS_DIR),
            "--bootstrap-file",
            str(DEFAULT_BOOTSTRAP_PATH),
            "--git-revision",
            "test-rev",
            "--format",
            "json",
            "--output-file",
            str(output_file),
        ]
    )

    assert exit_code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["git_revision"] == "test-rev"
    assert payload["mode"] == "plan"
    assert payload["total_migrations"] >= 38
    assert payload["bootstrap_sha256"] is not None
    assert output_file.is_file()


def test_cli_returns_exit_code_2_when_database_url_missing(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
):
    (tmp_path / "000_init.sql").write_text("SELECT 1;", encoding="utf-8")

    exit_code = cli_main(
        [
            "--mode",
            "database-url",
            "--migrations-dir",
            str(tmp_path),
            "--no-bootstrap",
        ]
    )

    assert exit_code == 2
    assert "ERROR:" in capsys.readouterr().err
