"""Biblioteca: reglas de acceso y recursos (AQU-493) contra PostgreSQL 17.12 REAL.

- Reglas de acceso (`access_service_library`): pruebas puras por rol y membresía, y una
  prueba contra la base que verifica que la regla en Python (`can_read_version`) y la del
  SQL del listado (`VISIBLE_VERSION_SQL`) coinciden en cada combinación.
- `POST /api/v1/library/resources`: 201 con la transacción completa (recurso, versión 1 y
  evento en `library.audit`), 400, 403, 409, 422 y 429.
- `GET /api/v1/library/resources` y `GET /api/v1/library/resources/{resource_id}`:
  visibilidad filtrada antes de paginar, `total` solo con lo visible, y 404.

Sin mocks de BD ni `dependency_overrides`. Solo se reemplazan dos constantes de
configuración (límite de recursos y de escrituras) para no crear cientos de filas.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database
from apps.api.app.domains.library import access_model_library, resources_service_library
from apps.api.app.domains.library import access_service_library as access

pytest_plugins = ("apps.api.tests.pg_fixtures",)

RESOURCES_PATH = "/api/v1/library/resources"

GLOBAL_ROLES = ["administrador", "admin", "investigador", "supervisor", "auditor"]
ORG_ROLES = ["admin", "member", "auditor", None]


# --- Utilidades -------------------------------------------------------------------------


def _actor(
    *,
    user_id: UUID | None = None,
    global_role: str = "investigador",
    memberships: dict[UUID, str] | None = None,
) -> access.LibraryActor:
    return access.build_actor(
        user_id or uuid4(),
        global_role,
        [
            {"organization_id": org_id, "role": role}
            for org_id, role in (memberships or {}).items()
        ],
    )


def _version(
    *, organization_id: UUID, owner_id: UUID, status: str, visibility: str
) -> access.VersionAccess:
    return access.VersionAccess(
        organization_id=organization_id,
        owner_id=owner_id,
        status=status,
        visibility=visibility,
    )


def _resource_body(organization_id: Any, lake_id: Any, /, **overrides: Any) -> dict:
    body = {
        "title": "Protocolo de muestreo sintético",
        "author": "Autora Sintética",
        "resource_type": "protocol",
        "license": "CC-BY-4.0",
        "source_url": "https://example.invalid/protocolo",
        "lake_id": str(lake_id),
        "visibility": "organization",
        "description": "Registra turbidez y temperatura.",
        "organization_id": str(organization_id),
    }
    body.update(overrides)
    return body


def _org_library_counts(organization_id: Any) -> dict[str, int]:
    row = database.fetch_one(
        """
        SELECT
          (SELECT count(*) FROM library.resources WHERE organization_id = %(org)s)
            AS resources,
          (SELECT count(*) FROM library.versions AS v
             JOIN library.resources AS r ON r.id = v.resource_id
            WHERE r.organization_id = %(org)s) AS versions,
          (SELECT count(*) FROM library.audit WHERE organization_id = %(org)s) AS audit
        """,
        {"org": str(organization_id)},
    )
    return {key: int(value) for key, value in row.items()}


def _assert_rule_error(response, status_code: int, code: str) -> None:
    assert response.status_code == status_code, response.text
    body = response.json()
    assert body["error"] == code
    assert body["message"]
    assert body["correlation_id"] == response.headers["X-Correlation-ID"]


@pytest.fixture
def library_world(
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_organization: Callable[..., dict[str, Any]],
    create_pg_lake: Callable[..., dict[str, Any]],
) -> dict[str, Any]:
    """Organización con autor, revisor (`admin`), miembro, supervisor global y externos."""
    author = create_pg_user(role="investigador")
    org_admin = create_pg_user(role="investigador")
    member = create_pg_user(role="investigador")
    supervisor = create_pg_user(role="supervisor")
    outsider = create_pg_user(role="investigador")
    global_admin = create_pg_user(role="administrador")
    org = create_pg_organization(
        members=[
            (author, "member"),
            (org_admin, "admin"),
            (member, "member"),
            (supervisor, "member"),
        ]
    )
    other_org = create_pg_organization(members=[(outsider, "member")])
    lake = create_pg_lake(organization_id=org["id"])
    return {
        "author": author,
        "org_admin": org_admin,
        "member": member,
        "supervisor": supervisor,
        "outsider": outsider,
        "global_admin": global_admin,
        "org": org,
        "other_org": other_org,
        "lake": lake,
    }


# --- can_author ------------------------------------------------------------------------


@pytest.mark.parametrize("global_role", GLOBAL_ROLES)
@pytest.mark.parametrize("org_role", ORG_ROLES)
def test_can_author_by_global_and_organization_role(global_role, org_role):
    org_id = uuid4()
    actor = _actor(
        global_role=global_role,
        memberships={org_id: org_role} if org_role else {},
    )
    expected = org_role in {"admin", "member"} and global_role in {
        "administrador",
        "admin",
        "investigador",
        "supervisor",
    }
    assert access.can_author(actor, org_id) is expected


def test_can_author_requires_membership_in_that_organization():
    other_org = uuid4()
    actor = _actor(global_role="administrador", memberships={other_org: "admin"})
    assert access.can_author(actor, other_org) is True
    # El rol global no da acceso a organizaciones ajenas.
    assert access.can_author(actor, uuid4()) is False


def test_roles_are_compared_case_insensitive():
    org_id = uuid4()
    actor = _actor(global_role=" Investigador ", memberships={org_id: "MEMBER"})
    assert access.can_author(actor, org_id) is True


# --- can_read_version ------------------------------------------------------------------


@pytest.mark.parametrize(
    "status", ["draft", "in_review", "approved", "rejected", "published"]
)
@pytest.mark.parametrize("visibility", ["private", "organization", "public"])
def test_owner_with_active_membership_reads_every_version(status, visibility):
    org_id = uuid4()
    owner = _actor(memberships={org_id: "member"})
    version = _version(
        organization_id=org_id,
        owner_id=owner.user_id,
        status=status,
        visibility=visibility,
    )
    assert access.can_read_version(owner, version) is True


def test_owner_without_active_membership_follows_the_common_rules():
    org_id = uuid4()
    owner = _actor(memberships={})
    private_draft = _version(
        organization_id=org_id,
        owner_id=owner.user_id,
        status="draft",
        visibility="private",
    )
    public_published = _version(
        organization_id=org_id,
        owner_id=owner.user_id,
        status="published",
        visibility="public",
    )
    assert access.can_read_version(owner, private_draft) is False
    assert access.can_read_version(owner, public_published) is True


@pytest.mark.parametrize(
    ("visibility", "member_reads", "outsider_reads"),
    [
        ("public", True, True),
        ("organization", True, False),
        ("private", False, False),
    ],
)
def test_published_version_visibility(visibility, member_reads, outsider_reads):
    org_id = uuid4()
    version = _version(
        organization_id=org_id,
        owner_id=uuid4(),
        status="published",
        visibility=visibility,
    )
    member = _actor(memberships={org_id: "member"})
    outsider = _actor(memberships={uuid4(): "member"})
    assert access.can_read_version(member, version) is member_reads
    assert access.can_read_version(outsider, version) is outsider_reads


@pytest.mark.parametrize("global_role", ["supervisor", "administrador", "admin"])
def test_published_private_is_hidden_from_reviewers(global_role):
    org_id = uuid4()
    version = _version(
        organization_id=org_id,
        owner_id=uuid4(),
        status="published",
        visibility="private",
    )
    org_admin = _actor(memberships={org_id: "admin"})
    global_reviewer = _actor(global_role=global_role, memberships={org_id: "member"})
    assert access.can_read_version(org_admin, version) is False
    assert access.can_read_version(global_reviewer, version) is False


@pytest.mark.parametrize("status", ["draft", "in_review", "approved", "rejected"])
@pytest.mark.parametrize(
    ("global_role", "org_role", "expected"),
    [
        ("investigador", "admin", True),
        ("supervisor", "member", True),
        ("administrador", "member", True),
        ("admin", "member", True),
        ("investigador", "member", False),
        ("auditor", "member", False),
        ("administrador", None, False),
    ],
)
def test_unpublished_version_visibility(status, global_role, org_role, expected):
    org_id = uuid4()
    version = _version(
        organization_id=org_id, owner_id=uuid4(), status=status, visibility="public"
    )
    actor = _actor(
        global_role=global_role,
        memberships={org_id: org_role} if org_role else {uuid4(): "admin"},
    )
    assert access.can_read_version(actor, version) is expected


# --- can_review ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("global_role", "org_role", "expected"),
    [
        ("investigador", "admin", True),
        ("supervisor", "member", True),
        ("administrador", "member", True),
        ("admin", "member", True),
        ("investigador", "member", False),
        ("auditor", "member", False),
        ("administrador", None, False),
    ],
)
def test_can_review_by_role_and_membership(global_role, org_role, expected):
    org_id = uuid4()
    version = _version(
        organization_id=org_id,
        owner_id=uuid4(),
        status="in_review",
        visibility="private",
    )
    actor = _actor(
        global_role=global_role,
        memberships={org_id: org_role} if org_role else {uuid4(): "admin"},
    )
    assert access.can_review(actor, version, requester_id=version.owner_id) is expected


def test_reviewer_cannot_review_own_request():
    org_id = uuid4()
    reviewer = _actor(memberships={org_id: "admin"})
    version = _version(
        organization_id=org_id,
        owner_id=uuid4(),
        status="in_review",
        visibility="public",
    )
    assert access.can_review(reviewer, version, requester_id=reviewer.user_id) is False
    assert access.can_review(reviewer, version, requester_id=uuid4()) is True


def test_reviewer_must_be_able_to_read_the_version():
    org_id = uuid4()
    reviewer = _actor(memberships={org_id: "admin"})
    published_private = _version(
        organization_id=org_id,
        owner_id=uuid4(),
        status="published",
        visibility="private",
    )
    assert access.can_review(reviewer, published_private, requester_id=uuid4()) is False


def test_audit_correlation_uuid_keeps_uuids_and_derives_others():
    value = uuid4()
    assert access.audit_correlation_uuid(str(value)) == value
    derived = access.audit_correlation_uuid("s3-61-acceso-denegado")
    assert derived == access.audit_correlation_uuid("s3-61-acceso-denegado")
    assert derived != access.audit_correlation_uuid("otro-valor")


# --- Membresías efectivas desde la base -------------------------------------------------


def test_load_actor_uses_only_effective_memberships(
    create_pg_user, create_pg_organization
):
    user = create_pg_user(role="investigador")
    active_org = create_pg_organization(members=[(user, "member")])
    inactive_membership_org = create_pg_organization(
        members=[(user, "admin", "inactive")]
    )
    inactive_org = create_pg_organization(status="inactive", members=[(user, "admin")])

    actor = access.load_actor({"user_id": user["id"], "role": user["role"]})

    assert actor.global_role == "investigador"
    assert actor.organization_roles == {UUID(str(active_org["id"])): "member"}
    assert access.can_author(actor, active_org["id"]) is True
    assert access.can_author(actor, inactive_membership_org["id"]) is False
    assert access.can_author(actor, inactive_org["id"]) is False


def test_sql_visibility_matches_can_read_version(
    library_world, create_pg_library_resource
):
    """Misma regla en Python y en el SQL del listado, para cada lector y versión."""
    world = library_world
    org_id = world["org"]["id"]
    versions = [
        create_pg_library_resource(
            organization_id=org_id,
            owner=world["author"],
            lake_id=world["lake"]["id"],
            status=status,
            visibility=visibility,
        )
        for status in ("draft", "in_review", "approved", "rejected", "published")
        for visibility in ("private", "organization", "public")
    ]
    readers = [
        world[name]
        for name in (
            "author",
            "org_admin",
            "member",
            "supervisor",
            "outsider",
            "global_admin",
        )
    ]
    with database.get_db_connection() as connection:
        for reader in readers:
            actor = access.load_actor({"user_id": reader["id"], "role": reader["role"]})
            for version in versions:
                in_python = access.can_read_version(
                    actor, access.VersionAccess.from_row(version)
                )
                in_sql = access_model_library.is_version_visible(
                    connection, version["id"], actor.sql_params()
                )
                assert in_python is in_sql, (reader["role"], dict(version))


# --- POST /api/v1/library/resources ---------------------------------------------------


def test_create_resource_writes_resource_version_and_audit_in_one_transaction(
    api_client: TestClient, library_world
):
    world = library_world
    correlation_id = str(uuid4())
    body = _resource_body(world["org"]["id"], world["lake"]["id"])

    response = api_client.post(
        RESOURCES_PATH,
        json=body,
        headers={**world["author"]["headers"], "X-Correlation-ID": correlation_id},
    )

    assert response.status_code == 201, response.text
    assert response.headers["X-Correlation-ID"] == correlation_id
    created = response.json()
    for key in (
        "title",
        "author",
        "resource_type",
        "license",
        "source_url",
        "visibility",
        "description",
    ):
        assert created[key] == body[key]
    assert created["lake_id"] == body["lake_id"]
    assert created["organization_id"] == body["organization_id"]
    assert created["number"] == 1
    assert created["revision"] == 1
    assert created["status"] == "draft"
    assert created["owner_id"] == str(world["author"]["id"])
    assert created["created_by"] == str(world["author"]["id"])
    assert created["selected_version_id"] == created["id"]
    assert created["published_version_id"] is None
    assert created["is_official_dataset"] is False
    assert created["published_by"] is None and created["published_at"] is None
    assert created["file"] is None
    assert created["attribution"] == (
        "Autora Sintética; CC-BY-4.0; versión 1; https://example.invalid/protocolo"
    )
    assert created["id"] != created["resource_id"]

    resource = database.fetch_one(
        "SELECT * FROM library.resources WHERE id = %s", (created["resource_id"],)
    )
    assert str(resource["selected_version_id"]) == created["id"]
    assert resource["published_version_id"] is None
    assert str(resource["owner_id"]) == str(world["author"]["id"])
    version = database.fetch_one(
        "SELECT * FROM library.versions WHERE id = %s", (created["id"],)
    )
    assert (version["status"], version["number"], version["revision"]) == (
        "draft",
        1,
        1,
    )
    audit = database.fetch_all(
        "SELECT * FROM library.audit WHERE resource_id = %s", (created["resource_id"],)
    )
    assert len(audit) == 1
    assert audit[0]["action"] == "resource_created"
    assert str(audit[0]["version_id"]) == created["id"]
    assert str(audit[0]["actor_id"]) == str(world["author"]["id"])
    assert str(audit[0]["organization_id"]) == str(world["org"]["id"])
    assert str(audit[0]["correlation_id"]) == correlation_id


def test_create_resource_defaults_and_attribution_without_author(
    api_client: TestClient, library_world
):
    world = library_world
    body = _resource_body(world["org"]["id"], world["lake"]["id"])
    for key in ("author", "visibility", "description"):
        body.pop(key)

    response = api_client.post(
        RESOURCES_PATH,
        json=body,
        headers={**world["author"]["headers"], "X-Correlation-ID": "sin-formato-uuid"},
    )

    assert response.status_code == 201, response.text
    created = response.json()
    assert created["author"] is None
    assert created["visibility"] == "private"
    assert created["description"] == ""
    assert created["attribution"] == (
        "CC-BY-4.0; versión 1; https://example.invalid/protocolo"
    )
    audit = database.fetch_one(
        "SELECT correlation_id FROM library.audit WHERE resource_id = %s",
        (created["resource_id"],),
    )
    assert audit["correlation_id"] == access.audit_correlation_uuid("sin-formato-uuid")


@pytest.mark.parametrize(
    ("global_role", "org_role", "membership_status"),
    [
        ("auditor", "member", "active"),  # rol global sin permiso de autor
        ("investigador", "auditor", "active"),  # rol de organización sin permiso
        ("investigador", "member", "inactive"),  # membresía inactiva
        ("administrador", None, None),  # sin membresía: el rol global no basta
    ],
)
def test_create_resource_requires_library_author(
    api_client: TestClient,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    global_role,
    org_role,
    membership_status,
):
    user = create_pg_user(role=global_role)
    members = [(user, org_role, membership_status)] if org_role else []
    org = create_pg_organization(members=members)
    lake = create_pg_lake(organization_id=org["id"])

    response = api_client.post(
        RESOURCES_PATH,
        json=_resource_body(org["id"], lake["id"]),
        headers=user["headers"],
    )

    _assert_rule_error(response, 403, "forbidden")
    assert _org_library_counts(org["id"]) == {"resources": 0, "versions": 0, "audit": 0}


@pytest.mark.parametrize("lake_state", ["inactive", "missing"])
def test_create_resource_with_unavailable_lake_returns_400(
    api_client: TestClient, library_world, create_pg_lake, lake_state
):
    world = library_world
    lake_id = (
        create_pg_lake(status="inactive")["id"] if lake_state == "inactive" else uuid4()
    )

    response = api_client.post(
        RESOURCES_PATH,
        json=_resource_body(world["org"]["id"], lake_id),
        headers=world["author"]["headers"],
    )

    _assert_rule_error(response, 400, "invalid_request")
    assert _org_library_counts(world["org"]["id"]) == {
        "resources": 0,
        "versions": 0,
        "audit": 0,
    }


@pytest.mark.parametrize(
    "overrides",
    [
        {"source_url": "ftp://example.invalid/protocolo"},
        {"source_url": "javascript:alert(1)"},
        {"source_url": "https://"},
        {"source_url": "https://usuario:clave@example.invalid/x"},
        {"source_url": "https://example.invalid/con espacio"},
        {"source_url": "https://example.invalid:99999/x"},
        {"source_url": "https:/x"},
        {"source_url": "corto"},
        {"source_url": "https://example.invalid/" + "a" * 2000},
        {"title": "   "},
        {"title": "t" * 201},
        {"license": ""},
        {"resource_type": "dataset"},
        {"visibility": "secret"},
        {"description": "d" * 8001},
        {"lake_id": "no-es-uuid"},
        {"organization_id": None},
        {"campo_extra": "x"},
    ],
)
def test_create_resource_rejects_invalid_input_with_422(
    api_client: TestClient, library_world, overrides
):
    world = library_world
    body = _resource_body(world["org"]["id"], world["lake"]["id"], **overrides)
    if overrides.get("organization_id", "") is None:
        body.pop("organization_id")

    response = api_client.post(
        RESOURCES_PATH, json=body, headers=world["author"]["headers"]
    )

    assert response.status_code == 422, response.text
    assert response.json()["error"] == "Validation Error"
    assert _org_library_counts(world["org"]["id"])["resources"] == 0


def test_create_resource_limit_returns_409_even_with_concurrent_requests(
    api_client: TestClient, library_world, monkeypatch
):
    world = library_world
    monkeypatch.setattr(resources_service_library, "MAX_RESOURCES_PER_OWNER", 2)

    def create(_):
        return api_client.post(
            RESOURCES_PATH,
            json=_resource_body(world["org"]["id"], world["lake"]["id"]),
            headers=world["author"]["headers"],
        )

    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(pool.map(create, range(5)))

    statuses = sorted(response.status_code for response in responses)
    assert statuses == [201, 201, 409, 409, 409], [r.text for r in responses]
    for response in responses:
        if response.status_code == 409:
            _assert_rule_error(response, 409, "version_conflict")
    assert _org_library_counts(world["org"]["id"]) == {
        "resources": 2,
        "versions": 2,
        "audit": 2,
    }


def test_create_resource_applies_write_rate_limit_429(
    api_client: TestClient, library_world, monkeypatch
):
    world = library_world
    monkeypatch.setattr(access, "LIBRARY_WRITE_MAX_ATTEMPTS", 2)
    body = _resource_body(world["org"]["id"], world["lake"]["id"])

    first = api_client.post(
        RESOURCES_PATH, json=body, headers=world["author"]["headers"]
    )
    # Un intento rechazado (lago inexistente) también se cuenta: se cuenta antes de validar.
    second = api_client.post(
        RESOURCES_PATH,
        json={**body, "lake_id": str(uuid4())},
        headers=world["author"]["headers"],
    )
    third = api_client.post(
        RESOURCES_PATH, json=body, headers=world["author"]["headers"]
    )

    assert first.status_code == 201
    assert second.status_code == 400
    assert third.status_code == 429
    assert int(third.headers["Retry-After"]) >= 1
    assert third.json()["correlation_id"] == third.headers["X-Correlation-ID"]
    assert _org_library_counts(world["org"]["id"])["resources"] == 1


def test_create_resource_requires_bearer(api_client: TestClient, library_world):
    world = library_world
    response = api_client.post(
        RESOURCES_PATH, json=_resource_body(world["org"]["id"], world["lake"]["id"])
    )
    assert response.status_code == 401


def test_create_resource_ignores_organization_header(
    api_client: TestClient, library_world
):
    """La organización sale del cuerpo; un `X-Organization-ID` distinto no la cambia."""
    world = library_world
    response = api_client.post(
        RESOURCES_PATH,
        json=_resource_body(world["org"]["id"], world["lake"]["id"]),
        headers={
            **world["author"]["headers"],
            "X-Organization-ID": str(world["other_org"]["id"]),
        },
    )
    assert response.status_code == 201
    assert response.json()["organization_id"] == str(world["org"]["id"])


# --- GET /api/v1/library/resources -----------------------------------------------------


def _list(
    api_client: TestClient, user: dict[str, Any], **params: Any
) -> dict[str, Any]:
    response = api_client.get(RESOURCES_PATH, params=params, headers=user["headers"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {"items", "total", "limit", "offset"}
    return body


def test_private_publication_is_hidden_from_other_reviewers_and_not_counted(
    api_client: TestClient, library_world, create_pg_library_resource
):
    """Prueba obligatoria de 4to: una publicación `private` no aparece ni cuenta en `total`."""
    world = library_world
    lake_id = world["lake"]["id"]
    private_published = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=lake_id,
        status="published",
        visibility="private",
    )
    org_published = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=lake_id,
        status="published",
        visibility="organization",
    )

    for reviewer in ("org_admin", "supervisor"):
        listed = _list(api_client, world[reviewer], lake_id=lake_id)
        ids = {item["id"] for item in listed["items"]}
        assert str(private_published["id"]) not in ids
        assert str(org_published["id"]) in ids
        assert listed["total"] == 1

    owner_view = _list(api_client, world["author"], lake_id=lake_id)
    assert {item["id"] for item in owner_view["items"]} == {
        str(private_published["id"]),
        str(org_published["id"]),
    }
    assert owner_view["total"] == 2


def test_list_applies_visibility_by_role_and_membership(
    api_client: TestClient, library_world, create_pg_library_resource
):
    world = library_world
    lake_id = world["lake"]["id"]

    def make(status: str, visibility: str) -> str:
        return str(
            create_pg_library_resource(
                organization_id=world["org"]["id"],
                owner=world["author"],
                lake_id=lake_id,
                status=status,
                visibility=visibility,
            )["id"]
        )

    draft_private = make("draft", "private")
    review_public = make("in_review", "public")
    published_org = make("published", "organization")
    published_public = make("published", "public")

    expected = {
        "author": {draft_private, review_public, published_org, published_public},
        "org_admin": {draft_private, review_public, published_org, published_public},
        "supervisor": {draft_private, review_public, published_org, published_public},
        "member": {published_org, published_public},
        "outsider": {published_public},
        "global_admin": {published_public},
    }
    for name, visible in expected.items():
        listed = _list(api_client, world[name], lake_id=lake_id)
        assert {item["id"] for item in listed["items"]} == visible, name
        assert listed["total"] == len(visible), name


def test_list_returns_selected_version_or_visible_published_one(
    api_client: TestClient,
    library_world,
    create_pg_library_resource,
    add_pg_library_version,
):
    world = library_world
    lake_id = world["lake"]["id"]
    published = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=lake_id,
        status="published",
        visibility="organization",
    )
    draft = add_pg_library_version(
        published["resource_id"],
        created_by=world["author"],
        lake_id=lake_id,
        status="draft",
    )

    reviewer_item = _list(api_client, world["org_admin"], lake_id=lake_id)["items"][0]
    member_item = _list(api_client, world["member"], lake_id=lake_id)["items"][0]

    assert reviewer_item["id"] == str(draft["id"])
    assert reviewer_item["number"] == 2
    assert reviewer_item["selected_version_id"] == str(draft["id"])
    assert reviewer_item["published_version_id"] == str(published["id"])
    assert member_item["id"] == str(published["id"])
    assert member_item["resource_id"] == str(published["resource_id"])


def test_list_paginates_after_filtering_and_orders_newest_first(
    api_client: TestClient, library_world, create_pg_library_resource
):
    world = library_world
    lake_id = world["lake"]["id"]
    visible_ids = [
        str(
            create_pg_library_resource(
                organization_id=world["org"]["id"],
                owner=world["author"],
                lake_id=lake_id,
                status="published",
                visibility="organization",
            )["resource_id"]
        )
        for _ in range(3)
    ]
    for _ in range(2):  # invisibles para un miembro sin rol de revisión
        create_pg_library_resource(
            organization_id=world["org"]["id"],
            owner=world["author"],
            lake_id=lake_id,
            status="draft",
            visibility="organization",
        )

    first_page = _list(api_client, world["member"], lake_id=lake_id, limit=2, offset=0)
    second_page = _list(api_client, world["member"], lake_id=lake_id, limit=2, offset=2)
    past_end = _list(api_client, world["member"], lake_id=lake_id, limit=2, offset=10)

    assert (first_page["total"], first_page["limit"], first_page["offset"]) == (3, 2, 0)
    assert len(first_page["items"]) == 2
    assert second_page["total"] == 3 and len(second_page["items"]) == 1
    assert past_end["total"] == 3 and past_end["items"] == []
    listed = [
        item["resource_id"] for item in first_page["items"] + second_page["items"]
    ]
    assert listed == list(reversed(visible_ids))


def test_list_filters_by_lake(
    api_client: TestClient, library_world, create_pg_lake, create_pg_library_resource
):
    world = library_world
    other_lake = create_pg_lake(organization_id=world["org"]["id"])
    in_lake = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=world["lake"]["id"],
        status="published",
        visibility="public",
    )
    create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=other_lake["id"],
        status="published",
        visibility="public",
    )

    listed = _list(api_client, world["member"], lake_id=world["lake"]["id"])
    assert [item["id"] for item in listed["items"]] == [str(in_lake["id"])]
    assert listed["total"] == 1


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": 101},
        {"offset": -1},
        {"offset": 50001},
        {"lake_id": "no-es-uuid"},
    ],
)
def test_list_validates_query_parameters(api_client: TestClient, library_world, params):
    response = api_client.get(
        RESOURCES_PATH, params=params, headers=library_world["member"]["headers"]
    )
    assert response.status_code == 422
    assert response.json()["error"] == "Validation Error"


def test_list_defaults_and_requires_bearer(api_client: TestClient, library_world):
    body = _list(api_client, library_world["member"])
    assert (body["limit"], body["offset"]) == (20, 0)
    assert api_client.get(RESOURCES_PATH).status_code == 401


# --- GET /api/v1/library/resources/{resource_id} ---------------------------------------


def test_detail_returns_selected_version_when_visible(
    api_client: TestClient,
    library_world,
    create_pg_library_resource,
    add_pg_library_version,
):
    world = library_world
    published = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=world["lake"]["id"],
        status="published",
        visibility="organization",
    )
    draft = add_pg_library_version(
        published["resource_id"],
        created_by=world["author"],
        lake_id=world["lake"]["id"],
    )
    path = f"{RESOURCES_PATH}/{published['resource_id']}"

    reviewer = api_client.get(path, headers=world["org_admin"]["headers"])
    member = api_client.get(path, headers=world["member"]["headers"])

    assert reviewer.status_code == 200
    assert reviewer.json()["id"] == str(draft["id"])
    assert reviewer.json()["status"] == "draft"
    assert member.status_code == 200
    assert member.json()["id"] == str(published["id"])
    assert member.json()["status"] == "published"


def test_detail_includes_file_metadata(
    api_client: TestClient, library_world, create_pg_library_resource
):
    world = library_world
    version = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=world["lake"]["id"],
        status="draft",
        visibility="private",
    )
    content = "# Protocolo sintético\n".encode()
    checksum = hashlib.sha256(content).hexdigest()
    database.execute(
        """
        INSERT INTO library.files (version_id, filename, content_type, checksum, size, content)
        VALUES (%s, 'protocolo.md', 'text/plain; charset=utf-8', %s, %s, %s)
        """,
        (version["id"], checksum, len(content), content),
    )

    response = api_client.get(
        f"{RESOURCES_PATH}/{version['resource_id']}", headers=world["author"]["headers"]
    )

    assert response.status_code == 200
    assert response.json()["file"] == {
        "filename": "protocolo.md",
        "content_type": "text/plain; charset=utf-8",
        "checksum": checksum,
        "size": len(content),
    }


@pytest.mark.parametrize("reader", ["member", "outsider", "org_admin", "supervisor"])
def test_detail_without_visible_version_returns_404(
    api_client: TestClient, library_world, create_pg_library_resource, reader
):
    world = library_world
    hidden = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=world["lake"]["id"],
        status="published",
        visibility="private",
    )
    response = api_client.get(
        f"{RESOURCES_PATH}/{hidden['resource_id']}", headers=world[reader]["headers"]
    )
    _assert_rule_error(response, 404, "not_found")


def test_detail_of_missing_resource_returns_404(api_client: TestClient, library_world):
    response = api_client.get(
        f"{RESOURCES_PATH}/{uuid4()}", headers=library_world["member"]["headers"]
    )
    _assert_rule_error(response, 404, "not_found")


def test_detail_validates_resource_id_and_requires_bearer(
    api_client: TestClient, library_world
):
    invalid = api_client.get(
        f"{RESOURCES_PATH}/no-es-uuid", headers=library_world["member"]["headers"]
    )
    assert invalid.status_code == 422
    assert api_client.get(f"{RESOURCES_PATH}/{uuid4()}").status_code == 401


def test_created_resource_is_readable_by_detail_and_list(
    api_client: TestClient, library_world
):
    world = library_world
    created = api_client.post(
        RESOURCES_PATH,
        json=_resource_body(
            world["org"]["id"], world["lake"]["id"], visibility="private"
        ),
        headers=world["author"]["headers"],
    ).json()

    detail = api_client.get(
        f"{RESOURCES_PATH}/{created['resource_id']}", headers=world["author"]["headers"]
    )
    assert detail.status_code == 200
    assert detail.json() == created

    owner_list = _list(api_client, world["author"], lake_id=world["lake"]["id"])
    assert [item["id"] for item in owner_list["items"]] == [created["id"]]
    # Borrador privado: lo ve el revisor de la organización, no un miembro.
    assert (
        _list(api_client, world["org_admin"], lake_id=world["lake"]["id"])["total"] == 1
    )
    assert _list(api_client, world["member"], lake_id=world["lake"]["id"])["total"] == 0
