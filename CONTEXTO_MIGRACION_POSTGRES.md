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
| `public.user_mfa`, `public.mfa_recovery_codes`, `public.login_attempts` | `encrypted_secret`, `enabled`, `last_counter` · `code_hash` · `key`, `attempts`, `window_start` | MFA y rate limiting existentes. **No inventar algoritmos.** Cifrado y reglas: ver §4, "Decisión: cifrado de `public.user_mfa.encrypted_secret`". |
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
| `revoke_auth_session(id, user_id)` / `revoke_all_user_sessions(user_id, connection=conn)` | Logout = `DELETE`. Con `connection`, la revocación ocurre en la transacción del llamador (p. ej. al confirmar MFA). |
| `create_access_token(user_id, email, role, session_id)` | Incluir `sid` para que el logout invalide el access token. |
| `get_current_user` | Lee `public.users` + `profiles`. Rechaza usuarios inexistentes o `inactive`, sesiones `sid` borradas o vencidas, y MFA habilitada sin verificar. **El rol sale de la BD, no del token.** |
| `get_user_memberships` / `require_organization_role(...)` | Solo membresías efectivas: usuario, membresía y organización `active`. **El rol global no da acceso a otras organizaciones.** |

Pendientes declarados, que no son parte de la Base P0:

- **Hashes `scrypt-v1$…` del entorno desplegado:** `verify_password` los **rechaza** hasta incorporar sus parámetros exactos (N, r, p, dklen, codificación) con un vector sintético. **No inventar parámetros.**
- **MFA para el rol `administrador` en producción** (el contrato lo exige para el "acceso normal", con una "sesión de vinculación MFA"): no está implementado. Hoy el MFA es opcional para todos los roles.

### Guardas reutilizables (`apps/api/app/core/security_guards.py`)

| Guarda | Uso | Error |
|---|---|---|
| `require_recent_session(minutes=5)` | Sesión del token (`sid`) iniciada hace menos de 5 minutos. Para `POST`/`PUT`/`PATCH`/`DELETE` administrativos y el alta de MFA. | 401 `SESSION_REQUIRED` (token sin `sid`) o `SESSION_NOT_RECENT` |
| `require_recent_mfa(minutes=5)` | Además, la sesión se verificó con segundo factor (`auth_sessions.mfa_verified`). Para las operaciones **MFA reciente** de biblioteca e informes. | 401 `MFA_REQUIRED` o `MFA_NOT_RECENT` |
| `consume_attempt(key, max_attempts=…, window_seconds=…)` / `release_attempt(key)` / `clear_attempts(*keys)` | Límite por ventana fija sobre `public.login_attempts`. **Cuenta primero y decide después:** el upsert atómico suma el intento antes de validar y responde 429 si supera el máximo. | 429 + `Retry-After` (segundos) |

- Se usan como dependencia: `user: dict = Depends(require_recent_mfa())`. Ya incluyen `get_current_user`.
- **No hay bypass por ambiente:** en desarrollo y staging también se exigen. En producción coinciden con el contrato; en otros ambientes son igual de estrictos. Para las pruebas, `create_pg_session(user, mfa_verified=True)`.
- **Contar antes de validar** (no "leer el contador y sumar si falla"): si se lee primero, N solicitudes simultáneas ven `attempts < máximo` y todas se validan. El upsert sobre la PK `key` serializa los incrementos, así que como máximo `max_attempts` solicitudes se validan por ventana, aunque lleguen a la vez (cubierto por pruebas con 10 solicitudes concurrentes).
- El intento se cuenta en su propia transacción, así queda registrado aunque la operación se revierta. El éxito llama a `clear_attempts`. `release_attempt` devuelve un intento que no era una adivinanza: el login con la clave correcta al que le falta el segundo factor.
- Las claves no guardan correos en claro: `login_rate_limit_key(email)` usa su SHA-256.
- **Limitación conocida (bloqueo por terceros):** la clave del login es solo el correo. Con 5 intentos fallidos, cualquiera puede dejar al dueño de la cuenta 15 minutos sin entrar, incluso con la clave correcta. Se acepta para el piloto. Mejora futura: combinar el correo con la IP del cliente (detrás del proxy de Kubero hay que leer la IP confiable de `X-Forwarded-For`) o sumar un límite global por IP.

### MFA TOTP y códigos de recuperación (`domains/identity/*_mfa.py`)

| Regla | Detalle |
|---|---|
| TOTP | RFC 6238 con la biblioteca estándar (`hmac`, SHA-1, 6 dígitos, pasos de 30 s, ±1 paso de tolerancia). Secreto aleatorio de 160 bits en base32. |
| Un código, un uso | Un paso TOTP solo sirve si es mayor que `user_mfa.last_counter`, que se actualiza en la misma transacción que crea la sesión. |
| `POST /auth/mfa/enroll` | Sesión de menos de 5 minutos. Crea o reinicia la vinculación pendiente (`enabled = false`), que vence a los 600 s. Si el MFA ya está activo, 409. Máximo 5 solicitudes cada 15 minutos (429). |
| `POST /auth/mfa/confirm` | `{code}` de seis dígitos ASCII. Código inválido o vinculación vencida: 401. Sin vinculación pendiente: 409. En **una** transacción: activa el MFA, guarda el hash de 10 códigos de recuperación, revoca todas las sesiones y emite una nueva con `mfa_verified = true`. Máximo 5 intentos cada 15 minutos, contados antes de validar (429). Si el secreto pendiente no se puede descifrar, por ejemplo porque se rotó la clave, responde 401 `MFA_ENROLLMENT_EXPIRED` y lo registra con `logger.warning`. |
| Códigos de recuperación | 10 códigos `XXXX-XXXX-XXXX-XXXX` (base32, 80 bits). Se muestran una sola vez; en `mfa_recovery_codes.code_hash` queda su SHA-256. Cada uno se borra al usarse. Al comparar se ignoran guiones, espacios y mayúsculas. |
| Login | Con MFA activo exige `second_factor` (TOTP o código de recuperación). Sin él: 401 `MFA_REQUIRED` (el intento se devuelve). Inválido: 401 `INVALID_SECOND_FACTOR`. Máximo 5 intentos no exitosos por correo cada 15 minutos, contados antes de validar; después, 429 con `Retry-After`, aunque la clave sea correcta. Un login exitoso limpia el contador. |

### Decisión: cifrado de `public.user_mfa.encrypted_secret`

**Decidido (Tanda 2): AES-256-GCM con la biblioteca `cryptography`**, ya declarada en `apps/api/requirements.txt`. Antes llegaba como dependencia de `PyJWT[crypto]`.

| Elemento | Valor |
|---|---|
| Algoritmo | AES-256-GCM (`cryptography.hazmat.primitives.ciphers.aead.AESGCM`), cifrado autenticado. |
| Clave | `MFA_ENCRYPTION_KEY`: base64url de 32 bytes, distinta por ambiente y **nunca** en el repositorio. Sin ella, `/auth/mfa/*` y el TOTP del login responden 503; los códigos de recuperación siguen funcionando. Una clave mal formada impide arrancar la API. La validación es estricta y vive en una sola función, `core.config.decode_mfa_encryption_key`: solo admite el alfabeto base64url con `=` opcional al final y rechaza cualquier otro carácter. |
| Nonce | 12 bytes aleatorios en cada cifrado. |
| Dato asociado (AAD) | `aquabloom-sur:user_mfa:<user_id>`: un secreto copiado a la fila de otro usuario no se descifra. |
| Formato guardado | `v1:<nonce base64url>:<cifrado+tag base64url>`. El prefijo permite rotar clave o esquema más adelante (`v2`). |
| Código | `apps/api/app/domains/identity/domain_mfa.py` (`encrypt_totp_secret`, `decrypt_totp_secret`, `load_mfa_key`, `generate_mfa_key`). |

Generar una clave:
```bash
python -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"
```

**Por qué esta opción y no otra:**
- **Fernet** (la otra opción de `cryptography`) también es segura, pero usa AES-128 en modo CBC + HMAC y no admite datos asociados. Con AES-GCM el secreto queda **ligado a su usuario** sin código extra.
- **Solo la biblioteca estándar:** Python no trae AES. Armar un cifrado propio con `hmac`/`hashlib` sería "inventar algoritmos", que la §1 prohíbe.
- **`pgcrypto` en PostgreSQL:** exige una extensión y una migración en el servidor desplegado, y deja la clave viajando en cada consulta SQL.
- **Guardar el secreto en claro:** cualquier respaldo o filtración de la BD permitiría generar códigos válidos.

**Antes de desplegar en Kubero (obligatorio):**
1. Quien administra Kubero revisa `SELECT count(*) FROM public.user_mfa;` y `SELECT count(*) FROM public.mfa_recovery_codes;`.
2. Si hay filas creadas por otro sistema, su formato no es `v1:` y **no se pueden descifrar**: esas cuentas no podrán entrar con TOTP ni con sus códigos antiguos. Hay que acordar con el equipo cómo volver a enrolarlas (por ejemplo, desactivar su MFA para que repitan `enroll` + `confirm`). No se inventan parámetros para leer el formato anterior.
3. Definir `MFA_ENCRYPTION_KEY` en Kubero como secreto. **Perder o cambiar la clave invalida todos los MFA activos**: guardarla en el gestor de secretos del equipo.

## 5. GeoJSON en JSONB (lagos y estaciones)

- **Escribir:** `Jsonb({"type": "Polygon", "coordinates": [[[lon, lat], ...]]})` y `Jsonb({"type": "Point", "coordinates": [lon, lat]})`. Validar en el servicio: tipo, números finitos, rangos y anillo cerrado.
- **Leer:** seleccionar `geom` o `point` directamente; ya llegan como `dict`. **No** usar `ST_AsGeoJSON` sobre jsonb y **no** serializar dos veces.
- **No escribir columnas generadas:** `lakes.is_active` se cambia vía `status`, y `scenes.capture_date` vía `acquisition_date`.
- **Geoprocesamiento** (solo si se confirma PostGIS en el servidor): `ST_SetSRID(ST_GeomFromGeoJSON(geom::text), 4326)`. Almacenar geometrías nativas requiere una migración de diseño aparte.
- **Ámbito organizacional:**
  - Un lago con `organization_id` NULL **no** es público por defecto: hay que respetar la política vigente.
  - **Política vigente (decisión de equipo, #363):** en los recursos con ámbito organizacional (por ahora, observaciones espectrales), un lago con `organization_id` NULL solo lo puede usar el **administrador global** (`public.users.role` = `administrador`). El resto de los usuarios recibe 403.
  - En un lago **con** organización, el acceso exige una membresía efectiva en esa organización (usuario, membresía y organización activos). El rol global **no** concede acceso a organizaciones ajenas.
  - La organización se obtiene del lago, no de un header. `X-Organization-ID` es opcional: si llega y no coincide con la organización del lago, 403.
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
- **Límite de intentos:** `create_pg_user` ya registra sus claves de `public.login_attempts` para borrarlas. Si una prueba falla un login con un correo que no es de un usuario creado, debe llamar a `pg_cleanup.track_login_email(email)`.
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
