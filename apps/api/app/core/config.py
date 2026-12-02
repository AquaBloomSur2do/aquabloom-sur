from __future__ import annotations

import base64
import binascii
import os
import re
import tempfile
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REDACTED_VALUE = "[REDACTED]"
ALLOWED_URL_SCHEMES: frozenset[str] = frozenset({"http", "https"})
STRICT_STARTUP_ENVIRONMENTS: frozenset[str] = frozenset(
    {"staging", "production"}
)
JWT_SECRET_MIN_LENGTH = 32
MFA_ENCRYPTION_KEY_BYTES = 32
MFA_ENCRYPTION_KEY_PATTERN = re.compile(r"[A-Za-z0-9_-]+={0,2}")
SENSITIVE_QUERY_KEYS: frozenset[str] = frozenset(
    {
        "apikey",
        "api_key",
        "key",
        "token",
        "access_token",
        "secret",
        "password",
        "passwd",
        "pwd",
        "auth",
        "authorization",
    }
)
SENSITIVE_ENV_MARKERS: tuple[str, ...] = (
    "KEY",
    "TOKEN",
    "SECRET",
    "PASSWORD",
    "PASSWD",
)
CONTROL_OR_SPACE_RE = re.compile(r"[\s\x00-\x1f\x7f]")
# Sin STORAGE_ROOT (solo fuera de producción) los archivos van a una carpeta temporal.
DEFAULT_LOCAL_STORAGE_DIRNAME = "aquabloom-storage"


@dataclass(frozen=True, slots=True)
class ConfigValidationIssue:
    """Representa una observación de configuración inválida al arranque."""

    variable: str
    reason: str
    sanitized_value: str


class StartupConfigurationError(RuntimeError):
    """Error de arranque con diagnóstico sanitizado y sin credenciales."""

    def __init__(
        self,
        environment: str,
        issues: list[ConfigValidationIssue],
        diagnostic: dict[str, Any],
    ) -> None:
        self.environment = environment
        self.issues = tuple(issues)
        self.diagnostic = diagnostic
        lines = [
            f"Configuración de arranque inválida en ambiente '{environment}':"
        ]
        for issue in self.issues:
            lines.append(
                f"- {issue.variable}: {issue.reason} "
                f"(valor: {issue.sanitized_value})"
            )
        message = "\n".join(lines)
        super().__init__(message)


def redact_sensitive_text(text: str, secret_values: Iterable[str] = ()) -> str:
    """Reemplaza valores sensibles conocidos por `[REDACTED]`."""
    sanitized = text
    candidates = sorted(
        {value for value in secret_values if value and len(value) >= 3},
        key=len,
        reverse=True,
    )
    for secret in candidates:
        sanitized = sanitized.replace(secret, REDACTED_VALUE)
    return sanitized


def sanitize_url_for_diagnostic(
    raw_url: str | None,
    secret_values: Iterable[str] = (),
) -> str:
    """Sanitiza una URL para diagnóstico sin exponer credenciales ni tokens."""
    stripped = (raw_url or "").strip()
    if not stripped:
        return "<vacía>"

    try:
        parsed = urlsplit(stripped)
    except ValueError:
        return "<url-malformada>"

    netloc = parsed.netloc
    if "@" in netloc:
        _, host_part = netloc.rsplit("@", 1)
        netloc = f"{REDACTED_VALUE}@{host_part}"

    sanitized_query = ""
    if parsed.query:
        query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
        redacted_pairs = [
            (
                key,
                REDACTED_VALUE
                if key.lower() in SENSITIVE_QUERY_KEYS
                else redact_sensitive_text(val, secret_values),
            )
            for key, val in query_pairs
        ]
        sanitized_query = "&".join(f"{key}={val}" for key, val in redacted_pairs)

    rebuilt = urlunsplit(
        (parsed.scheme, netloc, parsed.path, sanitized_query, "")
    )
    return redact_sensitive_text(rebuilt, secret_values)


def _find_url_error_reason(value: str) -> str | None:
    """Evalúa una URL no vacía y devuelve la razón de invalidez si existe."""
    if CONTROL_OR_SPACE_RE.search(value):
        return "contiene espacios o caracteres de control no permitidos."

    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        return "formato de URL o puerto inválido."

    scheme = parsed.scheme.lower()
    reason: str | None = None
    if scheme not in ALLOWED_URL_SCHEMES:
        scheme_label = scheme or "ausente"
        reason = (
            f"esquema '{scheme_label}' no permitido; "
            "se requiere 'http' o 'https'."
        )
    elif not parsed.hostname:
        reason = "falta el host en la URL de dependencia."
    elif parsed.username is not None or parsed.password is not None:
        reason = "no debe incluir credenciales embebidas en la URL."
    elif port is not None and not (1 <= port <= 65535):
        reason = "puerto fuera de rango válido (1-65535)."
    return reason


def validate_dependency_url(
    variable: str,
    raw_url: str | None,
    *,
    secret_values: Iterable[str] = (),
) -> ConfigValidationIssue | None:
    """Valida que una URL de dependencia sea HTTP(S) válida y sin credenciales."""
    if raw_url is None or not raw_url.strip():
        return ConfigValidationIssue(
            variable=variable,
            reason=(
                "valor vacío o no definido; "
                "se requiere una URL http/https válida."
            ),
            sanitized_value="<vacía>",
        )

    value = raw_url.strip()
    reason = _find_url_error_reason(value)
    if reason is None:
        return None

    return ConfigValidationIssue(
        variable=variable,
        reason=reason,
        sanitized_value=sanitize_url_for_diagnostic(value, secret_values),
    )


def decode_mfa_encryption_key(raw: str) -> bytes:
    """Decodifica `MFA_ENCRYPTION_KEY` de forma ESTRICTA (única implementación).

    Solo acepta el alfabeto base64url (`A-Z a-z 0-9 - _`) con relleno `=` opcional al
    final y exige exactamente 32 bytes. A diferencia de `urlsafe_b64decode`, no descarta
    en silencio caracteres ajenos: una clave pegada con basura se rechaza.
    """
    value = raw.strip()
    if not MFA_ENCRYPTION_KEY_PATTERN.fullmatch(value):
        raise ValueError("MFA_ENCRYPTION_KEY debe usar solo el alfabeto base64url.")
    unpadded = value.rstrip("=")
    try:
        key = base64.b64decode(
            unpadded + "=" * (-len(unpadded) % 4), altchars=b"-_", validate=True
        )
    except (binascii.Error, ValueError):
        raise ValueError("MFA_ENCRYPTION_KEY no es base64url válido.") from None
    if len(key) != MFA_ENCRYPTION_KEY_BYTES:
        raise ValueError(
            f"MFA_ENCRYPTION_KEY debe decodificar a {MFA_ENCRYPTION_KEY_BYTES} bytes."
        )
    return key


def _collect_secret_values(cfg: Settings) -> list[str]:
    secrets: list[str] = []
    for attr in (
        "database_url",
        "jwt_secret",
        "mfa_encryption_key",
        "supabase_key",
        "supabase_jwt_secret",
        "internal_service_token",
    ):
        secret_obj = getattr(cfg, attr, None)
        if isinstance(secret_obj, SecretStr):
            raw = secret_obj.get_secret_value().strip()
            if raw:
                secrets.append(raw)

    for env_name, env_val in os.environ.items():
        upper_name = env_name.upper()
        if any(marker in upper_name for marker in SENSITIVE_ENV_MARKERS):
            stripped = env_val.strip()
            if stripped:
                secrets.append(stripped)
    return secrets


def build_startup_diagnostic(
    cfg: Settings,
    issues: list[ConfigValidationIssue],
    *,
    secret_values: Iterable[str] = (),
) -> dict[str, Any]:
    """Construye un diagnóstico estructurado sin imprimir credenciales."""

    def _credential_status(secret_obj: SecretStr | None) -> str:
        if secret_obj is None or not secret_obj.get_secret_value().strip():
            return "missing"
        return REDACTED_VALUE

    database_url = (
        cfg.database_url.get_secret_value() if cfg.database_url is not None else None
    )
    dependencies: dict[str, str] = {
        "DATABASE_URL": sanitize_url_for_diagnostic(database_url, secret_values),
        "SATELLITE_SERVICE_URL": sanitize_url_for_diagnostic(
            cfg.satellite_service_url, secret_values
        ),
        "SCIENTIFIC_SERVICE_URL": sanitize_url_for_diagnostic(
            cfg.scientific_service_url, secret_values
        ),
    }
    if cfg.core_api_url is not None:
        dependencies["CORE_API_URL"] = sanitize_url_for_diagnostic(
            cfg.core_api_url, secret_values
        )
    if cfg.supabase_url is not None:
        dependencies["SUPABASE_URL"] = sanitize_url_for_diagnostic(
            cfg.supabase_url, secret_values
        )

    return {
        "environment": cfg.environment,
        "status": "invalid" if issues else "ok",
        "dependencies": dependencies,
        "credentials": {
            "DATABASE_URL": _credential_status(cfg.database_url),
            "JWT_SECRET": _credential_status(cfg.jwt_secret),
            "SUPABASE_KEY": _credential_status(cfg.supabase_key),
            "SUPABASE_JWT_SECRET": _credential_status(cfg.supabase_jwt_secret),
            "INTERNAL_SERVICE_TOKEN": _credential_status(
                cfg.internal_service_token
            ),
        },
        "errors": [
            {
                "variable": issue.variable,
                "reason": issue.reason,
                "value": issue.sanitized_value,
            }
            for issue in issues
        ],
    }


def _validate_gateway_limits(
    cfg: Settings,
    issues: list[ConfigValidationIssue],
) -> None:
    if cfg.gateway_upstream_timeout_seconds <= 0:
        issues.append(
            ConfigValidationIssue(
                variable="GATEWAY_UPSTREAM_TIMEOUT_SECONDS",
                reason="debe ser mayor a 0 segundos.",
                sanitized_value=str(cfg.gateway_upstream_timeout_seconds),
            )
        )
    if cfg.gateway_connect_timeout_seconds <= 0:
        issues.append(
            ConfigValidationIssue(
                variable="GATEWAY_CONNECT_TIMEOUT_SECONDS",
                reason="debe ser mayor a 0 segundos.",
                sanitized_value=str(cfg.gateway_connect_timeout_seconds),
            )
        )
    elif (
        cfg.gateway_upstream_timeout_seconds > 0
        and cfg.gateway_connect_timeout_seconds
        > cfg.gateway_upstream_timeout_seconds
    ):
        issues.append(
            ConfigValidationIssue(
                variable="GATEWAY_CONNECT_TIMEOUT_SECONDS",
                reason="no puede exceder GATEWAY_UPSTREAM_TIMEOUT_SECONDS.",
                sanitized_value=str(cfg.gateway_connect_timeout_seconds),
            )
        )
    if cfg.gateway_max_request_body_bytes <= 0:
        issues.append(
            ConfigValidationIssue(
                variable="GATEWAY_MAX_REQUEST_BODY_BYTES",
                reason="debe ser mayor a 0 bytes.",
                sanitized_value=str(cfg.gateway_max_request_body_bytes),
            )
        )


def _probe_writable_directory(path: Path) -> None:
    """Crea la carpeta si falta y verifica que se pueda escribir en ella (`OSError` si no)."""
    path.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=path):
        pass


def _validate_storage(
    cfg: Settings,
    issues: list[ConfigValidationIssue],
) -> None:
    """`STORAGE_ROOT` (volumen persistente) y la carpeta temporal de las subidas.

    - Producción: `STORAGE_ROOT` es obligatoria, absoluta y escribible.
    - Staging: si se define, debe cumplir lo mismo.
    - Producción: debe existir una carpeta temporal escribible (`TMPDIR`). Con la raíz
      de solo lectura de Kubero, Starlette no puede volcar las partes multipart a
      `/tmp`; si `TMPDIR` apunta a una carpeta que aún no existe dentro del volumen,
      se crea aquí.
    """
    is_production = cfg.environment.strip().lower() == "production"
    raw_root = (cfg.storage_root or "").strip()
    if not raw_root:
        if is_production:
            issues.append(
                ConfigValidationIssue(
                    variable="STORAGE_ROOT",
                    reason="carpeta de almacenamiento obligatoria no definida.",
                    sanitized_value="",
                )
            )
    else:
        root = Path(raw_root).expanduser()
        if not root.is_absolute():
            issues.append(
                ConfigValidationIssue(
                    variable="STORAGE_ROOT",
                    reason="debe ser una ruta absoluta.",
                    sanitized_value=raw_root,
                )
            )
        else:
            try:
                _probe_writable_directory(root)
            except OSError:
                issues.append(
                    ConfigValidationIssue(
                        variable="STORAGE_ROOT",
                        reason="no es una carpeta escribible.",
                        sanitized_value=raw_root,
                    )
                )

    if not is_production:
        return
    raw_tmpdir = os.environ.get("TMPDIR", "").strip()
    try:
        if raw_tmpdir:
            Path(raw_tmpdir).mkdir(parents=True, exist_ok=True)
            tempfile.tempdir = None  # recalcula la carpeta temporal con TMPDIR ya creada
        with tempfile.TemporaryFile():
            pass
    except OSError:
        issues.append(
            ConfigValidationIssue(
                variable="TMPDIR",
                reason=(
                    "no hay una carpeta temporal escribible para las subidas "
                    "(definir TMPDIR dentro del volumen, p. ej. /app/data/tmp)."
                ),
                sanitized_value=raw_tmpdir,
            )
        )


def validate_startup_configuration(cfg: Settings) -> dict[str, Any]:
    """Valida la configuración de dependencias y credenciales al arrancar."""
    secret_values = _collect_secret_values(cfg)
    issues: list[ConfigValidationIssue] = []

    url_checks: list[tuple[str, str | None]] = [
        ("SATELLITE_SERVICE_URL", cfg.satellite_service_url),
        ("SCIENTIFIC_SERVICE_URL", cfg.scientific_service_url),
    ]
    if cfg.core_api_url is not None:
        url_checks.append(("CORE_API_URL", cfg.core_api_url))
    if cfg.supabase_url is not None:
        url_checks.append(("SUPABASE_URL", cfg.supabase_url))

    for env_var, raw_url in url_checks:
        issue = validate_dependency_url(
            env_var,
            raw_url,
            secret_values=secret_values,
        )
        if issue is not None:
            issues.append(issue)

    if cfg.database_url is None or not cfg.database_url.get_secret_value().strip():
        issues.append(
            ConfigValidationIssue(
                variable="DATABASE_URL",
                reason="conexión PostgreSQL obligatoria no definida.",
                sanitized_value=REDACTED_VALUE,
            )
        )

    optional_secrets: tuple[tuple[str, SecretStr | None, str], ...] = (
        (
            "SUPABASE_KEY",
            cfg.supabase_key,
            "credencial legada definida pero vacía.",
        ),
        (
            "INTERNAL_SERVICE_TOKEN",
            cfg.internal_service_token,
            "token interno definido pero vacío.",
        ),
        (
            "SUPABASE_JWT_SECRET",
            cfg.supabase_jwt_secret,
            "secreto JWT definido pero vacío.",
        ),
        (
            "COPERNICUS_CLIENT_ID",
            cfg.copernicus_client_id,
            "cliente OAuth de Copernicus definido pero vacío.",
        ),
        (
            "COPERNICUS_CLIENT_SECRET",
            cfg.copernicus_client_secret,
            "secreto OAuth de Copernicus definido pero vacío.",
        ),
    )
    for var_name, secret_obj, reason in optional_secrets:
        if secret_obj is not None and not secret_obj.get_secret_value().strip():
            issues.append(
                ConfigValidationIssue(
                    variable=var_name,
                    reason=reason,
                    sanitized_value=REDACTED_VALUE,
                )
            )

    _validate_gateway_limits(cfg, issues)
    _validate_storage(cfg, issues)

    diagnostic = build_startup_diagnostic(
        cfg,
        issues,
        secret_values=secret_values,
    )
    if issues:
        raise StartupConfigurationError(
            environment=cfg.environment,
            issues=issues,
            diagnostic=diagnostic,
        )
    return diagnostic


class Settings(BaseSettings):
    environment: str = "development"
    cors_origins: str = "http://localhost:5173"
    core_api_url: str | None = None
    satellite_service_url: str = "http://satellite:8000"
    scientific_service_url: str = "http://scientific:8000"
    internal_service_token: SecretStr | None = None
    git_sha: str | None = None
    app_version: str | None = None
    library_module_enabled: bool = False
    app_revision: str = Field(
        default="",
        validation_alias=AliasChoices("APP_REVISION", "GIT_SHA"),
    )
    gateway_upstream_timeout_seconds: float = 10.0
    gateway_connect_timeout_seconds: float = 3.0
    gateway_max_request_body_bytes: int = 10 * 1024 * 1024

    # PostgreSQL + PostGIS propio y JWT propio (RNF-03: solo desde el entorno).
    database_url: SecretStr | None = None
    jwt_secret: SecretStr
    jwt_issuer: str = "aquabloom-sur"
    jwt_audience: str = "aquabloom-api"
    access_token_ttl_seconds: int = 1200
    refresh_token_ttl_seconds: int = 604800
    # Seguro por defecto: el registro público solo se abre con ALLOW_REGISTRATION=true.
    allow_registration: bool = False
    # Clave AES-256-GCM (base64url de 32 bytes) que cifra `user_mfa.encrypted_secret`.
    # Opcional: sin ella, los endpoints MFA y el login de cuentas con MFA responden 503.
    mfa_encryption_key: SecretStr | None = None
    # Carpeta de archivos importados (`core/file_storage.py`). En Kubero apunta al
    # volumen persistente (`/app/data`). Obligatoria en producción; fuera de ella, si
    # falta, se usa `<carpeta temporal del sistema>/aquabloom-storage`.
    storage_root: str | None = None

    # Adquisición Sentinel-2 desde Copernicus Data Space (worker satelital y vista
    # previa). Las credenciales OAuth son del cliente CDSE del proyecto: solo desde el
    # entorno (Kubero), nunca en el repositorio ni en la web.
    satellite_acquisition_enabled: bool = False
    satellite_preview_enabled: bool = False
    copernicus_client_id: SecretStr | None = None
    copernicus_client_secret: SecretStr | None = None

    # Legado Supabase: opcional y sin uso en el núcleo; se elimina al terminar Tanda 1.
    supabase_url: str | None = None
    supabase_key: SecretStr | None = None
    supabase_jwt_secret: SecretStr | None = None

    model_config = SettingsConfigDict(
        env_file=(".env", "apps/api/.env", "../../.env"),
        extra="ignore",
    )

    @field_validator("jwt_secret")
    @classmethod
    def _validate_jwt_secret(cls, value: SecretStr) -> SecretStr:
        if len(value.get_secret_value().strip()) < JWT_SECRET_MIN_LENGTH:
            raise ValueError(
                f"JWT_SECRET debe tener al menos {JWT_SECRET_MIN_LENGTH} caracteres."
            )
        return value

    @field_validator("mfa_encryption_key")
    @classmethod
    def _validate_mfa_encryption_key(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None or not value.get_secret_value().strip():
            return None
        decode_mfa_encryption_key(value.get_secret_value())
        return value

    @field_validator("access_token_ttl_seconds", "refresh_token_ttl_seconds")
    @classmethod
    def _validate_positive_ttl(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("la duración del token debe ser mayor a 0 segundos.")
        return value

    def model_post_init(self, _context: Any) -> None:
        if self.environment.strip().lower() in STRICT_STARTUP_ENVIRONMENTS:
            validate_startup_configuration(self)

    @property
    def cors_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",")]

    @property
    def resolved_storage_root(self) -> Path:
        """Raíz efectiva del almacenamiento de archivos (ver `storage_root`)."""
        raw_root = (self.storage_root or "").strip()
        if raw_root:
            return Path(raw_root).expanduser()
        return Path(tempfile.gettempdir()) / DEFAULT_LOCAL_STORAGE_DIRNAME

    @property
    def deployed_commit(self) -> str:
        """Resuelve el commit o versión desplegada desde Settings."""
        for candidate in (self.app_revision, self.git_sha, self.app_version):
            if candidate is not None and candidate.strip():
                return candidate.strip()
        return "unknown"


settings = Settings()
