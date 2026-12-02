"""Biblioteca: versiones de recursos (AQU-494) contra PostgreSQL 17.12 REAL.

- `GET /api/v1/library/resources/{resource_id}/versions`: solo versiones visibles, del
  número mayor al menor; 404 si no hay ninguna visible.
- `POST /api/v1/library/resources/{resource_id}/versions`: versión nueva en `draft`,
  seleccionada, con número correlativo y evento `version_created` en `library.audit`;
  400, 403, 404, 409, 422 y 429.
- `GET /api/v1/library/resources/{resource_id}/versions/{version_id}`: 404 si la versión
  es de otro recurso o no es visible.
- `PATCH /api/v1/library/resources/{resource_id}/versions/{version_id}`: solo en `draft`
  o `rejected` y con `expected_revision` vigente; suma 1 a `revision`, mantiene el estado
  y escribe `version_updated`.

Sin mocks de BD ni `dependency_overrides`. Solo se reemplazan dos constantes de
configuración (límite de versiones y de escrituras) para no crear decenas de filas.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database
from apps.api.app.domains.library import access_service_library as access
from apps.api.app.domains.library import versions_service_library

pytest_plugins = ("apps.api.tests.pg_fixtures",)

RESOURCES_PATH = "/api/v1/library/resources"


# --- Utilidades -------------------------------------------------------------------------


def _versions_path(resource_id: Any) -> str:
    return f"{RESOURCES_PATH}/{resource_id}/versions"


def _version_path(resource_id: Any, version_id: Any) -> str:
    return f"{RESOURCES_PATH}/{resource_id}/versions/{version_id}"


def _version_body(lake_id: Any, /, **overrides: Any) -> dict[str, Any]:
    body = {
        "title": "Protocolo de muestreo sintético, versión 2",
        "author": "Autora Sintética",
        "resource_type": "protocol",
        "license": "CC-BY-4.0",
        "source_url": "https://example.invalid/protocolo-v2",
        "lake_id": str(lake_id),
        "visibility": "organization",
        "description": "Agrega oxígeno disuelto.",
    }
    body.update(overrides)
    return body


def _edit_body(lake_id: Any, expected_revision: int, /, **overrides: Any) -> dict:
    return {
        **_version_body(lake_id, title="Ficha corregida"),
        "expected_revision": expected_revision,
        **overrides,
    }


def _assert_rule_error(response, status_code: int, code: str) -> None:
    assert response.status_code == status_code, response.text
    body = response.json()
    assert body["error"] == code
    assert body["message"]
    assert body["correlation_id"] == response.headers["X-Correlation-ID"]


def _resource_row(resource_id: Any) -> dict[str, Any]:
    return database.fetch_one(
        "SELECT selected_version_id, published_version_id FROM library.resources "
        "WHERE id = %s",
        (str(resource_id),),
    )


def _version_row(version_id: Any) -> dict[str, Any]:
    return database.fetch_one(
        "SELECT number, revision, status, title FROM library.versions WHERE id = %s",
        (str(version_id),),
    )


def _audit_actions(resource_id: Any) -> list[tuple[str, str]]:
    rows = database.fetch_all(
        """
        SELECT action, version_id FROM library.audit
        WHERE resource_id = %s
        ORDER BY created_at, action
        """,
        (str(resource_id),),
    )
    return [(row["action"], str(row["version_id"])) for row in rows]


def _version_count(resource_id: Any) -> int:
    row = database.fetch_one(
        "SELECT count(*) AS total FROM library.versions WHERE resource_id = %s",
        (str(resource_id),),
    )
    return int(row["total"])


@pytest.fixture
def library_world(
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_organization: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
    create_pg_library_resource: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    """Organización con autor (propietario), admin, miembro, auditor y un externo.

    El recurso tiene una versión 1 publicada con visibilidad `organization`.
    """
    author = create_pg_user(role="investigador")
    org_admin = create_pg_user(role="investigador")
    member = create_pg_user(role="investigador")
    auditor_owner = create_pg_user(role="auditor")
    outsider = create_pg_user(role="investigador")
    org = create_pg_organization(
        members=[
            (author, "member"),
            (org_admin, "admin"),
            (member, "member"),
            (auditor_owner, "member"),
        ]
    )
    create_pg_organization(members=[(outsider, "member")])
    lake = create_pg_lake(organization_id=org["id"])
    resource = create_pg_library_resource(
        organization_id=org["id"],
        owner=author,
        lake_id=lake["id"],
        status="published",
        visibility="organization",
    )
    return {
        "author": author,
        "org_admin": org_admin,
        "member": member,
        "auditor_owner": auditor_owner,
        "outsider": outsider,
        "org": org,
        "lake": lake,
        "resource_id": resource["resource_id"],
        "v1_id": resource["id"],
    }


# --- GET lista ---------------------------------------------------------------------------


def test_list_returns_visible_versions_newest_first_by_role(
    api_client: TestClient, library_world, add_pg_library_version
):
    world = library_world
    draft = add_pg_library_version(
        world["resource_id"],
        created_by=world["author"],
        lake_id=world["lake"]["id"],
        status="draft",
        visibility="organization",
    )

    def numbers(user_key: str) -> list[int] | int:
        response = api_client.get(
            _versions_path(world["resource_id"]), headers=world[user_key]["headers"]
        )
        if response.status_code != 200:
            return response.status_code
        assert set(response.json()) == {"items"}
        return [item["number"] for item in response.json()["items"]]

    # Propietario y admin de la organización ven también el borrador.
    assert numbers("author") == [2, 1]
    assert numbers("org_admin") == [2, 1]
    # Un miembro sin rol de revisión solo ve la publicada `organization`.
    assert numbers("member") == [1]
    # Alguien de otra organización no ve ninguna: 404.
    assert numbers("outsider") == 404

    items = api_client.get(
        _versions_path(world["resource_id"]), headers=world["author"]["headers"]
    ).json()["items"]
    assert items[0]["id"] == str(draft["id"])
    assert items[0]["resource_id"] == str(world["resource_id"])
    assert items[0]["selected_version_id"] == str(draft["id"])
    assert items[1]["published_version_id"] == str(world["v1_id"])


def test_list_hides_published_private_version_from_reviewers(
    api_client: TestClient,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_library_resource,
):
    owner = create_pg_user(role="investigador")
    org_admin = create_pg_user(role="supervisor")
    org = create_pg_organization(members=[(owner, "member"), (org_admin, "admin")])
    lake = create_pg_lake(organization_id=org["id"])
    resource = create_pg_library_resource(
        organization_id=org["id"],
        owner=owner,
        lake_id=lake["id"],
        status="published",
        visibility="private",
    )

    hidden = api_client.get(
        _versions_path(resource["resource_id"]), headers=org_admin["headers"]
    )
    visible = api_client.get(
        _versions_path(resource["resource_id"]), headers=owner["headers"]
    )

    _assert_rule_error(hidden, 404, "not_found")
    assert visible.status_code == 200
    assert [item["id"] for item in visible.json()["items"]] == [str(resource["id"])]


def test_list_of_missing_resource_returns_404_and_requires_bearer(
    api_client: TestClient, library_world
):
    world = library_world
    missing = api_client.get(
        _versions_path(uuid4()), headers=world["author"]["headers"]
    )
    no_token = api_client.get(_versions_path(world["resource_id"]))

    _assert_rule_error(missing, 404, "not_found")
    assert no_token.status_code == 401


# --- GET detalle ------------------------------------------------------------------------


def test_detail_returns_visible_version_and_404_otherwise(
    api_client: TestClient,
    library_world,
    add_pg_library_version,
    create_pg_library_resource,
):
    world = library_world
    draft = add_pg_library_version(
        world["resource_id"],
        created_by=world["author"],
        lake_id=world["lake"]["id"],
        status="draft",
        visibility="organization",
    )
    other = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=world["lake"]["id"],
        status="published",
        visibility="public",
    )

    ok = api_client.get(
        _version_path(world["resource_id"], draft["id"]),
        headers=world["author"]["headers"],
    )
    member_on_draft = api_client.get(
        _version_path(world["resource_id"], draft["id"]),
        headers=world["member"]["headers"],
    )
    wrong_resource = api_client.get(
        _version_path(world["resource_id"], other["id"]),
        headers=world["author"]["headers"],
    )
    missing = api_client.get(
        _version_path(world["resource_id"], uuid4()),
        headers=world["author"]["headers"],
    )

    assert ok.status_code == 200, ok.text
    assert ok.json()["id"] == str(draft["id"])
    assert ok.json()["status"] == "draft"
    _assert_rule_error(member_on_draft, 404, "not_found")
    _assert_rule_error(wrong_resource, 404, "not_found")
    _assert_rule_error(missing, 404, "not_found")


# --- POST -------------------------------------------------------------------------------


def test_create_version_selects_it_and_audits_in_one_transaction(
    api_client: TestClient, library_world
):
    world = library_world
    response = api_client.post(
        _versions_path(world["resource_id"]),
        json=_version_body(world["lake"]["id"]),
        headers=world["author"]["headers"],
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["resource_id"] == str(world["resource_id"])
    assert body["number"] == 2
    assert body["revision"] == 1
    assert body["status"] == "draft"
    assert body["title"] == "Protocolo de muestreo sintético, versión 2"
    assert body["selected_version_id"] == body["id"]
    # La versión publicada sigue siendo la 1.
    assert body["published_version_id"] == str(world["v1_id"])

    resource = _resource_row(world["resource_id"])
    assert str(resource["selected_version_id"]) == body["id"]
    assert str(resource["published_version_id"]) == str(world["v1_id"])
    assert _audit_actions(world["resource_id"]) == [("version_created", body["id"])]

    listed = api_client.get(
        _versions_path(world["resource_id"]), headers=world["author"]["headers"]
    ).json()["items"]
    assert [item["number"] for item in listed] == [2, 1]


def test_concurrent_creates_get_consecutive_numbers(
    api_client: TestClient, library_world
):
    world = library_world

    def create(_):
        return api_client.post(
            _versions_path(world["resource_id"]),
            json=_version_body(world["lake"]["id"]),
            headers=world["author"]["headers"],
        )

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(create, range(4)))

    assert [r.status_code for r in responses] == [201] * 4, [r.text for r in responses]
    assert sorted(r.json()["number"] for r in responses) == [2, 3, 4, 5]
    selected = str(_resource_row(world["resource_id"])["selected_version_id"])
    assert selected in {r.json()["id"] for r in responses}


@pytest.mark.parametrize("user_key", ["org_admin", "member", "auditor_owner"])
def test_create_version_requires_owner_and_library_author(
    api_client: TestClient, library_world, create_pg_library_resource, user_key
):
    world = library_world
    resource_id = world["resource_id"]
    if user_key == "auditor_owner":
        # Propietario, pero con rol global `auditor`: no es autor de biblioteca.
        resource_id = create_pg_library_resource(
            organization_id=world["org"]["id"],
            owner=world["auditor_owner"],
            lake_id=world["lake"]["id"],
            status="draft",
        )["resource_id"]

    response = api_client.post(
        _versions_path(resource_id),
        json=_version_body(world["lake"]["id"]),
        headers=world[user_key]["headers"],
    )

    _assert_rule_error(response, 403, "forbidden")
    assert _version_count(resource_id) == 1


def test_create_version_on_missing_or_invisible_resource_returns_404(
    api_client: TestClient, library_world
):
    world = library_world
    missing = api_client.post(
        _versions_path(uuid4()),
        json=_version_body(world["lake"]["id"]),
        headers=world["author"]["headers"],
    )
    outsider = api_client.post(
        _versions_path(world["resource_id"]),
        json=_version_body(world["lake"]["id"]),
        headers=world["outsider"]["headers"],
    )

    _assert_rule_error(missing, 404, "not_found")
    _assert_rule_error(outsider, 404, "not_found")
    assert _version_count(world["resource_id"]) == 1


@pytest.mark.parametrize("lake_state", ["inactive", "missing"])
def test_create_version_with_unavailable_lake_returns_400(
    api_client: TestClient, library_world, create_pg_lake, lake_state
):
    world = library_world
    lake_id = (
        create_pg_lake(organization_id=world["org"]["id"], status="inactive")["id"]
        if lake_state == "inactive"
        else uuid4()
    )

    response = api_client.post(
        _versions_path(world["resource_id"]),
        json=_version_body(lake_id),
        headers=world["author"]["headers"],
    )

    _assert_rule_error(response, 400, "invalid_request")
    assert _version_count(world["resource_id"]) == 1


def test_create_version_limit_returns_409(
    api_client: TestClient, library_world, monkeypatch
):
    world = library_world
    monkeypatch.setattr(versions_service_library, "MAX_VERSIONS_PER_RESOURCE", 2)

    first = api_client.post(
        _versions_path(world["resource_id"]),
        json=_version_body(world["lake"]["id"]),
        headers=world["author"]["headers"],
    )
    second = api_client.post(
        _versions_path(world["resource_id"]),
        json=_version_body(world["lake"]["id"]),
        headers=world["author"]["headers"],
    )

    assert first.status_code == 201, first.text
    _assert_rule_error(second, 409, "version_conflict")
    assert _version_count(world["resource_id"]) == 2


@pytest.mark.parametrize(
    "overrides",
    [
        {"source_url": "ftp://example.invalid/archivo"},
        {"source_url": "https://usuario:clave@example.invalid/x"},
        {"source_url": "https://example.invalid/con espacio"},
        {"title": ""},
        {"resource_type": "video"},
        {"visibility": "secreta"},
        {"organization_id": str(uuid4())},
    ],
)
def test_create_version_rejects_invalid_input_with_422(
    api_client: TestClient, library_world, overrides
):
    world = library_world
    response = api_client.post(
        _versions_path(world["resource_id"]),
        json=_version_body(world["lake"]["id"], **overrides),
        headers=world["author"]["headers"],
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "Validation Error"
    assert _version_count(world["resource_id"]) == 1


def test_create_version_applies_write_rate_limit_429(
    api_client: TestClient, library_world, monkeypatch
):
    world = library_world
    monkeypatch.setattr(access, "LIBRARY_WRITE_MAX_ATTEMPTS", 1)

    first = api_client.post(
        _versions_path(world["resource_id"]),
        json=_version_body(world["lake"]["id"]),
        headers=world["author"]["headers"],
    )
    second = api_client.post(
        _versions_path(world["resource_id"]),
        json=_version_body(world["lake"]["id"]),
        headers=world["author"]["headers"],
    )

    assert first.status_code == 201, first.text
    assert second.status_code == 429
    assert int(second.headers["Retry-After"]) >= 1
    assert _version_count(world["resource_id"]) == 2


# --- PATCH ------------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["draft", "rejected"])
def test_update_version_bumps_revision_keeps_status_and_audits(
    api_client: TestClient, library_world, add_pg_library_version, status
):
    world = library_world
    version = add_pg_library_version(
        world["resource_id"],
        created_by=world["author"],
        lake_id=world["lake"]["id"],
        status=status,
    )

    response = api_client.patch(
        _version_path(world["resource_id"], version["id"]),
        json=_edit_body(world["lake"]["id"], 1),
        headers=world["author"]["headers"],
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision"] == 2
    assert body["status"] == status
    assert body["title"] == "Ficha corregida"
    assert _version_row(version["id"]) == {
        "number": 2,
        "revision": 2,
        "status": status,
        "title": "Ficha corregida",
    }
    assert _audit_actions(world["resource_id"]) == [
        ("version_updated", str(version["id"]))
    ]


def test_update_version_with_stale_revision_returns_409(
    api_client: TestClient, library_world, add_pg_library_version
):
    world = library_world
    version = add_pg_library_version(
        world["resource_id"], created_by=world["author"], lake_id=world["lake"]["id"]
    )

    first = api_client.patch(
        _version_path(world["resource_id"], version["id"]),
        json=_edit_body(world["lake"]["id"], 1),
        headers=world["author"]["headers"],
    )
    stale = api_client.patch(
        _version_path(world["resource_id"], version["id"]),
        json=_edit_body(world["lake"]["id"], 1, title="Otra edición"),
        headers=world["author"]["headers"],
    )

    assert first.status_code == 200, first.text
    _assert_rule_error(stale, 409, "version_conflict")
    assert "revisión" in stale.json()["message"]
    assert _version_row(version["id"])["revision"] == 2
    assert _version_row(version["id"])["title"] == "Ficha corregida"


@pytest.mark.parametrize("status", ["in_review", "approved", "published"])
def test_update_version_in_non_editable_state_returns_409(
    api_client: TestClient, library_world, add_pg_library_version, status
):
    world = library_world
    if status == "published":
        version_id = world["v1_id"]
    else:
        version_id = add_pg_library_version(
            world["resource_id"],
            created_by=world["author"],
            lake_id=world["lake"]["id"],
            status=status,
            visibility="organization",
        )["id"]

    response = api_client.patch(
        _version_path(world["resource_id"], version_id),
        json=_edit_body(world["lake"]["id"], 1),
        headers=world["author"]["headers"],
    )

    _assert_rule_error(response, 409, "version_conflict")
    assert "draft o rejected" in response.json()["message"]
    assert _version_row(version_id)["revision"] == 1
    assert _audit_actions(world["resource_id"]) == []


def test_update_version_requires_owner_and_hides_other_resources(
    api_client: TestClient,
    library_world,
    add_pg_library_version,
    create_pg_library_resource,
):
    world = library_world
    version = add_pg_library_version(
        world["resource_id"],
        created_by=world["author"],
        lake_id=world["lake"]["id"],
        visibility="organization",
    )
    other = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=world["lake"]["id"],
    )

    not_owner = api_client.patch(
        _version_path(world["resource_id"], version["id"]),
        json=_edit_body(world["lake"]["id"], 1),
        headers=world["org_admin"]["headers"],
    )
    invisible = api_client.patch(
        _version_path(world["resource_id"], version["id"]),
        json=_edit_body(world["lake"]["id"], 1),
        headers=world["member"]["headers"],
    )
    wrong_resource = api_client.patch(
        _version_path(world["resource_id"], other["id"]),
        json=_edit_body(world["lake"]["id"], 1),
        headers=world["author"]["headers"],
    )

    _assert_rule_error(not_owner, 403, "forbidden")
    _assert_rule_error(invisible, 404, "not_found")
    _assert_rule_error(wrong_resource, 404, "not_found")
    assert _version_row(version["id"])["revision"] == 1


def test_update_version_with_unavailable_lake_returns_400(
    api_client: TestClient, library_world, add_pg_library_version
):
    world = library_world
    version = add_pg_library_version(
        world["resource_id"], created_by=world["author"], lake_id=world["lake"]["id"]
    )

    response = api_client.patch(
        _version_path(world["resource_id"], version["id"]),
        json=_edit_body(uuid4(), 1),
        headers=world["author"]["headers"],
    )

    _assert_rule_error(response, 400, "invalid_request")
    assert _version_row(version["id"])["revision"] == 1


@pytest.mark.parametrize(
    "overrides",
    [
        {"expected_revision": 0},
        {"expected_revision": True},
        {"expected_revision": None},
        {"source_url": "javascript:alert(1)"},
    ],
)
def test_update_version_rejects_invalid_input_with_422(
    api_client: TestClient, library_world, add_pg_library_version, overrides
):
    world = library_world
    version = add_pg_library_version(
        world["resource_id"], created_by=world["author"], lake_id=world["lake"]["id"]
    )

    response = api_client.patch(
        _version_path(world["resource_id"], version["id"]),
        json=_edit_body(world["lake"]["id"], 1, **overrides),
        headers=world["author"]["headers"],
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "Validation Error"
    assert _version_row(version["id"])["revision"] == 1


def test_update_version_requires_bearer(
    api_client: TestClient, library_world, add_pg_library_version
):
    world = library_world
    version = add_pg_library_version(
        world["resource_id"], created_by=world["author"], lake_id=world["lake"]["id"]
    )

    response = api_client.patch(
        _version_path(world["resource_id"], version["id"]),
        json=_edit_body(world["lake"]["id"], 1),
    )

    assert response.status_code == 401
