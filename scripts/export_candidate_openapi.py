"""Exportador y verificador del contrato OpenAPI candidato para clientes (S3-51).

Genera el archivo OpenAPI JSON del commit candidato desde `apps.api.app.main:app`,
agrega metadatos de trazabilidad (`x-candidate-contract`) y ejemplos curados
de solicitud/respuesta para clientes Web y Móvil sin alterar los esquemas, y
valida compatibilidad hacia atrás mediante `scripts/compare_openapi_contracts.py`.

Uso por CLI:
    python scripts/export_candidate_openapi.py \
        --output contracts/openapi/gateway-candidate.json
    python scripts/export_candidate_openapi.py \
        --check contracts/openapi/gateway-candidate.json
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

DEFAULT_OUTPUT_PATH = Path("contracts/openapi/gateway-candidate.json")
COMPARE_SCRIPT_PATH = Path("scripts/compare_openapi_contracts.py")
COMPATIBILITY_TEST_PATHS: tuple[str, ...] = (
    "apps/api/tests/test_candidate_openapi_contract.py",
    "apps/api/tests/test_openapi_contract_diff.py",
    "apps/api/tests/test_openapi_contracts.py",
    "apps/api/tests/test_openapi_duplicate_routes.py",
)

CLIENT_OPERATION_EXAMPLES: dict[tuple[str, str], dict[str, Any]] = {
    ("/api/v1/version", "get"): {
        "response": {
            "name": "version_candidata",
            "summary": "Identificador del commit desplegado en staging",
            "value": {
                "service": "AquaBloom Sur",
                "version": "v1",
                "commit": "e9994e3",
            },
        },
    },
    ("/api/v1/health", "get"): {
        "response": {
            "name": "salud_operativa",
            "summary": "Gateway y base de datos operativos",
            "value": {
                "service": "AquaBloom Sur",
                "version": "v1",
                "revision": "e9994e3",
                "status": "ok",
                "database": {"status": "ok", "engine": "postgresql"},
            },
        },
    },
    ("/api/v1/lakes", "get"): {
        "response": {
            "name": "catalogo_lagos_paginado",
            "summary": "Listado paginado de lagos monitoreados",
            "value": {
                "data": [
                    {
                        "id": "44444444-4444-4444-8444-444444444444",
                        "name": "Lago Villarrica",
                        "region": "La Araucanía",
                        "status": "active",
                    }
                ],
                "meta": {"total": 1, "page": 1, "page_size": 10},
            },
        },
    },
    ("/api/v1/library/status", "get"): {
        "response": {
            "name": "modulo_biblioteca_habilitado",
            "summary": "Estado de arranque y autorización del módulo de biblioteca",
            "value": {
                "module": "library",
                "status": "ready",
                "enabled": True,
                "environment": "staging",
                "authorization": {
                    "provider": "core_supabase_jwt_rbac",
                    "required_permission": "catalog:read",
                    "authenticated_subject": "11111111-1111-4111-8111-111111111111",
                },
                "routes": [
                    "/api/v1/library/resources",
                    "/api/v1/library/status",
                ],
            },
        },
    },
    ("/api/v1/library/resources", "get"): {
        "response": {
            "name": "listado_biblioteca_autorizado",
            "summary": "Recursos propios y públicos publicados para la organización",
            "value": [
                {
                    "id": "55555555-5555-4555-8555-555555555555",
                    "owner_organization_id": "22222222-2222-4222-8222-222222222222",
                    "title": "Guía de monitoreo del Lago Villarrica",
                    "resource_type": "document",
                    "lake_id": "44444444-4444-4444-8444-444444444444",
                    "visibility": "public",
                    "created_at": "2026-11-28T12:00:00Z",
                    "version": {
                        "id": "66666666-6666-4666-8666-666666666666",
                        "resource_id": "55555555-5555-4555-8555-555555555555",
                        "version": "1.0.0",
                        "status": "published",
                        "author": {
                            "status": "known",
                            "name": "Equipo de monitoreo",
                            "orcid": None,
                        },
                        "license": {
                            "spdx_id": "CC-BY-4.0",
                            "url": "https://creativecommons.org/licenses/by/4.0/",
                        },
                        "source": {
                            "name": "Repositorio AquaBloom Sur",
                            "url": None,
                        },
                        "created_at": "2026-11-28T12:00:00Z",
                    },
                }
            ],
        },
    },
    ("/api/v1/library/resources", "post"): {
        "request": {
            "name": "crear_recurso_borrador",
            "summary": "Alta de un recurso de biblioteca en borrador",
            "value": {
                "title": "Guía de monitoreo del Lago Villarrica",
                "resource_type": "document",
                "lake_id": "44444444-4444-4444-8444-444444444444",
                "visibility": "private",
                "version": "1.0.0",
                "author": {
                    "status": "known",
                    "name": "Equipo de monitoreo",
                },
                "license": {
                    "spdx_id": "CC-BY-4.0",
                    "url": "https://creativecommons.org/licenses/by/4.0/",
                },
                "source": {
                    "name": "Repositorio AquaBloom Sur",
                    "url": None,
                },
            },
        },
        "response": {
            "name": "recurso_creado_borrador",
            "summary": "Recurso y versión inicial draft creados",
            "value": {
                "id": "55555555-5555-4555-8555-555555555555",
                "owner_organization_id": "22222222-2222-4222-8222-222222222222",
                "title": "Guía de monitoreo del Lago Villarrica",
                "resource_type": "document",
                "lake_id": "44444444-4444-4444-8444-444444444444",
                "visibility": "private",
                "created_at": "2026-11-28T12:00:00Z",
                "initial_version": {
                    "id": "66666666-6666-4666-8666-666666666666",
                    "version": "1.0.0",
                    "status": "draft",
                    "created_at": "2026-11-28T12:00:00Z",
                },
            },
        },
    },
    ("/api/v1/library/review-requests/{review_request_id}/decision", "post"): {
        "request": {
            "name": "aprobar_solicitud_revision",
            "summary": "Decisión de aprobación por un revisor autorizado",
            "value": {
                "decision": "approved",
                "reason": "Metadatos, atribución y licencia validados.",
            },
        },
    },
    ("/api/v1/datasets/review", "get"): {
        "response": {
            "name": "revision_datasets_paginada",
            "summary": "Listado paginado de datasets en revisión",
            "value": {
                "items": [],
                "page": 1,
                "page_size": 20,
                "has_more": False,
            },
        },
    },
}


def resolve_git_commit(repo_root: Path | None = None) -> str:
    """Resuelve el hash corto de HEAD o devuelve `'unknown'`."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    return result.stdout.strip() or "unknown"


def _attach_example_to_media(
    media_container: dict[str, Any],
    example_spec: dict[str, Any],
) -> None:
    content = media_container.setdefault("content", {})
    json_media = content.setdefault("application/json", {})
    examples = json_media.setdefault("examples", {})
    examples[example_spec["name"]] = {
        "summary": example_spec["summary"],
        "value": copy.deepcopy(example_spec["value"]),
    }


def _select_success_response_key(responses: dict[str, Any]) -> str | None:
    for code in ("200", "201", "202"):
        if code in responses:
            return code
    for code in sorted(responses):
        if str(code).startswith("2"):
            return str(code)
    return None


def enrich_openapi_with_client_examples(
    raw_spec: dict[str, Any],
    *,
    commit: str,
) -> dict[str, Any]:
    """Clona el esquema OpenAPI, añade trazabilidad y ejemplos sin romper tipos."""
    spec = copy.deepcopy(raw_spec)
    info = spec.setdefault("info", {})
    info["x-candidate-contract"] = {
        "ticket": "S3-51",
        "commit": commit,
        "compatibility_tool": COMPARE_SCRIPT_PATH.as_posix(),
        "compatibility_tests": list(COMPATIBILITY_TEST_PATHS),
        "documented_examples_count": len(CLIENT_OPERATION_EXAMPLES),
    }

    paths = spec.get("paths", {})
    for (route_path, method), example_bundle in CLIENT_OPERATION_EXAMPLES.items():
        path_item = paths.get(route_path)
        if not isinstance(path_item, dict):
            continue
        operation = path_item.get(method)
        if not isinstance(operation, dict):
            continue

        if "request" in example_bundle and isinstance(
            operation.get("requestBody"), dict
        ):
            _attach_example_to_media(
                operation["requestBody"],
                example_bundle["request"],
            )

        if "response" in example_bundle and isinstance(
            operation.get("responses"), dict
        ):
            success_key = _select_success_response_key(operation["responses"])
            if success_key is not None and isinstance(
                operation["responses"][success_key], dict
            ):
                _attach_example_to_media(
                    operation["responses"][success_key],
                    example_bundle["response"],
                )

    return spec


def load_live_gateway_openapi() -> dict[str, Any]:
    """Carga el esquema OpenAPI en vivo desde `apps.api.app.main:app`."""
    repo_root = str(Path(__file__).resolve().parents[1])
    if repo_root not in sys.path:
        sys.path.insert(0, repo_root)
    os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
    os.environ.setdefault("SUPABASE_KEY", "openapi-export-placeholder-key")

    from apps.api.app.main import app

    return app.openapi()


def check_contract_compatibility(
    baseline_spec: dict[str, Any],
    candidate_spec: dict[str, Any],
    *,
    compare_script: Path = COMPARE_SCRIPT_PATH,
) -> tuple[bool, str]:
    """Ejecuta `compare_openapi_contracts.py` entre dos especificaciones JSON."""
    if not compare_script.is_file():
        raise FileNotFoundError(
            f"Comparador OpenAPI no encontrado: '{compare_script}'."
        )

    with tempfile.TemporaryDirectory(prefix="aquabloom-s3-51-") as tmp_dir:
        tmp_path = Path(tmp_dir)
        baseline_file = tmp_path / "baseline.json"
        candidate_file = tmp_path / "candidate.json"
        baseline_file.write_text(
            json.dumps(baseline_spec, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        candidate_file.write_text(
            json.dumps(candidate_spec, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

        result = subprocess.run(
            [
                sys.executable,
                str(compare_script),
                str(baseline_file),
                str(candidate_file),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        output = (result.stdout or result.stderr).strip()
        return result.returncode == 0, output


def validate_published_candidate_spec(
    published_spec: dict[str, Any],
    live_spec: dict[str, Any],
    *,
    compare_script: Path = COMPARE_SCRIPT_PATH,
) -> list[str]:
    """Valida metadatos, ejemplos y compatibilidad hacia atrás del contrato."""
    errors: list[str] = []

    metadata = published_spec.get("info", {}).get("x-candidate-contract")
    if not isinstance(metadata, dict):
        errors.append("Falta `info.x-candidate-contract` en el OpenAPI publicado.")
    else:
        commit_val = str(metadata.get("commit", "")).strip()
        if not commit_val or commit_val == "unknown":
            errors.append(
                "`info.x-candidate-contract.commit` debe registrar un commit válido."
            )
        tests = metadata.get("compatibility_tests")
        if not isinstance(tests, list) or not tests:
            errors.append(
                "`info.x-candidate-contract.compatibility_tests` está vacío."
            )

    paths = published_spec.get("paths", {})
    for (route_path, method), bundle in CLIENT_OPERATION_EXAMPLES.items():
        operation = paths.get(route_path, {}).get(method)
        if not isinstance(operation, dict):
            errors.append(
                f"Operación esperada ausente en contrato publicado: "
                f"{method.upper()} {route_path}"
            )
            continue
        if "request" in bundle:
            req_examples = (
                operation.get("requestBody", {})
                .get("content", {})
                .get("application/json", {})
                .get("examples", {})
            )
            if bundle["request"]["name"] not in req_examples:
                errors.append(
                    f"Falta ejemplo de request en {method.upper()} {route_path}."
                )
        if "response" in bundle:
            responses = operation.get("responses", {})
            success_key = _select_success_response_key(responses)
            resp_examples = (
                responses.get(success_key, {})
                .get("content", {})
                .get("application/json", {})
                .get("examples", {})
                if success_key is not None
                else {}
            )
            if bundle["response"]["name"] not in resp_examples:
                errors.append(
                    f"Falta ejemplo de response en {method.upper()} {route_path}."
                )

    compatible, detail = check_contract_compatibility(
        published_spec,
        live_spec,
        compare_script=compare_script,
    )
    if not compatible:
        errors.append(
            f"Ruptura de compatibilidad respecto al contrato publicado: {detail}"
        )

    return errors


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Exporta o verifica el contrato OpenAPI candidato para clientes "
            "con ejemplos y comprobación de compatibilidad (S3-51)."
        )
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_PATH,
        help="Ruta de salida del JSON OpenAPI candidato.",
    )
    parser.add_argument(
        "--check",
        type=Path,
        default=None,
        help="Verifica un archivo OpenAPI candidato existente sin sobrescribirlo.",
    )
    parser.add_argument(
        "--commit",
        default=None,
        help="Hash corto del commit candidato (por defecto: HEAD).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    try:
        live_spec = load_live_gateway_openapi()
        if args.check is not None:
            if not args.check.is_file():
                raise FileNotFoundError(
                    f"Archivo OpenAPI candidato no encontrado: '{args.check}'."
                )
            published = json.loads(args.check.read_text(encoding="utf-8"))
            errors = validate_published_candidate_spec(published, live_spec)
            if errors:
                for err in errors:
                    print(f"ERROR: {err}", file=sys.stderr)
                return 1
            commit = published["info"]["x-candidate-contract"]["commit"]
            print(
                f"OK: Contrato candidato '{args.check.as_posix()}' "
                f"(commit={commit}, rutas={len(published.get('paths', {}))}) "
                "compatible con la API actual."
            )
            return 0

        commit = args.commit or resolve_git_commit()
        candidate_spec = enrich_openapi_with_client_examples(
            live_spec,
            commit=commit,
        )
        compatible, detail = check_contract_compatibility(
            live_spec,
            candidate_spec,
        )
        if not compatible:
            raise RuntimeError(
                f"El contrato enriquecido rompió compatibilidad: {detail}"
            )

        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(
                candidate_spec,
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
        print(
            f"Exportado: {args.output.as_posix()} "
            f"(commit={commit}, rutas={len(candidate_spec.get('paths', {}))}, "
            f"ejemplos={len(CLIENT_OPERATION_EXAMPLES)})."
        )
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())


