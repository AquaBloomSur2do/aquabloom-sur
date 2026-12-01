"""Endpoints `POST /auth/mfa/enroll` y `POST /auth/mfa/confirm` (contrato: Autenticación y MFA).

Usa `NoStoreAuthRoute`: toda respuesta, también los errores, sale con
`Cache-Control: no-store`, y `confirm` además con `Pragma: no-cache`.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from apps.api.app.core.auth import get_current_user
from apps.api.app.core.security_guards import require_recent_session
from apps.api.app.domains.identity import service_auth, service_mfa
from apps.api.app.domains.identity.controller_auth import (
    MFA_NOT_CONFIGURED_DETAIL,
    NoStoreAuthRoute,
)
from apps.api.app.domains.identity.schemas_mfa import (
    ConfirmationInput,
    MfaEnrollmentResponse,
    MfaSessionResponse,
)

router = APIRouter(prefix="/auth/mfa", tags=["Auth"], route_class=NoStoreAuthRoute)


def _not_configured() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=MFA_NOT_CONFIGURED_DETAIL,
    )


@router.post("/enroll", response_model=MfaEnrollmentResponse)
def enroll(
    current_user: dict = Depends(require_recent_session()),  # noqa: B008
) -> dict[str, Any]:
    try:
        return service_mfa.enroll(current_user)
    except service_mfa.MfaNotConfiguredError:
        raise _not_configured() from None
    except service_mfa.MfaAlreadyEnabledError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El MFA ya está activo para esta cuenta.",
        ) from None


@router.post("/confirm", response_model=MfaSessionResponse)
def confirm(
    data: ConfirmationInput,
    current_user: dict = Depends(get_current_user),  # noqa: B008
) -> dict[str, Any]:
    try:
        result = service_mfa.confirm(current_user, data.code)
    except service_mfa.MfaNotConfiguredError:
        raise _not_configured() from None
    except service_mfa.MfaNotPendingError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="No hay una vinculación MFA pendiente.",
        ) from None
    session = service_auth.build_session_response(
        result["user"], result["access_token"], result["refresh_token"]
    )
    return {**session, "recovery_codes": result["recovery_codes"]}
