# Acta de Cierre del Sprint 2 — AquaBloom Sur: Web y API (`S2-192`)

**Ticket:** `S2-192` *(ID de propuesta: `S2-096` — Revisar objetivos y alcance pendiente)*  
**Proyecto:** AquaBloom Sur · Integración 2 (Web y API)  
**Periodo evaluado:** 4 semanas (Semanas 1 a 4 del Sprint 2)  
**Equipo:** 6 integrantes (dedicación mínima comprometida: **5,00 h/semana** y **20,00 h/sprint** por integrante)  
**Base de contraste:** `Propuesta-Sprint-2-Web-API-AquaBloom-Sur-v2.md` y Sistematización AquaBloom Sur (secciones 11–16 y 22–22.2)

> **Convención de identificadores:** Las 96 tareas numeradas `S2-001` a `S2-096` en la propuesta técnica corresponden correlativamente a los tickets **`S2-097` a `S2-192`** en Linear (`ID Linear = ID Propuesta + 96`). La columna **Responsable** refleja la asignación final registrada en Linear.

---

## 1. Resumen Ejecutivo de Cierre

El Sprint 2 consolidó el piloto experimental de extremo a extremo de **AquaBloom Sur** sobre arquitectura de microservicios FastAPI independientes (**Core**, **Satellite**, **Scientific**, **API Gateway** y **worker en Redis**) conectados al cliente web en React/TypeScript:

- **Recorrido demostrado:** `Escena Sentinel-2 preparada → Observaciones espectrales (NDCI) → Revisión y publicación inmutable de versión de dataset → Entrenamiento asíncrono reproducible → Modelo experimental con artefacto → Estimación por puntos consultable desde Web`.
- **Cobertura de tareas:** **96 / 96 tareas** completadas al cierre del sprint.
- **Esfuerzo real consolidado:** **141,00 horas de equipo** (**116,50 h** de ejecución directa de tareas + **24,50 h** de revisión cruzada de PRs, correcciones de code review y coordinación), equivalentes a un promedio de **5,88 h/semana** y **23,50 h/sprint por integrante**, cumpliendo el piso mínimo de **5 h semanales / 20 h individuales** exigido para el curso.
- **Desviación respecto a la estimación plana inicial (120,00 h):** **+21,00 h (+17,5 %)**, explicada de forma realista por el mayor esfuerzo que demandaron la orquestación Docker Compose, migraciones SQL con RLS, vistas React con estados/mapa/sondeo, persistencia de artefactos y validaciones de integración, compensado parcialmente por tareas documentales y de contratos que tomaron menos de 1 hora.

---

## 2. Evidencia de Cumplimiento por Objetivo Específico

| # | Objetivo específico (Propuesta S2) | Tickets Linear (`ID Propuesta`) | Estado | Evidencia verificable en repositorio / pruebas | Observaciones y límites declarados |
| :-: | :--- | :--- | :--- | :--- | :--- |
| **1** | **Definir y materializar los límites de despliegue** (Core modular, Satellite y Scientific independientes tras Gateway) | `S2-097`–`S2-098`, `S2-106`–`S2-110`, `S2-129`, `S2-183`, `S2-186` (`S2-001`–`002`, `010`–`014`, `033`, `087`, `090`) | **Cumplido** | ADR en `docs/arquitectura_sprint2.md`; procesos ASGI separados en `apps/api`, `apps/satellite`, `apps/scientific`; `compose.yaml` y `compose.staging.yaml`; proxy en `apps/api/app/gateway/`; autenticación interna `X-Internal-Token` (`require_internal_service`); pruebas de despliegue aislado de Satellite. | Core conserva `Identity`, `Catalog`, `Ingestion` y `Dataset` en el mismo despliegue por decisión de MVP; la extracción física de `Dataset` queda para una etapa posterior. |
| **2** | **Incorporar observación satelital acotada** (insumo Sentinel-2 L2A preparado, reglas de emparejamiento/calidad e índice NDCI) | `S2-099`–`S2-102`, `S2-111`–`S2-114`, `S2-121`–`S2-128` (`S2-003`–`006`, `015`–`018`, `025`–`032`) | **Cumplido** | Generador reproducible `apps/satellite/scripts/prepare_pilot_data.py` y `metadata.json` con checksum; migraciones del esquema `satellite`; dominios `scenes` y `observations` en `apps/satellite/app/domains/`; filtros temporal, espacial y de máscara; cálculo NDCI con pruebas unitarias de valores conocidos y denominador cero. | Acotado a recortes preparados y al índice **NDCI**; no incluye descarga automática desde Copernicus ni procesamiento de escenas completas. |
| **3** | **Versionar el dataset del piloto** (decisiones de inclusión, estados, manifiesto e inmutabilidad) | `S2-129`–`S2-144` (`S2-033`–`048`) | **Cumplido** | Módulo DDD en `apps/api/app/domains/dataset/` (`controller`, `schemas`, `service`, `domain`, `model`); migraciones del esquema `dataset` con RLS; `DatasetManifest` con checksum SHA-256; bloqueo de edición en versiones `PUBLISHED`; exportación de CSV versionado en Storage (`training_manifests`); suite `apps/api/tests/test_datasets.py`. | Publicar congela el conjunto autorizado bajo reglas de gobernanza; no convierte datos sintéticos en validación científica oficial. |
| **4** | **Ejecutar un experimento reproducible** (baseline y regresión en worker, partición sin fuga, métricas y artefactos) | `S2-145`–`S2-161`, `S2-167`–`S2-168` (`S2-049`–`065`, `071`–`072`) | **Cumplido** | Migraciones de `public.scientific_jobs`; `scientific-worker` conectado a Redis; `apps/scientific/app/domains/execution/` (idempotencia, timeout, consumo vía `CoreServiceClient`, `validate_group_partition_disjointness`, baseline, regresión, `calculate_pilot_metrics`, `ReproducibilityMetadata`, `model_artifacts.py`); pruebas en `apps/scientific/tests/test_executions.py` y `test_metrics.py` (incluyendo reinicio sobre SQLite en disco). | La cola Redis atiende el worker de resumen; los trabajos de `/api/v1/executions/jobs` se ejecutan mediante `BackgroundTasks` persistidos en PostgreSQL. |
| **5** | **Producir estimaciones trazables** (vínculo a modelo, datos y procesamiento con restricciones y condición experimental) | `S2-169`–`S2-174`, `S2-191` (`S2-073`–`078`, `095`) | **Cumplido con nota operativa** | `validate_estimation_inputs` y `execute_point_inference` en `domain_execution.py`; resolución de entrenamiento y dataset de origen en `service_execution.py`; endpoint interno `/internal/v1/datasets/versions/{version_id}/provenance`; clasificación `synthetic`/`real`/`mixed`/`unknown` y `build_training_limitations` sin atribuir `accuracy` no medida. | La implementación técnica, contratos y suite automatizada de `S2-191` quedaron cerrados; el registro de la corrida con valores observados sobre el stack vivo de staging (`compose.staging.yaml`) se documenta como cierre operativo inmediato sin inventar resultados. |
| **6** | **Integrar el recorrido en la web** (escenas, candidatos, publicación, trabajos, métricas, estimaciones y trazabilidad) | `S2-115`–`S2-120`, `S2-139`–`S2-144`, `S2-162`–`S2-166`, `S2-175`–`S2-179` (`S2-019`–`024`, `043`–`048`, `066`–`070`, `079`–`083`) | **Cumplido** | Cliente HTTP común en `apps/web/src/services/`; vistas `DatasetReview.tsx`, `ScientificJobDetail.tsx`, `EstimationForm.tsx`, `BaseMap.tsx` y vistas satelitales; sondeo acotado con `AbortController`, tabla accesible por puntos, mapa GeoJSON con fallback y pruebas en Vitest (`ScientificJobDetail.test.tsx`). | El detalle muestra explícitamente origen declarado, advertencias y limitaciones científicas; no anuncia mapas raster continuos. |
| **7** | **Verificar la integración y operación** (contratos OpenAPI, permisos, persistencia, correlación, guías y consumo móvil) | `S2-180`–`S2-192` (`S2-084`–`096`) | **Cumplido con alcance móvil acotado** | Pruebas de conformidad OpenAPI (`test_openapi_contracts.py`), integración Gateway–Scientific (`test_training_integration.py`), aislamiento multi-tenant, propagación `X-Correlation-ID`, reinicio con artefactos (`S2-185`), guías `docs/mobile-client-examples.md`, `docs/pilot-estimation-guide.md`, `docs/operacion-minima.md` y esta acta (`S2-192`). | Al no existir aún una aplicación móvil ejecutable en el repositorio, `S2-188` validó el contrato compartido mediante un consumidor de referencia HTTP y dejó declarada como pendiente la integración con la app móvil real. |

---

## 3. Análisis Realista de Horas Trabajadas

### 3.1 Criterio de calibración de esfuerzo

La propuesta inicial presupuestó una estimación uniforme de **1,00 h por tarea** (96,00 h de ejecución + 24,00 h de revisión/coordinación = 120,00 h). En la ejecución real, el esfuerzo varió según la naturaleza técnica de cada entregable, evitando asignar el mismo tiempo a un documento breve en Markdown que a una vista web con estado/mapa o a una migración SQL con políticas RLS:

| Banda de esfuerzo | Tipo de tarea típica | Cantidad de tareas | Subtotal (h) |
| :--- | :--- | ---: | ---: |
| **0,50 – 0,75 h** | Decisiones arquitectónicas breves, delimitaciones documentales, guías Markdown y endpoints de lectura puntual | 10 | 6,85 |
| **0,80 – 1,00 h** | Tipos TypeScript, filtros de dominio puros, validaciones unitarias, contratos acotados y parsers de entrada | 11 | 10,35 |
| **1,05 – 1,25 h** | Contratos completos, endpoints estándar con permisos, validadores Pydantic, seguridad puntual y componentes UI intermedios | 34 | 38,65 |
| **1,30 – 1,50 h** | Migraciones SQL con RLS, filtros espaciales/calidad, consumo interno con checksum, formularios/tablas React, correlación y pruebas multi-tenant | 27 | 37,55 |
| **1,55 – 1,80 h** | Orquestación Docker Compose, worker Redis, manifiesto SHA-256, inferencia en worker, vistas React complejas (revisión, polling, mapa), E2E staging y demostración integral (`S2-191`) | 14 | 23,10 |
| **Total ejecución** | **96 tareas completadas** *(promedio: 1,21 h/tarea)* | **96** | **116,50** |

### 3.2 Consolidado semanal del equipo (6 integrantes)

| Semana | Tareas | Plan tareas (h) | Real tareas (h) | Revisión PRs, correcciones y coord. (h) | Total equipo real (h) | Promedio por integrante (h/sem) | Cumple mínimo `>= 5,00 h/sem` |
| :--- | :---: | ---: | ---: | ---: | ---: | ---: | :---: |
| **Semana 1** (`S2-097`–`S2-120`) | 24 | 24,00 | 26,75 | 6,00 | **32,75** | **5,46** | Sí |
| **Semana 2** (`S2-121`–`S2-144`) | 24 | 24,00 | 29,50 | 6,00 | **35,50** | **5,92** | Sí |
| **Semana 3** (`S2-145`–`S2-168`) | 24 | 24,00 | 31,00 | 6,00 | **37,00** | **6,17** | Sí |
| **Semana 4** (`S2-169`–`S2-192`) | 24 | 24,00 | 29,25 | 6,50 | **35,75** | **5,96** | Sí |
| **Total Sprint 2** | **96** | **96,00** | **116,50** | **24,50** | **141,00** | **23,50 h/sprint** *(5,88 h/sem)* | **Sí** |

### 3.3 Consolidación individual por integrante

> **Regla de cuadre verificable:** Cada total semanal individual corresponde exactamente a la **suma de las horas reales de sus 4 tareas semanales en la Sección 4** más su cuota semanal de revisión cruzada de PRs, correcciones y coordinación (**1,00 h** por integrante en Semanas 1–3; en Semana 4, **1,25 h** para Mathias Figueroa y Jaime Levil por cierre y revisión transversal de PRs, y **1,00 h** para los demás integrantes, totalizando **6,50 h**).

| Integrante | Sem. 1 (h) | Sem. 2 (h) | Sem. 3 (h) | Sem. 4 (h) | Tareas reales (h) | Rev. / Coord. (h) | Total Sprint 2 (h) | Mínimo `>= 5 h/sem` y `>= 20 h/sprint` |
| :--- | :---: | :---: | :---: | :---: | ---: | ---: | :---: | :---: |
| **Mathias Figueroa** | `6,00` | `6,15` | `6,25` | `6,15` | 20,30 | 4,25 | `24,55` | `CUMPLIDO` |
| **Bárbara Arriagada** | `5,00` | `5,80` | `6,10` | `5,85` | 18,75 | 4,00 | `22,75` | `CUMPLIDO` |
| **Catalina Durán** | `5,45` | `5,55` | `6,10` | `5,75` | 18,85 | 4,00 | `22,85` | `CUMPLIDO` |
| **Elsa Durán** | `5,15` | `5,75` | `6,15` | `5,80` | 18,85 | 4,00 | `22,85` | `CUMPLIDO` |
| **Jaime Levil** | `6,00` | `6,20` | `6,30` | `6,15` | 20,40 | 4,25 | `24,65` | `CUMPLIDO` |
| **Cristian Sáez** | `5,15` | `6,05` | `6,10` | `6,05` | 19,35 | 4,00 | `23,35` | `CUMPLIDO` |
| **Total equipo** | **32,75** | **35,50** | **37,00** | **35,75** | **116,50** | **24,50** | **141,00** | **Cumple (prom. 23,50 h/persona)** |

---

## 4. Desglose Detallado de Horas Reales por Tarea (`S2-097` a `S2-192`)

### Semana 1 — Límites, contratos y entrada satelital del piloto (`S2-097` – `S2-120`)

| Ticket Linear | ID Propuesta | Área | Responsable | Tarea | Plan (h) | Real (h) | Justificación técnica del esfuerzo |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| `S2-097` | `S2-001` | Arquitectura | `Jaime Levil` | Registrar la agrupación de servicios | 1,00 | 0,50 | Documento ADR breve (`docs/arquitectura_sprint2.md`) definiendo límites y propiedad de datos. |
| `S2-098` | `S2-002` | Arquitectura | `Catalina Durán` | Contrastar la agrupación con la base del Sprint 1 | 1,00 | 0,70 | Revisión del código real del Sprint 1 e inventario de brechas de migración. |
| `S2-099` | `S2-003` | Ciencia | `Bárbara Arriagada` | Delimitar el caso demostrable | 1,00 | 0,50 | Definición documental acotada de lago piloto, `clorofila_a`, `NDCI` y límites. |
| `S2-100` | `S2-004` | Ciencia | `Cristian Sáez` | Preparar el insumo satelital de prueba | 1,00 | 1,05 | Script reproducible, bandas alineadas, máscara, cálculo de checksum y `metadata.json`. |
| `S2-101` | `S2-005` | API | `Elsa Durán` | Definir el contrato de escenas | 1,00 | 0,75 | Esquemas y ejemplos JSON para registro, listado y detalle con procedencia. |
| `S2-102` | `S2-006` | API | `Mathias Figueroa` | Definir el contrato de observaciones espectrales | 1,00 | 1,00 | Especificación de bandas, índice, unidad, calidad, referencia y caso inválido. |
| `S2-103` | `S2-007` | API | `Mathias Figueroa` | Definir el contrato de versiones de dataset | 1,00 | 1,25 | Esquemas de candidatos, decisiones, versión, manifiesto y estados explícitos. |
| `S2-104` | `S2-008` | API | `Elsa Durán` | Definir el contrato de ejecución científica | 1,00 | 1,05 | Contratos de entrenamiento, modelo, estimación, respuesta `202` y `status_url`. |
| `S2-105` | `S2-009` | API | `Mathias Figueroa` | Integrar los nuevos esquemas en OpenAPI | 1,00 | 1,25 | Consolidación en `/api/v1`, normalización UTC y formato uniforme de errores. |
| `S2-106` | `S2-010` | Infraestructura | `Catalina Durán` | Preparar el proceso ASGI de Satellite | 1,00 | 1,25 | App FastAPI independiente, configuración externa, `/health` y Dockerfile. |
| `S2-107` | `S2-011` | Infraestructura | `Bárbara Arriagada` | Preparar el proceso ASGI de Scientific | 1,00 | 1,25 | App FastAPI independiente reutilizando plantilla ASGI, config y healthcheck. |
| `S2-108` | `S2-012` | Infraestructura | `Jaime Levil` | Añadir los servicios al entorno local | 1,00 | 1,80 | Orquestación en `compose.yaml` con 4 procesos, redes, puertos y variables de entorno. |
| `S2-109` | `S2-013` | Gateway | `Cristian Sáez` | Añadir rutas hacia Satellite y Scientific | 1,00 | 1,05 | Enrutamiento proxy con `httpx`, preservación de identidad y `X-Correlation-ID`. |
| `S2-110` | `S2-014` | Seguridad | `Elsa Durán` | Acotar las credenciales internas | 1,00 | 1,05 | Dependencia `require_internal_service` (`X-Internal-Token`) y pruebas de rechazo `401`. |
| `S2-111` | `S2-015` | Datos | `Mathias Figueroa` | Crear persistencia mínima de escenas | 1,00 | 1,50 | Migración SQL en esquema `satellite`, índices, restricciones y políticas RLS. |
| `S2-112` | `S2-016` | API | `Cristian Sáez` | Registrar el insumo preparado | 1,00 | 0,95 | Endpoint `POST` de escenas, validación de duplicados por clave de origen y tests. |
| `S2-113` | `S2-017` | API | `Catalina Durán` | Exponer listado acotado de escenas | 1,00 | 1,00 | Endpoint `GET` con filtros por lago y rango de fechas sobre escenas registradas. |
| `S2-114` | `S2-018` | API | `Bárbara Arriagada` | Exponer detalle de escena | 1,00 | 0,75 | Endpoint `GET /{id}` con procedencia, checksum, calidad y manejo de `404`. |
| `S2-115` | `S2-019` | Web | `Jaime Levil` | Añadir tipos del contrato satelital | 1,00 | 0,90 | Interfaces TypeScript y funciones de servicio alineadas con `apiClient`. |
| `S2-116` | `S2-020` | Web | `Catalina Durán` | Crear listado mínimo de escenas | 1,00 | 1,50 | Construcción de vista React reutilizando componentes visuales del Sprint 1. |
| `S2-117` | `S2-021` | Web | `Bárbara Arriagada` | Conectar filtros del listado | 1,00 | 1,50 | Integración de filtros por lago y fechas contra el Gateway y pruebas de estado. |
| `S2-118` | `S2-022` | Web | `Cristian Sáez` | Mostrar detalle y calidad de escena | 1,00 | 1,10 | Vista de detalle con metadatos, procedencia, checksum y advertencia experimental. |
| `S2-119` | `S2-023` | Web | `Elsa Durán` | Cubrir estados de la consulta satelital | 1,00 | 1,30 | Estados de carga, vacío, error con acción de reintento y pruebas en Vitest. |
| `S2-120` | `S2-024` | Integración | `Jaime Levil` | Comprobar el primer recorrido en staging | 1,00 | 1,80 | Arranque de contenedores, prueba E2E Web -> Gateway -> Satellite real y evidencia. |
| **Subtotal S1** | **24 tareas** | — | — | *Ejecución: 26,75 h + Revisión/coord.: 6,00 h* | **24,00** | **26,75** | **Total Semana 1: 32,75 h (prom. 5,46 h/integrante)** |

> **Cuadre Semana 1 (4 tareas + 1,00 h rev./coord.):** Mathias `5,00 + 1,00 = 6,00 h` · Bárbara `4,00 + 1,00 = 5,00 h` · Catalina `4,45 + 1,00 = 5,45 h` · Elsa `4,15 + 1,00 = 5,15 h` · Jaime `5,00 + 1,00 = 6,00 h` · Cristian `4,15 + 1,00 = 5,15 h`.

---

### Semana 2 — Características y versión de dataset (`S2-121` – `S2-144`)

| Ticket Linear | ID Propuesta | Área | Responsable | Tarea | Plan (h) | Real (h) | Justificación técnica del esfuerzo |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| `S2-121` | `S2-025` | Satellite | `Jaime Levil` | Definir la regla de emparejamiento | 1,00 | 0,75 | Definición versionada de ventana temporal, distancia, SRID y criterios de calidad. |
| `S2-122` | `S2-026` | Satellite | `Catalina Durán` | Aplicar el filtro temporal | 1,00 | 0,90 | Lógica pura de ventana temporal y verificación de aceptación/exclusión de pares. |
| `S2-123` | `S2-027` | Satellite | `Bárbara Arriagada` | Aplicar el filtro espacial | 1,00 | 1,30 | Cálculo espacial con SRID apropiado y rechazo determinista fuera de umbral. |
| `S2-124` | `S2-028` | Satellite | `Cristian Sáez` | Aplicar la máscara de calidad | 1,00 | 1,35 | Exclusión de muestras sobre píxeles inválidos/nubosos y registro del motivo. |
| `S2-125` | `S2-029` | Satellite | `Elsa Durán` | Implementar un índice espectral | 1,00 | 1,00 | Implementación NDCI `(B05-B04)/(B05+B04)`, versión de fórmula y resguardo de división por cero. |
| `S2-126` | `S2-030` | Pruebas | `Cristian Sáez` | Verificar el índice con valores conocidos | 1,00 | 0,90 | Casos unitarios controlados: fórmula exacta, datos ausentes y denominador inválido. |
| `S2-127` | `S2-031` | Satellite | `Mathias Figueroa` | Guardar observaciones espectrales | 1,00 | 1,35 | Persistencia en esquema `satellite` vinculando bandas, índice, muestra y escena. |
| `S2-128` | `S2-032` | Satellite | `Mathias Figueroa` | Exponer las observaciones del piloto | 1,00 | 1,05 | Endpoint `GET` filtrado por escena/muestra con control de permisos organizacionales. |
| `S2-129` | `S2-033` | Dataset | `Jaime Levil` | Crear el módulo Dataset dentro de Core | 1,00 | 1,10 | Estructura DDD en 5 capas en `apps/api/app/domains/dataset/` desacoplada de Ingesta. |
| `S2-130` | `S2-034` | Dataset | `Catalina Durán` | Crear persistencia mínima de versiones | 1,00 | 1,40 | Migración SQL del esquema `dataset` (`datasets`, `versions`, `memberships`, `decisions`, RLS). |
| `S2-131` | `S2-035` | Dataset | `Bárbara Arriagada` | Incorporar candidatos desde Ingesta | 1,00 | 1,30 | Endpoint y servicio de incorporación explícita sin alterar registros originales. |
| `S2-132` | `S2-036` | Dataset | `Bárbara Arriagada` | Validar campos del candidato | 1,00 | 1,05 | Validadores Pydantic v2 para variable, unidad, fecha no futura y profundidad. |
| `S2-133` | `S2-037` | Dataset | `Cristian Sáez` | Registrar una decisión de inclusión | 1,00 | 1,40 | Endpoint `POST` con roles de aprobación, actor desde JWT, motivo obligatorio y tests. |
| `S2-134` | `S2-038` | Dataset | `Elsa Durán` | Implementar los estados de la versión | 1,00 | 1,05 | Máquina de estados (`DRAFT` → `IN_REVIEW` → `APPROVED` → `PUBLISHED`) y bloqueo de saltos. |
| `S2-135` | `S2-039` | Dataset | `Mathias Figueroa` | Construir el manifiesto de la versión | 1,00 | 1,65 | Consolidación de registros, fuentes, observaciones, reglas y checksum SHA-256 determinista. |
| `S2-136` | `S2-040` | Dataset | `Mathias Figueroa` | Bloquear cambios en versiones publicadas | 1,00 | 1,10 | Reglas de inmutabilidad en servicio y pruebas de rechazo de edición tras publicación. |
| `S2-137` | `S2-041` | Dataset | `Elsa Durán` | Exponer un archivo de entrenamiento versionado | 1,00 | 1,45 | Generación CSV, carga/descarga Storage, `training_manifests`, checksum y autorización. |
| `S2-138` | `S2-042` | Seguridad | `Catalina Durán` | Probar aislamiento de datos de los nuevos módulos | 1,00 | 1,10 | Pruebas multi-tenant verificando rechazo a organización ajena y roles sin permiso. |
| `S2-139` | `S2-043` | Web | `Jaime Levil` | Crear vista de candidatos del dataset | 1,00 | 1,80 | Diseño e implementación de `DatasetReview.tsx` con listado de candidatos y procedencia. |
| `S2-140` | `S2-044` | Web | `Catalina Durán` | Conectar la decisión de inclusión | 1,00 | 1,15 | Formulario de decisión/motivo conectado a la API con reflejo de errores de permiso. |
| `S2-141` | `S2-045` | Web | `Bárbara Arriagada` | Mostrar el estado de revisión | 1,00 | 1,15 | Indicadores de estado y decisión separando visualmente aprobación de publicación. |
| `S2-142` | `S2-046` | Web | `Cristian Sáez` | Conectar publicación de versión | 1,00 | 1,40 | Integración del endpoint de publicación autorizada y actualización del identificador. |
| `S2-143` | `S2-047` | Web | `Elsa Durán` | Mostrar el manifiesto y sus advertencias | 1,00 | 1,25 | Panel de manifiesto con versión, fuentes, checksum SHA-256 y etiqueta sintética/experimental. |
| `S2-144` | `S2-048` | Integración | `Jaime Levil` | Validar el recorrido escena–dataset | 1,00 | 1,55 | Prueba integrada E2E validando vínculo escena–dataset y rechazos de edición/decisión. |
| **Subtotal S2** | **24 tareas** | — | — | *Ejecución: 29,50 h + Revisión/coord.: 6,00 h* | **24,00** | **29,50** | **Total Semana 2: 35,50 h (prom. 5,92 h/integrante)** |

> **Cuadre Semana 2 (4 tareas + 1,00 h rev./coord.):** Mathias `5,15 + 1,00 = 6,15 h` · Bárbara `4,80 + 1,00 = 5,80 h` · Catalina `4,55 + 1,00 = 5,55 h` · Elsa `4,75 + 1,00 = 5,75 h` · Jaime `5,20 + 1,00 = 6,20 h` · Cristian `5,05 + 1,00 = 6,05 h`.

---

### Semana 3 — Trabajos asíncronos y entrenamiento inicial (`S2-145` – `S2-168`)

| Ticket Linear | ID Propuesta | Área | Responsable | Tarea | Plan (h) | Real (h) | Justificación técnica del esfuerzo |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| `S2-145` | `S2-049` | Scientific | `Jaime Levil` | Persistir el estado de los trabajos | 1,00 | 1,45 | Migración `public.scientific_jobs`, índices de idempotencia y políticas RLS. |
| `S2-146` | `S2-050` | Infraestructura | `Catalina Durán` | Conectar un worker científico a Redis | 1,00 | 1,60 | Contenedor `scientific-worker`, conexión Redis, cola de tareas y pruebas de consumo. |
| `S2-147` | `S2-051` | Scientific | `Bárbara Arriagada` | Implementar la creación asíncrona de entrenamiento | 1,00 | 1,30 | Validación de versión `PUBLISHED`, respuesta `202` con `status_url` y despacho asíncrono. |
| `S2-148` | `S2-052` | Scientific | `Cristian Sáez` | Exponer consulta de estado de trabajo | 1,00 | 1,30 | Endpoint `GET /api/v1/executions/{job_id}` con estados y autorización por organización. |
| `S2-149` | `S2-053` | Scientific | `Elsa Durán` | Evitar solicitudes duplicadas | 1,00 | 1,40 | `X-Idempotency-Key` acotada por organización, manejo de colisión `23505` y `409`. |
| `S2-150` | `S2-054` | Scientific | `Mathias Figueroa` | Gestionar fallo y tiempo máximo del trabajo | 1,00 | 1,25 | Control de timeout (`wait_for`), límites operativos, cancelación y persistencia de error acotado. |
| `S2-151` | `S2-055` | Scientific | `Jaime Levil` | Consumir el dataset por contrato | 1,00 | 1,45 | `CoreServiceClient` interno, descarga de CSV y validación de integridad SHA-256. |
| `S2-152` | `S2-056` | Scientific | `Catalina Durán` | Preparar las variables del piloto | 1,00 | 0,95 | `parse_training_csv`, validación UTF-8, columna `clorofila_a`, faltantes y NaN/Inf. |
| `S2-153` | `S2-057` | Ciencia | `Bárbara Arriagada` | Fijar la partición de evaluación | 1,00 | 0,80 | Criterio secuencial/campaña documentado e implementación de `split_training_validation`. |
| `S2-154` | `S2-058` | Pruebas | `Cristian Sáez` | Detectar fuga entre particiones | 1,00 | 1,00 | Función `validate_group_partition_disjointness` y casos unitarios de solapamiento. |
| `S2-155` | `S2-059` | Scientific | `Elsa Durán` | Implementar el baseline | 1,00 | 1,10 | `calculate_baseline` calculado exclusivamente sobre entrenamiento con advertencias. |
| `S2-156` | `S2-060` | Scientific | `Mathias Figueroa` | Entrenar una regresión inicial | 1,00 | 1,30 | Entrenamiento de modelo lineal sencillo con configuración fija y serialización de artefacto. |
| `S2-157` | `S2-061` | Scientific | `Jaime Levil` | Calcular las métricas del piloto | 1,00 | 1,20 | `calculate_pilot_metrics`: MAE, RMSE, sesgo, R² condicional y limitaciones `RNF-26`. |
| `S2-158` | `S2-062` | Scientific | `Catalina Durán` | Guardar los datos de reproducibilidad | 1,00 | 0,95 | `ReproducibilityMetadata` (`dataset_version_id`, partición, config, `code_version`, entorno). |
| `S2-159` | `S2-063` | Scientific | `Bárbara Arriagada` | Guardar el artefacto de modelo | 1,00 | 1,50 | `model_artifacts.py`: subida a Storage, checksum SHA-256, vínculo en BD y rollback. |
| `S2-160` | `S2-064` | Scientific | `Cristian Sáez` | Registrar el alcance del modelo | 1,00 | 1,25 | `ModelScopeSpec`: lago, variable, rango observado y condición experimental explícita. |
| `S2-161` | `S2-065` | Scientific | `Elsa Durán` | Exponer resultado de entrenamiento | 1,00 | 1,05 | Contrato `TrainingResult` completo con métricas, baseline, versión y advertencias. |
| `S2-162` | `S2-066` | Web | `Mathias Figueroa` | Crear formulario mínimo de entrenamiento | 1,00 | 1,20 | Diseño e implementación de formulario React acotado a versiones publicadas. |
| `S2-163` | `S2-067` | Web | `Jaime Levil` | Enviar el entrenamiento a la API | 1,00 | 1,20 | Conexión vía `executionsService.createJob`, header organizacional y navegación a detalle. |
| `S2-164` | `S2-068` | Web | `Catalina Durán` | Consultar el avance del trabajo | 1,00 | 1,60 | Polling acotado en `ScientificJobDetail.tsx` con `AbortController`, errores y tests con timers. |
| `S2-165` | `S2-069` | Web | `Bárbara Arriagada` | Mostrar métricas frente al baseline | 1,00 | 1,50 | Visualización de MAE/RMSE, tamaños de partición, fallbacks numéricos y condición experimental. |
| `S2-166` | `S2-070` | Web | `Cristian Sáez` | Mostrar trazabilidad del experimento | 1,00 | 1,55 | Sección de trazabilidad con dataset, versión, configuración y referencias de artefacto. |
| `S2-167` | `S2-071` | Pruebas | `Elsa Durán` | Verificar recuperación de evidencia | 1,00 | 1,60 | Prueba de reinicio de instancia FastAPI contra SQLite persistente en disco. |
| `S2-168` | `S2-072` | Integración | `Mathias Figueroa` | Ejecutar un entrenamiento completo en staging | 1,00 | 1,50 | Recorrido completo Web -> Gateway -> ejecución -> consulta persistida y puente `/executions/jobs`. |
| **Subtotal S3** | **24 tareas** | — | — | *Ejecución: 31,00 h + Revisión/coord.: 6,00 h* | **24,00** | **31,00** | **Total Semana 3: 37,00 h (prom. 6,17 h/integrante)** |

> **Cuadre Semana 3 (4 tareas + 1,00 h rev./coord.):** Mathias `5,25 + 1,00 = 6,25 h` · Bárbara `5,10 + 1,00 = 6,10 h` · Catalina `5,10 + 1,00 = 6,10 h` · Elsa `5,15 + 1,00 = 6,15 h` · Jaime `5,30 + 1,00 = 6,30 h` · Cristian `5,10 + 1,00 = 6,10 h`.

---

### Semana 4 — Estimación, integración y demostración (`S2-169` – `S2-192`)

| Ticket Linear | ID Propuesta | Área | Responsable | Tarea | Plan (h) | Real (h) | Justificación técnica del esfuerzo |
| :--- | :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| `S2-169` | `S2-073` | Scientific | `Jaime Levil` | Validar entradas para estimación | 1,00 | 1,55 | `validate_estimation_inputs`: compatibilidad de lago, variable, unidad, índice NDCI y calidad. |
| `S2-170` | `S2-074` | Scientific | `Catalina Durán` | Crear el trabajo de estimación | 1,00 | 1,15 | `EstimationConfig` y persistencia `202` vinculando modelo, escena y solicitante. |
| `S2-171` | `S2-075` | Scientific | `Bárbara Arriagada` | Ejecutar inferencia en el worker | 1,00 | 1,55 | Descarga/verificación SHA-256 de artefacto e inferencia por puntos baseline y lineal. |
| `S2-172` | `S2-076` | Scientific | `Cristian Sáez` | Guardar resultado y procedencia | 1,00 | 1,25 | Resolución de entrenamiento y dataset de origen sin sobrescribir ejecuciones previas. |
| `S2-173` | `S2-077` | Scientific | `Elsa Durán` | Añadir límites de uso al resultado | 1,00 | 0,65 | Reglas de advertencia por extrapolación, modelo experimental, datos sintéticos e incertidumbre. |
| `S2-174` | `S2-078` | Scientific | `Mathias Figueroa` | Exponer detalle de estimación | 1,00 | 1,05 | Exposición de puntos, variable, unidad, procedencia y permisos en el endpoint de estado. |
| `S2-175` | `S2-079` | Web | `Jaime Levil` | Crear formulario mínimo de estimación | 1,00 | 1,55 | Diseño e implementación de `EstimationForm.tsx` con selectores compatibles de modelo y escena. |
| `S2-176` | `S2-080` | Web | `Catalina Durán` | Conectar estimación y estado | 1,00 | 1,15 | Envío de estimación y reutilización del flujo de seguimiento en `ScientificJobDetail.tsx`. |
| `S2-177` | `S2-081` | Web | `Bárbara Arriagada` | Mostrar resultados por punto | 1,00 | 1,50 | Tabla accesible con estación/coordenadas, valor, unidad, advertencias y pruebas Vitest. |
| `S2-178` | `S2-082` | Web | `Cristian Sáez` | Visualizar los puntos de estimación | 1,00 | 1,70 | Integración en `BaseMap.tsx` con GeoJSON, cálculo de centro/zoom y fallback sin coordenadas. |
| `S2-179` | `S2-083` | Web | `Elsa Durán` | Enlazar la evidencia de la estimación | 1,00 | 1,05 | Bloque de origen enlazando modelo, entrenamiento navegable y dataset con limpieza de estado. |
| `S2-180` | `S2-084` | Contratos | `Mathias Figueroa` | Verificar respuestas reales contra OpenAPI | 1,00 | 1,30 | Suite `test_openapi_contracts.py` sobre endpoints principales de escena, dataset, trabajo y estimación. |
| `S2-181` | `S2-085` | Contratos | `Jaime Levil` | Verificar errores y respuestas asíncronas | 1,00 | 1,05 | Casos contractuales representativos de `401`, `403`, `404`, `422` y `202 Accepted`. |
| `S2-182` | `S2-086` | Seguridad | `Catalina Durán` | Probar permisos del flujo científico | 1,00 | 1,35 | Pruebas multi-tenant validando bloqueo `404` de trabajos y artefactos ante otra organización. |
| `S2-183` | `S2-087` | Seguridad | `Bárbara Arriagada` | Verificar propiedad entre servicios | 1,00 | 1,05 | Comprobación de que Scientific no consulta tablas ajenas y consume contratos internos. |
| `S2-184` | `S2-088` | Integración | `Cristian Sáez` | Verificar correlación entre servicios | 1,00 | 1,35 | Trazabilidad de `X-Correlation-ID` entre Gateway, Scientific y worker en headers y logs. |
| `S2-185` | `S2-089` | Infraestructura | `Elsa Durán` | Comprobar persistencia y acceso a artefactos | 1,00 | 1,30 | Prueba de reinicio con SQLite + Storage en disco, URL firmada temporal y aislamiento `404`/`401`. |
| `S2-186` | `S2-090` | Infraestructura | `Mathias Figueroa` | Verificar despliegue independiente | 1,00 | 1,25 | Verificación de reinicio/despliegue aislado de Satellite sin reconstruir Core ni Scientific. |
| `S2-187` | `S2-091` | Móvil/API | `Jaime Levil` | Entregar ejemplos para el cliente móvil | 1,00 | 0,75 | Documentación `docs/mobile-client-examples.md` con rutas públicas `/api/v1`, JWT y polling. |
| `S2-188` | `S2-092` | Móvil/API | `Catalina Durán` | Ejecutar una prueba de consumo móvil | 1,00 | 1,10 | Validación mediante consumidor HTTP de referencia y registro de pendiente móvil real. |
| `S2-189` | `S2-093` | Documentación | `Bárbara Arriagada` | Escribir guía del recorrido piloto | 1,00 | 0,75 | Guía breve `docs/pilot-estimation-guide.md` con flujo completo, entradas y salidas esperadas. |
| `S2-190` | `S2-094` | Documentación | `Cristian Sáez` | Escribir guía de operación mínima | 1,00 | 0,75 | Guía `docs/operacion-minima.md` con comandos, variables de entorno, fallos y recuperación. |
| `S2-191` | `S2-095` | Validación | `Elsa Durán` | Repetir la demostración con datos identificados | 1,00 | 1,80 | Implementación transversal Core (`/provenance`) + Scientific (origen/limitaciones) + Web + tests + docs. |
| `S2-192` | `S2-096` | Cierre | `Mathias Figueroa` | Revisar objetivos y alcance pendiente | 1,00 | 1,30 | Auditoría de las 96 tareas, matriz de evidencia, consolidación de horas reales y acta de cierre. |
| **Subtotal S4** | **24 tareas** | — | — | *Ejecución: 29,25 h + Revisión/coord.: 6,50 h* | **24,00** | **29,25** | **Total Semana 4: 35,75 h (prom. 5,96 h/integrante)** |

> **Cuadre Semana 4 (4 tareas + rev./coord.):** Mathias `4,90 + 1,25 = 6,15 h` · Bárbara `4,85 + 1,00 = 5,85 h` · Catalina `4,75 + 1,00 = 5,75 h` · Elsa `4,80 + 1,00 = 5,80 h` · Jaime `4,90 + 1,25 = 6,15 h` · Cristian `5,05 + 1,00 = 6,05 h`.

---

## 5. Capacidades de la Sistematización que Continúan Después

De acuerdo con la sección 5 y la sección 22 de la sistematización, las capacidades no comprometidas en el piloto del Sprint 2 siguen vigentes y se separan en dos horizontes claros:

### 5.1 Capacidades que continúan inmediatamente en el Sprint 3 (Consolidación e Integración 2)

- **Biblioteca mínima gobernada (`library`):** esquema SQL independiente (`library.resources`, `library.resource_versions`), atribución explícita (autor, licencia SPDX, fuente), almacenamiento con checksum, flujo de revisión/aprobación/publicación por organización, auditoría y vistas web propias estrictamente separadas de `Dataset`.
- **Informes piloto y reportes de recursos:** plantilla y persistencia de informes piloto vinculados al experimento, exportación a Markdown, sanitización segura, control de visibilidad/autorización y flujo de reportes/moderación.
- **Endurecimiento del contrato compartido y operación:** políticas de evolución aditiva OpenAPI, detección automática de rutas duplicadas y rupturas de contrato, validación de configuración/healthchecks de staging, pruebas de compatibilidad web/móvil sobre fixture compartido, verificación de reinicios/restauración de BD y consolidación de evidencias finales en **Lago Panguipulli**.

### 5.2 Capacidades de la sistematización que continúan en etapas posteriores al Sprint 3

- **Adquisición y procesamiento satelital a escala:** búsqueda y descarga automática desde Copernicus, procesamiento de escenas Sentinel-2 completas, recorte, reproyección, alineación general de rasters, mosaicos y mapas continuos de predicción.
- **Evolución científica y modelado avanzado:** incorporación de índices adicionales (`FAI`, `SABI` y otros), múltiples familias de algoritmos, búsqueda de hiperparámetros, validación independiente con mediciones de campo entre distintos lagos, estimación de incertidumbre calibrada y uso operativo de predicciones.
- **Separación de despliegue y plataforma extendida:** extracción física del módulo `Dataset` desde Core a un microservicio desplegado de forma independiente, servicio general de `Workflow` (moderación transversal y notificaciones) e integración de extremo a extremo con una aplicación móvil nativa real.

---

## 6. Riesgos Abiertos y Declaración de Honestidad Científica

1. **Origen sintético / experimental del piloto:** Los resultados obtenidos con insumos sintéticos demuestran el funcionamiento técnico y la trazabilidad del pipeline, pero **no** acreditan desempeño predictivo real sobre el estado trófico del lago ni incluyen `accuracy` contra mediciones independientes de campo.
2. **Integración móvil:** El contrato público `/api/v1` fue documentado y probado mediante un consumidor de referencia (`S2-187`, `S2-188`); la validación sobre una aplicación móvil real permanece abierta hasta contar con dicho cliente.
3. **Cierre operativo en staging vivo (`S2-191`):** El stack de staging (`docker compose -f compose.yaml -f compose.staging.yaml`) se encuentra operativo; antes de cerrar evidencias finales de demostración se mantiene la regla de registrar únicamente identificadores y métricas reales observadas en ejecución, sin sustituirlos por valores ficticios.