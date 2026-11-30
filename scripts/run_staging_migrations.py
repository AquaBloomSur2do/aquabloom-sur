"""Ejecutor reproducible de migraciones de staging sobre base aislada (S3-49).

Descubre las migraciones SQL del piloto en orden determinista, verifica
integridad SHA-256, ejecuta contra una base PostgreSQL/PostGIS aislada
(efímera vía Docker o destino explícito vía `psql`) y registra la revisión
Git y el orden de ejecución tanto en la tabla `public.staging_migration_history`
como en un reporte estructurado (`text`, `json` o `markdown`).

Uso por CLI:
    python scripts/run_staging_migrations.py --mode plan --format markdown
    python scripts/run_staging_migrations.py --mode docker-ephemeral \
        --verify-idempotency --run-sql-tests --format json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol

MIGRATION_FILENAME_RE = re.compile(r"^(\d+)_([A-Za-z0-9_.-]+)\.sql$")
DEFAULT_MIGRATIONS_DIR = Path("database/migrations")
DEFAULT_BOOTSTRAP_PATH = Path("database/staging/bootstrap_isolated_supabase.sql")
DEFAULT_SQL_TESTS_DIR = Path("database/tests")
DEFAULT_DOCKER_IMAGE = "postgis/postgis:16-3.4-alpine"

HISTORY_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS public.staging_migration_history (
    execution_order INTEGER NOT NULL,
    filename TEXT PRIMARY KEY,
    sha256 CHAR(64) NOT NULL,
    git_revision TEXT NOT NULL,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
""".strip()


@dataclass(frozen=True, slots=True)
class MigrationFile:
    """Metadatos inmutables de un archivo de migración descubierto."""

    order_index: int
    prefix: int
    filename: str
    relative_path: str
    sha256: str


@dataclass(frozen=True, slots=True)
class MigrationExecutionRecord:
    """Resultado individual de ejecución para una migración."""

    order_index: int
    prefix: int
    filename: str
    sha256: str
    status: Literal["planned", "applied", "skipped"]
    duration_ms: float
    executed_at: str


@dataclass(frozen=True, slots=True)
class SqlTestResult:
    """Resultado de ejecución de una prueba SQL posterior a las migraciones."""

    filename: str
    status: Literal["passed", "failed"]
    duration_ms: float
    detail: str = ""


@dataclass(frozen=True, slots=True)
class MigrationRunReport:
    """Reporte auditable de revisión, orden y estado de migraciones."""

    git_revision: str
    mode: Literal["plan", "docker-ephemeral", "database-url"]
    database_target: str
    bootstrap_applied: bool
    bootstrap_sha256: str | None
    executed_at: str
    total_migrations: int
    applied_count: int
    skipped_count: int
    idempotency_verified: bool
    duplicate_prefixes: dict[str, list[str]]
    records: list[MigrationExecutionRecord]
    sql_test_results: list[SqlTestResult]


class SqlExecutor(Protocol):
    """Abstracción de ejecución SQL para desacoplar CLI y pruebas."""

    def execute_sql(self, sql: str, *, label: str) -> str:
        """Ejecuta una sentencia o bloque SQL y devuelve stdout."""

    def fetch_applied_migrations(self) -> dict[str, str]:
        """Devuelve `{filename: sha256}` registrados en el historial."""

    def record_applied_migration(
        self,
        migration: MigrationFile,
        *,
        git_revision: str,
    ) -> None:
        """Registra una migración aplicada en el historial de staging."""


def compute_sha256(path: Path) -> str:
    """Calcula el digest SHA-256 hexadecimal de un archivo."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def resolve_git_revision(repo_root: Path | None = None) -> str:
    """Obtiene el hash corto del commit actual o `'unknown'` si no hay Git."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    revision = result.stdout.strip()
    return revision or "unknown"


def discover_migrations(
    migrations_dir: Path,
    *,
    repo_root: Path | None = None,
) -> list[MigrationFile]:
    """Descubre y ordena determinísticamente las migraciones SQL."""
    if not migrations_dir.exists() or not migrations_dir.is_dir():
        raise FileNotFoundError(
            f"Directorio de migraciones no encontrado: '{migrations_dir}'."
        )

    parsed: list[tuple[int, str, Path]] = []
    for entry in migrations_dir.iterdir():
        if not entry.is_file() or entry.suffix.lower() != ".sql":
            continue
        match = MIGRATION_FILENAME_RE.match(entry.name)
        if match is None:
            raise ValueError(
                f"Nombre de migración inválido '{entry.name}': "
                "se esperaba el formato '<NNN>_<descripcion>.sql'."
            )
        parsed.append((int(match.group(1)), entry.name, entry))

    if not parsed:
        raise ValueError(
            f"No se encontraron archivos .sql en '{migrations_dir}'."
        )

    parsed.sort(key=lambda item: (item[0], item[1]))
    base = repo_root.resolve() if repo_root is not None else Path.cwd().resolve()

    migrations: list[MigrationFile] = []
    for index, (prefix, filename, file_path) in enumerate(parsed, start=1):
        resolved = file_path.resolve()
        try:
            rel = resolved.relative_to(base).as_posix()
        except ValueError:
            rel = file_path.as_posix()
        migrations.append(
            MigrationFile(
                order_index=index,
                prefix=prefix,
                filename=filename,
                relative_path=rel,
                sha256=compute_sha256(file_path),
            )
        )
    return migrations


def find_duplicate_prefixes(
    migrations: list[MigrationFile],
) -> dict[str, list[str]]:
    """Agrupa los prefijos numéricos compartidos por más de una migración."""
    grouped: dict[str, list[str]] = {}
    for item in migrations:
        key = f"{item.prefix:03d}"
        grouped.setdefault(key, []).append(item.filename)
    return {
        prefix: names for prefix, names in grouped.items() if len(names) > 1
    }


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


class PsqlCommandExecutor:
    """Ejecuta SQL mediante un comando base (`psql` o `docker exec ... psql`)."""

    def __init__(self, base_command: list[str]) -> None:
        self._base_command = list(base_command)

    def execute_sql(self, sql: str, *, label: str) -> str:
        command = [
            *self._base_command,
            "-X",
            "-v",
            "ON_ERROR_STOP=1",
            "-q",
            "-t",
            "-A",
        ]
        result = subprocess.run(
            command,
            input=sql,
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        if result.returncode != 0:
            detail = (result.stderr or result.stdout).strip()
            raise RuntimeError(
                f"Fallo SQL en '{label}' (exit {result.returncode}): {detail}"
            )
        return result.stdout

    def fetch_applied_migrations(self) -> dict[str, str]:
        self.execute_sql(HISTORY_TABLE_SQL, label="staging_migration_history")
        output = self.execute_sql(
            "SELECT filename || '|' || sha256 "
            "FROM public.staging_migration_history "
            "ORDER BY execution_order ASC, filename ASC;",
            label="fetch_applied_migrations",
        )
        applied: dict[str, str] = {}
        for line in output.splitlines():
            stripped = line.strip()
            if not stripped or "|" not in stripped:
                continue
            filename, checksum = stripped.split("|", 1)
            applied[filename] = checksum
        return applied

    def record_applied_migration(
        self,
        migration: MigrationFile,
        *,
        git_revision: str,
    ) -> None:
        insert_sql = (
            "INSERT INTO public.staging_migration_history "
            "(execution_order, filename, sha256, git_revision) VALUES ("
            f"{migration.order_index}, "
            f"{_sql_literal(migration.filename)}, "
            f"{_sql_literal(migration.sha256)}, "
            f"{_sql_literal(git_revision)});"
        )
        self.execute_sql(
            insert_sql,
            label=f"record:{migration.filename}",
        )


def execute_migrations(
    migrations: list[MigrationFile],
    *,
    migrations_dir: Path,
    executor: SqlExecutor,
    git_revision: str,
    mode: Literal["docker-ephemeral", "database-url"],
    database_target: str,
    bootstrap_path: Path | None = None,
    sql_tests_dir: Path | None = None,
    verify_idempotency: bool = False,
) -> MigrationRunReport:
    """Aplica las migraciones en orden y devuelve el reporte auditable."""
    bootstrap_applied = False
    bootstrap_sha256: str | None = None
    if bootstrap_path is not None:
        if not bootstrap_path.is_file():
            raise FileNotFoundError(
                f"Archivo de bootstrap no encontrado: '{bootstrap_path}'."
            )
        bootstrap_sha256 = compute_sha256(bootstrap_path)
        executor.execute_sql(
            bootstrap_path.read_text(encoding="utf-8"),
            label=bootstrap_path.name,
        )
        bootstrap_applied = True

    applied_map = executor.fetch_applied_migrations()
    records: list[MigrationExecutionRecord] = []
    applied_count = 0
    skipped_count = 0

    for migration in migrations:
        started = time.perf_counter()
        timestamp = datetime.now(UTC).isoformat()
        existing_sha = applied_map.get(migration.filename)
        if existing_sha is not None:
            if existing_sha != migration.sha256:
                raise RuntimeError(
                    f"Deriva detectada en '{migration.filename}': "
                    f"historial={existing_sha}, archivo={migration.sha256}."
                )
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            records.append(
                MigrationExecutionRecord(
                    order_index=migration.order_index,
                    prefix=migration.prefix,
                    filename=migration.filename,
                    sha256=migration.sha256,
                    status="skipped",
                    duration_ms=elapsed_ms,
                    executed_at=timestamp,
                )
            )
            skipped_count += 1
            continue

        sql_path = migrations_dir / migration.filename
        executor.execute_sql(
            sql_path.read_text(encoding="utf-8"),
            label=migration.filename,
        )
        executor.record_applied_migration(
            migration,
            git_revision=git_revision,
        )
        elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
        records.append(
            MigrationExecutionRecord(
                order_index=migration.order_index,
                prefix=migration.prefix,
                filename=migration.filename,
                sha256=migration.sha256,
                status="applied",
                duration_ms=elapsed_ms,
                executed_at=timestamp,
            )
        )
        applied_count += 1

    idempotency_verified = False
    if verify_idempotency:
        refreshed_map = executor.fetch_applied_migrations()
        for migration in migrations:
            recorded_sha = refreshed_map.get(migration.filename)
            if recorded_sha != migration.sha256:
                raise RuntimeError(
                    "Verificación de idempotencia fallida para "
                    f"'{migration.filename}'."
                )
        idempotency_verified = True

    sql_test_results: list[SqlTestResult] = []
    if sql_tests_dir is not None and sql_tests_dir.is_dir():
        for test_file in sorted(sql_tests_dir.glob("*.sql")):
            started = time.perf_counter()
            try:
                executor.execute_sql(
                    test_file.read_text(encoding="utf-8"),
                    label=f"test:{test_file.name}",
                )
            except RuntimeError as exc:
                elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
                sql_test_results.append(
                    SqlTestResult(
                        filename=test_file.name,
                        status="failed",
                        duration_ms=elapsed_ms,
                        detail=str(exc),
                    )
                )
                raise
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            sql_test_results.append(
                SqlTestResult(
                    filename=test_file.name,
                    status="passed",
                    duration_ms=elapsed_ms,
                )
            )

    return MigrationRunReport(
        git_revision=git_revision,
        mode=mode,
        database_target=database_target,
        bootstrap_applied=bootstrap_applied,
        bootstrap_sha256=bootstrap_sha256,
        executed_at=datetime.now(UTC).isoformat(),
        total_migrations=len(migrations),
        applied_count=applied_count,
        skipped_count=skipped_count,
        idempotency_verified=idempotency_verified,
        duplicate_prefixes=find_duplicate_prefixes(migrations),
        records=records,
        sql_test_results=sql_test_results,
    )


def build_plan_report(
    migrations: list[MigrationFile],
    *,
    git_revision: str,
    bootstrap_path: Path | None = None,
) -> MigrationRunReport:
    """Construye un reporte determinista en modo `plan` sin tocar la BD."""
    now = datetime.now(UTC).isoformat()
    bootstrap_sha = (
        compute_sha256(bootstrap_path)
        if bootstrap_path is not None and bootstrap_path.is_file()
        else None
    )
    records = [
        MigrationExecutionRecord(
            order_index=item.order_index,
            prefix=item.prefix,
            filename=item.filename,
            sha256=item.sha256,
            status="planned",
            duration_ms=0.0,
            executed_at=now,
        )
        for item in migrations
    ]
    return MigrationRunReport(
        git_revision=git_revision,
        mode="plan",
        database_target="dry-run",
        bootstrap_applied=False,
        bootstrap_sha256=bootstrap_sha,
        executed_at=now,
        total_migrations=len(migrations),
        applied_count=0,
        skipped_count=0,
        idempotency_verified=False,
        duplicate_prefixes=find_duplicate_prefixes(migrations),
        records=records,
        sql_test_results=[],
    )


def _wait_for_docker_postgres(
    container_name: str,
    *,
    db_user: str,
    db_password: str,
    db_name: str,
    timeout_seconds: float = 90.0,
) -> None:
    """Espera al servidor PostgreSQL final escuchando en TCP 127.0.0.1."""
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        probe = subprocess.run(
            [
                "docker",
                "exec",
                "-e",
                f"PGPASSWORD={db_password}",
                container_name,
                "psql",
                "-h",
                "127.0.0.1",
                "-p",
                "5432",
                "-U",
                db_user,
                "-d",
                db_name,
                "-t",
                "-A",
                "-c",
                "SELECT 1;",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if probe.returncode == 0 and probe.stdout.strip() == "1":
            return
        time.sleep(0.5)
    raise RuntimeError(
        f"PostgreSQL en contenedor '{container_name}' no estuvo listo "
        f"en {timeout_seconds:.0f}s."
    )


def run_against_ephemeral_docker(
     migrations: list[MigrationFile],
    *,
    migrations_dir: Path,
    git_revision: str,
    docker_image: str,
    bootstrap_path: Path | None,
    sql_tests_dir: Path | None,
    verify_idempotency: bool,
) -> MigrationRunReport:
    """Levanta un contenedor PostGIS aislado, migra, valida y lo destruye."""
    container_name = f"aquabloom-s3-49-{uuid.uuid4().hex[:8]}"
    db_user = "postgres"
    db_name = "aquabloom_staging_isolated"
    db_password = f"ephemeral-{uuid.uuid4().hex}"

    start_cmd = [
        "docker",
        "run",
        "-d",
        "--rm",
        "--name",
        container_name,
        "-e",
        f"POSTGRES_USER={db_user}",
        "-e",
        f"POSTGRES_PASSWORD={db_password}",
        "-e",
        f"POSTGRES_DB={db_name}",
        docker_image,
    ]
    started = subprocess.run(
        start_cmd,
        capture_output=True,
        text=True,
        check=False,
    )
    if started.returncode != 0:
        detail = (started.stderr or started.stdout).strip()
        raise RuntimeError(
            f"No se pudo iniciar el contenedor aislado '{docker_image}': "
            f"{detail}"
        )

    try:
        _wait_for_docker_postgres(
            container_name,
            db_user=db_user,
            db_password=db_password,
            db_name=db_name,
        )
        executor = PsqlCommandExecutor(
            [
                "docker",
                "exec",
                "-i",
                "-e",
                f"PGPASSWORD={db_password}",
                container_name,
                "psql",
                "-h",
                "127.0.0.1",
                "-p",
                "5432",
                "-U",
                db_user,
                "-d",
                db_name,
            ]
        )
        return execute_migrations(
            migrations,
            migrations_dir=migrations_dir,
            executor=executor,
            git_revision=git_revision,
            mode="docker-ephemeral",
            database_target=f"docker://{docker_image}/{db_name}",
            bootstrap_path=bootstrap_path,
            sql_tests_dir=sql_tests_dir,
            verify_idempotency=verify_idempotency,
        )
    finally:
        subprocess.run(
            ["docker", "rm", "-f", container_name],
            capture_output=True,
            text=True,
            check=False,
        )
    if started.returncode != 0:
        detail = (started.stderr or started.stdout).strip()
        raise RuntimeError(
            f"No se pudo iniciar el contenedor aislado '{docker_image}': "
            f"{detail}"
        )

    try:
        _wait_for_docker_postgres(
            container_name,
            db_user=db_user,
            db_name=db_name,
        )
        executor = PsqlCommandExecutor(
            [
                "docker",
                "exec",
                "-i",
                container_name,
                "psql",
                "-U",
                db_user,
                "-d",
                db_name,
            ]
        )
        return execute_migrations(
            migrations,
            migrations_dir=migrations_dir,
            executor=executor,
            git_revision=git_revision,
            mode="docker-ephemeral",
            database_target=f"docker://{docker_image}/{db_name}",
            bootstrap_path=bootstrap_path,
            sql_tests_dir=sql_tests_dir,
            verify_idempotency=verify_idempotency,
        )
    finally:
        subprocess.run(
            ["docker", "rm", "-f", container_name],
            capture_output=True,
            text=True,
            check=False,
        )


def format_report_text(report: MigrationRunReport) -> str:
    """Formatea el reporte para consola."""
    lines = [
        f"Revision Git: {report.git_revision}",
        f"Modo: {report.mode} | Destino: {report.database_target}",
        (
            f"Migraciones: total={report.total_migrations}, "
            f"aplicadas={report.applied_count}, "
            f"omitidas={report.skipped_count}"
        ),
        f"Bootstrap aplicado: {report.bootstrap_applied}",
        f"Idempotencia verificada: {report.idempotency_verified}",
    ]
    if report.duplicate_prefixes:
        lines.append("Prefijos compartidos (desempate alfabético):")
        for prefix, names in sorted(report.duplicate_prefixes.items()):
            lines.append(f"  - {prefix}: {', '.join(names)}")
    lines.append("Orden de ejecución:")
    for rec in report.records:
        lines.append(
            f"  {rec.order_index:02d}. [{rec.status}] {rec.filename} "
            f"(sha256={rec.sha256[:12]}, {rec.duration_ms:.1f}ms)"
        )
    if report.sql_test_results:
        lines.append("Pruebas SQL verificadas:")
        for test in report.sql_test_results:
            lines.append(
                f"  - [{test.status}] {test.filename} ({test.duration_ms:.1f}ms)"
            )
    return "\n".join(lines)


def format_report_markdown(report: MigrationRunReport) -> str:
    """Formatea la tabla auditable de revisión y orden de ejecución."""
    lines = [
        f"- **Revisión Git:** `{report.git_revision}`",
        f"- **Modo de ejecución:** `{report.mode}`",
        f"- **Base aislada:** `{report.database_target}`",
        f"- **Fecha (UTC):** `{report.executed_at}`",
        (
            f"- **Resultado:** `{report.total_migrations}` migraciones "
            f"(`{report.applied_count}` aplicadas, "
            f"`{report.skipped_count}` omitidas)"
        ),
        f"- **Idempotencia verificada:** `{report.idempotency_verified}`",
        "",
        "| Orden | Prefijo | Archivo | SHA-256 (12) | Estado | Duración (ms) |",
        "| :---: | :---: | :--- | :---: | :---: | :---: |",
    ]
    for rec in report.records:
        lines.append(
            f"| {rec.order_index:02d} | `{rec.prefix:03d}` | "
            f"`{rec.filename}` | `{rec.sha256[:12]}` | "
            f"`{rec.status}` | {rec.duration_ms:.1f} |"
        )
    if report.sql_test_results:
        lines.extend(
            [
                "",
                "| Prueba SQL | Estado | Duración (ms) |",
                "| :--- | :---: | :---: |",
            ]
        )
        for test in report.sql_test_results:
            lines.append(
                f"| `{test.filename}` | `{test.status}` | "
                f"{test.duration_ms:.1f} |"
            )
    return "\n".join(lines)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Aplica y registra migraciones de staging de forma reproducible "
            "sobre una base de datos aislada (S3-49)."
        )
    )
    parser.add_argument(
        "--mode",
        choices=("plan", "docker-ephemeral", "database-url"),
        default="plan",
        help="Modo de ejecución (por defecto: plan).",
    )
    parser.add_argument(
        "--migrations-dir",
        type=Path,
        default=DEFAULT_MIGRATIONS_DIR,
        help="Directorio con los archivos .sql numerados.",
    )
    parser.add_argument(
        "--bootstrap-file",
        type=Path,
        default=DEFAULT_BOOTSTRAP_PATH,
        help="Script de bootstrap Supabase para bases aisladas.",
    )
    parser.add_argument(
        "--no-bootstrap",
        action="store_true",
        help="Omite el bootstrap de compatibilidad Supabase.",
    )
    parser.add_argument(
        "--database-url",
        default="",
        help="Cadena PostgreSQL para `--mode database-url` (no se imprime).",
    )
    parser.add_argument(
        "--docker-image",
        default=DEFAULT_DOCKER_IMAGE,
        help="Imagen Docker PostgreSQL/PostGIS para `--mode docker-ephemeral`.",
    )
    parser.add_argument(
        "--sql-tests-dir",
        type=Path,
        default=DEFAULT_SQL_TESTS_DIR,
        help="Directorio de pruebas SQL a ejecutar con `--run-sql-tests`.",
    )
    parser.add_argument(
        "--run-sql-tests",
        action="store_true",
        help="Ejecuta las pruebas SQL tras completar las migraciones.",
    )
    parser.add_argument(
        "--verify-idempotency",
        action="store_true",
        help="Comprueba que el historial registra exactamente todas las migraciones.",
    )
    parser.add_argument(
        "--git-revision",
        default=None,
        help="Sobrescribe el hash de revisión Git a registrar.",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json", "markdown"),
        default="text",
        help="Formato de salida en stdout.",
    )
    parser.add_argument(
        "--output-file",
        type=Path,
        default=None,
        help="Ruta opcional para guardar el reporte generado.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    try:
        migrations = discover_migrations(args.migrations_dir)
        git_revision = args.git_revision or resolve_git_revision()
        bootstrap_path = None if args.no_bootstrap else args.bootstrap_file
        sql_tests_dir = args.sql_tests_dir if args.run_sql_tests else None

        if args.mode == "plan":
            report = build_plan_report(
                migrations,
                git_revision=git_revision,
                bootstrap_path=bootstrap_path,
            )
        elif args.mode == "docker-ephemeral":
            report = run_against_ephemeral_docker(
                migrations,
                migrations_dir=args.migrations_dir,
                git_revision=git_revision,
                docker_image=args.docker_image,
                bootstrap_path=bootstrap_path,
                sql_tests_dir=sql_tests_dir,
                verify_idempotency=args.verify_idempotency,
            )
        else:
            if not args.database_url.strip():
                raise ValueError(
                    "Se requiere `--database-url` en `--mode database-url`."
                )
            executor = PsqlCommandExecutor(["psql", args.database_url.strip()])
            report = execute_migrations(
                migrations,
                migrations_dir=args.migrations_dir,
                executor=executor,
                git_revision=git_revision,
                mode="database-url",
                database_target="database-url://[REDACTED]",
                bootstrap_path=bootstrap_path,
                sql_tests_dir=sql_tests_dir,
                verify_idempotency=args.verify_idempotency,
            )
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        rendered = json.dumps(asdict(report), ensure_ascii=False, indent=2)
    elif args.format == "markdown":
        rendered = format_report_markdown(report)
    else:
        rendered = format_report_text(report)

    if args.output_file is not None:
        args.output_file.parent.mkdir(parents=True, exist_ok=True)
        args.output_file.write_text(rendered + "\n", encoding="utf-8")

    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
