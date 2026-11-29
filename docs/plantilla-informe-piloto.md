# Plantilla oficial del informe piloto (`S3-58`)

Esta plantilla define el formato estándar del informe científico del piloto de **AquaBloom Sur** (Lago Panguipulli), alineado con el contrato `PilotReport` de `S3-09` (`apps/scientific/app/domains/execution/schemas_execution.py`), la [guía del recorrido piloto de estimación](./pilot-estimation-guide.md) y el [manifiesto de evidencia del piloto](./manifiesto-evidencia-piloto.md).

## Reglas obligatorias de llenado

1. **Secciones fijas:** Todo informe piloto debe contener exactamente las cuatro secciones de segundo nivel: `## Método`, `## Resultados`, `## Limitaciones` y `## Referencias`.
2. **Prohibido inventar identificadores o enlaces:** Cuando una referencia no haya sido persistida o informada por la API o la ejecución, debe escribirse explícitamente **`No informado`**. Nunca deben generarse UUIDs, rutas ni URLs ficticias.
3. **Consistencia de identificadores:**
   - `dataset_id`: UUID del dataset en `dataset.datasets`.
   - `dataset_version_id`: UUID de la versión publicada en `dataset.versions` (`version_id`).
   - `scene_id`: UUID interno de la escena en `scenes.id` (no confundir con `scene_identifier`, que es el código externo Sentinel-2).
   - `model_version_id`: UUID de la versión del modelo entrenado.
   - `execution_job_id`: UUID del trabajo de ejecución en `scientific_jobs` (`job_id`).
4. **Advertencias científicas obligatorias:** Todo informe debe declarar explícitamente el carácter preliminar o experimental del piloto y el límite de interpretación de `clorofila_a` como indicador de biomasa algal (no confirma toxicidad por sí solo).

---

## Estructura base de la plantilla

```markdown
# Informe Piloto — <Nombre del Lago o Caso de Estudio>

- **Identificador de ejecución (`execution_job_id`):** <UUID en scientific_jobs | No informado>
- **Tipo de ejecución:** <training | estimation>
- **Estado del trabajo:** <completed | failed>
- **Fecha de generación (UTC):** <YYYY-MM-DDTHH:MM:SSZ>

## Método

- **Modelo (`model`):** <identificador del modelo, p. ej. baseline>
- **Estrategia (`strategy`):** <estrategia aplicada, p. ej. mean_clorofila_a>
- **Variable objetivo (`target_variable`):** <variable predicha, p. ej. clorofila_a>
- **Estrategia de partición (`split_strategy`):** <sequential | No aplica en estimación>
- **Proporción de partición (`split_ratio`):** <número entre 0 y 1, p. ej. 0.8 | No aplica>
- **Configuración (`configuration`):** <parámetros efectivos en formato clave=valor o JSON>
- **Versión de código (`code_version`):** <SHA o versión del servicio científico>
- **Entorno (`environment`):** <local | staging | production>

## Resultados

- **Valor de predicción (`prediction_value`):** <valor numérico finito> <unit>
- **Unidad de medida (`unit`):** <ug/L | unidad explícita del contrato>
- **Predicciones individuales (`predictions`):**
  - Muestra 1: <valor numérico> <unit>
- **Métricas de evaluación (`metrics`):**
  - **MAE (`mae`):** <valor >= 0> <unit>
  - **RMSE (`rmse`):** <valor >= 0> <unit>
- **Muestras de entrenamiento (`train_sample_count`):** <entero >= 1>
- **Muestras de validación (`validation_sample_count`):** <entero >= 1>

## Limitaciones

- <Limitación 1: alcance preliminar y tamaño muestral del piloto>
- <Limitación 2: clorofila-a estima biomasa algal y no confirma toxicidad ni floración nociva sin análisis complementario>
- <Limitación 3: origen sintético o experimental de los insumos cuando corresponda>

## Referencias

- **Dataset (`dataset_id`):** <UUID | No informado>
- **Versión de dataset (`dataset_version_id`):** <UUID | No informado>
- **Escena satelital (`scene_id`):** <UUID interno en scenes.id | No informado>
- **Identificador externo de escena (`scene_identifier`):** <código Sentinel-2 | No informado>
- **Versión de modelo (`model_version_id`):** <UUID | No informado>
- **Ejecución científica (`execution_job_id`):** <UUID en scientific_jobs | No informado>
- **Checksum del manifiesto (`manifest_checksum`):** <SHA-256 de 64 caracteres hexadecimales | No informado>
- **Ubicación del manifiesto (`storage_path`):** <ruta o URL verificable | No informado>
- **Fuentes declaradas (`sources`):** <lista de fuentes con ID, nombre y checksum | No informado>
```

---

## Ejemplo 1: Informe piloto completo y válido

El siguiente ejemplo muestra un informe que cumple íntegramente el contrato `PilotReport` (`S3-09`) y contiene todas las referencias de trazabilidad:

```markdown
# Informe Piloto — Lago Panguipulli

- **Identificador de ejecución (`execution_job_id`):** 99999999-9999-4999-8999-999999999999
- **Tipo de ejecución:** estimation
- **Estado del trabajo:** completed
- **Fecha de generación (UTC):** 2026-03-16T08:15:00Z

## Método

- **Modelo (`model`):** baseline
- **Estrategia (`strategy`):** mean_clorofila_a
- **Variable objetivo (`target_variable`):** clorofila_a
- **Estrategia de partición (`split_strategy`):** sequential
- **Proporción de partición (`split_ratio`):** 0.8
- **Configuración (`configuration`):** `{"epochs": 100, "learning_rate": 0.001}`
- **Versión de código (`code_version`):** 0bd4d3c
- **Entorno (`environment`):** staging

## Resultados

- **Valor de predicción (`prediction_value`):** 14.5000 ug/L
- **Unidad de medida (`unit`):** ug/L
- **Predicciones individuales (`predictions`):**
  - Muestra 1: 14.5000 ug/L
  - Muestra 2: 14.5000 ug/L
- **Métricas de evaluación (`metrics`):**
  - **MAE (`mae`):** 1.2500 ug/L
  - **RMSE (`rmse`):** 2.1000 ug/L
- **Muestras de entrenamiento (`train_sample_count`):** 8
- **Muestras de validación (`validation_sample_count`):** 2

## Limitaciones

- Resultado piloto preliminar obtenido con modelo baseline de referencia sobre Lago Panguipulli.
- La concentración estimada de `clorofila_a` (ug/L) es un indicador de biomasa algal y no constituye diagnóstico de toxicidad ni alerta sanitaria por sí sola.
- Insumo de prueba controlado; no incluye intervalos de incertidumbre calibrados en campo.

## Referencias

- **Dataset (`dataset_id`):** 11111111-1111-4111-8111-111111111111
- **Versión de dataset (`dataset_version_id`):** 22222222-2222-4222-8222-222222222222
- **Escena satelital (`scene_id`):** 66666666-6666-4666-8666-666666666666
- **Identificador externo de escena (`scene_identifier`):** S2B_MSIL2A_20260315T143000_N0509_R053_T18HYC_20260315T164500
- **Versión de modelo (`model_version_id`):** 77777777-7777-4777-8777-777777777777
- **Ejecución científica (`execution_job_id`):** 99999999-9999-4999-8999-999999999999
- **Checksum del manifiesto (`manifest_checksum`):** 3333333333333333333333333333333333333333333333333333333333333333
- **Ubicación del manifiesto (`storage_path`):** `datasets/11111111-1111-4111-8111-111111111111/versions/22222222-2222-4222-8222-222222222222/manifest.json`
- **Fuentes declaradas (`sources`):** `src-panguipulli-01` (Monitoreo Piloto Panguipulli, checksum `aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa`)
```

---

## Ejemplo 2: Informe con campos obligatorios ausentes (trazabilidad incompleta)

Este ejemplo ilustra dos reglas críticas de validación definidas en `S3-09`:

1. **Referencias opcionales o aún no persistidas en la respuesta:** Si `dataset_id`, `scene_id`, `model_version_id` o `storage_path` no están presentes en la ejecución, deben marcarse explícitamente como **`No informado`** (sin inventar UUIDs ni enlaces).
2. **Campos obligatorios ausentes del contrato (`PilotReport`):** Si falta un campo obligatorio exigido por el esquema (`dataset_version_id`, `execution_job_id`, `limitations` vacío o sección `provenance` ausente), el informe **no es válido para cierre** y el servicio científico rechaza la construcción y validación del reporte (`ValidationError` / `422`).

```markdown
# Informe Piloto — Caso con referencias y campos obligatorios ausentes

- **Identificador de ejecución (`execution_job_id`):** No informado
- **Tipo de ejecución:** training
- **Estado del trabajo:** failed
- **Fecha de generación (UTC):** 2026-03-16T08:20:00Z

## Método

- **Modelo (`model`):** baseline
- **Estrategia (`strategy`):** mean_clorofila_a
- **Variable objetivo (`target_variable`):** clorofila_a
- **Estrategia de partición (`split_strategy`):** sequential
- **Proporción de partición (`split_ratio`):** 0.8
- **Configuración (`configuration`):** `{}`
- **Versión de código (`code_version`):** 0bd4d3c
- **Entorno (`environment`):** staging

## Resultados

- **Valor de predicción (`prediction_value`):** 11.2000 ug/L
- **Unidad de medida (`unit`):** ug/L
- **Predicciones individuales (`predictions`):**
  - Muestra 1: 11.2000 ug/L
- **Métricas de evaluación (`metrics`):**
  - **MAE (`mae`):** 0.9500 ug/L
  - **RMSE (`rmse`):** 1.4000 ug/L
- **Muestras de entrenamiento (`train_sample_count`):** 4
- **Muestras de validación (`validation_sample_count`):** 1

## Limitaciones

- No informado (campo obligatorio ausente: `PilotReport.limitations` exige al menos una limitación explícita; este borrador es rechazado hasta completar las advertencias científicas).

## Referencias

- **Dataset (`dataset_id`):** No informado
- **Versión de dataset (`dataset_version_id`):** No informado
- **Escena satelital (`scene_id`):** No informado
- **Identificador externo de escena (`scene_identifier`):** No informado
- **Versión de modelo (`model_version_id`):** No informado
- **Ejecución científica (`execution_job_id`):** No informado
- **Checksum del manifiesto (`manifest_checksum`):** No informado
- **Ubicación del manifiesto (`storage_path`):** No informado
- **Fuentes declaradas (`sources`):** No informado
```

> **Resultado de validación esperado para el Ejemplo 2:** Rechazado por ausencia de campos obligatorios de procedencia (`dataset_version_id`, `manifest_checksum`) y de `limitations` no vacío, preservando `No informado` en cada campo faltante sin rellenar valores ficticios.
