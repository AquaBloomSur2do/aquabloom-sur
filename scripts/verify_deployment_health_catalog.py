"""Verificador reproducible de salud y catálogo post-despliegue sobre HTTPS (S3-74).

Comprueba contra una URL HTTPS desplegada de la revisión candidata:
1. `GET /api/v1/version`: servicio, versión de API y commit desplegado.
2. `GET /api/v1/health/dependencies`: disponibilidad del Gateway y sus dependencias.
3. `GET /api/v1/lakes`: listado paginado del catálogo verificando la presencia
   de Panguipulli (sin inventar datos ni omitir páginas).

Uso por CLI:
    python scripts/verify_deployment_health_catalog.py \
        --base-url https://api.aquabloomsur.cl \
        --expected-commit 349e8b6 \
        --format markdown
"""

from __future__ import annotations

import argparse
import json
import ssl
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlencode, urlsplit

import httpx

DEFAULT_EXPECTED_LAKE = "Panguipulli"
DEFAULT_TIMEOUT_SECONDS = 15.0
DEFAULT_PAGE_LIMIT = 100
MAX_CATALOG_PAGES = 20

VERSION_PATH = "/api/v1/version"
HEALTH_PATH = "/api/v1/health/dependencies"
LAKES_PATH = "/api/v1/lakes"


@dataclass(frozen=True, slots=True)
class HttpResponseData:
    """Respuesta HTTP desacoplada del cliente de red para pruebas deterministas."""

    status_code: int
    body: Any
    headers: dict[str, str]
    duration_seconds: float


@dataclass(frozen=True, slots=True)
class EndpointCheckResult:
    """Resultado individual de una verificación HTTP sobre el despliegue."""

    name: str
    url: str
    status: Literal["passed", "failed"]
    http_status: int | None
    duration_seconds: float
    correlation_id: str | None
    summary: str


@dataclass(frozen=True, slots=True)
class DeploymentVerificationReport:
    """Reporte auditable de salud, versión y catálogo tras el despliegue (S3-74)."""

    ticket: str
    base_url: str
    verified_at: str
    passed: bool
    service: str | None
    api_version: str | None
    deployed_commit: str | None
    expected_commit: str | None
    health_status: str | None
    unhealthy_dependencies: list[str]
    expected_lake: str
    lake_found: bool
    matched_lake_id: str | None
    matched_lake_name: str | None
    matched_lake_region: str | None
    matched_lake_status: str | None
    catalog_total_lakes: int | None
    checks: list[EndpointCheckResult]


class HttpTransport(Protocol):
    """Protocolo de transporte HTTP inyectable para pruebas unitarias."""

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str],
        timeout: float,
    ) -> HttpResponseData:
        """Ejecuta una petición GET y retorna estado, JSON/texto y cabeceras."""


class HttpxTransport:
    """Transporte HTTP real sobre `httpx.Client` con verificación TLS activa."""

    def __init__(self, *, ca_cert: Path | None = None) -> None:
        self._verify: ssl.SSLContext | bool = True
        if ca_cert is not None:
            if not ca_cert.is_file():
                raise ValueError(
                    f"El archivo de certificado CA no existe: {ca_cert}"
                )
            self._verify = ssl.create_default_context(cafile=str(ca_cert))

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str],
        timeout: float,
    ) -> HttpResponseData:
        started = time.perf_counter()
        with httpx.Client(
            verify=self._verify,
            timeout=timeout,
            follow_redirects=False,
        ) as client:
            response = client.get(url, headers=headers)
        elapsed = round(time.perf_counter() - started, 3)

        try:
            parsed_body: Any = response.json()
        except ValueError:
            parsed_body = response.text

        normalized_headers = {
            key.lower(): value for key, value in response.headers.items()
        }
        return HttpResponseData(
            status_code=response.status_code,
            body=parsed_body,
            headers=normalized_headers,
            duration_seconds=elapsed,
        )


def validate_https_base_url(raw_url: str) -> str:
    """Valida que la URL objetivo use estrictamente HTTPS y no incluya secretos."""
    cleaned = raw_url.strip().rstrip("/")
    if not cleaned:
        raise ValueError("La URL base es obligatoria.")

    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https":
        raise ValueError(
            "La verificación post-despliegue exige esquema https:// (RNF-01)."
        )
    if not parsed.netloc:
        raise ValueError("La URL base HTTPS debe incluir un host válido.")
    if parsed.username or parsed.password:
        raise ValueError(
            "La URL base no debe contener credenciales embebidas."
        )
    if parsed.query or parsed.fragment:
        raise ValueError(
            "La URL base no debe incluir parámetros de consulta ni fragmentos."
        )
    return cleaned


def _commit_matches(deployed: str | None, expected: str | None) -> bool:
    if not expected:
        return True
    if not deployed:
        return False
    norm_deployed = deployed.strip().lower()
    norm_expected = expected.strip().lower()
    if norm_deployed == "unknown":
        return False
    return (
        norm_deployed == norm_expected
        or norm_deployed.startswith(norm_expected)
        or norm_expected.startswith(norm_deployed)
    )


def _request_json(
    transport: HttpTransport,
    url: str,
    *,
    timeout: float,
) -> tuple[HttpResponseData | None, str | None, str]:
    correlation_id = f"s3-74-{uuid.uuid4().hex[:12]}"
    headers = {
        "Accept": "application/json",
        "X-Correlation-ID": correlation_id,
    }
    try:
        response = transport.get(url, headers=headers, timeout=timeout)
    except Exception as exc:  # noqa: BLE001
        return None, correlation_id, f"Error de conexión TLS/HTTP: {exc}"

    resp_corr = response.headers.get("x-correlation-id") or correlation_id
    return response, resp_corr, ""


def _check_version(
    base_url: str,
    *,
    transport: HttpTransport,
    expected_commit: str | None,
    timeout: float,
) -> tuple[EndpointCheckResult, str | None, str | None, str | None]:
    url = f"{base_url}{VERSION_PATH}"
    response, corr_id, err = _request_json(transport, url, timeout=timeout)
    if response is None:
        return (
            EndpointCheckResult(
                name="Versión desplegada",
                url=url,
                status="failed",
                http_status=None,
                duration_seconds=0.0,
                correlation_id=corr_id,
                summary=err,
            ),
            None,
            None,
            None,
        )

    if response.status_code != 200 or not isinstance(response.body, dict):
        return (
            EndpointCheckResult(
                name="Versión desplegada",
                url=url,
                status="failed",
                http_status=response.status_code,
                duration_seconds=response.duration_seconds,
                correlation_id=corr_id,
                summary=(
                    f"Respuesta inesperada HTTP {response.status_code} "
                    "al consultar /api/v1/version."
                ),
            ),
            None,
            None,
            None,
        )

    service = _as_clean_str(response.body.get("service"))
    api_version = _as_clean_str(response.body.get("version"))
    commit = _as_clean_str(response.body.get("commit"))

    if not service or not api_version or not commit:
        return (
            EndpointCheckResult(
                name="Versión desplegada",
                url=url,
                status="failed",
                http_status=response.status_code,
                duration_seconds=response.duration_seconds,
                correlation_id=corr_id,
                summary="Faltan campos obligatorios (service, version o commit).",
            ),
            service,
            api_version,
            commit,
        )

    if not _commit_matches(commit, expected_commit):
        return (
            EndpointCheckResult(
                name="Versión desplegada",
                url=url,
                status="failed",
                http_status=response.status_code,
                duration_seconds=response.duration_seconds,
                correlation_id=corr_id,
                summary=(
                    f"Commit desplegado '{commit}' no coincide con el "
                    f"candidato esperado '{expected_commit}'."
                ),
            ),
            service,
            api_version,
            commit,
        )

    return (
        EndpointCheckResult(
            name="Versión desplegada",
            url=url,
            status="passed",
            http_status=response.status_code,
            duration_seconds=response.duration_seconds,
            correlation_id=corr_id,
            summary=f"service={service}, version={api_version}, commit={commit}",
        ),
        service,
        api_version,
        commit,
    )


def _check_health(
    base_url: str,
    *,
    transport: HttpTransport,
    expected_commit: str | None,
    allow_degraded_dependencies: bool,
    timeout: float,
) -> tuple[EndpointCheckResult, str | None, list[str]]:
    url = f"{base_url}{HEALTH_PATH}"
    response, corr_id, err = _request_json(transport, url, timeout=timeout)
    if response is None:
        return (
            EndpointCheckResult(
                name="Salud del Gateway",
                url=url,
                status="failed",
                http_status=None,
                duration_seconds=0.0,
                correlation_id=corr_id,
                summary=err,
            ),
            None,
            [],
        )

    if response.status_code != 200 or not isinstance(response.body, dict):
        return (
            EndpointCheckResult(
                name="Salud del Gateway",
                url=url,
                status="failed",
                http_status=response.status_code,
                duration_seconds=response.duration_seconds,
                correlation_id=corr_id,
                summary=(
                    f"Respuesta inesperada HTTP {response.status_code} "
                    "al consultar /api/v1/health."
                ),
            ),
            None,
            [],
        )

    health_status = _as_clean_str(response.body.get("status"))
    health_commit = _as_clean_str(response.body.get("commit"))
    raw_unhealthy = response.body.get("unhealthy_dependencies")
    unhealthy = (
        [str(item) for item in raw_unhealthy if str(item).strip()]
        if isinstance(raw_unhealthy, list)
        else []
    )
    db_info = response.body.get("database")
    db_status = (
        _as_clean_str(db_info.get("status"))
        if isinstance(db_info, dict)
        else None
    )

    if expected_commit and not _commit_matches(health_commit, expected_commit):
        return (
            EndpointCheckResult(
                name="Salud del Gateway",
                url=url,
                status="failed",
                http_status=response.status_code,
                duration_seconds=response.duration_seconds,
                correlation_id=corr_id,
                summary=(
                    f"Commit en /health ('{health_commit}') no coincide con "
                    f"'{expected_commit}'."
                ),
            ),
            health_status,
            unhealthy,
        )

    is_ok = health_status == "ok"
    is_allowed_degraded = (
        allow_degraded_dependencies
        and health_status == "degraded"
        and "database" not in unhealthy
        and db_status != "error"
    )
    passed = is_ok or is_allowed_degraded
    unhealthy_note = (
        f", unhealthy={','.join(unhealthy)}" if unhealthy else ""
    )
    summary = (
        f"status={health_status or 'unknown'}, "
        f"database={db_status or 'unknown'}{unhealthy_note}"
    )

    return (
        EndpointCheckResult(
            name="Salud del Gateway",
            url=url,
            status="passed" if passed else "failed",
            http_status=response.status_code,
            duration_seconds=response.duration_seconds,
            correlation_id=corr_id,
            summary=summary,
        ),
        health_status,
        unhealthy,
    )


def _check_catalog_for_lake(
    base_url: str,
    *,
    transport: HttpTransport,
    expected_lake: str,
    timeout: float,
) -> tuple[EndpointCheckResult, dict[str, Any] | None, int | None]:
    target_needle = expected_lake.strip().lower()
    total_lakes: int | None = None
    total_duration = 0.0
    last_corr_id: str | None = None
    first_query = urlencode({"page": 1, "limit": DEFAULT_PAGE_LIMIT})
    first_url = f"{base_url}{LAKES_PATH}?{first_query}"
    matched: dict[str, Any] | None = None
    seen_items = 0

    for page in range(1, MAX_CATALOG_PAGES + 1):
        query = urlencode({"page": page, "limit": DEFAULT_PAGE_LIMIT})
        url = f"{base_url}{LAKES_PATH}?{query}"
        response, corr_id, err = _request_json(transport, url, timeout=timeout)
        last_corr_id = corr_id

        if response is None:
            return (
                EndpointCheckResult(
                    name=f"Catálogo de lagos ({expected_lake})",
                    url=url,
                    status="failed",
                    http_status=None,
                    duration_seconds=round(total_duration, 3),
                    correlation_id=last_corr_id,
                    summary=err,
                ),
                None,
                total_lakes,
            )

        total_duration += response.duration_seconds
        if response.status_code != 200 or not isinstance(response.body, dict):
            return (
                EndpointCheckResult(
                    name=f"Catálogo de lagos ({expected_lake})",
                    url=url,
                    status="failed",
                    http_status=response.status_code,
                    duration_seconds=round(total_duration, 3),
                    correlation_id=last_corr_id,
                    summary=(
                        f"Respuesta inesperada HTTP {response.status_code} "
                        f"al consultar {LAKES_PATH}."
                    ),
                ),
                None,
                total_lakes,
            )

        items = response.body.get("items")
        if not isinstance(items, list):
            return (
                EndpointCheckResult(
                    name=f"Catálogo de lagos ({expected_lake})",
                    url=url,
                    status="failed",
                    http_status=response.status_code,
                    duration_seconds=round(total_duration, 3),
                    correlation_id=last_corr_id,
                    summary="El payload de /api/v1/lakes no contiene lista 'items'.",
                ),
                None,
                total_lakes,
            )

        raw_total = response.body.get("total")
        if isinstance(raw_total, int) and raw_total >= 0:
            total_lakes = raw_total
        seen_items += len(items)

        for item in items:
            if not isinstance(item, dict):
                continue
            name = _as_clean_str(item.get("name"))
            if name and target_needle in name.lower():
                matched = item
                break

        if matched is not None or not items:
            break
        if total_lakes is not None and seen_items >= total_lakes:
            break

    if matched is None:
        return (
            EndpointCheckResult(
                name=f"Catálogo de lagos ({expected_lake})",
                url=first_url,
                status="failed",
                http_status=200,
                duration_seconds=round(total_duration, 3),
                correlation_id=last_corr_id,
                summary=(
                    f"No se encontró '{expected_lake}' entre los "
                    f"{total_lakes if total_lakes is not None else seen_items} "
                    "lagos listados."
                ),
            ),
            None,
            total_lakes if total_lakes is not None else seen_items,
        )

    matched_name = _as_clean_str(matched.get("name"))
    matched_id = _as_clean_str(matched.get("id"))
    matched_region = _as_clean_str(matched.get("region"))
    matched_status = _as_clean_str(matched.get("status"))
    reported_total = total_lakes if total_lakes is not None else seen_items

    return (
        EndpointCheckResult(
            name=f"Catálogo de lagos ({expected_lake})",
            url=first_url,
            status="passed",
            http_status=200,
            duration_seconds=round(total_duration, 3),
            correlation_id=last_corr_id,
            summary=(
                f"Encontrado '{matched_name}' (id={matched_id}, "
                f"region={matched_region}, status={matched_status}) "
                f"de {reported_total} lago(s)."
            ),
        ),
        matched,
        reported_total,
    )


def _as_clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def verify_deployment(
    raw_base_url: str,
    *,
    transport: HttpTransport,
    expected_commit: str | None = None,
    expected_lake: str = DEFAULT_EXPECTED_LAKE,
    allow_degraded_dependencies: bool = False,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
) -> DeploymentVerificationReport:
    """Ejecuta la batería post-despliegue de versión, salud y catálogo sobre HTTPS."""
    base_url = validate_https_base_url(raw_base_url)

    version_check, service, api_version, deployed_commit = _check_version(
        base_url,
        transport=transport,
        expected_commit=expected_commit,
        timeout=timeout,
    )
    health_check, health_status, unhealthy_deps = _check_health(
        base_url,
        transport=transport,
        expected_commit=expected_commit,
        allow_degraded_dependencies=allow_degraded_dependencies,
        timeout=timeout,
    )
    catalog_check, matched_lake, total_lakes = _check_catalog_for_lake(
        base_url,
        transport=transport,
        expected_lake=expected_lake,
        timeout=timeout,
    )

    checks = [version_check, health_check, catalog_check]
    passed = all(check.status == "passed" for check in checks)

    return DeploymentVerificationReport(
        ticket="S3-74",
        base_url=base_url,
        verified_at=datetime.now(UTC).isoformat(),
        passed=passed,
        service=service,
        api_version=api_version,
        deployed_commit=deployed_commit,
        expected_commit=expected_commit,
        health_status=health_status,
        unhealthy_dependencies=unhealthy_deps,
        expected_lake=expected_lake,
        lake_found=matched_lake is not None,
        matched_lake_id=_as_clean_str(matched_lake.get("id"))
        if matched_lake
        else None,
        matched_lake_name=_as_clean_str(matched_lake.get("name"))
        if matched_lake
        else None,
        matched_lake_region=_as_clean_str(matched_lake.get("region"))
        if matched_lake
        else None,
        matched_lake_status=_as_clean_str(matched_lake.get("status"))
        if matched_lake
        else None,
        catalog_total_lakes=total_lakes,
        checks=checks,
    )


def format_report_text(report: DeploymentVerificationReport) -> str:
    """Formatea el reporte post-despliegue para consola."""
    lines = [
        (
            f"Verificación post-despliegue ({report.ticket}) | "
            f"url={report.base_url} | resultado={'OK' if report.passed else 'FAILED'}"
        ),
        f"Fecha (UTC): {report.verified_at}",
        (
            f"Versión: {report.api_version or 'unknown'} | "
            f"Commit desplegado: {report.deployed_commit or 'unknown'}"
        ),
        (
            f"Catálogo ({report.expected_lake}): "
            f"{report.matched_lake_name or 'NO ENCONTRADO'}"
        ),
    ]
    for check in report.checks:
        lines.append(
            f"- [{check.status.upper()}] {check.name} "
            f"(HTTP {check.http_status}, {check.duration_seconds:.3f}s, "
            f"corr={check.correlation_id}): {check.summary}"
        )
    return "\n".join(lines)


def format_report_markdown(report: DeploymentVerificationReport) -> str:
    """Formatea el reporte post-despliegue como tabla Markdown auditable."""
    service_label = report.service or "unknown"
    version_label = report.api_version or "unknown"
    lines = [
        f"- **URL comprobada:** `{report.base_url}`",
        f"- **Fecha de verificación (UTC):** `{report.verified_at}`",
        f"- **Servicio / Versión:** `{service_label}` (`{version_label}`)",
        f"- **Commit desplegado:** `{report.deployed_commit or 'unknown'}`",
        f"- **Resultado global:** `{'passed' if report.passed else 'failed'}`",
        (
            f"- **Lago verificado ({report.expected_lake}):** "
            f"`{report.matched_lake_name or 'No encontrado'}`"
        ),
        "",
        "| Verificación | URL | HTTP | Estado | Duración | Correlación | Resumen |",
        "| :--- | :--- | :---: | :---: | ---: | :--- | :--- |",
    ]
    for check in report.checks:
        safe_summary = check.summary.replace("|", "\\|")
        http_label = str(check.http_status) if check.http_status is not None else "N/A"
        lines.append(
            f"| {check.name} | `{check.url}` | `{http_label}` | "
            f"`{check.status}` | {check.duration_seconds:.3f}s | "
            f"`{check.correlation_id or 'N/A'}` | {safe_summary} |"
        )
    return "\n".join(lines)


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Verifica por HTTPS la versión desplegada, salud y presencia de "
            "Panguipulli en el catálogo tras el despliegue (S3-74)."
        )
    )
    parser.add_argument(
        "--base-url",
        required=True,
        help="URL base HTTPS del Gateway desplegado (sin barra final).",
    )
    parser.add_argument(
        "--expected-commit",
        default=None,
        help="Commit candidato esperado (corto o completo) para validar versión.",
    )
    parser.add_argument(
        "--expected-lake",
        default=DEFAULT_EXPECTED_LAKE,
        help="Nombre de lago a confirmar en el catálogo (por defecto: Panguipulli).",
    )
    parser.add_argument(
        "--ca-cert",
        type=Path,
        default=None,
        help="Ruta opcional a certificado CA PEM para validar TLS en staging local.",
    )
    parser.add_argument(
        "--allow-degraded-dependencies",
        action="store_true",
        help=(
            "Permite status='degraded' en /health solo si 'database' está operativa "
            "(útil cuando microservicios auxiliares están fuera de línea)."
        ),
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help="Tiempo máximo en segundos por solicitud HTTP.",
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
        transport = HttpxTransport(ca_cert=args.ca_cert)
        report = verify_deployment(
            args.base_url,
            transport=transport,
            expected_commit=args.expected_commit,
            expected_lake=args.expected_lake,
            allow_degraded_dependencies=args.allow_degraded_dependencies,
            timeout=args.timeout,
        )
    except ValueError as exc:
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


