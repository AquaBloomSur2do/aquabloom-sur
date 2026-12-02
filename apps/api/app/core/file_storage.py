"""Almacenamiento de archivos en disco (volumen persistente en Kubero).

Lo usan las importaciones (`POST /api/v1/imports`), el CSV que genera y entrega el
dominio de muestras y, en la Tanda 4, los artefactos de modelos.

- **Raíz:** `settings.resolved_storage_root` (`STORAGE_ROOT`). En Kubero es el
  volumen montado en `/app/data`; la API no arranca en producción sin ella.
- **`storage_path` lo genera el servidor** (`<prefijo>/<AAAA>/<MM>/<uuid4>`, relativo a
  la raíz). Nunca se arma con el nombre de archivo que envía el cliente, así que no
  hay *path traversal*; `resolve_storage_path` rechaza igual cualquier ruta que salga
  de la raíz.
- **Memoria acotada:** todo se copia por bloques de 1 MiB, nunca con los bytes
  completos en memoria. Se escribe primero en un temporal de la carpeta de destino y
  se publica con `os.replace` (atómico): un lector nunca ve un archivo a medias.
- **`stage_import(upload)`:** lee una subida multipart por bloques hacia un temporal
  dentro de la raíz, calcula el SHA-256 durante la lectura y corta apenas se supera
  el máximo. Es reutilizable por cualquier endpoint que reciba archivos.

Las funciones de disco son síncronas: desde código asíncrono se llaman con
`run_in_threadpool`.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import tempfile
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, Protocol
from uuid import uuid4

from starlette.concurrency import run_in_threadpool

from apps.api.app.core.config import settings

CHUNK_SIZE = 1024 * 1024  # 1 MiB
MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MiB (contrato de POST /api/v1/imports)
_PREFIX_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_SEGMENT_PATTERN = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,127}")
_PARTIAL_PREFIX = ".partial-"


class InvalidStoragePathError(ValueError):
    """La ruta no es un `storage_path` válido dentro de la raíz de almacenamiento."""


class EmptyUploadError(ValueError):
    """La subida no trae bytes (el endpoint responde 400)."""


class UploadTooLargeError(ValueError):
    """La subida supera el máximo permitido (el endpoint responde 413)."""

    def __init__(self, max_bytes: int) -> None:
        super().__init__(f"El archivo supera el máximo de {max_bytes} bytes.")
        self.max_bytes = max_bytes


class StorageIntegrityError(RuntimeError):
    """Lo escrito en disco no coincide con lo leído de la subida."""


class AsyncReadable(Protocol):
    """Lo mínimo de `UploadFile` que necesita `stage_import`."""

    async def read(self, size: int = -1) -> bytes: ...


@dataclass(frozen=True, slots=True)
class StoredFile:
    """Archivo ya publicado en el almacenamiento."""

    storage_path: str
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class StagedUpload:
    """Subida ya volcada a un temporal, posicionado al inicio y listo para leer."""

    file: BinaryIO
    size: int
    sha256: str


def get_storage_root() -> Path:
    """Raíz absoluta del almacenamiento (`STORAGE_ROOT`), normalizada sin tocar el disco."""
    return Path(os.path.abspath(settings.resolved_storage_root))


def new_storage_path(prefix: str = "imports", *, now: datetime | None = None) -> str:
    """Ruta nueva generada por el servidor: `<prefijo>/<AAAA>/<MM>/<uuid4>`."""
    if not _PREFIX_PATTERN.fullmatch(prefix):
        raise InvalidStoragePathError(
            "El prefijo solo admite minúsculas, dígitos, '-' y '_'."
        )
    moment = now or datetime.now(UTC)
    return f"{prefix}/{moment:%Y}/{moment:%m}/{uuid4()}"


def resolve_storage_path(storage_path: str) -> Path:
    """Ruta absoluta de un `storage_path`, sin permitir salir de la raíz.

    Cada segmento debe pasar una lista blanca (`[A-Za-z0-9_-][A-Za-z0-9._-]*`): así
    se descartan `..`, `.`, rutas absolutas, unidades de Windows (`C:`), barras
    invertidas y archivos ocultos, sin depender de `Path.resolve()`.
    """
    if not isinstance(storage_path, str) or not storage_path:
        raise InvalidStoragePathError("Ruta de almacenamiento inválida.")
    parts = storage_path.split("/")
    if not all(_SEGMENT_PATTERN.fullmatch(part) for part in parts):
        raise InvalidStoragePathError("Ruta de almacenamiento inválida.")
    root = get_storage_root()
    candidate = root.joinpath(*parts)
    if not candidate.is_relative_to(root) or candidate == root:
        raise InvalidStoragePathError("Ruta de almacenamiento inválida.")
    return candidate


def save_stream(stream: BinaryIO, *, prefix: str = "imports") -> StoredFile:
    """Copia un stream por bloques a una ruta nueva y devuelve su SHA-256 y tamaño."""
    storage_path = new_storage_path(prefix)
    target = resolve_storage_path(storage_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    size = 0
    fd, partial_name = tempfile.mkstemp(dir=target.parent, prefix=_PARTIAL_PREFIX)
    try:
        with os.fdopen(fd, "wb") as output:
            while chunk := stream.read(CHUNK_SIZE):
                output.write(chunk)
                digest.update(chunk)
                size += len(chunk)
            output.flush()
            os.fsync(output.fileno())
        os.replace(partial_name, target)
    except BaseException:
        Path(partial_name).unlink(missing_ok=True)
        raise
    return StoredFile(storage_path=storage_path, sha256=digest.hexdigest(), size=size)


def save_bytes(data: bytes, *, prefix: str = "imports") -> StoredFile:
    """Atajo para contenido ya generado en memoria (p. ej. un CSV chico)."""
    return save_stream(io.BytesIO(data), prefix=prefix)


@contextmanager
def open_file(storage_path: str) -> Iterator[BinaryIO]:
    """Abre un archivo guardado en modo lectura binaria (`FileNotFoundError` si no está)."""
    with resolve_storage_path(storage_path).open("rb") as handle:
        yield handle


def file_sha256(storage_path: str) -> str:
    """SHA-256 de un archivo guardado, leído por bloques."""
    digest = hashlib.sha256()
    with open_file(storage_path) as handle:
        while chunk := handle.read(CHUNK_SIZE):
            digest.update(chunk)
    return digest.hexdigest()


def delete_file(storage_path: str) -> bool:
    """Borra SOLO ese archivo. Devuelve `False` si ya no existía."""
    try:
        resolve_storage_path(storage_path).unlink()
    except FileNotFoundError:
        return False
    return True


@asynccontextmanager
async def stage_import(
    upload: AsyncReadable,
    *,
    max_bytes: int = MAX_UPLOAD_BYTES,
    chunk_size: int = CHUNK_SIZE,
) -> AsyncIterator[StagedUpload]:
    """Vuelca una subida a un temporal de la raíz, por bloques y con SHA-256.

    - Lee bloques de `chunk_size` (1 MiB) y los escribe con `run_in_threadpool`.
    - Corta con `UploadTooLargeError` apenas se superan `max_bytes`, y con
      `EmptyUploadError` si no llegó ningún byte.
    - El temporal se borra siempre al salir del bloque `async with`.
    """
    root = get_storage_root()
    await run_in_threadpool(root.mkdir, parents=True, exist_ok=True)
    staged = await run_in_threadpool(tempfile.TemporaryFile, dir=root)
    try:
        digest = hashlib.sha256()
        size = 0
        while chunk := await upload.read(chunk_size):
            size += len(chunk)
            if size > max_bytes:
                raise UploadTooLargeError(max_bytes)
            digest.update(chunk)
            await run_in_threadpool(staged.write, chunk)
        if size == 0:
            raise EmptyUploadError("El archivo de importación está vacío.")
        await run_in_threadpool(staged.flush)
        await run_in_threadpool(staged.seek, 0)
        yield StagedUpload(file=staged, size=size, sha256=digest.hexdigest())
    finally:
        await run_in_threadpool(staged.close)
