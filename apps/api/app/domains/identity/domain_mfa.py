"""Lógica pura de MFA: TOTP (RFC 6238), cifrado del secreto y códigos de recuperación.

Sin acceso a BD ni a FastAPI: se prueba con vectores conocidos.

Decisión de cifrado de `public.user_mfa.encrypted_secret` (ver
`CONTEXTO_MIGRACION_POSTGRES.md`, "Decisión: cifrado del secreto MFA"):

- AES-256-GCM (`cryptography.hazmat.primitives.ciphers.aead.AESGCM`), cifrado
  autenticado: detecta cualquier alteración del valor guardado.
- Clave de 32 bytes en `MFA_ENCRYPTION_KEY` (base64url), distinta por ambiente y
  nunca en el repositorio.
- Nonce aleatorio de 12 bytes por cada cifrado.
- Dato asociado (AAD) = id del usuario: un secreto copiado a la fila de otro usuario
  no se puede descifrar.
- Formato guardado: `v1:<nonce base64url>:<cifrado+tag base64url>`. El prefijo de
  versión permite rotar la clave o el esquema sin ambigüedad.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote, urlencode
from uuid import UUID

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

TOTP_DIGITS = 6
TOTP_PERIOD_SECONDS = 30
TOTP_SECRET_BYTES = 20  # 160 bits, el tamaño recomendado para HMAC-SHA1 (RFC 4226).
TOTP_ALLOWED_DRIFT_STEPS = 1  # Acepta el paso anterior y el siguiente (±30 s).
TOTP_ISSUER = "AquaBloom"

MFA_KEY_BYTES = 32
ENCRYPTION_VERSION = "v1"
NONCE_BYTES = 12
AAD_PREFIX = "aquabloom-sur:user_mfa:"

RECOVERY_CODES_COUNT = 10
RECOVERY_CODE_GROUPS = 4
RECOVERY_CODE_GROUP_LENGTH = 4  # 16 caracteres base32 = 80 bits por código.
RECOVERY_HASH_PREFIX = "aquabloom-sur:recovery:v1:"
_BASE32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


class InvalidMfaKeyError(ValueError):
    """`MFA_ENCRYPTION_KEY` no es base64url de exactamente 32 bytes."""


class UnreadableMfaSecretError(ValueError):
    """El secreto guardado no se puede descifrar (formato, clave o usuario distintos)."""


# --- Codificación ------------------------------------------------------------------


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


# --- Clave de cifrado --------------------------------------------------------------


def load_mfa_key(value: str) -> bytes:
    """Decodifica `MFA_ENCRYPTION_KEY` y exige exactamente 32 bytes (AES-256)."""
    try:
        key = _b64url_decode(value.strip())
    except (binascii.Error, ValueError):
        raise InvalidMfaKeyError("MFA_ENCRYPTION_KEY no es base64url válido.") from None
    if len(key) != MFA_KEY_BYTES:
        raise InvalidMfaKeyError(
            f"MFA_ENCRYPTION_KEY debe decodificar a {MFA_KEY_BYTES} bytes."
        )
    return key


def generate_mfa_key() -> str:
    """Clave nueva en el formato esperado (para documentación y pruebas)."""
    return _b64url_encode(secrets.token_bytes(MFA_KEY_BYTES))


def _aad(user_id: UUID | str) -> bytes:
    return f"{AAD_PREFIX}{user_id}".encode()


def encrypt_totp_secret(secret: str, *, user_id: UUID | str, key: bytes) -> str:
    """Cifra el secreto base32 con AES-256-GCM ligado al usuario."""
    nonce = secrets.token_bytes(NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(nonce, secret.encode("ascii"), _aad(user_id))
    return f"{ENCRYPTION_VERSION}:{_b64url_encode(nonce)}:{_b64url_encode(ciphertext)}"


def decrypt_totp_secret(stored: str, *, user_id: UUID | str, key: bytes) -> str:
    """Descifra `v1:...`. Cualquier falla se informa como `UnreadableMfaSecretError`."""
    try:
        version, nonce_b64, ciphertext_b64 = stored.split(":")
        if version != ENCRYPTION_VERSION:
            raise ValueError("versión no soportada")
        nonce = _b64url_decode(nonce_b64)
        if len(nonce) != NONCE_BYTES:
            raise ValueError("nonce inválido")
        plaintext = AESGCM(key).decrypt(
            nonce, _b64url_decode(ciphertext_b64), _aad(user_id)
        )
        return plaintext.decode("ascii")
    except (ValueError, binascii.Error, InvalidTag, UnicodeDecodeError):
        raise UnreadableMfaSecretError(
            "El secreto MFA guardado no se puede descifrar."
        ) from None


# --- TOTP (RFC 4226 / RFC 6238, HMAC-SHA1, 6 dígitos, 30 s) ------------------------


def generate_totp_secret() -> str:
    """Secreto aleatorio en base32 sin relleno (lo que leen las apps autenticadoras)."""
    return base64.b32encode(secrets.token_bytes(TOTP_SECRET_BYTES)).decode().rstrip("=")


def _secret_bytes(secret: str) -> bytes:
    normalized = secret.strip().replace(" ", "").upper()
    return base64.b32decode(normalized + "=" * (-len(normalized) % 8))


def hotp(secret: str, counter: int, *, digits: int = TOTP_DIGITS) -> str:
    """HOTP de RFC 4226 con truncamiento dinámico."""
    digest = hmac.new(_secret_bytes(secret), struct.pack(">Q", counter), "sha1").digest()
    offset = digest[-1] & 0x0F
    code = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(code % (10**digits)).zfill(digits)


def totp_counter(timestamp: float | None = None) -> int:
    """Paso de tiempo T de RFC 6238 para el instante dado (por defecto, ahora)."""
    now = time.time() if timestamp is None else timestamp
    return int(now // TOTP_PERIOD_SECONDS)


def totp(secret: str, timestamp: float | None = None) -> str:
    return hotp(secret, totp_counter(timestamp))


def is_totp_format(code: str) -> bool:
    """Exactamente seis dígitos ASCII (no acepta dígitos Unicode ni espacios)."""
    return len(code) == TOTP_DIGITS and code.isascii() and code.isdigit()


def match_totp_counter(
    secret: str,
    code: str,
    *,
    last_counter: int,
    timestamp: float | None = None,
) -> int | None:
    """Paso que corresponde al código, o `None`.

    Solo acepta pasos mayores que `last_counter`: así el mismo código (o uno anterior)
    no sirve dos veces.
    """
    if not is_totp_format(code):
        return None
    current = totp_counter(timestamp)
    for counter in range(
        current - TOTP_ALLOWED_DRIFT_STEPS, current + TOTP_ALLOWED_DRIFT_STEPS + 1
    ):
        if counter <= last_counter:
            continue
        if hmac.compare_digest(hotp(secret, counter), code):
            return counter
    return None


def build_provisioning_uri(secret: str, email: str) -> str:
    """`otpauth://totp/AquaBloom:<email>?secret=...&issuer=AquaBloom`."""
    label = f"{TOTP_ISSUER}:{quote(email, safe='')}"
    query = urlencode({"secret": secret, "issuer": TOTP_ISSUER})
    return f"otpauth://totp/{label}?{query}"


# --- Códigos de recuperación -------------------------------------------------------


def generate_recovery_codes(count: int = RECOVERY_CODES_COUNT) -> list[str]:
    """Códigos `XXXX-XXXX-XXXX-XXXX` (base32, 80 bits), únicos dentro del lote."""
    codes: set[str] = set()
    while len(codes) < count:
        raw = "".join(
            secrets.choice(_BASE32_ALPHABET)
            for _ in range(RECOVERY_CODE_GROUPS * RECOVERY_CODE_GROUP_LENGTH)
        )
        codes.add(
            "-".join(
                raw[i : i + RECOVERY_CODE_GROUP_LENGTH]
                for i in range(0, len(raw), RECOVERY_CODE_GROUP_LENGTH)
            )
        )
    return sorted(codes)


def normalize_recovery_code(code: str) -> str:
    """Ignora guiones, espacios y mayúsculas/minúsculas al comparar."""
    return code.replace("-", "").replace(" ", "").strip().upper()


def hash_recovery_code(code: str) -> str:
    """SHA-256 del código normalizado: con 80 bits de azar no hace falta un KDF lento."""
    normalized = normalize_recovery_code(code)
    return hashlib.sha256(f"{RECOVERY_HASH_PREFIX}{normalized}".encode()).hexdigest()
