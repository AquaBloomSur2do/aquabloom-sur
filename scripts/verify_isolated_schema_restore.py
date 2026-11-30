"""Restauración aislada de esquema y cotejo de catálogo y referencias (S3-75)."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sqlite3
import sys
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

DEFAULT_TICKET = "S3-75"
DEFAULT_MIGRATIONS_DIR = Path("database/migrations")

_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_CREATE_TABLE_RE = re.compile(
    r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
    r"(?:([A-Za-z_][A-Za-z0-9_]*)\.)?([A-Za-z_][A-Za-z0-9_]*)\s*\((.*?)\);",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True, slots=True)
class ReferenceCheckResult:
    """Resultado de validar una referencia relacional o integridad."""

    check_name: str
    passed: bool
    expected: str
    actual: str
    detail: str


@dataclass(frozen=True, slots=True)
class SchemaRestoreReport:
    """Reporte auditable de restauración en entorno aislado (S3-75)."""

    ticket: str
    backend: str
    isolated_target: str
    restored_at: str
    passed: bool
    migrations_dir: str
    migrations_applied: int
    tables_restored: list[str]
    catalog_record: dict[str, Any]
    resource_record: dict[str, Any]
    reference_checks: list[ReferenceCheckResult]


def _validate_identifier(name: str, kind: str) -> str:
    if not _IDENTIFIER_RE.match(name):
        raise ValueError(f"Identificador SQL inválido para {kind}: {name!r}")
    return name


def _split_top_level_sql(body: str) -> list[str]:
    parts: list[str] = []
    current: list[str] = []
    depth = 0
    in_single_quote = False
    idx = 0
    while idx < len(body):
        ch = body[idx]
        if ch == "'":
            if in_single_quote and idx + 1 < len(body) and body[idx + 1] == "'":
                current.append("''")
                idx += 2
                continue
            in_single_quote = not in_single_quote
            current.append(ch)
        elif not in_single_quote:
            if ch == "(":
                depth += 1
                current.append(ch)
            elif ch == ")":
                depth = max(0, depth - 1)
                current.append(ch)
            elif ch == "," and depth == 0:
                parts.append("".join(current).strip())
                current = []
            else:
                current.append(ch)
        else:
            current.append(ch)
        idx += 1
    tail = "".join(current).strip()
    if tail:
        parts.append(tail)
    return parts


def _sql_type_to_sqlite(pg_type: str) -> str:
    upper = pg_type.strip().upper()
    if any(t in upper for t in ("INT", "SERIAL", "BIGINT", "SMALLINT")):
        return "INTEGER"
    if any(t in upper for t in ("NUMERIC", "DECIMAL", "REAL", "DOUBLE", "FLOAT")):
        return "REAL"
    if "BOOL" in upper:
        return "INTEGER"
    return "TEXT"


def _strip_sql_comments(sql_text: str) -> str:
    lines: list[str] = []
    for line in sql_text.splitlines():
        pos = line.find("--")
        lines.append(line[:pos] if pos >= 0 else line)
    return "\n".join(lines)


def _translate_migration_to_sqlite(sql_text: str) -> list[str]:
    """Traduce sentencias CREATE TABLE de migraciones a SQLite aislado."""
    clean = _strip_sql_comments(sql_text)
    statements: list[str] = []

    for match in _CREATE_TABLE_RE.finditer(clean):
        schema_name = match.group(1) or "public"
        table_name = match.group(2)
        if schema_name.lower() != "public":
            continue
        _validate_identifier(table_name, "tabla")
        raw_columns = _split_top_level_sql(match.group(3))
        col_defs: list[str] = []
        fk_clauses: list[str] = []
        seen_cols: set[str] = set()

        for clause in raw_columns:
            stripped = clause.strip()
            if not stripped:
                continue
            upper_head = stripped.upper()
            if upper_head.startswith(
                ("CONSTRAINT ", "CHECK ", "UNIQUE ", "PRIMARY KEY")
            ):
                if upper_head.startswith("CONSTRAINT "):
                    fk_match = re.search(
                        r"FOREIGN\s+KEY\s*\(([^)]+)\)\s+REFERENCES\s+"
                        r"(?:public\.)?([A-Za-z_][A-Za-z0-9_]*)\s*\(([^)]+)\)",
                        stripped,
                        re.IGNORECASE,
                    )
                    if fk_match:
                        cols = fk_match.group(1).strip()
                        ref_tbl = fk_match.group(2).strip()
                        ref_cols = fk_match.group(3).strip()
                        fk_clauses.append(
                            f"FOREIGN KEY ({cols}) REFERENCES {ref_tbl}({ref_cols})"
                        )
                continue

            parts = stripped.split()
            col_name = parts[0].strip('"')
            if not _IDENTIFIER_RE.match(col_name) or col_name.lower() in seen_cols:
                continue
            seen_cols.add(col_name.lower())

            rest = " ".join(parts[1:])
            col_type = _sql_type_to_sqlite(rest)
            constraints: list[str] = []
            if re.search(r"\bPRIMARY\s+KEY\b", rest, re.IGNORECASE):
                constraints.append("PRIMARY KEY")
            if re.search(r"\bNOT\s+NULL\b", rest, re.IGNORECASE):
                constraints.append("NOT NULL")
            if re.search(r"\bUNIQUE\b", rest, re.IGNORECASE) and (
                "PRIMARY KEY" not in constraints
            ):
                constraints.append("UNIQUE")

            fk_inline = re.search(
                r"\bREFERENCES\s+(?:public\.)?([A-Za-z_][A-Za-z0-9_]*)"
                r"\s*\(([^)]+)\)",
                rest,
                re.IGNORECASE,
            )
            if fk_inline:
                ref_tbl = fk_inline.group(1).strip()
                ref_cols = fk_inline.group(2).strip()
                fk_clauses.append(
                    f"FOREIGN KEY ({col_name}) REFERENCES {ref_tbl}({ref_cols})"
                )

            col_sql = f"{col_name} {col_type}"
            if constraints:
                col_sql += " " + " ".join(constraints)
            col_defs.append(col_sql)

        col_defs.extend(fk_clauses)
        if col_defs:
            joined_cols = ", ".join(col_defs)
            statements.append(
                f"CREATE TABLE IF NOT EXISTS {table_name} ({joined_cols})"
            )

    return statements


def _ensure_isolated_core_tables(conn: sqlite3.Connection) -> list[str]:
    """Crea tablas base aisladas para cotejar catálogo, recurso y referencias."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS lakes (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            region TEXT,
            status TEXT DEFAULT 'active'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS stations (
            id TEXT PRIMARY KEY,
            lake_id TEXT NOT NULL REFERENCES lakes(id),
            name TEXT NOT NULL,
            status TEXT DEFAULT 'active'
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS library_resources (
            id TEXT PRIMARY KEY,
            lake_id TEXT REFERENCES lakes(id),
            station_id TEXT REFERENCES stations(id),
            title TEXT NOT NULL,
            resource_type TEXT NOT NULL,
            visibility TEXT NOT NULL DEFAULT 'public',
            content_sha256 TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS library_resource_references (
            id TEXT PRIMARY KEY,
            resource_id TEXT NOT NULL REFERENCES library_resources(id),
            lake_id TEXT REFERENCES lakes(id),
            station_id TEXT REFERENCES stations(id),
            reference_type TEXT NOT NULL,
            reference_value TEXT NOT NULL
        )
        """
    )
    conn.commit()
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
    ).fetchall()
    return [str(r[0]) for r in rows]


def _seed_isolated_sample_data(
    conn: sqlite3.Connection,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Inserta registro de catálogo (Lago Panguipulli), recurso y referencias."""
    lake_id = "11111111-1111-4111-8111-111111111111"
    station_id = "22222222-2222-4222-8222-222222222222"
    resource_id = "33333333-3333-4333-8333-333333333333"
    ref_lake_id = "44444444-4444-4444-8444-444444444444"
    ref_station_id = "55555555-5555-4555-8555-555555555555"
    payload_sha256 = hashlib.sha256(
        b"lake=Lago Panguipulli,station=Muelle Panguipulli,indicator=chlorophyll_a"
    ).hexdigest()

    conn.execute(
        "INSERT OR REPLACE INTO lakes (id, name, region, status) VALUES (?, ?, ?, ?)",
        (lake_id, "Lago Panguipulli", "Los Ríos", "active"),
    )
    conn.execute(
        "INSERT OR REPLACE INTO stations (id, lake_id, name, status) "
        "VALUES (?, ?, ?, ?)",
        (station_id, lake_id, "Estación Panguipulli Centro", "active"),
    )
    conn.execute(
        "INSERT OR REPLACE INTO library_resources "
        "(id, lake_id, station_id, title, resource_type, visibility, content_sha256) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            resource_id,
            lake_id,
            station_id,
            "Informe Limnológico Lago Panguipulli",
            "report",
            "public",
            payload_sha256,
        ),
    )
    conn.execute(
        "INSERT OR REPLACE INTO library_resource_references "
        "(id, resource_id, lake_id, station_id, reference_type, reference_value) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (ref_lake_id, resource_id, lake_id, station_id, "lake_catalog", lake_id),
    )
    conn.execute(
        "INSERT OR REPLACE INTO library_resource_references "
        "(id, resource_id, lake_id, station_id, reference_type, reference_value) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (
            ref_station_id,
            resource_id,
            lake_id,
            station_id,
            "monitoring_station",
            station_id,
        ),
    )
    conn.commit()

    catalog_record = {
        "id": lake_id,
        "name": "Lago Panguipulli",
        "region": "Los Ríos",
        "status": "active",
    }
    resource_record = {
        "id": resource_id,
        "lake_id": lake_id,
        "station_id": station_id,
        "title": "Informe Limnológico Lago Panguipulli",
        "resource_type": "report",
        "visibility": "public",
        "content_sha256": payload_sha256,
        "references": [
            {
                "id": ref_lake_id,
                "reference_type": "lake_catalog",
                "reference_value": lake_id,
            },
            {
                "id": ref_station_id,
                "reference_type": "monitoring_station",
                "reference_value": station_id,
            },
        ],
    }
    return catalog_record, resource_record


def _verify_restored_state(
    conn: sqlite3.Connection,
    expected_catalog: dict[str, Any],
    expected_resource: dict[str, Any],
) -> list[ReferenceCheckResult]:
    """Coteja el registro de catálogo, el recurso y sus referencias."""
    checks: list[ReferenceCheckResult] = []

    lake_row = conn.execute(
        "SELECT id, name, region, status FROM lakes WHERE id = ?",
        (expected_catalog["id"],),
    ).fetchone()
    actual_lake = (
        {
            "id": lake_row[0],
            "name": lake_row[1],
            "region": lake_row[2],
            "status": lake_row[3],
        }
        if lake_row
        else None
    )
    checks.append(
        ReferenceCheckResult(
            check_name="Catálogo: registro Lago Panguipulli",
            passed=actual_lake == expected_catalog,
            expected=json.dumps(expected_catalog, ensure_ascii=False),
            actual=json.dumps(actual_lake, ensure_ascii=False),
            detail="Cotejo exacto de id, nombre, región y estado en lakes.",
        )
    )

    res_row = conn.execute(
        "SELECT id, lake_id, station_id, title, resource_type, "
        "visibility, content_sha256 FROM library_resources WHERE id = ?",
        (expected_resource["id"],),
    ).fetchone()
    actual_res = (
        {
            "id": res_row[0],
            "lake_id": res_row[1],
            "station_id": res_row[2],
            "title": res_row[3],
            "resource_type": res_row[4],
            "visibility": res_row[5],
            "content_sha256": res_row[6],
        }
        if res_row
        else None
    )
    expected_res_core = {
        k: v for k, v in expected_resource.items() if k != "references"
    }
    checks.append(
        ReferenceCheckResult(
            check_name="Recurso: integridad y digest SHA-256",
            passed=actual_res == expected_res_core,
            expected=json.dumps(expected_res_core, ensure_ascii=False),
            actual=json.dumps(actual_res, ensure_ascii=False),
            detail="Cotejo de metadatos y checksum del recurso restaurado.",
        )
    )

    fk_lake_ok = bool(
        actual_res
        and actual_lake
        and actual_res["lake_id"] == actual_lake["id"]
    )
    checks.append(
        ReferenceCheckResult(
            check_name="Referencia recurso -> catálogo de lago",
            passed=fk_lake_ok,
            expected=expected_catalog["id"],
            actual=actual_res["lake_id"] if actual_res else "missing",
            detail="Verifica vínculo entre library_resources.lake_id y lakes.id.",
        )
    )

    ref_rows = conn.execute(
        "SELECT r.id, r.reference_type, r.reference_value, "
        "l.name AS lake_name, s.name AS station_name "
        "FROM library_resource_references r "
        "LEFT JOIN lakes l ON l.id = r.lake_id "
        "LEFT JOIN stations s ON s.id = r.station_id "
        "WHERE r.resource_id = ? ORDER BY r.id",
        (expected_resource["id"],),
    ).fetchall()
    actual_refs = [
        {
            "id": row[0],
            "reference_type": row[1],
            "reference_value": row[2],
        }
        for row in ref_rows
    ]
    all_refs_resolved = (
        len(ref_rows) == len(expected_resource["references"])
        and all(row[3] is not None and row[4] is not None for row in ref_rows)
        and actual_refs == expected_resource["references"]
    )
    checks.append(
        ReferenceCheckResult(
            check_name="Referencias cruzadas del recurso (lago y estación)",
            passed=all_refs_resolved,
            expected=json.dumps(expected_resource["references"], ensure_ascii=False),
            actual=json.dumps(actual_refs, ensure_ascii=False),
            detail="Verifica resolución de referencias a lago y estación.",
        )
    )

    fk_violations = conn.execute("PRAGMA foreign_key_check").fetchall()
    checks.append(
        ReferenceCheckResult(
            check_name="Integridad referencial global (foreign_key_check)",
            passed=len(fk_violations) == 0,
            expected="0 violaciones de clave foránea",
            actual=f"{len(fk_violations)} violación(es)",
            detail="Verifica integridad de todas las claves foráneas.",
        )
    )

    return checks


def _restore_dump_into_connection(
    target_conn: sqlite3.Connection,
    dump_lines: list[str],
) -> None:
    """Restaura un volcado lógico de SQLite con claves foráneas activas."""
    target_conn.execute("PRAGMA foreign_keys = OFF")
    script_sql = "\n".join(
        line
        for line in dump_lines
        if not line.strip().upper().startswith(
            ("BEGIN TRANSACTION;", "COMMIT;", "PRAGMA FOREIGN_KEYS")
        )
    )
    target_conn.executescript(script_sql)
    target_conn.execute("PRAGMA foreign_keys = ON")


def run_isolated_restore_verification(
    *,
    migrations_dir: Path = DEFAULT_MIGRATIONS_DIR,
    sqlite_path: Path | None = None,
    dump_file: Path | None = None,
) -> SchemaRestoreReport:
    """Ejecuta restauración aislada, respaldo/restauración y cotejo (S3-75)."""
    db_target = str(sqlite_path) if sqlite_path is not None else ":memory:"
    conn = sqlite3.connect(db_target)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        tables_restored = _ensure_isolated_core_tables(conn)

        applied_count = 0
        if migrations_dir.is_dir():
            sql_files = sorted(migrations_dir.glob("*.sql"))
            for sql_file in sql_files:
                translated = _translate_migration_to_sqlite(
                    sql_file.read_text(encoding="utf-8")
                )
                for stmt in translated:
                    conn.execute(stmt)
                if translated:
                    applied_count += 1
            conn.commit()
            rows = conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            ).fetchall()
            tables_restored = [str(r[0]) for r in rows]

        expected_catalog, expected_resource = _seed_isolated_sample_data(conn)

        if dump_file is not None:
            dump_lines = list(conn.iterdump())
            dump_file.parent.mkdir(parents=True, exist_ok=True)
            dump_file.write_text("\n".join(dump_lines) + "\n", encoding="utf-8")

            restored_conn = sqlite3.connect(":memory:")
            try:
                _restore_dump_into_connection(restored_conn, dump_lines)
                checks = _verify_restored_state(
                    restored_conn, expected_catalog, expected_resource
                )
            finally:
                restored_conn.close()
        else:
            checks = _verify_restored_state(
                conn, expected_catalog, expected_resource
            )

        passed = all(c.passed for c in checks)
        return SchemaRestoreReport(
            ticket=DEFAULT_TICKET,
            backend="sqlite-isolated-snapshot",
            isolated_target=str(dump_file) if dump_file is not None else db_target,
            restored_at=datetime.now(UTC).isoformat(),
            passed=passed,
            migrations_dir=str(migrations_dir),
            migrations_applied=applied_count,
            tables_restored=tables_restored,
            catalog_record=expected_catalog,
            resource_record=expected_resource,
            reference_checks=checks,
        )
    finally:
        conn.close()


def format_restore_markdown(report: SchemaRestoreReport) -> str:
    """Renderiza el reporte de restauración aislada en Markdown."""
    cat_name = report.catalog_record.get("name")
    cat_id = report.catalog_record.get("id")
    res_title = report.resource_record.get("title")
    res_id = report.resource_record.get("id")
    global_status = "passed" if report.passed else "failed"

    lines = [
        f"- **Ticket:** `{report.ticket}`",
        f"- **Fecha de restauración (UTC):** `{report.restored_at}`",
        f"- **Entorno aislado:** `{report.isolated_target}` (`{report.backend}`)",
        f"- **Migraciones evaluadas:** `{report.migrations_applied}`",
        f"- **Tablas presentes:** `{len(report.tables_restored)}`",
        f"- **Catálogo cotejado:** `{cat_name}` (`{cat_id}`)",
        f"- **Recurso cotejado:** `{res_title}` (`{res_id}`)",
        f"- **Resultado global:** `{global_status}`",
        "",
        "| Cotejo | Estado | Detalle |",
        "| :--- | :---: | :--- |",
    ]
    for check in report.reference_checks:
        status_label = "passed" if check.passed else "failed"
        safe_detail = check.detail.replace("|", "\\|")
        lines.append(f"| {check.check_name} | `{status_label}` | {safe_detail} |")
    return "\n".join(lines)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Restaura el esquema y datos de prueba en un entorno aislado y "
            "coteja registro de catálogo, recurso y referencias (S3-75)."
        )
    )
    parser.add_argument(
        "--migrations-dir",
        type=Path,
        default=DEFAULT_MIGRATIONS_DIR,
        help="Directorio de migraciones SQL del repositorio.",
    )
    parser.add_argument(
        "--sqlite-file",
        type=Path,
        default=None,
        help="Ruta opcional a archivo SQLite aislado (por defecto :memory:).",
    )
    parser.add_argument(
        "--dump-file",
        type=Path,
        default=None,
        help="Ruta opcional para exportar respaldo SQL y verificar restauración.",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json", "markdown"),
        default="text",
        help="Formato de salida en consola.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    try:
        report = run_isolated_restore_verification(
            migrations_dir=args.migrations_dir,
            sqlite_path=args.sqlite_file,
            dump_file=args.dump_file,
        )
    except (OSError, sqlite3.Error, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    elif args.format == "markdown":
        print(format_restore_markdown(report))
    else:
        passed_count = sum(1 for c in report.reference_checks if c.passed)
        total_count = len(report.reference_checks)
        res_label = "OK" if report.passed else "FAILED"
        cat_label = report.catalog_record.get("name")
        res_label_id = report.resource_record.get("id")
        print(
            f"Restauración aislada ({report.ticket}) | resultado={res_label} | "
            f"catálogo={cat_label} | recurso={res_label_id} | "
            f"cotejos={passed_count}/{total_count}"
        )

    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())


