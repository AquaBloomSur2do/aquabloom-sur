"""Auth propio contra PostgreSQL 17.12 REAL: register, login, refresh, logout y me.

CERO FakeSupabase, CERO mocks de BD y CERO dependency_overrides. Solo se ajusta
`settings.allow_registration` (configuración, no BD). Datos 100 % sintéticos que se
borran al terminar. Ejecutar con:

    REQUIRE_PG_INTEGRATION=1 TEST_DATABASE_URL=postgresql://... \
    DATABASE_URL=postgresql://... JWT_SECRET=... ENVIRONMENT=development \
    PYTHONPATH=. pytest apps/api/tests/test_auth_pg.py -v
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID, uuid4

import jwt
import pytest

from apps.api.app.core import database
from apps.api.app.core.auth import (
    create_auth_session,
    create_user_with_profile,
    hash_refresh_token,
    verify_jwt,
)
from apps.api.app.core.config import settings

pytest_plugins = ("apps.api.tests.pg_fixtures",)

TEST_DOMAIN = "pytest.aquabloom.test"
STRONG_PASSWORD = "Marea sintetica de prueba 2026!"
SESSION_KEYS = {
    "access_token",
    "token_type",
    "expires_in",
    "refresh_token",
    "mfa_required",
    "user",
}
UNREACHABLE_DSN = "postgresql://nadie:nada@127.0.0.1:1/inexistente?connect_timeout=1"


def _email() -> str:
    return f"pytest+{uuid4().hex}@{TEST_DOMAIN}"


@pytest.fixture
def registration_enabled(monkeypatch):
    monkeypatch.setattr(settings, "allow_registration", True)


@pytest.fixture
def register_user(api_client, pg_cleanup, registration_enabled) -> Callable[..., Any]:
    """POST /auth/register real; registra el id para la limpieza."""

    def factory(**overrides: Any):
        body = {"email": _email(), "password": STRONG_PASSWORD, "full_name": "Ana Pytest"}
        body.update(overrides)
        response = api_client.post("/auth/register", json=body)
        if response.status_code == 201:
            pg_cleanup.track_user(response.json()["user"]["id"])
        return response

    return factory


def _login(api_client, email: str, password: str, **extra: Any):
    return api_client.post(
        "/auth/login", json={"email": email, "password": password, **extra}
    )


def _assert_session_body(body: dict[str, Any], *, email: str, role: str) -> None:
    assert set(body) == SESSION_KEYS
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == settings.access_token_ttl_seconds == 1200
    assert body["mfa_required"] is False
    assert body["refresh_token"]
    assert body["user"]["email"] == email
    assert body["user"]["app_metadata"] == {"role": role, "auth_provider": "aquabloom"}
    UUID(body["user"]["id"])


def _assert_session_headers(response) -> None:
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    assert response.headers["x-correlation-id"]


def _session_row(session_id: str) -> dict[str, Any] | None:
    return database.fetch_one(
        "SELECT id, user_id, refresh_hash, expires_at, mfa_verified"
        " FROM public.auth_sessions WHERE id = %s",
        (session_id,),
    )


# --- POST /auth/register -------------------------------------------------------------


def test_register_deshabilitado_por_defecto_da_403(api_client, monkeypatch):
    monkeypatch.setattr(settings, "allow_registration", False)
    email = _email()
    response = api_client.post(
        "/auth/register",
        json={"email": email, "password": STRONG_PASSWORD, "full_name": "Nadie"},
    )
    assert response.status_code == 403
    assert response.json()["message"] == "El registro público está deshabilitado."
    assert response.headers["x-correlation-id"] == response.json()["correlation_id"]
    assert database.fetch_one(
        "SELECT 1 FROM public.users WHERE email = %s", (email,)
    ) is None


def test_register_deshabilitado_responde_403_antes_de_validar_el_cuerpo(
    api_client, monkeypatch
):
    monkeypatch.setattr(settings, "allow_registration", False)
    response = api_client.post("/auth/register", json={"email": "x"})
    assert response.status_code == 403


def test_register_crea_auditor_con_perfil_y_sesion_reales(register_user):
    email = _email()
    response = register_user(email=f"  {email.upper()}  ", full_name="  Ana Soto  ")

    assert response.status_code == 201
    _assert_session_headers(response)
    body = response.json()
    _assert_session_body(body, email=email, role="auditor")

    user = database.fetch_one(
        """
        SELECT u.email, u.role, u.status, u.password_hash, p.name, p.email AS p_email
        FROM public.users AS u JOIN public.profiles AS p ON p.id = u.id
        WHERE u.id = %s
        """,
        (body["user"]["id"],),
    )
    assert user["email"] == email == user["p_email"]
    assert user["role"] == "auditor"
    assert user["status"] == "active"
    assert user["name"] == "Ana Soto"
    assert user["password_hash"].startswith("scrypt$")
    assert STRONG_PASSWORD not in user["password_hash"]

    claims = verify_jwt(body["access_token"])
    assert claims["sub"] == body["user"]["id"]
    session = _session_row(claims["sid"])
    assert str(session["user_id"]) == body["user"]["id"]
    assert session["refresh_hash"] == hash_refresh_token(body["refresh_token"])
    assert session["refresh_hash"] != body["refresh_token"]
    assert session["mfa_verified"] is False


def test_register_rechaza_role_en_el_cuerpo(register_user):
    email = _email()
    response = register_user(email=email, role="administrador")
    assert response.status_code == 422
    assert database.fetch_one(
        "SELECT 1 FROM public.users WHERE email = %s", (email,)
    ) is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("password", "a" * 14),
        ("password", "a" * 257),
        ("email", "sin-arroba.test"),
        ("email", "a@"),
        ("full_name", "   "),
        ("full_name", "n" * 201),
        ("second_factor", "123"),
    ],
)
def test_register_valida_campos_con_422_sin_reenviar_el_input(
    register_user, field, value
):
    response = register_user(**{field: value})
    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "Validation Error"
    assert all("input" not in item for item in body["details"])
    assert STRONG_PASSWORD not in response.text


def test_register_acepta_password_de_15_y_256_caracteres(register_user):
    assert register_user(password="p" * 15).status_code == 201
    assert register_user(password="p" * 256).status_code == 201


def test_alta_y_sesion_en_la_misma_transaccion_se_revierten_juntas(pg_cleanup):
    """Si algo falla después del alta (p. ej. la sesión), no queda usuario huérfano."""
    email = _email()
    with (
        pytest.raises(RuntimeError, match="falla simulada"),
        database.get_db_connection() as connection,
    ):
        user = create_user_with_profile(
            email, STRONG_PASSWORD, "Ana Rollback", connection=connection
        )
        pg_cleanup.track_user(user["id"])
        create_auth_session(user["id"], connection=connection)
        raise RuntimeError("falla simulada después de crear usuario y sesión")

    assert database.fetch_one(
        "SELECT 1 FROM public.users WHERE email = %s", (email,)
    ) is None
    assert database.fetch_one(
        "SELECT 1 FROM public.profiles WHERE email = %s", (email,)
    ) is None
    assert database.fetch_one(
        "SELECT 1 FROM public.auth_sessions WHERE user_id = %s", (user["id"],)
    ) is None


def test_register_reintento_tras_rollback_no_da_409(register_user):
    """El correo de un alta revertida queda libre para registrarse de nuevo."""
    email = _email()
    with (
        pytest.raises(RuntimeError, match="falla simulada"),
        database.get_db_connection() as connection,
    ):
        create_user_with_profile(email, STRONG_PASSWORD, "Ana", connection=connection)
        raise RuntimeError("falla simulada")
    assert register_user(email=email).status_code == 201


def test_register_correo_duplicado_da_409_sin_importar_mayusculas(register_user):
    email = _email()
    assert register_user(email=email).status_code == 201

    response = register_user(email=email.upper())
    assert response.status_code == 409
    assert response.json()["message"] == "Ya existe una cuenta con ese correo."
    count = database.fetch_one(
        "SELECT count(*) AS n FROM public.users WHERE email = %s", (email,)
    )
    assert count["n"] == 1


# --- POST /auth/login ----------------------------------------------------------------


def test_login_ok_crea_sesion_y_el_token_sirve_en_me(api_client, create_pg_user):
    user = create_pg_user(role="investigador")
    response = _login(api_client, f" {user['email'].upper()} ", user["password"])

    assert response.status_code == 200
    _assert_session_headers(response)
    body = response.json()
    _assert_session_body(body, email=user["email"], role="investigador")
    assert body["user"]["id"] == str(user["id"])

    claims = verify_jwt(body["access_token"])
    session = _session_row(claims["sid"])
    assert session["refresh_hash"] == hash_refresh_token(body["refresh_token"])

    me = api_client.get(
        "/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert me.status_code == 200
    assert me.json()["id"] == str(user["id"])


def test_login_rol_de_la_respuesta_sale_de_la_bd(api_client, create_pg_user):
    user = create_pg_user(role="auditor")
    database.execute(
        "UPDATE public.users SET role = 'supervisor' WHERE id = %s", (user["id"],)
    )
    body = _login(api_client, user["email"], user["password"]).json()
    assert body["user"]["app_metadata"]["role"] == "supervisor"
    assert verify_jwt(body["access_token"])["role"] == "supervisor"


def test_login_credenciales_malas_da_401_con_el_mismo_mensaje(
    api_client, create_pg_user, pg_cleanup
):
    user = create_pg_user()
    inactive = create_pg_user(status="inactive")
    unknown_email = _email()
    pg_cleanup.track_login_email(unknown_email)

    responses = [
        _login(api_client, user["email"], "clave-incorrecta-de-prueba"),
        _login(api_client, unknown_email, user["password"]),
        _login(api_client, inactive["email"], inactive["password"]),
    ]
    for response in responses:
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == "Bearer"
        body = response.json()
        assert body["error"] == "Unauthorized"
        assert body["message"] == "Credenciales inválidas."
        assert body["details"] == {"code": "INVALID_CREDENTIALS"}

    sessions = database.fetch_one(
        "SELECT count(*) AS n FROM public.auth_sessions WHERE user_id = ANY(%s::uuid[])",
        ([str(user["id"]), str(inactive["id"])],),
    )
    assert sessions["n"] == 0


def test_login_rechaza_hash_legado_scrypt_v1(api_client, create_pg_user):
    user = create_pg_user()
    database.execute(
        "UPDATE public.users SET password_hash = %s WHERE id = %s",
        ("scrypt-v1$c2FsdA==$aGFzaA==", user["id"]),
    )
    response = _login(api_client, user["email"], user["password"])
    assert response.status_code == 401
    assert response.json()["details"] == {"code": "INVALID_CREDENTIALS"}


def test_login_con_mfa_habilitada_sin_segundo_factor_no_crea_sesion(
    api_client, create_pg_user
):
    """El flujo completo con TOTP y códigos de recuperación está en test_mfa_pg.py."""
    user = create_pg_user(role="administrador")
    database.execute(
        "INSERT INTO public.user_mfa (user_id, encrypted_secret, enabled)"
        " VALUES (%s, %s, true)",
        (user["id"], "secreto-cifrado-sintetico"),
    )
    response = _login(api_client, user["email"], user["password"])
    assert response.status_code == 401
    assert response.json()["details"] == {"code": "MFA_REQUIRED"}
    sessions = database.fetch_one(
        "SELECT count(*) AS n FROM public.auth_sessions WHERE user_id = %s",
        (user["id"],),
    )
    assert sessions["n"] == 0


@pytest.mark.parametrize(
    "body",
    [
        {"email": "a@b.cl", "password": ""},
        {"email": "a@b.cl", "password": "x" * 257},
        {"email": "ab", "password": "clave"},
        {"email": "a@b.cl", "password": "clave", "second_factor": "12345"},
        {"email": "a@b.cl", "password": "clave", "role": "administrador"},
        {"email": "a@b.cl"},
    ],
)
def test_login_valida_el_cuerpo_con_422(api_client, body):
    response = api_client.post("/auth/login", json=body)
    assert response.status_code == 422
    assert response.json()["error"] == "Validation Error"


def test_login_con_bd_caida_da_503(api_client, restore_pg_pool):
    database.init_db_pool(UNREACHABLE_DSN, timeout=1)
    response = _login(api_client, _email(), "una-clave-cualquiera")
    assert response.status_code == 503
    body = response.json()
    assert body["error"] == "ServiceUnavailable"
    assert "postgresql://" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["pragma"] == "no-cache"
    assert response.headers["x-correlation-id"] == body["correlation_id"]


# --- POST /auth/refresh --------------------------------------------------------------


def test_refresh_rota_el_token_y_el_anterior_deja_de_servir(api_client, create_pg_user):
    user = create_pg_user(role="supervisor")
    first = _login(api_client, user["email"], user["password"]).json()
    sid = verify_jwt(first["access_token"])["sid"]
    before = _session_row(sid)

    response = api_client.post(
        "/auth/refresh", json={"refresh_token": first["refresh_token"]}
    )
    assert response.status_code == 200
    _assert_session_headers(response)
    second = response.json()
    _assert_session_body(second, email=user["email"], role="supervisor")
    assert second["refresh_token"] != first["refresh_token"]
    assert verify_jwt(second["access_token"])["sid"] == sid

    after = _session_row(sid)
    assert after["refresh_hash"] == hash_refresh_token(second["refresh_token"])
    assert after["expires_at"] == before["expires_at"]

    reused = api_client.post(
        "/auth/refresh", json={"refresh_token": first["refresh_token"]}
    )
    assert reused.status_code == 401
    assert reused.json()["details"] == {"code": "INVALID_REFRESH_TOKEN"}

    again = api_client.post(
        "/auth/refresh", json={"refresh_token": second["refresh_token"]}
    )
    assert again.status_code == 200


def test_refresh_vencido_inexistente_o_usuario_inactivo_da_401(
    api_client, create_pg_user, create_pg_session
):
    user = create_pg_user()
    expired = create_pg_session(user, ttl_seconds=-60)
    inactive_user = create_pg_user(status="inactive")
    inactive_session = create_pg_session(inactive_user)

    cases = [
        (expired["refresh_token"], "SESSION_EXPIRED"),
        ("token-que-no-existe", "INVALID_REFRESH_TOKEN"),
        (inactive_session["refresh_token"], "INACTIVE_USER"),
    ]
    for token, code in cases:
        response = api_client.post("/auth/refresh", json={"refresh_token": token})
        assert response.status_code == 401
        assert response.json()["details"] == {"code": code}


def test_refresh_valida_el_cuerpo_con_422(api_client):
    assert api_client.post("/auth/refresh", json={}).status_code == 422
    assert (
        api_client.post(
            "/auth/refresh", json={"refresh_token": "x", "extra": 1}
        ).status_code
        == 422
    )


# --- POST /auth/logout ---------------------------------------------------------------


def test_logout_borra_la_sesion_y_el_token_queda_invalido(api_client, create_pg_user):
    user = create_pg_user()
    session = _login(api_client, user["email"], user["password"]).json()
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    sid = verify_jwt(session["access_token"])["sid"]

    response = api_client.post("/auth/logout", headers=headers)
    assert response.status_code == 204
    assert response.content == b""
    assert "content-type" not in response.headers
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-correlation-id"]
    assert _session_row(sid) is None

    me = api_client.get("/auth/me", headers=headers)
    assert me.status_code == 401
    assert me.json()["details"] == {"code": "SESSION_REVOKED"}

    assert api_client.post("/auth/logout", headers=headers).status_code == 401
    refreshed = api_client.post(
        "/auth/refresh", json={"refresh_token": session["refresh_token"]}
    )
    assert refreshed.status_code == 401


def test_logout_solo_cierra_la_sesion_del_token(api_client, create_pg_user):
    user = create_pg_user()
    first = _login(api_client, user["email"], user["password"]).json()
    second = _login(api_client, user["email"], user["password"]).json()

    api_client.post(
        "/auth/logout", headers={"Authorization": f"Bearer {first['access_token']}"}
    )
    me = api_client.get(
        "/auth/me", headers={"Authorization": f"Bearer {second['access_token']}"}
    )
    assert me.status_code == 200


def test_logout_sin_token_o_sin_sesion_da_401(api_client, create_pg_user):
    assert api_client.post("/auth/logout").status_code == 401

    user = create_pg_user()  # token sin `sid`: no pertenece a ninguna sesión
    response = api_client.post("/auth/logout", headers=user["headers"])
    assert response.status_code == 401
    assert response.json()["details"] == {"code": "INVALID_SESSION"}


# --- GET /auth/me --------------------------------------------------------------------


def test_me_devuelve_solo_membresias_efectivas(
    api_client, create_pg_user, create_pg_session, create_pg_organization
):
    user = create_pg_user()
    active_org = create_pg_organization(name="Org Activa Pytest", members=[(user, "admin")])
    create_pg_organization(members=[(user, "member", "inactive")])
    create_pg_organization(status="inactive", members=[(user, "member")])
    session = create_pg_session(user)

    response = api_client.get("/auth/me", headers=session["headers"])
    assert response.status_code == 200
    assert response.headers["x-correlation-id"]
    body = response.json()
    assert body["id"] == str(user["id"])
    assert body["email"] == user["email"]
    assert len(body["memberships"]) == 1
    membership = body["memberships"][0]
    assert set(membership) == {"id", "role", "status", "organization"}
    assert membership["role"] == "admin"
    assert membership["status"] == "active"
    assert membership["organization"] == {
        "id": str(active_org["id"]),
        "name": "Org Activa Pytest",
        "status": "active",
    }


def test_me_sin_membresias_devuelve_lista_vacia(api_client, create_pg_user):
    user = create_pg_user()
    response = api_client.get("/auth/me", headers=user["headers"])
    assert response.status_code == 200
    assert response.json() == {
        "id": str(user["id"]),
        "email": user["email"],
        "memberships": [],
    }


def test_me_rechaza_token_ausente_invalido_o_usuario_inactivo(
    api_client, create_pg_user
):
    assert api_client.get("/auth/me").status_code == 401

    forged = jwt.encode(
        {"sub": str(uuid4()), "iss": "otro", "aud": "otro", "iat": 0, "exp": 1},
        "secreto-ajeno-de-al-menos-32-caracteres",
        algorithm="HS256",
    )
    response = api_client.get("/auth/me", headers={"Authorization": f"Bearer {forged}"})
    assert response.status_code == 401
    assert forged not in response.text

    inactive = create_pg_user(status="inactive")
    response = api_client.get("/auth/me", headers=inactive["headers"])
    assert response.status_code == 401
    assert response.json()["details"] == {"code": "INACTIVE_USER"}


# --- Cabeceras anti-caché también en errores -------------------------------------------


def test_errores_de_auth_salen_con_no_store_y_correlation(
    api_client, create_pg_user, register_user, monkeypatch
):
    user = create_pg_user()
    duplicated = _email()
    assert register_user(email=duplicated).status_code == 201

    session_errors = {
        "register 409": lambda: register_user(email=duplicated),
        "register 422": lambda: register_user(password="corta"),
        "login 401": lambda: _login(api_client, user["email"], "clave-incorrecta"),
        "login 422": lambda: api_client.post("/auth/login", json={"email": "a@b.cl"}),
        "refresh 401": lambda: api_client.post(
            "/auth/refresh", json={"refresh_token": "no-existe"}
        ),
        "refresh 422": lambda: api_client.post("/auth/refresh", json={}),
    }
    other_errors = {
        "logout 401": lambda: api_client.post("/auth/logout"),
        "logout 401 sin sid": lambda: api_client.post(
            "/auth/logout", headers=user["headers"]
        ),
        "me 401": lambda: api_client.get("/auth/me"),
    }
    expected = {
        "register 409": 409,
        "register 422": 422,
        "login 401": 401,
        "login 422": 422,
        "refresh 401": 401,
        "refresh 422": 422,
        "logout 401": 401,
        "logout 401 sin sid": 401,
        "me 401": 401,
    }

    for name, call in {**session_errors, **other_errors}.items():
        response = call()
        assert response.status_code == expected[name], name
        assert response.headers["cache-control"] == "no-store", name
        body = response.json()
        assert set(body) >= {"error", "message", "correlation_id"}, name
        assert response.headers["x-correlation-id"] == body["correlation_id"], name
        if name in session_errors:
            assert response.headers["pragma"] == "no-cache", name

    monkeypatch.setattr(settings, "allow_registration", False)
    forbidden = api_client.post("/auth/register", json={})
    assert forbidden.status_code == 403
    assert forbidden.headers["cache-control"] == "no-store"
    assert forbidden.headers["pragma"] == "no-cache"


def test_401_de_auth_conserva_www_authenticate(api_client):
    response = api_client.post("/auth/refresh", json={"refresh_token": "no-existe"})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["error"] == "Unauthorized"
