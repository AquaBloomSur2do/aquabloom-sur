"""Consultas y escrituras PostgreSQL para `public.stations`."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import psycopg
from psycopg import sql

from apps.api.app.core.database import Jsonb

STATION_CODE_UNIQUE_CONSTRAINT = "stations_lake_id_code_key"
STATION_FIELDS = (
    "id",
    "lake_id",
    "code",
    "name",
    "point",
    "description",
    "status",
    "created_at",
    "updated_at",
)
PATCHABLE_STATION_COLUMNS = frozenset({"code", "name", "description", "status", "point"})


def get_active_lake_geometry(
    connection: psycopg.Connection, lake_id: UUID | str
) -> dict[str, Any] | None:
    return connection.execute(
        """
        SELECT geom, organization_id
        FROM public.lakes
        WHERE id = %s AND is_active
        """,
        (str(lake_id),),
    ).fetchone()


def list_lake_stations(
    connection: psycopg.Connection,
    lake_id: UUID | str,
    status_filter: str | None,
) -> tuple[bool, list[dict[str, Any]]]:
    lake = connection.execute(
        "SELECT id FROM public.lakes WHERE id = %s AND is_active",
        (str(lake_id),),
    ).fetchone()
    if lake is None:
        return False, []

    rows = connection.execute(
        """
        SELECT s.id, s.lake_id, s.code, s.name, s.point, s.description,
               s.status, s.created_at, s.updated_at
        FROM public.stations AS s
        WHERE s.lake_id = %s
          AND (%s::text IS NULL OR s.status = %s)
        ORDER BY s.created_at, s.id
        """,
        (str(lake_id), status_filter, status_filter),
    ).fetchall()
    return True, rows


def get_station(
    connection: psycopg.Connection, station_id: UUID | str
) -> dict[str, Any] | None:
    return connection.execute(
        """
        SELECT s.id, s.lake_id, s.code, s.name, s.point, s.description, s.status,
               s.created_at, s.updated_at, l.organization_id
        FROM public.stations AS s
        JOIN public.lakes AS l ON l.id = s.lake_id
        WHERE s.id = %s
        """,
        (str(station_id),),
    ).fetchone()


def insert_station(
    connection: psycopg.Connection,
    *,
    lake_id: UUID | str,
    code: str,
    name: str,
    point: dict[str, Any],
    description: str | None,
    status: str,
) -> dict[str, Any]:
    return connection.execute(
        """
        INSERT INTO public.stations
            (lake_id, code, name, point, description, status)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING id, lake_id, code, name, point, description, status,
                  created_at, updated_at
        """,
        (str(lake_id), code, name, Jsonb(point), description, status),
    ).fetchone()


def insert_station_audit_event(
    connection: psycopg.Connection,
    *,
    actor_id: UUID | str,
    action: str,
    station_id: UUID | str,
    organization_id: UUID | str | None,
    changed_fields: list[str],
) -> None:
    connection.execute(
        """
        INSERT INTO public.audit_events
            (actor, action, resource_type, resource_id, organization_id, metadata)
        VALUES (%s, %s, 'station', %s, %s, %s)
        """,
        (
            str(actor_id),
            action,
            str(station_id),
            str(organization_id) if organization_id is not None else None,
            Jsonb({"changed_fields": changed_fields}),
        ),
    )


def update_station(
    connection: psycopg.Connection,
    station_id: UUID | str,
    changes: dict[str, Any],
) -> dict[str, Any] | None:
    if not changes:
        return get_station(connection, station_id)
    if not set(changes).issubset(PATCHABLE_STATION_COLUMNS):
        raise ValueError("La actualización contiene columnas no permitidas.")

    assignments = [
        sql.SQL("{} = %s").format(sql.Identifier(column)) for column in changes
    ]
    values = [
        Jsonb(value) if column == "point" else value
        for column, value in changes.items()
    ]
    query = sql.SQL(
        """
        UPDATE public.stations
        SET {}, updated_at = timezone('utc'::text, now())
        WHERE id = %s
        RETURNING id, lake_id, code, name, point, description, status,
                  created_at, updated_at
        """
    ).format(sql.SQL(", ").join(assignments))
    return connection.execute(query, (*values, str(station_id))).fetchone()
