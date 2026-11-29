MAX_LIBRARY_FILE_BYTES: int = 10 * 1024 * 1024

ALLOWED_LIBRARY_EXTENSIONS: dict[str, set[str]] = {
    ".csv": {"text/csv", "application/csv", "text/plain"},
    ".pdf": {"application/pdf"},
    ".json": {"application/json", "text/plain"},
}


class LibraryFileValidationError(Exception):
    """Error de validación de archivo para la biblioteca."""

    def __init__(self, status_code: int, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def normalize_library_filename(raw_filename: str | None) -> str:
    """Extrae el nombre base del archivo sin rutas de directorio."""
    cleaned = (raw_filename or "").replace("\\", "/").rsplit("/", 1)[-1].strip()
    return cleaned


def extract_file_extension(filename: str) -> str:
    """Retorna la extensión en minúsculas si existe un nombre base válido."""
    if not filename or filename.startswith(".") and filename.count(".") == 1:
        return ""
    dot_index = filename.rfind(".")
    if dot_index <= 0:
        return ""
    return filename[dot_index:].lower()


def validate_library_upload(
    *,
    filename: str | None,
    content_type: str | None,
    size_bytes: int,
    max_bytes: int = MAX_LIBRARY_FILE_BYTES,
) -> tuple[str, str, str]:
    """Valida nombre, extensión, MIME y tamaño del archivo antes de subirlo."""
    safe_name = normalize_library_filename(filename)
    if not safe_name:
        raise LibraryFileValidationError(
            422,
            "Debe indicar un nombre de archivo válido para la biblioteca.",
        )

    extension = extract_file_extension(safe_name)
    allowed_mimes = ALLOWED_LIBRARY_EXTENSIONS.get(extension)
    if allowed_mimes is None:
        allowed_list = ", ".join(sorted(ALLOWED_LIBRARY_EXTENSIONS.keys()))
        raise LibraryFileValidationError(
            422,
            f"Extensión de archivo no permitida ('{extension or 'sin extensión'}'). "
            f"Extensiones permitidas: {allowed_list}.",
        )

    normalized_mime = (
        (content_type or "").split(";", 1)[0].strip().lower()
    )
    if normalized_mime and normalized_mime not in allowed_mimes:
        raise LibraryFileValidationError(
            422,
            f"Tipo de contenido MIME no permitido ('{normalized_mime}') "
            f"para la extensión '{extension}'.",
        )

    if size_bytes <= 0:
        raise LibraryFileValidationError(
            422,
            "El archivo de biblioteca está vacío y no puede cargarse.",
        )

    if size_bytes > max_bytes:
        raise LibraryFileValidationError(
            413,
            f"El archivo excede el tamaño máximo permitido de {max_bytes} bytes.",
        )

    resolved_mime = normalized_mime or next(iter(sorted(allowed_mimes)))
    return safe_name, extension, resolved_mime
