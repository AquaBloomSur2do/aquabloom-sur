"""Lógica de negocio de organizaciones y membresías sobre PostgreSQL."""

from __future__ import annotations

from uuid import UUID

import psycopg
from fastapi import HTTPException, status

from apps.api.app.domains.identity import model_organizations
from apps.api.app.domains.identity.schemas_identity import OrganizationCreate


def list_user_organizations(user_id: UUID | str) -> list[dict]:
    return model_organizations.list_user_organizations(user_id)


def create_organization_with_admin(
    org: OrganizationCreate, creator_user_id: UUID | str
) -> dict:
    try:
        return model_organizations.create_organization_with_admin_and_audit(
            name=org.name,
            identifier=org.identifier,
            description=org.description,
            creator_user_id=creator_user_id,
        )
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Ya existe una organización con ese identificador.",
        ) from exc


def get_organization_members_for_user(
    requester_user_id: UUID | str, organization_id: UUID | str
) -> list[dict]:
    organization = model_organizations.get_organization_by_id(organization_id)
    if organization is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Organización no encontrada.",
        )

    requester_membership = model_organizations.get_active_membership(
        organization_id, requester_user_id
    )
    if requester_membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="No tienes una membresía activa en esta organización.",
        )

    return model_organizations.list_organization_members(organization_id)


def add_organization_member(
    org_id: UUID | str, profile_id: UUID | str, role: str
) -> dict:
    if not model_organizations.profile_exists(profile_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Perfil inexistente.",
        )

    if model_organizations.membership_exists(org_id, profile_id):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El usuario ya tiene una membresía en esta organización.",
        )

    if role == "admin" and model_organizations.is_admin_in_other_organization(
        profile_id, org_id
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El usuario ya es administrador de otra organización.",
        )

    try:
        return model_organizations.insert_organization_membership(
            org_id, profile_id, role
        )
    except psycopg.errors.UniqueViolation as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El usuario ya tiene una membresía en esta organización.",
        ) from exc


def get_all_profiles() -> list[dict]:
    return model_organizations.list_all_profiles_ordered()
