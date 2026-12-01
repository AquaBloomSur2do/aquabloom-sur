from uuid import UUID

from apps.api.app.core.database import fetch_all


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
