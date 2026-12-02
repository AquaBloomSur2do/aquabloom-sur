# Análisis final: limpieza de código, flujo de un dato y archivos `.pyc`

Rama: `chore/limpieza-codigo` (desde `main` en `75b2e70`). Fecha: 2026-12-02.

Este documento tiene tres partes:

1. [Limpieza de código](#1-limpieza-de-código): qué se eliminó, por qué y qué queda pendiente.
2. [Estudio: el viaje de un dato](#2-estudio-el-viaje-de-un-dato-de-la-web-a-postgresql-y-de-vuelta): de la web a PostgreSQL y de vuelta, capa por capa.
3. [Por qué hay tantos archivos `.pyc`](#3-por-qué-hay-tantos-archivos-pyc).

---

## 1. Limpieza de código

### 1.1 Resumen

| Medida | Valor |
| --- | --- |
| Archivos afectados | 269 (198 eliminados, 69 modificados, 2 nuevos: este informe y `errors_controller_library.py`) |
| Líneas | +≈ 500 / −≈ 33 100 |
| Pruebas API (PostgreSQL 17.12 real) | 1104 pasan, 1 omitida (`tests/integration/test_s3_81_recovery.py`, necesita un entorno restaurado; ya se omitía antes) |
| Pruebas web (Vitest) | 300 de 300 pasan (42 archivos) |
| `ruff check` (API, scripts, ops, tests) | sin errores |
| `pnpm run lint`, `tsc -b`, `pnpm run build` | sin errores |
| Contrato OpenAPI | regenerado; `export_candidate_openapi.py --check` pasa (68 rutas) |
| `git grep -i supabase` fuera de `docs/` | solo los patrones del escáner de secretos (ver §1.4) |

La regla fue **no romper nada**: cada archivo se borró solo después de comprobar con `git grep` que ninguna ruta, prueba, script ni workflow lo usaba. Las pruebas que validaban código eliminado se borraron o se reescribieron sobre lo que queda.

### 1.2 Qué se eliminó y por qué

| Qué | Por qué sobraba |
| --- | --- |
| `apps/satellite/` y `apps/scientific/` (microservicios completos) | No se despliegan: Kubero solo corre `api`, `web` y `satellite-estimation-worker`. La adquisición Sentinel-2 vive en `apps/api/app/domains/acquisition`. |
| `apps/api/app/gateway/controller_gateway.py` y `service_gateway.py` | Proxy HTTP hacia esos dos servicios. Sin ellos, solo devolvía 502/503. |
| Sondas HTTP de `health_gateway.py` | `/api/v1/health/dependencies` y `/api/v1/gateway/health` respondían **503 en producción** porque consultaban servicios que no existen. Ahora solo revisan PostgreSQL. |
| `supabase/` (2 migraciones) y `database/` (49 migraciones, *bootstrap* y pruebas) | Esquema de la época de Supabase (`auth.users`, RLS). La fuente de verdad es `apps/api/tests/schema_pg_real.sql`. |
| `scripts/run_staging_migrations.py` y `scripts/verify_isolated_schema_restore.py` (y sus pruebas) | Aplicaban o verificaban esas migraciones. |
| `identity/model_identity.py` y `service_identity.py` | Usaban `from supabase import Client`. Solo los llamaban dos endpoints internos muertos (`/internal/v1/users/{id}/profile` y `/organizations/{id}/memberships/{user_id}`), que también se quitaron. |
| Biblioteca vieja de A4: `controller_library`, `domain_library`, `model_library`, `service_library`, `schemas_library`, `review_requests_*` (5) y `version_reviews_*` (5) | Dependían de `supabase = None` y respondían siempre 503. **Decisión del equipo:** esta rama se integra al cierre, después de que A4 (AQU-501) tenga su versión sobre PostgreSQL. Se borraron también sus 6 archivos de prueba y `contracts/openapi/library.yaml`. |
| `supabase = None` en `core/database.py` y la opción `library_module_enabled` | Solo existían para esos controladores. |
| Configuración muerta en `core/config.py` | `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_JWT_SECRET`, `SATELLITE_SERVICE_URL`, `SCIENTIFIC_SERVICE_URL`, `CORE_API_URL`, `GATEWAY_*` y sus validadores de URL. |
| Alias `verify_supabase_jwt` y `optional_verify_supabase_jwt` | El primero era un alias de `verify_bearer_token`; el segundo se renombró a `optional_verify_bearer_token` en 13 archivos. |
| Dependencias de `requirements.txt` | `supabase`, `redis`, `httpx2` y un `python-multipart` duplicado. Ninguna se importaba. |
| Primer argumento `None` de `get_dataset_version_for_training` y `get_dataset_provenance_for_training` | Era el antiguo cliente de Supabase y ya no se usaba. |
| Código sin referencias | `StationErrorDetail`, `StationRow`, `generate_deterministic_checksum`, `ImportCreate` y `service_preview.is_available`. |
| Web: `CsvUploadForm.tsx` (312 líneas) y `LakePolygon.tsx` | Ninguna página los monta. |
| Web: `types/auth.ts` (tipos de Supabase Auth, con `auth_id` y roles viejos), `types/index.ts` y 9 tipos sin uso | Nadie los importa. |
| Web: `submitLibraryVersionForReview` y `decideLibraryReviewRequest` | Apuntaban a rutas eliminadas y ninguna pantalla los usaba. |
| `compose.staging.yaml`, y Redis, satellite, scientific y el `core` duplicado en `compose.yaml` | Servicios inexistentes. El `compose.yaml` queda con API y web. |
| CI: job `satellite-ci`, `pip install` de satellite y `redis`, y variables `SUPABASE_*` | El ruleset de `main` no exige ese check, así que quitarlo no bloquea PR. |
| `apps/.env.example` y las líneas `SUPABASE_*` y `SATELLITE_*` del `.env.example` raíz | Plantillas obsoletas. Solo se tocaron plantillas; ningún `.env` real. |

### 1.3 Código repetido

- **`_rule_error_body` / `_rule_error_response`** estaban copiadas en 4 controladores de biblioteca (`files`, `moderation`, `resources` y `versions`). Ahora viven una sola vez en `apps/api/app/domains/library/errors_controller_library.py`.
- Quedan dos duplicados pequeños (4 líneas): `_lake_not_found` en escenas y vista previa, y `strip_not_empty` en escenas y observaciones. Se dejaron así, porque unirlos acoplaría dominios distintos por muy poco.

### 1.4 Lo que queda a propósito

| Qué | Motivo |
| --- | --- |
| Patrones `SUPABASE_*` y `sb_secret_` en `scripts/run_candidate_ci.py` y `apps/ops/drill_results.py` | Son **detectores de secretos**. Las claves viejas de Supabase pueden seguir en archivos `.env` del equipo, y estos patrones evitan que alguien las suba o las imprima por error. |
| `docs/` históricos | Acordado: no se tocan. El README ya avisa que los documentos sobre Redis, satellite/scientific y Supabase son históricos. |
| Esquemas `satellite.*` y `scientific.*` de PostgreSQL | **No son los microservicios borrados**: son esquemas de la base que la API sí usa (escenas, estimaciones, trabajos). |
| `contracts/openapi/estimations-jobs-candidate.yaml` | Lo enlazan documentos históricos. Su texto ahora dice que esas rutas eran del servicio eliminado. |
| Funciones web de moderación (`listResourceAudit`, `reportVersion`, `listResourceReports`, `resolveResourceReport`) y `access_model_library.get_version_access` / `is_version_visible` | Son código nuevo sobre PostgreSQL que todavía no tiene pantalla. Lo más probable es que lo use A4; borrarlo chocaría con su trabajo. |
| Web `reviewLibraryVersion` y la sección de revisión en `Library.tsx` | Llama a `POST /library/versions/{id}/reviews`, que ya no existe (antes daba 503; ahora, 404). **A4 debe apuntarla a su ruta nueva.** |

### 1.5 Cambios visibles para clientes y despliegue

- **`GET /api/v1/health/dependencies`:** `dependencies` solo trae `database`, y desaparece `http_status`.
- **`GET /api/v1/gateway/health`:** `dependencies` solo trae `core_database`. En producción pasa de **503 a 200** si PostgreSQL está bien.
- **El healthcheck de Kubero** usa `/api/v1/health`, que no cambió.
- **Rutas eliminadas del contrato** (la API ya no las expone; antes respondían 503):
  - `/library/status`
  - `/library/review-requests`
  - `/library/review-requests/{id}/decision`
  - `/library/versions/{id}/publish`
  - `/library/versions/{id}/review-requests`
  - `/library/versions/{id}/reviews`
  - las dos rutas internas de identidad
- **Variables que se pueden borrar en Kubero** (la API ya no las lee; dejarlas no rompe nada, porque `Settings` usa `extra="ignore"`): `SUPABASE_URL`, `SUPABASE_KEY`, `SUPABASE_JWT_SECRET`, `SATELLITE_SERVICE_URL`, `SCIENTIFIC_SERVICE_URL`, `CORE_API_URL`, `GATEWAY_UPSTREAM_TIMEOUT_SECONDS`, `GATEWAY_CONNECT_TIMEOUT_SECONDS`, `GATEWAY_MAX_REQUEST_BODY_BYTES` y `LIBRARY_MODULE_ENABLED`.
- **`Dockerfile` de la API:** ya no copia `apps/satellite` ni `apps/scientific`.
- **`.gitignore`:** ahora ignora `.venv*/`, `.pytest_cache/` y `.ruff_cache/`. Antes `apps/api/.venv` (279 MB) aparecía como archivo nuevo y un `git add -A` lo habría subido.

---

## 2. Estudio: el viaje de un dato de la web a PostgreSQL y de vuelta

Ejemplo real: **un investigador crea una estación de monitoreo en un lago** (`POST /api/v1/lakes/{lake_id}/stations`). Después se ve el viaje de vuelta, cuando la web vuelve a pedir las estaciones (`GET`).

### 2.1 Mapa general

```text
 NAVEGADOR (apps/web)                                   API (apps/api)                                   POSTGRESQL
 ───────────────────                                    ──────────────                                   ──────────
 pages/StationForm.tsx                                  main.py
   │ arma el JSON                                         │ CORS + correlation_middleware
   ▼                                                      ▼
 services/apiClient.ts ── HTTP POST + Bearer JWT ──►   controller_stations.py  ◄── core/auth.py (¿quién es? ¿puede?)
   (token, correlation id,                                │ FastAPI valida el JSON con schemas_stations.StationCreate (DTO)
    refresh, errores)                                     ▼
                                                        service_stations.py  ── abre UNA transacción (core/database.py)
                                                          │        │
                                                          │        ▼
                                                          │      domain_geo.py   (¿el punto cae dentro del polígono del lago?)
                                                          ▼
                                                        model_stations.py ── SQL parametrizado ──────────►  public.stations
                                                          │                                                public.audit_events
                                                          ◄──────────── fila como dict (RETURNING) ────────
                                                        service → controller → response_model StationCreated
 toast + navigate(...) ◄── 201 {"id", "message"} ──────  (JSON + X-Correlation-ID)
```

**Regla de oro:** cada capa conoce solo a la de abajo. El controlador no escribe SQL, el modelo no sabe de HTTP y el dominio no sabe de nada externo.

### 2.2 Ida: de la pantalla a la base de datos

**Paso 1 · La pantalla arma el dato** (`apps/web/src/pages/StationForm.tsx`)

El formulario valida en el navegador (latitud entre −90 y 90, longitud entre −180 y 180) y llama al cliente HTTP:

```ts
await apiClient.post(`lakes/${lakeId}/stations`, {
  code: code.trim(),
  name: name.trim(),
  description: description.trim() || null,
  latitude: coordinates.latitude,
  longitude: coordinates.longitude,
});
```

Validar en la web mejora la experiencia, pero **no da seguridad**: la API vuelve a validar todo.

**Paso 2 · El cliente HTTP** (`apps/web/src/services/apiClient.ts`)

Todas las llamadas de la web pasan por `request()`:

- Antepone la URL base (`VITE_API_URL`, por defecto `http://localhost:8000/api/v1`).
- Agrega `Authorization: Bearer <access token>`, que guarda `authSession.ts` en `sessionStorage`.
- Agrega `X-Correlation-ID`, un id para rastrear esta petición en los logs de la API.
- Si la API responde **401 por token vencido**, renueva la sesión una vez (`refreshSession()` → `POST /auth/refresh`) y reintenta. Si responde **401 por MFA** (`MFA_REQUIRED` o `MFA_NOT_RECENT`), no renueva ni cierra la sesión: avisa que falta el segundo factor.
- Si la respuesta es un error, lanza un `ApiError` con `status`, `code`, `message` y `correlation_id` leídos del cuerpo estándar de la API.

**Paso 3 · Entrada a la API** (`apps/api/app/main.py`)

`main.py` arma la aplicación:

- **`lifespan`** abre el pool de conexiones a PostgreSQL al arrancar (`init_db_pool()`).
- **`CORSMiddleware`** permite que el navegador en `localhost:5173` (o el dominio de la web) llame a la API.
- **`correlation_middleware`** toma o genera el `X-Correlation-ID`, lo pone en los logs y lo devuelve en la respuesta.
- **`register_exception_handlers`** (`core/handlers.py`) hace que todo error salga con el mismo formato.
- **`app.include_router(...)`** registra cada dominio. Aquí, `stations_router`.

**Paso 4 · El controlador** (`apps/api/app/domains/catalog/controller_stations.py`)

```python
@router.post("/api/v1/lakes/{lake_id}/stations", status_code=201, response_model=StationCreated, ...)
def create_station(
    lake_id: UUID,                                                # de la URL; si no es UUID → 422
    payload: StationCreate,                                       # del cuerpo JSON → DTO validado
    _principal: dict = Depends(require_catalog_create_permission),  # autenticación + permiso
) -> dict:
    try:
        station = service_stations.create_station(lake_id, payload, actor_id=_principal["user_id"])
    except service_stations.LakeNotFoundError:
        raise HTTPException(404, "El lago no existe o no está activo.")
    except service_stations.StationCodeConflictError:
        raise HTTPException(409, "El código de la estación ya existe para este lago.")
    ...
    return {"id": station["id"], "message": "Estación creada exitosamente."}
```

Antes de ejecutar una sola línea de la función, FastAPI resuelve tres cosas:

1. **Parámetros de ruta:** convierte `lake_id` a `UUID`.
2. **Cuerpo:** valida el JSON contra `StationCreate`. Si falta `code` o la latitud es 200, responde **422** sin llegar al servicio.
3. **Dependencias (`Depends`):** ejecuta la cadena de seguridad del paso 5.

El controlador solo **traduce**: errores del servicio a códigos HTTP, y el resultado al formato de salida. No decide reglas ni toca la base de datos.

**Paso 5 · Seguridad** (`apps/api/app/core/auth.py` y `core/permissions.py`)

```text
require_catalog_create_permission
  └─ get_current_principal         → identidad "limpia": rol tomado de PostgreSQL, no del token
       └─ get_current_user         → lee public.users + profiles; rechaza usuario inactivo,
            │                        sesión borrada o vencida, o MFA pendiente
            └─ verify_bearer_token → verifica la firma HS256, exp, iss=aquabloom-sur,
                                     aud=aquabloom-api y sub (JWT propio, sin Supabase)
```

Al final, `has_permission(principal, "catalog:create")` revisa la matriz de roles. Si no alcanza, responde **403**; sin token o con token inválido, **401**.

**Paso 6 · El DTO de entrada** (`apps/api/app/domains/catalog/schemas_stations.py`)

Un **DTO** (*Data Transfer Object*) es la forma exacta que puede tener un dato al cruzar el límite HTTP. En FastAPI son clases Pydantic en `schemas_*.py`:

```python
class StationCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=100)
    name: str = Field(..., min_length=1, max_length=255)
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    description: str | None = None
    status: StationStatus | None = "active"
```

Cumple tres funciones a la vez:

- valida la entrada;
- documenta el contrato en `/docs` y en `contracts/openapi/gateway-candidate.json`;
- entrega al servicio un objeto tipado (`payload.latitude` es `float`, nunca `"abc"`).

**Paso 7 · El servicio** (`apps/api/app/domains/catalog/service_stations.py`)

El servicio es el **caso de uso**: coordina los pasos y controla la transacción.

```python
def create_station(lake_id, data: StationCreate, *, actor_id):
    code, name = data.code.strip(), data.name.strip()
    try:
        with get_db_connection() as connection:              # 1 conexión, 1 transacción
            lake = model_stations.get_active_lake_geometry(connection, lake_id)
            if lake is None:
                raise LakeNotFoundError(str(lake_id))        # error de negocio, no HTTP
            point = _validated_point(lake["geom"], longitude=data.longitude, latitude=data.latitude)
            station = model_stations.insert_station(connection, lake_id=lake_id, code=code, ...)
            model_stations.insert_station_audit_event(connection, actor_id=actor_id, action="create", ...)
            return station
    except UniqueViolation as exc:
        _raise_if_duplicate_code(exc)                        # → StationCodeConflictError → 409
```

**`get_db_connection()`** (`core/database.py`) presta una conexión del pool y abre `connection.transaction()`. Si todo sale bien hace **COMMIT** al salir del `with`; si algo lanza una excepción hace **ROLLBACK**. Por eso la estación y su evento de auditoría se guardan **juntos o ninguno**.

**Paso 8 · El dominio** (`apps/api/app/domains/catalog/domain_geo.py`)

Son reglas puras del negocio: funciones que reciben datos y devuelven una respuesta, sin base de datos ni HTTP. Por eso se prueban fácilmente.

```python
polygon = domain_geo.validate_polygon_geometry(lake_geometry)     # ¿el GeoJSON del lago es válido?
covered = domain_geo.point_is_covered_by_polygon(polygon, lon, lat)  # ¿el punto está dentro?
```

Si el punto cae fuera del lago, el servicio lanza `StationOutsideLakeError` y el controlador la convierte en **422**.

**Paso 9 · El modelo** (`apps/api/app/domains/catalog/model_stations.py`)

Es el **único lugar con SQL**. Recibe la conexión del servicio, así que participa en su transacción:

```python
def insert_station(connection, *, lake_id, code, name, point, description, status):
    return connection.execute(
        """
        INSERT INTO public.stations (lake_id, code, name, point, description, status)
        VALUES (%s, %s, %s, %s, %s, %s)
        RETURNING id, lake_id, code, name, point, description, status, created_at, updated_at
        """,
        (str(lake_id), code, name, Jsonb(point), description, status),
    ).fetchone()
```

- **`%s` parametrizado:** psycopg envía los valores por separado, así que no hay inyección SQL.
- **`Jsonb(point)`:** la columna `point` es `jsonb` con un GeoJSON `{"type": "Point", "coordinates": [lon, lat]}`. No se usa PostGIS.
- **`RETURNING`:** devuelve la fila recién creada (con `id` y fechas que genera la base) sin otra consulta.
- **`dict_row`:** el pool se configura así en `core/database.py`, por lo que cada fila llega como `dict` de Python.

**Paso 10 · PostgreSQL**

La base aplica sus propias reglas: `UNIQUE (lake_id, code)`, la FK a `public.lakes` y el `CHECK` de que `point` sea un GeoJSON `Point`.

- Si la base rechaza el dato, psycopg lanza `IntegrityError`.
- El servicio reconoce las violaciones que conoce: `UniqueViolation` → 409.
- El resto lo clasifica el handler global: FK → 422 `INVALID_REFERENCE`, CHECK → 422 `CONSTRAINT_VIOLATION`.
- Si PostgreSQL no responde, `DatabaseUnavailableError` → **503**.
- Nunca se exponen SQL ni valores al cliente.

### 2.3 Vuelta: de la base de datos a la pantalla

1. **Modelo → servicio:** `insert_station` devuelve un `dict` (`{"id": UUID(...), "code": "E-01", "point": {...}, ...}`). Al salir del `with` se hace el COMMIT.
2. **Servicio → controlador:** el servicio devuelve ese `dict`. El controlador arma la respuesta `{"id": ..., "message": "Estación creada exitosamente."}`.
3. **DTO de salida:** `response_model=StationCreated` hace que FastAPI valide y serialice la respuesta (`UUID` → texto, fechas → ISO 8601) y **descarte cualquier campo que no esté en el DTO**. Así nunca se filtra, por accidente, una columna interna.
4. **Middleware:** `correlation_middleware` agrega `X-Correlation-ID` a la respuesta. CORS agrega sus cabeceras.
5. **Red:** `HTTP 201 Created` con el JSON.
6. **Cliente HTTP:** `apiClient.request()` recibe 2xx, hace `res.json()` y lo devuelve tipado a quien llamó.
7. **Pantalla:** `StationForm.tsx` muestra `toast.success('Estación creada.')` y navega a `/lakes/{lakeId}`.
8. **Lectura:** esa página pide `GET /api/v1/lakes/{lakeId}/stations`. El viaje se repite con `model_stations` → `SELECT` → `service_stations.list_stations` → `response_model=list[StationOut]`. `StationOut` convierte `point` en `GeoJSONPoint` y la web lo dibuja en el mapa.

**Si algo falla en la vuelta**, por ejemplo un código repetido:

- el servicio lanza `StationCodeConflictError`;
- el controlador la convierte en `HTTPException(409, ...)`;
- `core/handlers.py` arma el cuerpo estándar `{"error": "HTTP Error", "message": "El código de la estación ya existe para este lago.", "correlation_id": "..."}`;
- `apiClient` lo convierte en `ApiError`;
- la pantalla muestra `submitError.message` en un toast.

Con el `correlation_id` se encuentra la misma petición en los logs de la API.

### 2.4 Glosario rápido de capas

| Capa | Archivo | Pregunta que responde | Puede usar | No puede usar |
| --- | --- | --- | --- | --- |
| Página o componente | `apps/web/src/pages/*.tsx` | ¿Qué ve y escribe el usuario? | servicios web | `fetch` directo |
| Servicio web | `apps/web/src/services/*.ts` | ¿A qué ruta llamo y con qué forma? | `apiClient` | estado de React |
| Cliente HTTP | `apps/web/src/services/apiClient.ts` | ¿Cómo hablo con la API (token, refresh, errores)? | `authSession` | lógica de negocio |
| Tipos web | `apps/web/src/types/*.ts` | ¿Qué forma tiene la respuesta en TypeScript? | — | — |
| Controller | `controller_*.py` | ¿Qué ruta HTTP es, quién puede usarla y qué código devuelvo? | schemas, service, `Depends` | SQL |
| Schemas (DTO) | `schemas_*.py` | ¿Qué forma tiene el dato al entrar y al salir? | Pydantic | base de datos |
| Service | `service_*.py` | ¿Qué pasos tiene el caso de uso y en qué transacción? | domain, model, `get_db_connection` | `Request` o `Response` |
| Domain | `domain_*.py` | ¿Qué regla de negocio se cumple? | Python puro | FastAPI, SQL |
| Model | `model_*.py` | ¿Qué SQL leo o escribo? | psycopg | `HTTPException` |
| Core | `core/*.py` | Lo transversal: configuración, pool, JWT, permisos, formato de errores | — | — |

### 2.5 Cómo seguir un dato en el código

1. En la web, busca la ruta: `grep -rn "stations" apps/web/src/services apps/web/src/pages`.
2. En la API, busca el decorador: `grep -rn '"/api/v1/lakes/{lake_id}/stations"' apps/api/app`.
3. En el controlador, mira el `response_model` (DTO de salida), el tipo del `payload` (DTO de entrada) y la función del servicio que llama.
4. En el servicio, mira qué funciones de `domain_*` y `model_*` usa dentro del `with get_db_connection()`.
5. En el modelo está el SQL. Compara tablas y columnas con `apps/api/tests/schema_pg_real.sql`.
6. Las pruebas del flujo completo contra PostgreSQL real están en `apps/api/tests/test_*_pg.py`; para este ejemplo, `test_stations*_pg.py` y `test_lakes*_pg.py`.

---

## 3. Por qué hay tantos archivos `.pyc`

### 3.1 Qué son

Cuando Python **importa** un módulo, lo compila a *bytecode* y guarda el resultado en `__pycache__/<módulo>.cpython-<versión>.pyc`. Así, la siguiente importación se salta la compilación. Son archivos regenerables y no forman parte del código.

### 3.2 Por qué había miles en este proyecto

Se contaron **7 358** `.pyc`. De esos, **6 914 están dentro de entornos virtuales**:

| Origen | `.pyc` | Tamaño de la carpeta |
| --- | --- | --- |
| `.venv` (Python 3.14) | 2 805 | 336 MB |
| `.venv-pg` (Python 3.14) | 2 360 | 325 MB |
| `apps/api/.venv` (Python 3.12) | 1 749 | 279 MB |
| Código del proyecto (`apps/`, `scripts/`, `tests/`) | 444 | — |

Las causas se multiplican entre sí:

1. **Tres entornos virtuales** con casi las mismas librerías (FastAPI, numpy, rasterio, psycopg, pydantic...). Cada librería instalada trae cientos de módulos y cada uno genera su `.pyc`. Es lo normal en cualquier venv.
2. **Dos versiones de Python (3.12 y 3.14).** El nombre del `.pyc` incluye la versión (`cpython-312`, `cpython-314`), así que el mismo módulo del proyecto se compila **una vez por intérprete**.
3. **pytest reescribe los `assert`.** Para mostrar diffs detallados, pytest recompila cada archivo de prueba y lo guarda con otra etiqueta (`cpython-314-pytest-9.2.0.pyc`, `cpython-312-pytest-9.2.0.pyc`, `cpython-314-pytest-8.4.2.pyc`). Con 3 combinaciones de Python y pytest, cada prueba tenía hasta 4 `.pyc`.
4. **Carpetas fantasma.** Al borrar o mover código (`apps/api/infrastructure`, `domain`, `application`, `catalog`...), git elimina los `.py`, pero `__pycache__/` está ignorado y **se queda**. Había carpetas que solo contenían cachés de código que ya no existía. Se borraron en esta limpieza.

### 3.3 Por qué no es un problema para el repositorio

- **Hay 0 archivos `.pyc` en git.** `.gitignore` ignora `__pycache__/` y `*.py[cod]`.
- **La imagen Docker de la API** define `PYTHONDONTWRITEBYTECODE=1`: en producción no se escriben.
- **Corrección de esta rama:** `.gitignore` no ignoraba los entornos virtuales. Los de la raíz no aparecían solo porque Python 3.13+ crea un `.gitignore` dentro de cada venv nuevo, pero `apps/api/.venv` (Python 3.12) **sí aparecía como archivo nuevo**. Ahora `.gitignore` incluye `.venv*/`, `.pytest_cache/` y `.ruff_cache/`.

### 3.4 Recomendaciones

```bash
# 1. Que tus ejecuciones locales no escriban .pyc (agrégalo a ~/.bashrc)
export PYTHONDONTWRITEBYTECODE=1

# 2. Pytest sin caché ni archivos extra
pytest apps/api/tests -p no:cacheprovider

# 3. Limpiar cachés del proyecto (sin tocar los venvs ni node_modules)
find . \( -name node_modules -o -name '.venv*' \) -prune -o -type d -name __pycache__ -print0 | xargs -0 rm -rf

# 4. Usar UN solo entorno virtual con Python 3.12 (la versión de CI y de la imagen Docker)
#    y borrar los otros dos si nadie los usa: ahorra ~600 MB y elimina los .pyc duplicados.
rm -rf .venv-pg apps/api/.venv   # solo después de confirmar que no se usan
```

---

## 4. Cómo verificar esta rama

```bash
# API
ruff check apps/api scripts apps/ops tests
PYTHONPATH=. REQUIRE_PG_INTEGRATION=1 TEST_DATABASE_URL=... DATABASE_URL=... \
  JWT_SECRET=<32+ caracteres> ENVIRONMENT=development \
  pytest apps/api/tests/ apps/ops/tests tests -q -p no:cacheprovider
JWT_SECRET=solo-para-exportar-openapi-0123456789abcdef DATABASE_URL=postgresql://x:x@127.0.0.1:1/x \
  python scripts/export_candidate_openapi.py --check contracts/openapi/gateway-candidate.json

# Web (desde apps/web)
pnpm run lint && npx tsc -b && pnpm test && pnpm run build

# Restos
git grep -n -i supabase -- ':!docs'   # solo los detectores de secretos (§1.4)
```
