"""Controlador HTTP de organizaciones y membresías."""

from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, status

from apps.api.app.core.auth import (
    get_current_user,
    require_admin,
    require_organization_role,
)
from apps.api.app.domains.identity import service_organizations
from apps.api.app.domains.identity.schemas_identity import (
    MembershipCreate,
    OrganizationCreate,
    OrganizationMemberResponse,
    OrganizationMembershipOut,
    OrganizationOut,
    ProfileOption,
    UserOrganizationResponse,
)

router = APIRouter(prefix="/api/v1/organizations", tags=["Organizations"])


@router.get("/", response_model=list[UserOrganizationResponse])
def get_user_organizations(current_user: dict = Depends(get_current_user)):  # noqa: B008
    """Recupera las organizaciones exclusivas del usuario autenticado."""
    return service_organizations.list_user_organizations(current_user["id"])


@router.post(
    "", response_model=OrganizationOut, status_code=status.HTTP_201_CREATED
)
def create_org(
    org: OrganizationCreate,
    payload: dict = Depends(require_admin),  # noqa: B008
):
    """Crea una organización activa, membresía admin del creador y evento de auditoría."""
    return service_organizations.create_organization_with_admin(org, payload["sub"])


@router.get("/profiles", response_model=list[ProfileOption])
def list_profiles_for_members(payload: dict = Depends(require_admin)):  # noqa: B008
    """Lista los perfiles disponibles ordenados por nombre."""
    return service_organizations.get_all_profiles()


@router.get(
    "/{organization_id}/members",
    response_model=list[OrganizationMemberResponse],
)
def list_organization_members(
    organization_id: UUID,
    current_user: dict = Depends(get_current_user),  # noqa: B008
):
    """Lista todos los miembros (activos e inactivos) de una organización."""
    return service_organizations.get_organization_members_for_user(
        current_user["id"], organization_id
    )


@router.post("/{id}/members", response_model=OrganizationMembershipOut)
def create_organization_member(
    id: UUID,
    membership: MembershipCreate,
    _auth: dict = Depends(require_organization_role("admin", org_id_param="id")),  # noqa: B008
):
    """Agrega un miembro a la organización (requiere rol admin en esa organización)."""
    return service_organizations.add_organization_member(
        org_id=id,
        profile_id=membership.profile_id,
        role=membership.role,
    )
