import logging
from typing import NoReturn

from fastapi import HTTPException, status

try:
    from postgrest.exceptions import APIError
except (ImportError, ModuleNotFoundError):
    try:
        from supabase.lib.client_options import APIError
    except (ImportError, ModuleNotFoundError):

        class APIError(Exception):
            code: str = "500"

            def __init__(self, error: object = None):
                super().__init__(error)
                if isinstance(error, dict):
                    self.code = str(error.get("code", self.code))


logger = logging.getLogger(__name__)


def raise_database_error(exc: Exception) -> NoReturn:
    error_code = getattr(exc, "code", None)
    if str(error_code) == "23505":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="La decisión entra en conflicto con un registro existente.",
        ) from exc
    if str(error_code) == "23503":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No existe la pertenencia de escena o el dataset relacionado.",
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="No se pudo completar la operación de revisión del dataset.",
    ) from exc


def execute_database_query(query):
    try:
        return query.execute()
    except APIError as exc:
        raise_database_error(exc)
    except Exception as exc:  # noqa: BLE001
        raise_database_error(exc)


def fetch_rows(query) -> list[dict]:
    response = execute_database_query(query)
    return response.data or []
