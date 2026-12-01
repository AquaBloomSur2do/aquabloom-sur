# Contexto: migración de la API a PostgreSQL + PostGIS propio

Reglas obligatorias para todo PR y ticket de Linear que migre un dominio de `apps/api`
(Tanda 1 en adelante). La base técnica está en el PR Base P0 (`feat/api-pg-core-base`).

## 1. Decisión de arquitectura

- **Motor:** PostgreSQL 17 + PostGIS 3.5 propio. **Supabase queda prohibido**: no se usan `supabase-py`, PostgREST (`.table()`, `.rpc()`, `.schema()`), Supabase Auth ni Supabase Storage en código nuevo.
- **Autenticación:** JWT propio HS256 (`JWT_SECRET`, `iss=aquabloom-sur`, `aud=aquabloom-api`). No existe ningún bypass de desarrollo: dev, pruebas y producción validan igual.
- **Código de 4to año:** **prohibido copiar, adaptar o consultar** `AquaBloom-API/`. Solo se alinean **contratos HTTP** contra `https://api-aquabloom.inf.uct.cl`.
- **Arquitectura:** se respeta `apps/api/app/core/` + `apps/api/app/domains/<dominio>/` (controller, schemas, service, domain, model). El SQL vive en `model_*.py`.

## 2. Cómo acceder a la base

Usar solo los helpers de `apps/api/app/core/database.py`, siempre con parámetros:

```python
from apps.api.app.core.database import execute, fetch_all, fetch_one, get_db_connection

lake = fetch_one("SELECT id, name FROM public.lakes WHERE id = %s", (lake_id,))
rows = fetch_all("SELECT id FROM public.lakes WHERE status = %(s)s", {"s": "active"})
execute("UPDATE public.lakes SET status = %s WHERE id = %s", ("disabled", lake_id))

with get_db_connection() as conn:  # varias sentencias, una transacción
    conn.execute(...)
    conn.execute(...)
```

- **Prohibido** armar SQL con f-strings o `+` usando datos del usuario. Los nombres de columna dinámicos van en una lista blanca.
- Al migrar un dominio, **eliminar su `from apps.api.app.core.database import supabase`**. Ese nombre vale `None` solo como compatibilidad temporal: hoy responde 503.
- Autenticación en endpoints: `Security(verify_supabase_jwt)` es un alias temporal de `verify_bearer_token` y ya valida el JWT propio. Usuario real: `get_current_user`. Membresía: `require_organization_role(...)`.
- Contraseñas: `hash_password` / `verify_password` (scrypt). Refresh tokens: guardar solo `hash_refresh_token(token)` en `auth.refresh_sessions`.

## 3. Tablas correctas (no inventar nombres)

| Usar | No usar | Motivo |
|---|---|---|
| `satellite.scenes` | `public.scenes` | La migración 015 movió la tabla al esquema `satellite`. |
| `public.audit_events` (`actor`, `action`, `resource_type`, `resource_id`, `organization_id`, `metadata`) | `audit_logs` | `audit_logs` nunca existió. `audit_events` es inmutable: solo `INSERT`. |
| `public.samples` | — | Creada en la migración 041. |
| `auth.users` (`password_hash`, `full_name`, `is_active`, `last_login_at`) | Supabase Auth | Migración 041. El trigger `handle_new_user` crea el perfil en `public.profiles`. |
| `auth.refresh_sessions` | — | Migración 041: rotación y revocación de refresh tokens. |
| `library.resource_review_requests` | `library.review_requests` | El nombre vigente es el de la izquierda. |

## 4. Reglas PostGIS (RNF-41)

- Todo dato espacial usa **SRID 4326**.
- **Lectura:** `ST_AsGeoJSON(geom)::json AS geom`. Nunca devolver el WKB crudo.
- **Escritura:** `ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)` o `ST_SetSRID(ST_MakePoint(%s, %s), 4326)` (orden lon, lat).
- **Conteos y relaciones:** con `JOIN` y `COUNT(...)`, no con la sintaxis embebida de PostgREST (`stations(count)`).
- **Paginación:** `LIMIT %s OFFSET %s` + `COUNT(*) OVER()` para `total`.

## 5. Formato de errores (RNF-25, RNF-48, RF-82)

Todas las respuestas de error tienen esta forma, y el header `X-Correlation-ID` lleva el mismo valor:

```json
{"error": "Not Found", "message": "El lago no existe.", "details": {"id": "..."}, "correlation_id": "..."}
```

- `details` solo aparece si aporta información permitida.
- Los 5xx responden siempre `"Error interno del servidor."`, **sin stack traces, SQL, mensajes crudos de PostgreSQL ni secretos**.
- Lanzar `HTTPException(status_code, detail="mensaje seguro en español")`. El handler global arma el JSON.

## 6. Configuración (RNF-03)

- Variables: `DATABASE_URL`, `JWT_SECRET` (mínimo 32 caracteres), `JWT_ISSUER`, `JWT_AUDIENCE`, `ACCESS_TOKEN_TTL_SECONDS`, `REFRESH_TOKEN_TTL_SECONDS`, `ALLOW_REGISTRATION` y `APP_REVISION` (o `GIT_SHA`).
- Los secretos solo vienen del entorno. **Nunca** se commitean `.env` ni se registran en logs.
- En `staging` y `production` la API no arranca sin `DATABASE_URL`.

## 7. Pruebas: prohibido el "verde falso"

- **Prohibido** en pruebas nuevas: `FakeSupabase`, `FakeDatabase`, `MagicMock` o `monkeypatch` de la base, y `app.dependency_overrides` de BD o auth.
- Usar las fixtures reales de `apps/api/tests/pg_fixtures.py`:
  - `pg_pool`, `api_client`, `pg_cleanup`, `create_pg_user` (crea el usuario y su token real), `create_pg_organization`, `restore_pg_pool`
  - registrarlas con `pytest_plugins = ("apps.api.tests.pg_fixtures",)`
- Cada prueba limpia lo que crea: registrar ids en `pg_cleanup`, o crear usuarios con `create_pg_user`, que se limpia solo.
- Sin `TEST_DATABASE_URL` las pruebas quedan **SKIPPED**, nunca aprobadas. La evidencia del PR debe mostrar **0 skipped**.

## 8. Evidencia obligatoria en cada PR y ticket de Linear

1. **`curl -i`** contra `uvicorn` en vivo: status, headers con `X-Correlation-ID` y cuerpo. Incluir el caso feliz y al menos un error (401, 404 o 422).
2. **Consulta real en PostgreSQL** (`docker exec ... psql -c "SELECT ..."`) que muestre la fila creada o leída por el endpoint.
3. **`pytest` contra la BD real** (`TEST_DATABASE_URL=... pytest <archivo> -v`) con 0 fallos y 0 skipped.
4. **`ruff check apps/api/`** sin errores.
5. Capturas de pantalla si el cambio se ve en la web.

Un ticket sin las evidencias 1 a 4 no se mueve a "Done".

## 9. Levantar PostgreSQL local (3 comandos)

```bash
docker run -d --name aquabloom-pg-own-dev -e POSTGRES_USER=aquabloom -e POSTGRES_PASSWORD=aquabloom_dev -e POSTGRES_DB=aquabloom -p 127.0.0.1:5433:5432 postgis/postgis:17-3.5
for f in database/staging/bootstrap_isolated_supabase.sql $(LC_ALL=C ls database/migrations/*.sql); do docker exec -i aquabloom-pg-own-dev psql -q -v ON_ERROR_STOP=1 -U aquabloom -d aquabloom < "$f" || break; done
TEST_DATABASE_URL=postgresql://aquabloom:aquabloom_dev@127.0.0.1:5433/aquabloom DATABASE_URL=postgresql://aquabloom:aquabloom_dev@127.0.0.1:5433/aquabloom JWT_SECRET=dev-secret-local-de-al-menos-32-caracteres ENVIRONMENT=development PYTHONPATH=. pytest apps/api/tests/test_pg_core_base.py -v
```

Si el contenedor recién se creó, esperar unos segundos a que esté listo (`docker exec aquabloom-pg-own-dev pg_isready -U aquabloom`) antes del segundo comando.
