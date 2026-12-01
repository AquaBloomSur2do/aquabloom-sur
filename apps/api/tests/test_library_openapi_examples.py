"""Ejemplos reproducibles del contrato OpenAPI de biblioteca (S3-61 / AQU-472).

Cada ejemplo de ``contracts/openapi/library.yaml`` se valida contra su
esquema del contrato y se reproduce contra el endpoint real del Gateway con
una base de datos falsa, sin red ni proveedores externos (RNF-24).
"""

import copy
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.domains.library import controller_library
from apps.api.app.domains.library.schemas_library import (
    LibraryResourceListItem,
    LibraryResourceVersionDetails,
    ResourceAuthor,
    ResourceLicense,
    ResourceSource,
)
from apps.api.app.main import app
from apps.api.tests.test_library import FakeDatabase, FakeDataRpc
from apps.api.tests.test_openapi_contracts import validate_against_schema

CONTRACT_PATH = (
    Path(__file__).resolve().parents[3] / "contracts" / "openapi" / "library.yaml"
)
API_PREFIX = "/api/v1"
LIST_PATH = "/library/resources"
VERSION_PATH = "/library/resources/{resource_id}/versions/{version_id}"

USER_ID = "11111111-1111-4111-8111-111111111111"
REQUESTER_ORGANIZATION_ID = "44444444-4444-4444-8444-444444444444"
# Organización propietaria del recurso `aaaaaaaa-...` en contracts/openapi/library.yaml.
OWNER_ORGANIZATION_ID = "22222222-2222-4222-8222-222222222222"
CORRELATION_ID = "s3-61-acceso-denegado"


def _without_correlation_id(response) -> dict:
    """Cuerpo de error sin `correlation_id`, verificando que coincide con el header."""
    body = response.json()
    assert body.pop("correlation_id") == response.headers["X-Correlation-ID"]
    return body


@pytest.fixture(scope="module")
def contract() -> dict[str, Any]:
    with CONTRACT_PATH.open(encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle)
    assert isinstance(loaded, dict)
    return loaded


@pytest.fixture
def client():
    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[verify_supabase_jwt] = lambda: {"sub": USER_ID}
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)


class ContractExampleDatabase(FakeDatabase):
    """Supabase falso que devuelve exactamente los datos de los ejemplos.

    Valida que cada RPC reciba los parámetros esperados (organización
    propietaria, recurso y versión) y registra las llamadas realizadas.
    """

    def __init__(self, memberships, rpc_data, expected_params=None):
        super().__init__(memberships)
        self.rpc_data = rpc_data
        self.expected_params = expected_params or {}
        self.rpc_calls: list[tuple[str, dict[str, Any]]] = []

    def rpc(self, function_name, params):
        assert function_name in self.rpc_data, function_name
        if function_name in self.expected_params:
            assert params == self.expected_params[function_name], (
                f"{function_name} recibió {params!r}"
            )
        self.rpc_calls.append((function_name, dict(params)))
        return FakeDataRpc(copy.deepcopy(self.rpc_data[function_name]))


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


def _membership(organization_id: str) -> dict[str, str]:
    return {
        "user_id": USER_ID,
        "organization_id": organization_id,
        "status": "active",
        "role": "reader",
    }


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
def test_examples_are_valid_against_contract_schema(
    contract, path, status_code, name
):
    example = _example(contract, path, status_code, name)
    validate_against_schema(example, _schema(contract, path, status_code), contract)


def test_visible_resource_example_is_reproducible(client, monkeypatch, contract):
    example = _example(contract, LIST_PATH, 200, "recurso_visible")
    resource = example[0]
    assert resource["visibility"] == "public"
    assert resource["version"]["status"] == "published"
    assert resource["owner_organization_id"] == OWNER_ORGANIZATION_ID
    assert resource["owner_organization_id"] != REQUESTER_ORGANIZATION_ID
    assert resource["version"]["license"]["spdx_id"]
    assert resource["version"]["author"]["status"] == "known"

    database = ContractExampleDatabase(
        [_membership(REQUESTER_ORGANIZATION_ID)],
        {"list_authorized_library_resources": example},
        expected_params={
            "list_authorized_library_resources": {
                "p_owner_organization_id": REQUESTER_ORGANIZATION_ID
            }
        },
    )
    monkeypatch.setattr(controller_library, "supabase", database)
    response = client.get(
        f"{API_PREFIX}{LIST_PATH}",
        headers={"X-Organization-ID": REQUESTER_ORGANIZATION_ID},
    )

    assert response.status_code == 200
    assert response.json() == example
    assert [name for name, _ in database.rpc_calls] == [
        "list_authorized_library_resources"
    ]


def test_version_in_review_example_is_reproducible(client, monkeypatch, contract):
    example = _example(contract, VERSION_PATH, 200, "version_en_revision")
    assert example["status"] == "submitted"
    # La versión en revisión pertenece al recurso de OWNER_ORGANIZATION_ID; la
    # ruta exige membresía en la organización propietaria (RN-13).
    visible_resource = _example(contract, LIST_PATH, 200, "recurso_visible")[0]
    assert example["resource_id"] == visible_resource["id"]
    assert visible_resource["owner_organization_id"] == OWNER_ORGANIZATION_ID

    expected_rpc_params = {
        "p_resource_id": example["resource_id"],
        "p_version_id": example["id"],
        "p_owner_organization_id": OWNER_ORGANIZATION_ID,
    }
    database = ContractExampleDatabase(
        [_membership(OWNER_ORGANIZATION_ID)],
        {"get_library_resource_version": example},
        expected_params={"get_library_resource_version": expected_rpc_params},
    )
    monkeypatch.setattr(controller_library, "supabase", database)
    response = client.get(
        f"{API_PREFIX}/library/resources/{example['resource_id']}"
        f"/versions/{example['id']}",
        headers={"X-Organization-ID": OWNER_ORGANIZATION_ID},
    )

    assert response.status_code == 200
    assert response.json() == example
    assert database.rpc_calls == [
        ("get_library_resource_version", expected_rpc_params)
    ]


@pytest.mark.parametrize(
    ("contract_path", "request_path"),
    [
        (LIST_PATH, f"{API_PREFIX}{LIST_PATH}"),
        (
            VERSION_PATH,
            API_PREFIX
            + VERSION_PATH.format(
                resource_id="aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                version_id="cccccccc-cccc-4ccc-8ccc-cccccccccccc",
            ),
        ),
    ],
    ids=["listado", "version"],
)
def test_access_denied_example_is_reproducible(
    client, monkeypatch, contract, contract_path, request_path
):
    example = _example(contract, contract_path, 403, "acceso_denegado")
    access_denied = _response(contract, contract_path, 403)
    assert "X-Correlation-ID" in access_denied["headers"]

    database = ContractExampleDatabase([], {})
    monkeypatch.setattr(controller_library, "supabase", database)
    response = client.get(
        request_path,
        headers={
            "X-Organization-ID": OWNER_ORGANIZATION_ID,
            "X-Correlation-ID": CORRELATION_ID,
        },
    )

    assert response.status_code == 403
    assert _without_correlation_id(response) == example
    assert response.headers["X-Correlation-ID"] == CORRELATION_ID
    # Sin membresía activa no se consulta ningún dato de la biblioteca.
    assert database.rpc_calls == []
