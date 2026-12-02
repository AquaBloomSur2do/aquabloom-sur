"""Ejemplos del contrato OpenAPI de biblioteca (S3-61 / AQU-472).

Cada ejemplo de ``contracts/openapi/library.yaml`` se valida contra su esquema del
contrato, y se comprueba que el Gateway sirve sus rutas.

El listado (`GET /library/resources`) y las versiones
(`GET /library/resources/{resource_id}/versions/{version_id}`) ya no usan Supabase ni
`X-Organization-ID`: sus pruebas viven en `test_library_resources_pg.py` (AQU-493) y
`test_library_versions_pg.py` (AQU-494), contra PostgreSQL real.
"""

from pathlib import Path
from typing import Any

import pytest
import yaml

from apps.api.app.domains.library.schemas_library import (
    LibraryResourceListItem,
    LibraryResourceVersionDetails,
    ResourceAuthor,
    ResourceLicense,
    ResourceSource,
)
from apps.api.app.main import app
from apps.api.tests.test_openapi_contracts import validate_against_schema

CONTRACT_PATH = (
    Path(__file__).resolve().parents[3] / "contracts" / "openapi" / "library.yaml"
)
API_PREFIX = "/api/v1"
LIST_PATH = "/library/resources"
VERSION_PATH = "/library/resources/{resource_id}/versions/{version_id}"


@pytest.fixture(scope="module")
def contract() -> dict[str, Any]:
    with CONTRACT_PATH.open(encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle)
    assert isinstance(loaded, dict)
    return loaded


def _resolve(contract: dict[str, Any], node: dict[str, Any]) -> dict[str, Any]:
    while "$ref" in node:
        target: Any = contract
        for part in node["$ref"][2:].split("/"):
            target = target[part]
        node = target
    return node


def _response(contract, path: str, status_code: int) -> dict[str, Any]:
    operation = contract["paths"][path]["get"]
    return _resolve(contract, operation["responses"][str(status_code)])


def _example(contract, path: str, status_code: int, name: str) -> Any:
    media = _response(contract, path, status_code)["content"]["application/json"]
    assert name in media.get("examples", {}), (
        f"Falta el ejemplo '{name}' en GET {path} {status_code}"
    )
    return _resolve(contract, media["examples"][name])["value"]


def _schema(contract, path: str, status_code: int) -> dict[str, Any]:
    media = _response(contract, path, status_code)["content"]["application/json"]
    return media["schema"]


def test_contract_paths_are_served_by_gateway(contract):
    served = set(app.openapi()["paths"])
    for path in contract["paths"]:
        assert f"{API_PREFIX}{path}" in served, f"{path} no existe en el Gateway"


@pytest.mark.parametrize(
    ("component", "model"),
    [
        ("LibraryResourceListItem", LibraryResourceListItem),
        ("LibraryResourceVersionDetails", LibraryResourceVersionDetails),
        ("ResourceAuthor", ResourceAuthor),
        ("ResourceLicense", ResourceLicense),
        ("ResourceSource", ResourceSource),
    ],
)
def test_contract_schemas_match_pydantic_models(contract, component, model):
    schema = contract["components"]["schemas"][component]
    assert set(schema["properties"]) == set(model.model_fields)
    required_by_model = {
        name for name, field in model.model_fields.items() if field.is_required()
    }
    assert required_by_model <= set(schema["required"])


@pytest.mark.parametrize(
    ("path", "status_code", "name"),
    [
        (LIST_PATH, 200, "recurso_visible"),
        (VERSION_PATH, 200, "version_en_revision"),
        (LIST_PATH, 403, "acceso_denegado"),
        (VERSION_PATH, 403, "acceso_denegado"),
    ],
)
def test_examples_are_valid_against_contract_schema(contract, path, status_code, name):
    example = _example(contract, path, status_code, name)
    validate_against_schema(example, _schema(contract, path, status_code), contract)
