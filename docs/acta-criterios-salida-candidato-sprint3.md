# Acta de Criterios de Salida del Candidato — Sprint 3 (`S3-76`)

**Ticket:** `S3-76` — Registrar criterios de salida del candidato  
**Proyecto:** AquaBloom Sur · Sprint 3 (Web y API) · Semana 4 — Validación, operación y cierre  
**Revisión base evaluada en `main`:** `e3367de`  
**Fecha de emisión:** 2026-11-30  
**Naturaleza del entregable:** Acta de control de salida del candidato. No modifica código productivo, migraciones, contratos ni `.env`.

---

## 1. Propósito y Alcance

Este documento consolida las condiciones de aceptación del **candidato de entrega del Sprint 3** de AquaBloom Sur, separando de forma verificable:

1. **Criterios obligatorios de salida** que el candidato debe cumplir para considerarse apto.
2. **Limitaciones conocidas y dependencias abiertas** declaradas sin ocultar brechas técnicas ni operativas.
3. **Responsables de aceptación** por dominio, con enlaces directos a los artefactos, actas, scripts y pruebas de verificación del repositorio.

Referencias transversales de cierre asociadas:
- [Matriz final de evidencias (`S3-95`)](./matriz-final-evidencias-s3.md)
- [Acta técnica de contratos y permisos (`S3-88`)](./acta-contratos-permisos-sprint3.md)
- [Registro de CI del commit candidato (`S3-73`)](./ci-commit-candidato.md)
- [Acta de cierre del Sprint 2 (`S2-192`)](./acta-cierre-sprint2.md)

---

## 2. Criterios Obligatorios de Salida del Candidato

Cada criterio obligatorio exige evidencia reproducible en el repositorio. Un criterio en estado **Aprobado con observación** o **Pendiente en staging** no autoriza declarar cumplimiento en producción fuera del alcance verificado.

### 2.1 Calidad, CI y Seguridad Básica

| ID | Criterio obligatorio | Condición de verificación | Estado | Enlaces de verificación |
| :---: | :--- | :--- | :--- | :--- |
| `CS-01` | **Workflows de CI oficiales en verde** | `ruff` y `pytest` en `apps/api/` y `apps/satellite/`, más `pnpm lint` y `pnpm build` en `apps/web/`, sin errores. | Cumplido en local y CI | [ci.yml](../.github/workflows/ci.yml), [satellite-ci.yml](../.github/workflows/satellite-ci.yml), [ci-commit-candidato.md](./ci-commit-candidato.md) |
| `CS-02` | **Cero secretos o archivos `.env` rastreados** | Escaneo determinista sobre archivos rastreados por Git sin credenciales, JWT reales ni claves privadas (`0` hallazgos). | Cumplido | [run_candidate_ci.py](../scripts/run_candidate_ci.py), [test_candidate_ci.py](../apps/api/tests/test_candidate_ci.py), [ci-commit-candidato.md](./ci-commit-candidato.md) |
| `CS-03` | **Aislamiento multiorganización y sanitización** | Control de acceso por membresía/rol validado en BD (`401`/`403`/`404`) y respuestas de informes/errores en JSON sin ejecución ni fuga de datos. | Cumplido | [acta-contratos-permisos-sprint3.md](./acta-contratos-permisos-sprint3.md), [test_reports.py](../apps/api/tests/test_reports.py), [api-error-examples.md](./api-error-examples.md) |

### 2.2 Contratos Públicos y Compatibilidad de Clientes

| ID | Criterio obligatorio | Condición de verificación | Estado | Enlaces de verificación |
| :---: | :--- | :--- | :--- | :--- |
| `CS-04` | **Contrato candidato OpenAPI publicado y verificable** | Especificación del Gateway congelada sin cambios de ruptura y sin rutas duplicadas. | Cumplido | [contrato-candidato-clientes.md](./contrato-candidato-clientes.md), [gateway-candidate.json](../contracts/openapi/gateway-candidate.json), [export_candidate_openapi.py](../scripts/export_candidate_openapi.py) |
| `CS-05` | **Compatibilidad hacia atrás y límites del Gateway** | Comparador OpenAPI en verde, límites de tiempo/tamaño documentados y ejemplos vigentes para Web y Móvil. | Cumplido | [compare_openapi_contracts.py](../scripts/compare_openapi_contracts.py), [reglas-cambio-contrato-publico.md](./reglas-cambio-contrato-publico.md), [limites-tiempos-gateway.md](./limites-tiempos-gateway.md), [mobile-client-examples.md](./mobile-client-examples.md) |
| `CS-06` | **Contrato de estimaciones y trabajos científicos** | Rutas de entrenamiento, estimación, artefactos e informes piloto alineadas con el Gateway. | Cumplido en local | [contrato-candidato-estimaciones-trabajos.md](./contrato-candidato-estimaciones-trabajos.md), [estimations-jobs-candidate.yaml](../contracts/openapi/estimations-jobs-candidate.yaml), [pilot-estimation-guide.md](./pilot-estimation-guide.md) |

### 2.3 Funcionalidad del Piloto, Biblioteca y Trazabilidad

| ID | Criterio obligatorio | Condición de verificación | Estado | Enlaces de verificación |
| :---: | :--- | :--- | :--- | :--- |
| `CS-07` | **Gobernanza y flujo de revisión de biblioteca** | Reglas de atribución (`author`/`license`/`source`), máquina de estados y revisión en API y Web verificadas. | Cumplido | [library-resource-contract.md](./library-resource-contract.md), [library-version-review-contract.md](./library-version-review-contract.md), [library-version-transitions.md](./library-version-transitions.md), [library-review-web-flow.md](./library-review-web-flow.md) |
| `CS-08` | **Trazabilidad científica e informe piloto** | Manifiesto de evidencia con UUID estables y SHA-256 validado, plantilla de informe y política de retención definidas. | Cumplido en local | [manifiesto-evidencia-piloto.md](./manifiesto-evidencia-piloto.md), [plantilla-informe-piloto.md](./plantilla-informe-piloto.md), [procedencia-insumo-sentinel2.md](./procedencia-insumo-sentinel2.md), [test_pilot_reports.py](../apps/scientific/tests/test_pilot_reports.py) |
| `CS-09` | **Licencias, atribuciones y marcado sintético** | Recursos de la demo con licencia o permiso declarado, fuente visible y datos sintéticos explícitamente etiquetados. | Cumplido | [auditoria-licencias-atribuciones-demo.md](./auditoria-licencias-atribuciones-demo.md), [library-attribution-format.md](./library-attribution-format.md) |
| `CS-10` | **Recorrido final de cuentas y escenario alternativo** | Contextos autorizado (`200`) y restringido (`403`) verificados en Web, junto con plan sintético ante indisponibilidad. | Cumplido en local | [recorrido-final-cuentas-prueba-s3-93.md](./recorrido-final-cuentas-prueba-s3-93.md), [FinalAccountsFlow.test.tsx](../apps/web/src/pages/FinalAccountsFlow.test.tsx), [escenario-alternativo-demo.md](./escenario-alternativo-demo.md) |

### 2.4 Operación, Migraciones y Recuperación

| ID | Criterio obligatorio | Condición de verificación | Estado | Enlaces de verificación |
| :---: | :--- | :--- | :--- | :--- |
| `CS-11` | **Inventario de servicios, salud y catálogo** | Topología de 7 servicios documentada y verificación de salud por dependencia + consulta de catálogo reproducible. | Cumplido | [inventario-servicios-piloto.md](./inventario-servicios-piloto.md), [operacion-minima.md](./operacion-minima.md), [verificacion-salud-catalogo-despliegue.md](./verificacion-salud-catalogo-despliegue.md), [verify_deployment_health_catalog.py](../scripts/verify_deployment_health_catalog.py) |
| `CS-12` | **Migración reproducible y reversión de API** | Orden determinista de migraciones sobre base aislada y ensayo de rollback de `apps/api` documentados y automatizados. | Cumplido en base aislada | [migracion-reproducible-staging.md](./migracion-reproducible-staging.md), [run_staging_migrations.py](../scripts/run_staging_migrations.py), [reversion-version-api-staging.md](./reversion-version-api-staging.md), [verify_api_rollback.py](../scripts/verify_api_rollback.py) |
| `CS-13` | **Resiliencia del worker y estado terminal** | Formato seguro de errores operativos y verificación de reinicio controlado del worker sin pérdida de estado terminal. | Cumplido en local | [formato-errores-operativos-worker.md](./formato-errores-operativos-worker.md), [reinicio-controlado-worker-staging.md](./reinicio-controlado-worker-staging.md), [verificacion-estado-terminal-reinicio-staging.md](./verificacion-estado-terminal-reinicio-staging.md) |
| `CS-14` | **Restauración de esquema y plan de recuperación** | Restauración aislada con cotejo de catálogo, recurso y referencias (`S3-75`) y procedimiento E2E coordinado (`S3-81`). | Parcial (aislado OK; E2E remoto pendiente) | [verificacion-restauracion-esquema-s3-75.md](./verificacion-restauracion-esquema-s3-75.md), [verify_isolated_schema_restore.py](../scripts/verify_isolated_schema_restore.py), [acta-recuperacion-s3-75-s3-81.md](./acta-recuperacion-s3-75-s3-81.md) |

---

## 3. Limitaciones Conocidas del Candidato

Las siguientes limitaciones están **aceptadas y declaradas** para el candidato del Sprint 3. No deben ocultarse en la demostración ni interpretarse como capacidades productivas terminadas:

| ID | Limitación conocida | Impacto operativo / alcance | Mitigación o plan de seguimiento | Referencia |
| :---: | :--- | :--- | :--- | :--- |
| `LK-01` | **Hallazgos pendientes en `apps/scientific/` (local)** | En la corrida de `S3-73` quedaron 4 observaciones abiertas en `apps/scientific/`: 1 regla `ruff` (`DTZ001`) y 3 fallos en `pytest` (diferencia `LF`/`CRLF` en Windows sobre `sample_library.csv` y aserciones desalineadas con mensajes seguros del worker). | Fijar `*.csv text eol=lf` en `.gitattributes` y sanear las 4 observaciones antes de etiquetar una entrega productiva. | [ci-commit-candidato.md](./ci-commit-candidato.md) |
| `LK-02` | **Cobertura parcial en GitHub Actions** | Los workflows oficiales actuales validan `apps/api/`, `apps/satellite/` y `pnpm lint`/`build` de Web, pero no ejecutan automáticamente `apps/scientific/` ni `pnpm test` de Web en cada PR. | Ejecutar `scripts/run_candidate_ci.py` localmente antes de cada corte e incorporar ambos jobs al workflow de CI. | [ci.yml](../.github/workflows/ci.yml), [acta-contratos-permisos-sprint3.md](./acta-contratos-permisos-sprint3.md) |
| `LK-03` | **Corrida E2E remota de recuperación (`S3-81`) pendiente** | La restauración estructural de `S3-75` se verificó en entorno aislado local (SQLite con volcado y re-restauración), pero la prueba E2E contra una instancia remota restaurada con Storage y `S3-34` integrado sigue pendiente en la Sección 4 del acta compartida. | Completar la Sección 4 del acta compartida cuando el respaldo de staging y el endpoint de descarga verificada estén activos. | [acta-recuperacion-s3-75-s3-81.md](./acta-recuperacion-s3-75-s3-81.md), [verificacion-restauracion-esquema-s3-75.md](./verificacion-restauracion-esquema-s3-75.md) |
| `LK-04` | **Insumos satelitales y corridas piloto sintéticas** | El pipeline opera con recortes Sentinel-2 preparados e insumos reproducibles marcados como sintéticos (`synthetic: true`); no descarga escenas on-the-fly desde Copernicus ni genera mapas raster continuos. | Mantener visibles las etiquetas de origen sintético, limitaciones metodológicas (`RN-10`) y usar el escenario alternativo si el entorno no cuenta con datos reales. | [procedencia-insumo-sentinel2.md](./procedencia-insumo-sentinel2.md), [auditoria-licencias-atribuciones-demo.md](./auditoria-licencias-atribuciones-demo.md), [escenario-alternativo-demo.md](./escenario-alternativo-demo.md) |
| `LK-05` | **Sin aplicación móvil ejecutable en el repositorio** | No existe aún proyecto React Native compilable en el monorepo; la compatibilidad móvil se garantiza a nivel de contrato OpenAPI y ejemplos de consumo. | Conservar la compatibilidad aditiva del Gateway y validar futuros clientes móviles contra `gateway-candidate.json`. | [mobile-client-examples.md](./mobile-client-examples.md), [contrato-candidato-clientes.md](./contrato-candidato-clientes.md) |
| `LK-06` | **Prefijos numéricos compartidos en `database/migrations/`** | Persisten prefijos heredados (`013_`, `014_`, `017_`, `019_`, `030_`, `035_`) resueltos mediante desempate alfabético en `run_staging_migrations.py`, y aún falta consolidar la ejecución continua contra un staging remoto persistente. | Aplicar migraciones únicamente mediante `run_staging_migrations.py` y evitar nuevas colisiones de correlativos en futuros PRs. | [migracion-reproducible-staging.md](./migracion-reproducible-staging.md), [politica-retencion-resultados-piloto.md](./politica-retencion-resultados-piloto.md) |

---

## 4. Responsables de Aceptación del Candidato

La aceptación final del candidato requiere validación explícita de cada responsable sobre los criterios de su frente. Ninguna aceptación se da por firmada sin corrida verificable previa.

| Área de aceptación | Responsable | Criterios a cargo | Enlaces principales de verificación | Estado de aceptación |
| :--- | :--- | :---: | :--- | :--- |
| **CI del candidato, migraciones, rollback, salud y restauración aislada** | Mathias Figueroa | `CS-01`, `CS-02`, `CS-04`, `CS-11`, `CS-12`, `CS-14` | [ci-commit-candidato.md](./ci-commit-candidato.md), [migracion-reproducible-staging.md](./migracion-reproducible-staging.md), [reversion-version-api-staging.md](./reversion-version-api-staging.md), [verificacion-restauracion-esquema-s3-75.md](./verificacion-restauracion-esquema-s3-75.md) | Verificado en local · Pendiente firma final de corte |
| **Contratos OpenAPI, permisos, sanitización y resiliencia del Gateway/API** | Jaime Levil | `CS-03`, `CS-05`, `CS-06` | [acta-contratos-permisos-sprint3.md](./acta-contratos-permisos-sprint3.md), [test_reports.py](../apps/api/tests/test_reports.py), [contrato-candidato-estimaciones-trabajos.md](./contrato-candidato-estimaciones-trabajos.md) | Verificado en local · Pendiente firma final de corte |
| **Biblioteca técnica, verificación de recuperación (`S3-81`) y evidencias** | Elsa Durán | `CS-07`, `CS-14` | [library-resource-contract.md](./library-resource-contract.md), [library-version-review-contract.md](./library-version-review-contract.md), [acta-recuperacion-s3-75-s3-81.md](./acta-recuperacion-s3-75-s3-81.md) | Parcial · Sujeto a `LK-03` |
| **Trazabilidad científica, worker, manifiesto y retención piloto** | Cristian Sáez | `CS-08`, `CS-13` | [manifiesto-evidencia-piloto.md](./manifiesto-evidencia-piloto.md), [formato-errores-operativos-worker.md](./formato-errores-operativos-worker.md), [verificacion-estado-terminal-reinicio-staging.md](./verificacion-estado-terminal-reinicio-staging.md) | Verificado en local · Sujeto a `LK-01` |
| **Recorrido Web, cuentas de prueba y experiencia de demostración** | Catalina Durán | `CS-07`, `CS-10` | [recorrido-final-cuentas-prueba-s3-93.md](./recorrido-final-cuentas-prueba-s3-93.md), [library-review-web-flow.md](./library-review-web-flow.md), [staging-auth-contexts.md](./staging-auth-contexts.md) | Verificado en local · Pendiente firma final de corte |
| **Auditoría de licencias, atribuciones, escenario alternativo y matriz final** | Bárbara Arriagada | `CS-09`, `CS-10` | [auditoria-licencias-atribuciones-demo.md](./auditoria-licencias-atribuciones-demo.md), [escenario-alternativo-demo.md](./escenario-alternativo-demo.md), [matriz-final-evidencias-s3.md](./matriz-final-evidencias-s3.md) | Verificado en local · Pendiente firma final de corte |

---

## 5. Comandos Reproducibles de Verificación de Salida

Antes de aprobar el corte definitivo del candidato desde `main`, ejecutar desde la raíz del repositorio:

```bash
# 1. CI local consolidada y escaneo de secretos
python scripts/run_candidate_ci.py --secrets-only --format json

# 2. Compatibilidad del contrato candidato del Gateway
python scripts/export_candidate_openapi.py --check
PYTHONPATH=. python -m pytest apps/api/tests/test_candidate_openapi_contract.py apps/api/tests/test_gateway_health.py apps/api/tests/test_reports.py -v

# 3. Restauración aislada de esquema y cotejo de referencias
PYTHONPATH=. python -m pytest apps/api/tests/test_isolated_schema_restore.py -v

# 4. Validación del manifiesto sintético de evidencia piloto
node docs/examples/validate_pilot_evidence_manifest.mjs

# 5. Validación Web (lint, build y recorrido final con cuentas de prueba)
(cd apps/web && pnpm run lint && pnpm run build && pnpm run test)


