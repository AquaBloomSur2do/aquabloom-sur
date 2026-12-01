"""MFA TOTP, códigos de recuperación, límite de intentos y guardas contra PostgreSQL REAL.

TOTP real (RFC 6238) generado con `domain_mfa.hotp`; sin mocks de BD ni
`dependency_overrides`. Solo se ajusta `settings.mfa_encryption_key` (configuración).
Ejecutar con:

    REQUIRE_PG_INTEGRATION=1 TEST_DATABASE_URL=postgresql://... \
    DATABASE_URL=postgresql://... JWT_SECRET=... ENVIRONMENT=development \
    PYTHONPATH=. pytest apps/api/tests/test_mfa_pg.py -v
"""

from __future__ import annotations

import re
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import SecretStr, ValidationError

from apps.api.app.core import database
from apps.api.app.core.auth import AuthException, get_current_user, verify_jwt
from apps.api.app.core.config import Settings, settings
from apps.api.app.core.handlers import register_exception_handlers
from apps.api.app.core.security_guards import (
    login_rate_limit_key,
    require_recent_mfa,
    require_recent_session,
)
from apps.api.app.domains.identity import domain_mfa, service_auth, service_mfa
from apps.api.app.domains.identity.schemas_auth import LoginInput

pytest_plugins = ("apps.api.tests.pg_fixtures",)

RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"  # base32("12345678901234567890")
RECOVERY_CODE_PATTERN = re.compile(r"^[A-Z2-7]{4}(-[A-Z2-7]{4}){3}$")


# --- Fixtures y ayudas -------------------------------------------------------------


@pytest.fixture
def mfa_key(monkeypatch) -> bytes:
    raw = domain_mfa.generate_mfa_key()
    monkeypatch.setattr(settings, "mfa_encryption_key", SecretStr(raw))
    return domain_mfa.load_mfa_key(raw)


@pytest.fixture
def no_mfa_key(monkeypatch) -> None:
    monkeypatch.setattr(settings, "mfa_encryption_key", None)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _login(api_client, user: dict[str, Any], **extra: Any):
    return api_client.post(
        "/auth/login",
        json={"email": user["email"], "password": user["password"], **extra},
    )


def _session(api_client, user: dict[str, Any], **extra: Any) -> dict[str, Any]:
    response = _login(api_client, user, **extra)
    assert response.status_code == 200, response.text
    return response.json()


def _secret_from_uri(uri: str) -> str:
    return parse_qs(urlsplit(uri).query)["secret"][0]


def _mfa_row(user_id) -> dict[str, Any] | None:
    return database.fetch_one(
        "SELECT encrypted_secret, enabled, last_counter FROM public.user_mfa"
        " WHERE user_id = %s",
        (str(user_id),),
    )


def _count(sql: str, *params: Any) -> int:
    return database.fetch_one(sql, params)["n"]


def _age_session(session_id: str, minutes: int) -> None:
    database.execute(
        "UPDATE public.auth_sessions SET created_at = now() - make_interval(mins => %s)"
        " WHERE id = %s",
        (minutes, session_id),
    )


def _enroll(api_client, token: str) -> str:
    response = api_client.post("/auth/mfa/enroll", headers=_bearer(token))
    assert response.status_code == 200, response.text
    return _secret_from_uri(response.json()["provisioning_uri"])


@pytest.fixture
def enrolled_user(api_client, create_pg_user, mfa_key) -> dict[str, Any]:
    """Usuario con MFA activo vía la API real (enroll + confirm)."""
    user = create_pg_user(role="administrador")
    first = _session(api_client, user)
    secret = _enroll(api_client, first["access_token"])
    counter = domain_mfa.totp_counter()
    confirmed = api_client.post(
        "/auth/mfa/confirm",
        json={"code": domain_mfa.hotp(secret, counter)},
        headers=_bearer(first["access_token"]),
    )
    assert confirmed.status_code == 200, confirmed.text
    return {
        "user": user,
        "secret": secret,
        "first_session": first,
        "session": confirmed.json(),
        "recovery_codes": confirmed.json()["recovery_codes"],
        "last_counter": _mfa_row(user["id"])["last_counter"],
    }


# --- Lógica pura -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("timestamp", "expected"),
    [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
        (20000000000, "353130"),
    ],
)
def test_totp_cumple_los_vectores_del_rfc_6238(timestamp, expected):
    """Vectores SHA-1 del Apéndice B de RFC 6238, truncados a 6 dígitos."""
    assert domain_mfa.totp(RFC_SECRET, timestamp) == expected


def test_totp_acepta_deriva_de_un_paso_y_rechaza_pasos_usados():
    now = 1_700_000_000
    current = domain_mfa.totp_counter(now)
    for step in (current - 1, current, current + 1):
        code = domain_mfa.hotp(RFC_SECRET, step)
        assert domain_mfa.match_totp_counter(
            RFC_SECRET, code, last_counter=-1, timestamp=now
        ) == step
    far = domain_mfa.hotp(RFC_SECRET, current + 3)
    assert domain_mfa.match_totp_counter(
        RFC_SECRET, far, last_counter=-1, timestamp=now
    ) is None
    used = domain_mfa.hotp(RFC_SECRET, current)
    assert domain_mfa.match_totp_counter(
        RFC_SECRET, used, last_counter=current, timestamp=now
    ) is None


@pytest.mark.parametrize("code", ["12345", "1234567", "abcdef", "12 345", "１２３４５６"])
def test_totp_rechaza_formatos_que_no_son_seis_digitos_ascii(code):
    assert not domain_mfa.is_totp_format(code)
    assert domain_mfa.match_totp_counter(RFC_SECRET, code, last_counter=-1) is None


def test_cifrado_aes_gcm_ida_y_vuelta_sin_texto_plano():
    key = domain_mfa.load_mfa_key(domain_mfa.generate_mfa_key())
    user_id = uuid4()
    secret = domain_mfa.generate_totp_secret()

    first = domain_mfa.encrypt_totp_secret(secret, user_id=user_id, key=key)
    second = domain_mfa.encrypt_totp_secret(secret, user_id=user_id, key=key)

    assert first.startswith("v1:") and len(first.split(":")) == 3
    assert first != second  # nonce aleatorio por cifrado
    assert secret not in first
    assert domain_mfa.decrypt_totp_secret(first, user_id=user_id, key=key) == secret


def test_cifrado_queda_ligado_al_usuario_y_a_la_clave():
    key = domain_mfa.load_mfa_key(domain_mfa.generate_mfa_key())
    other_key = domain_mfa.load_mfa_key(domain_mfa.generate_mfa_key())
    user_id = uuid4()
    stored = domain_mfa.encrypt_totp_secret("JBSWY3DPEHPK3PXP", user_id=user_id, key=key)
    version, nonce, ciphertext = stored.split(":")
    tampered = f"{version}:{nonce}:{'A' if ciphertext[0] != 'A' else 'B'}{ciphertext[1:]}"

    for value, owner, used_key in [
        (stored, uuid4(), key),  # copiado a otro usuario
        (stored, user_id, other_key),  # otra clave
        (tampered, user_id, key),  # alterado
        ("scrypt-v1$algo$otro", user_id, key),  # formato desconocido
    ]:
        with pytest.raises(domain_mfa.UnreadableMfaSecretError):
            domain_mfa.decrypt_totp_secret(value, user_id=owner, key=used_key)


_VALID_KEY = domain_mfa.generate_mfa_key()


@pytest.mark.parametrize(
    "value",
    [
        "",
        "corta",
        "no-es-base64!!",
        "QUJD",
        f"{_VALID_KEY[:10]}*{_VALID_KEY[10:]}",  # basura que urlsafe_b64decode ignoraría
        f"{_VALID_KEY[:20]} {_VALID_KEY[20:]}",
        _VALID_KEY.replace("-", "+").replace("_", "/") + "+/",  # alfabeto estándar
    ],
)
def test_clave_mfa_debe_ser_base64url_estricto_de_32_bytes(value):
    with pytest.raises(domain_mfa.InvalidMfaKeyError):
        domain_mfa.load_mfa_key(value)


def test_clave_mfa_valida_con_o_sin_relleno():
    raw = domain_mfa.generate_mfa_key()
    assert len(domain_mfa.load_mfa_key(raw)) == 32
    assert domain_mfa.load_mfa_key(raw + "=") == domain_mfa.load_mfa_key(raw)


def test_settings_rechaza_mfa_encryption_key_invalida(monkeypatch):
    for invalid in ("QUJD", f"{_VALID_KEY[:10]}*{_VALID_KEY[10:]}"):
        monkeypatch.setenv("MFA_ENCRYPTION_KEY", invalid)
        with pytest.raises(ValidationError, match="MFA_ENCRYPTION_KEY"):
            Settings(_env_file=None)
    monkeypatch.setenv("MFA_ENCRYPTION_KEY", domain_mfa.generate_mfa_key())
    assert Settings(_env_file=None).mfa_encryption_key is not None


def test_codigos_de_recuperacion_son_10_unicos_y_se_guardan_como_hash():
    codes = domain_mfa.generate_recovery_codes()
    assert len(codes) == 10 == len(set(codes))
    assert all(RECOVERY_CODE_PATTERN.fullmatch(code) for code in codes)
    code = codes[0]
    digest = domain_mfa.hash_recovery_code(code)
    assert len(digest) == 64 and code not in digest
    assert domain_mfa.hash_recovery_code(code.lower().replace("-", " ")) == digest


def test_provisioning_uri_sigue_el_formato_del_contrato():
    uri = domain_mfa.build_provisioning_uri("JBSWY3DPEHPK3PXP", "admin@example.test")
    assert uri == (
        "otpauth://totp/AquaBloom:admin%40example.test"
        "?secret=JBSWY3DPEHPK3PXP&issuer=AquaBloom"
    )


# --- POST /auth/mfa/enroll ---------------------------------------------------------


def test_enroll_crea_vinculacion_pendiente_cifrada(
    api_client, create_pg_user, mfa_key
):
    user = create_pg_user()
    session = _session(api_client, user)

    response = api_client.post(
        "/auth/mfa/enroll", headers=_bearer(session["access_token"])
    )

    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-correlation-id"]
    body = response.json()
    assert body["expires_in"] == 600 and body["enabled"] is False
    assert body["provisioning_uri"].startswith("otpauth://totp/AquaBloom:")
    secret = _secret_from_uri(body["provisioning_uri"])

    row = _mfa_row(user["id"])
    assert row["enabled"] is False and row["last_counter"] == -1
    assert row["encrypted_secret"].startswith("v1:")
    assert secret not in row["encrypted_secret"]
    assert domain_mfa.decrypt_totp_secret(
        row["encrypted_secret"], user_id=user["id"], key=mfa_key
    ) == secret


def test_enroll_repetido_reemplaza_la_vinculacion_pendiente(
    api_client, create_pg_user, mfa_key
):
    user = create_pg_user()
    token = _session(api_client, user)["access_token"]
    first = _enroll(api_client, token)
    second = _enroll(api_client, token)
    assert first != second
    stored = _mfa_row(user["id"])["encrypted_secret"]
    assert domain_mfa.decrypt_totp_secret(stored, user_id=user["id"], key=mfa_key) == second


def test_enroll_con_sesion_de_mas_de_5_minutos_da_401(
    api_client, create_pg_user, mfa_key
):
    user = create_pg_user()
    session = _session(api_client, user)
    _age_session(verify_jwt(session["access_token"])["sid"], 6)

    response = api_client.post(
        "/auth/mfa/enroll", headers=_bearer(session["access_token"])
    )

    assert response.status_code == 401
    assert response.json()["details"] == {"code": "SESSION_NOT_RECENT"}
    assert response.headers["cache-control"] == "no-store"
    assert _mfa_row(user["id"]) is None


def test_enroll_sin_token_o_sin_sesion_da_401(api_client, create_pg_user, mfa_key):
    assert api_client.post("/auth/mfa/enroll").status_code == 401
    user = create_pg_user()  # token sin `sid`
    response = api_client.post("/auth/mfa/enroll", headers=user["headers"])
    assert response.status_code == 401
    assert response.json()["details"] == {"code": "SESSION_REQUIRED"}


def test_enroll_con_mfa_activo_da_409(api_client, enrolled_user):
    response = api_client.post(
        "/auth/mfa/enroll",
        headers=_bearer(enrolled_user["session"]["access_token"]),
    )
    assert response.status_code == 409
    assert response.json()["message"] == "El MFA ya está activo para esta cuenta."
    assert _mfa_row(enrolled_user["user"]["id"])["enabled"] is True


def test_enroll_sin_clave_configurada_da_503(api_client, create_pg_user, no_mfa_key):
    user = create_pg_user()
    session = _session(api_client, user)
    response = api_client.post(
        "/auth/mfa/enroll", headers=_bearer(session["access_token"])
    )
    assert response.status_code == 503
    assert _mfa_row(user["id"]) is None


def test_enroll_429_tras_5_altas_en_la_ventana(api_client, create_pg_user, mfa_key):
    user = create_pg_user()
    token = _session(api_client, user)["access_token"]
    for _ in range(5):
        _enroll(api_client, token)
    response = api_client.post("/auth/mfa/enroll", headers=_bearer(token))
    assert response.status_code == 429
    assert 1 <= int(response.headers["retry-after"]) <= 900
    assert response.headers["cache-control"] == "no-store"


# --- POST /auth/mfa/confirm --------------------------------------------------------


def test_confirm_activa_mfa_revoca_sesiones_y_emite_sesion_verificada(
    api_client, create_pg_user, mfa_key
):
    user = create_pg_user(role="supervisor")
    first = _session(api_client, user)
    other = _session(api_client, user)  # otra sesión abierta del mismo usuario
    secret = _enroll(api_client, first["access_token"])
    counter = domain_mfa.totp_counter()

    response = api_client.post(
        "/auth/mfa/confirm",
        json={"code": domain_mfa.hotp(secret, counter)},
        headers=_bearer(first["access_token"]),
    )

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    body = response.json()
    assert body["token_type"] == "bearer" and body["mfa_required"] is False
    assert body["user"]["app_metadata"] == {
        "role": "supervisor",
        "auth_provider": "aquabloom",
    }
    codes = body["recovery_codes"]
    assert len(codes) == 10 == len(set(codes))
    assert all(RECOVERY_CODE_PATTERN.fullmatch(code) for code in codes)

    row = _mfa_row(user["id"])
    assert row["enabled"] is True and row["last_counter"] >= counter
    stored_hashes = {
        r["code_hash"]
        for r in database.fetch_all(
            "SELECT code_hash FROM public.mfa_recovery_codes WHERE user_id = %s",
            (str(user["id"]),),
        )
    }
    assert stored_hashes == {domain_mfa.hash_recovery_code(code) for code in codes}
    assert not stored_hashes & set(codes)

    sessions = database.fetch_all(
        "SELECT id, mfa_verified FROM public.auth_sessions WHERE user_id = %s",
        (str(user["id"]),),
    )
    assert len(sessions) == 1 and sessions[0]["mfa_verified"] is True
    assert str(sessions[0]["id"]) == verify_jwt(body["access_token"])["sid"]

    for old in (first, other):
        revoked = api_client.get("/auth/me", headers=_bearer(old["access_token"]))
        assert revoked.status_code == 401
        refreshed = api_client.post(
            "/auth/refresh", json={"refresh_token": old["refresh_token"]}
        )
        assert refreshed.status_code == 401
    assert api_client.get("/auth/me", headers=_bearer(body["access_token"])).status_code == 200


def test_confirm_con_codigo_invalido_o_mal_formado_da_401(
    api_client, create_pg_user, mfa_key
):
    user = create_pg_user()
    token = _session(api_client, user)["access_token"]
    secret = _enroll(api_client, token)
    outside_window = domain_mfa.hotp(secret, domain_mfa.totp_counter() + 5)

    for code in (outside_window, "12345", "abcdef", "１２３４５６"):
        response = api_client.post(
            "/auth/mfa/confirm", json={"code": code}, headers=_bearer(token)
        )
        assert response.status_code == 401, code
        assert response.json()["details"] == {"code": "INVALID_MFA_CODE"}
        assert response.headers["pragma"] == "no-cache"
    assert _mfa_row(user["id"])["enabled"] is False


def test_confirm_sin_vinculacion_pendiente_da_409(api_client, create_pg_user, mfa_key):
    user = create_pg_user()
    token = _session(api_client, user)["access_token"]
    response = api_client.post(
        "/auth/mfa/confirm", json={"code": "123456"}, headers=_bearer(token)
    )
    assert response.status_code == 409
    assert response.json()["message"] == "No hay una vinculación MFA pendiente."


def test_confirm_con_vinculacion_vencida_da_401(api_client, create_pg_user, mfa_key):
    user = create_pg_user()
    token = _session(api_client, user)["access_token"]
    secret = _enroll(api_client, token)
    database.execute(
        "UPDATE public.user_mfa SET created_at = now() - interval '11 minutes'"
        " WHERE user_id = %s",
        (str(user["id"]),),
    )
    response = api_client.post(
        "/auth/mfa/confirm",
        json={"code": domain_mfa.totp(secret)},
        headers=_bearer(token),
    )
    assert response.status_code == 401
    assert response.json()["details"] == {"code": "MFA_ENROLLMENT_EXPIRED"}
    assert _mfa_row(user["id"])["enabled"] is False


def test_confirm_429_tras_5_codigos_invalidos_aunque_luego_sea_valido(
    api_client, create_pg_user, mfa_key
):
    user = create_pg_user()
    token = _session(api_client, user)["access_token"]
    secret = _enroll(api_client, token)
    for _ in range(5):
        api_client.post("/auth/mfa/confirm", json={"code": "abcdef"}, headers=_bearer(token))

    response = api_client.post(
        "/auth/mfa/confirm",
        json={"code": domain_mfa.totp(secret)},
        headers=_bearer(token),
    )
    assert response.status_code == 429
    assert 1 <= int(response.headers["retry-after"]) <= 900
    assert _mfa_row(user["id"])["enabled"] is False


def test_confirm_rechaza_campos_extra_con_422(api_client, create_pg_user, mfa_key):
    user = create_pg_user()
    token = _session(api_client, user)["access_token"]
    response = api_client.post(
        "/auth/mfa/confirm", json={"code": "123456", "extra": 1}, headers=_bearer(token)
    )
    assert response.status_code == 422


# --- Login con MFA -----------------------------------------------------------------


def test_login_con_mfa_sin_segundo_factor_da_401_y_no_crea_sesion(
    api_client, enrolled_user
):
    user = enrolled_user["user"]
    before = _count(
        "SELECT count(*) AS n FROM public.auth_sessions WHERE user_id = %s", str(user["id"])
    )
    response = _login(api_client, user)
    assert response.status_code == 401
    assert response.json()["details"] == {"code": "MFA_REQUIRED"}
    after = _count(
        "SELECT count(*) AS n FROM public.auth_sessions WHERE user_id = %s", str(user["id"])
    )
    assert after == before
    # Se contó antes de validar y se devolvió: la clave era correcta.
    row = database.fetch_one(
        "SELECT attempts FROM public.login_attempts WHERE key = %s",
        (login_rate_limit_key(user["email"]),),
    )
    assert row is None or row["attempts"] == 0


def test_login_con_totp_valido_y_el_mismo_codigo_no_sirve_dos_veces(
    api_client, enrolled_user
):
    user = enrolled_user["user"]
    next_counter = enrolled_user["last_counter"] + 1
    code = domain_mfa.hotp(enrolled_user["secret"], next_counter)

    response = _login(api_client, user, second_factor=code)

    assert response.status_code == 200, response.text
    session = response.json()
    stored = database.fetch_one(
        "SELECT mfa_verified FROM public.auth_sessions WHERE id = %s",
        (verify_jwt(session["access_token"])["sid"],),
    )
    assert stored["mfa_verified"] is True
    assert _mfa_row(user["id"])["last_counter"] == next_counter
    assert api_client.get("/auth/me", headers=_bearer(session["access_token"])).status_code == 200

    replay = _login(api_client, user, second_factor=code)
    assert replay.status_code == 401
    assert replay.json()["details"] == {"code": "INVALID_SECOND_FACTOR"}

    # El código usado en `confirm` tampoco vuelve a servir.
    confirm_code = domain_mfa.hotp(enrolled_user["secret"], enrolled_user["last_counter"])
    assert _login(api_client, user, second_factor=confirm_code).status_code == 401


def test_login_con_codigo_de_recuperacion_sirve_una_sola_vez(api_client, enrolled_user):
    user = enrolled_user["user"]
    code = enrolled_user["recovery_codes"][0]
    typed = code.lower().replace("-", " ")  # se normaliza: espacios y minúsculas

    response = _login(api_client, user, second_factor=typed)

    assert response.status_code == 200, response.text
    assert _count(
        "SELECT count(*) AS n FROM public.mfa_recovery_codes WHERE user_id = %s",
        str(user["id"]),
    ) == 9
    reused = _login(api_client, user, second_factor=code)
    assert reused.status_code == 401
    assert reused.json()["details"] == {"code": "INVALID_SECOND_FACTOR"}


def test_login_con_segundo_factor_invalido_da_401(api_client, enrolled_user):
    user = enrolled_user["user"]
    for second_factor in ("AAAA-BBBB-CCCC-DDDD", domain_mfa.hotp(enrolled_user["secret"], 1)):
        response = _login(api_client, user, second_factor=second_factor)
        assert response.status_code == 401
        assert response.json()["details"] == {"code": "INVALID_SECOND_FACTOR"}


def test_login_con_mfa_sin_clave_configurada(api_client, enrolled_user, monkeypatch):
    """Sin clave no se puede validar un TOTP (503); un código de recuperación sí sirve."""
    monkeypatch.setattr(settings, "mfa_encryption_key", None)
    user = enrolled_user["user"]
    totp_response = _login(api_client, user, second_factor="123456")
    assert totp_response.status_code == 503
    recovery = _login(api_client, user, second_factor=enrolled_user["recovery_codes"][1])
    assert recovery.status_code == 200


# --- Límite de intentos del login --------------------------------------------------


def test_login_429_tras_5_fallos_aunque_la_clave_sea_correcta(api_client, create_pg_user):
    user = create_pg_user()
    for _ in range(5):
        failed = _login(api_client, {**user, "password": "clave-incorrecta"})
        assert failed.status_code == 401

    response = _login(api_client, user)

    assert response.status_code == 429
    assert 1 <= int(response.headers["retry-after"]) <= 900
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    body = response.json()
    assert body["error"] == "HTTP Error"
    assert response.headers["x-correlation-id"] == body["correlation_id"]
    row = database.fetch_one(
        "SELECT attempts FROM public.login_attempts WHERE key = %s",
        (login_rate_limit_key(user["email"]),),
    )
    assert row["attempts"] == 6  # se cuenta antes de decidir: el bloqueado también suma
    assert user["email"] not in login_rate_limit_key(user["email"])


def test_login_exitoso_limpia_los_intentos_fallidos(api_client, create_pg_user):
    user = create_pg_user()
    for _ in range(2):
        _login(api_client, {**user, "password": "clave-incorrecta"})
    assert _login(api_client, user).status_code == 200
    assert database.fetch_one(
        "SELECT 1 FROM public.login_attempts WHERE key = %s",
        (login_rate_limit_key(user["email"]),),
    ) is None


def test_segundo_factor_invalido_cuenta_para_el_limite(api_client, enrolled_user):
    user = enrolled_user["user"]
    for _ in range(5):
        _login(api_client, user, second_factor="ZZZZ-ZZZZ-ZZZZ-ZZZZ")
    response = _login(api_client, user, second_factor=enrolled_user["recovery_codes"][2])
    assert response.status_code == 429


# --- Guardas de sesión reciente y MFA reciente -------------------------------------


@pytest.fixture
def guards_client(pg_pool) -> TestClient:
    """App mínima con los handlers reales y las guardas reales (sin overrides)."""
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/recent-session")
    def recent_session(user: dict = Depends(require_recent_session())):  # noqa: B008
        return {"id": str(user["id"])}

    @app.get("/recent-mfa")
    def recent_mfa(user: dict = Depends(require_recent_mfa())):  # noqa: B008
        return {"id": str(user["id"])}

    return TestClient(app)


def test_require_recent_session(guards_client, create_pg_user, create_pg_session):
    user = create_pg_user()
    session = create_pg_session(user)
    assert guards_client.get("/recent-session", headers=session["headers"]).status_code == 200

    _age_session(str(session["id"]), 6)
    old = guards_client.get("/recent-session", headers=session["headers"])
    assert old.status_code == 401
    assert old.json()["details"] == {"code": "SESSION_NOT_RECENT"}

    without_sid = guards_client.get("/recent-session", headers=user["headers"])
    assert without_sid.status_code == 401
    assert without_sid.json()["details"] == {"code": "SESSION_REQUIRED"}


def test_require_recent_mfa(guards_client, create_pg_user, create_pg_session):
    user = create_pg_user(role="administrador")
    unverified = create_pg_session(user)
    response = guards_client.get("/recent-mfa", headers=unverified["headers"])
    assert response.status_code == 401
    assert response.json()["details"] == {"code": "MFA_REQUIRED"}

    verified = create_pg_session(user, mfa_verified=True)
    assert guards_client.get("/recent-mfa", headers=verified["headers"]).status_code == 200

    _age_session(str(verified["id"]), 6)
    old = guards_client.get("/recent-mfa", headers=verified["headers"])
    assert old.status_code == 401
    assert old.json()["details"] == {"code": "MFA_NOT_RECENT"}


# --- Solicitudes simultáneas: el límite no se puede saltar -------------------------


def _run_concurrently(count: int, action) -> list[str]:
    """Lanza `count` llamadas a la vez (barrera) y devuelve el resultado de cada una."""
    barrier = threading.Barrier(count)

    def worker(_index: int) -> str:
        barrier.wait()
        try:
            action()
        except HTTPException as exc:
            return str(exc.status_code)
        except AuthException as exc:
            return exc.details["code"]
        return "200"

    with ThreadPoolExecutor(max_workers=count) as pool:
        return list(pool.map(worker, range(count)))


def test_login_simultaneo_valida_como_maximo_5_segundos_factores(enrolled_user):
    """10 logins a la vez con segundo factor malo: solo 5 llegan a validarse."""
    user = enrolled_user["user"]
    data = LoginInput(
        email=user["email"], password=user["password"], second_factor="ZZZZ-ZZZZ-ZZZZ-ZZZZ"
    )

    results = _run_concurrently(10, lambda: service_auth.login(data))

    assert results.count("INVALID_SECOND_FACTOR") == 5
    assert results.count("429") == 5
    assert _count(
        "SELECT count(*) AS n FROM public.mfa_recovery_codes WHERE user_id = %s",
        str(user["id"]),
    ) == 10


def test_confirm_simultaneo_valida_como_maximo_5_codigos(
    api_client, create_pg_user, mfa_key
):
    user = create_pg_user()
    token = _session(api_client, user)["access_token"]
    _enroll(api_client, token)
    current_user = get_current_user(verify_jwt(token))

    results = _run_concurrently(
        10, lambda: service_mfa.confirm(current_user, "abcdef")
    )

    assert results.count("INVALID_MFA_CODE") == 5
    assert results.count("429") == 5
    assert _mfa_row(user["id"])["enabled"] is False
