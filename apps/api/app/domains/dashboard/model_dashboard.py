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


def list_lake_activity(limit: int) -> list[dict]:
    """Lagos activos ordenados por su último registro subido.

    Un registro es una muestra de una de sus estaciones (`samples.collected_at`) o una
    escena satelital del lago (`satellite.scenes.created_at`). Los lagos sin registros
    van al final, por nombre.
    """
    return fetch_all(
        """
        WITH last_sample AS (
            SELECT st.lake_id, max(sm.collected_at) AS last_at
            FROM public.samples AS sm
            JOIN public.stations AS st ON st.id = sm.station_id
            GROUP BY st.lake_id
        ),
        last_scene AS (
            SELECT sc.lake_id, max(sc.created_at) AS last_at
            FROM satellite.scenes AS sc
            GROUP BY sc.lake_id
        ),
        active_stations AS (
            SELECT lake_id, count(*) AS total
            FROM public.stations
            WHERE status = 'active'
            GROUP BY lake_id
        )
        SELECT l.id,
               l.name,
               l.region,
               l.status,
               COALESCE(ast.total, 0)::int AS active_stations_count,
               GREATEST(ls.last_at, lsc.last_at) AS last_activity_at,
               CASE
                   WHEN ls.last_at IS NULL AND lsc.last_at IS NULL THEN NULL
                   WHEN lsc.last_at IS NULL OR ls.last_at >= lsc.last_at THEN 'sample'
                   ELSE 'scene'
               END AS last_activity_source
        FROM public.lakes AS l
        LEFT JOIN last_sample AS ls ON ls.lake_id = l.id
        LEFT JOIN last_scene AS lsc ON lsc.lake_id = l.id
        LEFT JOIN active_stations AS ast ON ast.lake_id = l.id
        WHERE l.status = 'active'
        ORDER BY GREATEST(ls.last_at, lsc.last_at) DESC NULLS LAST, l.name, l.id
        LIMIT %s
        """,
        (limit,),
    )
