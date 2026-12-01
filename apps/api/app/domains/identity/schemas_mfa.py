"""Esquemas de `/auth/mfa/*` (contrato `ENDPOINTS_API.md`: Alta MFA y ConfirmationInput)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from apps.api.app.domains.identity.schemas_auth import SessionResponse

# El formato (seis dígitos ASCII) se valida en el servicio: un código mal formado es
# "código inválido" (401) según el contrato, no un error de validación (422).
CONFIRMATION_CODE_MAX_LENGTH = 64


class MfaEnrollmentResponse(BaseModel):
    provisioning_uri: str
    expires_in: int
    enabled: bool


class ConfirmationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(max_length=CONFIRMATION_CODE_MAX_LENGTH)


class MfaSessionResponse(SessionResponse):
    """Sesión nueva (`mfa_verified`) más los 10 códigos de recuperación en claro.

    Los códigos se muestran una sola vez: en la BD solo queda su hash.
    """

    recovery_codes: list[str]
