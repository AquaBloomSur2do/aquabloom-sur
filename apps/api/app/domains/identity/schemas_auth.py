"""Esquemas de entrada y salida de `/auth/*` (contrato `ENDPOINTS_API.md`).

Los modelos de entrada rechazan campos adicionales: así el registro público no puede
recibir `role` ni ningún otro privilegio desde el cuerpo de la solicitud.
"""

from __future__ import annotations

import re
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

EMAIL_MIN_LENGTH = 3
EMAIL_MAX_LENGTH = 254
REGISTER_PASSWORD_MIN_LENGTH = 15
PASSWORD_MAX_LENGTH = 256
SECOND_FACTOR_MIN_LENGTH = 6
SECOND_FACTOR_MAX_LENGTH = 64
FULL_NAME_MAX_LENGTH = 200

# Validación estructural mínima (sin dependencias nuevas): algo@dominio.tld sin espacios.
_EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _normalize_email(value: str) -> str:
    """Normalización canónica del esquema (`CHECK email = lower(email)`)."""
    normalized = value.strip().lower()
    if not _EMAIL_PATTERN.fullmatch(normalized):
        raise ValueError("Correo electrónico inválido.")
    return normalized


class RegisterInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=EMAIL_MIN_LENGTH, max_length=EMAIL_MAX_LENGTH)
    password: str = Field(
        min_length=REGISTER_PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH
    )
    # Campo heredado: se valida si llega, pero el alta no lo usa.
    second_factor: str | None = Field(
        default=None,
        min_length=SECOND_FACTOR_MIN_LENGTH,
        max_length=SECOND_FACTOR_MAX_LENGTH,
    )
    full_name: str = Field(min_length=1, max_length=FULL_NAME_MAX_LENGTH)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        return _normalize_email(value)

    @field_validator("full_name")
    @classmethod
    def _validate_full_name(cls, value: str) -> str:
        name = value.strip()
        if not name:
            raise ValueError("El nombre es obligatorio.")
        return name


class LoginInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=EMAIL_MIN_LENGTH, max_length=EMAIL_MAX_LENGTH)
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)
    second_factor: str | None = Field(
        default=None,
        min_length=SECOND_FACTOR_MIN_LENGTH,
        max_length=SECOND_FACTOR_MAX_LENGTH,
    )

    @field_validator("email")
    @classmethod
    def _normalize_login_email(cls, value: str) -> str:
        # Sin validar formato: un correo mal escrito debe dar el mismo 401 genérico.
        return value.strip().lower()


class RefreshInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    refresh_token: str = Field(min_length=1)


class SessionAppMetadata(BaseModel):
    role: str
    auth_provider: str


class SessionUser(BaseModel):
    id: UUID
    email: str
    app_metadata: SessionAppMetadata


class SessionResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    refresh_token: str
    mfa_required: bool
    user: SessionUser


class OrganizationResponse(BaseModel):
    id: UUID
    name: str
    status: str


class MembershipResponse(BaseModel):
    id: UUID
    role: str
    status: str
    organization: OrganizationResponse


class CurrentUserResponse(BaseModel):
    id: UUID
    email: str | None
    memberships: list[MembershipResponse]
