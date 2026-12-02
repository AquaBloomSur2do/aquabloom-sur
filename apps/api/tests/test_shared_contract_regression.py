import os
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("INTERNAL_SERVICE_TOKEN", "test-secret-token")


from apps.api.app.core.auth import get_current_user
from apps.api.app.core.config import settings as api_settings
from apps.api.app.core.database import DatabaseUnavailableError
from apps.api.app.domains.executions import controller_executions
from apps.api.app.main import app as api_app
from apps.api.tests.test_openapi_contracts import (
    assert_response_matches_openapi,
)

api_client = TestClient(api_app)

CONTRACTS_DIR = Path(__file__).resolve().parents[3] / "contracts" / "openapi"

USER_ID = "11111111-1111-4111-8111-111111111111"
ORGANIZATION_ID = "22222222-2222-4222-8222-222222222222"
LAKE_ID = "33333333-3333-4333-8333-333333333333"
SCENE_ID = "44444444-4444-4444-8444-444444444444"
DATASET_ID = "55555555-5555-4555-8555-555555555555"
VERSION_ID = "66666666-6666-4666-8666-666666666666"
MODEL_VERSION_ID = "88888888-8888-4888-8888-888888888888"
JOB_ID = "99999999-9999-4999-8999-999999999999"

ORG_HEADERS = {
    "Authorization": "Bearer test-user-token",
    "X-Organization-ID": ORGANIZATION_ID,
}


@pytest.fixture(autouse=True)
def reset_api_overrides():
    previous_overrides = dict(api_app.dependency_overrides)
    api_app.dependency_overrides.clear()
    try:
        yield
    finally:
        api_app.dependency_overrides.clear()
        api_app.dependency_overrides.update(previous_overrides)


def test_gateway_openapi_covers_catalog_estimation_and_jobs():
    spec = api_app.openapi()
    paths = spec["paths"]
    expected_operations = {
        "/api/v1/lakes": {"get", "post"},
        "/api/v1/lakes/{lake_id}": {"get", "patch", "delete"},
        "/api/v1/lakes/{lake_id}/stations": {"get", "post"},
        "/api/v1/lakes/{lake_id}/scenes": {"get"},
        "/api/v1/executions/": {"post"},
        "/api/v1/executions/{job_id}": {"get"},
    }
    for path, methods in expected_operations.items():
        assert path in paths, f"Ruta {path} no declarada en el Gateway"
        assert methods <= set(paths[path]), (
            f"Métodos faltantes en {path}: {methods - set(paths[path])}"
        )

    schemas = spec["components"]["schemas"]
    for schema_name in (
        "PaginatedLakes",
        "LakeDetail",
        "StationOut",
        "PaginatedScenes",
        "JobResponse",
        "JobStatus",
    ):
        assert schema_name in schemas

    assert (
        paths["/api/v1/lakes"]["get"]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]["$ref"]
        == "#/components/schemas/PaginatedLakes"
    )
    assert (
        paths["/api/v1/executions/"]["post"]["responses"]["202"]["content"][
            "application/json"
        ]["schema"]["$ref"]
        == "#/components/schemas/JobResponse"
    )
    assert (
        paths["/api/v1/executions/{job_id}"]["get"]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]["$ref"]
        == "#/components/schemas/JobStatus"
    )


def test_gateway_job_creation_and_estimation_status_match_contracts(monkeypatch):
    from pydantic import SecretStr

    monkeypatch.setattr(
        api_settings, "internal_service_token", SecretStr("test-secret-token")
    )
    monkeypatch.setitem(
        api_app.dependency_overrides,
        get_current_user,
        lambda: {
            "id": USER_ID,
            "sub": USER_ID,
            "role": "investigador",
            "status": "active",
        },
    )
    monkeypatch.setattr(
        controller_executions,
        "create_execution_job_service",
        lambda *_args, **_kwargs: {
            "job_id": JOB_ID,
            "status": "queued",
            "status_url": f"/api/v1/executions/{JOB_ID}",
            "message": "Trabajo científico aceptado y encolado.",
        },
    )

    create_response = api_client.post(
        "/api/v1/executions/",
        json={
            "job_type": "estimation",
            "config": {"model_id": MODEL_VERSION_ID, "scene_id": SCENE_ID},
        },
        headers={**ORG_HEADERS, "X-Internal-Token": "test-secret-token"},
    )

    assert create_response.status_code == 202
    assert_response_matches_openapi(
        api_client,
        "/api/v1/executions/",
        "post",
        202,
        create_response.json(),
    )

    now = datetime.now(UTC).isoformat()
    estimation_status = {
        "job_id": JOB_ID,
        "job_type": "estimation",
        "status": "completed",
        "config": {"model_id": MODEL_VERSION_ID, "scene_id": SCENE_ID},
        "result": {
            "model_id": MODEL_VERSION_ID,
            "model_name": "random_forest",
            "unit": "ug/L",
            "status": "completed",
            "warnings": [],
            "predictions": [
                {
                    "point_id": "est-01",
                    "station_name": "Estación Centro",
                    "latitude": -38.7359,
                    "longitude": -72.5904,
                    "predicted_value": 14.8,
                    "unit": "ug/L",
                }
            ],
        },
        "dataset_version_id": VERSION_ID,
        "model_version_id": MODEL_VERSION_ID,
        "scene_id": SCENE_ID,
        "requested_by": USER_ID,
        "error_message": None,
        "created_at": now,
        "started_at": now,
        "completed_at": now,
        "updated_at": now,
    }
    monkeypatch.setattr(
        controller_executions,
        "get_job_status_service",
        lambda *_args, **_kwargs: estimation_status,
    )

    status_response = api_client.get(
        f"/api/v1/executions/{JOB_ID}",
        headers=ORG_HEADERS,
    )

    assert status_response.status_code == 200
    assert_response_matches_openapi(
        api_client,
        "/api/v1/executions/{job_id}",
        "get",
        200,
        status_response.json(),
    )


def test_job_error_codes_are_declared_in_contracts():
    api_spec = api_app.openapi()
    job_status = api_spec["paths"]["/api/v1/executions/{job_id}"]["get"]
    assert {"200", "401", "404"} <= set(job_status["responses"])

    gateway_jobs = api_spec["paths"]["/api/v1/executions/"]["post"]
    assert {"202", "401", "403", "404", "409", "422", "503"} <= set(
        gateway_jobs["responses"]
    )

    catalog_get = api_spec["paths"]["/api/v1/lakes"]["get"]
    assert {"200", "401", "403", "404", "409", "422"} <= set(catalog_get["responses"])


def test_runtime_error_codes_use_safe_envelope_and_correlation_id(monkeypatch):
    # Token alterado: 401 antes de consultar la base.
    response = api_client.get(
        "/api/v1/lakes?status=inactive",
        headers={"Authorization": "Bearer token-alterado"},
    )
    assert response.status_code == 401
    assert response.headers["x-correlation-id"]
    assert {"error", "message"} <= set(response.json())

    # Anónimo pidiendo inactivos: 403 antes de consultar la base.
    response = api_client.get("/api/v1/lakes?status=inactive")
    assert response.status_code == 403
    assert response.headers["x-correlation-id"]
    assert {"error", "message"} <= set(response.json())

    response = api_client.get("/api/v1/lakes?page=no-es-entero")
    assert response.status_code == 422
    assert response.headers["x-correlation-id"]
    assert {"error", "message", "details"} <= set(response.json())

    monkeypatch.setitem(
        api_app.dependency_overrides,
        get_current_user,
        lambda: {
            "id": USER_ID,
            "sub": USER_ID,
            "role": "investigador",
            "status": "active",
        },
    )

    def _raise_db_down(*_args, **_kwargs):
        raise DatabaseUnavailableError("pool cerrado")

    monkeypatch.setattr(controller_executions, "get_job_status_service", _raise_db_down)
    response = api_client.get(
        f"/api/v1/executions/{JOB_ID}",
        headers=ORG_HEADERS,
    )
    assert response.status_code == 503
    assert response.headers["x-correlation-id"]
    assert {"error", "message"} <= set(response.json())
