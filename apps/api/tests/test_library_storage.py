import hashlib
import json
from pathlib import Path

import pytest

from apps.api.app.domains.library.service_library import (
    retrieve_and_verify_library_file,
    store_library_file_with_checksum,
)

FIXTURE_DIR = Path(__file__).resolve().parent / "fixtures" / "library"
CSV_PATH = FIXTURE_DIR / "sample_library.csv"
MANIFEST_PATH = FIXTURE_DIR / "sample_library.manifest.json"

RESOURCE_ID = "11111111-1111-4111-8111-111111111111"
VERSION_ID = "22222222-2222-4222-8222-222222222222"


class FakeStorageBucket:
    def __init__(self, store: dict[str, bytes]):
        self._store = store
        self.last_file_options: dict[str, str] | None = None

    def upload(
        self,
        path: str,
        content: bytes,
        file_options: dict[str, str] | None = None,
    ) -> dict[str, str]:
        if path in self._store and file_options and file_options.get("upsert") != "true":
            raise FileExistsError(f"El archivo ya existe en Storage: {path}")
        self._store[path] = bytes(content)
        self.last_file_options = file_options
        return {"path": path}

    def download(self, path: str) -> bytes:
        if path not in self._store:
            raise FileNotFoundError(f"Archivo no encontrado en Storage: {path}")
        return self._store[path]

    def remove(self, paths: list[str]) -> list[dict[str, str]]:
        removed = []
        for path in paths:
            if path in self._store:
                del self._store[path]
                removed.append({"path": path})
        return removed


class FakeStorageClient:
    def __init__(self):
        self.buckets: dict[str, FakeStorageBucket] = {}
        self.raw_objects: dict[str, dict[str, bytes]] = {}

    def from_(self, bucket_name: str) -> FakeStorageBucket:
        if bucket_name not in self.buckets:
            backing: dict[str, bytes] = {}
            self.raw_objects[bucket_name] = backing
            self.buckets[bucket_name] = FakeStorageBucket(backing)
        return self.buckets[bucket_name]


class FakeLibraryFilesTable:
    def __init__(self, client):
        self.client = client
        self.filters: dict[str, str] = {}
        self.inserted: dict[str, str | int] | None = None

    def insert(self, metadata: dict[str, str | int]):
        self.inserted = metadata
        return self

    def select(self, *_args, **_kwargs):
        return self

    def eq(self, field: str, value: str):
        self.filters[field] = value
        return self

    def limit(self, _limit: int):
        return self

    def execute(self):
        if self.inserted is not None:
            if self.client.database_error is not None:
                raise self.client.database_error
            row = {**self.inserted, "id": "test-file-id"}
            self.client.file_metadata.append(row)
            data = [row]
        else:
            data = [
                row
                for row in self.client.file_metadata
                if all(row.get(field) == value for field, value in self.filters.items())
            ][:1]
        return type("Response", (), {"data": data})()


class FakeLibrarySchema:
    def __init__(self, client):
        self.client = client

    def table(self, table_name: str):
        assert table_name == "version_files"
        return FakeLibraryFilesTable(self.client)


class FakeSupabaseClient:
    def __init__(self):
        self.storage = FakeStorageClient()
        self.file_metadata: list[dict[str, str | int]] = []
        self.database_error: Exception | None = None

    def schema(self, schema_name: str):
        assert schema_name == "library"
        return FakeLibrarySchema(self)


def test_stores_sample_library_fixture_with_checksum_and_recovers_identical_bytes():
    original_bytes = CSV_PATH.read_bytes().replace(b"\r\n", b"\n")
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    client = FakeSupabaseClient()

    reference = store_library_file_with_checksum(
        client,
        resource_id=RESOURCE_ID,
        version_id=VERSION_ID,
        filename=manifest["file_name"],
        content=original_bytes,
        content_type=manifest["media_type"],
        expected_checksum=manifest["sha256"],
    )

    assert reference["checksum"] == manifest["sha256"]
    assert reference["size_bytes"] == len(original_bytes)
    assert reference["storage_path"] == (
        f"{RESOURCE_ID}/{VERSION_ID}/sample_library.csv"
    )
    assert reference["resource_version_id"] == VERSION_ID
    assert (
        client.storage.buckets[reference["bucket"]].last_file_options["upsert"]
        == "false"
    )
    assert client.file_metadata[0]["checksum"] == manifest["sha256"]
    assert client.file_metadata[0]["size_bytes"] == len(original_bytes)

    recovered_bytes = retrieve_and_verify_library_file(
        client,
        storage_path=reference["storage_path"],
        bucket=reference["bucket"],
    )

    assert recovered_bytes == original_bytes
    assert hashlib.sha256(recovered_bytes).hexdigest() == reference["checksum"]


def test_removes_uploaded_object_when_database_metadata_persistence_fails():
    original_bytes = CSV_PATH.read_bytes().replace(b"\r\n", b"\n")
    client = FakeSupabaseClient()
    client.database_error = RuntimeError("database unavailable")

    with pytest.raises(RuntimeError, match="database unavailable"):
        store_library_file_with_checksum(
            client,
            resource_id=RESOURCE_ID,
            version_id=VERSION_ID,
            filename="sample_library.csv",
            content=original_bytes,
        )

    assert client.storage.raw_objects == {"library_files": {}}


def test_does_not_overwrite_existing_library_file():
    original_bytes = CSV_PATH.read_bytes().replace(b"\r\n", b"\n")
    client = FakeSupabaseClient()
    reference = store_library_file_with_checksum(
        client,
        resource_id=RESOURCE_ID,
        version_id=VERSION_ID,
        filename="sample_library.csv",
        content=original_bytes,
    )

    with pytest.raises(FileExistsError, match="ya existe"):
        store_library_file_with_checksum(
            client,
            resource_id=RESOURCE_ID,
            version_id=VERSION_ID,
            filename="sample_library.csv",
            content=b"different,bytes\n",
        )

    assert (
        client.storage.raw_objects[reference["bucket"]][reference["storage_path"]]
        == original_bytes
    )


def test_rejects_storage_when_expected_checksum_does_not_match():
    original_bytes = CSV_PATH.read_bytes().replace(b"\r\n", b"\n")
    client = FakeSupabaseClient()
    wrong_checksum = "0" * 64

    with pytest.raises(ValueError, match="no coincide"):
        store_library_file_with_checksum(
            client,
            resource_id=RESOURCE_ID,
            version_id=VERSION_ID,
            filename="sample_library.csv",
            content=original_bytes,
            expected_checksum=wrong_checksum,
        )

    assert client.storage.raw_objects == {}


def test_rejects_corrupted_bytes_on_recovery():
    original_bytes = CSV_PATH.read_bytes().replace(b"\r\n", b"\n")
    client = FakeSupabaseClient()

    reference = store_library_file_with_checksum(
        client,
        resource_id=RESOURCE_ID,
        version_id=VERSION_ID,
        filename="sample_library.csv",
        content=original_bytes,
    )

    client.storage.raw_objects[reference["bucket"]][reference["storage_path"]] = (
        b"corrupted,data\n"
    )

    with pytest.raises(ValueError, match="no coinciden con el checksum"):
        retrieve_and_verify_library_file(
            client,
            storage_path=reference["storage_path"],
            expected_checksum=reference["checksum"],
            bucket=reference["bucket"],
        )


def test_rejects_invalid_filename_path_traversal():
    original_bytes = CSV_PATH.read_bytes().replace(b"\r\n", b"\n")
    client = FakeSupabaseClient()

    with pytest.raises(ValueError, match="segmentos de ruta"):
        store_library_file_with_checksum(
            client,
            resource_id=RESOURCE_ID,
            version_id=VERSION_ID,
            filename="../sample_library.csv",
            content=original_bytes,
        )
