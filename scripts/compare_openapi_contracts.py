"""Comparador local de contratos OpenAPI entre revisiones (S3-26).

Detecta cambios incompatibles (breaking changes) entre una especificación
OpenAPI base (`baseline`) y una revisión candidata (`candidate`), permitiendo
únicamente evolución aditiva compatible hacia atrás (reglas de S3-13).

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
RefVisitKey = tuple[str | None, str | None, str]


@dataclass(frozen=True, slots=True)
class ContractBreakingChange:
    """Representa una ruptura de contrato detectada entre baseline y candidate."""

    code: str
    location: str
    message: str


def _resolve_json_pointer(
    ref: str,
    root_spec: dict[str, Any],
) -> dict[str, Any] | None:
    """Resuelve un puntero JSON interno `#/...` sobre la raíz OpenAPI."""
    if not ref.startswith("#/"):
        return None
    target: Any = root_spec
    for part in ref[2:].split("/"):
        unescaped = part.replace("~1", "/").replace("~0", "~")
        if isinstance(target, dict) and unescaped in target:
            target = target[unescaped]
        else:
            return None
    return target if isinstance(target, dict) else None


def _is_null_only_schema(schema: dict[str, Any]) -> bool:
    """Indica si un esquema representa exclusivamente el tipo `null`."""
    return schema.get("type") == "null" and not any(
        key in schema for key in ("properties", "required", "items", "enum")
    )


def _merge_schema_fields(
    target: dict[str, Any],
    source: dict[str, Any],
    *,
    include_required: bool = True,
) -> None:
    """Combina `properties`, `required`, `enum`, `items` y `type` en `target`."""
    src_props = source.get("properties")
    if isinstance(src_props, dict):
        merged_props = dict(target.get("properties") or {})
        merged_props.update(src_props)
        target["properties"] = merged_props

    if include_required:
        src_required = source.get("required")
        if isinstance(src_required, list):
            merged_required = list(target.get("required") or [])
            for item in src_required:
                if isinstance(item, str) and item not in merged_required:
                    merged_required.append(item)
            target["required"] = merged_required

    if "items" not in target and isinstance(source.get("items"), dict):
        target["items"] = source["items"]
    if "enum" not in target and isinstance(source.get("enum"), list):
        target["enum"] = list(source["enum"])
    if "type" not in target and "type" in source:
        target["type"] = source["type"]


def _merge_union_variants(
    merged: dict[str, Any],
    variants: list[Any],
    root_spec: dict[str, Any],
    seen_refs: frozenset[str],
) -> None:
    """Integra propiedades y campos requeridos comunes de `anyOf` / `oneOf`."""
    resolved_variants = [
        _resolve_schema(variant, root_spec, seen_refs)[0]
        for variant in variants
    ]
    non_null = [
        variant
        for variant in resolved_variants
        if variant and not _is_null_only_schema(variant)
    ]
    if len(non_null) == 1:
        _merge_schema_fields(merged, non_null[0], include_required=True)
        return
    if len(non_null) <= 1:
        return

    for variant in non_null:
        _merge_schema_fields(merged, variant, include_required=False)
    required_sets = [
        {item for item in variant.get("required", []) if isinstance(item, str)}
        for variant in non_null
        if isinstance(variant.get("properties"), dict)
        or isinstance(variant.get("required"), list)
    ]
    if required_sets:
        existing = list(merged.get("required") or [])
        for item in sorted(set.intersection(*required_sets)):
            if item not in existing:
                existing.append(item)
        if existing:
            merged["required"] = existing


def _resolve_schema(
    schema: Any,
    root_spec: dict[str, Any],
    seen_refs: frozenset[str] = frozenset(),
) -> tuple[dict[str, Any], str | None]:
    """Resuelve `$ref` internos y combina `allOf` / `anyOf` / `oneOf` sin ciclos."""
    if not isinstance(schema, dict):
        return {}, None

    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        if ref in seen_refs:
            return {}, ref
        target = _resolve_json_pointer(ref, root_spec)
        if target is None:
            return {}, ref
        resolved, _ = _resolve_schema(target, root_spec, seen_refs | {ref})
        return resolved, ref

    merged: dict[str, Any] = dict(schema)

    all_of = schema.get("allOf")
    if isinstance(all_of, list):
        merged.pop("allOf", None)
        for part_schema in all_of:
            resolved_part, _ = _resolve_schema(part_schema, root_spec, seen_refs)
            _merge_schema_fields(merged, resolved_part, include_required=True)

    for combinator in ("anyOf", "oneOf"):
        variants = schema.get(combinator)
        if isinstance(variants, list):
            _merge_union_variants(merged, variants, root_spec, seen_refs)

    return merged, None


def _extract_type_signature(
    schema: dict[str, Any],
    root_spec: dict[str, Any],
    seen_refs: frozenset[str] = frozenset(),
) -> frozenset[str] | None:
    """Normaliza el tipo OpenAPI 3.0/3.1 a un conjunto comparable."""
    if not isinstance(schema, dict):
        return None

    ref = schema.get("$ref")
    if isinstance(ref, str) and ref.startswith("#/"):
        if ref in seen_refs:
            return None
        target = _resolve_json_pointer(ref, root_spec)
        if target is None:
            return None
        return _extract_type_signature(target, root_spec, seen_refs | {ref})

    types: set[str] = set()
    raw_type = schema.get("type")
    if isinstance(raw_type, str):
        types.add(raw_type)
    elif isinstance(raw_type, list):
        types.update(item for item in raw_type if isinstance(item, str))

    if schema.get("nullable") is True:
        types.add("null")

    for combinator in ("anyOf", "oneOf", "allOf"):
        variants = schema.get(combinator)
        if isinstance(variants, list):
            for variant in variants:
                sub_types = _extract_type_signature(
                    variant, root_spec, seen_refs
                )
                if sub_types:
                    types.update(sub_types)

    return frozenset(types) if types else None


def _compare_enum_and_required(
    base_resolved: dict[str, Any],
    cand_resolved: dict[str, Any],
    *,
    location: str,
    context: str,
    changes: list[ContractBreakingChange],
) -> None:
    """Compara valores permitidos de `enum` y campos de `required`."""
    base_enum = base_resolved.get("enum")
    cand_enum = cand_resolved.get("enum")
    if isinstance(base_enum, list) and isinstance(cand_enum, list):
        for value in base_enum:
            if value not in cand_enum:
                changes.append(
                    ContractBreakingChange(
                        code="ENUM_VALUE_REMOVED",
                        location=location,
                        message=(
                            f"Se eliminó el valor permitido {value!r} del enum."
                        ),
                    )
                )

    base_required = {
        item for item in base_resolved.get("required", []) if isinstance(item, str)
    }
    cand_required = {
        item for item in cand_resolved.get("required", []) if isinstance(item, str)
    }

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


def _compare_schemas(
    baseline_schema: dict[str, Any],
    candidate_schema: dict[str, Any],
    *,
    baseline_root: dict[str, Any],
    candidate_root: dict[str, Any],
    location: str,
    context: str,
    changes: list[ContractBreakingChange],
    visited_refs: frozenset[RefVisitKey] = frozenset(),
) -> None:
    """Compara recursivamente dos esquemas OpenAPI sin corte temprano."""
    base_resolved, base_ref = _resolve_schema(baseline_schema, baseline_root)
    cand_resolved, cand_ref = _resolve_schema(candidate_schema, candidate_root)

    ref_key: RefVisitKey = (base_ref, cand_ref, context)
    if (base_ref is not None or cand_ref is not None) and ref_key in visited_refs:
        return
    next_visited = (
        visited_refs | {ref_key}
        if (base_ref is not None or cand_ref is not None)
        else visited_refs
    )

    base_types = _extract_type_signature(baseline_schema, baseline_root)
    cand_types = _extract_type_signature(candidate_schema, candidate_root)
    type_change_is_breaking = (
        base_types is not None
        and cand_types is not None
        and base_types != cand_types
    )
    if context == "response" and base_types is not None and cand_types is not None:
        type_change_is_breaking = not cand_types.issubset(base_types)
    elif context == "request" and base_types is not None and cand_types is not None:
        type_change_is_breaking = not base_types.issubset(cand_types)
    elif context == "component":
        type_change_is_breaking = False

    if type_change_is_breaking:
        changes.append(
            ContractBreakingChange(
                code="PROPERTY_TYPE_CHANGED",
                location=location,
                message=(
                    f"El tipo cambió de {sorted(base_types)} "
                    f"a {sorted(cand_types)}."
                ),
            )
        )

    _compare_enum_and_required(
        base_resolved,
        cand_resolved,
        location=location,
        context=context,
        changes=changes,
    )

    base_props = base_resolved.get("properties")
    cand_props = cand_resolved.get("properties")
    base_props_dict = base_props if isinstance(base_props, dict) else {}
    cand_props_dict = cand_props if isinstance(cand_props, dict) else {}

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
            visited_refs=next_visited,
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
            visited_refs=next_visited,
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
    visited_refs: frozenset[RefVisitKey] = frozenset(),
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
                visited_refs=visited_refs,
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
    visited_refs: frozenset[RefVisitKey] = frozenset(),
) -> None:
    if not isinstance(baseline_content, dict):
        return
    cand_content_dict = (
        candidate_content if isinstance(candidate_content, dict) else {}
    )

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
                visited_refs=visited_refs,
            )


def _compare_request_body(
    base_op: dict[str, Any],
    cand_op: dict[str, Any],
    *,
    baseline_root: dict[str, Any],
    candidate_root: dict[str, Any],
    op_loc: str,
    changes: list[ContractBreakingChange],
    visited_refs: frozenset[RefVisitKey] = frozenset(),
) -> None:
    raw_base_rb = base_op.get("requestBody")
    raw_cand_rb = cand_op.get("requestBody")
    base_rb = (
        _resolve_schema(raw_base_rb, baseline_root)[0]
        if isinstance(raw_base_rb, dict)
        else None
    )
    cand_rb = (
        _resolve_schema(raw_cand_rb, candidate_root)[0]
        if isinstance(raw_cand_rb, dict)
        else None
    )

    if base_rb:
        if not cand_rb:
            changes.append(
                ContractBreakingChange(
                    code="REQUEST_BODY_REMOVED",
                    location=f"{op_loc}.requestBody",
                    message=f"Se eliminó el requestBody en '{op_loc}'.",
                )
            )
            return

        if not base_rb.get("required") and cand_rb.get("required"):
            changes.append(
                ContractBreakingChange(
                    code="REQUEST_BODY_MADE_REQUIRED",
                    location=f"{op_loc}.requestBody",
                    message=(
                        f"El requestBody de '{op_loc}' pasó a ser obligatorio."
                    ),
                )
            )
        _compare_content_schemas(
            base_rb.get("content"),
            cand_rb.get("content"),
            baseline_root=baseline_root,
            candidate_root=candidate_root,
            location=f"{op_loc}.requestBody",
            context="request",
            changes=changes,
            visited_refs=visited_refs,
        )
    elif cand_rb and cand_rb.get("required"):
        changes.append(
            ContractBreakingChange(
                code="REQUEST_BODY_MADE_REQUIRED",
                location=f"{op_loc}.requestBody",
                message=f"Se agregó un requestBody obligatorio en '{op_loc}'.",
            )
        )


def _compare_responses(
    base_op: dict[str, Any],
    cand_op: dict[str, Any],
    *,
    baseline_root: dict[str, Any],
    candidate_root: dict[str, Any],
    op_loc: str,
    changes: list[ContractBreakingChange],
    visited_refs: frozenset[RefVisitKey] = frozenset(),
) -> None:
    base_responses = base_op.get("responses", {})
    cand_responses = cand_op.get("responses", {})
    if not isinstance(base_responses, dict):
        return
    cand_resp_dict = cand_responses if isinstance(cand_responses, dict) else {}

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

        base_resp, _ = _resolve_schema(
            base_responses[status_code], baseline_root
        )
        cand_resp, _ = _resolve_schema(
            cand_resp_dict[status_code], candidate_root
        )
        if base_resp and cand_resp:
            _compare_content_schemas(
                base_resp.get("content"),
                cand_resp.get("content"),
                baseline_root=baseline_root,
                candidate_root=candidate_root,
                location=resp_loc,
                context="response",
                changes=changes,
                visited_refs=visited_refs,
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

        base_path_item, _ = _resolve_schema(base_paths[path], baseline)
        cand_path_item, _ = _resolve_schema(cand_paths_dict[path], candidate)
        if not base_path_item or not cand_path_item:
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
            _compare_request_body(
                base_op,
                cand_op,
                baseline_root=baseline,
                candidate_root=candidate,
                op_loc=op_loc,
                changes=changes,
            )
            _compare_responses(
                base_op,
                cand_op,
                baseline_root=baseline,
                candidate_root=candidate,
                op_loc=op_loc,
                changes=changes,
            )


def compare_openapi_contracts(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
) -> list[ContractBreakingChange]:
    """Compara dos especificaciones OpenAPI y devuelve los cambios incompatibles."""
    if not isinstance(baseline, dict) or not isinstance(candidate, dict):
        raise TypeError(
            "baseline y candidate deben ser diccionarios OpenAPI válidos."
        )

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
                "Se requiere PyYAML para leer archivos .yaml/.yml; "
                "usa formato .json."
            ) from exc
        try:
            loaded = yaml.safe_load(raw_text)
        except yaml.YAMLError as exc:
            raise ValueError(
                f"El archivo YAML '{path}' tiene formato inválido: {exc}"
            ) from exc
    else:
        loaded = json.loads(raw_text)

    if not isinstance(loaded, dict):
        raise TypeError(
            f"El archivo '{path}' no contiene un objeto OpenAPI válido."
        )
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
        print(
            "OK: Sin cambios incompatibles detectados entre revisiones OpenAPI."
        )
    else:
        print(
            f"ERROR: Se detectaron {len(breaking_changes)} cambios "
            "incompatibles en el contrato OpenAPI:"
        )
        for item in breaking_changes:
            print(f" - [{item.code}] {item.location}: {item.message}")

    return 1 if breaking_changes else 0


if __name__ == "__main__":
    raise SystemExit(main())
