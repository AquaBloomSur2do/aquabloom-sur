"""Pruebas reales contra PostgreSQL para CSV de entrenamiento de datasets (AQU-491)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from pydantic import SecretStr

from apps.api.app.core import config, database, file_storage

pytest_plugins = ("apps.api.tests.pg_fixtures",)

VALID_CSV = (
    b"acquisition_date,ndci,chlorophyll_a\r\n2026-10-01T12:00:00+00:00,0.42,12.5\r\n"
)
INTERNAL_TOKEN = "internal-token-sintetico-aqu-491"


@pytest.fixture
def training_storage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))
    monkeypatch.setattr(config.settings, "storage_root", str(tmp_path))
    return tmp_path


@pytest.fixture
def internal_token(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setattr(
        config.settings, "internal_service_token", SecretStr(INTERNAL_TOKEN)
    )
    return INTERNAL_TOKEN


@pytest.fixture
def training_cleanup(pg_pool: None) -> Iterator[dict[str, list[str]]]:
    tracked: dict[str, list[str]] = {
        "job_ids": [],
        "manifest_ids": [],
        "version_ids": [],
        "dataset_ids": [],
    }
    yield tracked
    steps = (
        ("scientific.jobs", tracked["job_ids"]),
        ("dataset.training_manifests", tracked["manifest_ids"]),
        ("dataset.versions", tracked["version_ids"]),
        ("dataset.datasets", tracked["dataset_ids"]),
    )
    with database.get_db_connection() as conn:
        for table, ids in steps:
            if ids:
                conn.execute(f"DELETE FROM {table} WHERE id = ANY(%s::uuid[])", (ids,))


def _create_dataset_version(
    training_cleanup: dict[str, list[str]],
    *,
    organization_id: UUID | str,
    state: str = "PUBLISHED",
    csv_bytes: bytes | None = VALID_CSV,
    checksum_override: str | None = None,
    variables: list[str] | None = None,
    storage_path_override: str | None = None,
) -> dict[str, str]:
    with database.get_db_connection() as conn:
        ds = conn.execute(
            "INSERT INTO dataset.datasets (name, organization_id) VALUES (%s, %s) RETURNING id",
            (f"Dataset Training {uuid4().hex[:8]}", str(organization_id)),
        ).fetchone()
        ver = conn.execute(
            """
            INSERT INTO dataset.versions (dataset_id, version_number, status, state)
            VALUES (%s, 1, %s, %s)
            RETURNING id
            """,
            (ds["id"], state, state),
        ).fetchone()
    training_cleanup["dataset_ids"].append(str(ds["id"]))
    training_cleanup["version_ids"].append(str(ver["id"]))

    result = {"dataset_id": str(ds["id"]), "version_id": str(ver["id"])}
    if csv_bytes is not None or storage_path_override is not None:
        if storage_path_override is not None:
            path = storage_path_override
            checksum = checksum_override or hashlib.sha256(VALID_CSV).hexdigest()
        else:
            stored = file_storage.save_bytes(csv_bytes, prefix="training")
            path = stored.storage_path
            checksum = checksum_override or stored.sha256
        vars_list = variables or ["acquisition_date", "ndci", "chlorophyll_a"]
        with database.get_db_connection() as conn:
            man = conn.execute(
                """
                INSERT INTO dataset.training_manifests
                    (version_id, storage_path, checksum, variables)
                VALUES (%s, %s, %s, %s)
                RETURNING id
                """,
                (ver["id"], path, checksum, vars_list),
            ).fetchone()
        training_cleanup["manifest_ids"].append(str(man["id"]))
        result.update(manifest_id=str(man["id"]), storage_path=path, checksum=checksum)
    return result


def test_training_file_metadata_200_forma_exacta_y_roles(
    api_client,
    create_pg_user,
    create_pg_organization,
    training_storage,
    training_cleanup,
):
    auditor = create_pg_user(role="auditor")
    global_admin = create_pg_user(role="administrador")
    org = create_pg_organization(members=[(auditor, "auditor")])
    data = _create_dataset_version(training_cleanup, organization_id=org["id"])

    res = api_client.get(
        f"/api/v1/datasets/versions/{data['version_id']}/training-file",
        headers=auditor["headers"],
    )
    assert res.status_code == 200
    assert res.json() == {
        "version_id": data["version_id"],
        "manifest_id": data["manifest_id"],
        "variables": ["acquisition_date", "ndci", "chlorophyll_a"],
        "checksum": data["checksum"],
        "download_url": f"/api/v1/datasets/versions/{data['version_id']}/training-file/download",
        "manifest_version": "1.0.0",
        "sources": [],
        "is_experimental": False,
        "is_synthetic": False,
    }

    # Administrador global sin membresía en la organización -> 403
    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{data['version_id']}/training-file",
            headers=global_admin["headers"],
        ).status_code
        == 403
    )
    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{data['version_id']}/training-file/download",
            headers=global_admin["headers"],
        ).status_code
        == 403
    )


def test_training_file_401_sin_token_y_token_adulterado(api_client):
    vid = str(uuid4())
    r_missing = api_client.get(f"/api/v1/datasets/versions/{vid}/training-file")
    assert r_missing.status_code == 401
    assert r_missing.json()["error"] == "HTTP Error"

    r_bad = api_client.get(
        f"/api/v1/datasets/versions/{vid}/training-file",
        headers={"Authorization": "Bearer token.invalido.adulterado"},
    )
    assert r_bad.status_code == 401
    assert r_bad.json()["error"] == "Unauthorized"


def test_training_file_403_permisos_y_version_draft(
    api_client,
    create_pg_user,
    create_pg_organization,
    training_storage,
    training_cleanup,
):
    outsider = create_pg_user(role="investigador")
    inactive_member = create_pg_user(role="investigador")
    member = create_pg_user(role="investigador")
    org = create_pg_organization(
        members=[(member, "investigador"), (inactive_member, "investigador")]
    )
    with database.get_db_connection() as conn:
        conn.execute(
            "UPDATE public.memberships SET status = 'inactive' WHERE user_id = %s AND organization_id = %s",
            (inactive_member["id"], org["id"]),
        )
    published = _create_dataset_version(training_cleanup, organization_id=org["id"])
    draft = _create_dataset_version(
        training_cleanup, organization_id=org["id"], state="DRAFT"
    )

    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{published['version_id']}/training-file",
            headers=outsider["headers"],
        ).status_code
        == 403
    )
    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{published['version_id']}/training-file",
            headers=inactive_member["headers"],
        ).status_code
        == 403
    )
    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{draft['version_id']}/training-file",
            headers=member["headers"],
        ).status_code
        == 403
    )

    inactive_org = create_pg_organization(
        status="inactive", members=[(member, "investigador")]
    )
    pub_inactive_org = _create_dataset_version(
        training_cleanup, organization_id=inactive_org["id"]
    )
    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{pub_inactive_org['version_id']}/training-file",
            headers=member["headers"],
        ).status_code
        == 403
    )


def test_training_file_404_inexistente_no_uuid_y_sin_manifiesto(
    api_client, create_pg_user, create_pg_organization, training_cleanup
):
    user = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(user, "investigador")])
    no_manifest = _create_dataset_version(
        training_cleanup, organization_id=org["id"], csv_bytes=None
    )

    for vid in ("no-es-uuid", str(uuid4()), no_manifest["version_id"]):
        res = api_client.get(
            f"/api/v1/datasets/versions/{vid}/training-file", headers=user["headers"]
        )
        assert res.status_code == 404
        assert res.json()["error"] == "Not Found"


def test_download_200_502_y_500(
    api_client,
    create_pg_user,
    create_pg_organization,
    training_storage,
    training_cleanup,
):
    user = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(user, "investigador")])
    ok = _create_dataset_version(training_cleanup, organization_id=org["id"])

    res = api_client.get(
        f"/api/v1/datasets/versions/{ok['version_id']}/training-file/download",
        headers=user["headers"],
    )
    assert res.status_code == 200
    assert res.content == VALID_CSV
    assert res.headers["content-type"] == "text/csv; charset=utf-8"
    assert (
        res.headers["content-disposition"]
        == f'attachment; filename="training_{ok["version_id"]}.csv"'
    )
    assert res.headers["x-content-sha256"] == ok["checksum"]

    bad_sum = _create_dataset_version(
        training_cleanup, organization_id=org["id"], checksum_override="0" * 64
    )
    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{bad_sum['version_id']}/training-file/download",
            headers=user["headers"],
        ).status_code
        == 502
    )

    # Tamaño alterado en disco (archivo truncado a 0 bytes) -> 502
    altered = _create_dataset_version(training_cleanup, organization_id=org["id"])
    file_storage.resolve_storage_path(altered["storage_path"]).write_bytes(b"")
    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{altered['version_id']}/training-file/download",
            headers=user["headers"],
        ).status_code
        == 502
    )

    # Archivo ausente en disco -> 500
    missing = _create_dataset_version(
        training_cleanup,
        organization_id=org["id"],
        storage_path_override=f"training/2026/12/{uuid4()}",
    )
    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{missing['version_id']}/training-file/download",
            headers=user["headers"],
        ).status_code
        == 500
    )


def _insert_job(
    training_cleanup: dict[str, list[str]],
    *,
    job_type: str,
    status_val: str,
    version_id: str,
    organization_id: UUID | str,
) -> str:
    with database.get_db_connection() as conn:
        row = conn.execute(
            """
            INSERT INTO scientific.jobs
                (job_type, status, dataset_version_id, organization_id)
            VALUES (%s, %s, %s, %s)
            RETURNING id
            """,
            (job_type, status_val, version_id, str(organization_id)),
        ).fetchone()
    training_cleanup["job_ids"].append(str(row["id"]))
    return str(row["id"])


def test_training_jobs_file_200_401_404_y_502_encabezado(
    api_client,
    create_pg_organization,
    training_storage,
    training_cleanup,
    internal_token,
):
    org_a = create_pg_organization()
    org_b = create_pg_organization()
    pub = _create_dataset_version(training_cleanup, organization_id=org_a["id"])
    draft = _create_dataset_version(
        training_cleanup, organization_id=org_a["id"], state="DRAFT"
    )
    bad_hdr = _create_dataset_version(
        training_cleanup,
        organization_id=org_a["id"],
        csv_bytes=b"otra_col,ndci,chlorophyll_a\r\n1,2,3\r\n",
    )

    job_ok = _insert_job(
        training_cleanup,
        job_type="training",
        status_val="running",
        version_id=pub["version_id"],
        organization_id=org_a["id"],
    )
    headers = {"X-Internal-Token": internal_token}

    # Sin token y token inválido -> 401
    assert (
        api_client.get(f"/api/v1/datasets/training-jobs/{job_ok}/file").status_code
        == 401
    )
    assert (
        api_client.get(
            f"/api/v1/datasets/training-jobs/{job_ok}/file",
            headers={"X-Internal-Token": "invalido"},
        ).status_code
        == 401
    )

    # Caso correcto -> 200 + 3 cabeceras
    res = api_client.get(
        f"/api/v1/datasets/training-jobs/{job_ok}/file", headers=headers
    )
    assert res.status_code == 200
    assert res.content == VALID_CSV
    assert res.headers["content-type"] == "text/csv; charset=utf-8"
    assert (
        res.headers["content-disposition"]
        == f'attachment; filename="training_{pub["version_id"]}.csv"'
    )
    assert res.headers["x-content-sha256"] == pub["checksum"]

    # 404: otro tipo, status queued/completed, otra org, versión no publicada
    invalid_jobs = [
        _insert_job(
            training_cleanup,
            job_type="estimation",
            status_val="running",
            version_id=pub["version_id"],
            organization_id=org_a["id"],
        ),
        _insert_job(
            training_cleanup,
            job_type="training",
            status_val="queued",
            version_id=pub["version_id"],
            organization_id=org_a["id"],
        ),
        _insert_job(
            training_cleanup,
            job_type="training",
            status_val="completed",
            version_id=pub["version_id"],
            organization_id=org_a["id"],
        ),
        _insert_job(
            training_cleanup,
            job_type="training",
            status_val="running",
            version_id=pub["version_id"],
            organization_id=org_b["id"],
        ),
        _insert_job(
            training_cleanup,
            job_type="training",
            status_val="running",
            version_id=draft["version_id"],
            organization_id=org_a["id"],
        ),
    ]
    for jid in invalid_jobs:
        assert (
            api_client.get(
                f"/api/v1/datasets/training-jobs/{jid}/file", headers=headers
            ).status_code
            == 404
        )

    # 502: encabezado distinto al esperado por el worker
    job_bad_hdr = _insert_job(
        training_cleanup,
        job_type="training",
        status_val="running",
        version_id=bad_hdr["version_id"],
        organization_id=org_a["id"],
    )
    assert (
        api_client.get(
            f"/api/v1/datasets/training-jobs/{job_bad_hdr}/file", headers=headers
        ).status_code
        == 502
    )


def test_rutas_internas_migradas_200_y_404(
    api_client,
    create_pg_user,
    create_pg_organization,
    training_storage,
    training_cleanup,
    internal_token,
):
    user = create_pg_user(role="investigador")
    org = create_pg_organization(members=[(user, "investigador")])
    other_org = create_pg_organization()
    pub = _create_dataset_version(training_cleanup, organization_id=org["id"])
    headers = {"X-Internal-Token": internal_token}

    # 1. GET /internal/v1/datasets/versions/{version_id}
    r1 = api_client.get(
        f"/internal/v1/datasets/versions/{pub['version_id']}",
        params={"organization_id": str(org["id"])},
        headers=headers,
    )
    assert r1.status_code == 200
    assert r1.json()["state"] == "PUBLISHED"
    assert (
        api_client.get(
            f"/internal/v1/datasets/versions/{pub['version_id']}",
            params={"organization_id": str(other_org["id"])},
            headers=headers,
        ).status_code
        == 404
    )

    # 2. GET /internal/v1/datasets/versions/{version_id}/provenance
    r2 = api_client.get(
        f"/internal/v1/datasets/versions/{pub['version_id']}/provenance",
        params={"organization_id": str(org["id"])},
        headers=headers,
    )
    assert r2.status_code == 200
    assert r2.json()["version_id"] == pub["version_id"]
    assert (
        api_client.get(
            f"/internal/v1/datasets/versions/{pub['version_id']}/provenance",
            params={"organization_id": str(other_org["id"])},
            headers=headers,
        ).status_code
        == 404
    )

    # 3. GET /internal/v1/datasets/versions/{version_id}/training-file/download
    r3 = api_client.get(
        f"/internal/v1/datasets/versions/{pub['version_id']}/training-file/download",
        params={"organization_id": str(org["id"]), "user_id": str(user["id"])},
        headers=headers,
    )
    assert r3.status_code == 200
    assert r3.content == VALID_CSV
    assert r3.headers["x-training-checksum"] == pub["checksum"]
    assert (
        api_client.get(
            f"/internal/v1/datasets/versions/{pub['version_id']}/training-file/download",
            params={
                "organization_id": str(other_org["id"]),
                "user_id": str(user["id"]),
            },
            headers=headers,
        ).status_code
        == 404
    )


def test_download_401_y_403_permisos_y_version_draft(
    api_client,
    create_pg_user,
    create_pg_organization,
    training_storage,
    training_cleanup,
):
    outsider = create_pg_user(role="investigador")
    member_no_reader = create_pg_user(role="investigador")
    reader = create_pg_user(role="investigador")
    org = create_pg_organization(
        members=[(reader, "investigador"), (member_no_reader, "member")]
    )
    pub = _create_dataset_version(training_cleanup, organization_id=org["id"])
    draft = _create_dataset_version(
        training_cleanup, organization_id=org["id"], state="DRAFT"
    )

    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{pub['version_id']}/training-file/download"
        ).status_code
        == 401
    )
    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{pub['version_id']}/training-file/download",
            headers=outsider["headers"],
        ).status_code
        == 403
    )
    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{pub['version_id']}/training-file/download",
            headers=member_no_reader["headers"],
        ).status_code
        == 403
    )
    assert (
        api_client.get(
            f"/api/v1/datasets/versions/{draft['version_id']}/training-file/download",
            headers=reader["headers"],
        ).status_code
        == 403
    )


def test_ruta_interna_download_403_inactivo_y_sin_membresia(
    api_client,
    create_pg_user,
    create_pg_organization,
    training_storage,
    training_cleanup,
    internal_token,
):
    outsider = create_pg_user(role="investigador")
    global_admin = create_pg_user(role="administrador")
    inactive_user = create_pg_user(role="investigador", status="inactive")
    org = create_pg_organization(members=[(inactive_user, "investigador")])
    pub = _create_dataset_version(training_cleanup, organization_id=org["id"])
    headers = {"X-Internal-Token": internal_token}

    for user in (outsider, global_admin, inactive_user):
        assert (
            api_client.get(
                f"/internal/v1/datasets/versions/{pub['version_id']}/training-file/download",
                params={"organization_id": str(org["id"]), "user_id": str(user["id"])},
                headers=headers,
            ).status_code
            == 403
        )
