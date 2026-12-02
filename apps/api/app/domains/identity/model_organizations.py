"""Consultas SQL PostgreSQL para organizaciones y membresías."""

from __future__ import annotations

from uuid import UUID

from apps.api.app.core.database import (
    Jsonb,
    fetch_all,
    fetch_one,
    get_db_connection,
)


def list_user_organizations(user_id: UUID | str) -> list[dict]:
    """Todas las organizaciones del usuario, SIN filtrar por estado (contrato)."""
    return fetch_all(
        """
        SELECT o.id, o.name, m.role
        FROM public.memberships AS m
        JOIN public.organizations AS o ON o.id = m.organization_id
        WHERE m.user_id = %s
        ORDER BY o.name, o.id
        """,
        (str(user_id),),
    )


def create_organization_with_admin_and_audit(
    *,
    name: str,
    identifier: str,
    description: str | None,
    creator_user_id: UUID | str,
) -> dict:
    """Crea la organización activa, la membresía admin y el evento de auditoría en 1 transacción."""
    with get_db_connection() as connection:
        organization = connection.execute(
            """
            INSERT INTO public.organizations (name, identifier, description, status)
            VALUES (%s, %s, %s, 'active')
            RETURNING id, name, identifier, description, status, created_at
            """,
            (name, identifier, description),
        ).fetchone()
        if organization is None:
            raise RuntimeError("No se pudo crear la organización en PostgreSQL.")

        org_id = str(organization["id"])
        actor_id = str(creator_user_id)

        connection.execute(
            """
            INSERT INTO public.memberships (user_id, organization_id, role, status)
            VALUES (%s, %s, 'admin', 'active')
            """,
            (actor_id, org_id),
        )

        connection.execute(
            """
            INSERT INTO public.audit_events
                (actor, action, resource_type, resource_id, organization_id, metadata)
            VALUES (%s, 'organization.created', 'organization', %s, %s, %s)
            """,
            (
                actor_id,
                org_id,
                org_id,
                Jsonb({"name": name, "identifier": identifier}),
            ),
        )

    return organization


def get_organization_by_id(organization_id: UUID | str) -> dict | None:
    return fetch_one(
        """
        SELECT id, name, identifier, description, status, created_at
        FROM public.organizations
        WHERE id = %s
        """,
        (str(organization_id),),
    )


def get_active_membership(
    organization_id: UUID | str, user_id: UUID | str
) -> dict | None:
    return fetch_one(
        """
        SELECT m.id, m.user_id, m.organization_id, m.role, m.status
        FROM public.memberships AS m
        JOIN public.organizations AS o ON o.id = m.organization_id
        JOIN public.users AS u ON u.id = m.user_id
        WHERE m.organization_id = %s
          AND m.user_id = %s
          AND m.status = 'active'
          AND o.status = 'active'
          AND u.status = 'active'
        """,
        (str(organization_id), str(user_id)),
    )


def list_organization_members(organization_id: UUID | str) -> list[dict]:
    """Devuelve todos los miembros (activos e inactivos) con full_name desde profiles.name."""
    return fetch_all(
        """
        SELECT
            m.user_id,
            p.id AS profile_id,
            p.name AS full_name,
            COALESCE(p.email, u.email) AS email,
            m.role,
            m.status,
            m.created_at,
            m.updated_at
        FROM public.memberships AS m
        LEFT JOIN public.profiles AS p ON p.id = m.user_id
        LEFT JOIN public.users AS u ON u.id = m.user_id
        WHERE m.organization_id = %s
        ORDER BY m.created_at ASC, m.user_id ASC
        """,
        (str(organization_id),),
    )


def profile_exists(profile_id: UUID | str) -> bool:
    row = fetch_one(
        "SELECT id FROM public.profiles WHERE id = %s",
        (str(profile_id),),
    )
    return row is not None


def membership_exists(organization_id: UUID | str, user_id: UUID | str) -> bool:
    row = fetch_one(
        """
        SELECT id
        FROM public.memberships
        WHERE organization_id = %s
          AND user_id = %s
        """,
        (str(organization_id), str(user_id)),
    )
    return row is not None


def is_admin_in_other_organization(
    user_id: UUID | str, excluded_org_id: UUID | str
) -> bool:
    row = fetch_one(
        """
        SELECT id
        FROM public.memberships
        WHERE user_id = %s
          AND role = 'admin'
          AND organization_id <> %s
        LIMIT 1
        """,
        (str(user_id), str(excluded_org_id)),
    )
    return row is not None


def insert_organization_membership(
    organization_id: UUID | str, user_id: UUID | str, role: str
) -> dict:
    row = fetch_one(
        """
        INSERT INTO public.memberships (user_id, organization_id, role, status)
        VALUES (%s, %s, %s, 'active')
        RETURNING id, user_id, organization_id, role, status, created_at, updated_at
        """,
        (str(user_id), str(organization_id), role),
    )
    if row is None:
        raise RuntimeError("No se pudo insertar la membresía en PostgreSQL.")
    return row


def list_all_profiles_ordered() -> list[dict]:
    return fetch_all(
        """
        SELECT id, email, name
        FROM public.profiles
        ORDER BY name ASC NULLS LAST, id ASC
        """
    )
