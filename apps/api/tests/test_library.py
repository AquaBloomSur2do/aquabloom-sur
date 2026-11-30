from copy import deepcopy
from datetime import UTC, datetime
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from postgrest.exceptions import APIError

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.domains.library import controller_library, domain_library
from apps.api.app.main import app

upload_client = TestClient(app)


class _FakeStorageBucket:
    def __init__(self, calls: list[dict]) -> None:
        self._calls = calls

    def upload(self, *, path: str, file: bytes, file_options: dict) -> dict:
        self._calls.append(
            {
                "path": path,
                "size": len(file),
                "options": file_options,
            }
        )
        return {"path": path}


class _FakeStorageClient:
    def __init__(self, calls: list[dict]) -> None:
        self._calls = calls

    def from_(self, _bucket: str) -> _FakeStorageBucket:
        return _FakeStorageBucket(self._calls)


class _FakeSupabaseClient:
    def __init__(self, calls: list[dict]) -> None:
        self.storage = _FakeStorageClient(calls)


def _override_jwt(user_id: str):
    def _dep() -> dict:
        return {"sub": user_id, "role": "authenticated"}

    return _dep


def test_upload_allowed_library_file_succeeds(monkeypatch):
    user_id = str(uuid4())
    storage_calls: list[dict] = []
    fake_client = _FakeSupabaseClient(storage_calls)

    monkeypatch.setattr(
        "apps.api.app.domains.library.controller_library.supabase",
        fake_client,
    )
    app.dependency_overrides[verify_supabase_jwt] = _override_jwt(user_id)

    try:
        response = upload_client.post(
            "/api/v1/library/files",
            files={
                "file": (
                    "muestras_panguipulli.csv",
                    BytesIO(b"id,clorofila_a\n1,4.2\n"),
                    "text/csv",
                )
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 201
    payload = response.json()
    assert payload["filename"] == "muestras_panguipulli.csv"
    assert payload["extension"] == ".csv"
    assert payload["size_bytes"] == len(b"id,clorofila_a\n1,4.2\n")
    assert payload["bucket"] == "library"
    assert payload["uploaded_by"] == user_id
    assert len(storage_calls) == 1


def test_rejects_disallowed_extension_before_storage(monkeypatch):
    user_id = str(uuid4())
    storage_calls: list[dict] = []
    fake_client = _FakeSupabaseClient(storage_calls)

    monkeypatch.setattr(
        "apps.api.app.domains.library.controller_library.supabase",
        fake_client,
    )
    app.dependency_overrides[verify_supabase_jwt] = _override_jwt(user_id)

    try:
        response = upload_client.post(
            "/api/v1/library/files",
            files={
                "file": (
                    "instalador.exe",
                    BytesIO(b"MZ-fake-binary"),
                    "application/octet-stream",
                )
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    assert "Extensión de archivo no permitida" in response.json()["message"]
    assert storage_calls == []


def test_rejects_file_exceeding_max_size_before_storage(monkeypatch):
    user_id = str(uuid4())
    storage_calls: list[dict] = []
    fake_client = _FakeSupabaseClient(storage_calls)

    monkeypatch.setattr(
        "apps.api.app.domains.library.controller_library.supabase",
        fake_client,
    )
    monkeypatch.setattr(domain_library, "MAX_LIBRARY_FILE_BYTES", 10)
    app.dependency_overrides[verify_supabase_jwt] = _override_jwt(user_id)

    try:
        response = upload_client.post(
            "/api/v1/library/files",
            files={
                "file": (
                    "datos_grandes.json",
                    BytesIO(b"{\"datos\": \"12345678901234567890\"}"),
                    "application/json",
                )
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 413
    assert "tamaño máximo permitido" in response.json()["message"]
    assert storage_calls == []

def test_rejects_disallowed_mime_type_before_storage(monkeypatch):
    user_id = str(uuid4())
    storage_calls: list[dict] = []
    fake_client = _FakeSupabaseClient(storage_calls)

    monkeypatch.setattr(
        "apps.api.app.domains.library.controller_library.supabase",
        fake_client,
    )
    app.dependency_overrides[verify_supabase_jwt] = _override_jwt(user_id)

    try:
        response = upload_client.post(
            "/api/v1/library/files",
            files={
                "file": (
                    "muestras.csv",
                    BytesIO(b"id,valor\n1,2.5\n"),
                    "application/x-msdownload",
                )
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    assert "Tipo de contenido MIME no permitido" in response.json()["message"]
    assert storage_calls == []


def test_rejects_empty_file_before_storage(monkeypatch):
    user_id = str(uuid4())
    storage_calls: list[dict] = []
    fake_client = _FakeSupabaseClient(storage_calls)

    monkeypatch.setattr(
        "apps.api.app.domains.library.controller_library.supabase",
        fake_client,
    )
    app.dependency_overrides[verify_supabase_jwt] = _override_jwt(user_id)

    try:
        response = upload_client.post(
            "/api/v1/library/files",
            files={
                "file": (
                    "vacio.pdf",
                    BytesIO(b""),
                    "application/pdf",
                )
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    assert "vacío" in response.json()["message"]
    assert storage_calls == []


def test_requires_authentication_for_library_upload():
    response = upload_client.post(
        "/api/v1/library/files",
        files={
            "file": (
                "muestras.csv",
                BytesIO(b"id,valor\n1,2.5\n"),
                "text/csv",
            )
        },
    )
    assert response.status_code == 401

RESOURCE_ID = uuid4()
VERSION_ID = uuid4()
NEXT_VERSION_ID = uuid4()
ORGANIZATION_ID = uuid4()


@pytest.fixture
def client():
    original_overrides = app.dependency_overrides.copy()
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(original_overrides)


class FakeQuery:
    def __init__(self, rows):
        self.rows = rows
        self.filters = {}
        self.neq_filters = {}
        self.updated = None
        self.inserted = None

    def select(self, *_args, **_kwargs):
        return self

    def update(self, payload):
        self.updated = payload
        return self

    def insert(self, payload):
        self.inserted = payload
        return self

    def eq(self, field, value):
        self.filters[field] = str(value)
        return self

    def neq(self, field, value):
        self.neq_filters[field] = str(value)
        return self

    def limit(self, _limit):
        return self

    def execute(self):
        if self.inserted is not None:
            self.rows.append(self.inserted.copy())
            return SimpleNamespace(data=[self.inserted.copy()])

        matching = [
            row
            for row in self.rows
            if all(
                str(row.get(field)) == value for field, value in self.filters.items()
            )
            and all(
                str(row.get(field)) != value
                for field, value in self.neq_filters.items()
            )
        ]
        if self.updated is not None:
            for row in matching:
                row.update(self.updated)
        return SimpleNamespace(data=[row.copy() for row in matching])


class FakeSchema:
    def __init__(self, database, schema_name):
        self.database = database
        self.schema_name = schema_name

    def table(self, table_name):
        return FakeQuery(self.database.rows_for(self.schema_name, table_name))


class FakeRpc:
    def __init__(self, resource_input, error=None):
        self.resource_input = resource_input
        self.error = error

    def execute(self):
        if self.error:
            raise APIError(self.error)

        created_at = datetime(2026, 11, 28, tzinfo=UTC).isoformat()
        return SimpleNamespace(
            data={
                "resource": {
                    "id": str(RESOURCE_ID),
                    "owner_organization_id": str(ORGANIZATION_ID),
                    "title": self.resource_input["p_title"],
                    "resource_type": self.resource_input["p_resource_type"],
                    "lake_id": self.resource_input["p_lake_id"],
                    "visibility": self.resource_input["p_visibility"],
                    "created_at": created_at,
                },
                "version": {
                    "id": str(VERSION_ID),
                    "version": self.resource_input["p_version"],
                    "status": "draft",
                    "created_at": created_at,
                },
            }
        )


class FakeDataRpc:
    def __init__(self, data):
        self.data = data

    def execute(self):
        return SimpleNamespace(data=self.data)


class FakeDatabase:
    def __init__(self, memberships, rpc_error=None, review_request=None):
        self.memberships = memberships
        self.review_requests = [review_request] if review_request else []
        self.rpc_error = rpc_error

    def rows_for(self, schema_name, table_name):
        if schema_name == "library" and table_name == "review_requests":
            return self.review_requests
        if schema_name == "public" and table_name == "memberships":
            return self.memberships
        raise AssertionError(f"Unexpected table: {schema_name}.{table_name}")

    def schema(self, schema_name):
        return FakeSchema(self, schema_name)

    def table(self, table_name):
        return FakeQuery(self.rows_for("public", table_name))

    def rpc(self, function_name, params):
        assert function_name == "create_library_resource_with_initial_version"
        return FakeRpc(params, self.rpc_error)


class FakeVersionDatabase(FakeDatabase):
    def __init__(self, memberships, extra_versions=None, resources=None):
        super().__init__(memberships)
        created_at = datetime(2026, 11, 28, tzinfo=UTC).isoformat()
        self.resources = resources or [
            {
                "id": str(RESOURCE_ID),
                "owner_organization_id": str(ORGANIZATION_ID),
            }
        ]
        self.versions = [
            {
                "id": str(VERSION_ID),
                "resource_id": str(RESOURCE_ID),
                "version": "1.0.0",
                "status": "draft",
                "author": {"status": "known", "name": "Equipo original"},
                "license": {"spdx_id": "CC-BY-4.0", "url": None},
                "source": {"name": "Fuente original", "url": None},
                "created_at": created_at,
            }
        ]
        if extra_versions:
            self.versions.extend(extra_versions)

    def rows_for(self, schema_name, table_name):
        if schema_name == "library" and table_name == "resources":
            return self.resources
        if schema_name == "library" and table_name == "resource_versions":
            return self.versions
        return super().rows_for(schema_name, table_name)

    def rpc(self, function_name, params):
        if function_name == "create_library_resource_version":
            if (
                params["p_resource_id"] != str(RESOURCE_ID)
                or params["p_owner_organization_id"] != str(ORGANIZATION_ID)
            ):
                raise APIError(
                    {"code": "P0002", "message": "Resource not found in organization"}
                )
            if any(row["version"] == params["p_version"] for row in self.versions):
                raise APIError(
                    {"code": "23505", "message": "Duplicate resource version"}
                )

            created_version = {
                "id": str(NEXT_VERSION_ID),
                "resource_id": str(RESOURCE_ID),
                "version": params["p_version"],
                "status": "draft",
                "author": params["p_author"],
                "license": params["p_license"],
                "source": params["p_source"],
                "created_at": datetime(2026, 11, 28, tzinfo=UTC).isoformat(),
            }
            self.versions.append(created_version)
            return FakeDataRpc(created_version)

        if function_name == "list_authorized_library_resource_versions":
            if (
                params["p_resource_id"] != str(RESOURCE_ID)
                or params["p_owner_organization_id"] != str(ORGANIZATION_ID)
            ):
                return FakeDataRpc(None)
            return FakeDataRpc(
                sorted(
                    self.versions,
                    key=lambda version: (
                        version["created_at"],
                        version["id"],
                    ),
                    reverse=True,
                )
            )

        assert function_name == "get_library_resource_version"
        version = next(
            (
                row
                for row in self.versions
                if row["id"] == params["p_version_id"]
                and row["resource_id"] == params["p_resource_id"]
                and params["p_resource_id"] == str(RESOURCE_ID)
                and params["p_owner_organization_id"] == str(ORGANIZATION_ID)
            ),
            None,
        )
        return FakeDataRpc(version)


class FakeLibraryListDatabase(FakeDatabase):
    def __init__(self, memberships, resources):
        super().__init__(memberships)
        self.resources = resources

    def rpc(self, function_name, params):
        assert function_name == "list_authorized_library_resources"
        assert params == {"p_owner_organization_id": str(ORGANIZATION_ID)}
        return FakeDataRpc(self.resources)


class FakePublicationDatabase(FakeDatabase):
    def __init__(self, memberships, current_status="approved"):
        super().__init__(memberships)
        self.audit_events = []
        self.resource = {
            "id": str(RESOURCE_ID),
            "owner_organization_id": str(ORGANIZATION_ID),
        }
        self.version = {
            "id": str(VERSION_ID),
            "resource_id": str(RESOURCE_ID),
            "version": "1.0.0",
            "status": current_status,
            "author": {"status": "known", "name": "Equipo científico"},
            "license": {"spdx_id": "CC-BY-4.0", "url": None},
            "source": {"name": "Repositorio científico", "url": None},
            "created_at": datetime(2026, 11, 28, tzinfo=UTC).isoformat(),
            "published_by": None,
            "published_at": None,
            "owner_organization_id": str(ORGANIZATION_ID),
            "title": "Secreto de la Organización A",
            "metadata": {"source": "Metadato privado A"},
        }
        self.resource_versions = [self.version]
        self.rpc_called = False
        self.rpc_call_count = 0
        self.publication_events = []

    def rpc(self, function_name, params):
        assert function_name == "publish_library_version"
        self.rpc_called = True
        self.rpc_call_count += 1
        if params["p_version_id"] != str(VERSION_ID) or params[
            "p_owner_organization_id"
        ] != str(ORGANIZATION_ID):
            raise APIError(
                {"code": "P0002", "message": "Version not found in organization"}
            )
        if self.version["status"] != "approved":
            raise APIError(
                {
                    "code": "P0001",
                    "message": "Only approved versions can be published",
                    "details": self.version["status"],
                }
            )

        self.version.update(
            status="published",
            published_by=params["p_published_by"],
            published_at=datetime(2026, 11, 28, tzinfo=UTC).isoformat(),
        )
        self.publication_events.append(
            {"version_id": params["p_version_id"], "published_by": params["p_published_by"]}
        )
        return FakeDataRpc(self.version)

    def rows_for(self, schema_name, table_name):
        if schema_name == "library" and table_name == "resource_versions":
            return [self.version]
        if schema_name == "library" and table_name == "resources":
            return [self.resource]
        if schema_name == "public" and table_name == "audit_events":
            return self.audit_events
        return super().rows_for(schema_name, table_name)


def valid_resource_payload():
    return {
        "title": "Guía del Lago Azul",
        "resource_type": "document",
        "version": "1.0.0",
        "author": {"status": "known", "name": "Equipo de monitoreo"},
        "license": {"spdx_id": "CC-BY-4.0", "url": None},
        "source": {"name": "Repositorio Lago Azul", "url": None},
    }


def valid_version_payload(version="1.1.0"):
    return {
        "version": version,
        "author": {"status": "known", "name": "Equipo de monitoreo"},
        "license": {"spdx_id": "CC-BY-4.0", "url": None},
        "source": {"name": "Repositorio Lago Azul", "url": None},
    }


def authorized_membership(user_id, role="author"):
    return {
        "user_id": str(user_id),
        "organization_id": str(ORGANIZATION_ID),
        "status": "active",
        "role": role,
    }


def resource_list_item(
    *,
    resource_id,
    owner_organization_id,
    title,
    visibility,
    version,
):
    created_at = datetime(2026, 11, 28, tzinfo=UTC).isoformat()
    version_row = None
    if version is not None:
        version_row = {
            "id": str(uuid4()),
            "resource_id": str(resource_id),
            "version": version["number"],
            "status": version["status"],
            "author": {"status": "known", "name": "Equipo científico"},
            "license": {"spdx_id": "CC-BY-4.0", "url": None},
            "source": {"name": "Repositorio científico", "url": None},
            "created_at": created_at,
        }
    return {
        "id": str(resource_id),
        "owner_organization_id": str(owner_organization_id),
        "title": title,
        "resource_type": "document",
        "lake_id": None,
        "visibility": visibility,
        "created_at": created_at,
        "version": version_row,
    }


def make_review_request(author_id):
    return {
        "id": str(uuid4()),
        "resource_version_id": str(uuid4()),
        "organization_id": str(uuid4()),
        "author_id": str(author_id),
        "status": "submitted",
        "decision": None,
        "reason": None,
        "decided_by": None,
        "decided_at": None,
    }


@pytest.mark.parametrize("role", ["author", "org_admin"])
def test_authorized_member_creates_resource_and_initial_draft(
    client, monkeypatch, role
):
    user_id = uuid4()
    database = FakeDatabase(
        [
            {
                "user_id": str(user_id),
                "organization_id": str(ORGANIZATION_ID),
                "status": "active",
                "role": role,
            }
        ]
    )
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        "/api/v1/library/resources",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
        json=valid_resource_payload(),
    )

    assert response.status_code == 201
    assert response.json()["id"] == str(RESOURCE_ID)
    assert response.json()["owner_organization_id"] == str(ORGANIZATION_ID)
    assert response.json()["initial_version"]["id"] == str(VERSION_ID)
    assert response.json()["initial_version"]["status"] == "draft"
    assert response.json()["visibility"] == "private"


def test_member_without_author_role_cannot_create_resource(client, monkeypatch):
    user_id = uuid4()
    database = FakeDatabase(
        [
            {
                "user_id": str(user_id),
                "organization_id": str(ORGANIZATION_ID),
                "status": "active",
                "role": "reviewer",
            }
        ]
    )
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        "/api/v1/library/resources",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
        json=valid_resource_payload(),
    )

    assert response.status_code == 403
    assert "membresía activa" in response.json()["message"]


def test_duplicate_resource_title_returns_conflict(client, monkeypatch):
    user_id = uuid4()
    database = FakeDatabase(
        [
            {
                "user_id": str(user_id),
                "organization_id": str(ORGANIZATION_ID),
                "status": "active",
                "role": "author",
            }
        ],
        rpc_error={
            "code": "23505",
            "message": "duplicate key value violates unique constraint",
        },
    )
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        "/api/v1/library/resources",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
        json=valid_resource_payload(),
    )

    assert response.status_code == 409
    assert "Ya existe un recurso" in response.json()["message"]


def test_new_resource_version_preserves_and_returns_each_version(
    client, monkeypatch
):
    user_id = uuid4()
    database = FakeVersionDatabase([authorized_membership(user_id)])
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        f"/api/v1/library/resources/{RESOURCE_ID}/versions",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
        json=valid_version_payload(),
    )

    assert response.status_code == 201
    assert response.json()["id"] == str(NEXT_VERSION_ID)
    assert response.json()["version"] == "1.1.0"
    assert response.json()["status"] == "draft"
    assert [row["version"] for row in database.versions] == ["1.0.0", "1.1.0"]

    original_response = client.get(
        f"/api/v1/library/resources/{RESOURCE_ID}/versions/{VERSION_ID}",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
    )
    new_response = client.get(
        f"/api/v1/library/resources/{RESOURCE_ID}/versions/{NEXT_VERSION_ID}",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
    )

    assert original_response.status_code == 200
    assert original_response.json()["version"] == "1.0.0"
    assert new_response.status_code == 200
    assert new_response.json()["version"] == "1.1.0"


def test_duplicate_resource_version_returns_conflict(client, monkeypatch):
    user_id = uuid4()
    database = FakeVersionDatabase([authorized_membership(user_id)])
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        f"/api/v1/library/resources/{RESOURCE_ID}/versions",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
        json=valid_version_payload("1.0.0"),
    )

    assert response.status_code == 409
    assert "versión indicada ya existe" in response.json()["message"]


def test_unknown_resource_version_returns_not_found(client, monkeypatch):
    user_id = uuid4()
    database = FakeVersionDatabase([authorized_membership(user_id)])
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.get(
        f"/api/v1/library/resources/{RESOURCE_ID}/versions/{NEXT_VERSION_ID}",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
    )

    assert response.status_code == 404


def test_list_resource_versions_returns_authorized_version_history(
    client, monkeypatch
):
    user_id = uuid4()
    database = FakeVersionDatabase([authorized_membership(user_id)])
    database.versions.append(
        {
            "id": str(NEXT_VERSION_ID),
            "resource_id": str(RESOURCE_ID),
            "version": "1.1.0",
            "status": "published",
            "author": {"status": "known", "name": "Equipo actualizado"},
            "license": {"spdx_id": "CC-BY-4.0", "url": None},
            "source": {"name": "Fuente actualizada", "url": None},
            "created_at": datetime(2026, 11, 29, tzinfo=UTC).isoformat(),
        }
    )
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.get(
        f"/api/v1/library/resources/{RESOURCE_ID}/versions",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
    )

    assert response.status_code == 200
    assert [version["version"] for version in response.json()] == [
        "1.1.0",
        "1.0.0",
    ]
    assert response.json()[0]["source"]["name"] == "Fuente actualizada"


def test_list_versions_returns_not_found_for_inaccessible_resource(
    client, monkeypatch
):
    user_id = uuid4()
    database = FakeVersionDatabase([authorized_membership(user_id)])
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.get(
        f"/api/v1/library/resources/{uuid4()}/versions",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
    )

    assert response.status_code == 404


def test_resource_list_includes_owned_drafts_and_published_public_resources(
    client, monkeypatch
):
    user_id = uuid4()
    another_organization_id = uuid4()
    database = FakeLibraryListDatabase(
        [authorized_membership(user_id, role="reviewer")],
        [
            resource_list_item(
                resource_id=uuid4(),
                owner_organization_id=ORGANIZATION_ID,
                title="Borrador propio",
                visibility="private",
                version={"number": "1.0.0", "status": "draft"},
            ),
            resource_list_item(
                resource_id=uuid4(),
                owner_organization_id=another_organization_id,
                title="Recurso público publicado",
                visibility="public",
                version={"number": "2.0.0", "status": "published"},
            ),
            resource_list_item(
                resource_id=uuid4(),
                owner_organization_id=another_organization_id,
                title="Borrador público ajeno",
                visibility="public",
                version={"number": "1.0.0", "status": "draft"},
            ),
            resource_list_item(
                resource_id=uuid4(),
                owner_organization_id=another_organization_id,
                title="Recurso privado ajeno",
                visibility="private",
                version={"number": "1.0.0", "status": "published"},
            ),
        ],
    )
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.get(
        "/api/v1/library/resources",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
    )

    assert response.status_code == 200
    resources = {resource["title"]: resource for resource in response.json()}
    assert set(resources) == {"Borrador propio", "Recurso público publicado"}
    assert resources["Borrador propio"]["version"]["status"] == "draft"
    assert resources["Recurso público publicado"]["version"]["status"] == "published"


def test_org_admin_publishes_approved_version_and_records_actor_and_date(
    client, monkeypatch
):
    user_id = uuid4()
    database = FakePublicationDatabase([authorized_membership(user_id, "org_admin")])
    monkeypatch.setattr(
        "apps.api.app.domains.library.controller_library.supabase", database
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        f"/api/v1/library/versions/{VERSION_ID}/publish",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
    )

    assert response.status_code == 200
    result = response.json()
    assert result["version_id"] == str(VERSION_ID)
    assert result["version"] == "1.0.0"
    assert result["status"] == "published"
    assert result["published_by"] == str(user_id)
    assert result["published_at"] == result["event_date"]
    assert database.version["published_by"] == str(user_id)
    assert datetime.fromisoformat(database.version["published_at"]) == datetime.fromisoformat(
        result["published_at"]
    )
    assert len(database.audit_events) == 1
    assert database.audit_events[0]["actor"] == str(user_id)
    assert datetime.fromisoformat(database.audit_events[0]["event_date"]) == (
        datetime.fromisoformat(result["published_at"])
    )
    assert database.audit_events[0]["metadata"] == {"version": "1.0.0"}


def test_org_admin_cannot_publish_another_organizations_version(client, monkeypatch):
    user_id = uuid4()
    organization_a = ORGANIZATION_ID
    organization_b = uuid4()
    database = FakePublicationDatabase(
        [
            {
                **authorized_membership(user_id, "org_admin"),
                "organization_id": str(organization_b),
            }
        ]
    )
    version_before = deepcopy(database.version)
    monkeypatch.setattr(
        "apps.api.app.domains.library.controller_library.supabase", database
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    try:
        assert organization_a != organization_b
        assert version_before["status"] == "approved"
        assert version_before["published_at"] is None

        response_for_member_organization = client.post(
            f"/api/v1/library/versions/{VERSION_ID}/publish",
            headers={"X-Organization-ID": str(organization_b)},
        )
        response_for_resource_organization = client.post(
            f"/api/v1/library/versions/{VERSION_ID}/publish",
            headers={"X-Organization-ID": str(organization_a)},
        )

        assert response_for_member_organization.status_code == 404
        assert response_for_resource_organization.status_code == 404
        for response in (
            response_for_member_organization,
            response_for_resource_organization,
        ):
            error_body = response.text.lower()
            assert "secreto de la organización a" not in error_body
            assert "metadato privado a" not in error_body
            assert "approved" not in error_body
            assert str(organization_a) not in error_body

        assert database.rpc_call_count == 0
        assert database.publication_events == []
        assert database.version == version_before
        assert database.audit_events == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.parametrize("role", ["author", "reviewer"])
def test_non_admin_cannot_publish_library_version(client, monkeypatch, role):
    user_id = uuid4()
    database = FakePublicationDatabase([authorized_membership(user_id, role)])
    monkeypatch.setattr(
        "apps.api.app.domains.library.controller_library.supabase", database
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        f"/api/v1/library/versions/{VERSION_ID}/publish",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
    )

    assert response.status_code == 403
    assert database.version["status"] == "approved"
    assert database.version["published_by"] is None
    assert database.version["published_at"] is None
    assert database.audit_events == []


@pytest.mark.parametrize(
    "current_status", ["draft", "submitted", "withdrawn", "published"]
)
def test_only_approved_library_versions_can_be_published(
    client, monkeypatch, current_status
):
    user_id = uuid4()
    database = FakePublicationDatabase(
        [authorized_membership(user_id, "org_admin")],
        current_status=current_status,
    )
    monkeypatch.setattr(
        "apps.api.app.domains.library.controller_library.supabase", database
    )
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        f"/api/v1/library/versions/{VERSION_ID}/publish",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
    )

    assert response.status_code == 409
    assert database.version["status"] == current_status
    assert database.version["published_by"] is None
    assert database.version["published_at"] is None
    assert database.audit_events == []


def test_other_organization_header_hides_library_version(client, monkeypatch):
    user_id = uuid4()
    database = FakePublicationDatabase([authorized_membership(user_id, "org_admin")])
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.post(
        f"/api/v1/library/versions/{VERSION_ID}/publish",
        headers={"X-Organization-ID": str(uuid4())},
    )

    assert response.status_code == 404
    assert response.json()["message"] == "La versión de biblioteca no existe."
    assert database.version["status"] == "approved"
    assert database.version["published_by"] is None
    assert database.version["published_at"] is None
    assert database.audit_events == []
@pytest.mark.parametrize("role", ["org_admin", "reviewer"])
def test_author_cannot_approve_own_version_with_review_role(client, monkeypatch, role):
    author_id = uuid4()
    review_request = make_review_request(author_id)
    database = FakeDatabase(
        [
            {
                "user_id": str(author_id),
                "organization_id": review_request["organization_id"],
                "status": "active",
                "role": role,
            }
        ],
        review_request=review_request,
    )
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(author_id)},
    )

    response = client.post(
        f"/api/v1/library/review-requests/{review_request['id']}/decision",
        json={"decision": "approved", "reason": "Revisión completa."},
    )

    assert response.status_code == 403
    assert response.json()["code"] == "SELF_REVIEW_FORBIDDEN"
    assert review_request["status"] == "submitted"
    assert review_request["decided_by"] is None


def test_second_authorized_reviewer_can_approve_request(client, monkeypatch):
    author_id = uuid4()
    reviewer_id = uuid4()
    review_request = make_review_request(author_id)
    database = FakeDatabase(
        [
            {
                "user_id": str(reviewer_id),
                "organization_id": review_request["organization_id"],
                "status": "active",
                "role": "reviewer",
            }
        ],
        review_request=review_request,
    )
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(reviewer_id)},
    )

    response = client.post(
        f"/api/v1/library/review-requests/{review_request['id']}/decision",
        json={"decision": "approved", "reason": "Criterios satisfechos."},
    )

    assert response.status_code == 200
    assert response.json()["status"] == "approved"
    assert response.json()["decided_by"] == str(reviewer_id)
    assert response.json()["author_id"] == str(author_id)


@pytest.mark.parametrize("role", ["author", "org_admin"])
def test_owner_org_member_can_edit_draft_version(client, monkeypatch, role):
    user_id = uuid4()
    database = FakeVersionDatabase([authorized_membership(user_id, role=role)])
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    payload = {
        "version": "1.0.1",
        "author": {"status": "known", "name": "Equipo actualizado"},
        "license": {"spdx_id": "MIT", "url": "https://opensource.org/licenses/MIT"},
        "source": {"name": "Fuente actualizada", "url": "https://example.org/src"},
    }
    response = client.patch(
        f"/api/v1/library/versions/{VERSION_ID}",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
        json=payload,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["id"] == str(VERSION_ID)
    assert body["status"] == "draft"
    assert body["version"] == "1.0.1"
    assert body["author"]["name"] == "Equipo actualizado"
    assert body["license"]["spdx_id"] == "MIT"
    assert body["source"]["name"] == "Fuente actualizada"
    assert database.versions[0]["author"]["name"] == "Equipo actualizado"


def test_editing_published_version_returns_409_and_preserves_metadata(
    client, monkeypatch
):
    user_id = uuid4()
    published_id = uuid4()
    original_published = {
        "id": str(published_id),
        "resource_id": str(RESOURCE_ID),
        "version": "2.0.0",
        "status": "published",
        "author": {"status": "known", "name": "Autor publicado"},
        "license": {"spdx_id": "CC-BY-4.0", "url": None},
        "source": {"name": "Fuente publicada", "url": None},
        "created_at": datetime(2026, 11, 28, tzinfo=UTC).isoformat(),
    }
    database = FakeVersionDatabase(
        [authorized_membership(user_id, role="org_admin")],
        extra_versions=[original_published.copy()],
    )
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.patch(
        f"/api/v1/library/versions/{published_id}",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
        json={
            "version": "2.0.1",
            "author": {"status": "known", "name": "Intento de cambio"},
            "license": {"spdx_id": "MIT", "url": None},
            "source": {"name": "Fuente alterada", "url": None},
        },
    )

    assert response.status_code == 409
    assert response.headers["x-error-code"] == "LIBRARY_VERSION_NOT_DRAFT"
    stored_published = next(
        row for row in database.versions if row["id"] == str(published_id)
    )
    assert stored_published == original_published


def test_other_organization_cannot_edit_draft_version(client, monkeypatch):
    user_id = uuid4()
    other_org_id = uuid4()
    database = FakeVersionDatabase(
        [
            {
                "user_id": str(user_id),
                "organization_id": str(other_org_id),
                "status": "active",
                "role": "org_admin",
            }
        ]
    )
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.patch(
        f"/api/v1/library/versions/{VERSION_ID}",
        headers={"X-Organization-ID": str(other_org_id)},
        json={"author": {"status": "known", "name": "Otra organización"}},
    )

    assert response.status_code == 403
    assert database.versions[0]["author"]["name"] == "Equipo original"


def test_non_author_role_cannot_edit_draft_version(client, monkeypatch):
    user_id = uuid4()
    database = FakeVersionDatabase([authorized_membership(user_id, role="reviewer")])
    monkeypatch.setattr(controller_library, "supabase", database)
    monkeypatch.setitem(
        app.dependency_overrides,
        verify_supabase_jwt,
        lambda: {"sub": str(user_id)},
    )

    response = client.patch(
        f"/api/v1/library/versions/{VERSION_ID}",
        headers={"X-Organization-ID": str(ORGANIZATION_ID)},
        json={"version": "1.0.2"},
    )

    assert response.status_code == 403
    assert database.versions[0]["version"] == "1.0.0"
