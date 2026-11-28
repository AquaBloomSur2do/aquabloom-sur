"""Comparador local de contratos OpenAPI entre revisiones (S3-26).

Detecta cambios incompatibles (breaking changes) entre una especificación
OpenAPI base (`baseline`) y una revisión candidata (`candidate`), permitiendo
únicamente evolución aditiva compatible hacia atrás.

Uso por CLI:
    python scripts/compare_openapi_contracts.py baseline.json candidate.json
    python scripts/compare_openapi_contracts.py \
        baseline.json candidate.json --format json
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

HTTP_METHODS: frozenset[str] = frozenset(
    {"get", "post", "put", "patch", "delete", "options", "head", "trace"}
)


@dataclass(frozen=True, slots=True)
class ContractBreakingChange:
    """Representa una ruptura de contrato detectada entre baseline y candidate."""

    code: str
    location: str
    message: str


def _resolve_schema(
    schema: Any,
    root_spec: dict[str, Any],
    seen_refs: set[str] | None = None,
) -> tuple[dict[str, Any], str | None]:
    """Resuelve referencias internas `#/...` y combina `allOf` evitando ciclos."""
    if not isinstance(schema, dict):
        return {}, None

    visited = seen_refs if seen_refs is not None else set()
    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        if ref in visited:
            return {}, ref

        target: Any = root_spec
        for part in ref[2:].split("/"):
            unescaped = part.replace("~1", "/").replace("~0", "~")
            if isinstance(target, dict) and unescaped in target:
                target = target[unescaped]
            else:
                return {}, ref

        if not isinstance(target, dict):
            return {}, ref

        resolved, _ = _resolve_schema(target, root_spec, visited | {ref})
        return resolved, ref

    all_of = schema.get("allOf")
    if isinstance(all_of, list):
        merged: dict[str, Any] = {
            key: value for key, value in schema.items() if key != "allOf"
        }
        merged_props: dict[str, Any] = dict(merged.get("properties") or {})
        merged_required: list[str] = list(merged.get("required") or [])
        for part_schema in all_of:
            resolved_part, _ = _resolve_schema(part_schema, root_spec, visited)
            if isinstance(resolved_part.get("properties"), dict):
                merged_props.update(resolved_part["properties"])
            if isinstance(resolved_part.get("required"), list):
                for req in resolved_part["required"]:
                    if isinstance(req, str) and req not in merged_required:
                        merged_required.append(req)
            if "type" not in merged and "type" in resolved_part:
                merged["type"] = resolved_part["type"]
        if merged_props:
            merged["properties"] = merged_props
        if merged_required:
            merged["required"] = merged_required
        return merged, None

    return schema, None


def _extract_type_signature(
    schema: dict[str, Any],
    root_spec: dict[str, Any],
) -> frozenset[str] | None:
    """Normaliza el tipo OpenAPI 3.0/3.1 a un conjunto comparable."""
    resolved, _ = _resolve_schema(schema, root_spec)
    if not resolved:
        return None

    types: set[str] = set()
    raw_type = resolved.get("type")
    if isinstance(raw_type, str):
        types.add(raw_type)
    elif isinstance(raw_type, list):
        types.update(item for item in raw_type if isinstance(item, str))

    if resolved.get("nullable") is True:
        types.add("null")

    for combinator in ("anyOf", "oneOf"):
        variants = resolved.get(combinator)
        if isinstance(variants, list):
            for variant in variants:
                sub_types = _extract_type_signature(variant, root_spec)
                if sub_types:
                    types.update(sub_types)

    return frozenset(types) if types else None


def _compare_schemas(
    baseline_schema: dict[str, Any],
    candidate_schema: dict[str, Any],
    *,
    baseline_root: dict[str, Any],
    candidate_root: dict[str, Any],
    location: str,
    context: str,
    changes: list[ContractBreakingChange],
    visited_refs: set[tuple[str | None, str | None, str]],
) -> None:
    """Compara recursivamente dos esquemas OpenAPI detectando rupturas."""
    base_resolved, base_ref = _resolve_schema(baseline_schema, baseline_root)
    cand_resolved, cand_ref = _resolve_schema(candidate_schema, candidate_root)

    ref_key = (base_ref, cand_ref, context)
    if (base_ref is not None or cand_ref is not None) and ref_key in visited_refs:
        return
    if base_ref is not None or cand_ref is not None:
        visited_refs = visited_refs | {ref_key}

    base_types = _extract_type_signature(base_resolved, baseline_root)
    cand_types = _extract_type_signature(cand_resolved, candidate_root)
    if base_types is not None and cand_types is not None and base_types != cand_types:
        changes.append(
            ContractBreakingChange(
                code="PROPERTY_TYPE_CHANGED",
                location=location,
                message=(
                    f"El tipo cambió de {sorted(base_types)} a {sorted(cand_types)}."
                ),
            )
        )
        return

    base_enum = base_resolved.get("enum")
    cand_enum = cand_resolved.get("enum")
    if isinstance(base_enum, list) and isinstance(cand_enum, list):
        removed_values = [value for value in base_enum if value not in cand_enum]
        for value in removed_values:
            changes.append(
                ContractBreakingChange(
                    code="ENUM_VALUE_REMOVED",
                    location=location,
                    message=f"Se eliminó el valor permitido {value!r} del enum.",
                )
            )

    base_required = {
        item for item in base_resolved.get("required", []) if isinstance(item, str)
    }
    cand_required = {
        item for item in cand_resolved.get("required", []) if isinstance(item, str)
    }

    base_props = base_resolved.get("properties")
    cand_props = cand_resolved.get("properties")
    base_props_dict = base_props if isinstance(base_props, dict) else {}
    cand_props_dict = cand_props if isinstance(cand_props, dict) else {}

    for field_name in sorted(base_required - cand_required):
        changes.append(
            ContractBreakingChange(
                code="REQUIRED_FIELD_REMOVED",
                location=f"{location}.required.{field_name}",
                message=(
                    f"Desapareció la propiedad requerida '{field_name}' "
                    f"en '{location}'."
                ),
            )
        )

    if context == "request":
        for field_name in sorted(cand_required - base_required):
            changes.append(
                ContractBreakingChange(
                    code="REQUEST_REQUIRED_FIELD_ADDED",
                    location=f"{location}.required.{field_name}",
                    message=(
                        f"Se agregó el campo requerido '{field_name}' en la "
                        f"solicitud '{location}'."
                    ),
                )
            )

    for prop_name in sorted(base_props_dict):
        prop_location = f"{location}.properties.{prop_name}"
        if prop_name not in cand_props_dict:
            changes.append(
                ContractBreakingChange(
                    code="PROPERTY_REMOVED",
                    location=prop_location,
                    message=(
                        f"Se eliminó la propiedad '{prop_name}' en '{location}'."
                    ),
                )
            )
            continue

        _compare_schemas(
            base_props_dict[prop_name],
            cand_props_dict[prop_name],
            baseline_root=baseline_root,
            candidate_root=candidate_root,
            location=prop_location,
            context=context,
            changes=changes,
            visited_refs=visited_refs,
        )

    base_items = base_resolved.get("items")
    cand_items = cand_resolved.get("items")
    if isinstance(base_items, dict) and isinstance(cand_items, dict):
        _compare_schemas(
            base_items,
            cand_items,
            baseline_root=baseline_root,
            candidate_root=candidate_root,
            location=f"{location}.items",
            context=context,
            changes=changes,
            visited_refs=visited_refs,
        )


def _collect_parameters(
    path_item: dict[str, Any],
    operation: dict[str, Any],
    root_spec: dict[str, Any],
) -> dict[tuple[str, str], dict[str, Any]]:
    """Combina parámetros a nivel de ruta y de operación por clave (name, in)."""
    collected: dict[tuple[str, str], dict[str, Any]] = {}
    for container in (path_item, operation):
        raw_params = container.get("parameters")
        if not isinstance(raw_params, list):
            continue
        for raw_param in raw_params:
            resolved, _ = _resolve_schema(raw_param, root_spec)
            name = resolved.get("name")
            location_in = resolved.get("in")
            if isinstance(name, str) and isinstance(location_in, str):
                collected[(name, location_in)] = resolved
    return collected


def _compare_parameters(
    baseline_path_item: dict[str, Any],
    baseline_operation: dict[str, Any],
    candidate_path_item: dict[str, Any],
    candidate_operation: dict[str, Any],
    *,
    baseline_root: dict[str, Any],
    candidate_root: dict[str, Any],
    operation_loc: str,
    changes: list[ContractBreakingChange],
) -> None:
    base_params = _collect_parameters(
        baseline_path_item, baseline_operation, baseline_root
    )
    cand_params = _collect_parameters(
        candidate_path_item, candidate_operation, candidate_root
    )

    for key in sorted(base_params):
        name, location_in = key
        param_loc = f"{operation_loc}.parameters[{location_in}:{name}]"
        if key not in cand_params:
            changes.append(
                ContractBreakingChange(
                    code="PARAMETER_REMOVED",
                    location=param_loc,
                    message=(
                        f"Se eliminó el parámetro '{name}' ({location_in}) "
                        f"en '{operation_loc}'."
                    ),
                )
            )
            continue

        base_required = bool(base_params[key].get("required", False))
        cand_required = bool(cand_params[key].get("required", False))
        if not base_required and cand_required:
            changes.append(
                ContractBreakingChange(
                    code="PARAMETER_MADE_REQUIRED",
                    location=param_loc,
                    message=(
                        f"El parámetro opcional '{name}' ({location_in}) pasó "
                        f"a ser obligatorio en '{operation_loc}'."
                    ),
                )
            )

        base_schema = base_params[key].get("schema")
        cand_schema = cand_params[key].get("schema")
        if isinstance(base_schema, dict) and isinstance(cand_schema, dict):
            _compare_schemas(
                base_schema,
                cand_schema,
                baseline_root=baseline_root,
                candidate_root=candidate_root,
                location=f"{param_loc}.schema",
                context="request",
                changes=changes,
                visited_refs=set(),
            )

    for key in sorted(cand_params.keys() - base_params.keys()):
        name, location_in = key
        if bool(cand_params[key].get("required", False)):
            changes.append(
                ContractBreakingChange(
                    code="REQUIRED_PARAMETER_ADDED",
                    location=f"{operation_loc}.parameters[{location_in}:{name}]",
                    message=(
                        f"Se agregó un nuevo parámetro obligatorio '{name}' "
                        f"({location_in}) en '{operation_loc}'."
                    ),
                )
            )


def _compare_content_schemas(
    baseline_content: Any,
    candidate_content: Any,
    *,
    baseline_root: dict[str, Any],
    candidate_root: dict[str, Any],
    location: str,
    context: str,
    changes: list[ContractBreakingChange],
) -> None:
    if not isinstance(baseline_content, dict):
        return
    cand_content_dict = candidate_content if isinstance(candidate_content, dict) else {}

    for media_type in sorted(baseline_content):
        media_loc = f"{location}.content[{media_type}]"
        if media_type not in cand_content_dict:
            changes.append(
                ContractBreakingChange(
                    code="MEDIA_TYPE_REMOVED",
                    location=media_loc,
                    message=(
                        f"Se eliminó el tipo de contenido '{media_type}' "
                        f"en '{location}'."
                    ),
                )
            )
            continue

        base_media = baseline_content[media_type]
        cand_media = cand_content_dict[media_type]
        if not isinstance(base_media, dict) or not isinstance(cand_media, dict):
            continue

        base_schema = base_media.get("schema")
        cand_schema = cand_media.get("schema")
        if isinstance(base_schema, dict) and isinstance(cand_schema, dict):
            _compare_schemas(
                base_schema,
                cand_schema,
                baseline_root=baseline_root,
                candidate_root=candidate_root,
                location=f"{media_loc}.schema",
                context=context,
                changes=changes,
                visited_refs=set(),
            )


def _compare_component_schemas(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    changes: list[ContractBreakingChange],
) -> None:
    base_schemas = baseline.get("components", {}).get("schemas", {})
    cand_schemas = candidate.get("components", {}).get("schemas", {})
    if not isinstance(base_schemas, dict):
        return
    cand_schemas_dict = cand_schemas if isinstance(cand_schemas, dict) else {}

    for schema_name in sorted(base_schemas):
        schema_loc = f"components.schemas.{schema_name}"
        if schema_name not in cand_schemas_dict:
            changes.append(
                ContractBreakingChange(
                    code="SCHEMA_REMOVED",
                    location=schema_loc,
                    message=f"Se eliminó el esquema '{schema_name}'.",
                )
            )
            continue

        _compare_schemas(
            base_schemas[schema_name],
            cand_schemas_dict[schema_name],
            baseline_root=baseline,
            candidate_root=candidate,
            location=schema_loc,
            context="component",
            changes=changes,
            visited_refs=set(),
        )


def _compare_paths(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    changes: list[ContractBreakingChange],
) -> None:
    base_paths = baseline.get("paths", {})
    cand_paths = candidate.get("paths", {})
    if not isinstance(base_paths, dict):
        return
    cand_paths_dict = cand_paths if isinstance(cand_paths, dict) else {}

    for path in sorted(base_paths):
        if path not in cand_paths_dict:
            changes.append(
                ContractBreakingChange(
                    code="PATH_REMOVED",
                    location=f"paths.{path}",
                    message=f"Se eliminó la ruta '{path}'.",
                )
            )
            continue

        base_path_item = base_paths[path]
        cand_path_item = cand_paths_dict[path]
        if not isinstance(base_path_item, dict) or not isinstance(cand_path_item, dict):
            continue

        base_methods = {
            method.lower(): op
            for method, op in base_path_item.items()
            if method.lower() in HTTP_METHODS and isinstance(op, dict)
        }
        cand_methods = {
            method.lower(): op
            for method, op in cand_path_item.items()
            if method.lower() in HTTP_METHODS and isinstance(op, dict)
        }

        for method in sorted(base_methods):
            op_loc = f"{method.upper()} {path}"
            if method not in cand_methods:
                changes.append(
                    ContractBreakingChange(
                        code="METHOD_REMOVED",
                        location=op_loc,
                        message=(
                            f"Se eliminó el método '{method.upper()}' "
                            f"en la ruta '{path}'."
                        ),
                    )
                )
                continue

            base_op = base_methods[method]
            cand_op = cand_methods[method]

            _compare_parameters(
                base_path_item,
                base_op,
                cand_path_item,
                cand_op,
                baseline_root=baseline,
                candidate_root=candidate,
                operation_loc=op_loc,
                changes=changes,
            )

            base_req_body = base_op.get("requestBody")
            cand_req_body = cand_op.get("requestBody")
            if isinstance(base_req_body, dict):
                if not isinstance(cand_req_body, dict):
                    changes.append(
                        ContractBreakingChange(
                            code="REQUEST_BODY_REMOVED",
                            location=f"{op_loc}.requestBody",
                            message=f"Se eliminó el requestBody en '{op_loc}'.",
                        )
                    )
                else:
                    if not base_req_body.get("required") and cand_req_body.get(
                        "required"
                    ):
                        changes.append(
                            ContractBreakingChange(
                                code="REQUEST_BODY_MADE_REQUIRED",
                                location=f"{op_loc}.requestBody",
                                message=(
                                    f"El requestBody de '{op_loc}' pasó a ser "
                                    "obligatorio."
                                ),
                            )
                        )
                    _compare_content_schemas(
                        base_req_body.get("content"),
                        cand_req_body.get("content"),
                        baseline_root=baseline,
                        candidate_root=candidate,
                        location=f"{op_loc}.requestBody",
                        context="request",
                        changes=changes,
                    )
            elif isinstance(cand_req_body, dict) and cand_req_body.get("required"):
                changes.append(
                    ContractBreakingChange(
                        code="REQUEST_BODY_MADE_REQUIRED",
                        location=f"{op_loc}.requestBody",
                        message=(
                            f"Se agregó un requestBody obligatorio en '{op_loc}'."
                        ),
                    )
                )

            base_responses = base_op.get("responses", {})
            cand_responses = cand_op.get("responses", {})
            if isinstance(base_responses, dict):
                cand_resp_dict = (
                    cand_responses if isinstance(cand_responses, dict) else {}
                )
                for status_code in sorted(base_responses):
                    resp_loc = f"{op_loc}.responses.{status_code}"
                    if status_code not in cand_resp_dict:
                        changes.append(
                            ContractBreakingChange(
                                code="RESPONSE_STATUS_REMOVED",
                                location=resp_loc,
                                message=(
                                    f"Se eliminó el código de respuesta "
                                    f"'{status_code}' en '{op_loc}'."
                                ),
                            )
                        )
                        continue

                    base_resp = base_responses[status_code]
                    cand_resp = cand_resp_dict[status_code]
                    if isinstance(base_resp, dict) and isinstance(cand_resp, dict):
                        _compare_content_schemas(
                            base_resp.get("content"),
                            cand_resp.get("content"),
                            baseline_root=baseline,
                            candidate_root=candidate,
                            location=resp_loc,
                            context="response",
                            changes=changes,
                        )


def compare_openapi_contracts(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
) -> list[ContractBreakingChange]:
    """Compara dos especificaciones OpenAPI y devuelve los cambios incompatibles."""
    if not isinstance(baseline, dict) or not isinstance(candidate, dict):
        raise TypeError("baseline y candidate deben ser diccionarios OpenAPI válidos.")

    changes: list[ContractBreakingChange] = []
    _compare_paths(baseline, candidate, changes)
    _compare_component_schemas(baseline, candidate, changes)

    deduplicated: list[ContractBreakingChange] = []
    seen: set[ContractBreakingChange] = set()
    for change in changes:
        if change not in seen:
            seen.add(change)
            deduplicated.append(change)
    return deduplicated


def load_openapi_file(path: Path) -> dict[str, Any]:
    """Carga un archivo OpenAPI en formato JSON (o YAML si PyYAML está instalado)."""
    raw_text = path.read_text(encoding="utf-8")
    suffix = path.suffix.lower()
    if suffix in {".yaml", ".yml"}:
        try:
            import yaml
        except ImportError as exc:
            raise RuntimeError(
                "Se requiere PyYAML para leer archivos .yaml/.yml; usa formato .json."
            ) from exc
        loaded = yaml.safe_load(raw_text)
    else:
        loaded = json.loads(raw_text)

    if not isinstance(loaded, dict):
        raise TypeError(f"El archivo '{path}' no contiene un objeto OpenAPI válido.")
    return loaded


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Compara dos contratos OpenAPI (baseline vs candidate) y reporta "
            "cambios incompatibles."
        )
    )
    parser.add_argument(
        "baseline",
        type=Path,
        help="Ruta al archivo OpenAPI base (revisión anterior).",
    )
    parser.add_argument(
        "candidate",
        type=Path,
        help="Ruta al archivo OpenAPI candidato (revisión nueva).",
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Formato de salida del reporte (por defecto: text).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    try:
        baseline = load_openapi_file(args.baseline)
        candidate = load_openapi_file(args.candidate)
        breaking_changes = compare_openapi_contracts(baseline, candidate)
    except (OSError, ValueError, RuntimeError, TypeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        payload = {
            "compatible": not breaking_changes,
            "breaking_change_count": len(breaking_changes),
            "breaking_changes": [asdict(item) for item in breaking_changes],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif not breaking_changes:
        print("OK: Sin cambios incompatibles detectados entre revisiones OpenAPI.")
    else:
        print(
            f"ERROR: Se detectaron {len(breaking_changes)} cambios incompatibles "
            "en el contrato OpenAPI:"
        )
        for item in breaking_changes:
            print(f" - [{item.code}] {item.location}: {item.message}")

    return 1 if breaking_changes else 0


if __name__ == "__main__":
    raise SystemExit(main())


