"""Artefactos de modelo contra PostgreSQL REAL y disco real (Ticket B2, AQU-495).

- `POST /api/v1/executions/{job_id}/artifact`: 201, 200 por reutilización, 409 por
  tipo de trabajo y por checksum, 400, 413, 404, 401 sin credencial interna y dos
  subidas simultáneas.
- `GET /api/v1/executions/{job_id}/artifact`: 200, 404 (trabajo, artefacto y otra
  organización), 409 por tipo y 403 sin membresía.

Sin mocks de BD. `STORAGE_ROOT` apunta a una carpeta temporal de cada prueba. Todos
los datos son sintéticos y se borran por id (`pg_cleanup` limpia `model_artifacts`).
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from apps.api.app.core import config, database
from apps.api.app.core.config import settings
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

INTERNAL_TOKEN = "internal-token-sintetico-ticket-b2"
ARTIFACT_PATH = "/api/v1/executions/{job_id}/artifact"
MAX_BYTES = 100 * 1024 * 1024
STORAGE_PATH_PATTERN = re.compile(
    r"model-artifacts/\d{4}/\d{2}/"
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
)


# --- Fixtures -----------------------------------------------------------------------


@pytest.fixture
def internal_token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(
        config.settings, "internal_service_token", SecretStr(INTERNAL_TOKEN)
    )
    return INTERNAL_TOKEN


@pytest.fixture
def storage_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """`STORAGE_ROOT` de la prueba: carpeta temporal propia."""
    root = tmp_path / "storage"
    root.mkdir()
    monkeypatch.setattr(settings, "storage_root", str(root))
    return root


@pytest.fixture
def member_and_org(
    create_pg_user: Callable[..., dict[str, Any]],
    create_pg_organization: Callable[..., dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    user = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(user, "investigador")])
    return user, org


# --- Helpers ------------------------------------------------------------------------


def artifact_url(job_id: Any) -> str:
    return ARTIFACT_PATH.format(job_id=job_id)


def model_bytes(label: str = "modelo") -> bytes:
    return f"PK-sintetico {label} {uuid4()}".encode()


def upload(
    client: TestClient,
    job_id: Any,
    content: bytes | Any,
    *,
    token: str | None = INTERNAL_TOKEN,
    filename: str = "modelo.joblib",
    content_type: str = "application/octet-stream",
):
    headers = {"X-Internal-Token": token} if token is not None else {}
    return client.post(
        artifact_url(job_id),
        headers=headers,
        files={"file": (filename, content, content_type)},
    )


def read(client: TestClient, job_id: Any, user: dict[str, Any], org_id: Any):
    return client.get(
        artifact_url(job_id),
        headers={**user["headers"], "X-Organization-ID": str(org_id)},
    )


def stored_files(root: Path) -> list[Path]:
    return sorted(path for path in root.rglob("*") if path.is_file())


def artifact_rows(job_id: Any) -> list[dict[str, Any]]:
    with database.get_db_connection() as connection:
        return connection.execute(
            "SELECT * FROM public.model_artifacts WHERE training_job_id = %s",
            (str(job_id),),
        ).fetchall()


def write_sparse_file(path: Path, size: int) -> Path:
    """Archivo de `size` bytes: 32 bytes aleatorios y el resto en cero (disperso)."""
    with path.open("wb") as handle:
        handle.write(os.urandom(32))
        handle.truncate(size)
    return path


# --- POST ---------------------------------------------------------------------------


def test_post_creates_artifact_on_disk_and_returns_201(
    api_client, internal_token, storage_root, member_and_org, create_pg_scientific_job
):
    _, org = member_and_org
    job = create_pg_scientific_job(organization_id=org["id"], job_type="training")
    content = model_bytes()

    response = upload(
        api_client, job["id"], content, filename="../../etc/modelo.joblib"
    )

    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["job_id"] == str(job["id"])
    assert body["checksum"] == hashlib.sha256(content).hexdigest()
    assert body["file_size"] == len(content)
    assert body["filename"] == "modelo.joblib"  # sin rutas del cliente
    assert body["content_type"] == "application/octet-stream"
    assert "storage_path" not in body
    assert_response_matches_openapi(api_client, ARTIFACT_PATH, "post", 201, body)

    [row] = artifact_rows(job["id"])
    assert STORAGE_PATH_PATTERN.fullmatch(row["storage_path"])
    on_disk = storage_root / row["storage_path"]
    assert on_disk.read_bytes() == content
    assert stored_files(storage_root) == [on_disk]


def test_post_same_bytes_reuses_artifact_with_200(
    api_client, internal_token, storage_root, member_and_org, create_pg_scientific_job
):
    _, org = member_and_org
    job = create_pg_scientific_job(organization_id=org["id"])
    content = model_bytes()
    first = upload(api_client, job["id"], content)

    again = upload(api_client, job["id"], content, filename="otro-nombre.bin")

    assert first.status_code == 201
    assert again.status_code == 200
    assert again.json() == first.json()
    assert_response_matches_openapi(
        api_client, ARTIFACT_PATH, "post", 200, again.json()
    )
    assert len(artifact_rows(job["id"])) == 1
    assert len(stored_files(storage_root)) == 1


def test_post_different_checksum_returns_409_and_keeps_original(
    api_client, internal_token, storage_root, member_and_org, create_pg_scientific_job
):
    _, org = member_and_org
    job = create_pg_scientific_job(organization_id=org["id"])
    original = model_bytes("v1")
    assert upload(api_client, job["id"], original).status_code == 201

    response = upload(api_client, job["id"], model_bytes("v2"))

    assert response.status_code == 409
    assert "checksum distinto" in response.json()["message"]
    [row] = artifact_rows(job["id"])
    assert row["checksum"] == hashlib.sha256(original).hexdigest()
    assert len(stored_files(storage_root)) == 1


@pytest.mark.parametrize("job_type", ["modeling", "estimation"])
def test_post_on_non_training_job_returns_409_and_stores_nothing(
    api_client,
    internal_token,
    storage_root,
    member_and_org,
    create_pg_scientific_job,
    job_type,
):
    _, org = member_and_org
    job = create_pg_scientific_job(
        organization_id=org["id"], job_type=job_type, config={"model_name": "x"}
    )

    response = upload(api_client, job["id"], model_bytes())

    assert response.status_code == 409
    assert "training" in response.json()["message"]
    assert artifact_rows(job["id"]) == []
    assert stored_files(storage_root) == []


def test_post_empty_file_returns_400(
    api_client, internal_token, storage_root, member_and_org, create_pg_scientific_job
):
    _, org = member_and_org
    job = create_pg_scientific_job(organization_id=org["id"])

    response = upload(api_client, job["id"], b"")

    assert response.status_code == 400
    assert artifact_rows(job["id"]) == []
    assert stored_files(storage_root) == []


def test_post_over_100_mib_returns_413_and_leaves_nothing(
    api_client,
    internal_token,
    storage_root,
    member_and_org,
    create_pg_scientific_job,
    tmp_path,
):
    _, org = member_and_org
    job = create_pg_scientific_job(organization_id=org["id"])
    big = write_sparse_file(tmp_path / "grande.bin", MAX_BYTES + 1)

    with big.open("rb") as handle:
        response = upload(api_client, job["id"], handle, filename="grande.bin")

    assert response.status_code == 413
    assert artifact_rows(job["id"]) == []
    assert stored_files(storage_root) == []


def test_post_unknown_job_returns_404(api_client, internal_token, storage_root):
    response = upload(api_client, uuid4(), model_bytes())

    assert response.status_code == 404
    assert stored_files(storage_root) == []


@pytest.mark.parametrize("token", [None, "token-interno-incorrecto"])
def test_post_requires_internal_token(
    api_client,
    internal_token,
    storage_root,
    member_and_org,
    create_pg_scientific_job,
    token,
):
    _, org = member_and_org
    job = create_pg_scientific_job(organization_id=org["id"])

    response = upload(api_client, job["id"], model_bytes(), token=token)

    assert response.status_code == 401
    assert artifact_rows(job["id"]) == []


def test_concurrent_identical_uploads_store_one_artifact(
    api_client, internal_token, storage_root, member_and_org, create_pg_scientific_job
):
    _, org = member_and_org
    job = create_pg_scientific_job(organization_id=org["id"])
    content = model_bytes("simultaneo")

    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(
            pool.map(lambda _: upload(api_client, job["id"], content), range(4))
        )

    assert sorted(r.status_code for r in responses) == [200, 200, 200, 201]
    assert len({r.json()["id"] for r in responses}) == 1
    assert len(artifact_rows(job["id"])) == 1
    assert len(stored_files(storage_root)) == 1


# --- GET ----------------------------------------------------------------------------


def test_get_returns_metadata_to_member(
    api_client, internal_token, storage_root, member_and_org, create_pg_scientific_job
):
    user, org = member_and_org
    job = create_pg_scientific_job(organization_id=org["id"], requested_by=user["id"])
    created = upload(api_client, job["id"], model_bytes()).json()

    response = read(api_client, job["id"], user, org["id"])

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == created
    assert_response_matches_openapi(
        api_client, ARTIFACT_PATH, "get", 200, response.json()
    )


def test_get_without_artifact_returns_404(
    api_client, member_and_org, create_pg_scientific_job
):
    user, org = member_and_org
    job = create_pg_scientific_job(organization_id=org["id"])

    response = read(api_client, job["id"], user, org["id"])

    assert response.status_code == 404
    assert "artefacto" in response.json()["message"]


def test_get_unknown_job_or_other_organization_returns_404(
    api_client,
    internal_token,
    storage_root,
    member_and_org,
    create_pg_user,
    create_pg_organization,
    create_pg_scientific_job,
):
    user, org = member_and_org
    owner = create_pg_user(role="investigador")
    other_org = create_pg_organization(members=[(owner, "investigador")])
    foreign_job = create_pg_scientific_job(organization_id=other_org["id"])
    assert upload(api_client, foreign_job["id"], model_bytes()).status_code == 201

    assert read(api_client, uuid4(), user, org["id"]).status_code == 404
    # El trabajo existe, pero en otra organización: no se revela.
    assert read(api_client, foreign_job["id"], user, org["id"]).status_code == 404


def test_get_non_training_job_returns_409(
    api_client, member_and_org, create_pg_scientific_job
):
    user, org = member_and_org
    job = create_pg_scientific_job(
        organization_id=org["id"], job_type="modeling", config={"model_name": "x"}
    )

    response = read(api_client, job["id"], user, org["id"])

    assert response.status_code == 409


def test_get_without_membership_returns_403(
    api_client, create_pg_user, member_and_org, create_pg_scientific_job
):
    _, org = member_and_org
    outsider = create_pg_user(role="investigador")
    job = create_pg_scientific_job(organization_id=org["id"])

    response = read(api_client, job["id"], outsider, org["id"])

    assert response.status_code == 403


def test_get_requires_bearer(api_client, member_and_org, create_pg_scientific_job):
    _, org = member_and_org
    job = create_pg_scientific_job(organization_id=org["id"])

    response = api_client.get(
        artifact_url(job["id"]), headers={"X-Organization-ID": str(org["id"])}
    )

    assert response.status_code == 401
