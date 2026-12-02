"""Revisión y publicación de biblioteca (AQU-501) contra PostgreSQL 17.12 REAL.

- Flujo completo por la API: alta del recurso, archivo, `draft` → `in_review` →
  `approved` → `published`, con un evento de `library.audit` por transición.
- `POST .../reviews`: dueño autor, archivo adjunto, estado y `expected_revision` (403,
  404, 409); `GET .../reviews`: dueño, `admin` o rol global de revisión (403, 404).
- `POST /reviews/{id}/decision`: autoaprobación (403), revisión obsoleta o cerrada (409),
  rechazo y nueva solicitud.
- `POST .../withdraw`: vuelve a `draft` con `revision + 1`; revisión no coincidente (409).
- `POST .../publish`: solo `admin`; versión aprobada, seleccionada y coincidente (409).
- MFA reciente en producción para decidir y publicar; cuerpos inválidos (422); 429.

Sin mocks de BD ni `dependency_overrides`. Solo se reemplazan `is_production` del
controlador y el límite de escrituras para probar MFA y 429.
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database
from apps.api.app.domains.library import (
    access_service_library,
    reviews_controller_library,
)

pytest_plugins = ("apps.api.tests.pg_fixtures",)

LIBRARY = "/api/v1/library"
CORRELATION_ID = "56b61000-9d1e-4c71-af3b-0000000000aa"
MARKDOWN = "# Protocolo de muestreo\n\nRegistra turbidez y temperatura.\n"


@pytest.fixture
def world(create_pg_user, create_pg_organization, create_pg_lake) -> dict[str, Any]:
    author = create_pg_user(role="investigador")
    admin_author = create_pg_user(role="investigador")
    reviewer = create_pg_user(role="investigador")
    supervisor = create_pg_user(role="supervisor")
    colleague = create_pg_user(role="investigador")
    auditor = create_pg_user(role="auditor")
    outsider = create_pg_user(role="administrador")
    org = create_pg_organization(
        members=[
            (author, "member"),
            (admin_author, "admin"),
            (reviewer, "admin"),
            (supervisor, "member"),
            (colleague, "member"),
            (auditor, "member"),
        ]
    )
    other_org = create_pg_organization(members=[(outsider, "admin")])
    lake = create_pg_lake(organization_id=org["id"])
    return {
        "author": author,
        "admin_author": admin_author,
        "reviewer": reviewer,
        "supervisor": supervisor,
        "colleague": colleague,
        "auditor": auditor,
        "outsider": outsider,
        "org": org,
        "other_org": other_org,
        "lake": lake,
    }


# --- Ayudas ----------------------------------------------------------------------------


def _version_url(version: dict[str, Any], suffix: str = "") -> str:
    return (
        f"{LIBRARY}/resources/{version['resource_id']}/versions/{version['id']}{suffix}"
    )


def _attach_file(version_id: Any) -> None:
    database.execute(
        """
        INSERT INTO library.files (version_id, filename, content_type, checksum, size, content)
        VALUES (%s, 'protocolo.md', 'text/plain; charset=utf-8', %s, 1, 'x')
        """,
        (str(version_id), "f" * 64),
    )


@pytest.fixture
def draft(create_pg_library_resource, world):
    """Versión 1 en `draft` (visibilidad `organization`) con archivo, de `owner`."""

    def factory(owner: str = "author", *, with_file: bool = True) -> dict[str, Any]:
        version = create_pg_library_resource(
            organization_id=world["org"]["id"],
            owner=world[owner],
            lake_id=world["lake"]["id"],
            status="draft",
            visibility="organization",
        )
        if with_file:
            _attach_file(version["id"])
        return version

    return factory


def _request(client, version, user, revision=1, **extra):
    return client.post(
        _version_url(version, "/reviews"),
        json={"expected_revision": revision, **extra},
        headers=user["headers"],
    )


def _list(client, version, user):
    return client.get(_version_url(version, "/reviews"), headers=user["headers"])


def _decide(client, review_id, user, decision="approved", revision=1, **body):
    payload = {
        "expected_revision": revision,
        "decision": decision,
        "reason": "La ficha y el archivo son consistentes.",
        **body,
    }
    return client.post(
        f"{LIBRARY}/reviews/{review_id}/decision", json=payload, headers=user["headers"]
    )


def _withdraw(client, version, user, revision=1):
    return client.post(
        _version_url(version, "/withdraw"),
        json={"expected_revision": revision},
        headers=user["headers"],
    )


def _publish(client, version, user, revision=1, selected=None):
    return client.post(
        _version_url(version, "/publish"),
        json={
            "expected_revision": revision,
            "expected_selected_version_id": str(selected or version["id"]),
        },
        headers=user["headers"],
    )


def _version_row(version_id: Any) -> dict[str, Any]:
    return database.fetch_one(
        "SELECT status, revision, published_by, published_at FROM library.versions "
        "WHERE id = %s",
        (str(version_id),),
    )


def _review_rows(version_id: Any) -> list[dict[str, Any]]:
    return database.fetch_all(
        "SELECT * FROM library.reviews WHERE version_id = %s ORDER BY requested_at",
        (str(version_id),),
    )


def _audit_actions(version_id: Any) -> list[str]:
    return [
        row["action"]
        for row in database.fetch_all(
            "SELECT action FROM library.audit WHERE version_id = %s ORDER BY created_at",
            (str(version_id),),
        )
    ]


def _assert_rule(response, status_code: int, code: str) -> None:
    assert response.status_code == status_code, response.text
    assert response.json()["error"] == code


def _in_review(client, world, draft_factory, owner="author") -> tuple[dict, dict]:
    version = draft_factory(owner)
    response = _request(client, version, world[owner])
    assert response.status_code == 201, response.text
    return version, response.json()


def _approved(client, world, draft_factory) -> dict[str, Any]:
    version, review = _in_review(client, world, draft_factory)
    response = _decide(client, review["id"], world["reviewer"])
    assert response.status_code == 200, response.text
    return version


# --- Flujo completo ------------------------------------------------------------------------


def test_full_flow_draft_review_approve_publish_through_the_api(
    api_client: TestClient, world, pg_cleanup
):
    author, reviewer = world["author"], world["reviewer"]
    headers = {**author["headers"], "X-Correlation-ID": CORRELATION_ID}
    created = api_client.post(
        f"{LIBRARY}/resources",
        json={
            "organization_id": str(world["org"]["id"]),
            "title": "Protocolo de muestreo",
            "author": "Carla Soto",
            "resource_type": "protocol",
            "license": "CC-BY-4.0",
            "source_url": "https://example.invalid/protocolo",
            "lake_id": str(world["lake"]["id"]),
            "visibility": "organization",
            "description": "Registra turbidez y temperatura.",
        },
        headers=headers,
    )
    assert created.status_code == 201, created.text
    version = created.json()
    pg_cleanup.library_resource_ids.append(version["resource_id"])

    uploaded = api_client.put(
        _version_url(version, "/file?filename=protocolo.md&expected_revision=1"),
        content=MARKDOWN.encode(),
        headers={**headers, "Content-Type": "text/markdown"},
    )
    assert uploaded.status_code == 200, uploaded.text
    assert uploaded.json()["revision"] == 2

    requested = api_client.post(
        _version_url(version, "/reviews"),
        json={"expected_revision": 2},
        headers=headers,
    )
    assert requested.status_code == 201, requested.text
    review = requested.json()
    assert review["status"] == "pending"
    assert review["version_id"] == version["id"]
    assert review["version_revision"] == 2
    assert review["requested_by"] == str(author["id"])
    assert (review["decided_by"], review["decided_at"], review["reason"]) == (
        None,
        None,
        None,
    )
    assert _version_row(version["id"])["status"] == "in_review"
    assert _version_row(version["id"])["revision"] == 2

    listed = _list(api_client, version, reviewer)
    assert listed.status_code == 200, listed.text
    assert listed.json() == {"items": [review]}

    decided = api_client.post(
        f"{LIBRARY}/reviews/{review['id']}/decision",
        json={
            "expected_revision": 2,
            "decision": "approved",
            "reason": "  La ficha y el archivo son consistentes.  ",
        },
        headers={**reviewer["headers"], "X-Correlation-ID": CORRELATION_ID},
    )
    assert decided.status_code == 200, decided.text
    assert decided.json()["status"] == "approved"
    assert decided.json()["decided_by"] == str(reviewer["id"])
    assert decided.json()["decided_at"] is not None
    assert decided.json()["reason"] == "La ficha y el archivo son consistentes."
    assert _version_row(version["id"])["status"] == "approved"

    published = api_client.post(
        _version_url(version, "/publish"),
        json={"expected_revision": 2, "expected_selected_version_id": version["id"]},
        headers={**reviewer["headers"], "X-Correlation-ID": CORRELATION_ID},
    )
    assert published.status_code == 200, published.text
    body = published.json()
    assert body["status"] == "published"
    assert body["revision"] == 2
    assert body["published_version_id"] == version["id"]
    assert body["selected_version_id"] == version["id"]
    assert body["published_by"] == str(reviewer["id"])
    assert body["published_at"] is not None
    assert body["file"]["filename"] == "protocolo.md"

    visible = api_client.get(
        f"{LIBRARY}/resources/{version['resource_id']}",
        headers=world["colleague"]["headers"],
    )
    assert visible.status_code == 200, visible.text
    assert visible.json()["status"] == "published"

    audit = database.fetch_all(
        "SELECT action, actor_id, correlation_id FROM library.audit "
        "WHERE version_id = %s ORDER BY created_at",
        (version["id"],),
    )
    assert [row["action"] for row in audit] == [
        "resource_created",
        "file_uploaded",
        "review_requested",
        "review_approved",
        "version_published",
    ]
    assert {str(row["correlation_id"]) for row in audit} == {CORRELATION_ID}
    assert str(audit[-1]["actor_id"]) == str(reviewer["id"])


# --- Solicitar revisión --------------------------------------------------------------------


def test_request_requires_file_and_leaves_no_trace(
    api_client: TestClient, world, draft
):
    version = draft(with_file=False)

    response = _request(api_client, version, world["author"])

    _assert_rule(response, 409, "version_conflict")
    assert "archivo" in response.json()["message"]
    assert _version_row(version["id"])["status"] == "draft"
    assert _review_rows(version["id"]) == []
    assert _audit_actions(version["id"]) == []


def test_request_with_stale_revision_or_wrong_status_returns_409(
    api_client: TestClient, world, draft
):
    version = draft()

    stale = _request(api_client, version, world["author"], revision=2)
    created = _request(api_client, version, world["author"])
    again = _request(api_client, version, world["author"])

    _assert_rule(stale, 409, "version_conflict")
    assert created.status_code == 201, created.text
    _assert_rule(again, 409, "version_conflict")
    assert len(_review_rows(version["id"])) == 1


@pytest.mark.parametrize("user", ["reviewer", "supervisor"])
def test_only_the_owner_can_request_review(api_client: TestClient, world, draft, user):
    response = _request(api_client, draft(), world[user])

    _assert_rule(response, 403, "forbidden")


def test_owner_without_author_role_cannot_request_review(
    api_client: TestClient, world, draft
):
    version = draft("auditor")

    _assert_rule(_request(api_client, version, world["auditor"]), 403, "forbidden")


def test_request_on_invisible_or_mismatched_version_returns_404(
    api_client: TestClient, world, draft
):
    version = draft()
    other = draft()
    mismatched = {**version, "resource_id": other["resource_id"]}
    missing = {**version, "id": str(uuid4())}

    _assert_rule(_request(api_client, version, world["colleague"]), 404, "not_found")
    _assert_rule(_request(api_client, version, world["outsider"]), 404, "not_found")
    _assert_rule(_request(api_client, mismatched, world["author"]), 404, "not_found")
    _assert_rule(_request(api_client, missing, world["author"]), 404, "not_found")


# --- Listar revisiones ---------------------------------------------------------------------


def test_list_reviews_permissions(
    api_client: TestClient, world, draft, create_pg_library_resource
):
    version, review = _in_review(api_client, world, draft)
    published = create_pg_library_resource(
        organization_id=world["org"]["id"],
        owner=world["author"],
        lake_id=world["lake"]["id"],
        status="published",
        visibility="organization",
    )

    for user in ("author", "reviewer", "supervisor"):
        response = _list(api_client, version, world[user])
        assert response.status_code == 200, (user, response.text)
        assert [item["id"] for item in response.json()["items"]] == [review["id"]]
    _assert_rule(_list(api_client, version, world["colleague"]), 404, "not_found")
    _assert_rule(_list(api_client, version, world["outsider"]), 404, "not_found")
    _assert_rule(_list(api_client, published, world["colleague"]), 403, "forbidden")


# --- Decidir --------------------------------------------------------------------------------


def test_author_cannot_review_own_request_even_as_org_admin(
    api_client: TestClient, world, draft
):
    version, review = _in_review(api_client, world, draft, owner="admin_author")

    response = _decide(api_client, review["id"], world["admin_author"])

    _assert_rule(response, 403, "forbidden")
    assert _review_rows(version["id"])[0]["status"] == "pending"
    assert _version_row(version["id"])["status"] == "in_review"


def test_decision_requires_reviewer_role_and_visibility(
    api_client: TestClient, world, draft
):
    _, review = _in_review(api_client, world, draft)

    _assert_rule(
        _decide(api_client, review["id"], world["colleague"]), 404, "not_found"
    )
    _assert_rule(_decide(api_client, review["id"], world["outsider"]), 404, "not_found")
    _assert_rule(_decide(api_client, str(uuid4()), world["reviewer"]), 404, "not_found")


def test_global_supervisor_member_can_decide(api_client: TestClient, world, draft):
    version, review = _in_review(api_client, world, draft)

    response = _decide(api_client, review["id"], world["supervisor"])

    assert response.status_code == 200, response.text
    assert _version_row(version["id"])["status"] == "approved"


def test_stale_or_closed_review_returns_409(api_client: TestClient, world, draft):
    version, review = _in_review(api_client, world, draft)

    stale = _decide(api_client, review["id"], world["reviewer"], revision=2)
    approved = _decide(api_client, review["id"], world["reviewer"])
    twice = _decide(api_client, review["id"], world["reviewer"], decision="rejected")

    _assert_rule(stale, 409, "version_conflict")
    assert approved.status_code == 200, approved.text
    _assert_rule(twice, 409, "version_conflict")
    assert _audit_actions(version["id"]) == ["review_requested", "review_approved"]


def test_rejection_allows_a_new_request(api_client: TestClient, world, draft):
    version, review = _in_review(api_client, world, draft)

    rejected = _decide(
        api_client,
        review["id"],
        world["reviewer"],
        decision="rejected",
        reason="Falta la fuente.",
    )
    again = _request(api_client, version, world["author"])

    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["reason"] == "Falta la fuente."
    assert again.status_code == 201, again.text
    assert [row["status"] for row in _review_rows(version["id"])] == [
        "rejected",
        "pending",
    ]
    assert _audit_actions(version["id"]) == [
        "review_requested",
        "review_rejected",
        "review_requested",
    ]


# --- Retirar --------------------------------------------------------------------------------


def test_withdraw_returns_to_draft_with_new_revision(
    api_client: TestClient, world, draft
):
    version, review = _in_review(api_client, world, draft)

    response = _withdraw(api_client, version, world["author"])

    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["id"], body["status"], body["revision"]) == (
        str(version["id"]),
        "draft",
        2,
    )
    row = _review_rows(version["id"])[0]
    assert (row["status"], row["decided_by"], row["decided_at"]) == (
        "withdrawn",
        None,
        None,
    )
    assert _audit_actions(version["id"]) == ["review_requested", "review_withdrawn"]
    _assert_rule(
        _decide(api_client, review["id"], world["reviewer"]), 409, "version_conflict"
    )
    assert _request(api_client, version, world["author"], revision=2).status_code == 201


def test_withdraw_rules(api_client: TestClient, world, draft):
    not_in_review = draft()
    version, _ = _in_review(api_client, world, draft)

    _assert_rule(
        _withdraw(api_client, not_in_review, world["author"]), 409, "version_conflict"
    )
    _assert_rule(
        _withdraw(api_client, version, world["author"], revision=2),
        409,
        "version_conflict",
    )
    _assert_rule(_withdraw(api_client, version, world["reviewer"]), 403, "forbidden")
    _assert_rule(_withdraw(api_client, version, world["outsider"]), 404, "not_found")
    assert _version_row(version["id"])["status"] == "in_review"


def test_withdraw_requires_the_pending_review_of_the_current_revision(
    api_client: TestClient, world, draft
):
    version, _ = _in_review(api_client, world, draft)
    database.execute(
        "UPDATE library.versions SET revision = 2 WHERE id = %s", (version["id"],)
    )

    response = _withdraw(api_client, version, world["author"], revision=2)

    _assert_rule(response, 409, "version_conflict")


# --- Publicar -------------------------------------------------------------------------------


@pytest.mark.parametrize("user", ["author", "supervisor"])
def test_only_org_admin_can_publish(api_client: TestClient, world, draft, user):
    version = _approved(api_client, world, draft)

    _assert_rule(_publish(api_client, version, world[user]), 403, "forbidden")
    _assert_rule(_publish(api_client, version, world["outsider"]), 404, "not_found")
    assert _version_row(version["id"])["status"] == "approved"


def test_publish_requires_approved_version(api_client: TestClient, world, draft):
    version, _ = _in_review(api_client, world, draft)

    _assert_rule(
        _publish(api_client, version, world["reviewer"]), 409, "version_conflict"
    )


def test_publish_with_different_expected_selected_version_returns_409(
    api_client: TestClient, world, draft
):
    version = _approved(api_client, world, draft)

    response = _publish(api_client, version, world["reviewer"], selected=uuid4())

    _assert_rule(response, 409, "version_conflict")
    assert _version_row(version["id"])["status"] == "approved"
    assert "version_published" not in _audit_actions(version["id"])


def test_publish_requires_the_version_to_be_selected(
    api_client: TestClient, world, draft, add_pg_library_version
):
    version = _approved(api_client, world, draft)
    newer = add_pg_library_version(
        version["resource_id"],
        created_by=world["author"],
        lake_id=world["lake"]["id"],
        visibility="organization",
    )

    as_selected = _publish(api_client, version, world["reviewer"], selected=newer["id"])
    as_itself = _publish(api_client, version, world["reviewer"])

    _assert_rule(as_selected, 409, "version_conflict")
    _assert_rule(as_itself, 409, "version_conflict")


def test_publish_with_stale_revision_or_unmatched_approval_returns_409(
    api_client: TestClient, world, draft
):
    version = _approved(api_client, world, draft)

    stale = _publish(api_client, version, world["reviewer"], revision=2)
    database.execute(
        "UPDATE library.versions SET revision = 2 WHERE id = %s", (version["id"],)
    )
    unmatched = _publish(api_client, version, world["reviewer"], revision=2)

    _assert_rule(stale, 409, "version_conflict")
    _assert_rule(unmatched, 409, "version_conflict")


def test_published_version_cannot_be_published_again(
    api_client: TestClient, world, draft
):
    version = _approved(api_client, world, draft)

    first = _publish(api_client, version, world["reviewer"])
    second = _publish(api_client, version, world["reviewer"])

    assert first.status_code == 200, first.text
    _assert_rule(second, 409, "version_conflict")
    assert _audit_actions(version["id"]).count("version_published") == 1


# --- MFA reciente en producción ---------------------------------------------------------------


def test_decision_and_publish_require_recent_mfa_in_production(
    api_client: TestClient, world, draft, create_pg_session, monkeypatch
):
    monkeypatch.setattr(reviews_controller_library, "is_production", lambda: True)
    version, review = _in_review(api_client, world, draft)
    reviewer = world["reviewer"]
    without_mfa = create_pg_session(reviewer, mfa_verified=False)
    stale_mfa = create_pg_session(reviewer, mfa_verified=True)
    database.execute(
        "UPDATE public.auth_sessions SET created_at = now() - interval '10 minutes' "
        "WHERE id = %s",
        (stale_mfa["id"],),
    )
    with_mfa = create_pg_session(reviewer, mfa_verified=True)

    def decide(user):
        return _decide(api_client, review["id"], user)

    def publish(user):
        return _publish(api_client, version, user)

    no_session = decide(reviewer)
    no_mfa = decide(without_mfa)
    old_mfa = decide(stale_mfa)
    assert (no_session.status_code, no_mfa.status_code, old_mfa.status_code) == (
        401,
        401,
        401,
    )
    assert no_mfa.json()["details"]["code"] == "MFA_REQUIRED"
    assert old_mfa.json()["details"]["code"] == "MFA_NOT_RECENT"
    assert _version_row(version["id"])["status"] == "in_review"

    assert decide(with_mfa).status_code == 200
    assert publish(without_mfa).status_code == 401
    assert _version_row(version["id"])["status"] == "approved"
    assert publish(with_mfa).status_code == 200
    assert _version_row(version["id"])["status"] == "published"


# --- Cuerpos inválidos y límite --------------------------------------------------------------


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"expected_revision": 0},
        {"expected_revision": True},
        {"expected_revision": 1, "x": 1},
    ],
)
def test_revision_bodies_are_validated(api_client: TestClient, world, draft, body):
    version = draft()
    for suffix in ("/reviews", "/withdraw"):
        response = api_client.post(
            _version_url(version, suffix), json=body, headers=world["author"]["headers"]
        )
        assert response.status_code == 422, (suffix, response.text)
        assert response.json()["error"] == "Validation Error"
    assert _review_rows(version["id"]) == []


@pytest.mark.parametrize(
    "body",
    [
        {"decision": "approved", "reason": "ok"},
        {"expected_revision": 1, "decision": "changes_requested", "reason": "ok"},
        {"expected_revision": 1, "decision": "approved", "reason": "   "},
        {"expected_revision": 1, "decision": "approved", "reason": "x" * 2001},
        {"expected_revision": 1, "decision": "approved"},
        {"expected_revision": 1, "decision": "approved", "reason": "ok", "x": 1},
    ],
)
def test_decision_bodies_are_validated(api_client: TestClient, world, draft, body):
    _, review = _in_review(api_client, world, draft)

    response = api_client.post(
        f"{LIBRARY}/reviews/{review['id']}/decision",
        json=body,
        headers=world["reviewer"]["headers"],
    )

    assert response.status_code == 422, response.text


def test_decision_reason_accepts_2000_characters(api_client: TestClient, world, draft):
    _, review = _in_review(api_client, world, draft)

    response = _decide(api_client, review["id"], world["reviewer"], reason="x" * 2000)

    assert response.status_code == 200, response.text


@pytest.mark.parametrize(
    "body",
    [
        {"expected_revision": 1},
        {"expected_selected_version_id": str(uuid4())},
        {"expected_revision": 1, "expected_selected_version_id": "no-uuid"},
        {"expected_revision": 1, "expected_selected_version_id": str(uuid4()), "x": 1},
    ],
)
def test_publish_bodies_are_validated(api_client: TestClient, world, draft, body):
    version = _approved(api_client, world, draft)

    response = api_client.post(
        _version_url(version, "/publish"),
        json=body,
        headers=world["reviewer"]["headers"],
    )

    assert response.status_code == 422, response.text


def test_review_writes_share_the_library_rate_limit(
    api_client: TestClient, world, draft, monkeypatch
):
    monkeypatch.setattr(access_service_library, "LIBRARY_WRITE_MAX_ATTEMPTS", 1)
    version = draft()

    first = _request(api_client, version, world["author"])
    second = _withdraw(api_client, version, world["author"])

    assert first.status_code == 201, first.text
    assert second.status_code == 429, second.text
    assert int(second.headers["Retry-After"]) > 0
    assert _version_row(version["id"])["status"] == "in_review"
