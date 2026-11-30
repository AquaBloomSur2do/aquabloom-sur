"""Ejecutor reproducible de CI y comprobación de secretos del candidato (S3-73).

Orquesta y registra de forma auditable las tres dimensiones exigidas para el
commit de entrega:
1. Análisis estático (`ruff check`, `pnpm run lint`, `pnpm run build`).
2. Pruebas críticas (`pytest` en API, Satellite, Scientific y `Vitest` en Web).
3. Comprobación determinista de secretos sobre todos los archivos rastreados
   por Git (claves privadas, tokens, archivos `.env` rastreados y credenciales
   hardcodeadas, redactando siempre cualquier coincidencia).

Uso por CLI:
    python scripts/run_candidate_ci.py --format markdown
    python scripts/run_candidate_ci.py --secrets-only --format json
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol

Category = Literal["static_analysis", "critical_tests", "secret_scan"]

SKIP_SCAN_SUFFIXES: frozenset[str] = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".ico",
        ".webp",
        ".pdf",
        ".zip",
        ".tar",
        ".gz",
        ".bin",
        ".tif",
        ".tiff",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".pyc",
        ".sqlite",
        ".db",
    }
)
SKIP_SCAN_FILENAMES: frozenset[str] = frozenset(
    {"pnpm-lock.yaml", "package-lock.json", "yarn.lock"}
)
ALLOWED_ENV_SUFFIXES: tuple[str, ...] = (".example", ".template", ".sample")

ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*m]")

PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "example",
    "ejemplo",
    "placeholder",
    "changeme",
    "dummy",
    "fake",
    "mock",
    "test",
    "prueba",
    "sample",
    "local",
    "your_",
    "your-",
    "tu_",
    "tu-",
    "replace",
    "reemplaz",
    "redacted",
    "xxxx",
    "0000",
    "1111",
    "<",
    "${",
)


@dataclass(frozen=True, slots=True)
class SecretRule:
    """Regla determinista de detección de credenciales o secretos expuestos."""

    rule_id: str
    description: str
    pattern: re.Pattern[str]
    skip_in_tests_or_docs: bool = False


SECRET_RULES: tuple[SecretRule, ...] = (
    SecretRule(
        rule_id="private_key_block",
        description="Bloque de clave privada PEM/OpenSSH detectado.",
        pattern=re.compile(
            r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----"
        ),
    ),
    SecretRule(
        rule_id="aws_access_key",
        description="Clave de acceso AWS (`AKIA...`) detectada.",
        pattern=re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    ),
    SecretRule(
        rule_id="github_token",
        description="Token personal de GitHub detectado.",
        pattern=re.compile(
            r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,})\b"
        ),
        skip_in_tests_or_docs=True,
    ),
    SecretRule(
        rule_id="supabase_secret_token",
        description="Token secreto de Supabase (`sbp_`/`sb_secret_`) detectado.",
        pattern=re.compile(
            r"\b(?:sbp_[a-fA-F0-9]{32,}|sb_secret_[A-Za-z0-9_-]{20,})\b"
        ),
        skip_in_tests_or_docs=True,
    ),
    SecretRule(
        rule_id="database_url_credentials",
        description="URI PostgreSQL con contraseña embebida hacia host externo.",
        pattern=re.compile(
            r"\bpostgres(?:ql)?://[^/\s:@]+:[^/\s@]+@"
            r"(?!(?:localhost|127\.0\.0\.1|postgres|db|example)\b)[^/\s]+"
        ),
        skip_in_tests_or_docs=True,
    ),
    SecretRule(
        rule_id="jwt_token_literal",
        description="Literal JWT completo posiblemente real detectado.",
        pattern=re.compile(
            r"\beyJ[A-Za-z0-9_-]{16,}\.eyJ[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}\b"
        ),
        skip_in_tests_or_docs=True,
    ),
    SecretRule(
        rule_id="hardcoded_secret_assignment",
        description="Asignación de secreto o llave con valor no placeholder.",
        pattern=re.compile(
            r"(?i)\b(?:SUPABASE_SERVICE_ROLE_KEY|SUPABASE_KEY|"
            r"SUPABASE_JWT_SECRET|INTERNAL_SERVICE_TOKEN|"
            r"AWS_SECRET_ACCESS_KEY)\s*[:=]\s*['\"]?"
            r"([A-Za-z0-9+/=._-]{24,})['\"]?"
        ),
        skip_in_tests_or_docs=True,
    ),
)


@dataclass(frozen=True, slots=True)
class SecretFinding:
    """Hallazgo de posible secreto con extracto estrictamente redactado."""

    path: str
    line_number: int
    rule_id: str
    description: str
    redacted_preview: str


@dataclass(frozen=True, slots=True)
class CheckResult:
    """Resultado de una comprobación individual dentro de la CI."""

    name: str
    category: Category
    command: str
    status: Literal["passed", "failed"]
    exit_code: int
    duration_seconds: float
    summary: str


@dataclass(frozen=True, slots=True)
class CandidateCIReport:
    """Reporte consolidado de CI del commit candidato."""

    ticket: str
    commit_sha: str
    commit_short: str
    executed_at: str
    passed: bool
    files_scanned_for_secrets: int
    secret_findings: list[SecretFinding]
    checks: list[CheckResult]


class CommandRunner(Protocol):
    """Protocolo inyectable para ejecutar subprocesos en pruebas unitarias."""

    def run(
        self,
        args: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
    ) -> tuple[int, str, str]:
        """Ejecuta el comando y devuelve `(returncode, stdout, stderr)`."""


class SubprocessCommandRunner:
    """Implementación real de ejecución de comandos vía `subprocess.run`."""

    def run(
        self,
        args: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
    ) -> tuple[int, str, str]:
        completed = subprocess.run(
            args,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return completed.returncode, completed.stdout, completed.stderr


def resolve_git_commit_info(repo_root: Path) -> tuple[str, str]:
    """Obtiene `(full_sha, short_sha)` del commit actual en `repo_root`."""
    full_proc = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    short_proc = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    full_sha = full_proc.stdout.strip() if full_proc.returncode == 0 else "unknown"
    short_sha = (
        short_proc.stdout.strip() if short_proc.returncode == 0 else "unknown"
    )
    return full_sha or "unknown", short_sha or "unknown"


def list_tracked_files(repo_root: Path) -> list[Path]:
    """Lista los archivos rastreados por Git en el repositorio."""
    proc = subprocess.run(
        ["git", "ls-files"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"No se pudo listar archivos rastreados por Git: {proc.stderr.strip()}"
        )
    files: list[Path] = []
    for raw_line in proc.stdout.splitlines():
        rel = raw_line.strip()
        if rel:
            candidate = repo_root / rel
            if candidate.is_file():
                files.append(candidate)
    return files


def _is_test_or_doc_path(rel_posix: str) -> bool:
    lowered = rel_posix.lower()
    parts = lowered.split("/")
    return (
        lowered.startswith("docs/")
        or "tests" in parts
        or "test_" in Path(lowered).name
        or ".test." in Path(lowered).name
        or ".spec." in Path(lowered).name
        or lowered.endswith(".md")
    )


def _is_tracked_real_env_file(rel_posix: str) -> bool:
    name = Path(rel_posix).name.lower()
    if not (name == ".env" or name.startswith(".env.")):
        return False
    return not name.endswith(ALLOWED_ENV_SUFFIXES)


def _looks_like_placeholder(value: str) -> bool:
    lowered = value.lower()
    if any(marker in lowered for marker in PLACEHOLDER_MARKERS):
        return True
    unique_chars = len(set(value))
    return unique_chars <= 4


def _redact_match(raw_value: str) -> str:
    if len(raw_value) <= 8:
        return "[REDACTED]"
    return f"{raw_value[:4]}...[REDACTED]"


def scan_text_for_secrets(
    rel_posix: str,
    content: str,
) -> list[SecretFinding]:
    """Escanea contenido textual aplicando todas las reglas de secretos."""
    findings: list[SecretFinding] = []
    is_test_or_doc = _is_test_or_doc_path(rel_posix)

    for line_number, line in enumerate(content.splitlines(), start=1):
        for rule in SECRET_RULES:
            if rule.skip_in_tests_or_docs and is_test_or_doc:
                continue
            for match in rule.pattern.finditer(line):
                candidate = match.group(1) if match.lastindex else match.group(0)
                if (
                    rule.rule_id
                    in {
                        "hardcoded_secret_assignment",
                        "database_url_credentials",
                    }
                    and _looks_like_placeholder(candidate)
                ):
                    continue
                findings.append(
                    SecretFinding(
                        path=rel_posix,
                        line_number=line_number,
                        rule_id=rule.rule_id,
                        description=rule.description,
                        redacted_preview=_redact_match(candidate),
                    )
                )
    return findings


def scan_files_for_secrets(
    repo_root: Path,
    files: Iterable[Path],
) -> tuple[int, list[SecretFinding]]:
    """Escanea archivos y devuelve `(archivos_escaneados, hallazgos)`."""
    scanned = 0
    findings: list[SecretFinding] = []

    for file_path in files:
        if not file_path.is_file():
            continue
        rel_posix = file_path.relative_to(repo_root).as_posix()
        if _is_tracked_real_env_file(rel_posix):
            findings.append(
                SecretFinding(
                    path=rel_posix,
                    line_number=1,
                    rule_id="tracked_env_file",
                    description="Archivo `.env` real rastreado en Git.",
                    redacted_preview="[REDACTED]",
                )
            )
            scanned += 1
            continue

        if (
            file_path.name in SKIP_SCAN_FILENAMES
            or file_path.suffix.lower() in SKIP_SCAN_SUFFIXES
        ):
            continue

        try:
            raw_bytes = file_path.read_bytes()
        except OSError:
            continue
        if b"\x00" in raw_bytes:
            continue

        scanned += 1
        text = raw_bytes.decode("utf-8", errors="replace")
        findings.extend(scan_text_for_secrets(rel_posix, text))

    return scanned, findings


def _summarize_command_output(
    exit_code: int,
    stdout: str,
    stderr: str,
) -> str:
    combined = [
        ANSI_ESCAPE_RE.sub("", line).strip()
        for line in f"{stdout}\n{stderr}".splitlines()
        if line.strip()
    ]
    if not combined:
        return (
            "Completado sin salida."
            if exit_code == 0
            else f"Falló (exit {exit_code})."
        )
    tokens = (
        ("all checks passed", "built in", "tests ", "test files", "passed")
        if exit_code == 0
        else ("failed", "found ", "error")
    )
    for line in reversed(combined):
        lowered = line.lower()
        if any(token in lowered for token in tokens):
            return line[:160]
    return combined[-1][:160]


def _resolve_tool(name: str) -> str:
    found = shutil.which(name) or shutil.which(f"{name}.cmd")
    return found or name


def build_default_ci_steps(
    repo_root: Path,
) -> list[tuple[str, Category, list[str], Path]]:
    """Define las verificaciones críticas y de análisis estático del monorepo."""
    ruff_bin = _resolve_tool("ruff")
    pnpm_bin = _resolve_tool("pnpm")
    web_dir = repo_root / "apps" / "web"

    return [
        (
            "Ruff · API",
            "static_analysis",
            [ruff_bin, "check", "apps/api/"],
            repo_root,
        ),
        (
            "Ruff · Satellite",
            "static_analysis",
            [ruff_bin, "check", "apps/satellite/"],
            repo_root,
        ),
        (
            "Ruff · Scientific",
            "static_analysis",
            [ruff_bin, "check", "apps/scientific/"],
            repo_root,
        ),
        (
            "Ruff · Scripts",
            "static_analysis",
            [ruff_bin, "check", "scripts/"],
            repo_root,
        ),
        (
            "ESLint · Web",
            "static_analysis",
            [pnpm_bin, "run", "lint"],
            web_dir,
        ),
        (
            "TypeScript + Vite Build · Web",
            "static_analysis",
            [pnpm_bin, "run", "build"],
            web_dir,
        ),
        (
            "Pytest · API",
            "critical_tests",
            [sys.executable, "-m", "pytest", "apps/api/tests/", "-q"],
            repo_root,
        ),
        (
            "Pytest · Satellite",
            "critical_tests",
            [sys.executable, "-m", "pytest", "apps/satellite/tests/", "-q"],
            repo_root,
        ),
        (
            "Pytest · Scientific",
            "critical_tests",
            [sys.executable, "-m", "pytest", "apps/scientific/tests/", "-q"],
            repo_root,
        ),
        (
            "Vitest · Web",
            "critical_tests",
            [pnpm_bin, "run", "test"],
            web_dir,
        ),
    ]


def _display_command(args: list[str], cwd: Path, repo_root: Path) -> str:
    rendered_args = list(args)
    if rendered_args:
        rendered_args[0] = Path(rendered_args[0]).stem
    rel_cwd = cwd.relative_to(repo_root).as_posix() if cwd != repo_root else "."
    cmd = " ".join(rendered_args)
    return cmd if rel_cwd == "." else f"(cd {rel_cwd} && {cmd})"


def execute_candidate_ci(
    repo_root: Path,
    *,
    runner: CommandRunner,
    secrets_only: bool = False,
) -> CandidateCIReport:
    """Ejecuta CI del commit candidato + escaneo de secretos y genera reporte."""
    full_sha, short_sha = resolve_git_commit_info(repo_root)
    base_env = os.environ.copy()
    base_env["PYTHONPATH"] = str(repo_root)
    base_env.setdefault("SUPABASE_URL", "https://example.supabase.co")
    base_env.setdefault("SUPABASE_KEY", "test-key")

    checks: list[CheckResult] = []
    if not secrets_only:
        for name, category, args, cwd in build_default_ci_steps(repo_root):
            started = time.perf_counter()
            code, stdout, stderr = runner.run(args, cwd=cwd, env=base_env)
            elapsed = round(time.perf_counter() - started, 2)
            checks.append(
                CheckResult(
                    name=name,
                    category=category,
                    command=_display_command(args, cwd, repo_root),
                    status="passed" if code == 0 else "failed",
                    exit_code=code,
                    duration_seconds=elapsed,
                    summary=_summarize_command_output(code, stdout, stderr),
                )
            )

    scan_started = time.perf_counter()
    tracked_files = list_tracked_files(repo_root)
    scanned_count, findings = scan_files_for_secrets(repo_root, tracked_files)
    scan_elapsed = round(time.perf_counter() - scan_started, 2)
    checks.append(
        CheckResult(
            name="Comprobación de secretos · Git tracked",
            category="secret_scan",
            command="python scripts/run_candidate_ci.py --secrets-only",
            status="passed" if not findings else "failed",
            exit_code=0 if not findings else 1,
            duration_seconds=scan_elapsed,
            summary=(
                f"{scanned_count} archivos escaneados; 0 secretos detectados."
                if not findings
                else (
                    f"{scanned_count} archivos escaneados; "
                    f"{len(findings)} hallazgo(s) detectado(s)."
                )
            ),
        )
    )

    passed = all(check.status == "passed" for check in checks)
    return CandidateCIReport(
        ticket="S3-73",
        commit_sha=full_sha,
        commit_short=short_sha,
        executed_at=datetime.now(UTC).isoformat(),
        passed=passed,
        files_scanned_for_secrets=scanned_count,
        secret_findings=findings,
        checks=checks,
    )


def format_report_text(report: CandidateCIReport) -> str:
    """Formatea el reporte para consola."""
    lines = [
        (
            f"CI Candidato ({report.ticket}) | commit={report.commit_short} | "
            f"resultado={'OK' if report.passed else 'FAILED'}"
        ),
        f"Fecha (UTC): {report.executed_at}",
    ]
    for check in report.checks:
        lines.append(
            f"- [{check.status.upper()}] {check.name} "
            f"({check.duration_seconds:.2f}s): {check.summary}"
        )
    for finding in report.secret_findings:
        lines.append(
            f"  ! {finding.path}:{finding.line_number} "
            f"[{finding.rule_id}] {finding.description} "
            f"({finding.redacted_preview})"
        )
    return "\n".join(lines)


def format_report_markdown(report: CandidateCIReport) -> str:
    """Formatea el reporte como tabla Markdown auditable."""
    header = (
        "| Categoría | Verificación | Comando | Estado | Duración | Resumen |"
    )
    lines = [
        f"- **Commit candidato:** `{report.commit_short}` (`{report.commit_sha}`)",
        f"- **Fecha de ejecución (UTC):** `{report.executed_at}`",
        f"- **Resultado global:** `{'passed' if report.passed else 'failed'}`",
        f"- **Archivos escaneados (secretos):** `{report.files_scanned_for_secrets}`",
        f"- **Hallazgos de secretos:** `{len(report.secret_findings)}`",
        "",
        header,
        "| :--- | :--- | :--- | :---: | ---: | :--- |",
    ]
    for check in report.checks:
        safe_summary = check.summary.replace("|", "\\|")
        lines.append(
            f"| `{check.category}` | {check.name} | `{check.command}` | "
            f"`{check.status}` | {check.duration_seconds:.2f}s | {safe_summary} |"
        )
    return "\n".join(lines)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Ejecuta y registra la CI del commit candidato: pruebas críticas, "
            "análisis estático y comprobación de secretos (S3-73)."
        )
    )
    parser.add_argument(
        "--secrets-only",
        action="store_true",
        help="Ejecuta únicamente la comprobación de secretos sobre archivos Git.",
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
    repo_root = Path.cwd().resolve()

    try:
        report = execute_candidate_ci(
            repo_root,
            runner=SubprocessCommandRunner(),
            secrets_only=args.secrets_only,
        )
    except (OSError, RuntimeError) as exc:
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
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
