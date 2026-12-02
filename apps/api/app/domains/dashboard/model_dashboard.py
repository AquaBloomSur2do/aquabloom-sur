from apps.api.app.core.database import fetch_all, get_db_connection


def count_summary(include_all_organizations: bool) -> dict[str, int | None]:
    """Cuenta lagos activos, estaciones activas de lagos activos y (opcionalmente)
    organizaciones activas."""
    with get_db_connection() as connection:
        lakes_row = connection.execute(
            "SELECT count(*) AS total FROM public.lakes WHERE status = 'active'"
        ).fetchone()
        # Igual que la vista de Estaciones: una estación activa de un lago inactivo
        # no está en operación y no se cuenta.
        stations_row = connection.execute(
            """
            SELECT count(*) AS total
            FROM public.stations AS s
            JOIN public.lakes AS l ON l.id = s.lake_id
            WHERE s.status = 'active' AND l.status = 'active'
            """
        ).fetchone()
        orgs_total: int | None = None
        if include_all_organizations:
            orgs_row = connection.execute(
                "SELECT count(*) AS total FROM public.organizations WHERE status = 'active'"
            ).fetchone()
            orgs_total = int(orgs_row["total"]) if orgs_row else 0

    return {
        "active_lakes_count": int(lakes_row["total"]) if lakes_row else 0,
        "active_stations_count": int(stations_row["total"]) if stations_row else 0,
        "visible_organizations_count": orgs_total,
    }


def list_profiles() -> list[dict]:
    """Listado global de perfiles ordenado por nombre."""
    return fetch_all(
        """
        SELECT id, email, name
        FROM public.profiles
        ORDER BY name, id
        """
    )
