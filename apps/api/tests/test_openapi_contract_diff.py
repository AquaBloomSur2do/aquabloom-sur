"""Pruebas del comparador local de contratos OpenAPI entre revisiones (S3-26)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from scripts.compare_openapi_contracts import (
    compare_openapi_contracts,
)
from scripts.compare_openapi_contracts import (
    main as cli_main,
)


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
                        "required": False,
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
                "LakeMetadata": {
                    "type": "object",
                    "required": ["source"],
                    "properties": {
                        "source": {"type": "string"},
                        "notes": {"type": "string"},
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
                        "metadata": {
                            "anyOf": [
                                {"$ref": "#/components/schemas/LakeMetadata"},
                                {"type": "null"},
                            ]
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
    candidate["components"]["schemas"]["LakeMetadata"]["properties"][
        "updated_by"
    ] = {"type": "string"}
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


def test_type_compatibility_respects_request_and_response_variance():
    baseline = _sample_openapi()
    baseline["components"]["schemas"]["LakeCreate"]["properties"]["notes"] = {
        "type": ["string", "null"]
    }

    response_narrowed = copy.deepcopy(baseline)
    response_narrowed["components"]["schemas"]["LakeResponse"]["properties"][
        "description"
    ] = {"type": "string"}
    assert compare_openapi_contracts(baseline, response_narrowed) == []

    response_widened = copy.deepcopy(baseline)
    response_widened["components"]["schemas"]["LakeResponse"]["properties"][
        "id"
    ] = {"type": ["string", "null"], "format": "uuid"}
    assert any(
        change.code == "PROPERTY_TYPE_CHANGED"
        for change in compare_openapi_contracts(baseline, response_widened)
    )

    request_widened = copy.deepcopy(baseline)
    request_widened["components"]["schemas"]["LakeCreate"]["properties"][
        "name"
    ] = {"type": ["string", "null"]}
    assert compare_openapi_contracts(baseline, request_widened) == []

    request_narrowed = copy.deepcopy(baseline)
    request_narrowed["components"]["schemas"]["LakeCreate"]["properties"][
        "notes"
    ] = {"type": "string"}
    assert any(
        change.code == "PROPERTY_TYPE_CHANGED"
        for change in compare_openapi_contracts(baseline, request_narrowed)
    )


def test_detects_removed_path_and_removed_http_method():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    del candidate["paths"]["/api/v1/health"]
    del candidate["paths"]["/api/v1/lakes"]["post"]

    changes = compare_openapi_contracts(baseline, candidate)
    assert any(
        item.code == "PATH_REMOVED" and "/api/v1/health" in item.location
        for item in changes
    )
    assert any(
        item.code == "METHOD_REMOVED" and item.location == "POST /api/v1/lakes"
        for item in changes
    )


def test_detects_removed_required_field_in_component_and_inline_schemas():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    candidate["components"]["schemas"]["LakeResponse"]["required"].remove("name")
    health_schema = candidate["paths"]["/api/v1/health"]["get"]["responses"][
        "200"
    ]["content"]["application/json"]["schema"]
    health_schema["required"].remove("status")
    del health_schema["properties"]["status"]

    changes = compare_openapi_contracts(baseline, candidate)
    codes = {item.code for item in changes}
    assert {"REQUIRED_FIELD_REMOVED", "PROPERTY_REMOVED"} <= codes
    assert any("name" in item.location for item in changes)


def test_detects_new_required_field_in_request_body():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    lake_create = candidate["components"]["schemas"]["LakeCreate"]
    lake_create["properties"]["country"] = {"type": "string"}
    lake_create["required"].append("country")

    changes = compare_openapi_contracts(baseline, candidate)
    assert any(
        item.code == "REQUEST_REQUIRED_FIELD_ADDED"
        and "country" in item.location
        for item in changes
    )


def test_continues_auditing_enum_required_and_properties_after_type_change():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    health_schema = candidate["paths"]["/api/v1/health"]["get"]["responses"][
        "200"
    ]["content"]["application/json"]["schema"]
    health_schema["properties"]["status"] = {
        "type": "integer",
        "enum": ["ok"],
    }
    candidate["components"]["schemas"]["LakeResponse"] = {
        "type": "array",
        "required": ["id"],
        "properties": {"id": {"type": "string"}},
    }

    changes = compare_openapi_contracts(baseline, candidate)
    codes = {item.code for item in changes}
    assert {
        "PROPERTY_TYPE_CHANGED",
        "ENUM_VALUE_REMOVED",
        "REQUIRED_FIELD_REMOVED",
        "PROPERTY_REMOVED",
    } <= codes


def test_detects_request_body_removed_and_request_body_made_required():
    baseline = _sample_openapi()

    removed_candidate = copy.deepcopy(baseline)
    del removed_candidate["paths"]["/api/v1/lakes"]["post"]["requestBody"]
    removed_changes = compare_openapi_contracts(baseline, removed_candidate)
    assert any(
        item.code == "REQUEST_BODY_REMOVED"
        and item.location == "POST /api/v1/lakes.requestBody"
        for item in removed_changes
    )

    required_candidate = copy.deepcopy(baseline)
    required_candidate["paths"]["/api/v1/lakes"]["post"]["requestBody"][
        "required"
    ] = True
    required_candidate["paths"]["/api/v1/health"]["get"]["requestBody"] = {
        "required": True,
        "content": {"application/json": {"schema": {"type": "object"}}},
    }
    required_changes = compare_openapi_contracts(baseline, required_candidate)
    locations = {
        item.location
        for item in required_changes
        if item.code == "REQUEST_BODY_MADE_REQUIRED"
    }
    assert locations == {
        "POST /api/v1/lakes.requestBody",
        "GET /api/v1/health.requestBody",
    }


def test_detects_parameter_removed_and_required_parameter_breakages():
    baseline = _sample_openapi()

    removed_candidate = copy.deepcopy(baseline)
    removed_candidate["paths"]["/api/v1/lakes"]["get"]["parameters"] = []
    removed_changes = compare_openapi_contracts(baseline, removed_candidate)
    assert any(
        item.code == "PARAMETER_REMOVED"
        and "query:region" in item.location
        for item in removed_changes
    )

    required_candidate = copy.deepcopy(baseline)
    required_candidate["paths"]["/api/v1/lakes"]["get"]["parameters"][0][
        "required"
    ] = True
    required_candidate["paths"]["/api/v1/lakes"]["get"]["parameters"].append(
        {
            "name": "organization_id",
            "in": "query",
            "required": True,
            "schema": {"type": "string"},
        }
    )
    required_changes = compare_openapi_contracts(baseline, required_candidate)
    codes = {item.code for item in required_changes}
    assert {"PARAMETER_MADE_REQUIRED", "REQUIRED_PARAMETER_ADDED"} <= codes


def test_detects_response_status_media_type_and_schema_removed():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    del candidate["paths"]["/api/v1/lakes"]["post"]["responses"]["201"]
    del candidate["paths"]["/api/v1/lakes"]["get"]["responses"]["200"][
        "content"
    ]["application/json"]
    del candidate["components"]["schemas"]["LakeCreate"]

    changes = compare_openapi_contracts(baseline, candidate)
    codes = {item.code for item in changes}
    assert {
        "RESPONSE_STATUS_REMOVED",
        "MEDIA_TYPE_REMOVED",
        "SCHEMA_REMOVED",
    } <= codes


def test_resolves_anyof_oneof_allof_and_component_refs_in_bodies_and_responses():
    baseline = _sample_openapi()
    candidate = copy.deepcopy(baseline)
    candidate["components"]["schemas"]["LakeMetadata"]["required"].remove(
        "source"
    )
    del candidate["components"]["schemas"]["LakeMetadata"]["properties"][
        "source"
    ]

    changes = compare_openapi_contracts(baseline, candidate)
    assert any(
        item.code == "REQUIRED_FIELD_REMOVED"
        and "metadata.required.source" in item.location
        for item in changes
    )
    assert any(
        item.code == "PROPERTY_REMOVED"
        and "metadata.properties.source" in item.location
        for item in changes
    )

    ref_baseline = {
        "openapi": "3.1.0",
        "paths": {
            "/api/v1/items": {
                "post": {
                    "requestBody": {
                        "$ref": "#/components/requestBodies/ItemBody"
                    },
                    "responses": {
                        "200": {"$ref": "#/components/responses/ItemOk"}
                    },
                }
            }
        },
        "components": {
            "requestBodies": {
                "ItemBody": {
                    "required": False,
                    "content": {
                        "application/json": {
                            "schema": {
                                "allOf": [
                                    {
                                        "type": "object",
                                        "required": ["name"],
                                        "properties": {
                                            "name": {"type": "string"}
                                        },
                                    }
                                ]
                            }
                        }
                    },
                }
            },
            "responses": {
                "ItemOk": {
                    "description": "OK",
                    "content": {
                        "application/json": {
                            "schema": {
                                "oneOf": [
                                    {
                                        "type": "object",
                                        "required": ["id"],
                                        "properties": {
                                            "id": {"type": "string"}
                                        },
                                    },
                                    {
                                        "type": "object",
                                        "required": ["id"],
                                        "properties": {
                                            "id": {"type": "string"},
                                            "label": {"type": "string"},
                                        },
                                    },
                                ]
                            }
                        }
                    },
                }
            },
        },
    }
    ref_candidate = copy.deepcopy(ref_baseline)
    ref_candidate["components"]["requestBodies"]["ItemBody"]["required"] = True
    ref_candidate["components"]["responses"]["ItemOk"]["content"][
        "application/json"
    ]["schema"]["oneOf"][0]["required"] = []

    ref_changes = compare_openapi_contracts(ref_baseline, ref_candidate)
    ref_codes = {item.code for item in ref_changes}
    assert {"REQUEST_BODY_MADE_REQUIRED", "REQUIRED_FIELD_REMOVED"} <= ref_codes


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


def test_cli_exit_codes_for_compatible_breaking_missing_and_malformed_files(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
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
    malformed_json = tmp_path / "malformed.json"
    non_dict_json = tmp_path / "non_dict.json"
    malformed_yaml = tmp_path / "malformed.yaml"

    base_file.write_text(json.dumps(baseline), encoding="utf-8")
    ok_file.write_text(json.dumps(compatible_candidate), encoding="utf-8")
    bad_file.write_text(json.dumps(breaking_candidate), encoding="utf-8")
    malformed_json.write_text("{json-invalido", encoding="utf-8")
    non_dict_json.write_text("[]", encoding="utf-8")
    malformed_yaml.write_text("paths: [unclosed", encoding="utf-8")

    ok_exit = cli_main([str(base_file), str(ok_file), "--format", "json"])
    ok_output = json.loads(capsys.readouterr().out)
    assert ok_exit == 0
    assert ok_output["compatible"] is True
    assert ok_output["breaking_change_count"] == 0

    text_ok_exit = cli_main([str(base_file), str(ok_file), "--format", "text"])
    assert text_ok_exit == 0
    assert "OK:" in capsys.readouterr().out

    bad_exit = cli_main([str(base_file), str(bad_file), "--format", "json"])
    bad_output = json.loads(capsys.readouterr().out)
    assert bad_exit == 1
    assert bad_output["compatible"] is False
    assert bad_output["breaking_change_count"] >= 1
    assert any(
        item["code"] == "PATH_REMOVED" for item in bad_output["breaking_changes"]
    )

    text_bad_exit = cli_main([str(base_file), str(bad_file), "--format", "text"])
    assert text_bad_exit == 1
    assert "PATH_REMOVED" in capsys.readouterr().out

    for invalid_path in (
        tmp_path / "missing.json",
        malformed_json,
        non_dict_json,
        malformed_yaml,
    ):
        err_exit = cli_main([str(invalid_path), str(ok_file)])
        assert err_exit == 2
        assert "ERROR:" in capsys.readouterr().err
