"""Pruebas aisladas del entorno del módulo de biblioteca en Core (S3-04)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Generator
from contextlib import ExitStack
from typing import Any

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from apps.api.app.core.auth import AuthException, verify_supabase_jwt
from apps.api.app.core.config import Settings
from apps.api.app.core.handlers import auth_exception_handler
from apps.api.app.domains.library.controller_library import (
    get_library_settings,
    register_library_module,
)
from apps.api.app.domains.library.domain_library import (
    LIBRARY_READ_PERMISSION,
    LIBRARY_STATUS_ROUTE,
)
from apps.api.app.domains.library.model_library import (
    LIBRARY_RESOURCES_TABLE,
    get_library_environment_snapshot,
)
from apps.api.app.domains.library.service_library import (
    collect_application_route_paths,
    verify_library_module_startup,
)
from apps.api.app.main import app as core_app


def _build_settings(
    *,
    enabled: bool,
    environment: str = "test",
) -> Settings:
    return Settings(
        _env_file=None,
        environment=environment,
        library_module_enabled=enabled,
        supabase_url="https://example.supabase.co",
        supabase_key="test-service-key",
    )


def _create_isolated_library_app(
    *,
    enabled: bool,
    environment: str = "test",
    user_payload: dict[str, Any] | None = None,
) -> FastAPI:
    isolated_settings = _build_settings(
        enabled=enabled,
        environment=environment,
    )
    isolated_app = FastAPI()

    @isolated_app.exception_handler(StarletteHTTPException)
    async def _http_exception_handler(_request, exc):
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "error": "Not Found" if exc.status_code == 404 else "HTTP Error",
                "message": str(exc.detail),
            },
        )

    isolated_app.add_exception_handler(AuthException, auth_exception_handler)
    register_library_module(isolated_app, config=isolated_settings)
    isolated_app.dependency_overrides[get_library_settings] = (
        lambda: isolated_settings
    )
    if user_payload is not None:
        isolated_app.dependency_overrides[verify_supabase_jwt] = (
            lambda: user_payload
        )
    return isolated_app


@pytest.fixture
def isolated_client_factory() -> Generator[Callable[..., TestClient], None, None]:
    """Crea TestClients sobre apps FastAPI independientes y los cierra al final."""
    with ExitStack() as stack:

        def _make_client(
            *,
            enabled: bool,
            environment: str = "test",
            user_payload: dict[str, Any] | None = None,
        ) -> TestClient:
            test_app = _create_isolated_library_app(
                enabled=enabled,
                environment=environment,
                user_payload=user_payload,
            )
            return stack.enter_context(TestClient(test_app))

        yield _make_client


@pytest.fixture
def core_app_client() -> Generator[Callable[..., TestClient], None, None]:
    """Fixture con limpieza garantizada de dependency_overrides sobre Core."""
    previous_overrides = dict(core_app.dependency_overrides)
    with ExitStack() as stack:

        def _make_core_client(
            *,
            enabled: bool,
            environment: str = "test",
            user_payload: dict[str, Any] | None = None,
        ) -> TestClient:
            test_settings = _build_settings(
                enabled=enabled,
                environment=environment,
            )
            core_app.dependency_overrides[get_library_settings] = (
                lambda: test_settings
            )
            if user_payload is not None:
                core_app.dependency_overrides[verify_supabase_jwt] = (
                    lambda: user_payload
                )
            return stack.enter_context(TestClient(core_app))

        try:
            yield _make_core_client
        finally:
            core_app.dependency_overrides.clear()
            core_app.dependency_overrides.update(previous_overrides)


def test_library_module_is_disabled_by_default(isolated_client_factory):
    client = isolated_client_factory(enabled=False)

    response = client.get(LIBRARY_STATUS_ROUTE)

    assert response.status_code == 404
    assert response.json() == {
        "error": "Not Found",
        "message": "El módulo de biblioteca no está habilitado.",
    }


def test_library_module_requires_core_authentication_when_enabled(
    isolated_client_factory,
):
    client = isolated_client_factory(enabled=True)

    response = client.get(LIBRARY_STATUS_ROUTE)

    assert response.status_code == 401
    assert response.json()["message"] == "Not authenticated"


def test_library_module_rejects_unauthorized_core_role(
    isolated_client_factory,
):
    client = isolated_client_factory(
        enabled=True,
        user_payload={"sub": "user-sin-permisos", "role": "invitado"},
    )

    response = client.get(LIBRARY_STATUS_ROUTE)

    assert response.status_code == 403
    assert response.json()["message"] == "Permisos insuficientes"


@pytest.mark.parametrize(
    "user_payload",
    [
        {"sub": "admin-1", "role": "administrador"},
        {"sub": "sup-1", "role": "supervisor"},
        {"sub": "inv-1", "role": "investigador"},
        {"sub": "aud-1", "role": "auditor"},
        {"sub": "explicit-1", "permissions": [LIBRARY_READ_PERMISSION]},
    ],
)
def test_library_module_accepts_core_authorized_users_and_reports_startup(
    core_app_client,
    user_payload,
):
    client = core_app_client(
        enabled=True,
        environment="test",
        user_payload=user_payload,
    )

    response = client.get(
        LIBRARY_STATUS_ROUTE,
        headers={"X-Correlation-ID": "trace-library-s304"},
    )

    assert response.status_code == 200
    assert response.headers["x-correlation-id"] == "trace-library-s304"
    assert response.json() == {
        "module": "library",
        "status": "ready",
        "enabled": True,
        "environment": "test",
        "authorization": {
            "provider": "core_supabase_jwt_rbac",
            "required_permission": LIBRARY_READ_PERMISSION,
            "authenticated_subject": user_payload["sub"],
        },
        "routes": [LIBRARY_STATUS_ROUTE],
    }


def test_library_model_snapshot_reads_configuration_without_mutating_globals():
    enabled_snapshot = get_library_environment_snapshot(
        _build_settings(enabled=True, environment="staging")
    )
    disabled_snapshot = get_library_environment_snapshot(
        _build_settings(enabled=False, environment="development")
    )

    assert LIBRARY_RESOURCES_TABLE == "library_resources"
    assert enabled_snapshot.enabled is True
    assert enabled_snapshot.environment == "staging"
    assert disabled_snapshot.enabled is False
    assert disabled_snapshot.environment == "development"


def test_verify_library_module_startup_logs_enabled_and_disabled_states(caplog):
    caplog.set_level(logging.INFO)
    enabled_settings = _build_settings(enabled=True, environment="test")
    disabled_settings = _build_settings(enabled=False, environment="test")

    startup_status = verify_library_module_startup(
        core_app,
        config=enabled_settings,
    )

    assert startup_status.module == "library"
    assert startup_status.status == "ready"
    assert startup_status.enabled is True
    assert LIBRARY_STATUS_ROUTE in startup_status.routes
    assert any(
        "Arranque del módulo de biblioteca verificado" in record.getMessage()
        and "enabled=True" in record.getMessage()
        for record in caplog.records
    )

    disabled_status = verify_library_module_startup(
        core_app,
        config=disabled_settings,
    )
    assert disabled_status.status == "disabled"
    assert disabled_status.enabled is False


def test_verify_library_module_startup_fails_if_router_not_mounted():
    bare_app = FastAPI()

    with pytest.raises(RuntimeError, match="no registró la ruta"):
        verify_library_module_startup(
            bare_app,
            config=_build_settings(enabled=True),
        )


def test_collect_application_route_paths_handles_nested_routers_and_mounts():
    outer_app = FastAPI()
    api_router = APIRouter(prefix="/api/v1")
    nested_router = APIRouter(prefix="/library")

    @nested_router.get("/status")
    def _nested_status():
        return {"ok": True}

    api_router.include_router(nested_router)
    outer_app.include_router(api_router)

    mounted_sub_app = FastAPI()

    @mounted_sub_app.get("/ping")
    def _mounted_ping():
        return {"pong": True}

    outer_app.mount("/mounted", mounted_sub_app)

    collected = collect_application_route_paths(outer_app)

    assert "/api/v1/library/status" in collected
    assert "/mounted/ping" in collected
