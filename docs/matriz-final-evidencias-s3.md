# Matriz Final de Evidencias — Sprint 3 (`S3-95` / `AQU-427`)

**Ticket:** `AQU-427` (`S3-95` — Consolidar la matriz final de evidencias)  
**Criterio de aceptación:** Cada objetivo queda asociado a una prueba, enlace y estado, separando verificación local, staging y evidencia pendiente.  
**Rama base auditada:** `main` (tras integración de contratos candidatos, revisiones de biblioteca, informes piloto y CI del candidato)

---

## 1. Matriz Consolidada por Objetivo del Sprint 3

| # | Objetivo del Sprint 3 | Prueba / Verificación asociada | Enlaces de evidencia en el repositorio | Estado global |
| :-: | :--- | :--- | :--- | :--- |
| **1** | **Congelar y verificar el contrato público candidato** (OpenAPI Gateway, compatibilidad aditiva, límites y ejemplos de error) | `python -m pytest apps/api/tests/test_candidate_openapi_contract.py apps/api/tests/test_gateway_limits.py -q` y `python scripts/export_candidate_openapi.py --check` | [contrato-candidato-clientes.md](./contrato-candidato-clientes.md), [reglas-cambio-contrato-publico.md](./reglas-cambio-contrato-publico.md), [api-error-examples.md](./api-error-examples.md), [limites-tiempos-gateway.md](./limites-tiempos-gateway.md), [gateway-candidate.json](../contracts/openapi/gateway-candidate.json) | **Verificado en local** |
| **2** | **Gobernar la biblioteca técnica y flujo de revisión** (metadatos de atribución, transiciones de versión, revisiones en API/BD y recorrido Web) | `python -m pytest apps/api/tests/test_library_publication.py apps/api/tests/test_library_versions.py apps/api/tests/test_library_version_reviews.py -q` y `(cd apps/web && pnpm run test)` | [library-resource-contract.md](./library-resource-contract.md), [library-version-review-contract.md](./library-version-review-contract.md), [library-version-transitions.md](./library-version-transitions.md), [library-review-web-flow.md](./library-review-web-flow.md), [library-attribution-format.md](./library-attribution-format.md) | **Verificado en local** |
| **3** | **Trazabilidad científica, manifiesto de evidencia e informe piloto persistido** (exportador de evidencia, manifiesto SHA-256 e informe vinculado) | `node docs/examples/validate_pilot_evidence_manifest.mjs` y `python -m pytest apps/scientific/tests/test_pilot_reports.py apps/scientific/tests/test_executions.py -q` | [manifiesto-evidencia-piloto.md](./manifiesto-evidencia-piloto.md), [plantilla-informe-piloto.md](./plantilla-informe-piloto.md), [procedencia-insumo-sentinel2.md](./procedencia-insumo-sentinel2.md), [evidence_exporter.py](../apps/scientific/app/domains/execution/evidence_exporter.py) | **Verificado en local** (corrida en vivo pendiente) |
| **4** | **Resiliencia operativa del Gateway y worker** (salud por dependencia, fallos `503`, reinicio controlado y recuperación tras respaldo) | `python -m pytest apps/api/tests/test_gateway_health.py apps/scientific/tests/test_worker_inference.py -q` y procedimiento de recuperación `S3-75` + `S3-81` | [operacion-minima.md](./operacion-minima.md), [formato-errores-operativos-worker.md](./formato-errores-operativos-worker.md), [reinicio-controlado-worker-staging.md](./reinicio-controlado-worker-staging.md), [verificacion-estado-terminal-reinicio-staging.md](./verificacion-estado-terminal-reinicio-staging.md), [acta-recuperacion-s3-75-s3-81.md](./acta-recuperacion-s3-75-s3-81.md) | **Verificado en local** (staging y restauración pendientes) |
| **5** | **Consumo multiplataforma y recorrido de demostración** (contratos web/móvil, CI del commit candidato y escenario alternativo) | `python scripts/run_candidate_ci.py` y `python -m pytest apps/api/tests/test_candidate_ci.py -q` | [ci-commit-candidato.md](./ci-commit-candidato.md), [mobile-client-examples.md](./mobile-client-examples.md), [pilot-estimation-guide.md](./pilot-estimation-guide.md), [staging-auth-contexts.md](./staging-auth-contexts.md) | **Verificado en local** (demo staging pendiente) |

---

## 2. Separación Explícita por Nivel de Verificación

### 2.1 Verificación local completada (automatizada y documental)

- **Contratos y API Gateway (`apps/api`):**
  - Salud por dependencia (`database`, `satellite`, `scientific`) y ausencia de fuga de URLs internas o secretos en [`test_gateway_health.py`](../apps/api/tests/test_gateway_health.py).
  - Contrato candidato OpenAPI publicado en [`gateway-candidate.json`](../contracts/openapi/gateway-candidate.json) y validado en [`test_candidate_openapi_contract.py`](../apps/api/tests/test_candidate_openapi_contract.py) junto con [`contrato-candidato-clientes.md`](./contrato-candidato-clientes.md).
  - Flujo de publicación, versionado y revisiones de biblioteca validado en [`test_library_publication.py`](../apps/api/tests/test_library_publication.py), [`test_library_versions.py`](../apps/api/tests/test_library_versions.py) y [`test_library_version_reviews.py`](../apps/api/tests/test_library_version_reviews.py).
- **Servicio Científico (`apps/scientific`):**
  - Persistencia y consulta de informes piloto vinculados (`035_create_pilot_reports.sql`) verificados en [`test_pilot_reports.py`](../apps/scientific/tests/test_pilot_reports.py).
  - Exportación determinista de paquetes de evidencia (`evidence.json` y artefactos con SHA-256) documentada en [`manifiesto-evidencia-piloto.md`](./manifiesto-evidencia-piloto.md).
- **Cliente Web (`apps/web`):**
  - Vistas de biblioteca, filtros por lago, revisión de versiones y detalle de trabajos científicos verificados con `pnpm run test`, `pnpm run lint` y `pnpm run build` (registrado en [`ci-commit-candidato.md`](./ci-commit-candidato.md)).
- **CI y seguridad del commit candidato:**
  - Ejecución de [`run_candidate_ci.py`](../scripts/run_candidate_ci.py) con escaneo de secretos sin hallazgos sobre archivos rastreados por Git (`0` secretos detectados).

### 2.2 Verificación en staging (procedimientos preparados, ejecución en vivo pendiente)

- **Persistencia de estados terminales tras reinicio (`S3-43`):** procedimiento definido en [`verificacion-estado-terminal-reinicio-staging.md`](./verificacion-estado-terminal-reinicio-staging.md); la verificación actual cubre persistencia simulada en SQLite local y requiere corrida sobre los contenedores `gateway` y `scientific` en staging.
- **Reinicio controlado del worker (`S3-69`):** protocolo operativo documentado en [`reinicio-controlado-worker-staging.md`](./reinicio-controlado-worker-staging.md), pendiente de ejecución controlada en el entorno desplegado.
- **Autenticación y roles por organización en staging:** contextos definidos en [`staging-auth-contexts.md`](./staging-auth-contexts.md) para validar permisos reales sobre JWT emitidos por el entorno.

### 2.3 Evidencia pendiente de cierre operativo

1. **Restauración de respaldo y prueba funcional post-restauración (`S3-75` + `S3-81`):** acta compartida lista en [`acta-recuperacion-s3-75-s3-81.md`](./acta-recuperacion-s3-75-s3-81.md); falta ejecutar la restauración del dump en base aislada y registrar los valores reales observados de SHA-256 (`sample_library.csv`) y enlaces del informe piloto.
2. **Saneamiento de 4 hallazgos en `apps/scientific/` (`S3-76`):** registrados en la Sección 3 de [`ci-commit-candidato.md`](./ci-commit-candidato.md) (`1` regla `DTZ001` en `ruff` y `3` aserciones/CRLF en `pytest`).
3. **Ejecución real de extremo a extremo en staging vivo:** registro de identificadores reales (`dataset_version_id`, `scene_id`, `model_version_id`, `job_id`) obtenidos sobre `compose.staging.yaml`, manteniendo la regla de no sustituir evidencia pendiente por datos ficticios.
