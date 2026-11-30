# Acta Compartida de Restauracion y Recuperacion (`S3-75` + `S3-81`)

**Estado:** procedimiento preparado; la ejecucion real sigue pendiente. No cerrar S3-81
hasta que la prueba E2E termine sin `SKIPPED` y se complete la Seccion 4 con resultados.

## 1. Proposito y Alcance

Este documento registra la verificacion coordinada entre:
- **`S3-75` (`AQU-411`, Mathias Figueroa):** restauracion del respaldo de prueba sobre una base de datos aislada y cotejo de catalogo, recurso y referencias estructurales.
- **`S3-81` (`AQU-416`, Elsa Duran):** comprobacion funcional posterior a la restauracion para verificar que:
  1. El archivo de biblioteca (`sample_library.csv`) descargado desde Storage conserva intacto su digest **SHA-256** (`S3-34`).
  2. El informe piloto recuperado conserva intactas sus cuatro referencias de procedencia (`S3-59`): `dataset_version_id`, `scene_id`, `model_version_id` y `job_id`.

---

## 2. Estado de Dependencias Previas en `main`

Para emitir evidencia de ejecucion de extremo a extremo sobre un respaldo restaurado se requieren integradas en `main` las siguientes piezas:

| Dependencia | Tarea | Artefacto / Contrato requerido | Estado en `main` al abrir `feat/S3-81` |
| :--- | :---: | :--- | :--- |
| Carga/descarga de archivo de biblioteca con checksum | `S3-34` | Persistencia de metadatos/checksum en BD y descarga desde Storage validando SHA-256 | Requiere estar integrada antes de la corrida E2E |
| Persistencia y consulta de informe piloto vinculado | `S3-59` | Tabla de informes piloto (`035_create_pilot_reports.sql`) y endpoint de recuperacion por ID | Requiere estar integrada antes de la corrida E2E |
| Restauracion de respaldo en base aislada | `S3-75` | Dump restaurado y URL/credenciales efimeras del entorno aislado | Pendiente de ejecucion coordinada |

> **Nota de integridad:** No se incluyen valores ficticios ni evidencia simulada en la Seccion 4. El SHA-256 esperado esta fijado al valor del manifiesto S3-10. Las referencias esperadas del informe deben capturarse antes de restaurar el respaldo. Un test omitido (`SKIPPED`) no demuestra la recuperacion.

---

## 3. Procedimiento de Ejecucion Reproducible

1. **Restaurar el respaldo en entorno aislado (`S3-75`):** levantar la instancia PostgreSQL/Supabase aislada con el dump de respaldo y apuntar el Gateway/servicios de prueba a esa instancia.
2. **Configurar variables en PowerShell** (no guardar tokens ni secretos en el repositorio). Los cuatro IDs esperados se obtienen del registro previo al respaldo, no de la base ya restaurada:
   ```powershell
   $env:RECOVERY_API_BASE_URL = "https://<entorno-aislado-s3-75>"
   $env:RECOVERY_AUTH_TOKEN = "<jwt-usuario-autorizado>"
   $env:RECOVERY_ORG_ID = "<uuid-organizacion>"
   $env:RECOVERY_LIBRARY_VERSION_ID = "<uuid-version-biblioteca>"
   $env:RECOVERY_PILOT_REPORT_ID = "<uuid-informe-piloto>"
   $env:RECOVERY_EXPECTED_DATASET_VERSION_ID = "<uuid-dataset-version-previo>"
   $env:RECOVERY_EXPECTED_SCENE_ID = "<uuid-scene-previo>"
   $env:RECOVERY_EXPECTED_MODEL_VERSION_ID = "<uuid-model-version-previo>"
   $env:RECOVERY_EXPECTED_JOB_ID = "<uuid-execution-job-previo>"
   ```
   Si los endpoints acordados por S3-34 o S3-59 difieren de los valores por defecto de la prueba, configurar tambien:
   ```powershell
   $env:RECOVERY_LIBRARY_FILE_PATH = "/api/v1/library/versions/<uuid-version>/file"
   $env:RECOVERY_PILOT_REPORT_PATH = "/api/v1/pilot-reports/<uuid-informe>"
   ```
3. **Ejecutar la prueba de integracion `S3-81`:**
   ```powershell
   py -m pytest tests/integration/test_s3_81_recovery.py -v
   ```
4. **Registrar la salida real** (sin tokens ni credenciales) en la Seccion 4 de esta acta.

---

## 4. Registro de Evidencia de Ejecucion (Completar tras corrida en entorno `S3-75`)

### 4.1 Identificacion del entorno restaurado (`S3-75`)
- **Fecha y hora UTC de ejecucion:** `PENDIENTE`
- **Commit bajo prueba (`git rev-parse HEAD`):** `PENDIENTE`
- **Respaldo utilizado (identificador / fecha de dump):** `PENDIENTE`
- **Base de datos aislada destino:** `PENDIENTE`
- **Resultado de restauracion (`pg_restore` / migraciones):** `PENDIENTE`

### 4.2 Verificacion del archivo de biblioteca (`S3-81` / `S3-34`)
- **Archivo verificado:** `sample_library.csv`
- **Version de recurso (`library.resource_versions.id`):** `PENDIENTE`
- **SHA-256 esperado (manifiesto S3-10):** `c2a25f7fb98e601422a5a774fb127e03be3cd9363f17ac5a09e0f3d456133e3b`
- **SHA-256 calculado tras descarga desde Storage:** `PENDIENTE`
- **Resultado de comparacion (`hmac.compare_digest`):** `PENDIENTE`

### 4.3 Verificacion de enlaces del informe piloto (`S3-81` / `S3-59`)
- **Identificador del informe (`report_id`):** `PENDIENTE`
- **Referencias verificadas tras la restauracion:**

| Campo de procedencia | Valor esperado | Valor recuperado post-restauracion | Estado |
| :--- | :--- | :--- | :---: |
| `dataset_version_id` | `PENDIENTE` | `PENDIENTE` | `PENDIENTE` |
| `scene_id` | `PENDIENTE` | `PENDIENTE` | `PENDIENTE` |
| `model_version_id` | `PENDIENTE` | `PENDIENTE` | `PENDIENTE` |
| `job_id` | `PENDIENTE` | `PENDIENTE` | `PENDIENTE` |
