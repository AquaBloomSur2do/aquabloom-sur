"""Verificador reproducible de reversión (rollback) de la API en staging (S3-50).

Valida el ciclo completo de restauración hacia una revisión anterior de la API:
1. Comprueba versión (`GET /api/v1/version`), salud (`GET /api/v1/health`) y
   consulta de catálogo (`GET /api/v1/lakes?page=1&page_size=5`) sobre la
   revisión candidata o una instancia en ejecución (`--mode probe`).
2. En `--mode rehearse`, levanta en forma aislada la revisión candidata y luego
   restaura la revisión anterior mediante `git worktree` temporal + `uvicorn`
   con `ENVIRONMENT=staging` y `APP_VERSION=<revisión>`, repitiendo las tres
   comprobaciones y confirmando que el `commit` reportado volvió a la revisión
   anterior.

Uso por CLI:
    python scripts/verify_api_rollback.py --mode probe \
        --base-url http://127.0.0.1:5000 --expected-revision ddf6ff1
    python scripts/verify_api_rollback.py --mode rehearse \
        --candidate-rev HEAD --previous-rev HEAD~1 --format markdown
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol

VERSION_PATH = "/api/v1/version"
HEALTH_PATH = "/api/v1/health"
CATALOG_PATH = "/api/v1/lakes?page=1&page_size=5"
DEFAULT_TIMEOUT_SECONDS = 5.0
DEFAULT_STARTUP_TIMEOUT_SECONDS = 30.0


@dataclass(frozen=True, slots=True)
class EndpointProbeResult:
    """Resultado de una comprobación HTTP individual."""

    name: Literal["version", "health", "catalog"]
    path: str
    status_code: int
    ok: bool
    duration_ms: float
    detail: str
    observed_commit: str | None = None
    observed_status: str | None = None
    item_count: int | None = None


@dataclass(frozen=True, slots=True)
class RevisionCheckSummary:
    """Resumen de verificación para una revisión concreta de la API."""

    phase: Literal["candidate", "rollback", "probe"]
    expected_revision: str
    observed_commit: str | None
    base_url: str
    checked_at: str
    passed: bool
    probes: list[EndpointProbeResult]


@dataclass(frozen=True, slots=True)
class RollbackReport:
    """Reporte auditable del ensayo o verificación de reversión de la API."""

    mode: Literal["probe", "rehearse"]
    executed_at: str
    passed: bool
    candidate: RevisionCheckSummary | None
    rollback: RevisionCheckSummary


class HttpRequester(Protocol):
    """Abstracción HTTP inyectable para pruebas deterministas."""

    def get(
        self,
        url: str,
        *,
        timeout_seconds: float,
    ) -> tuple[int, str]:
        """Realiza un GET HTTP y devuelve `(status_code, body_text)`."""


class UrllibHttpRequester:
    """Implementación HTTP basada en la biblioteca estándar `urllib`."""

    def get(
        self,
        url: str,
        *,
        timeout_seconds: float,
    ) -> tuple[int, str]:
        req = urllib.request.Request(
            url,
            headers={"Accept": "application/json"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_seconds) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                return int(resp.status), body
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            return int(exc.code), body
        except urllib.error.URLError as exc:
            raise RuntimeError(
                f"No se pudo conectar con '{url}': {exc.reason}"
            ) from exc


def resolve_git_short_rev(
    revision: str,
    *,
    repo_root: Path | None = None,
) -> str:
    """Resuelve una referencia Git (`HEAD`, `HEAD~1`, SHA) a su hash corto."""
    result = subprocess.run(
        ["git", "rev-parse", "--short", revision],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()
        raise ValueError(
            f"No se pudo resolver la revisión Git '{revision}': {detail}"
        )
    resolved = result.stdout.strip()
    if not resolved:
        raise ValueError(f"Revisión Git vacía para '{revision}'.")
    return resolved


def _parse_json_object(body: str) -> dict[str, Any] | None:
    try:
        parsed = json.loads(body)
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


def probe_version_endpoint(
    base_url: str,
    *,
    expected_revision: str,
    requester: HttpRequester,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> EndpointProbeResult:
    """Verifica `GET /api/v1/version` y que el commit coincida con el esperado."""
    url = f"{base_url.rstrip('/')}{VERSION_PATH}"
    started = time.perf_counter()
    status_code, body = requester.get(url, timeout_seconds=timeout_seconds)
    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)

    payload = _parse_json_object(body)
    if status_code != 200 or payload is None:
        return EndpointProbeResult(
            name="version",
            path=VERSION_PATH,
            status_code=status_code,
            ok=False,
            duration_ms=duration_ms,
            detail=f"Respuesta inválida en {VERSION_PATH} (HTTP {status_code}).",
        )

    observed_commit = str(payload.get("commit", "")).strip() or None
    matches = observed_commit == expected_revision
    detail = (
        f"Commit confirmado: {observed_commit}."
        if matches
        else (
            f"Commit distinto al esperado: esperado={expected_revision}, "
            f"observado={observed_commit}."
        )
    )
    return EndpointProbeResult(
        name="version",
        path=VERSION_PATH,
        status_code=status_code,
        ok=matches,
        duration_ms=duration_ms,
        detail=detail,
        observed_commit=observed_commit,
    )


def probe_health_endpoint(
    base_url: str,
    *,
    expected_revision: str,
    requester: HttpRequester,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
) -> EndpointProbeResult:
    """Verifica `GET /api/v1/health` y la coherencia del commit reportado."""
    url = f"{base_url.rstrip('/')}{HEALTH_PATH}"
    started = time.perf_counter()
    status_code, body = requester.get(url, timeout_seconds=timeout_seconds)
    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)

    payload = _parse_json_object(body)
    if status_code != 200 or payload is None:
        return EndpointProbeResult(
            name="health",
            path=HEALTH_PATH,
            status_code=status_code,
            ok=False,
            duration_ms=duration_ms,
            detail=f"Respuesta inválida en {HEALTH_PATH} (HTTP {status_code}).",
        )

    observed_status = str(payload.get("status", "")).strip().lower() or None
    observed_commit = str(payload.get("commit", "")).strip() or None
    status_valid = observed_status in {"ok", "degraded"}
    commit_valid = (
        observed_commit is None or observed_commit == expected_revision
    )
    ok = status_valid and commit_valid
    detail = (
        f"Salud HTTP 200 (status={observed_status}, commit={observed_commit})."
        if ok
        else (
            f"Salud inconsistente (status={observed_status}, "
            f"commit={observed_commit}, esperado={expected_revision})."
        )
    )
    return EndpointProbeResult(
        name="health",
        path=HEALTH_PATH,
        status_code=status_code,
        ok=ok,
        duration_ms=duration_ms,
        detail=detail,
        observed_commit=observed_commit,
        observed_status=observed_status,
    )


def probe_catalog_endpoint(
    base_url: str,
    *,
    requester: HttpRequester,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    allow_catalog_unavailable: bool = False,
) -> EndpointProbeResult:
    """Verifica la consulta de catálogo `GET /api/v1/lakes?page=1&page_size=5`."""
    url = f"{base_url.rstrip('/')}{CATALOG_PATH}"
    started = time.perf_counter()
    status_code, body = requester.get(url, timeout_seconds=timeout_seconds)
    duration_ms = round((time.perf_counter() - started) * 1000.0, 2)

    payload = _parse_json_object(body)
    if status_code == 200 and payload is not None:
        data = payload.get("data")
        if isinstance(data, list):
            return EndpointProbeResult(
                name="catalog",
                path=CATALOG_PATH,
                status_code=status_code,
                ok=True,
                duration_ms=duration_ms,
                detail=(
                    f"Consulta de catálogo operativa ({len(data)} lagos en página)."
                ),
                item_count=len(data),
            )

    if allow_catalog_unavailable and status_code in {500, 502, 503}:
        return EndpointProbeResult(
            name="catalog",
            path=CATALOG_PATH,
            status_code=status_code,
            ok=True,
            duration_ms=duration_ms,
            detail=(
                f"Ruta de catálogo montada (HTTP {status_code} sin Supabase "
                "en entorno aislado)."
            ),
        )

    return EndpointProbeResult(
        name="catalog",
        path=CATALOG_PATH,
        status_code=status_code,
        ok=False,
        duration_ms=duration_ms,
        detail=f"Fallo en consulta de catálogo (HTTP {status_code}).",
    )


def verify_revision_endpoints(
    *,
    phase: Literal["candidate", "rollback", "probe"],
    base_url: str,
    expected_revision: str,
    requester: HttpRequester,
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
    allow_catalog_unavailable: bool = False,
) -> RevisionCheckSummary:
    """Ejecuta versión, salud y catálogo contra una instancia de la API."""
    version_probe = probe_version_endpoint(
        base_url,
        expected_revision=expected_revision,
        requester=requester,
        timeout_seconds=timeout_seconds,
    )
    health_probe = probe_health_endpoint(
        base_url,
        expected_revision=expected_revision,
        requester=requester,
        timeout_seconds=timeout_seconds,
    )
    catalog_probe = probe_catalog_endpoint(
        base_url,
        requester=requester,
        timeout_seconds=timeout_seconds,
        allow_catalog_unavailable=allow_catalog_unavailable,
    )
    probes = [version_probe, health_probe, catalog_probe]
    passed = all(item.ok for item in probes)
    return RevisionCheckSummary(
        phase=phase,
        expected_revision=expected_revision,
        observed_commit=version_probe.observed_commit,
        base_url=base_url,
        checked_at=datetime.now(UTC).isoformat(),
        passed=passed,
        probes=probes,
    )


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_http_ready(
    base_url: str,
    *,
    requester: HttpRequester,
    timeout_seconds: float = DEFAULT_STARTUP_TIMEOUT_SECONDS,
) -> None:
    deadline = time.monotonic() + timeout_seconds
    target = f"{base_url.rstrip('/')}{VERSION_PATH}"
    while time.monotonic() < deadline:
        try:
            code, _ = requester.get(target, timeout_seconds=1.5)
            if code == 200:
                return
        except RuntimeError:
            pass
        time.sleep(0.3)
    raise RuntimeError(
        f"La API en '{base_url}' no respondió en {timeout_seconds:.0f}s."
    )


def _run_worktree_check(
    *,
    repo_root: Path,
    phase: Literal["candidate", "rollback"],
    revision: str,
    requester: HttpRequester,
    allow_catalog_unavailable: bool,
) -> RevisionCheckSummary:
    """Crea un git worktree temporal, levanta uvicorn en staging y verifica."""
    temp_dir = Path(tempfile.mkdtemp(prefix=f"aquabloom-s3-50-{phase}-"))
    worktree_dir = temp_dir / "repo"
    added = subprocess.run(
        ["git", "worktree", "add", "--detach", str(worktree_dir), revision],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=False,
    )
    if added.returncode != 0:
        shutil.rmtree(temp_dir, ignore_errors=True)
        detail = (added.stderr or added.stdout).strip()
        raise RuntimeError(
            f"No se pudo crear worktree para '{revision}': {detail}"
        )

    port = _find_free_port()
    base_url = f"http://127.0.0.1:{port}"
    env = os.environ.copy()
    env.setdefault("SUPABASE_URL", "https://example.supabase.co")
    env.setdefault("SUPABASE_KEY", "staging-rollback-rehearsal-key")
    env["ENVIRONMENT"] = "staging"
    env["SATELLITE_SERVICE_URL"] = "http://satellite:8002"
    env["SCIENTIFIC_SERVICE_URL"] = "http://scientific:8003"
    env["GIT_SHA"] = revision
    env["APP_VERSION"] = revision
    env["PYTHONPATH"] = str(worktree_dir)

    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "apps.api.app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=worktree_dir,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_for_http_ready(base_url, requester=requester)
        return verify_revision_endpoints(
            phase=phase,
            base_url=base_url,
            expected_revision=revision,
            requester=requester,
            allow_catalog_unavailable=allow_catalog_unavailable,
        )
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        subprocess.run(
            ["git", "worktree", "remove", "--force", str(worktree_dir)],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=False,
        )
        shutil.rmtree(temp_dir, ignore_errors=True)


def rehearse_rollback(
    *,
    repo_root: Path,
    candidate_revision: str,
    previous_revision: str,
    requester: HttpRequester,
    allow_catalog_unavailable: bool = False,
) -> RollbackReport:
    """Ensaya despliegue de revisión candidata y reversión a la anterior."""
    if candidate_revision == previous_revision:
        raise ValueError(
            "La revisión candidata y la anterior no pueden ser idénticas "
            f"('{candidate_revision}')."
        )

    candidate_summary = _run_worktree_check(
        repo_root=repo_root,
        phase="candidate",
        revision=candidate_revision,
        requester=requester,
        allow_catalog_unavailable=allow_catalog_unavailable,
    )
    rollback_summary = _run_worktree_check(
        repo_root=repo_root,
        phase="rollback",
        revision=previous_revision,
        requester=requester,
        allow_catalog_unavailable=allow_catalog_unavailable,
    )
    passed = (
        candidate_summary.passed
        and rollback_summary.passed
        and candidate_summary.observed_commit == candidate_revision
        and rollback_summary.observed_commit == previous_revision
    )
    return RollbackReport(
        mode="rehearse",
        executed_at=datetime.now(UTC).isoformat(),
        passed=passed,
        candidate=candidate_summary,
        rollback=rollback_summary,
    )


def format_report_text(report: RollbackReport) -> str:
    """Formatea el reporte para salida en consola."""
    lines = [
        (
            f"Modo: {report.mode} | Resultado global: "
            f"{'OK' if report.passed else 'FAILED'}"
        ),
        f"Fecha (UTC): {report.executed_at}",
    ]
    phases = [p for p in (report.candidate, report.rollback) if p is not None]
    for summary in phases:
        lines.append(
            f"[{summary.phase}] esperado={summary.expected_revision} "
            f"observado={summary.observed_commit} "
            f"passed={summary.passed}"
        )
        for probe in summary.probes:
            lines.append(
                f"  - {probe.name} ({probe.path}): HTTP {probe.status_code} "
                f"| ok={probe.ok} | {probe.duration_ms:.1f}ms | {probe.detail}"
            )
    return "\n".join(lines)


def format_report_markdown(report: RollbackReport) -> str:
    """Formatea el reporte en tabla Markdown auditable."""
    header = (
        "| Fase | Revisión esperada | Commit observado | "
        "Endpoint | HTTP | Estado | Detalle |"
    )
    lines = [
        f"- **Modo:** `{report.mode}`",
        f"- **Fecha (UTC):** `{report.executed_at}`",
        f"- **Resultado global:** `{'passed' if report.passed else 'failed'}`",
        "",
        header,
        "| :--- | :---: | :---: | :--- | :---: | :---: | :--- |",
    ]
    phases = [p for p in (report.candidate, report.rollback) if p is not None]
    for summary in phases:
        for probe in summary.probes:
            state = "passed" if probe.ok else "failed"
            lines.append(
                f"| `{summary.phase}` | `{summary.expected_revision}` | "
                f"`{summary.observed_commit or 'none'}` | `{probe.path}` | "
                f"{probe.status_code} | `{state}` | {probe.detail} |"
            )
    return "\n".join(lines)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Verifica la reversión (rollback) de la API en staging "
            "repitiendo versión, salud y consulta de catálogo (S3-50)."
        )
    )
    parser.add_argument(
        "--mode",
        choices=("probe", "rehearse"),
        default="probe",
        help="Modo de ejecución (probe contra URL o rehearse con worktrees).",
    )
    parser.add_argument(
        "--base-url",
        default="http://127.0.0.1:5000",
        help="URL base del Gateway/API para `--mode probe`.",
    )
    parser.add_argument(
        "--expected-revision",
        default="",
        help="Hash corto esperado tras la reversión en `--mode probe`.",
    )
    parser.add_argument(
        "--candidate-rev",
        default="HEAD",
        help="Referencia Git de la revisión candidata en `--mode rehearse`.",
    )
    parser.add_argument(
        "--previous-rev",
        default="HEAD~1",
        help="Referencia Git de la revisión anterior en `--mode rehearse`.",
    )
    parser.add_argument(
        "--allow-catalog-unavailable",
        action="store_true",
        help="Acepta HTTP 500/502/503 en catálogo si no hay Supabase real.",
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
    requester = UrllibHttpRequester()

    try:
        if args.mode == "probe":
            expected = args.expected_revision.strip()
            if not expected:
                raise ValueError(
                    "Se requiere `--expected-revision` en `--mode probe`."
                )
            summary = verify_revision_endpoints(
                phase="probe",
                base_url=args.base_url,
                expected_revision=expected,
                requester=requester,
                allow_catalog_unavailable=args.allow_catalog_unavailable,
            )
            report = RollbackReport(
                mode="probe",
                executed_at=datetime.now(UTC).isoformat(),
                passed=summary.passed,
                candidate=None,
                rollback=summary,
            )
        else:
            repo_root = Path.cwd().resolve()
            candidate_rev = resolve_git_short_rev(
                args.candidate_rev, repo_root=repo_root
            )
            previous_rev = resolve_git_short_rev(
                args.previous_rev, repo_root=repo_root
            )
            report = rehearse_rollback(
                repo_root=repo_root,
                candidate_revision=candidate_rev,
                previous_revision=previous_rev,
                requester=requester,
                allow_catalog_unavailable=args.allow_catalog_unavailable,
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
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
