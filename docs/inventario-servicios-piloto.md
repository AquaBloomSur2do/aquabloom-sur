# Inventario de Servicios del Piloto y Staging (`S3-01`)

**Ticket:** `S3-01` *(Inventariar los servicios del piloto)*  
**Contexto:** Sprint 3 · Semana 1 — Contratos y base de cierre  
**Commit base contrastado:** `f082c02`  
**Fuentes técnicas contrastadas:** `compose.yaml`, `compose.staging.yaml`, `docs/despliegue-independiente-satellite.md` (`AQU-240` / `S2-186`), `docs/arquitectura_sprint2.md` y `docs/operacion-minima.md`

---

## 1. Propósito y Comparación con `AQU-240` (`S2-186`)

Este documento consolida el inventario oficial de los **7 servicios contenerizados** que conforman el entorno piloto y de `staging` de **AquaBloom Sur**, comparando la topología verificada en **[S2-186 / AQU-240] Verificar despliegue independiente** (`compose.yaml`) frente a la topología completa de `staging` (`compose.yaml` + `compose.staging.yaml`), y registrando URL interna, versión desplegada y estado operativo de **Core**, **Satellite**, **Scientific** y **scientific-worker**.

### 1.1 Contraste de topología: `S2-186` (base) vs. `staging`

| Dimensión | Topología verificada en `S2-186` (`compose.yaml`) | Topología completa de `staging` (`compose.yaml` + `compose.staging.yaml`) |
| :--- | :--- | :--- |
| **Servicios levantados** | Subconjunto mínimo de 4 servicios (`redis`, `core`, `satellite`, `scientific`) para demostrar despliegue independiente de `satellite`. | Stack completo de **7 servicios** (`redis`, `gateway`, `core`, `satellite`, `scientific`, `scientific-worker`, `web`). |
| **Worker asíncrono** | No desplegado en `compose.yaml`. | Incorpora `scientific-worker` (`python -m apps.scientific.app.worker`) conectado a `redis://redis:6379/0` con *healthcheck* propio. |
| **Punto de entrada y Web** | Consultas directas a `localhost:8001`, `8002` y `8003` sin `gateway` ni `web`. | Expone `web` (`localhost:3000`) y `gateway` (`localhost:5000`) enrutando hacia `core:8001`, `satellite:8002` y `scientific:8003`. |
| **Entorno y versión** | `development` (sin `APP_VERSION` inyectado explícitamente en `compose.yaml`). | `ENVIRONMENT=staging` / `SATELLITE_ENVIRONMENT=staging` y `APP_VERSION=${APP_VERSION:-staging-local}` en los 5 servicios backend/worker. |
| **Conectividad externa a BD** | En `S2-186` (2026-11-24), `core` respondió `200 OK` con `"status":"degraded"` por ausencia de acceso externo a Supabase en esa prueba aislada. | En la comprobación del stack local de `staging` (2026-11-28), los contenedores backend reportan estado `healthy` y `/api/v1/health` responde `"status":"ok"` con conexión exitosa a Supabase. |

### 1.2 Registro oficial de servicios requeridos por `S3-01`

| Servicio | URL interna (`aquabloom-net`) | Versión desplegada (`APP_VERSION` / API) | Estado en `S2-186` (2026-11-24) | Estado en `staging` local (2026-11-28) |
| :--- | :--- | :--- | :--- | :--- |
| **`core`** | `http://core:8001` | `${APP_VERSION:-staging-local}` *(commit base `f082c02` · API `v1`)* | `healthy` *(HTTP 200, `degraded` sin Supabase externo)* | `Up (healthy)` |
| **`satellite`** | `http://satellite:8002` | `${APP_VERSION:-staging-local}` *(commit base `f082c02`)* | `healthy` *(HTTP 200, `"status":"ok"`, `"queue":"connected"`)* | `Up (healthy)` |
| **`scientific`** | `http://scientific:8003` | `${APP_VERSION:-staging-local}` *(commit base `f082c02` · API `v1`)* | `healthy` *(HTTP 200, `"status":"ok"`)* | `Up (healthy)` *(HTTP 200, `"status":"ok"`)* |
| **`scientific-worker`** | Sin endpoint HTTP *(consume `redis://redis:6379/0`)* | `${APP_VERSION:-staging-local}` *(commit base `f082c02`)* | No aplica *(no existe en `compose.yaml`)* | `Up (healthy)` *(ping Redis exitoso)* |

> **Nota sobre trazabilidad de versión:** Si no se exporta `APP_VERSION` antes de ejecutar `docker compose`, `compose.staging.yaml` asigna por defecto `staging-local`. Para registrar el commit exacto en ejecución se debe exportar `APP_VERSION="$(git rev-parse --short HEAD)"` al levantar el stack (ver Sección 6).

---

## 2. Topología de Despliegue y Arquitectura de Red

Todos los contenedores del piloto operan dentro de la red `bridge` dedicada **`aquabloom-net`** con política de reinicio **`restart: unless-stopped`**. El cliente web interactúa con el backend a través del API Gateway; los servicios backend se comunican entre sí por DNS interno de Docker y acceden a los servicios gestionados de **Supabase** (PostgreSQL/PostGIS, Auth y Storage).

```text
                           [ Navegador / Cliente Web ]
                                       │
                                       ▼
                        web (localhost:3000 -> :5173)
                                       │
                                       ▼
                      gateway (localhost:5000 -> :8000)
                   ┌───────────────────┼───────────────────┐
                   ▼                   ▼                   ▼
          core (:8001)         satellite (:8002)     scientific (:8003)
       (Identity, Catalog,     (Scenes, NDCI,        (Training, Inference,
        Ingestion, Dataset)     Observations)         Execution Jobs)
               │                   │       ▲               │       ▲
               │                   │       │               │       │
               │                   ▼       └───────┐       ▼       │
               │               redis (:6379) ◄─────┴───────────────┘
               │                     ▲
               │                     │ (cola scientific:tasks)
               │                     ▼
               │             scientific-worker
               │          (python -m apps.scientific.app.worker)
               │
               └──────────────► [ Supabase Gestionado ] ◄──────────┘
                         (PostgreSQL/PostGIS · Auth JWT · Storage)
```

---

## 3. Inventario Completo de los 7 Servicios del Piloto

Contrastado directamente contra `compose.yaml` y `compose.staging.yaml` en el commit `f082c02`:

| # | Servicio | Rol en el piloto | Definición | Imagen / Contexto y Dockerfile | Comando de ejecución | Puertos (`Host:Contenedor`) | Política de reinicio |
| :-: | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | **`redis`** | Broker de mensajería y cola temporal para `satellite` y `scientific-worker`. | `compose.yaml` | Imagen `redis:7-alpine` | Entrypoint oficial de `redis:7-alpine` | Interno `6379/tcp` *(no publicado al host)* | `unless-stopped` |
| 2 | **`gateway`** | Punto de entrada único `/api/v1/*`, proxy hacia microservicios, CORS y `X-Correlation-ID`. | `compose.yaml` + `compose.staging.yaml` | Contexto `.` · `apps/api/Dockerfile` | `uvicorn apps.api.app.main:app --host 0.0.0.0 --port 8000` | `5000:8000` | `unless-stopped` |
| 3 | **`core`** | Microservicio Core (Identity, Catalog, Ingestion y Dataset) y contratos internos `/internal/v1/*`. | `compose.yaml` + `compose.staging.yaml` | Contexto `.` · `apps/api/Dockerfile` | `uvicorn apps.api.app.main:app --host 0.0.0.0 --port 8001` | `8001:8001` | `unless-stopped` |
| 4 | **`satellite`** | Microservicio satelital independiente (escenas Sentinel-2 preparadas, emparejamiento, NDCI y encolado). | `compose.yaml` + `compose.staging.yaml` | Contexto `./apps/satellite` · `Dockerfile` | `uvicorn apps.satellite.app.main:app --host 0.0.0.0 --port 8002` | `8002:8002` | `unless-stopped` |
| 5 | **`scientific`** | Microservicio científico independiente (trabajos de entrenamiento/estimación, métricas y artefactos). | `compose.yaml` + `compose.staging.yaml` | Contexto `./apps/scientific` · `Dockerfile` | `uvicorn apps.scientific.app.main:app --host 0.0.0.0 --port 8003` | `8003:8003` | `unless-stopped` |
| 6 | **`scientific-worker`** | Proceso consumidor separado de la cola Redis (`scientific:tasks`). | `compose.staging.yaml` | Contexto `./apps/scientific` · `Dockerfile` | `python -m apps.scientific.app.worker` | Sin puertos publicados al host | `unless-stopped` |
| 7 | **`web`** | Interfaz web React/TypeScript (Vite) que consume el API Gateway. | `compose.yaml` | Contexto `./apps/web` · `Dockerfile` | Entrypoint del Dockerfile (`Vite` en puerto `5173`) | `3000:5173` | `unless-stopped` |

---

## 4. Conectividad Interna, Salud y Configuración de `staging`

### 4.1 URLs internas, `depends_on` y *healthchecks*

| Servicio | URL interna en `aquabloom-net` | `depends_on` (condición) | Comando de `healthcheck` | Intervalo / Timeout / Reintentos |
| :--- | :--- | :--- | :--- | :--- |
| **`redis`** | `redis://redis:6379/0` | Ninguno | `["CMD", "redis-cli", "ping"]` | `10s` / `5s` / `5` |
| **`gateway`** | `http://gateway:8000` | `core` (`service_healthy`), `satellite` (`service_healthy`), `scientific` (`service_healthy`) | `python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health')"` | `10s` / `5s` / `5` |
| **`core`** | `http://core:8001` | Ninguno | `python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/api/v1/health')"` | `10s` / `5s` / `5` |
| **`satellite`** | `http://satellite:8002` | `redis` (`service_healthy`) | `python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8002/health')"` | `10s` / `5s` / `5` |
| **`scientific`** | `http://scientific:8003` | Ninguno *(ver brecha #3 en Sección 7)* | `python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8003/api/v1/health')"` | `10s` / `5s` / `5` |
| **`scientific-worker`** | N/A *(consumidor Redis)* | `redis` (`service_healthy`) | `python -c "import os; from redis import Redis; Redis.from_url(os.getenv('REDIS_URL', 'redis://redis:6379/0')).ping()"` | `15s` / `5s` / `3` |
| **`web`** | `http://web:5173` | `gateway` (`service_healthy`) | **No definido** *(ver brecha #5 en Sección 7)* | N/A |

### 4.2 Archivos `env_file` y variables de entorno declaradas en `staging`

| Servicio | `env_file` en Compose (`required`) | Variables en `compose.yaml` | Variables en `compose.staging.yaml` |
| :--- | :--- | :--- | :--- |
| **`redis`** | Ninguno | Ninguna | Sin override |
| **`gateway`** | `./apps/api/.env.example` (`false`), `./apps/api/.env` (`false`) | Ninguna | `ENVIRONMENT=staging`, `APP_VERSION=${APP_VERSION:-staging-local}`, `SATELLITE_SERVICE_URL=http://satellite:8002`, `SCIENTIFIC_SERVICE_URL=http://scientific:8003`, `CORE_API_URL=http://core:8001` |
| **`core`** | `./apps/api/.env.example` (`false`), `./apps/api/.env` (`false`) | Ninguna | `ENVIRONMENT=staging`, `APP_VERSION=${APP_VERSION:-staging-local}`, `SATELLITE_SERVICE_URL=http://satellite:8002`, `SCIENTIFIC_SERVICE_URL=http://scientific:8003` |
| **`satellite`** | `./apps/satellite/.env.example` (`true`), `./apps/satellite/.env` (`false`) | `SATELLITE_REDIS_URL=redis://redis:6379/0` | `SATELLITE_ENVIRONMENT=staging`, `SATELLITE_REDIS_URL=redis://redis:6379/0`, `APP_VERSION=${APP_VERSION:-staging-local}` |
| **`scientific`** | `./apps/scientific/.env.example` (`true`), `./apps/scientific/.env` (`false`) | Ninguna | `ENVIRONMENT=staging`, `CORE_API_URL=http://core:8001`, `REDIS_URL=redis://redis:6379/0`, `APP_VERSION=${APP_VERSION:-staging-local}` |
| **`scientific-worker`** | `./apps/scientific/.env.example` (`true`), `./apps/scientific/.env` (`false`) | N/A *(solo en staging)* | `ENVIRONMENT=staging`, `REDIS_URL=redis://redis:6379/0`, `APP_VERSION=${APP_VERSION:-staging-local}` |
| **`web`** | `./apps/web/.env.example` (`false`), `./apps/web/.env` (`false`) | Ninguna | Sin override *(ver brecha #5 en Sección 7)* |

---

## 5. Dependencias Externas y Contratos Internos

### 5.1 Servicios gestionados de Supabase

| Componente externo | Uso en el piloto | Consumidores autorizados | Observación de seguridad |
| :--- | :--- | :--- | :--- |
| **PostgreSQL + PostGIS** | Persistencia duradera distribuida en esquemas `public` (organizaciones, membresías, lagos, estaciones, muestras, `scientific_jobs`), `dataset` (`datasets`, `versions`, `memberships`, `decisions`, `training_manifests`) y `satellite` (`scenes`, `spectral_observations`). | `gateway`, `core`, `satellite`, `scientific` | Acceso exclusivo de servidor con clave secreta (`SUPABASE_KEY`) y RLS habilitado; Redis no reemplaza la persistencia en PostgreSQL. |
| **Supabase Auth (JWT)** | Emisión y verificación de tokens Bearer de sesión para usuarios de la web y clientes autorizados. | `web` (emisión con `VITE_SUPABASE_ANON_KEY`), `gateway` / `core` / `satellite` / `scientific` (verificación) | El cliente web nunca recibe claves de servicio (`service_role`). |
| **Supabase Storage (buckets privados)** | Almacenamiento de archivos privados en los buckets **`imports`** (ingesta), **`training_files`** (CSV versionados de entrenamiento) y **`model_artifacts`** (artefactos serializados de modelos con checksum SHA-256). | `core` (`imports`, `training_files`) y `scientific` (`model_artifacts`) | Descargas para usuarios autorizados mediante enlaces temporales firmados y control de organización. |

### 5.2 Contratos HTTP internos (`/internal/v1/*`)

- **Propósito:** Mantener la propiedad de datos entre microservicios evitando que `scientific` lea tablas pertenecientes a `core` (`dataset.*`) directamente.
- **Rutas internas principales expuestas por `core` (`http://core:8001`):**
  - Verificación de membresía activa de organización y consulta de versión publicada de dataset para entrenamiento.
  - Descarga controlada del archivo de entrenamiento versionado con verificación de checksum SHA-256.
  - Consulta de procedencia del dataset (`/internal/v1/datasets/versions/{version_id}/provenance`).
- **Seguridad y trazabilidad:** Todas las llamadas internas exigen la cabecera secreta **`X-Internal-Token`** (validada mediante `require_internal_service`, rechazando con `401` si falta o no coincide) y propagan **`X-Correlation-ID`** de extremo a extremo.

---

## 6. Procedimiento Reproducible de Validación

Ejecutar los siguientes comandos desde la raíz del repositorio (`aquabloom-sur`):

### Paso 1. Validar sintaxis y resolución combinada de Compose

```bash
docker compose -f compose.yaml -f compose.staging.yaml config --quiet
```

### Paso 2. Levantar el stack de `staging` inyectando la versión del commit actual

```bash
export APP_VERSION="$(git rev-parse --short HEAD)"
docker compose -f compose.yaml -f compose.staging.yaml up -d --build
```

### Paso 3. Comprobar el estado `healthy` y los metadatos de los contenedores

```bash
docker compose -f compose.yaml -f compose.staging.yaml ps

for svc in redis gateway core satellite scientific scientific-worker web; do
  cid=$(docker compose -f compose.yaml -f compose.staging.yaml ps -q "$svc")
  docker inspect --format "$svc | state={{.State.Status}} | health={{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}} | started={{.State.StartedAt}}" "$cid"
done
```

### Paso 4. Verificar *healthchecks* directos y enrutados a través del Gateway

```bash
# Gateway (público en staging local)
curl -fsS http://localhost:5000/api/v1/health && echo

# Servicios internos (puertos publicados actualmente en staging local)
curl -fsS http://localhost:8001/api/v1/health && echo
curl -fsS http://localhost:8002/health && echo
curl -fsS http://localhost:8003/api/v1/health && echo

# Comprobación de propagación de X-Correlation-ID por el Gateway
curl -fsSI -H "X-Correlation-ID: s3-01-check" http://localhost:5000/api/v1/health | grep -i x-correlation-id
```

### Paso 5. Detener el stack al finalizar la verificación

```bash
docker compose -f compose.yaml -f compose.staging.yaml down
```

---

## 7. Brechas Operativas y Riesgos Registrados para Sprint 3

Las siguientes brechas fueron constatadas directamente en `compose.yaml` y `compose.staging.yaml` (`f082c02`) y quedan trazadas para su cierre progresivo en las tareas del Sprint 3:

| # | Brecha detectada | Evidencia en `compose.yaml` / `compose.staging.yaml` | Impacto / Riesgo | Seguimiento recomendado en Sprint 3 |
| :-: | :--- | :--- | :--- | :--- |
| **1** | **Exposición local en HTTP sin TLS extremo a extremo (`RNF-01`) y publicación directa de puertos internos** | `gateway` (`5000:8000`), `core` (`8001:8001`), `satellite` (`8002:8002`), `scientific` (`8003:8003`) y `web` (`3000:5173`) publican puertos en HTTP plano sobre `localhost`. | En un despliegue remoto no se debe transmitir JWT por `http://` ni exponer puertos internos fuera de la red privada del host. | Mantener el acceso público únicamente vía proxy inverso HTTPS hacia `gateway`/`web` y remover la publicación al host de `8001`, `8002` y `8003` en entornos remotos. |
| **2** | **Acoplamiento transitorio de *build* y *entrypoint* entre `gateway` y `core`** | Ambos servicios comparten `context: .`, `dockerfile: apps/api/Dockerfile` y el mismo entrypoint `apps.api.app.main:app` (diferenciados solo por puerto `8000` vs. `8001`). | Cambios en `apps/api` reconstruyen ambos contenedores y el puente `/api/v1/executions/jobs` corre dentro del proceso `gateway`. | Documentar el límite actual en runbooks de reinicio (`S3-43`) y evaluar separación física cuando el dominio `dataset` o el enrutamiento crezcan. |
| **3** | **Ausencia de `SATELLITE_API_URL` y de `depends_on` en `scientific`** | En `compose.yaml` `scientific` no declara `depends_on`; en `compose.staging.yaml` define `CORE_API_URL` y `REDIS_URL`, pero no `SATELLITE_API_URL` ni `depends_on` hacia `core`/`redis`. | `scientific` puede iniciar antes de que `core` o `redis` estén saludables y no tiene URL inyectada si necesita consultar directamente a `satellite`. | Añadir `depends_on` condicionado a `service_healthy` (`core`, `redis`) y declarar `SATELLITE_API_URL` cuando exista consumo directo desde `scientific`. |
| **4** | **Ausencia de `CORE_API_URL` y `SATELLITE_API_URL` en `scientific-worker`** | En `compose.staging.yaml`, `scientific-worker` solo recibe `ENVIRONMENT`, `REDIS_URL` y `APP_VERSION`. | Si el worker pasa a ejecutar tareas que consulten `core` o `satellite`, fallará por falta de URLs internas configuradas. | Inyectar `CORE_API_URL` y `SATELLITE_API_URL` en `compose.staging.yaml` antes de migrar trabajos de `/api/v1/executions` al worker Redis. |
| **5** | **Falta de `healthcheck` y configuración de `staging` para `web`** | `web` no define bloque `healthcheck` en `compose.yaml` y no tiene sección propia en `compose.staging.yaml`. | `docker compose ps` no reporta estado `healthy` para `web` (solo `Up`) y carece de variables explícitas de entorno/versión de `staging`. | Agregar un `healthcheck` HTTP sobre `http://127.0.0.1:5173` y definir su bloque en `compose.staging.yaml` con variables explícitas de `staging`. |


