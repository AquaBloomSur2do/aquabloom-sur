"""Importación de archivos e insumos preparados contra PostgreSQL REAL y disco real.

- `POST /api/v1/imports`: 201, 200 (reutilización por checksum y por clave), 400,
  409, 413, 422, JPEG y PNG, límite exacto de 100 MiB y 5 subidas simultáneas.
- `POST /api/v1/ingestion/prepared`: 201, 404, 409, 422 y 401.
- `core/file_storage.py`: rutas generadas por el servidor, sin salir de la raíz.
- `STORAGE_ROOT`/`TMPDIR` en producción: la API no arranca si faltan o no sirven.

Sin mocks de BD ni `dependency_overrides`. `STORAGE_ROOT` apunta a una carpeta
temporal de cada prueba. Todos los datos son sintéticos y se borran por id.
"""

from __future__ import annotations

import hashlib
import os
import re
import struct
import threading
import zlib
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database, file_storage
from apps.api.app.core.config import Settings, StartupConfigurationError, settings

pytest_plugins = ("apps.api.tests.pg_fixtures",)

MAX_BYTES = 100 * 1024 * 1024
STORAGE_PATH_PATTERN = re.compile(
    r"imports/\d{4}/\d{2}/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)


# --- Fixtures -----------------------------------------------------------------------


@pytest.fixture
def storage_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """`STORAGE_ROOT` de la prueba: carpeta temporal propia (configuración, no BD)."""
    root = tmp_path / "storage"
    root.mkdir()
    monkeypatch.setattr(settings, "storage_root", str(root))
    return root


@pytest.fixture
def import_cleanup(pg_pool: None) -> Iterator[Callable[..., None]]:
    """Registra ids de `imports` y `prepared_inputs` para borrarlos en orden de FK."""
    import_ids: list[str] = []
    prepared_ids: list[str] = []

    def track(*, import_id: Any = None, prepared_id: Any = None) -> None:
        if import_id is not None:
            import_ids.append(str(import_id))
        if prepared_id is not None:
            prepared_ids.append(str(prepared_id))

    yield track
    with database.get_db_connection() as connection:
        if prepared_ids or import_ids:
            connection.execute(
                """
                DELETE FROM public.prepared_inputs
                WHERE id = ANY(%s::uuid[]) OR original_import_id = ANY(%s::uuid[])
                """,
                (prepared_ids, import_ids),
            )
        if import_ids:
            connection.execute(
                "DELETE FROM public.imports WHERE id = ANY(%s::uuid[])",
                (import_ids,),
            )


@pytest.fixture
def auth_headers(create_pg_user, create_pg_session) -> dict[str, str]:
    user = create_pg_user(role="investigador")
    return create_pg_session(user)["headers"]


# --- Helpers ------------------------------------------------------------------------


def synthetic_bytes(label: str = "csv") -> bytes:
    return f"fecha,valor,etiqueta\n2026-11-11,15.5,{label}-{uuid4()}\n".encode()


def post_import(
    client: TestClient,
    headers: dict[str, str] | None,
    content: bytes | Any,
    *,
    filename: str = "mediciones.csv",
    content_type: str = "text/csv",
    key: str | None = None,
):
    request_headers = dict(headers or {})
    if key is not None:
        request_headers["X-Idempotency-Key"] = key
    return client.post(
        "/api/v1/imports",
        headers=request_headers,
        files={"file": (filename, content, content_type)},
    )


def stored_files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file())


def import_row(import_id: str) -> dict[str, Any] | None:
    return database.fetch_one(
        """
        SELECT id, filename, content_type, checksum, file_size, idempotency_key,
               storage_path, status
        FROM public.imports WHERE id = %s
        """,
        (import_id,),
    )


def sha256_of_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def write_sparse_file(path: Path, size: int) -> Path:
    """Archivo de `size` bytes: 32 bytes aleatorios y el resto en cero (disperso)."""
    with path.open("wb") as handle:
        handle.write(os.urandom(32))
        handle.truncate(size)
    return path


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def synthetic_png() -> bytes:
    """PNG válido de 1×1 en escala de grises, con un `tEXt` único por prueba."""
    return (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 0, 0, 0, 0))
        + _png_chunk(b"tEXt", b"Comment\x00" + uuid4().hex.encode())
        + _png_chunk(b"IDAT", zlib.compress(b"\x00\x80"))
        + _png_chunk(b"IEND", b"")
    )


def synthetic_jpeg() -> bytes:
    """JPEG baseline válido de 1×1 en escala de grises, con un comentario único."""
    comment = uuid4().hex.encode()
    one_symbol_table = bytes([1] + [0] * 15) + b"\x00"  # un código de 1 bit → símbolo 0
    return (
        b"\xff\xd8"  # SOI
        + b"\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00"  # APP0
        + b"\xff\xfe"
        + struct.pack(">H", len(comment) + 2)
        + comment  # COM
        + b"\xff\xdb\x00\x43\x00"
        + b"\x01" * 64  # DQT
        + b"\xff\xc0\x00\x0b\x08\x00\x01\x00\x01\x01\x01\x11\x00"  # SOF0 1×1
        + b"\xff\xc4\x00\x14\x00"
        + one_symbol_table  # DHT DC
        + b"\xff\xc4\x00\x14\x10"
        + one_symbol_table  # DHT AC (EOB)
        + b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"  # SOS
        + b"\x3f"  # DC=0 y EOB, relleno con unos
        + b"\xff\xd9"  # EOI
    )


# --- POST /api/v1/imports -------------------------------------------------------------


def test_import_requires_bearer(api_client, storage_root):
    response = post_import(api_client, None, synthetic_bytes())

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert stored_files(storage_root) == []


def test_create_import_returns_201_and_stores_file_and_row(
    api_client, auth_headers, storage_root, import_cleanup
):
    content = synthetic_bytes()

    response = post_import(
        api_client,
        {**auth_headers, "X-Correlation-ID": "corr-import-201"},
        content,
        filename="../../etc/mediciones.csv",
    )

    assert response.status_code == 201, response.text
    body = response.json()
    import_cleanup(import_id=body["id"])
    assert response.headers["X-Correlation-ID"] == "corr-import-201"
    assert set(body) == {
        "id",
        "filename",
        "content_type",
        "checksum",
        "file_size",
        "status",
        "created_at",
    }
    assert body["filename"] == "mediciones.csv"
    assert body["content_type"] == "text/csv"
    assert body["checksum"] == hashlib.sha256(content).hexdigest()
    assert body["file_size"] == len(content)
    assert body["status"] == "pending"

    row = import_row(body["id"])
    assert row is not None
    assert STORAGE_PATH_PATTERN.fullmatch(row["storage_path"])
    assert "mediciones" not in row["storage_path"]
    stored = storage_root / row["storage_path"]
    assert stored.read_bytes() == content
    assert stored_files(storage_root) == [stored]


def test_same_bytes_without_key_returns_200_with_existing_import(
    api_client, auth_headers, storage_root, import_cleanup
):
    content = synthetic_bytes()
    first = post_import(api_client, auth_headers, content)
    import_cleanup(import_id=first.json()["id"])

    second = post_import(api_client, auth_headers, content, filename="otra.csv")

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json() == first.json()
    assert len(stored_files(storage_root)) == 1


def test_same_key_and_same_bytes_returns_200(
    api_client, auth_headers, storage_root, import_cleanup
):
    content = synthetic_bytes()
    key = f"importacion-{uuid4()}"
    first = post_import(api_client, auth_headers, content, key=key)
    import_cleanup(import_id=first.json()["id"])

    second = post_import(api_client, auth_headers, content, key=f"  {key}  ")

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert import_row(first.json()["id"])["idempotency_key"] == key
    assert len(stored_files(storage_root)) == 1


def test_key_reused_with_other_bytes_returns_409_without_new_file(
    api_client, auth_headers, storage_root, import_cleanup
):
    key = f"importacion-{uuid4()}"
    first = post_import(api_client, auth_headers, synthetic_bytes("a"), key=key)
    import_cleanup(import_id=first.json()["id"])
    other = synthetic_bytes("b")

    response = post_import(api_client, auth_headers, other, key=key)

    assert first.status_code == 201
    assert response.status_code == 409
    assert response.json()["error"] == "HTTP Error"
    assert len(stored_files(storage_root)) == 1
    assert (
        database.fetch_one(
            "SELECT 1 FROM public.imports WHERE checksum = %s",
            (hashlib.sha256(other).hexdigest(),),
        )
        is None
    )


def test_empty_file_returns_400(api_client, auth_headers, storage_root):
    response = post_import(api_client, auth_headers, b"")

    assert response.status_code == 400
    assert response.json()["message"] == "El archivo de importación está vacío."
    assert stored_files(storage_root) == []


def test_file_over_100_mib_returns_413_and_leaves_nothing(
    api_client, auth_headers, storage_root, tmp_path
):
    big = write_sparse_file(tmp_path / "grande.bin", MAX_BYTES + 1)

    with big.open("rb") as handle:
        response = post_import(
            api_client,
            auth_headers,
            handle,
            filename="grande.bin",
            content_type="application/octet-stream",
        )

    assert response.status_code == 413
    assert stored_files(storage_root) == []
    assert (
        database.fetch_one(
            "SELECT 1 FROM public.imports WHERE checksum = %s",
            (sha256_of_path(big),),
        )
        is None
    )


def test_file_of_exactly_100_mib_returns_201(
    api_client, auth_headers, storage_root, tmp_path, import_cleanup
):
    exact = write_sparse_file(tmp_path / "exacto.bin", MAX_BYTES)

    with exact.open("rb") as handle:
        response = post_import(
            api_client,
            auth_headers,
            handle,
            filename="exacto.bin",
            content_type="application/octet-stream",
        )

    assert response.status_code == 201, response.text
    body = response.json()
    import_cleanup(import_id=body["id"])
    assert body["file_size"] == MAX_BYTES
    assert body["checksum"] == sha256_of_path(exact)
    stored = storage_root / import_row(body["id"])["storage_path"]
    assert sha256_of_path(stored) == body["checksum"]


@pytest.mark.parametrize("key", ["k" * 256, "   "])
def test_invalid_idempotency_key_returns_422(
    api_client, auth_headers, storage_root, key
):
    response = post_import(api_client, auth_headers, synthetic_bytes(), key=key)

    assert response.status_code == 422
    assert stored_files(storage_root) == []


@pytest.mark.parametrize(
    ("factory", "filename", "content_type"),
    [
        (synthetic_jpeg, "foto.jpg", "image/jpeg"),
        (synthetic_png, "foto.png", "image/png"),
    ],
)
def test_photo_upload_keeps_content_type_and_reupload_returns_200(
    api_client,
    auth_headers,
    storage_root,
    import_cleanup,
    factory,
    filename,
    content_type,
):
    photo = factory()

    first = post_import(
        api_client, auth_headers, photo, filename=filename, content_type=content_type
    )
    second = post_import(
        api_client, auth_headers, photo, filename=filename, content_type=content_type
    )

    assert first.status_code == 201, first.text
    import_cleanup(import_id=first.json()["id"])
    assert first.json()["content_type"] == content_type
    assert first.json()["file_size"] == len(photo)
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert [path.read_bytes() for path in stored_files(storage_root)] == [photo]


def test_five_simultaneous_identical_uploads_create_one_row_and_one_file(
    auth_headers, storage_root, import_cleanup
):
    from apps.api.app.main import app

    content = synthetic_bytes("concurrente")
    checksum = hashlib.sha256(content).hexdigest()
    barrier = threading.Barrier(5)

    def upload(_: int):
        client = TestClient(app)
        barrier.wait()
        return post_import(client, auth_headers, content)

    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(pool.map(upload, range(5)))

    statuses = sorted(response.status_code for response in responses)
    ids = {response.json()["id"] for response in responses}
    for import_id in ids:
        import_cleanup(import_id=import_id)
    assert statuses == [200, 200, 200, 200, 201]
    assert len(ids) == 1
    rows = database.fetch_all(
        "SELECT id, storage_path FROM public.imports WHERE checksum = %s", (checksum,)
    )
    assert len(rows) == 1
    files = stored_files(storage_root)
    assert files == [storage_root / rows[0]["storage_path"]]
    assert files[0].read_bytes() == content


# --- POST /api/v1/ingestion/prepared ----------------------------------------------------


@pytest.fixture
def existing_import(api_client, auth_headers, storage_root, import_cleanup):
    response = post_import(api_client, auth_headers, synthetic_bytes("insumo"))
    assert response.status_code == 201, response.text
    import_cleanup(import_id=response.json()["id"])
    return response.json()


def test_prepared_input_returns_201_with_trimmed_source_key(
    api_client, auth_headers, existing_import, import_cleanup
):
    source_key = f"lago-referencia/{uuid4()}"

    response = api_client.post(
        "/api/v1/ingestion/prepared",
        headers=auth_headers,
        json={
            "original_import_id": existing_import["id"],
            "source_key": f"   {source_key}  ",
            "metadata": {"estacion": "LR-01", "unidad": "°C"},
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    import_cleanup(prepared_id=body["id"])
    assert body["original_import_id"] == existing_import["id"]
    assert body["source_key"] == source_key
    assert body["metadata"] == {"estacion": "LR-01", "unidad": "°C"}
    row = database.fetch_one(
        "SELECT source_key, metadata FROM public.prepared_inputs WHERE id = %s",
        (body["id"],),
    )
    assert row == {"source_key": source_key, "metadata": body["metadata"]}


def test_prepared_input_accepts_empty_metadata(
    api_client, auth_headers, existing_import, import_cleanup
):
    response = api_client.post(
        "/api/v1/ingestion/prepared",
        headers=auth_headers,
        json={
            "original_import_id": existing_import["id"],
            "source_key": f"vacio/{uuid4()}",
            "metadata": {},
        },
    )

    assert response.status_code == 201, response.text
    import_cleanup(prepared_id=response.json()["id"])
    assert response.json()["metadata"] == {}


def test_prepared_input_for_missing_import_returns_404(api_client, auth_headers):
    response = api_client.post(
        "/api/v1/ingestion/prepared",
        headers=auth_headers,
        json={
            "original_import_id": str(uuid4()),
            "source_key": f"inexistente/{uuid4()}",
            "metadata": {},
        },
    )

    assert response.status_code == 404
    assert response.json()["error"] == "Not Found"


def test_duplicate_source_key_returns_409(
    api_client, auth_headers, existing_import, import_cleanup
):
    payload = {
        "original_import_id": existing_import["id"],
        "source_key": f"duplicada/{uuid4()}",
        "metadata": {},
    }
    first = api_client.post(
        "/api/v1/ingestion/prepared", headers=auth_headers, json=payload
    )
    import_cleanup(prepared_id=first.json()["id"])

    second = api_client.post(
        "/api/v1/ingestion/prepared",
        headers=auth_headers,
        json={**payload, "source_key": f"  {payload['source_key']} "},
    )

    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["error"] == "HTTP Error"


@pytest.mark.parametrize("source_key", ["   ", "x" * 256])
def test_invalid_source_key_returns_422(
    api_client, auth_headers, existing_import, source_key
):
    response = api_client.post(
        "/api/v1/ingestion/prepared",
        headers=auth_headers,
        json={
            "original_import_id": existing_import["id"],
            "source_key": source_key,
            "metadata": {},
        },
    )

    assert response.status_code == 422


def test_prepared_input_requires_bearer(api_client):
    response = api_client.post(
        "/api/v1/ingestion/prepared",
        json={
            "original_import_id": str(uuid4()),
            "source_key": "sin-token",
            "metadata": {},
        },
    )

    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


# --- core/file_storage.py ----------------------------------------------------------------


def test_file_storage_round_trip_uses_server_generated_paths(storage_root):
    stored = file_storage.save_bytes(b"contenido sintetico", prefix="imports")

    assert STORAGE_PATH_PATTERN.fullmatch(stored.storage_path)
    assert stored.sha256 == hashlib.sha256(b"contenido sintetico").hexdigest()
    with file_storage.open_file(stored.storage_path) as handle:
        assert handle.read() == b"contenido sintetico"
    assert file_storage.file_sha256(stored.storage_path) == stored.sha256
    assert file_storage.delete_file(stored.storage_path) is True
    assert file_storage.delete_file(stored.storage_path) is False
    assert stored_files(storage_root) == []


@pytest.mark.parametrize(
    "storage_path",
    [
        "",
        "../fuera.csv",
        "imports/../../fuera.csv",
        "/etc/passwd",
        "imports\\x",
        ".",
        "C:/Windows/win.ini",
        "imports//x",
        "imports/.partial-x",
    ],
)
def test_file_storage_rejects_paths_outside_root(storage_root, storage_path):
    with pytest.raises(file_storage.InvalidStoragePathError):
        file_storage.resolve_storage_path(storage_path)


@pytest.mark.parametrize("prefix", ["", "../x", "Imports", "a/b"])
def test_file_storage_rejects_invalid_prefix(storage_root, prefix):
    with pytest.raises(file_storage.InvalidStoragePathError):
        file_storage.new_storage_path(prefix)


# --- STORAGE_ROOT y TMPDIR al arrancar en producción --------------------------------------


def _set_production_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql://aquabloom:clave-sintetica@db:5432/aquabloom"
    )
    monkeypatch.setenv("JWT_SECRET", "jwt-sintetico-de-produccion-de-32-caracteres")
    monkeypatch.setenv("SATELLITE_SERVICE_URL", "http://satellite:8002")
    monkeypatch.setenv("SCIENTIFIC_SERVICE_URL", "http://scientific:8003")
    for name in ("SUPABASE_URL", "SUPABASE_KEY", "SUPABASE_JWT_SECRET", "CORE_API_URL"):
        monkeypatch.delenv(name, raising=False)


def _startup_issue_variables(excinfo: pytest.ExceptionInfo) -> set[str]:
    return {issue.variable for issue in excinfo.value.issues}


def test_production_without_storage_root_does_not_start(monkeypatch):
    _set_production_env(monkeypatch)
    monkeypatch.delenv("STORAGE_ROOT", raising=False)

    with pytest.raises(StartupConfigurationError) as excinfo:
        Settings(_env_file=None)

    assert "STORAGE_ROOT" in _startup_issue_variables(excinfo)


@pytest.mark.parametrize("kind", ["relative", "file"])
def test_production_with_unusable_storage_root_does_not_start(
    monkeypatch, tmp_path, kind
):
    _set_production_env(monkeypatch)
    if kind == "relative":
        value = "datos/relativos"
    else:
        blocker = tmp_path / "no-es-carpeta"
        blocker.write_text("x")
        value = str(blocker)
    monkeypatch.setenv("STORAGE_ROOT", value)

    with pytest.raises(StartupConfigurationError) as excinfo:
        Settings(_env_file=None)

    assert "STORAGE_ROOT" in _startup_issue_variables(excinfo)


def test_production_with_writable_storage_root_starts_and_creates_tmpdir(
    monkeypatch, tmp_path
):
    import tempfile

    _set_production_env(monkeypatch)
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path / "data"))
    monkeypatch.setenv("TMPDIR", str(tmp_path / "data" / "tmp"))
    monkeypatch.setattr(tempfile, "tempdir", None)

    cfg = Settings(_env_file=None)

    assert cfg.resolved_storage_root == tmp_path / "data"
    assert (tmp_path / "data").is_dir()
    assert (tmp_path / "data" / "tmp").is_dir()


def test_development_without_storage_root_uses_temp_folder(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setenv("JWT_SECRET", "jwt-sintetico-de-desarrollo-de-32-caracteres")
    monkeypatch.delenv("STORAGE_ROOT", raising=False)

    cfg = Settings(_env_file=None)

    assert cfg.resolved_storage_root.name == "aquabloom-storage"
