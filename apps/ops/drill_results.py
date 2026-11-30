import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

SCHEMA_VERSION = "1"
TEST_NAMES = ("deployment", "restoration", "recovery")
TEST_STATUSES = {"passed", "failed", "blocked"}
RECORD_FIELDS = {
    "schema_version",
    "executed_at",
    "system_revision",
    *TEST_NAMES,
}
TEST_FIELDS = {"status", "evidence_ref", "observations"}
REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
_UTC_TIMESTAMP = re.compile(
    r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)$"
)
_COMMIT_REVISION = re.compile(r"^(?:[0-9a-fA-F]{7,40})$")
_RELEASE_REVISION = re.compile(
    r"^v?(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)\.(?:0|[1-9]\d*)"
    r"(?:-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?$"
)
_SECRET_FIELD = re.compile(
    r"(?:password|passwd|secret|token|credential|signature|authorization|"
    r"api[_-]?key|access[_-]?key|service[_-]?key|private[_-]?key|"
    r"signed[_-]?url|connection[_-]?string)",
    re.IGNORECASE,
)
_SECRET_VALUE_PATTERNS = (
    re.compile(
        r"(?:^|[\s;,?&])(?:password|passwd|pwd|passphrase|secret|token|"
        r"access[_-]?token|refresh[_-]?token|credential|signature|authorization|"
        r"api[_-]?key|access[_-]?key|supabase[_-]?key|"
        r"service(?:[_-]role)?[_-]?key|private[_-]?key|connection[_-]?string)"
        r"\s*[:=]\s*['\"]?\S+",
        re.IGNORECASE,
    ),
    re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]+=*", re.IGNORECASE),
    re.compile(r"://[^/\s:@]+:[^@\s/]+@"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
)


class DrillRecordError(ValueError):
    pass


def _reject_secrets(value: object) -> None:
    if isinstance(value, Mapping):
        for key, nested_value in value.items():
            if isinstance(key, str) and _SECRET_FIELD.search(key):
                raise DrillRecordError(
                    "El registro contiene un campo que puede almacenar secretos."
                )
            _reject_secrets(nested_value)
    elif isinstance(value, list):
        for nested_value in value:
            _reject_secrets(nested_value)
    elif isinstance(value, str) and any(
        pattern.search(value) for pattern in _SECRET_VALUE_PATTERNS
    ):
        raise DrillRecordError(
            "El registro contiene texto con formato de credencial o secreto."
        )


def _require_text(value: object, field: str) -> str:
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise DrillRecordError(f"El campo '{field}' debe ser texto no vacío.")
    return value


def _validate_timestamp(value: object) -> str:
    timestamp = _require_text(value, "executed_at")
    if not _UTC_TIMESTAMP.fullmatch(timestamp):
        raise DrillRecordError(
            "'executed_at' debe ser una fecha ISO-8601 con zona UTC (Z o +00:00)."
        )
    try:
        parsed = datetime.fromisoformat(timestamp)
    except ValueError as exc:
        raise DrillRecordError("'executed_at' no es una fecha válida.") from exc
    if parsed.utcoffset() != UTC.utcoffset(parsed):
        raise DrillRecordError("'executed_at' debe estar en UTC.")
    timespec = "microseconds" if parsed.microsecond else "seconds"
    return parsed.isoformat(timespec=timespec).replace("+00:00", "Z")


def _validate_evidence_reference(value: object, field: str) -> str:
    reference = _require_text(value, field)
    if any(character.isspace() for character in reference):
        raise DrillRecordError(f"'{field}' debe ser una URI de evidencia sin espacios.")
    try:
        parsed = urlsplit(reference)
        hostname = parsed.hostname
        username = parsed.username
        password = parsed.password
    except ValueError as exc:
        raise DrillRecordError(f"'{field}' no es una URI de evidencia válida.") from exc
    if (
        parsed.scheme not in {"https", "artifact", "s3"}
        or not hostname
        or username is not None
        or password is not None
        or (parsed.scheme == "https" and not parsed.path)
        or (parsed.scheme in {"artifact", "s3"} and not parsed.path.strip("/"))
    ):
        raise DrillRecordError(
            f"'{field}' debe ser una URI https, artifact o s3 con ubicación."
        )
    if any(_SECRET_FIELD.search(name) for name, _ in parse_qsl(parsed.query)):
        raise DrillRecordError(
            f"'{field}' no puede incluir parámetros de credenciales o firmas."
        )
    return reference


def validate_record(record: object) -> dict[str, object]:
    if not isinstance(record, dict):
        raise DrillRecordError("El registro debe ser un objeto JSON.")
    _reject_secrets(record)
    missing = RECORD_FIELDS - record.keys()
    extra = record.keys() - RECORD_FIELDS
    if missing:
        raise DrillRecordError(
            "Faltan campos requeridos: " + ", ".join(sorted(missing)) + "."
        )
    if extra:
        raise DrillRecordError(
            "Hay campos no permitidos: " + ", ".join(sorted(extra)) + "."
        )
    if record["schema_version"] != SCHEMA_VERSION:
        raise DrillRecordError("Versión de esquema no soportada.")

    revision = record["system_revision"]
    if not isinstance(revision, dict) or set(revision) != {
        "revision",
        "environment",
    }:
        raise DrillRecordError("'system_revision' requiere 'revision' y 'environment'.")
    revision_text = _require_text(revision["revision"], "system_revision.revision")
    if not (
        _COMMIT_REVISION.fullmatch(revision_text)
        or _RELEASE_REVISION.fullmatch(revision_text)
    ):
        raise DrillRecordError(
            "'system_revision.revision' debe ser un SHA Git o una versión SemVer."
        )
    environment = _require_text(revision["environment"], "system_revision.environment")
    if (
        len(environment) > 64
        or not environment[0].isalnum()
        or any(not (char.isalnum() or char in "._-") for char in environment)
    ):
        raise DrillRecordError("'system_revision.environment' no es válido.")

    validated: dict[str, object] = {
        "schema_version": SCHEMA_VERSION,
        "executed_at": _validate_timestamp(record["executed_at"]),
        "system_revision": {
            "revision": revision_text,
            "environment": environment,
        },
    }
    for test_name in TEST_NAMES:
        test = record[test_name]
        if not isinstance(test, dict) or set(test) != TEST_FIELDS:
            raise DrillRecordError(
                f"'{test_name}' requiere status, evidence_ref y observations."
            )
        status_value = _require_text(test["status"], f"{test_name}.status")
        if status_value not in TEST_STATUSES:
            raise DrillRecordError(
                f"'{test_name}.status' debe ser passed, failed o blocked."
            )
        validated[test_name] = {
            "status": status_value,
            "evidence_ref": _validate_evidence_reference(
                test["evidence_ref"], f"{test_name}.evidence_ref"
            ),
            "observations": _require_text(
                test["observations"], f"{test_name}.observations"
            ),
        }
    return validated


def resolve_git_revision(repository_root: Path = REPOSITORY_ROOT) -> str:
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(repository_root),
                "rev-parse",
                "--verify",
                "HEAD^{commit}",
            ],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        raise DrillRecordError(
            "No se pudo resolver la revisión Git; informa --system-revision."
        ) from exc
    revision = result.stdout.strip()
    if not _COMMIT_REVISION.fullmatch(revision):
        raise DrillRecordError("Git devolvió una revisión de formato inválido.")
    return revision


def prepare_record(
    draft: object,
    *,
    executed_at: str | None = None,
    system_revision: str | None = None,
    environment: str | None = None,
    repository_root: Path = REPOSITORY_ROOT,
) -> dict[str, object]:
    if not isinstance(draft, dict):
        raise DrillRecordError("La entrada debe ser un objeto JSON.")
    prepared = dict(draft)
    if executed_at is not None:
        prepared["executed_at"] = executed_at
    elif "executed_at" not in prepared:
        prepared["executed_at"] = datetime.now(UTC).isoformat().replace("+00:00", "Z")

    current_revision = prepared.get("system_revision", {})
    if not isinstance(current_revision, dict):
        raise DrillRecordError("'system_revision' debe ser un objeto.")
    current_revision = dict(current_revision)
    if system_revision is not None:
        current_revision["revision"] = system_revision
    elif "revision" not in current_revision:
        current_revision["revision"] = resolve_git_revision(repository_root)

    if environment is not None:
        current_revision["environment"] = environment
    elif "environment" not in current_revision:
        current_revision["environment"] = os.getenv("ENVIRONMENT", "")
    prepared["system_revision"] = current_revision
    return validate_record(prepared)


def read_records(ledger_path: Path) -> list[dict[str, object]]:
    if not ledger_path.exists():
        return []
    records: list[dict[str, object]] = []
    try:
        with ledger_path.open(encoding="utf-8") as ledger:
            for line_number, line in enumerate(ledger, start=1):
                try:
                    records.append(validate_record(json.loads(line)))
                except (json.JSONDecodeError, DrillRecordError) as exc:
                    raise DrillRecordError(
                        f"La bitácora contiene un registro inválido en la línea {line_number}."
                    ) from exc
    except (OSError, UnicodeError) as exc:
        raise DrillRecordError("No se pudo leer la bitácora indicada.") from exc
    return records


def append_record(ledger_path: Path, record: object) -> dict[str, object]:
    validated = validate_record(record)
    read_records(ledger_path)
    serialized = json.dumps(
        validated, ensure_ascii=False, separators=(",", ":"), allow_nan=False
    )
    try:
        ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with ledger_path.open("a+b") as ledger:
            ledger.seek(0, os.SEEK_END)
            if ledger.tell():
                ledger.seek(-1, os.SEEK_END)
                if ledger.read(1) != b"\n":
                    ledger.seek(0, os.SEEK_END)
                    ledger.write(b"\n")
            ledger.write(serialized.encode("utf-8") + b"\n")
            ledger.flush()
            os.fsync(ledger.fileno())
    except OSError as exc:
        raise DrillRecordError("No se pudo agregar el registro a la bitácora.") from exc
    return validated


def _read_input(input_path: Path) -> object:
    try:
        with input_path.open(encoding="utf-8") as source:
            return json.load(source)
    except (OSError, UnicodeError) as exc:
        raise DrillRecordError("No se pudo leer el archivo JSON de entrada.") from exc
    except json.JSONDecodeError as exc:
        raise DrillRecordError(
            "El archivo de entrada no contiene JSON válido."
        ) from exc


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Valida y registra resultados de un simulacro operativo."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    record_parser = commands.add_parser("record", help="Validar y agregar un acta.")
    record_parser.add_argument("--input", type=Path, required=True)
    record_parser.add_argument("--ledger", type=Path, required=True)
    record_parser.add_argument("--executed-at")
    record_parser.add_argument("--system-revision")
    record_parser.add_argument("--environment")
    list_parser = commands.add_parser("list", help="Leer la bitácora en orden.")
    list_parser.add_argument("--ledger", type=Path, required=True)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        if args.command == "record":
            record = prepare_record(
                _read_input(args.input),
                executed_at=args.executed_at,
                system_revision=args.system_revision,
                environment=args.environment,
            )
            appended = append_record(args.ledger, record)
            print(json.dumps(appended, ensure_ascii=False, indent=2))
        else:
            print(
                json.dumps(
                    read_records(args.ledger),
                    ensure_ascii=False,
                    indent=2,
                )
            )
    except DrillRecordError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
