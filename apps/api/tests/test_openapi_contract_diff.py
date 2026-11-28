"""Pruebas del comparador local de contratos OpenAPI entre revisiones (S3-26)."""

from __future__ import annotations

import copy
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]
COMPARATOR_PATH = REPO_ROOT / "scripts" / "compare_openapi_contracts.py"


def _load_comparator_module():
    spec = importlib.util.spec_from_file_location(
        "compare_openapi_contracts", COMPARATOR_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


comparator = _load_comparator_module()
compare_openapi_contracts = comparator.compare_openapi_contracts
cli_main = comparator.main


def _sample_openapi() -> dict[str, Any]:
    return {
        "openapi": "3.1.0",
        "info": {"title": "AquaBloom Sur API", "version": "v1"},
        "paths": {
            "/api/v1/lakes": {
                "get": {
                    "parameters": [
                        {
                            "name": "region",
                            "in": "query",
                            "required": False,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "$ref": "#/components/schemas/LakeResponse"
                                    }
                                }
                            },
                        }
                    },
                },
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "$ref": "#/components/schemas/LakeCreate"
                                }
                            }
                        },
                    },
                    "responses": {
                        "201": {
                            "description": "Created",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "$ref": "#/components/schemas/LakeResponse"
                                    }
                                }
                            },
                        }
                    },
                },
            },
            "/api/v1/health": {
                "get": {
                    "responses": {
                        "200": {
                            "description": "OK",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "required": ["status"],
                                        "properties": {
                                            "status": {
                                                "type": "string",
                                                "enum": ["ok", "degraded"],
                                            }
                                        },
                                    }
                                }
                            },
                        }
                    }
                }
            },
        },
        "components": {
            "schemas": {
                "LakeCreate": {
                    "type": "object",
                    "required": ["name", "region"],
                    "properties": {
                        "name": {"type": "string"},
                        "region": {"type": "string"},
                    },
                },
                "LakeResponse": {
                    "type": "object",
                    "required": ["id", "name"],
                    "properties": {
                        "id": {"type": "string", "format": "uuid"},
                        "name": {"type": "string"},
                        "description": {
                            "anyOf": [{"type": "string"}, {"type": "null"}]
                        },
                    },
                },
            }
        },
    }


def test_additive_optional_field_and_new_route_pass():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)

    candidate["components"]["schemas"]["LakeResponse"]["properties"][
        "surface_area_km2"
    ] = {"type": "number"}
    candidate["components"]["schemas"]["LakeResponse"]["properties"][
        "description"
    ] = {"anyOf": [{"type": "null"}, {"type": "string"}]}
    candidate["components"]["schemas"]["LakeCreate"]["properties"]["notes"] = {
        "type": "string"
    }
    candidate["paths"]["/api/v1/lakes"]["get"]["parameters"].append(
        {
            "name": "limit",
            "in": "query",
            "required": False,
            "schema": {"type": "integer"},
        }
    )
    candidate["paths"]["/api/v1/stations"] = {
        "get": {"responses": {"200": {"description": "OK"}}}
    }

    assert compare_openapi_contracts(baseline, candidate) == []


def test_detects_removed_path():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    del candidate["paths"]["/api/v1/health"]

    changes = compare_openapi_contracts(baseline, candidate)
    assert any(
        item.code == "PATH_REMOVED" and "/api/v1/health" in item.location
        for item in changes
    )


def test_detects_removed_http_method():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    del candidate["paths"]["/api/v1/lakes"]["post"]

    changes = compare_openapi_contracts(baseline, candidate)
    assert any(
        item.code == "METHOD_REMOVED" and item.location == "POST /api/v1/lakes"
        for item in changes
    )


def test_detects_removed_required_field_in_component_schema():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    candidate["components"]["schemas"]["LakeResponse"]["required"].remove("name")

    changes = compare_openapi_contracts(baseline, candidate)
    assert any(
        item.code == "REQUIRED_FIELD_REMOVED" and "name" in item.location
        for item in changes
    )


def test_detects_removed_required_field_in_inline_response_schema():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    health_schema = candidate["paths"]["/api/v1/health"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]
    health_schema["required"].remove("status")
    del health_schema["properties"]["status"]

    changes = compare_openapi_contracts(baseline, candidate)
    codes = {item.code for item in changes}
    assert "REQUIRED_FIELD_REMOVED" in codes
    assert "PROPERTY_REMOVED" in codes


def test_detects_new_required_field_in_request_body():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    lake_create = candidate["components"]["schemas"]["LakeCreate"]
    lake_create["properties"]["country"] = {"type": "string"}
    lake_create["required"].append("country")

    changes = compare_openapi_contracts(baseline, candidate)
    assert any(
        item.code == "REQUEST_REQUIRED_FIELD_ADDED" and "country" in item.location
        for item in changes
    )


def test_detects_property_type_change_and_removed_enum_value():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    candidate["components"]["schemas"]["LakeResponse"]["properties"]["name"] = {
        "type": "integer"
    }
    candidate["paths"]["/api/v1/health"]["get"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]["properties"]["status"]["enum"] = ["ok"]

    changes = compare_openapi_contracts(baseline, candidate)
    codes = {item.code for item in changes}
    assert "PROPERTY_TYPE_CHANGED" in codes
    assert "ENUM_VALUE_REMOVED" in codes


def test_detects_required_parameter_breakages():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    candidate["paths"]["/api/v1/lakes"]["get"]["parameters"][0]["required"] = True
    candidate["paths"]["/api/v1/lakes"]["get"]["parameters"].append(
        {
            "name": "organization_id",
            "in": "query",
            "required": True,
            "schema": {"type": "string"},
        }
    )

    changes = compare_openapi_contracts(baseline, candidate)
    codes = {item.code for item in changes}
    assert "PARAMETER_MADE_REQUIRED" in codes
    assert "REQUIRED_PARAMETER_ADDED" in codes


def test_handles_cyclic_schema_references_without_infinite_recursion():
    baseline = {
        "openapi": "3.1.0",
        "paths": {},
        "components": {
            "schemas": {
                "Node": {
                    "type": "object",
                    "required": ["id"],
                    "properties": {
                        "id": {"type": "string"},
                        "parent": {"$ref": "#/components/schemas/Node"},
                    },
                }
            }
        },
    }
    candidate = copy.deepcopy(baseline)

    assert compare_openapi_contracts(baseline, candidate) == []


def test_cli_returns_zero_for_compatible_one_for_breaking_and_two_for_io_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    baseline = _sample_openapi()
    compatible_candidate = copy.deepcopy(baseline)
    compatible_candidate["components"]["schemas"]["LakeResponse"]["properties"][
        "extra_note"
    ] = {"type": "string"}

    breaking_candidate = copy.deepcopy(baseline)
    del breaking_candidate["paths"]["/api/v1/health"]

    base_file = tmp_path / "baseline.json"
    ok_file = tmp_path / "compatible.json"
    bad_file = tmp_path / "breaking.json"

    base_file.write_text(json.dumps(baseline), encoding="utf-8")
    ok_file.write_text(json.dumps(compatible_candidate), encoding="utf-8")
    bad_file.write_text(json.dumps(breaking_candidate), encoding="utf-8")

    ok_exit = cli_main([str(base_file), str(ok_file), "--format", "json"])
    ok_output = json.loads(capsys.readouterr().out)
    assert ok_exit == 0
    assert ok_output["compatible"] is True
    assert ok_output["breaking_change_count"] == 0

    bad_exit = cli_main([str(base_file), str(bad_file), "--format", "json"])
    bad_output = json.loads(capsys.readouterr().out)
    assert bad_exit == 1
    assert bad_output["compatible"] is False
    assert bad_output["breaking_change_count"] >= 1
    assert any(
        item["code"] == "PATH_REMOVED" for item in bad_output["breaking_changes"]
    )

    err_exit = cli_main([str(tmp_path / "missing.json"), str(ok_file)])
    assert err_exit == 2
    assert "ERROR:" in capsys.readouterr().err




