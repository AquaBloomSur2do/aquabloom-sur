# Escenario alternativo de demo — Recorrido sintético (`S3-94`)

Este documento define cómo ejecutar y registrar el recorrido alternativo de demostración cuando **no hay datos reales disponibles** o **el Gateway / sus dependencias no están listos** (`status: "degraded"` en `/api/v1/health` o respuestas `503`).

## 1. Identificación obligatoria del recorrido sintético

Todo recorrido alternativo de demo debe quedar explícitamente marcado como **sintético / no productivo**:

- En cargas o manifiestos de evidencia, incluir `"synthetic": true` (alineado con `docs/manifiesto-evidencia-piloto.md` y `docs/examples/manifiesto-evidencia-piloto.ejemplo.json`).
- En vistas o reportes que muestren datos o predicciones, mantener visibles las etiquetas de origen sintético (`is_synthetic` / `origin: 'synthetic'`), advertencias y límites de uso (`usage_limits`, ausencia de incertidumbre calibrada y no confirmación de toxicidad).
- No presentar UUIDs de prueba, métricas de fixture ni estados simulados como resultados reales de Lago Panguipulli ni como inferencia completada por el worker.

## 2. Registro de diferencias frente al recorrido real (Gateway listo y datos reales)

| Aspecto | Recorrido real (Gateway listo + datos reales) | Escenario alternativo (sin datos reales o Gateway no listo) |
| --- | --- | --- |
| **Disponibilidad del Gateway** | `/api/v1/health` responde `200` con `status: "ok"` y `unhealthy_dependencies: []`. | Gateway no disponible, en `degraded` o devolviendo `503` (`ServiceUnavailable`) con `X-Correlation-ID`. |
| **Origen de datos e insumos** | Escenas Sentinel-2 L2A, muestras in-situ y versiones de dataset/modelo reales consultadas vía API/Storage. | Datos sintéticos o fixtures locales/manifiesto de prueba (`synthetic: true`), sin persistencia real en BD ni descarga on-the-fly desde Copernicus. |
| **Ejecución e inferencia** | Trabajo encolado y procesado por el servicio/worker correspondiente con trazabilidad de ejecución real. | Simulación/fixture o trabajo de estimación sin implementación completa en worker; no se garantiza `prediction_id` ni inferencia real de extremo a extremo. |
| **Validez y trazabilidad** | Identificadores reales (`dataset_version_id`, `scene_id`, `model_version_id`, `job_id`) y auditoría del entorno. | Identificadores de ejemplo/prueba; las diferencias y limitaciones deben quedar explícitas en el registro de demo y no mezclarse con evidencia real. |

## 3. Registro de diferencias en una corrida concreta

- **Fecha y entorno probado:** 2026-11-30T01:46:00Z — entorno local de desarrollo (`Windows 11` / rama `test/S3-94-escenario-alternativo-demo`, sin stack Docker activo ni consulta a base de datos real).
- **Condición activada:** Sin datos reales disponibles y Gateway/dependencias simulados en condición degradada o no disponible (`503` / `degraded`).
- **Comprobación ejecutada:**
  - `node docs/examples/validate_pilot_evidence_manifest.mjs` → `OK: manifiesto valido; 4 entidades con UUID estables; 4 bloques JSON de Markdown validos; enlaces relativos y whitespace correctos.`
  - `python -m pytest apps/api/tests/test_gateway_health.py -q` → `8 passed`.
- **Diferencias observadas:**
  - Las entidades (`dataset`, `scene`, `model`, `execution`) operan mediante el sobre sintético (`"synthetic": true`) sin crear filas en PostgreSQL ni consultar escenas reales en Storage/PostgREST.
  - Cuando `satellite`, `scientific` o `database` no responden o devuelven `503`, `/api/v1/health` reporta `status: "degraded"` y lista las dependencias afectadas en `unhealthy_dependencies` sin exponer URLs internas ni secretos.
  - No se ejecuta inferencia real de extremo a extremo ni se genera un `prediction_id` persistido; cualquier ejemplo numérico queda acotado a fixtures de contrato con advertencias explícitas.
