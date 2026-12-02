"""Archivo de una versión de biblioteca (`PUT`/`GET`/`DELETE .../file`).

- Los bytes se guardan en `library.files.content` (no en disco): `.md` o `.txt`
  UTF-8 de 1 B a 1 MiB, con `content_type` fijo `text/plain; charset=utf-8`.
- `PUT` y `DELETE`: propietario con permiso de autor (403), versión visible (404),
  estado `draft`/`rejected` y `expected_revision` vigente (409). Cada cambio suma 1 a la
  revisión y escribe su evento en `library.audit` en la misma transacción.
- `PUT` también limita los bytes de archivos por propietario y organización (409).
- `GET`: visibilidad de biblioteca (404) y verificación de tamaño y SHA-256 antes de
  entregar los bytes (409 si no coinciden).
"""

from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

from apps.api.app.core.database import get_db_connection
from apps.api.app.domains.library import access_service_library as access
from apps.api.app.domains.library import files_model_library as model
from apps.api.app.domains.library import resources_model_library as resources_model
from apps.api.app.domains.library import versions_model_library as versions_model
from apps.api.app.domains.library.resources_service_library import to_version_output

MAX_FILE_BYTES = 1024 * 1024
# Cuota propia (el contrato fija un 409 por cuota sin publicar el valor).
MAX_OWNER_FILE_BYTES = 50 * MAX_FILE_BYTES
MAX_FILENAME_LENGTH = 80
ALLOWED_MEDIA_TYPES = frozenset(
    {"application/octet-stream", "text/plain", "text/markdown"}
)
ALLOWED_EXTENSIONS = (".md", ".txt")
EDITABLE_STATUSES = frozenset({"draft", "rejected"})

FILE_UPLOADED_ACTION = "file_uploaded"
FILE_DELETED_ACTION = "file_deleted"


class FileIntegrityError(Exception):
    """El contenido guardado no coincide con su tamaño o SHA-256 (409)."""


@dataclass(frozen=True, slots=True)
class FileDownload:
    filename: str
    content: bytes
    checksum: str


def media_type_of(content_type: str | None) -> str:
    """Tipo MIME sin parámetros, en minúsculas (`text/markdown; charset=utf-8`)."""
    return (content_type or "").split(";", 1)[0].strip().lower()


def validate_filename(raw: str) -> str:
    """Nombre base `.md`/`.txt` de 1 a 80 caracteres, sin rutas ni caracteres de control."""
    name = unicodedata.normalize("NFC", raw.strip())
    if not 1 <= len(name) <= MAX_FILENAME_LENGTH:
        raise access.LibraryInvalidRequestError(
            f"El nombre del archivo debe tener entre 1 y {MAX_FILENAME_LENGTH} caracteres."
        )
    if (
        name.startswith(".")
        or any(char in name for char in '/\\"')
        or any(unicodedata.category(char).startswith("C") for char in name)
    ):
        raise access.LibraryInvalidRequestError(
            "El nombre del archivo no puede incluir rutas, comillas ni caracteres de control."
        )
    if not name.lower().endswith(ALLOWED_EXTENSIONS) or name.rsplit(".", 1)[0] == "":
        raise access.LibraryInvalidRequestError("El archivo debe ser .md o .txt.")
    return name


def validate_text(content: bytes) -> None:
    """Texto UTF-8 válido y sin bytes nulos (400)."""
    if not content:
        raise access.LibraryInvalidRequestError("El archivo está vacío.")
    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError:
        raise access.LibraryInvalidRequestError(
            "El archivo debe estar codificado en UTF-8."
        ) from None
    if "\x00" in text:
        raise access.LibraryInvalidRequestError(
            "El archivo no puede contener caracteres nulos."
        )


def _lock_editable_version(
    connection: Any,
    actor: access.LibraryActor,
    *,
    resource_id: UUID,
    version_id: UUID,
    expected_revision: int,
) -> dict[str, Any]:
    locked = versions_model.lock_version_for_update(
        connection, resource_id=resource_id, version_id=version_id
    )
    if locked is None or not access.can_read_version(
        actor, access.VersionAccess.from_row(locked)
    ):
        raise access.LibraryNotFoundError(
            "La versión no existe o no tienes acceso a ella."
        )
    if UUID(str(locked["owner_id"])) != actor.user_id or not access.can_author(
        actor, locked["organization_id"]
    ):
        raise access.LibraryForbiddenError(
            "Solo el propietario con permiso de autor de biblioteca puede cambiar el "
            "archivo de esta versión."
        )
    if locked["status"] not in EDITABLE_STATUSES:
        raise access.LibraryConflictError(
            "Solo se puede cambiar el archivo de versiones en estado draft o rejected."
        )
    if int(locked["revision"]) != expected_revision:
        raise access.LibraryConflictError(
            "La revisión de la versión cambió respecto a expected_revision."
        )
    return locked


def _audit(
    connection: Any,
    locked: Mapping[str, Any],
    *,
    actor: access.LibraryActor,
    action: str,
    correlation_id: str,
) -> None:
    resources_model.insert_audit_event(
        connection,
        event_id=uuid4(),
        organization_id=locked["organization_id"],
        resource_id=locked["resource_id"],
        version_id=locked["id"],
        actor_id=actor.user_id,
        action=action,
        correlation_id=access.audit_correlation_uuid(correlation_id),
    )


def upload_file(
    resource_id: UUID,
    version_id: UUID,
    *,
    filename: str,
    content: bytes,
    expected_revision: int,
    principal: Mapping[str, Any],
    correlation_id: str,
) -> dict[str, Any]:
    """Crea o reemplaza el archivo (ya validado: nombre, tamaño y UTF-8)."""
    actor = access.load_actor(principal)
    access.consume_library_write_attempt(actor.user_id)
    checksum = hashlib.sha256(content).hexdigest()
    with get_db_connection() as connection:
        locked = _lock_editable_version(
            connection,
            actor,
            resource_id=resource_id,
            version_id=version_id,
            expected_revision=expected_revision,
        )
        # La cuota es por propietario y organización: se serializan sus subidas para
        # que dos versiones distintas no la pasen a la vez.
        model.lock_owner_files(
            connection,
            organization_id=locked["organization_id"],
            owner_id=locked["owner_id"],
        )
        used = model.owner_file_bytes(
            connection,
            organization_id=locked["organization_id"],
            owner_id=locked["owner_id"],
            exclude_version_id=version_id,
        )
        if used + len(content) > MAX_OWNER_FILE_BYTES:
            raise access.LibraryConflictError(
                "Se alcanzó la cuota de archivos de biblioteca de esta organización."
            )
        model.upsert_file(
            connection,
            version_id=version_id,
            filename=filename,
            checksum=checksum,
            content=content,
        )
        model.bump_revision(connection, version_id)
        _audit(
            connection,
            locked,
            actor=actor,
            action=FILE_UPLOADED_ACTION,
            correlation_id=correlation_id,
        )
        row = resources_model.get_version_output(connection, version_id)
    return to_version_output(row)


def download_file(
    resource_id: UUID, version_id: UUID, *, principal: Mapping[str, Any]
) -> FileDownload:
    """Bytes del archivo si la versión es visible, tras verificar tamaño y SHA-256."""
    actor = access.load_actor(principal)
    with get_db_connection() as connection:
        version = resources_model.get_version_output(connection, version_id)
        if (
            version is None
            or UUID(str(version["resource_id"])) != resource_id
            or not access.can_read_version(
                actor, access.VersionAccess.from_row(version)
            )
        ):
            raise access.LibraryNotFoundError(
                "La versión no existe o no tienes acceso a ella."
            )
        stored = model.get_file(connection, version_id)
    if stored is None:
        raise access.LibraryNotFoundError("La versión no tiene archivo.")
    content = bytes(stored["content"])
    if (
        len(content) != stored["size"]
        or hashlib.sha256(content).hexdigest() != stored["checksum"]
    ):
        raise FileIntegrityError(str(version_id))
    return FileDownload(
        filename=stored["filename"], content=content, checksum=stored["checksum"]
    )


def delete_file(
    resource_id: UUID,
    version_id: UUID,
    *,
    expected_revision: int,
    principal: Mapping[str, Any],
    correlation_id: str,
) -> None:
    """Borra el archivo de una versión editable y suma 1 a su revisión."""
    actor = access.load_actor(principal)
    access.consume_library_write_attempt(actor.user_id)
    with get_db_connection() as connection:
        locked = _lock_editable_version(
            connection,
            actor,
            resource_id=resource_id,
            version_id=version_id,
            expected_revision=expected_revision,
        )
        if not model.delete_file(connection, version_id):
            raise access.LibraryNotFoundError("La versión no tiene archivo.")
        model.bump_revision(connection, version_id)
        _audit(
            connection,
            locked,
            actor=actor,
            action=FILE_DELETED_ACTION,
            correlation_id=correlation_id,
        )
