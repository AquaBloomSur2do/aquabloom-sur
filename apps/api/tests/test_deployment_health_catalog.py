"""Pruebas unitarias e integración de verificación post-despliegue HTTPS (S3-74)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "test-key")

from apps.api.app.core.config import Settings
from apps.api.app.core.system import get_system_settings
from apps.api.app.domains.catalog import service_lakes
from apps.api.app.gateway.health_gateway import (
    get_database_health_checker,
    get_health_http_client_factory,
    get_health_settings,
)
from apps.api.app.main import app
from scripts import verify_deployment_health_catalog as verify_mod
from scripts.verify_deployment_health_catalog import (
    HttpResponseData,
    format_report_markdown,
    validate_https_base_url,
    verify_deployment,
)


class StubTransport:
    """Transporte HTTP determinista para probar escenarios post-despliegue."""

    def __init__(self, responses: dict[str, HttpResponseData | Exception]) -> None:
        self._responses = responses
        self.requested_urls: list[str] = []

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str],
        timeout: float,
    ) -> HttpResponseData:
        self.requested_urls.append(url)
        item = self._responses[url]
        if isinstance(item, Exception):
            raise item
        return item


class GatewayTestClientTransport:
    """Adapta `TestClient(app)` sobre HTTPS al protocolo `HttpTransport`."""

    def __init__(self, client: TestClient) -> None:
        self._client = client

    def get(
        self,
        url: str,
        *,
        headers: dict[str, str],
        timeout: float,
    ) -> HttpResponseData:
        response = self._client.get(url, headers=headers)
        try:
            body: Any = response.json()
        except ValueError:
            body = response.text
        return HttpResponseData(
            status_code=response.status_code,
            body=body,
            headers={k.lower(): v for k, v in response.headers.items()},
            duration_seconds=0.01,
        )


@pytest.mark.parametrize(
    "invalid_url",
    [
        "",
        "http://api.aquabloomsur.cl",
        "http://localhost:5000",
        "https://",
        "https://user:secret@api.aquabloomsur.cl",
        "https://api.aquabloomsur.cl?token=abc",
        "https://api.aquabloomsur.cl#frag",
    ],
)
def test_validate_https_base_url_rejects_insecure_or_invalid_urls(invalid_url: str):
    with pytest.raises(ValueError):
        validate_https_base_url(invalid_url)


def test_verify_deployment_paginates_catalog_and_finds_panguipulli():
    base = "https://staging.aquabloomsur.example"
    transport = StubTransport(
        {
            f"{base}/api/v1/version": HttpResponseData(
                status_code=200,
                body={
                    "service": "AquaBloom Sur",
                    "version": "v1",
                    "commit": "349e8b67ddc6369337f2711d1613db91cef07109",
                },
                headers={"x-correlation-id": "corr-ver"},
                duration_seconds=0.02,
            ),
            f"{base}/api/v1/health/dependencies": HttpResponseData(
                status_code=200,
                body={
                    "service": "AquaBloom Sur",
                    "version": "v1",
                    "commit": "349e8b67ddc6369337f2711d1613db91cef07109",
                    "status": "ok",
                    "database": {"status": "ok"},
                    "dependencies": {},
                    "unhealthy_dependencies": [],
                },
                headers={"x-correlation-id": "corr-health"},
                duration_seconds=0.03,
            ),
            f"{base}/api/v1/lakes?page=1&limit=100": HttpResponseData(
                status_code=200,
                body={
                    "items": [
                        {
                            "id": "11111111-1111-4111-8111-111111111111",
                            "name": "Lago Villarrica",
                            "region": "Araucanía",
                            "status": "active",
                        }
                    ],
                    "page": 1,
                    "page_size": 100,
                    "total": 2,
                },
                headers={"x-correlation-id": "corr-lakes-1"},
                duration_seconds=0.04,
            ),
            f"{base}/api/v1/lakes?page=2&limit=100": HttpResponseData(
                status_code=200,
                body={
                    "items": [
                        {
                            "id": "22222222-2222-4222-8222-222222222222",
                            "name": "Lago Panguipulli",
                            "region": "Los Ríos",
                            "status": "active",
                        }
                    ],
                    "page": 2,
                    "page_size": 100,
                    "total": 2,
                },
                headers={"x-correlation-id": "corr-lakes-2"},
                duration_seconds=0.05,
            ),
        }
    )

    report = verify_deployment(
        f"{base}/",
        transport=transport,
        expected_commit="349e8b6",
    )

    assert report.passed is True
    assert report.base_url == base
    assert report.api_version == "v1"
    assert report.deployed_commit == "349e8b67ddc6369337f2711d1613db91cef07109"
    assert report.lake_found is True
    assert report.matched_lake_name == "Lago Panguipulli"
    assert report.matched_lake_region == "Los Ríos"
    assert report.catalog_total_lakes == 2
    assert len(transport.requested_urls) == 4
    markdown = format_report_markdown(report)
    assert "Lago Panguipulli" in markdown
    assert base in markdown


def test_verify_deployment_fails_on_commit_mismatch_and_missing_lake():
    base = "https://staging.aquabloomsur.example"
    transport = StubTransport(
        {
            f"{base}/api/v1/version": HttpResponseData(
                status_code=200,
                body={
                    "service": "AquaBloom Sur",
                    "version": "v1",
                    "commit": "0000000",
                },
                headers={},
                duration_seconds=0.01,
            ),
            f"{base}/api/v1/health/dependencies": HttpResponseData(
                status_code=200,
                body={
                    "service": "AquaBloom Sur",
                    "version": "v1",
                    "commit": "0000000",
                    "status": "degraded",
                    "database": {"status": "ok"},
                    "dependencies": {},
                    "unhealthy_dependencies": ["satellite"],
                },
                headers={},
                duration_seconds=0.01,
            ),
            f"{base}/api/v1/lakes?page=1&limit=100": HttpResponseData(
                status_code=200,
                body={
                    "items": [
                        {
                            "id": "11111111-1111-4111-8111-111111111111",
                            "name": "Lago Villarrica",
                            "region": "Araucanía",
                            "status": "active",
                        }
                    ],
                    "page": 1,
                    "page_size": 100,
                    "total": 1,
                },
                headers={},
                duration_seconds=0.01,
            ),
        }
    )

    report = verify_deployment(
        base,
        transport=transport,
        expected_commit="349e8b6",
    )

    assert report.passed is False
    assert report.lake_found is False
    assert all(check.status == "failed" for check in report.checks)


def test_verify_deployment_allows_degraded_only_when_db_is_ok_and_opted_in():
    base = "https://staging.aquabloomsur.example"
    responses = {
        f"{base}/api/v1/version": HttpResponseData(
            status_code=200,
            body={"service": "AquaBloom Sur", "version": "v1", "commit": "349e8b6"},
            headers={},
            duration_seconds=0.01,
        ),
        f"{base}/api/v1/health/dependencies": HttpResponseData(
            status_code=200,
            body={
                "service": "AquaBloom Sur",
                "version": "v1",
                "commit": "349e8b6",
                "status": "degraded",
                "database": {"status": "ok"},
                "dependencies": {},
                "unhealthy_dependencies": ["satellite", "scientific"],
            },
            headers={},
            duration_seconds=0.01,
        ),
        f"{base}/api/v1/lakes?page=1&limit=100": HttpResponseData(
            status_code=200,
            body={
                "items": [
                    {
                        "id": "22222222-2222-4222-8222-222222222222",
                        "name": "Lago Panguipulli",
                        "region": "Los Ríos",
                        "status": "active",
                    }
                ],
                "page": 1,
                "page_size": 100,
                "total": 1,
            },
            headers={},
            duration_seconds=0.01,
        ),
    }

    strict_report = verify_deployment(
        base,
        transport=StubTransport(responses),
        expected_commit="349e8b6",
    )
    assert strict_report.passed is False

    relaxed_report = verify_deployment(
        base,
        transport=StubTransport(responses),
        expected_commit="349e8b6",
        allow_degraded_dependencies=True,
    )
    assert relaxed_report.passed is True


def test_verify_deployment_integrates_with_real_gateway_routes(
    monkeypatch: pytest.MonkeyPatch,
):
    candidate_settings = Settings(
        _env_file=None,
        environment="staging",
        database_url="postgresql://aquabloom@localhost:5432/aquabloom",
        supabase_url="https://example.supabase.co",
        supabase_key="test-key",
        supabase_jwt_secret=None,
        internal_service_token=None,
        git_sha="349e8b6",
    )

    class FakeHttpResponse:
        status_code = 200

        def json(self) -> dict[str, str]:
            return {"status": "ok"}

    class FakeAsyncClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, _url: str, headers: dict[str, str] | None = None):
            return FakeHttpResponse()

    def fake_db_checker() -> dict[str, Any]:
        return {"status": "ok", "detail": "Conectado"}

    # Esta prueba verifica el script post-despliegue, no la consulta SQL del catálogo
    # (cubierta contra PostgreSQL real en `test_lakes_pg.py`).
    def fake_list_lakes(*_args, **_kwargs) -> dict[str, Any]:
        return {
            "items": [
                {
                    "id": "44444444-4444-4444-8444-444444444444",
                    "name": "Lago Panguipulli",
                    "region": "Los Ríos",
                    "description": "Lago glaciar del sur de Chile",
                    "status": "active",
                    "stations_count": 3,
                }
            ],
            "page": 1,
            "page_size": 100,
            "total": 1,
        }

    monkeypatch.setattr(service_lakes, "list_lakes", fake_list_lakes)
    original_overrides = app.dependency_overrides.copy()
    app.dependency_overrides[get_system_settings] = lambda: candidate_settings
    app.dependency_overrides[get_health_settings] = lambda: candidate_settings
    app.dependency_overrides[get_database_health_checker] = lambda: fake_db_checker
    app.dependency_overrides[get_health_http_client_factory] = (
        lambda: lambda _timeout: FakeAsyncClient()
    )

    try:
        base = "https://api.aquabloomsur.example"
        with TestClient(app, base_url=base) as test_client:
            report = verify_deployment(
                base,
                transport=GatewayTestClientTransport(test_client),
                expected_commit="349e8b6",
            )
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)

    assert report.passed is True
    assert report.deployed_commit == "349e8b6"
    assert report.health_status == "ok"
    assert report.matched_lake_name == "Lago Panguipulli"
    assert all(check.correlation_id for check in report.checks)


def test_cli_rejects_http_and_exports_json_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    exit_http = verify_mod.main(["--base-url", "http://localhost:5000"])
    assert exit_http == 2
    assert "https://" in capsys.readouterr().err

    base = "https://staging.aquabloomsur.example"
    stub = StubTransport(
        {
            f"{base}/api/v1/version": HttpResponseData(
                status_code=200,
                body={"service": "AquaBloom Sur", "version": "v1", "commit": "349e8b6"},
                headers={"x-correlation-id": "corr-1"},
                duration_seconds=0.01,
            ),
            f"{base}/api/v1/health/dependencies": HttpResponseData(
                status_code=200,
                body={
                    "service": "AquaBloom Sur",
                    "version": "v1",
                    "commit": "349e8b6",
                    "status": "ok",
                    "database": {"status": "ok"},
                    "dependencies": {},
                    "unhealthy_dependencies": [],
                },
                headers={"x-correlation-id": "corr-2"},
                duration_seconds=0.01,
            ),
            f"{base}/api/v1/lakes?page=1&limit=100": HttpResponseData(
                status_code=200,
                body={
                    "items": [
                        {
                            "id": "22222222-2222-4222-8222-222222222222",
                            "name": "Lago Panguipulli",
                            "region": "Los Ríos",
                            "status": "active",
                        }
                    ],
                    "page": 1,
                    "page_size": 100,
                    "total": 1,
                },
                headers={"x-correlation-id": "corr-3"},
                duration_seconds=0.01,
            ),
        }
    )
    monkeypatch.setattr(verify_mod, "HttpxTransport", lambda **_kwargs: stub)
    out_file = tmp_path / "s3-74-report.json"

    exit_ok = verify_mod.main(
        [
            "--base-url",
            base,
            "--expected-commit",
            "349e8b6",
            "--format",
            "json",
            "--output-file",
            str(out_file),
        ]
    )

    assert exit_ok == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ticket"] == "S3-74"
    assert payload["passed"] is True
    assert payload["matched_lake_name"] == "Lago Panguipulli"
    assert out_file.is_file()
