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


                         