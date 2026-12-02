"""Muestras in situ (`GET` y `POST /api/v1/samples`) contra PostgreSQL REAL.

Cubre el contrato que usa la APK de 4to: alta con fotos subidas por
`POST /api/v1/imports`, idempotencia con `X-Idempotency-Key` (incluidos reintentos sin
`collected_at` y altas simultáneas), ámbito por organización del lago de la estación,
listado filtrado ANTES de paginar, 401/403/404/409/422/503 y el flujo completo
foto → muestra → observación.

Sin FakeSupabase, sin mocks de BD y sin `dependency_overrides`. `STORAGE_ROOT` apunta
a una carpeta temporal de cada prueba (configuración, no BD). Todos los datos son
sintéticos y se borran por id; al final se comprueba que no quede ninguna fila.
"""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from apps.api.app.core import database
from apps.api.app.core.config import settings
from apps.api.app.core.database import Jsonb
from apps.api.tests.test_openapi_contracts import assert_response_matches_openapi

pytest_plugins = ("apps.api.tests.pg_fixtures",)

SAMPLES_PATH = "/api/v1/samples"
UNREACHABLE_DSN = "postgresql://nadie:nada@127.0.0.1:1/inexistente?connect_timeout=1"
SAMPLE_KEYS = {
    "id",
    "station_id",
    "sample_datetime_utc",
    "chlorophyll_a_ug_l",
    "is_quarantined",
    "quarantine_reason",
    "photo_import_ids",
    "metadata",
}
INTERNAL_METADATA_KEYS = {"created_by", "idempotency_key", "idempotency_fingerprint"}


# --- Fixtures -----------------------------------------------------------------------


@pytest.fixture
def storage_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """`STORAGE_ROOT` de la prueba: carpeta temporal propia (configuración, no BD)."""
    root = tmp_path / "storage"
    root.mkdir()
    monkeypatch.setattr(settings, "storage_root", str(root))
    return root


class ExtraCleanup:
    """Importaciones, escenas y observaciones creadas por la prueba."""

    def __init__(self) -> None:
        self.import_ids: list[str] = []
        self.scene_ids: list[str] = []
        self.observation_ids: list[str] = []

    def purge(self) -> None:
        with database.get_db_connection() as connection:
            for table, ids in (
                ("satellite.spectral_observations", self.observation_ids),
                ("satellite.scenes", self.scene_ids),
                ("public.imports", self.import_ids),
            ):
                if ids:
                    connection.execute(
                        f"DELETE FROM {table} WHERE id = ANY(%s::uuid[])", (ids,)
                    )


@pytest.fixture
def extra_cleanup(pg_pool: None) -> Iterator[ExtraCleanup]:
    tracker = ExtraCleanup()
    yield tracker
    tracker.purge()


@pytest.fixture(autouse=True)
def no_residual_rows(pg_pool: None) -> Iterator[dict[str, Any]]:
    """Se cierra AL FINAL (después de las limpiezas): 0 filas sintéticas residuales."""
    trackers: dict[str, Any] = {}
    yield trackers
    core, extra = trackers.get("core"), trackers.get("extra")
    checks: list[tuple[str, list[str]]] = []
    if core is not None:
        checks += [
            ("public.samples", core.sample_ids),
            ("public.stations", core.station_ids),
            ("public.lakes", core.lake_ids),
        ]
    if extra is not None:
        checks += [
            ("public.imports", extra.import_ids),
            ("satellite.scenes", extra.scene_ids),
            ("satellite.spectral_observations", extra.observation_ids),
        ]
    for table, ids in checks:
        if ids:
            row = database.fetch_one(
                f"SELECT count(*) AS total FROM {table} WHERE id = ANY(%s::uuid[])",
                (ids,),
            )
            assert row["total"] == 0, f"Quedaron filas en {table}"
    if core is not None and core.sample_ids:
        row = database.fetch_one(
            """
            SELECT count(*) AS total FROM public.audit_events
            WHERE resource_type = 'sample' AND resource_id = ANY(%s::uuid[])
            """,
            (core.sample_ids,),
        )
        assert row["total"] == 0, "Quedaron eventos de auditoría de muestras"


@pytest.fixture
def scope(
    no_residual_rows,
    pg_cleanup,
    extra_cleanup,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_station,
) -> dict[str, Any]:
    """Investigador miembro de una organización con un lago y una estación activos."""
    no_residual_rows["core"] = pg_cleanup
    no_residual_rows["extra"] = extra_cleanup
    member = create_pg_user(role="investigador")
    organization = create_pg_organization(members=[(member, "member")])
    lake = create_pg_lake(organization_id=organization["id"])
    station = create_pg_station(lake["id"])
    return {
        "member": member,
        "organization": organization,
        "lake": lake,
        "station": station,
        "cleanup": pg_cleanup,
        "extra": extra_cleanup,
    }


# --- Helpers ------------------------------------------------------------------------


def _assert_error(response, status_code: int) -> dict[str, Any]:
    assert response.status_code == status_code, response.text
    body = response.json()
    assert response.headers["x-correlation-id"] == body["correlation_id"]
    assert "postgresql://" not in response.text
    assert "Traceback" not in response.text
    return body


def _body(station: Any, /, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"station_id": str(station), "chlorophyll_a_ug_l": 12.5}
    body.update(overrides)
    return body


def _post(
    client: TestClient,
    headers: dict[str, str],
    body: dict[str, Any] | str,
    *,
    key: str | None = None,
):
    request_headers = dict(headers)
    if key is not None:
        request_headers["X-Idempotency-Key"] = key
    if isinstance(body, str):
        request_headers["Content-Type"] = "application/json"
        return client.post(SAMPLES_PATH, headers=request_headers, content=body)
    return client.post(SAMPLES_PATH, headers=request_headers, json=body)


def _track(scope: dict[str, Any], response) -> dict[str, Any]:
    body = response.json()
    created = response.status_code in (200, 201) and "id" in body
    if created and body["id"] not in scope["cleanup"].sample_ids:
        scope["cleanup"].sample_ids.append(body["id"])
    return body


def _create(client, scope, headers=None, **overrides) -> dict[str, Any]:
    response = _post(
        client,
        headers or scope["member"]["headers"],
        _body(scope["station"]["id"], **overrides),
    )
    assert response.status_code == 201, response.text
    return _track(scope, response)


def _upload(
    client: TestClient,
    scope: dict[str, Any],
    *,
    content: bytes,
    filename: str,
    content_type: str,
) -> str:
    response = client.post(
        "/api/v1/imports",
        headers=scope["member"]["headers"],
        files={"file": (filename, content, content_type)},
    )
    assert response.status_code in (200, 201), response.text
    import_id = response.json()["id"]
    scope["extra"].import_ids.append(import_id)
    return import_id


def _jpeg() -> bytes:
    # Bytes SINTÉTICOS con cabecera JPEG (la API no inspecciona el contenido).
    return b"\xff\xd8\xff\xe0" + uuid4().bytes * 8 + b"\xff\xd9"


def _png() -> bytes:
    return b"\x89PNG\r\n\x1a\n" + uuid4().bytes * 8


def _sample_row(sample_id: str) -> dict[str, Any] | None:
    return database.fetch_one(
        "SELECT id, station_id, collected_at, value, metadata FROM public.samples WHERE id = %s",
        (sample_id,),
    )


def _insert_sample(scope, station_id, *, value=1.0, collected_at=None, metadata=None):
    row = database.fetch_one(
        """
        INSERT INTO public.samples (station_id, collected_at, value, metadata)
        VALUES (%s, COALESCE(%s, now()), %s, %s)
        RETURNING id
        """,
        (station_id, collected_at, value, Jsonb(metadata or {})),
    )
    scope["cleanup"].sample_ids.append(str(row["id"]))
    return str(row["id"])


# --- POST: alta correcta --------------------------------------------------------------


def test_create_sample_without_photos_persists_row_and_audit(api_client, scope) -> None:
    response = _post(
        api_client,
        {**scope["member"]["headers"], "X-Correlation-ID": "pytest-samples-create"},
        _body(
            scope["station"]["id"], metadata={"profundidad_m": 1.5, "notas": "orilla"}
        ),
    )
    assert response.status_code == 201, response.text
    assert response.headers["x-correlation-id"] == "pytest-samples-create"
    body = _track(scope, response)
    assert set(body) == SAMPLE_KEYS
    assert body["station_id"] == str(scope["station"]["id"])
    assert body["chlorophyll_a_ug_l"] == 12.5
    assert body["is_quarantined"] is False
    assert body["quarantine_reason"] is None
    assert body["photo_import_ids"] == []
    assert body["metadata"] == {"profundidad_m": 1.5, "notas": "orilla"}
    assert_response_matches_openapi(api_client, SAMPLES_PATH, "post", 201, body)

    row = _sample_row(body["id"])
    assert row["value"] == 12.5
    assert row["metadata"]["created_by"] == str(scope["member"]["id"])
    assert row["metadata"]["photo_import_ids"] == []
    assert "idempotency_key" not in row["metadata"]
    # Sin collected_at: hora del servidor.
    assert abs(row["collected_at"] - datetime.now(UTC)) < timedelta(minutes=1)

    audit = database.fetch_all(
        """
        SELECT actor, action, resource_type, organization_id, metadata
        FROM public.audit_events
        WHERE resource_type = 'sample' AND resource_id = %s
        """,
        (body["id"],),
    )
    assert len(audit) == 1
    assert str(audit[0]["actor"]) == str(scope["member"]["id"])
    assert audit[0]["action"] == "CREATE"
    assert str(audit[0]["organization_id"]) == str(scope["organization"]["id"])
    assert audit[0]["metadata"] == {
        "station_id": str(scope["station"]["id"]),
        "lake_id": str(scope["lake"]["id"]),
        "photo_count": 0,
    }
    assert "notas" not in json.dumps(audit[0]["metadata"])


def test_create_sample_with_jpeg_and_png_photos(
    api_client, scope, storage_root
) -> None:
    jpeg_id = _upload(
        api_client,
        scope,
        content=_jpeg(),
        filename="toma.jpg",
        content_type="image/jpeg",
    )
    png_id = _upload(
        api_client, scope, content=_png(), filename="toma.png", content_type="image/png"
    )
    body = _create(api_client, scope, photo_import_ids=[jpeg_id, png_id])
    assert body["photo_import_ids"] == [jpeg_id, png_id]
    assert set(body["metadata"]) & INTERNAL_METADATA_KEYS == set()
    assert "photo_import_ids" not in body["metadata"]
    row = _sample_row(body["id"])
    assert row["metadata"]["photo_import_ids"] == [jpeg_id, png_id]
    audit = database.fetch_one(
        "SELECT metadata FROM public.audit_events WHERE resource_type = 'sample' AND resource_id = %s",
        (body["id"],),
    )
    assert audit["metadata"]["photo_count"] == 2


def test_collected_at_with_offset_is_returned_in_utc(api_client, scope) -> None:
    body = _create(api_client, scope, collected_at="2026-11-30T09:15:00-03:00")
    assert datetime.fromisoformat(body["sample_datetime_utc"]) == datetime(
        2026, 11, 30, 12, 15, tzinfo=UTC
    )
    assert body["sample_datetime_utc"].endswith("Z") or body[
        "sample_datetime_utc"
    ].endswith("+00:00")


def test_collected_at_slightly_in_the_future_is_accepted(api_client, scope) -> None:
    near_future = (datetime.now(UTC) + timedelta(minutes=2)).isoformat()
    _create(api_client, scope, collected_at=near_future)


def test_zero_concentration_is_valid(api_client, scope) -> None:
    body = _create(api_client, scope, chlorophyll_a_ug_l=0)
    assert body["chlorophyll_a_ug_l"] == 0


def test_global_admin_can_create_in_lake_without_organization(
    api_client, scope, create_pg_user, create_pg_lake, create_pg_station
) -> None:
    admin = create_pg_user(role="administrador")
    lake = create_pg_lake(organization_id=None)
    station = create_pg_station(lake["id"])
    response = _post(api_client, admin["headers"], _body(station["id"]))
    assert response.status_code == 201, response.text
    body = _track(scope, response)
    audit = database.fetch_one(
        "SELECT organization_id FROM public.audit_events WHERE resource_type = 'sample' AND resource_id = %s",
        (body["id"],),
    )
    assert audit["organization_id"] is None


@pytest.mark.parametrize("role", ["administrador", "supervisor", "investigador"])
def test_writer_roles_with_membership_can_create(
    api_client, scope, create_pg_user, role: str
) -> None:
    user = create_pg_user(role=role)
    database.execute(
        "INSERT INTO public.memberships (user_id, organization_id, role) VALUES (%s, %s, 'member')",
        (user["id"], scope["organization"]["id"]),
    )
    _create(api_client, scope, headers=user["headers"])


# --- POST: validación (422) -----------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        {"collected_at": "2026-11-30T09:15:00"},  # sin zona horaria
        {"chlorophyll_a_ug_l": -0.1},
        {"chlorophyll_a_ug_l": "alto"},
        {"chlorophyll_a_ug_l": None},
        {"station_id": "no-es-uuid"},
        {"photo_import_ids": ["no-es-uuid"]},
        {"photo_import_ids": [str(uuid4()) for _ in range(11)]},
        {"metadata": ["no", "es", "objeto"]},
        {"campo_extra": "no permitido"},
    ],
)
def test_invalid_body_returns_validation_error(api_client, scope, overrides) -> None:
    response = _post(
        api_client,
        scope["member"]["headers"],
        _body(scope["station"]["id"], **overrides),
    )
    body = _assert_error(response, 422)
    assert body["error"] == "Validation Error"


def test_missing_required_fields_return_422(api_client, scope) -> None:
    for body in (
        {"chlorophyll_a_ug_l": 1.0},
        {"station_id": str(scope["station"]["id"])},
    ):
        response = _post(api_client, scope["member"]["headers"], body)
        assert _assert_error(response, 422)["error"] == "Validation Error"


@pytest.mark.parametrize("token", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_concentration_returns_422(api_client, scope, token: str) -> None:
    raw = f'{{"station_id": "{scope["station"]["id"]}", "chlorophyll_a_ug_l": {token}}}'
    response = _post(api_client, scope["member"]["headers"], raw)
    assert _assert_error(response, 422)["error"] == "Validation Error"


@pytest.mark.parametrize(
    ("metadata", "non_finite"),
    [
        ('{"profundidad_m": NaN}', "NaN"),
        ('{"temperatura": Infinity}', "Infinity"),
        ('{"x": -Infinity}', "Infinity"),
        ('{"lecturas": [1.0, NaN]}', "NaN"),
        ('{"sensor": {"valor": Infinity}}', "Infinity"),
    ],
)
def test_non_finite_metadata_returns_422_without_persisting(
    api_client, scope, metadata: str, non_finite: str
) -> None:
    raw = (
        f'{{"station_id": "{scope["station"]["id"]}", '
        f'"chlorophyll_a_ug_l": 12.5, "metadata": {metadata}}}'
    )
    response = _post(api_client, scope["member"]["headers"], raw)
    body = _assert_error(response, 422)
    assert body["error"] == "Validation Error"
    assert non_finite in json.dumps(body, ensure_ascii=False)

    sample_count = database.fetch_one(
        "SELECT count(*) AS total FROM public.samples WHERE station_id = %s",
        (scope["station"]["id"],),
    )
    assert sample_count["total"] == 0
    audit_count = database.fetch_one(
        """
        SELECT count(*) AS total FROM public.audit_events
        WHERE resource_type = 'sample'
          AND metadata ->> 'station_id' = %s
        """,
        (str(scope["station"]["id"]),),
    )
    assert audit_count["total"] == 0


def test_collected_at_more_than_five_minutes_ahead_returns_422(
    api_client, scope
) -> None:
    future = (datetime.now(UTC) + timedelta(minutes=10)).isoformat()
    response = _post(
        api_client,
        scope["member"]["headers"],
        _body(scope["station"]["id"], collected_at=future),
    )
    body = _assert_error(response, 422)
    assert "futuro" in json.dumps(body, ensure_ascii=False)


def test_repeated_photo_ids_return_422(api_client, scope) -> None:
    photo = str(uuid4())
    response = _post(
        api_client,
        scope["member"]["headers"],
        _body(scope["station"]["id"], photo_import_ids=[photo, photo]),
    )
    assert _assert_error(response, 422)["error"] == "Validation Error"


@pytest.mark.parametrize(
    "key",
    [
        "created_by",
        "photo_import_ids",
        "idempotency_key",
        "idempotency_fingerprint",
        "is_quarantined",
        "quarantine_reason",
    ],
)
def test_reserved_metadata_keys_return_422(api_client, scope, key: str) -> None:
    response = _post(
        api_client,
        scope["member"]["headers"],
        _body(scope["station"]["id"], metadata={key: "x"}),
    )
    assert _assert_error(response, 422)["error"] == "Validation Error"


def test_metadata_over_16_kib_returns_422(api_client, scope) -> None:
    response = _post(
        api_client,
        scope["member"]["headers"],
        _body(scope["station"]["id"], metadata={"notas": "x" * (16 * 1024)}),
    )
    assert _assert_error(response, 422)["error"] == "Validation Error"


def test_metadata_at_limit_is_accepted(api_client, scope) -> None:
    # {"n":"..."} = 8 bytes de estructura + el texto.
    _create(api_client, scope, metadata={"n": "x" * (16 * 1024 - 8)})


def test_nonexistent_photo_returns_422_and_creates_nothing(api_client, scope) -> None:
    response = _post(
        api_client,
        scope["member"]["headers"],
        _body(scope["station"]["id"], photo_import_ids=[str(uuid4())]),
    )
    _assert_error(response, 422)
    count = database.fetch_one(
        "SELECT count(*) AS total FROM public.samples WHERE station_id = %s",
        (scope["station"]["id"],),
    )
    assert count["total"] == 0


def test_photo_that_is_a_csv_returns_422(api_client, scope, storage_root) -> None:
    csv_id = _upload(
        api_client,
        scope,
        content=f"fecha,valor\n2026-11-11,{uuid4()}\n".encode(),
        filename="datos.csv",
        content_type="text/csv",
    )
    response = _post(
        api_client,
        scope["member"]["headers"],
        _body(scope["station"]["id"], photo_import_ids=[csv_id]),
    )
    _assert_error(response, 422)


def test_inactive_station_returns_422(api_client, scope) -> None:
    database.execute(
        "UPDATE public.stations SET status = 'inactive' WHERE id = %s",
        (scope["station"]["id"],),
    )
    response = _post(
        api_client, scope["member"]["headers"], _body(scope["station"]["id"])
    )
    _assert_error(response, 422)


def test_inactive_lake_returns_422(api_client, scope) -> None:
    database.execute(
        "UPDATE public.lakes SET status = 'inactive' WHERE id = %s",
        (scope["lake"]["id"],),
    )
    response = _post(
        api_client, scope["member"]["headers"], _body(scope["station"]["id"])
    )
    _assert_error(response, 422)


# --- POST: autenticación, permisos y existencia -------------------------------------


def test_create_without_token_returns_401(api_client, scope) -> None:
    body = _body(scope["station"]["id"])
    missing = api_client.post(SAMPLES_PATH, json=body)
    tampered = api_client.post(
        SAMPLES_PATH, json=body, headers={"Authorization": "Bearer token-alterado"}
    )
    _assert_error(missing, 401)
    assert _assert_error(tampered, 401)["error"] == "Unauthorized"


def test_auditor_cannot_create_samples(api_client, scope, create_pg_user) -> None:
    auditor = create_pg_user(role="auditor")
    database.execute(
        "INSERT INTO public.memberships (user_id, organization_id, role) VALUES (%s, %s, 'member')",
        (auditor["id"], scope["organization"]["id"]),
    )
    response = _post(api_client, auditor["headers"], _body(scope["station"]["id"]))
    _assert_error(response, 403)


def test_forged_role_in_token_is_ignored(api_client, scope, create_pg_user) -> None:
    from apps.api.app.core.auth import create_access_token

    auditor = create_pg_user(role="auditor")
    database.execute(
        "INSERT INTO public.memberships (user_id, organization_id, role) VALUES (%s, %s, 'member')",
        (auditor["id"], scope["organization"]["id"]),
    )
    forged = create_access_token(auditor["id"], auditor["email"], "administrador")
    response = _post(
        api_client, {"Authorization": f"Bearer {forged}"}, _body(scope["station"]["id"])
    )
    _assert_error(response, 403)


def test_user_without_membership_gets_403(api_client, scope, create_pg_user) -> None:
    outsider = create_pg_user(role="investigador")
    response = _post(api_client, outsider["headers"], _body(scope["station"]["id"]))
    _assert_error(response, 403)


def test_global_admin_without_membership_gets_403_in_organization_lake(
    api_client, scope, create_pg_user
) -> None:
    admin = create_pg_user(role="administrador")
    response = _post(api_client, admin["headers"], _body(scope["station"]["id"]))
    _assert_error(response, 403)


def test_inactive_membership_or_organization_gets_403(
    api_client,
    scope,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_station,
) -> None:
    inactive_member = create_pg_user(role="investigador")
    database.execute(
        "INSERT INTO public.memberships (user_id, organization_id, role, status) VALUES (%s, %s, 'member', 'inactive')",
        (inactive_member["id"], scope["organization"]["id"]),
    )
    response = _post(
        api_client, inactive_member["headers"], _body(scope["station"]["id"])
    )
    _assert_error(response, 403)

    member = create_pg_user(role="investigador")
    organization = create_pg_organization(
        status="inactive", members=[(member, "member")]
    )
    lake = create_pg_lake(organization_id=organization["id"])
    station = create_pg_station(lake["id"])
    response = _post(api_client, member["headers"], _body(station["id"]))
    _assert_error(response, 403)


def test_non_admin_in_lake_without_organization_gets_403(
    api_client, scope, create_pg_lake, create_pg_station
) -> None:
    lake = create_pg_lake(organization_id=None)
    station = create_pg_station(lake["id"])
    response = _post(api_client, scope["member"]["headers"], _body(station["id"]))
    _assert_error(response, 403)


def test_nonexistent_station_returns_404(api_client, scope) -> None:
    response = _post(api_client, scope["member"]["headers"], _body(uuid4()))
    assert _assert_error(response, 404)["error"] == "Not Found"


# --- POST: idempotencia ---------------------------------------------------------------


def test_same_key_and_body_returns_existing_sample_with_200(api_client, scope) -> None:
    key = f"apk-{uuid4()}"
    body = _body(scope["station"]["id"], collected_at="2026-11-30T12:00:00Z")
    first = _post(api_client, scope["member"]["headers"], body, key=key)
    assert first.status_code == 201, first.text
    created = _track(scope, first)
    second = _post(api_client, scope["member"]["headers"], body, key=key)
    assert second.status_code == 200, second.text
    assert second.json() == created
    assert_response_matches_openapi(
        api_client, SAMPLES_PATH, "post", 200, second.json()
    )
    row = _sample_row(created["id"])
    assert row["metadata"]["idempotency_key"] == key
    assert len(row["metadata"]["idempotency_fingerprint"]) == 64
    assert set(created["metadata"]) & INTERNAL_METADATA_KEYS == set()
    audit = database.fetch_one(
        "SELECT count(*) AS total FROM public.audit_events WHERE resource_type = 'sample' AND resource_id = %s",
        (created["id"],),
    )
    assert audit["total"] == 1


def test_retry_without_collected_at_is_treated_as_the_same_body(
    api_client, scope
) -> None:
    key = f"apk-{uuid4()}"
    body = _body(scope["station"]["id"])  # sin collected_at
    first = _post(api_client, scope["member"]["headers"], body, key=key)
    created = _track(scope, first)
    assert first.status_code == 201
    second = _post(api_client, scope["member"]["headers"], body, key=key)
    assert second.status_code == 200, second.text
    assert second.json()["id"] == created["id"]
    assert second.json()["sample_datetime_utc"] == created["sample_datetime_utc"]


def test_same_key_with_other_body_returns_409(api_client, scope) -> None:
    key = f"apk-{uuid4()}"
    first = _post(
        api_client, scope["member"]["headers"], _body(scope["station"]["id"]), key=key
    )
    _track(scope, first)
    other = _post(
        api_client,
        scope["member"]["headers"],
        _body(scope["station"]["id"], chlorophyll_a_ug_l=99.0),
        key=key,
    )
    assert _assert_error(other, 409)["error"] == "HTTP Error"


def test_same_key_from_another_user_is_independent(
    api_client, scope, create_pg_user
) -> None:
    other = create_pg_user(role="investigador")
    database.execute(
        "INSERT INTO public.memberships (user_id, organization_id, role) VALUES (%s, %s, 'member')",
        (other["id"], scope["organization"]["id"]),
    )
    key = f"apk-{uuid4()}"
    first = _post(
        api_client, scope["member"]["headers"], _body(scope["station"]["id"]), key=key
    )
    second = _post(api_client, other["headers"], _body(scope["station"]["id"]), key=key)
    assert first.status_code == 201 and second.status_code == 201
    assert _track(scope, first)["id"] != _track(scope, second)["id"]


@pytest.mark.parametrize("key", ["   ", "x" * 256])
def test_invalid_idempotency_key_returns_422(api_client, scope, key: str) -> None:
    response = _post(
        api_client, scope["member"]["headers"], _body(scope["station"]["id"]), key=key
    )
    _assert_error(response, 422)


def test_concurrent_requests_with_same_key_create_one_sample(api_client, scope) -> None:
    key = f"apk-{uuid4()}"
    body = _body(scope["station"]["id"], collected_at="2026-11-30T12:00:00Z")
    barrier = threading.Barrier(5)

    def send(_: int):
        barrier.wait()
        return _post(api_client, scope["member"]["headers"], body, key=key)

    with ThreadPoolExecutor(max_workers=5) as pool:
        responses = list(pool.map(send, range(5)))
    for response in responses:
        _track(scope, response)
    assert sorted(response.status_code for response in responses) == [
        200,
        200,
        200,
        200,
        201,
    ]
    assert len({response.json()["id"] for response in responses}) == 1
    rows = database.fetch_all(
        "SELECT id FROM public.samples WHERE metadata ->> 'idempotency_key' = %s",
        (key,),
    )
    assert len(rows) == 1


# --- GET ----------------------------------------------------------------------------


def test_list_requires_token(api_client) -> None:
    _assert_error(api_client.get(SAMPLES_PATH), 401)
    tampered = api_client.get(
        SAMPLES_PATH, headers={"Authorization": "Bearer token-alterado"}
    )
    assert _assert_error(tampered, 401)["error"] == "Unauthorized"


def test_list_only_shows_samples_of_member_organizations(
    api_client,
    scope,
    create_pg_user,
    create_pg_organization,
    create_pg_lake,
    create_pg_station,
) -> None:
    own = _create(api_client, scope)
    other_owner = create_pg_user(role="investigador")
    other_org = create_pg_organization(members=[(other_owner, "member")])
    other_lake = create_pg_lake(organization_id=other_org["id"])
    other_station = create_pg_station(other_lake["id"])
    foreign_id = _insert_sample(scope, other_station["id"])
    orphan_lake = create_pg_lake(organization_id=None)
    orphan_station = create_pg_station(orphan_lake["id"])
    orphan_id = _insert_sample(scope, orphan_station["id"])

    response = api_client.get(SAMPLES_PATH, headers=scope["member"]["headers"])
    assert response.status_code == 200, response.text
    body = response.json()
    assert_response_matches_openapi(api_client, SAMPLES_PATH, "get", 200, body)
    ids = {item["id"] for item in body["items"]}
    assert own["id"] in ids
    assert foreign_id not in ids
    assert orphan_id not in ids
    # El miembro es nuevo: solo ve su muestra, y `total` cuenta solo lo visible.
    assert [item["id"] for item in body["items"]] == [own["id"]]
    assert body["total"] == 1
    filtered = api_client.get(
        SAMPLES_PATH,
        headers=scope["member"]["headers"],
        params={"lake_id": str(other_lake["id"])},
    ).json()
    assert filtered == {"items": [], "total": 0, "page": 1, "page_size": 20}


def test_global_admin_sees_samples_of_lakes_without_organization(
    api_client, scope, create_pg_user, create_pg_lake, create_pg_station
) -> None:
    admin = create_pg_user(role="administrador")
    lake = create_pg_lake(organization_id=None)
    station = create_pg_station(lake["id"])
    sample_id = _insert_sample(scope, station["id"])
    body = api_client.get(
        SAMPLES_PATH, headers=admin["headers"], params={"lake_id": str(lake["id"])}
    ).json()
    assert [item["id"] for item in body["items"]] == [sample_id]
    assert body["total"] == 1


def test_list_filters_paginates_and_orders(
    api_client, scope, create_pg_station
) -> None:
    second_station = create_pg_station(scope["lake"]["id"])
    base = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
    ids = [
        _insert_sample(
            scope, scope["station"]["id"], collected_at=base + timedelta(hours=i)
        )
        for i in range(3)
    ]
    other_station_id = _insert_sample(
        scope, second_station["id"], collected_at=base + timedelta(hours=10)
    )
    quarantined = _insert_sample(
        scope,
        scope["station"]["id"],
        collected_at=base - timedelta(hours=1),
        metadata={"is_quarantined": True, "quarantine_reason": "Valor fuera de rango"},
    )
    headers = scope["member"]["headers"]
    lake_filter = {"lake_id": str(scope["lake"]["id"])}

    all_items = api_client.get(SAMPLES_PATH, headers=headers, params=lake_filter).json()
    assert all_items["total"] == 5
    assert [item["id"] for item in all_items["items"]] == [
        other_station_id,
        ids[2],
        ids[1],
        ids[0],
        quarantined,
    ]

    by_station = api_client.get(
        SAMPLES_PATH, headers=headers, params={"station_id": str(second_station["id"])}
    ).json()
    assert [item["id"] for item in by_station["items"]] == [other_station_id]

    only_quarantined = api_client.get(
        SAMPLES_PATH, headers=headers, params={**lake_filter, "quarantine": "true"}
    ).json()
    assert [item["id"] for item in only_quarantined["items"]] == [quarantined]
    assert only_quarantined["items"][0]["is_quarantined"] is True
    assert only_quarantined["items"][0]["quarantine_reason"] == "Valor fuera de rango"
    assert only_quarantined["items"][0]["metadata"] == {}

    valid = api_client.get(
        SAMPLES_PATH, headers=headers, params={**lake_filter, "quarantine": "false"}
    ).json()
    assert valid["total"] == 4

    page_2 = api_client.get(
        SAMPLES_PATH, headers=headers, params={**lake_filter, "page": 2, "page_size": 2}
    ).json()
    assert page_2["total"] == 5 and page_2["page"] == 2 and page_2["page_size"] == 2
    assert [item["id"] for item in page_2["items"]] == [ids[1], ids[0]]

    beyond = api_client.get(
        SAMPLES_PATH, headers=headers, params={**lake_filter, "page": 99}
    ).json()
    assert beyond["items"] == [] and beyond["total"] == 5


def test_list_handles_legacy_rows_without_failing(api_client, scope) -> None:
    sample_id = _insert_sample(
        scope,
        scope["station"]["id"],
        value=None,
        metadata={
            "is_quarantined": "si",
            "quarantine_reason": 123,
            "photo_import_ids": ["no-es-uuid", str(uuid4())],
        },
    )
    body = api_client.get(
        SAMPLES_PATH,
        headers=scope["member"]["headers"],
        params={"station_id": str(scope["station"]["id"])},
    ).json()
    item = next(item for item in body["items"] if item["id"] == sample_id)
    assert item["chlorophyll_a_ug_l"] is None
    assert item["is_quarantined"] is False
    assert item["quarantine_reason"] is None
    assert len(item["photo_import_ids"]) == 1
    assert_response_matches_openapi(api_client, SAMPLES_PATH, "get", 200, body)


@pytest.mark.parametrize(
    "params",
    [
        {"page": 0},
        {"page_size": 101},
        {"station_id": "x"},
        {"lake_id": "x"},
        {"quarantine": "quizas"},
    ],
)
def test_list_invalid_params_return_422(api_client, scope, params) -> None:
    response = api_client.get(
        SAMPLES_PATH, headers=scope["member"]["headers"], params=params
    )
    assert _assert_error(response, 422)["error"] == "Validation Error"


# --- Base de datos caída --------------------------------------------------------------


def test_database_unavailable_returns_503(api_client, scope, restore_pg_pool) -> None:
    headers = scope["member"]["headers"]
    body = _body(scope["station"]["id"])
    database.init_db_pool(UNREACHABLE_DSN, timeout=1)
    for response in (
        api_client.get(SAMPLES_PATH, headers=headers),
        api_client.post(SAMPLES_PATH, headers=headers, json=body),
    ):
        payload = _assert_error(response, 503)
        assert payload["error"] == "ServiceUnavailable"


# --- Flujo completo de la APK ---------------------------------------------------------


def test_apk_flow_photo_then_sample_then_observation(
    api_client, scope, storage_root
) -> None:
    photo_id = _upload(
        api_client,
        scope,
        content=_jpeg(),
        filename="terreno.jpg",
        content_type="image/jpeg",
    )
    sample = _create(
        api_client,
        scope,
        photo_import_ids=[photo_id],
        collected_at="2026-11-30T15:00:00Z",
        metadata={"notas": "Muestra de terreno"},
    )
    scene = database.fetch_one(
        """
        INSERT INTO satellite.scenes (lake_id, scene_identifier, acquisition_date)
        VALUES (%s, %s, %s)
        RETURNING id
        """,
        (scope["lake"]["id"], f"PYTEST_SCENE_{uuid4().hex[:8]}", "2026-11-30"),
    )
    scope["extra"].scene_ids.append(str(scene["id"]))

    observation = api_client.post(
        "/api/v1/observations",
        headers=scope["member"]["headers"],
        json={
            "scene_id": str(scene["id"]),
            "sample_id": sample["id"],
            "bands": {"B04": 0.1, "B05": 0.3},
            "spectral_index": "NDCI",
            "index_value": 0.5,
            "unit": "adimensional",
            "quality": "OPTIMA",
        },
    )
    assert observation.status_code == 201, observation.text
    scope["extra"].observation_ids.append(observation.json()["id"])

    listed = api_client.get(
        "/api/v1/observations",
        headers=scope["member"]["headers"],
        params={"scene_id": str(scene["id"]), "sample_id": sample["id"]},
    )
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [observation.json()["id"]]

    samples = api_client.get(
        SAMPLES_PATH,
        headers=scope["member"]["headers"],
        params={"station_id": str(scope["station"]["id"])},
    ).json()
    assert samples["items"][0]["photo_import_ids"] == [photo_id]
    assert UUID(samples["items"][0]["id"]) == UUID(sample["id"])


# --- Rutas viejas ---------------------------------------------------------------------


def test_samples_route_is_served_by_the_samples_domain(api_client) -> None:
    from apps.api.app.domains.ingestion import controller_ingestion
    from apps.api.app.domains.samples import controller_samples

    served = {
        (method, route.path)
        for route in controller_samples.router.routes
        for method in route.methods
    }
    assert served == {("GET", SAMPLES_PATH), ("POST", SAMPLES_PATH)}
    assert not hasattr(controller_ingestion, "samples_router")
    operations = api_client.get("/openapi.json").json()["paths"][SAMPLES_PATH]
    assert set(operations) == {"get", "post"}
    assert operations["get"]["operationId"] == "list_samples_api_v1_samples_get"
