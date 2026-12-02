"""Biblioteca: archivo de la versión (AQU-500) contra PostgreSQL 17.12 REAL.

- `PUT .../file`: bytes en `library.files.content`, `content_type` fijo, revisión + 1 y
  evento `file_uploaded`; 400 (nombre y UTF-8), 403, 404, 409 (estado, revisión,
  cuota), 413 y 415.
- `GET .../file`: cabeceras `text/plain; charset=utf-8`, `Content-Disposition`,
  `X-Content-SHA256` y `no-store`; 404 y 409 con el checksum alterado.
- `DELETE .../file`: 204 sin cuerpo, revisión + 1, `file_deleted`; 403, 404, 409 y MFA
  reciente en producción.

Sin mocks de BD ni `dependency_overrides`. Solo se reemplazan constantes de
configuración (cuota) y el indicador de entorno de producción.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database
from apps.api.app.domains.library import files_controller_library, files_service_library

pytest_plugins = ("apps.api.tests.pg_fixtures",)

MARKDOWN = (
    "# Protocolo de muestreo\n\nRegistrar turbidez y temperatura en la estación.\n"
)
MiB = 1024 * 1024


def _file_path(resource_id: Any, version_id: Any) -> str:
    return f"/api/v1/library/resources/{resource_id}/versions/{version_id}/file"


def _put(
    client: TestClient,
    version: dict[str, Any],
    headers: dict[str, str],
    *,
    content: bytes | str = MARKDOWN,
    filename: str = "protocolo.md",
    revision: int = 1,
    content_type: str = "text/markdown",
):
    body = content.encode("utf-8") if isinstance(content, str) else content
    return client.put(
        _file_path(version["resource_id"], version["id"]),
        params={"filename": filename, "expected_revision": revision},
        content=body,
        headers={**headers, "Content-Type": content_type},
    )


def _assert_rule_error(response, status_code: int, code: str) -> None:
    assert response.status_code == status_code, response.text
    body = response.json()
    assert body["error"] == code
    assert body["message"]
    assert body["correlation_id"] == response.headers["X-Correlation-ID"]


def _file_row(version_id: Any) -> dict[str, Any] | None:
    return database.fetch_one(
        "SELECT filename, content_type, checksum, size, content FROM library.files "
        "WHERE version_id = %s",
        (str(version_id),),
    )


def _revision(version_id: Any) -> int:
    return database.fetch_one(
        "SELECT revision FROM library.versions WHERE id = %s", (str(version_id),)
    )["revision"]


def _audit_actions(version_id: Any) -> list[str]:
    rows = database.fetch_all(
        "SELECT action FROM library.audit WHERE version_id = %s ORDER BY created_at",
        (str(version_id),),
    )
    return [row["action"] for row in rows]


@pytest.fixture
def world(
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_organization: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    create_pg_library_resource: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    """Autor (propietario) con un borrador `organization`, admin, miembro y externo."""
    author = create_pg_user(role="investigador")
    org_admin = create_pg_user(role="investigador")
    member = create_pg_user(role="investigador")
    outsider = create_pg_user(role="investigador")
    org = create_pg_organization(
        members=[(author, "member"), (org_admin, "admin"), (member, "member")]
    )
    create_pg_organization(members=[(outsider, "member")])
    lake = create_pg_lake(organization_id=org["id"])
    draft = create_pg_library_resource(
        organization_id=org["id"],
        owner=author,
        lake_id=lake["id"],
        status="draft",
        visibility="organization",
    )
    return {
        "author": author,
        "org_admin": org_admin,
        "member": member,
        "outsider": outsider,
        "org": org,
        "lake": lake,
        "draft": draft,
    }


# --- PUT --------------------------------------------------------------------------------


def test_upload_stores_bytes_bumps_revision_and_audits(api_client: TestClient, world):
    response = _put(api_client, world["draft"], world["author"]["headers"])

    assert response.status_code == 200, response.text
    body = response.json()
    checksum = hashlib.sha256(MARKDOWN.encode("utf-8")).hexdigest()
    assert body["id"] == str(world["draft"]["id"])
    assert body["revision"] == 2
    assert body["status"] == "draft"
    assert body["file"] == {
        "filename": "protocolo.md",
        "content_type": "text/plain; charset=utf-8",
        "checksum": checksum,
        "size": len(MARKDOWN.encode("utf-8")),
    }
    row = _file_row(world["draft"]["id"])
    assert bytes(row["content"]) == MARKDOWN.encode("utf-8")
    assert row["content_type"] == "text/plain; charset=utf-8"
    assert _audit_actions(world["draft"]["id"]) == ["file_uploaded"]


def test_upload_replaces_existing_file_with_current_revision(
    api_client: TestClient, world
):
    first = _put(api_client, world["draft"], world["author"]["headers"])
    second = _put(
        api_client,
        world["draft"],
        world["author"]["headers"],
        content="Notas nuevas.\n",
        filename="notas.txt",
        revision=2,
    )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert second.json()["revision"] == 3
    assert second.json()["file"]["filename"] == "notas.txt"
    assert bytes(_file_row(world["draft"]["id"])["content"]) == b"Notas nuevas.\n"
    assert _audit_actions(world["draft"]["id"]) == ["file_uploaded", "file_uploaded"]


@pytest.mark.parametrize(
    "content_type",
    [
        "text/plain",
        "text/plain; charset=utf-8",
        "application/octet-stream",
        "TEXT/MARKDOWN",
    ],
)
def test_upload_accepts_allowed_content_types(
    api_client: TestClient, world, content_type
):
    response = _put(
        api_client,
        world["draft"],
        world["author"]["headers"],
        content_type=content_type,
    )

    assert response.status_code == 200, response.text
    assert response.json()["file"]["content_type"] == "text/plain; charset=utf-8"


@pytest.mark.parametrize("content_type", ["application/json", "image/png", "text/html"])
def test_upload_with_unsupported_content_type_returns_415(
    api_client: TestClient, world, content_type
):
    response = _put(
        api_client,
        world["draft"],
        world["author"]["headers"],
        content_type=content_type,
    )

    assert response.status_code == 415, response.text
    assert _file_row(world["draft"]["id"]) is None


def test_upload_limit_is_one_mebibyte(api_client: TestClient, world):
    too_large = _put(
        api_client, world["draft"], world["author"]["headers"], content=b"a" * (MiB + 1)
    )
    exact = _put(
        api_client, world["draft"], world["author"]["headers"], content=b"a" * MiB
    )

    assert too_large.status_code == 413, too_large.text
    assert exact.status_code == 200, exact.text
    assert exact.json()["file"]["size"] == MiB


@pytest.mark.parametrize(
    "filename",
    [
        "protocolo.pdf",
        "protocolo",
        ".md",
        "../protocolo.md",
        "carpeta/protocolo.md",
        "carpeta\\protocolo.md",
        'comillas".md',
        "control\x01.md",
    ],
)
def test_upload_with_invalid_filename_returns_400(
    api_client: TestClient, world, filename
):
    response = _put(
        api_client, world["draft"], world["author"]["headers"], filename=filename
    )

    _assert_rule_error(response, 400, "invalid_request")
    assert _file_row(world["draft"]["id"]) is None


@pytest.mark.parametrize("content", [b"\xff\xfe\xfa", b"texto\x00nulo", b""])
def test_upload_with_invalid_or_empty_text_returns_400(
    api_client: TestClient, world, content
):
    response = _put(
        api_client, world["draft"], world["author"]["headers"], content=content
    )

    _assert_rule_error(response, 400, "invalid_request")
    assert _file_row(world["draft"]["id"]) is None


@pytest.mark.parametrize(
    "params",
    [
        {"filename": "", "expected_revision": 1},
        {"filename": "a" * 78 + ".md", "expected_revision": 1},
        {"filename": "protocolo.md", "expected_revision": 0},
        {"filename": "protocolo.md"},
    ],
)
def test_upload_validates_query_parameters_with_422(
    api_client: TestClient, world, params
):
    response = api_client.put(
        _file_path(world["draft"]["resource_id"], world["draft"]["id"]),
        params=params,
        content=MARKDOWN.encode(),
        headers={**world["author"]["headers"], "Content-Type": "text/markdown"},
    )

    assert response.status_code == 422, response.text


def test_upload_with_stale_revision_returns_409(api_client: TestClient, world):
    response = _put(api_client, world["draft"], world["author"]["headers"], revision=2)

    _assert_rule_error(response, 409, "version_conflict")
    assert "revisión" in response.json()["message"]
    assert _revision(world["draft"]["id"]) == 1


@pytest.mark.parametrize("status", ["in_review", "approved", "published"])
def test_upload_on_non_editable_version_returns_409(
    api_client: TestClient, world, add_pg_library_version, status
):
    version = add_pg_library_version(
        world["draft"]["resource_id"],
        created_by=world["author"],
        lake_id=world["lake"]["id"],
        status=status,
        visibility="organization",
    )
    version = {**version, "resource_id": world["draft"]["resource_id"]}

    response = _put(api_client, version, world["author"]["headers"])

    _assert_rule_error(response, 409, "version_conflict")
    assert "draft o rejected" in response.json()["message"]


def test_upload_on_rejected_version_is_allowed(
    api_client: TestClient, world, add_pg_library_version
):
    version = add_pg_library_version(
        world["draft"]["resource_id"],
        created_by=world["author"],
        lake_id=world["lake"]["id"],
        status="rejected",
    )

    response = _put(
        api_client,
        {**version, "resource_id": world["draft"]["resource_id"]},
        world["author"]["headers"],
    )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "rejected"


def test_upload_requires_owner_and_hides_invisible_versions(
    api_client: TestClient, world, create_pg_library_resource
):
    private_draft = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=world["lake"]["id"],
        status="draft",
        visibility="private",
    )

    not_owner = _put(api_client, world["draft"], world["org_admin"]["headers"])
    member = _put(api_client, private_draft, world["member"]["headers"])
    outsider = _put(api_client, world["draft"], world["outsider"]["headers"])
    missing = _put(
        api_client,
        {"resource_id": world["draft"]["resource_id"], "id": uuid4()},
        world["author"]["headers"],
    )

    _assert_rule_error(not_owner, 403, "forbidden")
    _assert_rule_error(member, 404, "not_found")
    _assert_rule_error(outsider, 404, "not_found")
    _assert_rule_error(missing, 404, "not_found")
    assert _file_row(world["draft"]["id"]) is None


def test_upload_quota_returns_409(api_client: TestClient, world, monkeypatch):
    monkeypatch.setattr(files_service_library, "MAX_OWNER_FILE_BYTES", 10)

    response = _put(api_client, world["draft"], world["author"]["headers"])

    _assert_rule_error(response, 409, "version_conflict")
    assert "cuota" in response.json()["message"]


def test_upload_quota_holds_with_concurrent_uploads_to_different_versions(
    api_client: TestClient, world, create_pg_library_resource, monkeypatch
):
    size = len(MARKDOWN.encode("utf-8"))
    # Cabe un solo archivo: dos subidas simultáneas en versiones distintas del mismo
    # propietario no pueden pasar la cuota juntas.
    monkeypatch.setattr(files_service_library, "MAX_OWNER_FILE_BYTES", size + 1)
    other = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=world["lake"]["id"],
        status="draft",
        visibility="organization",
    )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(
                lambda version: _put(api_client, version, world["author"]["headers"]),
                [world["draft"], other],
            )
        )

    assert sorted(r.status_code for r in responses) == [200, 409], [
        r.text for r in responses
    ]
    stored = database.fetch_one(
        "SELECT count(*) AS total FROM library.files WHERE version_id = ANY(%s::uuid[])",
        ([str(world["draft"]["id"]), str(other["id"])],),
    )
    assert stored["total"] == 1


def test_upload_requires_bearer(api_client: TestClient, world):
    response = _put(api_client, world["draft"], {})

    assert response.status_code == 401


# --- GET --------------------------------------------------------------------------------


def test_download_returns_bytes_with_contract_headers(api_client: TestClient, world):
    assert (
        _put(api_client, world["draft"], world["author"]["headers"]).status_code == 200
    )

    response = api_client.get(
        _file_path(world["draft"]["resource_id"], world["draft"]["id"]),
        headers=world["author"]["headers"],
    )

    assert response.status_code == 200, response.text
    assert response.content == MARKDOWN.encode("utf-8")
    assert response.headers["Content-Type"] == "text/plain; charset=utf-8"
    assert (
        response.headers["Content-Disposition"] == 'attachment; filename="protocolo.md"'
    )
    assert (
        response.headers["X-Content-SHA256"]
        == hashlib.sha256(MARKDOWN.encode("utf-8")).hexdigest()
    )
    assert response.headers["Cache-Control"] == "no-store"


def test_download_encodes_non_ascii_filename(api_client: TestClient, world):
    assert (
        _put(
            api_client,
            world["draft"],
            world["author"]["headers"],
            filename="año-ñandú.md",
        ).status_code
        == 200
    )

    response = api_client.get(
        _file_path(world["draft"]["resource_id"], world["draft"]["id"]),
        headers=world["author"]["headers"],
    )

    assert response.status_code == 200
    assert response.headers["Content-Disposition"] == (
        "attachment; filename=\"ao-and.md\"; filename*=UTF-8''a%C3%B1o-%C3%B1and%C3%BA.md"
    )


def test_download_follows_library_visibility(
    api_client: TestClient, world, add_pg_library_version
):
    assert (
        _put(api_client, world["draft"], world["author"]["headers"]).status_code == 200
    )
    path = _file_path(world["draft"]["resource_id"], world["draft"]["id"])

    # Borrador `organization`: el admin (revisor) lo ve; un miembro sin rol de
    # revisión y un externo no.
    assert (
        api_client.get(path, headers=world["org_admin"]["headers"]).status_code == 200
    )
    _assert_rule_error(
        api_client.get(path, headers=world["member"]["headers"]), 404, "not_found"
    )
    _assert_rule_error(
        api_client.get(path, headers=world["outsider"]["headers"]), 404, "not_found"
    )
    assert api_client.get(path).status_code == 401


def test_download_without_file_returns_404(api_client: TestClient, world):
    response = api_client.get(
        _file_path(world["draft"]["resource_id"], world["draft"]["id"]),
        headers=world["author"]["headers"],
    )

    _assert_rule_error(response, 404, "not_found")


def test_download_with_altered_checksum_returns_409(api_client: TestClient, world):
    assert (
        _put(api_client, world["draft"], world["author"]["headers"]).status_code == 200
    )
    database.execute(
        "UPDATE library.files SET checksum = %s WHERE version_id = %s",
        ("0" * 64, str(world["draft"]["id"])),
    )

    response = api_client.get(
        _file_path(world["draft"]["resource_id"], world["draft"]["id"]),
        headers=world["author"]["headers"],
    )

    _assert_rule_error(response, 409, "version_conflict")


# --- DELETE -----------------------------------------------------------------------------


def _delete(client: TestClient, version: dict[str, Any], headers, *, revision: int):
    return client.delete(
        _file_path(version["resource_id"], version["id"]),
        params={"expected_revision": revision},
        headers=headers,
    )


def test_delete_returns_204_bumps_revision_and_audits(api_client: TestClient, world):
    assert (
        _put(api_client, world["draft"], world["author"]["headers"]).status_code == 200
    )

    response = _delete(
        api_client, world["draft"], world["author"]["headers"], revision=2
    )

    assert response.status_code == 204, response.text
    assert response.content == b""
    assert "content-type" not in response.headers
    assert _file_row(world["draft"]["id"]) is None
    assert _revision(world["draft"]["id"]) == 3
    assert _audit_actions(world["draft"]["id"]) == ["file_uploaded", "file_deleted"]


def test_delete_errors(api_client: TestClient, world, add_pg_library_version):
    without_file = _delete(
        api_client, world["draft"], world["author"]["headers"], revision=1
    )
    assert (
        _put(api_client, world["draft"], world["author"]["headers"]).status_code == 200
    )
    stale = _delete(api_client, world["draft"], world["author"]["headers"], revision=1)
    not_owner = _delete(
        api_client, world["draft"], world["org_admin"]["headers"], revision=2
    )
    outsider = _delete(
        api_client, world["draft"], world["outsider"]["headers"], revision=2
    )
    published = add_pg_library_version(
        world["draft"]["resource_id"],
        created_by=world["author"],
        lake_id=world["lake"]["id"],
        status="published",
        visibility="organization",
    )
    on_published = _delete(
        api_client,
        {**published, "resource_id": world["draft"]["resource_id"]},
        world["author"]["headers"],
        revision=1,
    )

    _assert_rule_error(without_file, 404, "not_found")
    _assert_rule_error(stale, 409, "version_conflict")
    _assert_rule_error(not_owner, 403, "forbidden")
    _assert_rule_error(outsider, 404, "not_found")
    _assert_rule_error(on_published, 409, "version_conflict")
    assert _file_row(world["draft"]["id"]) is not None


def test_delete_in_production_requires_recent_mfa(
    api_client: TestClient, world, create_pg_session, monkeypatch
):
    monkeypatch.setattr(files_controller_library, "is_production", lambda: True)
    assert (
        _put(api_client, world["draft"], world["author"]["headers"]).status_code == 200
    )
    without_mfa = create_pg_session(world["author"], mfa_verified=False)
    with_mfa = create_pg_session(world["author"], mfa_verified=True)

    rejected = _delete(api_client, world["draft"], without_mfa["headers"], revision=2)
    accepted = _delete(api_client, world["draft"], with_mfa["headers"], revision=2)

    assert rejected.status_code in (401, 403), rejected.text
    assert accepted.status_code == 204, accepted.text
    assert _file_row(world["draft"]["id"]) is None


def test_old_supabase_upload_route_is_gone(api_client: TestClient, world):
    response = api_client.post(
        "/api/v1/library/files",
        files={"file": ("protocolo.md", MARKDOWN.encode(), "text/markdown")},
        headers=world["author"]["headers"],
    )

    assert response.status_code in (404, 405)
