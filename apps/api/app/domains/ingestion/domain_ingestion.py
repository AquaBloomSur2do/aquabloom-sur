import re

_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")


def sanitize_upload_filename(raw_filename: str | None) -> str:
    """Normaliza el nombre del archivo: sin rutas de sistema operativo ni caracteres
    de control (PostgreSQL rechaza el byte NUL en `text`). Es solo un metadato: el
    archivo se guarda en un `storage_path` que genera el servidor."""
    filename = (raw_filename or "upload").replace("\\", "/").rsplit("/", 1)[-1]
    filename = _CONTROL_CHARACTERS.sub("", filename).strip()
    return filename if filename else "upload"


def verify_idempotency_checksum_match(record: dict, checksum: str) -> bool:
    """Comprueba que un registro recuperado por idempotency_key corresponda al mismo archivo."""
    return str(record.get("checksum")) == checksum
