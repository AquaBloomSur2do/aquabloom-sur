# Contexto: API de AquaBloom Sur sobre el PostgreSQL 17.12 desplegado

Reglas obligatorias para todo PR y ticket de Linear que migre un dominio de `apps/api` (Tanda 1 en adelante), y para cualquier IA que asista en esa tarea. La base técnica está en el PR #352 (`feat/api-pg-core-base`).

> **Fuente de verdad: el esquema desplegado en Kubero (PostgreSQL 17.12).**
> - Su estructura (solo DDL, **sin datos**) está en `apps/api/tests/schema_pg_real.sql`.
> - **No existe esquema `auth`** ni tablas `auth.*`.
> - Las geometrías son **GeoJSON en `jsonb`**: PostGIS no es requisito.
> - **No se crean migraciones** para "acomodar" el código. El código se adapta al esquema.

## 1. Decisiones de arquitectura

- **Prohibido Supabase** en código nuevo: nada de `supabase-py`, PostgREST (`.table()`, `.rpc()`, `.schema()`), Supabase Auth ni Supabase Storage.
- **Prohibido copiar, adaptar o consultar** código de `AquaBloom-API/` (ni de sus copias). Con 4to año solo se alinean **contratos HTTP**.
- **Arquitectura:** `apps/api/app/core/` + `apps/api/app/domains/<dominio>/` (controller, schemas, service, domain, model). El SQL va en `model_*.py`.
- **No modificar el historial aplicado.** Si el esquema necesita un cambio real, se propone `008_<descripcion>.sql` con justificación, prueba de upgrade, plan de rollback y aprobación. Nunca se tocan las migraciones `001`–`007` ni se fuerza el esquema con `DROP`/`TRUNCATE`/renombrados.
- **Auth:** JWT propio HS256 (`JWT_SECRET`, `iss=aquabloom-sur`, `aud=aquabloom-api`). No existe ningún bypass de desarrollo.

## 2. Tablas reales (usar EXACTAMENTE estos nombres y columnas)

| Tabla | Columnas clave | Reglas |
|---|---|---|
| `public.users` | `id` uuid (default), `email` text UNIQUE, `password_hash`, `role`, `status`, `created_at` | `CHECK (email = lower(email))`: normalizar con `email.strip().lower()`. `role` ∈ `administrador`/`supervisor`/`investigador`/`auditor` (default `auditor`). `status` ∈ `active`/`inactive`. **No existen** `full_name`, `is_active` ni `last_login_at`. |
| `public.profiles` | `id` (PK y FK a users, ON DELETE CASCADE), `name` NOT NULL, `status`, `email`, `created_at`, `updated_at` | **No hay trigger de alta**: el perfil se inserta en la misma transacción que el usuario (`create_user_with_profile`). `full_name` en la API = `profiles.name`. |
| `public.auth_sessions` | `id` uuid **sin default**, `user_id`, `refresh_hash` UNIQUE, `expires_at`, `created_at`, `last_activity_at`, `mfa_verified` | `id = uuid4()` en Python. Se guarda solo el SHA-256 del refresh. **No existen** `revoked_at` ni `token_hash`: logout = `DELETE`. |
| `public.user_mfa`, `public.mfa_recovery_codes`, `public.login_attempts` | `encrypted_secret`, `enabled`, `last_counter` · `code_hash` · `key`, `attempts`, `window_start` | MFA y rate limiting existentes. **No inventar algoritmos.** |
| `public.organizations` | `id`, `name`, `identifier` (NOT NULL, UNIQUE), `status`, `description` | |
| `public.memberships` | `id`, `user_id`, `organization_id`, `role`, `status` | UNIQUE (`user_id`, `organization_id`). **Siempre con esquema explícito**: existe además `dataset.memberships`, que es otra cosa. |
| `public.lakes` | `id`, `name` UNIQUE, `region`, `description`, `geom` **jsonb**, `status`, `organization_id`, `is_active` | `geom` es un GeoJSON `Polygon` (CHECK). `is_active` es **GENERADA** desde `status`: nunca se escribe. |
| `public.stations` | `id`, `lake_id` (FK NOT NULL), `code`, `name`, `point` **jsonb**, `status` | `point` es un GeoJSON `Point` (CHECK). UNIQUE (`lake_id`, `code`). |
| `public.samples` | `id`, `station_id` **NOT NULL** (FK), `collected_at`, `value` (admite NULL), `metadata` jsonb | **No existen** `sampled_at`, `variable`, `unit`, `organization_id` ni `created_at`. Si la API expone `sampled_at`, es un alias en el DTO. |
| `public.audit_events` | `actor`, `action`, `resource_type`, `resource_id` uuid, `event_date`, `organization_id`, `metadata` | Un trigger impide cambiar actor, acción o fecha. |
| `public.audit_logs` | `actor_id`, `action`, `resource_type`, `resource_id` **text**, `details`, `created_at` | Es un mecanismo distinto de `audit_events`: no unificarlos. |
| `satellite.scenes` | `lake_id`, `scene_identifier`, `acquisition_date`, `metadata`, `file_references`, `provider` | `capture_date` es **GENERADA**: nunca se escribe. UNIQUE (`lake_id`, `scene_identifier`). No existe `public.scenes`. |
| `satellite.spectral_observations` | `scene_id` (FK), `sample_id`, `bands`, `spectral_index`, `index_value`, `unit`, `quality` | `sample_id` no tiene FK declarada: validar en el servicio. |
| `scientific.backprop_estimates` / `backprop_models` | `model_id`, `lake_id`, `station_id`, `payload` | |
| `scientific.jobs` | `job_type`, `status` (**text, en minúsculas**) | `job_type` ∈ `training`/`modeling`/`estimation`. `status` ∈ `pending`/`queued`/`running`/`completed`/`failed`/`cancelled`. Los ENUM en mayúsculas `scientific.job_*` **no** son el tipo de estas columnas. |
| `dataset.*`, `library.*` | Ver `schema_pg_real.sql` | Los estados de `dataset.versions` van en MAYÚSCULAS; los de `library.versions`, en minúsculas. |

## 3. Acceso a datos (`apps/api/app/core/database.py`)

```python
from apps.api.app.core.database import Jsonb, execute, fetch_all, fetch_one, get_db_connection

lake = fetch_one("SELECT id, name, geom, is_active FROM public.lakes WHERE id = %s", (lake_id,))

with get_db_connection() as conn:          # varias escrituras = UNA transacción
    conn.execute("INSERT INTO public.lakes (name, region, geom) VALUES (%s, %s, %s)",
                 (name, region, Jsonb(polygon_dict)))
    conn.execute("INSERT INTO public.audit_events (...) VALUES (...)", (...))
```

- SQL **siempre** parametrizado (`%s`). Los nombres de columnas dinámicos van en una allowlist y con `psycopg.sql.Identifier`.
- **Una operación, una conexión, una transacción.** No encadenar `fetch_one` sueltos para registro, rotación de sesión ni publicación.
- **Tipos:**
  - psycopg devuelve `uuid.UUID`, `datetime` con zona horaria y el `jsonb` ya decodificado (`dict`/`list`).
  - **Para escribir jsonb, `Jsonb(dict)`.**
  - ⚠️ `Jsonb(json.dumps(...))` guarda un *string* JSON. Los CHECK de GeoJSON evalúan NULL y **no lo rechazan**; está probado en `test_pg_core_base.py`.
- **Errores:**
  - **Indisponibilidad real:** `DatabaseUnavailableError` → el handler global responde **503**.
  - **Restricciones:** la `psycopg.errors.IntegrityError` se propaga. El dominio captura las que conoce, por ejemplo `users_email_key` → 409 "correo ya registrado".
  - **Respaldo global:** las demás pasan por `classify_constraint_violation()`:

    | SQLSTATE | Restricción | Respuesta |
    |---|---|---|
    | 23505 | UNIQUE | 409 `CONFLICT` |
    | 23503 | FK | 422 `INVALID_REFERENCE` |
    | 23502 | NOT NULL | 422 `MISSING_VALUE` |
    | 23514 | CHECK | 422 `CONSTRAINT_VIOLATION` |

  - **Nunca** responder 503 por una violación de constraint, ni exponer SQL o valores.
- **Validador de esquema** (solo lectura, para CI y despliegue): `python -m apps.api.app.core.database`, o `verify_schema_preconditions()`.
- `supabase = None` es compatibilidad temporal. Al migrar un dominio, **eliminar** su `from apps.api.app.core.database import supabase`.

## 4. Identidad y sesiones (`apps/api/app/core/auth.py`)

| Helper | Uso |
|---|---|
| `create_user_with_profile(email, password, full_name)` | Alta atómica de users + profiles. Lanza `EmailAlreadyRegisteredError`. **El registro público no acepta `role`** (queda `auditor`). |
| `hash_password` / `verify_password` | `scrypt$N$r$p$salt$hash` propio, con salt aleatorio y `compare_digest`. |
| `create_auth_session(user_id, mfa_verified=False, connection=conn)` | Devuelve `(sesión, refresh_en_claro)`. El refresh se entrega una vez y en la BD solo queda el hash. |
| `rotate_refresh_session(refresh)` | `SELECT … FOR UPDATE` + `UPDATE refresh_hash, last_activity_at`. No extiende `expires_at` ni eleva `mfa_verified`. Con dos refresh concurrentes, solo uno gana. |
| `revoke_auth_session(id, user_id)` / `revoke_all_user_sessions(user_id)` | Logout = `DELETE`. |
| `create_access_token(user_id, email, role, session_id)` | Incluir `sid` para que el logout invalide el access token. |
| `get_current_user` | Lee `public.users` + `profiles`. Rechaza usuarios inexistentes o `inactive`, sesiones `sid` borradas o vencidas, y MFA habilitada sin verificar. **El rol sale de la BD, no del token.** |
| `get_user_memberships` / `require_organization_role(...)` | Solo membresías efectivas: usuario, membresía y organización `active`. **El rol global no da acceso a otras organizaciones.** |

Pendientes declarados, que no son parte de la Base P0:

- **Hashes `scrypt-v1$…` del entorno desplegado:** `verify_password` los **rechaza** hasta incorporar sus parámetros exactos (N, r, p, dklen, codificación) con un vector sintético. **No inventar parámetros.**
- **MFA TOTP completo, códigos de recuperación y `login_attempts`:** van con el dominio Identity (Mathias), usando las tablas existentes.

## 5. GeoJSON en JSONB (lagos y estaciones)

- **Escribir:** `Jsonb({"type": "Polygon", "coordinates": [[[lon, lat], ...]]})` y `Jsonb({"type": "Point", "coordinates": [lon, lat]})`. Validar en el servicio: tipo, números finitos, rangos y anillo cerrado.
- **Leer:** seleccionar `geom` o `point` directamente; ya llegan como `dict`. **No** usar `ST_AsGeoJSON` sobre jsonb y **no** serializar dos veces.
- **No escribir columnas generadas:** `lakes.is_active` se cambia vía `status`, y `scenes.capture_date` vía `acquisition_date`.
- **Geoprocesamiento** (solo si se confirma PostGIS en el servidor): `ST_SetSRID(ST_GeomFromGeoJSON(geom::text), 4326)`. Almacenar geometrías nativas requiere una migración de diseño aparte.
- **Ámbito organizacional:**
  - Un lago con `organization_id` NULL **no** es público por defecto: hay que respetar la política vigente.
  - Las estaciones heredan el ámbito del lago, y las muestras el de su estación.

## 6. Formato de errores (RNF-25, RNF-48, RF-82)

Fuente: `ENDPOINTS_API.md`, sección "Errores, cabeceras y redirecciones". **Manda el contrato.**

| Caso | Estado | Campo `error` | Extra |
|---|---|---|---|
| `HTTPException` de la app (permisos, reglas de negocio, 409/422 de negocio) | 4xx | `"HTTP Error"` (en `404`: `"Not Found"`) | Sin `details` |
| Token o sesión inválidos (`AuthException`) | 401 | `"Unauthorized"` | `details.code` + `WWW-Authenticate: Bearer` |
| Validación de cuerpo o parámetros | 422 | `"Validation Error"` | `details: [{loc, msg, type}]`, sin reenviar el `input` |
| Restricción de BD (`classify_constraint_violation`) | 409 / 422 | `"Conflict"` / `"Validation Error"` | `details.code` (`CONFLICT`, `INVALID_REFERENCE`…) |
| Base de datos no disponible | 503 | `"ServiceUnavailable"` | Mensaje genérico |
| Error inesperado | 500 | `"InternalServerError"` | Mensaje genérico |
| Reglas de biblioteca e informes | 400 / 403 / 404 / 409 | Código en minúsculas: `invalid_request`, `forbidden`, `not_found`, `version_conflict` | — |

- Todo error lleva `correlation_id` en el cuerpo y el mismo valor en el header `X-Correlation-ID`.
- **No cambiar el valor de `error` de los `HTTPException`:** lo protege `apps/api/tests/test_error_format_contract.py`.
- Nunca se exponen SQL, nombres de restricciones, valores de filas, hashes ni tokens.
- Los clientes (web y APK) deciden por el **código HTTP**, no por el texto de `error`.

## 7. Pruebas: prohibido el "verde falso"

- **Prohibido en pruebas nuevas:** `FakeSupabase`, `FakeDatabase`, `MagicMock` o `monkeypatch` de la BD, y `dependency_overrides` de BD o auth.
- **Fixtures reales** en `apps/api/tests/pg_fixtures.py`, registradas con `pytest_plugins = ("apps.api.tests.pg_fixtures",)`:
  - `pg_pool`, `api_client`, `pg_cleanup`, `restore_pg_pool`
  - `create_pg_user` (users + profiles + token), `create_pg_session` (sesión + token con `sid`)
  - `create_pg_organization(members=[(user, "supervisor")])`
  - `create_pg_lake` (Polygon en Jsonb), `create_pg_station` (Point en Jsonb)
- **Solo datos sintéticos.** **Nunca** copiar filas, correos, hashes ni sesiones del entorno desplegado a tests, fixtures, PR o Linear.
- **Limpieza:** solo por id y en orden de FKs, sin `TRUNCATE` ni `CASCADE` masivo, y siempre sobre una base desechable.
- **CI** (`api-ci`) levanta `postgres:17.12`, carga `schema_pg_real.sql`, valida las precondiciones y corre con `REQUIRE_PG_INTEGRATION=1`. Si falta la BD, las pruebas **fallan**; un *skip* hace fallar el job.

## 8. Evidencia obligatoria en cada PR y ticket de Linear

1. **`curl -i`** contra `uvicorn` en vivo: el caso feliz y al menos un error (401, 403, 404, 409 o 422), mostrando `X-Correlation-ID`.
2. **Consulta real con `psql`** que muestre la fila creada o leída. Solo datos sintéticos: nunca hashes, sesiones ni correos reales.
3. **`pytest` contra la BD real** con `REQUIRE_PG_INTEGRATION=1`: 0 fallos y **0 skipped**.
4. **`ruff check apps/api/`** sin errores. Para cambios de rutas, además `python scripts/export_candidate_openapi.py --check contracts/openapi/gateway-candidate.json`.
5. **Capturas** si el cambio se ve en la web.

Un ticket sin las evidencias 1 a 4 no pasa a "Done".

## 9. Levantar PostgreSQL local (3 comandos)

```bash
docker run -d --name aquabloom-pg-real-dev -e POSTGRES_USER=aquabloom -e POSTGRES_PASSWORD=aquabloom_dev -e POSTGRES_DB=aquabloom -p 127.0.0.1:5433:5432 postgres:17.12
docker exec -i aquabloom-pg-real-dev psql -q -o /dev/null -v ON_ERROR_STOP=1 -U aquabloom -d aquabloom < apps/api/tests/schema_pg_real.sql
REQUIRE_PG_INTEGRATION=1 TEST_DATABASE_URL=postgresql://aquabloom:aquabloom_dev@127.0.0.1:5433/aquabloom DATABASE_URL=postgresql://aquabloom:aquabloom_dev@127.0.0.1:5433/aquabloom JWT_SECRET=dev-secret-local-de-al-menos-32-caracteres ENVIRONMENT=development PYTHONPATH=. pytest apps/api/tests/test_pg_core_base.py -v
```

- **Antes:** `pip install -r apps/api/requirements.txt`.
- **Si el contenedor recién se creó:** esperar a `docker exec aquabloom-pg-real-dev pg_isready -U aquabloom` antes del segundo comando.
- **Las suites de satellite y scientific se corren por separado**, porque comparten el nombre de paquete `tests`.
