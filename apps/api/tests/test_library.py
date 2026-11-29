from io import BytesIO
from uuid import uuid4

from fastapi.testclient import TestClient

from apps.api.app.core.auth import verify_supabase_jwt
from apps.api.app.domains.library import domain_library
from apps.api.app.main import app

client = TestClient(app)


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
        response = client.post(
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
        response = client.post(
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
        response = client.post(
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
        response = client.post(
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
        response = client.post(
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
    response = client.post(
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
