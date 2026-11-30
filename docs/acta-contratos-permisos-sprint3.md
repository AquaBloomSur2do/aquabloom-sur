# Acta Técnica de Cierre — Contratos y Permisos (Sprint 3)

**Ticket:** `S3-88` · Linear `AQU-421`  
**Proyecto:** AquaBloom Sur · Sprint 3 (Web y API) · Semana 4 — Validación, operación y cierre  
**Ámbito:** Contratos OpenAPI, permisos por acción/organización/recurso, aislamiento multiorganización, sanitización de errores, consistencia Web y referencias de CI.  
**Fecha de cierre:** 2026-11-29  
**Naturaleza del entregable:** Documental y de verificación. No modifica lógica productiva, pruebas de otras tareas, contratos, migraciones ni `.env`.

---

## 1. Resumen Ejecutivo

Se consolida el acta de cierre de contratos y permisos del Sprint 3. El registro deja trazabilidad de:

- **Pruebas aprobadas** en `apps/api/tests/`, `apps/scientific/tests/`, `apps/satellite/tests/` y `apps/web/src/`.
- **Hallazgos resueltos** durante el sprint (rutas duplicadas, conformidad OpenAPI, permisos, aislamiento, redacción de errores y correlación).
- **Bloqueos y pendientes declarados**, con recomendación concreta y sin ocultar limitaciones.
- **Referencias OpenAPI** de runtime (`/openapi.json`, `/docs`) y de repositorio (`contracts/openapi/*.yaml`).
- **Referencias de CI** (`.github/workflows/ci.yml`, `.github/workflows/satellite-ci.yml`) y comandos locales reproducibles.
- **Evidencia de ejecución local** de linters, suites y smoke tests de OpenAPI.

Resultado global: **verde** en los jobs que el CI ejecuta actualmente (`ruff` + `pytest` de API y Satellite, `pnpm lint` + `pnpm build` de Web), más las suites Scientific y Web ejecutadas localmente. Los pendientes de cobertura de CI se declaran en la Sección 5.

---

## 2. Referencias de Contratos OpenAPI

### 2.1 Contratos de runtime

| Servicio | Endpoint de especificación | Documentación interactiva | Rutas publicadas | Verificación |
| :--- | :--- | :--- | ---: | :--- |
| API Gateway / Core | `GET /openapi.json` | `GET /docs` | **43** | `200 OK` en smoke test local |
| Scientific | `GET /openapi.json` | `GET /docs` | **8** | `200 OK` en smoke test local |
| Satellite | `GET /openapi.json` | `GET /docs` | según app ASGI | cubierto por suite de contrato |
| Health de referencia | `GET /api/v1/health` | — | — | `200 OK` en smoke test local |

> Las rutas de runtime se obtuvieron del propio esquema servido por cada aplicación (`/openapi.json`), no de una copia manual. El conteo corresponde a la ejecución del 2026-11-29.

### 2.2 Contratos versionados en repositorio

| Archivo | Contenido | Rutas declaradas |
| :--- | :--- | :--- |
| `contracts/openapi/estimations-jobs-candidate.yaml` | Candidato de contrato de trabajos, artefactos, predicciones y modelos. | `/executions/jobs`, `/executions/{job_id}`, `/executions/{job_id}/artifact`, `/predictions/{prediction_id}`, `/models`, `/executions/`, `/predictions/` |
| `contracts/openapi/scientific.yaml` | Contrato del servicio Scientific. | `/executions/{job_id}` |
| `contracts/openapi/satellite.yaml` | Contrato del servicio Satellite. | `/scenes` |

### 2.3 Reglas de evolución del contrato

- `docs/reglas-cambio-contrato-publico.md` define el criterio **aditivo por defecto**, la lista de cambios compatibles vs. rupturas y los casos concretos de campos opcionales y códigos de error.
- `docs/mobile-client-examples.md` documenta el consumo del contrato público `/api/v1` (JWT, `X-Organization-ID`, `X-Correlation-ID` y polling).
- `docs/staging-auth-contexts.md` define los dos contextos de autorización de staging y la matriz de recursos consultables por organización.

---

## 3. Pruebas Aprobadas

### 3.1 API (`apps/api/tests/`) — 188 pruebas aprobadas

| Archivo | Pruebas | Cobertura relevante |
| :--- | ---: | :--- |
| `test_auth.py` | 7 | Token ausente/vencido, permiso correcto/insuficiente, ES256/JWKS y HS256. |
| `test_permissions.py` | 2 | Permisos explícitos por rol y rechazo de acciones desconocidas. |
| `test_openapi_contracts.py` | 4 | Respuestas reales de escena, manifiesto, trabajos y estimaciones contra OpenAPI. |
| `test_openapi_duplicate_routes.py` | 8 | Detección de rutas duplicadas por método+ruta en esquema y tabla real. |
| `test_gateway.py` | 7 | Reenvío de identidad y `X-Correlation-ID`; correlación hasta cola y worker. |
| `test_gateway_routing.py` | 31 | Enrutamiento por prefijo, métodos, cabeceras y errores documentados. |
| `test_config_validation.py` | 12 | Validación de staging y redacción de credenciales en diagnósticos. |
| `test_datasets.py` | 37 | Estados de versión, decisiones, publicación, inmutabilidad, permisos e aislamiento. |
| `test_training_integration.py` | 24 | Puente Web–Gateway–Scientific, procedencia, aislamiento y correlación. |
| `test_organizations_members.py` | 3 | Membresía activa y ocultamiento de organizaciones ajenas. |
| Resto de archivos | 73 | Catálogo, lagos, estaciones, ingesta, dashboard e imports. |
| **Total** | **188** | **Suite completa en verde.** |

### 3.2 Scientific (`apps/scientific/tests/`) — 256 pruebas aprobadas

| Archivo | Pruebas | Cobertura relevante |
| :--- | ---: | :--- |
| `test_executions.py` | 60 | `202`, idempotencia, timeout, errores acotados, persistencia, reinicio y procedencia. |
| `test_model_artifacts.py` | 41 | Checksum, rutas de Storage, URL firmada temporal y rollback. |
| `test_worker_inference.py` | 40 | Inferencia por puntos, artefactos y límites del worker. |
| `test_regression.py` | 20 | Entrenamiento de regresión y reproducibilidad. |
| `test_evaluation.py` | 17 | Partición temporal sin fuga y validación de fechas. |
| `test_predictions.py` | 14 | Permisos y aislamiento de predicciones. |
| `test_artifact_access.py` | 9 | Acceso autenticado, aislamiento por organización y `503` sin filtrar detalles. |
| `test_dataset_consumer.py` | 9 | Consumo interno, checksum, versión publicada y columnas esperadas. |
| `test_metrics.py` | 9 | MAE/RMSE/sesgo, R² condicional y limitaciones declaradas. |
| `test_traceability.py` | 9 | Trazabilidad de modelo, dataset y ejecución. |
| `test_estimation_validation.py` | 7 | Compatibilidad de lago, variable, unidad, índice y calidad. |
| `test_model_scope.py` | 6 | Alcance del modelo y validación de rango observado. |
| `test_library_fixture.py` | 3 | Fixture de biblioteca, integridad y contrato de atribución/permisos. |
| `test_group_partitions.py` | 2 | Particiones disjuntas y detección de solapamiento. |
| `test_identity.py` | 1 | Consumo del contrato de perfil de Core. |
| **Total** | **256** | **Suite completa en verde.** |

### 3.3 Satellite (`apps/satellite/tests/`) — 41 pruebas aprobadas

Suite ejecutada localmente para paridad con el job de CI. Cubre escenas, observaciones, filtros temporal/espacial, máscara de calidad, índice NDCI y permisos organizacionales.

### 3.4 Web (`apps/web/src/`) — 16 archivos / 63 pruebas aprobadas

| Archivo | Cobertura relevante |
| :--- | :--- |
| `pages/ScientificJobDetail.test.tsx` | Estados del trabajo, sondeo con `AbortController`, métricas, trazabilidad y estimaciones. |
| `pages/DatasetReview.test.tsx` | Candidatos, decisión de inclusión, estado de revisión y publicación. |
| `components/EstimationForm.test.tsx` / `EstimationJobFlow.test.tsx` | Formulario de estimación y flujo de estado. |
| `components/TrainingForm.test.tsx` / `StartTrainingButton.test.tsx` | Entrenamiento sobre versiones publicadas. |
| `components/SatelliteQueryPanel.test.tsx` / `SceneSelector.test.tsx` | Consulta satelital y selección de escena. |
| `components/PageState.test.tsx` | Estados de carga, vacío y error. |
| `services/apiClient.test.ts` | Cliente HTTP común, cabeceras y manejo de errores. |
| Resto de páginas | Catálogo, dashboard, lagos, login y perfil. |

---

## 4. Hallazgos Resueltos

| ID | Hallazgo | Resolución verificable |
| :--- | :--- | :--- |
| **H-01** | Posibles rutas duplicadas por método+ruta entre Gateway, Core y proxies. | `test_openapi_duplicate_routes.py` normaliza rutas y detecta colisiones en el esquema y en la tabla real, incluyendo `include_in_schema=False`. |
| **H-02** | Respuestas reales podían divergir del contrato OpenAPI. | `test_openapi_contracts.py` valida respuestas de escena, manifiesto, trabajos y estimaciones contra el esquema servido. |
| **H-03** | Permisos por rol y acción no siempre explícitos. | `test_permissions.py` valida los cuatro roles y `test_auth.py` cubre `401`/`403` por token y permiso. |
| **H-04** | Riesgo de fuga de recursos entre organizaciones. | Suites de datasets, ejecuciones, predicciones, artefactos y procedencia verifican `403`/`404` sin exponer recursos ajenos. |
| **H-05** | Riesgo de exponer credenciales o trazas internas en errores. | `test_config_validation.py` verifica redacción; `test_artifact_access.py` verifica `503` sin detalles de Storage. |
| **H-06** | Pérdida de trazabilidad entre Gateway, Scientific y worker. | `test_gateway.py`, `test_executions.py` y `test_training_integration.py` verifican propagación y generación de `X-Correlation-ID`. |
| **H-07** | Consistencia del contrato de biblioteca y su fixture. | `test_library_fixture.py` valida integridad, filas deterministas y contrato de permisos/atribución. |

---

## 5. Bloqueos y Pendientes Declarados

| ID | Pendiente / Bloqueo | Impacto | Recomendación |
| :--- | :--- | :--- | :--- |
| **P-01** | El CI no ejecuta `apps/scientific/tests/`. | La suite Scientific (256 pruebas) solo se valida localmente. | Agregar un job `scientific-ci` con `ruff check apps/scientific/` y `pytest apps/scientific/tests/ -q`. |
| **P-02** | El job `web-ci` no ejecuta `pnpm run test`. | Las 63 pruebas Web no se ejecutan en CI. | Agregar `pnpm run test` al job `web-ci`. |
| **P-03** | No existe comprobación automática de deriva entre `contracts/openapi/*.yaml` y `/openapi.json`. | Una edición del YAML podría no reflejarse en runtime. | Agregar una prueba de deriva contrato YAML ↔ esquema servido. |
| **P-04** | Los contratos de biblioteca no tienen aún endpoints de runtime. | Solo se valida fixture y contrato documental. | Implementar el dominio `library` y sus pruebas de contrato cuando entre en alcance. |
| **P-05** | La validación manual de staging usa placeholders (`<UUID_ORG_A>`, `<UUID_ORG_B>`). | No hay evidencia real de staging en el repositorio. | Registrar la evidencia real en el gestor del equipo, sin secretos ni JWT en el repo. |
| **P-06** | No existe cliente móvil nativo en el repositorio. | La paridad móvil no puede ejecutarse end-to-end. | Validar paridad con la app móvil cuando exista, reutilizando `docs/mobile-client-examples.md`. |
| **P-07** | `ruff check apps/scientific/` reporta 4 hallazgos preexistentes (`UP017`, `FURB162`, `RUF100`). | No bloquea el CI actual porque ese job no lint Scientific. | Corregir en una tarea de mantenimiento fuera del alcance documental de S3-88. |

> **Nota de honestidad:** P-01, P-02 y P-07 no se corrigen en esta tarea porque implican modificar workflows o código productivo fuera del alcance de un acta. Quedan declarados para planificación.

---

## 6. Referencias de CI y Comandos Reproducibles

### 6.1 Workflows

| Workflow | Job | Disparador | Comandos |
| :--- | :--- | :--- | :--- |
| `.github/workflows/ci.yml` | `web-ci` | `pull_request` → `main` | `pnpm install`, `pnpm run lint`, `pnpm run build` en `apps/web` |
| `.github/workflows/ci.yml` | `api-ci` | `pull_request` → `main` | `ruff check apps/api/`, `pytest apps/api/tests/ -v` |
| `.github/workflows/ci.yml` | `satellite-ci` | `pull_request` → `main` | `ruff check apps/satellite/`, `pytest apps/satellite/tests/ -v` |
| `.github/workflows/satellite-ci.yml` | `satellite-ci` | `pull_request` → `main` | `ruff check apps/satellite/`, `pytest apps/satellite/tests/ -q` |

Variables de entorno de CI: `PYTHONPATH=.`, `SUPABASE_URL=https://example.supabase.co`, `SUPABASE_KEY=test-key`. Las suites no dependen de base de datos real ni de red externa (`RNF-24`).

### 6.2 Comandos locales reproducibles

```bash
# Linters
PYTHONPATH=. ruff check apps/api/
PYTHONPATH=. ruff check apps/satellite/
PYTHONPATH=. ruff check apps/scientific/   # ver P-07

# Suites Python
SUPABASE_URL=https://example.supabase.co SUPABASE_KEY=test-key PYTHONPATH=. \
  python -m pytest apps/api/tests/ -q
SUPABASE_URL=https://example.supabase.co SUPABASE_KEY=test-key PYTHONPATH=. \
  python -m pytest apps/scientific/tests/ -q
SUPABASE_URL=https://example.supabase.co SUPABASE_KEY=test-key PYTHONPATH=. \
  python -m pytest apps/satellite/tests/ -q

# Web
cd apps/web && pnpm run lint && pnpm run build && pnpm run test
```

---

## 7. Evidencia de Ejecución Local (2026-11-29)

| Comando | Resultado |
| :--- | :--- |
| `ruff check apps/api/` | **PASS** |
| `ruff check apps/satellite/` | **PASS** |
| `ruff check apps/scientific/` | **4 hallazgos preexistentes** (ver P-07) |
| `pytest apps/api/tests/ -q` | **188 passed**, 2 warnings de deprecación de `supabase` |
| `pytest apps/scientific/tests/ -q` | **256 passed** |
| `pytest apps/satellite/tests/ -q` | **41 passed** |
| `pnpm run lint` (`apps/web`) | **PASS** |
| `pnpm run build` (`apps/web`) | **PASS** (advertencia de tamaño de bundle, no bloqueante) |
| `pnpm run test` (`apps/web`) | **16 archivos / 63 pruebas passed** |
| Smoke API `uvicorn apps.api.app.main:app` + `/openapi.json` | **200 OK**, 43 rutas |
| Smoke Scientific `uvicorn apps.scientific.app.main:app` + `/openapi.json` | **200 OK**, 8 rutas |
| Smoke `GET /api/v1/health` | **200 OK** |
| Puertos `8133` y `8134` | **libres** tras detener los procesos |

---

## 8. Trazabilidad con Reglas de Negocio

| Requisito | Evidencia en esta acta |
| :--- | :--- |
| **RF-04** — permisos por acción, organización, recurso y visibilidad. | `test_permissions.py`, `test_auth.py`, `test_datasets.py`, `test_executions.py`, `test_predictions.py`, `test_artifact_access.py`. |
| **RF-75** — consistencia de estados, permisos, versiones y advertencias. | Pruebas Web de `ScientificJobDetail`, `DatasetReview`, formularios y `PageState`; estados de versión en `test_datasets.py`. |
| **RF-76** — contratos documentados y clientes compatibles. | `/openapi.json`, `contracts/openapi/*.yaml`, `docs/reglas-cambio-contrato-publico.md`, `docs/mobile-client-examples.md`, `test_openapi_contracts.py`. |
| **RNF-01** — no exponer secretos ni trazas internas. | `test_config_validation.py` y `test_artifact_access.py` (redacción y `503` sin detalles). |
| **RNF-03** — aislamiento multiorganización y privacidad. | Suites de datasets, ejecuciones, predicciones, artefactos y procedencia con rechazos `403`/`404`. |
| **RNF-24** — testabilidad sin BD, red ni proveedores externos. | Todas las suites usan dobles/monkeypatch y `TestClient`; ejecución local sin servicios externos. |
| **RNF-25** — observabilidad (logs, trazas, errores, tiempos). | Verificación de `X-Correlation-ID` en Gateway, Scientific y worker; errores estructurados y acotados. |

---

## 9. Checklist de Revisión Manual

1. Verificar rama y estado:
   ```bash
   git branch --show-current   # docs/S3-88-acta-contratos-permisos
   git status
   ```
2. Confirmar que las referencias OpenAPI y CI citadas existen:
   ```bash
   ls -1 contracts/openapi/
   sed -n '1,40p' contracts/openapi/estimations-jobs-candidate.yaml
   sed -n '1,90p' .github/workflows/ci.yml
   sed -n '1,40p' .github/workflows/satellite-ci.yml
   ```
3. Repetir linters y suites de la Sección 6.2.
4. Smoke test de OpenAPI:
   ```bash
   SUPABASE_URL=https://example.supabase.co SUPABASE_KEY=test-key PYTHONPATH=. \
     python -m uvicorn apps.api.app.main:app --host 127.0.0.1 --port 8133 &
   SUPABASE_URL=https://example.supabase.co SUPABASE_KEY=test-key PYTHONPATH=. \
     python -m uvicorn apps.scientific.app.main:app --host 127.0.0.1 --port 8134 &
   sleep 5
   curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8133/openapi.json
   curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8134/openapi.json
   # Detener ambos procesos y confirmar que los puertos queden libres.
   ```
5. Revisar que el acta:
   - cite pruebas reales existentes en el repositorio;
   - distinga hallazgos resueltos de pendientes;
   - no incluya secretos, tokens ni credenciales reales;
   - referencie correctamente `/openapi.json`, `contracts/openapi/` y `.github/workflows/`.
