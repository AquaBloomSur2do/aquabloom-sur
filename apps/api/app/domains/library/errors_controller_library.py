"""Errores de reglas de biblioteca compartidos por sus controladores.

- `rule_error_body`: ejemplo OpenAPI de un error de regla (`responses={...}`).
- `rule_error_response`: traduce `LibraryRuleError` al formato uniforme de error.
"""

from __future__ import annotations

from typing import Any

from fastapi import Request
from fastapi.responses import JSONResponse

from apps.api.app.core.handlers import build_error_response
from apps.api.app.domains.library.access_service_library import LibraryRuleError


def rule_error_body(description: str, code: str) -> dict[str, Any]:
    return {
        "description": description,
        "content": {
            "application/json": {
                "example": {
                    "error": code,
                    "message": description,
                    "correlation_id": "56b61000-9d1e-4c71-af3b-000000000032",
                }
            }
        },
    }


def rule_error_response(request: Request, exc: LibraryRuleError) -> JSONResponse:
    return build_error_response(
        request,
        status_code=exc.status_code,
        error=exc.code,
        message=exc.message,
    )
