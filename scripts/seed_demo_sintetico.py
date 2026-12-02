"""Semilla SINTÉTICA e idempotente para la demo de la APK de 4to año (MapLibre).

Se ejecuta DENTRO del pod `api` de Kubero (Acciones → Abrir consola), que ya tiene
`DATABASE_URL` en su entorno. La imagen no incluye `scripts/`, así que se pega el
contenido de este archivo en:

    python - <<'PY'
    ...contenido de scripts/seed_demo_sintetico.py...
    PY

Localmente (contra un contenedor de la imagen): `docker exec -i <api> python - < scripts/seed_demo_sintetico.py`.
No guarda contraseñas en el código.

Variables opcionales (se pueden anteponer al comando):
    SEED_EMAIL          correo de la cuenta de 4to (por defecto apk4to@demo.aquabloom.cl)
    SEED_PASSWORD       contraseña a asignar; si falta, se genera una aleatoria y se
                        imprime UNA vez (solo al crear la cuenta o con SEED_RESET_PASSWORD=1)
    SEED_RESET_PASSWORD=1  vuelve a fijar la contraseña de una cuenta ya existente

Crea (o reutiliza, sin duplicar):
- 1 organización activa (`demo-apk-4to`);
- 1 usuario `investigador` (tiene `catalog:create`), sin MFA, con membresía activa;
- 3 lagos activos con GeoJSON Polygon válido ([lon, lat], anillo cerrado) y
  `organization_id` asignado;
- 2 estaciones por lago, dentro del polígono (Point [lon, lat]);
- 1 muestra (`public.samples`) por estación;
- 1 escena (`satellite.scenes`) por lago;
- 1 modelo compartido (`scientific.backprop_models`) y 1 estimación
  (`scientific.backprop_estimates`) por estación.

Todos los datos son SINTÉTICOS (nombres "Demo APK …"). No toca filas ajenas: cada fila
se identifica por un UUID determinista (uuid5) o por una clave única propia.
"""

from __future__ import annotations

import os
import secrets
import sys
import uuid

from apps.api.app.core import database
from apps.api.app.core.auth import hash_password
from apps.api.app.core.database import Jsonb
from apps.api.app.domains.catalog.domain_geo import (
    point_is_covered_by_polygon,
    validate_polygon_geometry,
)

NS = uuid.UUID("6f1d3c52-4a7e-4f0b-9a51-8d2b7c0e4a10")  # espacio uuid5 de esta semilla
ORG_IDENTIFIER = "demo-apk-4to"
ORG_NAME = "Demo APK 4to año"
EMAIL = os.environ.get("SEED_EMAIL", "apk4to@demo.aquabloom.cl").strip().lower()
FULL_NAME = "Equipo APK 4to año (demo)"
MODEL_VERSION = "demo-apk-4to-v1"


def uid(*parts: str) -> str:
    return str(uuid.uuid5(NS, "/".join(parts)))


def rectangle(lon: float, lat: float, half_lon: float, half_lat: float) -> dict:
    ring = [
        [lon - half_lon, lat - half_lat],
        [lon + half_lon, lat - half_lat],
        [lon + half_lon, lat + half_lat],
        [lon - half_lon, lat + half_lat],
        [lon - half_lon, lat - half_lat],  # anillo cerrado
    ]
    return {
        "type": "Polygon",
        "coordinates": [[[round(x, 6), round(y, 6)] for x, y in ring]],
    }


# Lagos SINTÉTICOS (polígonos simples en la Araucanía; no son contornos reales).
LAKES = [
    {
        "key": "norte",
        "name": "Demo APK - Laguna Norte",
        "region": "La Araucanía",
        "geom": rectangle(-72.60, -38.70, 0.020, 0.012),
        "stations": [("DEMO-N-01", -72.610, -38.705), ("DEMO-N-02", -72.590, -38.695)],
    },
    {
        "key": "centro",
        "name": "Demo APK - Laguna Centro",
        "region": "La Araucanía",
        "geom": rectangle(-72.25, -39.25, 0.030, 0.015),
        "stations": [("DEMO-C-01", -72.265, -39.255), ("DEMO-C-02", -72.235, -39.245)],
    },
    {
        "key": "sur",
        "name": "Demo APK - Laguna Sur",
        "region": "Los Ríos",
        "geom": rectangle(-72.10, -39.85, 0.025, 0.010),
        "stations": [("DEMO-S-01", -72.110, -39.853), ("DEMO-S-02", -72.090, -39.847)],
    },
]


def _seed() -> int:
    password_out: str | None = None

    with database.get_db_connection() as conn:  # UNA transacción: todo o nada
        org = conn.execute(
            """
            INSERT INTO public.organizations (name, identifier, description, status)
            VALUES (%s, %s, 'Organización SINTÉTICA para la demo de la APK.', 'active')
            ON CONFLICT (identifier) DO UPDATE SET status = 'active'
            RETURNING id
            """,
            (ORG_NAME, ORG_IDENTIFIER),
        ).fetchone()
        org_id = org["id"]

        user = conn.execute(
            "SELECT id FROM public.users WHERE email = %s", (EMAIL,)
        ).fetchone()
        reset = os.environ.get("SEED_RESET_PASSWORD") == "1"
        if user is None or reset:
            password_out = os.environ.get("SEED_PASSWORD") or secrets.token_urlsafe(18)
        if user is None:
            user = conn.execute(
                """
                INSERT INTO public.users (email, password_hash, role, status)
                VALUES (%s, %s, 'investigador', 'active') RETURNING id
                """,
                (EMAIL, hash_password(password_out)),
            ).fetchone()
            conn.execute(
                "INSERT INTO public.profiles (id, name, email) VALUES (%s, %s, %s)",
                (user["id"], FULL_NAME, EMAIL),
            )
        else:
            conn.execute(
                "UPDATE public.users SET role = 'investigador', status = 'active' WHERE id = %s",
                (user["id"],),
            )
            if reset:
                conn.execute(
                    "UPDATE public.users SET password_hash = %s WHERE id = %s",
                    (hash_password(password_out), user["id"]),
                )
        user_id = user["id"]
        mfa = conn.execute(
            "SELECT enabled FROM public.user_mfa WHERE user_id = %s", (user_id,)
        ).fetchone()
        if mfa and mfa["enabled"]:
            print("AVISO: la cuenta tiene MFA activo; el login pedirá second_factor.")

        conn.execute(
            """
            INSERT INTO public.memberships (user_id, organization_id, role, status)
            VALUES (%s, %s, 'investigador', 'active')
            ON CONFLICT (user_id, organization_id)
            DO UPDATE SET status = 'active', updated_at = timezone('utc', now())
            """,
            (user_id, org_id),
        )

        conn.execute(
            """
            INSERT INTO scientific.backprop_models (id, version, artifact, checksum)
            VALUES (%s, %s, %s, 'sintetico-demo-apk')
            ON CONFLICT (version) DO NOTHING
            """,
            (uid("model"), MODEL_VERSION, Jsonb({"kind": "synthetic-demo"})),
        )
        model_id = conn.execute(
            "SELECT id FROM scientific.backprop_models WHERE version = %s",
            (MODEL_VERSION,),
        ).fetchone()["id"]

        summary = []
        for lake in LAKES:
            geom = validate_polygon_geometry(lake["geom"])
            row = conn.execute(
                """
                INSERT INTO public.lakes (id, name, region, description, geom, status, organization_id)
                VALUES (%s, %s, %s, 'Lago SINTÉTICO para la demo de la APK.', %s, 'active', %s)
                ON CONFLICT (name) DO UPDATE
                    SET geom = EXCLUDED.geom, status = 'active',
                        organization_id = EXCLUDED.organization_id,
                        updated_at = timezone('utc', now())
                    WHERE public.lakes.description = 'Lago SINTÉTICO para la demo de la APK.'
                RETURNING id
                """,
                (
                    uid("lake", lake["key"]),
                    lake["name"],
                    lake["region"],
                    Jsonb(geom),
                    org_id,
                ),
            ).fetchone()
            if row is None:
                print(
                    f"ERROR: ya existe un lago real llamado {lake['name']!r}; no se toca."
                )
                return 1
            lake_id = row["id"]

            scene_identifier = f"S2B_MSIL2A_DEMO_{lake['key'].upper()}_20261115"
            conn.execute(
                """
                INSERT INTO satellite.scenes (id, lake_id, scene_identifier, acquisition_date, metadata)
                VALUES (%s, %s, %s, DATE '2026-11-15', %s)
                ON CONFLICT (lake_id, scene_identifier) DO NOTHING
                """,
                (
                    uid("scene", lake["key"]),
                    lake_id,
                    scene_identifier,
                    Jsonb({"synthetic": True}),
                ),
            )
            scene_id = conn.execute(
                "SELECT id FROM satellite.scenes WHERE lake_id = %s AND scene_identifier = %s",
                (lake_id, scene_identifier),
            ).fetchone()["id"]

            stations = []
            for code, lon, lat in lake["stations"]:
                if not point_is_covered_by_polygon(geom, lon, lat):
                    print(f"ERROR: la estación {code} queda fuera de {lake['name']}.")
                    return 1
                conn.execute(
                    """
                    INSERT INTO public.stations (id, lake_id, code, name, point, status)
                    VALUES (%s, %s, %s, %s, %s, 'active')
                    ON CONFLICT (lake_id, code) DO UPDATE
                        SET point = EXCLUDED.point, status = 'active',
                            updated_at = timezone('utc', now())
                    """,
                    (
                        uid("station", code),
                        lake_id,
                        code,
                        f"Estación {code} (demo)",
                        Jsonb({"type": "Point", "coordinates": [lon, lat]}),
                    ),
                )
                station_id = conn.execute(
                    "SELECT id FROM public.stations WHERE lake_id = %s AND code = %s",
                    (lake_id, code),
                ).fetchone()["id"]
                sample_id = uid("sample", code)
                conn.execute(
                    """
                    INSERT INTO public.samples (id, station_id, collected_at, value, metadata)
                    VALUES (%s, %s, TIMESTAMPTZ '2026-11-15 14:00:00+00', 12.5, %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        sample_id,
                        station_id,
                        Jsonb({"synthetic": True, "variable": "chl_a", "unit": "ug/L"}),
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO scientific.backprop_estimates (id, model_id, lake_id, station_id, payload)
                    VALUES (%s, %s, %s, %s, %s)
                    ON CONFLICT (id) DO NOTHING
                    """,
                    (
                        uid("estimate", code),
                        model_id,
                        lake_id,
                        station_id,
                        Jsonb(
                            {
                                "value": 11.8,
                                "unit": "ug/L",
                                "variable": "chl_a",
                                "observed_at": "2026-11-15T14:00:00Z",
                                "status": "experimental",
                                "warnings": ["Dato SINTÉTICO de demostración."],
                            }
                        ),
                    ),
                )
                stations.append((code, str(station_id), sample_id))
            summary.append((lake["name"], str(lake_id), str(scene_id), stations))

    print("Semilla demo APK aplicada (idempotente).")
    print(f"organization_id (X-Organization-ID): {org_id}")
    print(f"usuario: {EMAIL} (rol investigador, membresía activa)")
    if password_out is not None:
        print(f"contraseña (se muestra UNA vez, guárdala en un gestor): {password_out}")
    else:
        print("contraseña: sin cambios (usa SEED_RESET_PASSWORD=1 para fijar otra)")
    for name, lake_id, scene_id, stations in summary:
        print(f"- {name}: lake_id={lake_id} scene_id={scene_id}")
        for code, station_id, sample_id in stations:
            print(f"    {code}: station_id={station_id} sample_id={sample_id}")
    return 0


def main() -> int:
    database.init_db_pool()
    try:
        return _seed()
    finally:
        # Cierra el pool antes de salir: evita el traceback del finalizador del pool.
        database.close_db_pool()


if __name__ == "__main__":
    sys.exit(main())
