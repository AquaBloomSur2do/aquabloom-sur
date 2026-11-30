# Paquete de Entrega — Integración 2 (`S3-96` / `AQU-428`)

**Ticket:** `AQU-428` (`[S3-96] Publicar el paquete de entrega de Integración 2`)  
**Sprint / Etapa:** Sprint 3 — Web y API (`Semana 4 · Validación final`)  
**Criterio de aceptación:** La entrega enlaza commit, versión desplegada, guías, matriz y riesgos abiertos, con registro de la demostración.

---

## 1. Commit y ramas vinculadas

* **Commit base de integración en `main`:** `02336b5` (`Merge pull request #308 from AquaBloomSur2do/tarea/S3_92_registrar_resultados_simulacro_operativo`)
* **Ramas de cierre y verificación del Sprint 3:**
  * **PR #285** (`test/S3-71-verificar-reporte-resolucion-recurso`, commit `a6c6f10`): flujo de reporte y resolución de recursos con trazabilidad (`S3-71`).
  * **PR #284** (`test/S3-70-permisos-publicacion-organizacion`): control de permisos de publicación entre organizaciones (`S3-70`).
  * **PR #283** (`test/S3-48-verificar-separacion-biblioteca-dataset`): separación entre biblioteca técnica y datasets oficiales (`S3-48`).
  * **PR #344** (`docs/S3-95-matriz-final-evidencias`, commit `a5896bc`): consolidación de la matriz final de evidencias (`S3-95`).
  * **PR #338** (`test/S3-93-recorrido-final-cuentas-prueba`, commit `9d1019a`): registro del recorrido final con cuentas de prueba (`S3-93`).
  * **PR #342** (`test/S3-94-escenario-alternativo-demo`, commit `4a1edbf`): escenario alternativo de demostración sintética (`S3-94`).

---

## 2. Versión desplegada

* **Commit candidato auditado:** `02336b5` (`main`)
* **Entorno / Despliegue:**
  * Definición de despliegue staging: [`compose.staging.yaml`](../compose.staging.yaml)
  * Contrato OpenAPI público candidato: [`contracts/openapi/gateway-candidate.json`](../contracts/openapi/gateway-candidate.json)
  * Estado de verificación: Validado en entorno local mediante `scripts/run_candidate_ci.py` y suites automatizadas (`apps/api`, `apps/scientific`, `apps/web`); despliegue en vivo en staging pendiente de corrida operativa final (ver Sección 5).

---

## 3. Guías operativas y técnicas

* **Operación mínima y errores operativos del worker:**
  * [`docs/operacion-minima.md`](./operacion-minima.md)
  * [`docs/formato-errores-operativos-worker.md`](./formato-errores-operativos-worker.md)
* **Guía de estimación piloto y manifiesto de evidencia:**
  * [`docs/pilot-estimation-guide.md`](./pilot-estimation-guide.md)
  * [`docs/manifiesto-evidencia-piloto.md`](./manifiesto-evidencia-piloto.md)
* **Contratos y ejemplos para clientes:**
  * [`docs/contrato-candidato-clientes.md`](./contrato-candidato-clientes.md)
  * [`docs/mobile-client-examples.md`](./mobile-client-examples.md)
  * [`docs/api-error-examples.md`](./api-error-examples.md)
* **Despliegue, reinicio controlado y reversión:**
  * [`docs/despliegue-independiente-satellite.md`](./despliegue-independiente-satellite.md)
  * [`docs/reinicio-controlado-worker-staging.md`](./reinicio-controlado-worker-staging.md)
  * [`docs/reversion-version-api-staging.md`](./reversion-version-api-staging.md)
* **Contextos de autenticación en staging:**
  * [`docs/staging-auth-contexts.md`](./staging-auth-contexts.md)

---

## 4. Matriz final de evidencias

* **Matriz consolidada (`S3-95` / `AQU-427`):** [`docs/matriz-final-evidencias-s3.md`](./matriz-final-evidencias-s3.md)
* **Contrato OpenAPI candidato:** [`contracts/openapi/gateway-candidate.json`](../contracts/openapi/gateway-candidate.json)

---

## 5. Riesgos abiertos

De acuerdo con [`docs/matriz-final-evidencias-s3.md`](./matriz-final-evidencias-s3.md), los riesgos y pendientes operativos abiertos al cierre de Integración 2 son:

1. **Corrida en vivo en staging pendiente (`S3-43`, `S3-69`, `staging-auth-contexts`):** la persistencia de estados terminales tras reinicio ([`docs/verificacion-estado-terminal-reinicio-staging.md`](./verificacion-estado-terminal-reinicio-staging.md)) y el reinicio controlado del worker ([`docs/reinicio-controlado-worker-staging.md`](./reinicio-controlado-worker-staging.md)) están verificados en local y pendientes de ejecución en vivo sobre `compose.staging.yaml` con JWT reales del entorno.
2. **Restauración de respaldo y prueba funcional post-restauración (`S3-75` + `S3-81`):** acta preparada en [`docs/acta-recuperacion-s3-75-s3-81.md`](./acta-recuperacion-s3-75-s3-81.md), pendiente de ejecución en base aislada y registro de los valores observados de SHA-256 (`sample_library.csv`) y enlaces del informe piloto.
3. **Saneamiento de 4 hallazgos en `apps/scientific/` (`S3-76`):** documentados en [`docs/ci-commit-candidato.md`](./ci-commit-candidato.md) (`1` regla `DTZ001` en `ruff` y `3` aserciones/CRLF en `pytest`).
4. **Cierre de evidencia E2E con identificadores reales:** pendiente registrar `dataset_version_id`, `scene_id`, `model_version_id` y `job_id` reales obtenidos en staging, sin sustituir evidencia pendiente por datos ficticios.

---

## 6. Registro de la demostración

* **Recorrido final con cuentas de prueba (`S3-93` / `AQU-425`):** [`docs/recorrido-final-cuentas-prueba-s3-93.md`](./recorrido-final-cuentas-prueba-s3-93.md) — validación de acceso autorizado para Org A (`qa-org-a@aquabloom.test`, `200 OK`) y rechazo explícito de acceso cruzado para Org B (`qa-org-b@aquabloom.test`, `403 Forbidden`), automatizado en [`apps/web/src/pages/FinalAccountsFlow.test.tsx`](../apps/web/src/pages/FinalAccountsFlow.test.tsx).
* **Escenario alternativo sintético (`S3-94`):** [`docs/escenario-alternativo-demo.md`](./escenario-alternativo-demo.md) — corrida registrada (`2026-11-30T01:46:00Z`) con `"synthetic": true`, validación de manifiesto (`docs/examples/validate_pilot_evidence_manifest.mjs`) y manejo degradado `503` / `degraded` en `/api/v1/health` (`apps/api/tests/test_gateway_health.py`).
* **Auditoría de licencias y atribuciones para demo:** [`docs/auditoria-licencias-atribuciones-demo.md`](./auditoria-licencias-atribuciones-demo.md)
