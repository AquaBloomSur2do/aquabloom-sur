from typing import Any

LIBRARY_STORAGE_BUCKET: str = "library"


class LibraryStorageError(Exception):
    """Error al interactuar con el almacenamiento de archivos de biblioteca."""


def upload_library_file_to_storage(
    client: Any,
    *,
    storage_path: str,
    content: bytes,
    content_type: str,
    bucket: str = LIBRARY_STORAGE_BUCKET,
) -> dict[str, Any]:
    """Sube un archivo validado al bucket de biblioteca en Supabase Storage."""
    try:
        storage_api = client.storage.from_(bucket)
        result = storage_api.upload(
            path=storage_path,
            file=content,
            file_options={"content-type": content_type, "upsert": "false"},
        )
    except Exception as exc:
        raise LibraryStorageError(
            "No fue posible almacenar el archivo en el servicio de Storage."
        ) from exc

    return {
        "bucket": bucket,
        "storage_path": storage_path,
        "response": result,
    }
