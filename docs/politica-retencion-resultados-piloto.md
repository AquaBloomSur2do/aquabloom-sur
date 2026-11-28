# Política de retención de resultados piloto (S3-18)

## 1. Alcance y estado actual

Esta política se aplica a los trabajos creados por `/api/v1/executions/` y por
el puente del Gateway `/api/v1/executions/jobs`. Ambos invocan
`create_execution_job_service`; el trabajo se ejecuta con `BackgroundTasks` en
el proceso FastAPI, no en la cola Redis de `measurement-summary`. El código
dirige la persistencia a `public.scientific_jobs`.

**Discrepancia de esquema corregida en el repositorio:** el código escribe
`dataset_version_id` en `public.scientific_jobs` y `JobStatus` también lo
modela. Las migraciones históricas `022_scientific_jobs_idempotency.sql` y
`019_create_scientific_jobs_table.sql` no resolvían esa discrepancia: la segunda
creaba la columna en `scientific.jobs`. La nueva migración
`030_add_dataset_version_id_to_public_scientific_jobs.sql` agrega la columna
UUID nullable a la tabla pública, con FK a `dataset.versions(id)` e índice.
Debe aplicarse en cada entorno antes de esperar que ese vínculo esté disponible
en la base de datos; los registros anteriores a su aplicación pueden mantener
el valor `NULL`.

El repositorio no define un plazo de retención, una tarea programada de
limpieza, una papelera, ni un endpoint de borrado para esos trabajos. Por tanto,
la retención de la fila y de los datos de Storage es indefinida mientras no se
apruebe una limpieza manual para el piloto. La limpieza descrita aquí es una
regla operativa; no está automatizada por la aplicación.

## 2. Qué se retiene

| Dato | Capa y campos reales | Regla |
| --- | --- | --- |
| Registro del trabajo | PostgreSQL/Supabase, `public.scientific_jobs`: `id`, `organization_id`, `requested_by`, `job_type`, `status`, `config`, `result`, `error_message`, `idempotency_key`, `created_at`, `updated_at`, `started_at`, `completed_at`, `model_version_id`, `scene_id` y `dataset_version_id` (agregado por la migración 030). | Retener la fila completa durante el piloto y hasta que el responsable autorice su cierre. En la API `JobStatus.id` se serializa con el alias `job_id`; la columna persistida sigue llamándose `id`. La columna de versión es nullable y los trabajos previos a la migración pueden no tenerla poblada. |
| Resultado y reproducibilidad de entrenamiento | `scientific_jobs.result` (JSONB), serializado desde `TrainingResult`: `model`, `baseline`, `prediction_value`, `predictions`, `metrics`, `version`, `dataset_version_id`, `model_version_id`, `reproducibility`, `status` y `warnings`. `reproducibility` contiene `dataset_version_id`, `partition` (`strategy`, `split_ratio`, `train_sample_count`, `validation_sample_count`), `seed`, `configuration`, `code_version` y `environment`. | Retener el resultado completo y sus métricas. El entrenamiento actual usa partición secuencial 80/20 y `seed: null`; no se debe reconstruir ni sustituir esta evidencia por logs. |
| Datos de entrada versionados | Esquema `dataset`: `versions`, `training_manifests` y el CSV referenciado por `training_manifests.storage_path` en el bucket privado `training_files`. El manifiesto registra `version_id`, `storage_path`, `checksum`, `variables` y `created_at`. | No purgar una versión, su manifiesto o su archivo mientras un resultado retenido dependa de `dataset_version_id`. El trabajador verifica el SHA-256 del CSV antes de procesarlo. |
| Referencias de modelo/escena, cuando aplican | `scientific_jobs.model_version_id`, `scientific_jobs.scene_id` y `scientific_jobs.dataset_version_id`; para entrenamiento, también `config.version_id` y los identificadores de versión del resultado. Para estimación, `result` incluye `model_id`, `scene_id`, `model_type`, `artifact_checksum`, `point_count` y `predictions`. | Retener los UUID de origen y los registros referenciados mientras se conserve el trabajo. No borrar escenas referenciadas: la FK de `scene_id` usa `ON DELETE RESTRICT`; la nueva FK de versión usa `ON DELETE SET NULL`. |
| Resultados de estimación guardados por el flujo de predicciones | Separadamente, `scientific.predictions`: `id`, `organization_id` (agregado por migración), `model_version_id`, `scene_id`, `result`, `rules` y `created_at`. | Es un registro distinto: la tabla no tiene `job_id` y no se debe tratar como parte de una limpieza de `scientific_jobs`. Retenerlo según su propia decisión de piloto; la FK a escena también usa `ON DELETE RESTRICT`. |
| Correlación y logs | `X-Correlation-ID` se devuelve en la respuesta y aparece como `correlation_id` en los logs de inicio/finalización/error. No es una columna de `scientific_jobs` ni parte de `JobStatus`. | Mantener los logs según la política del entorno. Antes de eliminarlos, el operador debe copiar manualmente el valor de correlación junto a `job_id` y `organization_id` en el registro de auditoría aprobado para el piloto. Esa captura no la realiza el código de AquaBloom Sur. |

`TraceabilityEvidence` está definido como modelo Pydantic en
`schemas_execution.py` y `JobStatus` lo expone como campo opcional. El flujo de
entrenamiento actual no lo genera automáticamente ni hay una columna o tabla
SQL independiente para ese tipo. La evidencia de entrenamiento disponible
incluye la fila del trabajo, `result.reproducibility`, el vínculo a la
versión/manifiesto y el checksum que también aparece en
`result.pilot_report.provenance.manifest`.

El módulo `model_artifacts.py` ofrece `save_model_artifact`, que puede añadir
`result.model_artifact` con `job_id`, `bucket`, `storage_path`, `checksum` y
`size_bytes`. La migración 028 crea el bucket privado `model_artifacts` y su
política restrictiva, pero el flujo actual de `process_scientific_job` no llama
a `save_model_artifact`. Por tanto, el bucket existe como infraestructura, pero
no se debe presumir que cada ejecución haya producido un artefacto. Si una
ejecución concreta sí tiene ese objeto, conservar tanto la referencia como el
archivo hasta que se apruebe su limpieza.

## 3. Qué puede limpiarse y procedimiento

La limpieza solo se autoriza al cerrar o depurar un piloto, con aprobación del
responsable de los datos y después de comprobar que se conservaron los campos y
vínculos descritos en esta política. No hay un período numérico configurado en
el repositorio: la decisión es manual y debe considerar los compromisos de
retención externos que apliquen.

| Elemento | Qué ocurre hoy | Regla de limpieza |
| --- | --- | --- |
| Copias de trabajo en memoria | El servicio descarga el CSV y crea bytes, filas y resultados en memoria durante la llamada. No crea una copia temporal persistente en disco. | Al terminar la función, esos objetos dejan de ser parte del resultado persistido; no requieren una tarea de borrado de archivos. No confundirlos con el CSV oficial en `training_files`. |
| Cola Redis `scientific:tasks` | Corresponde a `measurement-summary`, no a `/api/v1/executions`. El productor encola mediciones y `BRPOP` retira el mensaje al consumirlo; el resumen solo se escribe en logs, no se guarda en PostgreSQL. `compose.yaml` no declara opciones de persistencia ni volumen y no hay TTL configurado por la aplicación. | No usarla como archivo de trabajos o resultados. Si quedan mensajes y el operador decide descartarlos, inspeccionar esa cola concreta y purgarla manualmente; no ejecutar un vaciado general de Redis ni asumir que un mensaje contiene un `job_id` de ejecución. |
| Logs del proceso/API/worker | Se emiten al logger; la configuración de retención/rotación depende del entorno de ejecución y no está definida por el repositorio. | No eliminar la única copia del `correlation_id` antes de registrarlo manualmente junto con `job_id` y `organization_id` en el registro de auditoría del piloto. La conservación de logs no sustituye a la fila de base de datos. |
| Fila `public.scientific_jobs` y su JSON `config`/`result` | Persistencia permanente de aplicación; no existe endpoint o tarea de limpieza. | No eliminar ni recortar el JSON como limpieza rutinaria: `config` contiene la solicitud y `result` contiene métricas, predicciones y reproducibilidad. Una eliminación excepcional es manual y debe conservar previamente el registro mínimo requerido en un medio de auditoría aprobado. |
| CSV/manifiesto de la versión de dataset | Son entradas versionadas reutilizables, no temporales creados por cada ejecución. | No borrar como parte de la limpieza de un solo trabajo. Evaluar la versión, el manifiesto y el archivo en conjunto y solo tras comprobar que ningún otro trabajo retenido depende de ellos. |
| Artefacto `model_artifact` opcional | Solo existe si un llamador usa explícitamente `save_model_artifact`; no lo genera el flujo actual de ejecución por defecto. | Si existe, comprobar primero todas las referencias antes de eliminar el objeto de Storage. No dejar una referencia `model_artifact` apuntando a un objeto purgado. |
| `scientific.predictions` | Es una persistencia separada, no enlazada por `job_id`. | No incluir sus filas en una limpieza de trabajos; requiere decisión y verificación independientes. |

Para una purga manual de un registro, el responsable debe identificar la fila por
`id` y `organization_id`, verificar que el trabajo no está en curso y que el
resultado/evidencia requerida ya fue conservado, y comprobar sus referencias
antes de operar directamente en la base de datos o Storage con credenciales
autorizadas. No se debe borrar una organización como método de limpieza: la FK
de `organization_id` en `public.scientific_jobs` tiene `ON DELETE CASCADE` y
eliminaría sus trabajos. `requested_by` puede quedar en `NULL` al eliminar al
usuario, por su FK `ON DELETE SET NULL`; por ello no es un sustituto de
`organization_id` ni de `job_id`.

## 4. Referencias mínimas que deben sobrevivir

Para cualquier resultado retenido, mantener juntos:

- `scientific_jobs.id` (el mismo identificador que la respuesta expone como
  `job_id`) y `organization_id`.
- `job_type`, `status`, `created_at`, `started_at`, `completed_at` y, si
  corresponde, `error_message`.
- `config` y `result` completos mientras el objetivo sea preservar la
  reproducibilidad de la ejecución.
- Los vínculos aplicables: `config.version_id`; `model_version_id` y
  `scene_id`; además de `result.dataset_version_id`,
  `result.reproducibility.dataset_version_id` y `result.model_artifact` cuando
  existan. La columna de nivel superior `dataset_version_id` se agrega mediante
  la migración 030; verifica que esté aplicada en el entorno y considera que
  los trabajos anteriores pueden tenerla en `NULL`.
- `idempotency_key` cuando se haya enviado; es opcional, pero forma parte de la
  fila y su índice único es por `organization_id`.
- `X-Correlation-ID` mediante el registro manual indicado arriba si se exige
  que sobreviva a la eliminación/rotación de logs. Actualmente no hay una
  referencia persistida en DB que permita recuperarlo después.

Los UUID de dataset, modelo y escena solo son referencias útiles si los
registros de origen y, para entrenamiento, el manifiesto/archivo necesario
siguen disponibles. `TraceabilityEvidence` es un modelo de la API, no una tabla
de base de datos ni evidencia que el entrenamiento genere automáticamente.

## 5. Ejemplo ficticio de una ejecución antes y después

Este ejemplo es completamente ficticio e ilustrativo: UUID, checksum, fechas,
identificadores y valores son sintéticos y no corresponden a datos reales ni a
credenciales. Representa diez filas de datos CSV (además de la cabecera) con
las cuatro columnas que exige el manifiesto: `temperatura`, `clorofila_a`,
`turbidez` y `ph`. Las primeras ocho filas tienen media `5.0` para
`clorofila_a`; las dos filas de validación son `6.0` y `8.0`. El baseline
predice `[5.0, 5.0]`, por lo que `mae = 2.0` y
`rmse = 2.23606797749979`. El manifiesto de la base de datos no declara el
conteo de filas; en este ejemplo, las diez filas corresponden a los conteos de
entrenamiento (8) y validación (2) del resultado.

### Antes de la limpieza

Ejemplo de fila y resultado que el flujo de entrenamiento intenta guardar en
`public.scientific_jobs` (se omiten solo campos que no son relevantes). La
columna superior `dataset_version_id` refleja el payload generado por el
código. La migración 030 ya define esa columna para `public.scientific_jobs`;
en un entorno debe aplicarse antes de ejecutar el flujo. Este objeto es una
representación ilustrativa y no una prueba de que una instalación concreta haya
aplicado la migración:

```json
{
  "id": "a418ad18-1595-4db8-ae78-4e7924d35bf0",
  "organization_id": "ea67a33e-9694-4e8f-aad8-5d055f1c89ab",
  "requested_by": "b9c50de9-9b86-47ef-8c43-5089dd7b3151",
  "job_type": "training",
  "status": "completed",
  "idempotency_key": "pilot-s3-18-run-001",
  "config": {
    "dataset_id": "0df21491-9b94-4f41-84a4-4d3e2d9e59c0",
    "version_id": "1b603793-0d67-4a82-97a3-27eb8bc09ab4",
    "epochs": 100,
    "learning_rate": 0.001
  },
  "dataset_version_id": "1b603793-0d67-4a82-97a3-27eb8bc09ab4",
  "model_version_id": null,
  "scene_id": null,
  "error_message": null,
  "created_at": "2026-10-12T10:00:00Z",
  "started_at": "2026-10-12T10:00:01Z",
  "completed_at": "2026-10-12T10:00:02Z",
  "updated_at": "2026-10-12T10:00:02Z",
  "result": {
    "model": "baseline",
    "baseline": {
      "strategy": "mean_clorofila_a",
      "target_variable": "clorofila_a",
      "prediction_value": 5.0,
      "train_sample_count": 8,
      "validation_sample_count": 2
    },
    "prediction_value": 5.0,
    "predictions": [5.0, 5.0],
    "metrics": {
      "mae": 2.0,
      "rmse": 2.23606797749979
    },
    "version": "1b603793-0d67-4a82-97a3-27eb8bc09ab4",
    "dataset_version_id": "1b603793-0d67-4a82-97a3-27eb8bc09ab4",
    "model_version_id": null,
    "reproducibility": {
      "dataset_version_id": "1b603793-0d67-4a82-97a3-27eb8bc09ab4",
      "partition": {
        "strategy": "sequential",
        "split_ratio": 0.8,
        "train_sample_count": 8,
        "validation_sample_count": 2
      },
      "seed": null,
      "configuration": {
        "algorithm": "baseline",
        "baseline_strategy": "mean_clorofila_a",
        "training_config": {
          "dataset_id": "0df21491-9b94-4f41-84a4-4d3e2d9e59c0",
          "version_id": "1b603793-0d67-4a82-97a3-27eb8bc09ab4",
          "epochs": 100,
          "learning_rate": 0.001
        },
        "split_strategy": "sequential",
        "split_ratio": 0.8
      },
      "code_version": "staging-local",
      "environment": "staging"
    },
    "status": "completed",
    "warnings": [
      "Modelo baseline de referencia basado en la media de clorofila_a de entrenamiento; no incorpora variables espectrales ni espaciales.",
      "Tamaño de muestra reducido (entrenamiento=8, validación=2); interpretar métricas con precaución."
    ]
  }
}
```

La versión usada sigue apuntando a su fila `dataset.training_manifests`. Para
que el ejemplo del insumo sea verificable, el CSV UTF-8 sintético (con diez
filas de datos y una línea nueva final) es:

```csv
temperatura,clorofila_a,turbidez,ph
15.0,4,0.5,7.0
15.1,4,0.5,7.0
15.2,4,0.5,7.0
15.3,4,0.5,7.0
15.4,6,0.6,7.1
15.5,6,0.6,7.1
15.6,6,0.6,7.1
15.7,6,0.6,7.1
15.8,6,0.7,7.2
15.9,8,0.8,7.3
```

Su fila ficticia de manifiesto en `dataset.training_manifests` es:

```json
{
  "id": "d27dcc64-4636-477d-94d2-d2b112e111a6",
  "version_id": "1b603793-0d67-4a82-97a3-27eb8bc09ab4",
  "storage_path": "pilot/s3-18/training.csv",
  "checksum": "7d562e08846e1df0572eeaf8cccc573c615bdf0657f8c374f69a17b89fcf4f2b",
  "variables": ["temperatura", "clorofila_a", "turbidez", "ph"],
  "created_at": "2026-10-12T09:59:00Z"
}
```

Ese SHA-256 corresponde exactamente al contenido CSV anterior. El archivo vive
en el bucket privado `training_files`. La ejecución usó
además el `X-Correlation-ID: pilot-s3-18-corr-001`, visible en sus logs, pero
ese valor no está en la fila JSON anterior. Los bytes descargados y las filas
parseadas fueron datos en memoria; no se creó un archivo temporal de ejecución
ni una entrada en Redis para este `job_id`.

### Después de limpiar los temporales de ejecución

La fila `scientific_jobs`, incluidos `config`, `result` y todos los UUID,
permanece igual que antes. Se conserva también el manifiesto y el CSV de la
versión publicada. Tras aplicar la migración 030, `dataset_version_id` queda
disponible como columna nullable para nuevos trabajos. Los bytes/filas de
trabajo ya no son una copia persistente ni hay una clave Redis de este trabajo
que borrar. Antes de retirar los logs,
el operador copia manualmente esta relación en el registro de auditoría
aprobado para el piloto:

| Referencia conservada | Valor de prueba | Capa |
| --- | --- | --- |
| `job_id` (columna `id`) | `a418ad18-1595-4db8-ae78-4e7924d35bf0` | `public.scientific_jobs` y registro de auditoría |
| `organization_id` | `ea67a33e-9694-4e8f-aad8-5d055f1c89ab` | `public.scientific_jobs` y registro de auditoría |
| `dataset_version_id` | `1b603793-0d67-4a82-97a3-27eb8bc09ab4` | `public.scientific_jobs.dataset_version_id`, `config.version_id`, resultado, reproducibilidad y manifiesto (columna creada por la migración 030) |
| Estado/resultado final | `completed`, métricas, predicciones y `reproducibility` mostrados arriba | `public.scientific_jobs.result` |
| `X-Correlation-ID` / `correlation_id` | `pilot-s3-18-corr-001` | Logs hasta captura; luego registro manual de auditoría |

Así, la limpieza ejemplificada no borra el trabajo ni la evidencia de
reproducibilidad. El registro manual de correlación es una acción exigida por
esta política, no una persistencia que ya implemente la aplicación.

## 6. Limitaciones Científicas y Brechas de Trazabilidad Detectadas

Las siguientes limitaciones describen el comportamiento del código y del
esquema revisados; no deben interpretarse como evidencia científica adicional:

| Brecha o limitación | Estado comprobado | Implicación para la retención |
| --- | --- | --- |
| Columna `dataset_version_id` de `public.scientific_jobs` | La migración 030 la agrega como UUID nullable con FK `ON DELETE SET NULL` a `dataset.versions(id)`. Las filas históricas pueden conservar `NULL`; el entorno debe aplicar la migración. | Conservar también `config.version_id`, `result.dataset_version_id` y el manifiesto. La columna por sí sola no recupera referencias que no se hayan escrito antes de aplicar la migración. |
| **Sin vínculo persistido a `satellite.scenes.id` para entrenamientos** | `public.scientific_jobs.scene_id` se persiste para estimaciones y tiene FK a `satellite.scenes(id)`; las membresías de dataset almacenan `scene_provider` y `scene_external_id`, no una FK a la escena satelital. | No afirmar que un trabajo de entrenamiento permite reconstruir una relación directa con cada escena catalogada. Para estimaciones, conservar `scene_id` y la fila de escena referenciada. |
| Correlación de la petición | `X-Correlation-ID` se registra en logs, pero no se persiste como columna de `public.scientific_jobs`. | Capturar manualmente la relación con `job_id` y `organization_id` antes de eliminar o rotar los logs, si el piloto la requiere. |
| Evidencia de trazabilidad estructurada | `TraceabilityEvidence` existe como modelo Pydantic opcional; el flujo de entrenamiento no lo genera automáticamente y no hay una tabla SQL dedicada. | No tratar el tipo del contrato como evidencia persistida. Retener `result.reproducibility`, `pilot_report` y los vínculos a los datos de origen disponibles. |
| Alcance del modelo de entrenamiento | El baseline actual predice la media de `clorofila_a`; no incorpora variables espectrales ni espaciales. La partición es secuencial 80/20 y `seed` es `null`. | Conservar las limitaciones, configuración y tamaños de muestra del resultado; no presentar las métricas de este ejemplo como validación generalizable. |

## Fuentes de implementación

- [Puente del Gateway](../apps/api/app/gateway/executions_bridge.py),
  [ejecuciones científicas](../apps/scientific/app/domains/execution/service_execution.py),
  [controlador](../apps/scientific/app/domains/execution/controller_execution.py),
  [esquemas](../apps/scientific/app/domains/execution/schemas_execution.py) y
  [persistencia](../apps/scientific/app/domains/execution/model_execution.py).
- [Correlación](../apps/scientific/app/core/correlation.py),
  [artefactos de modelo](../apps/scientific/app/domains/execution/model_artifacts.py),
  [predicciones](../apps/scientific/app/domains/prediction/model_prediction.py) y
  [Compose](../compose.yaml).
- [Worker Redis](../apps/scientific/app/worker.py),
  [cola Satellite](../apps/satellite/app/core/queueing.py) y
  [documentación del worker](./scientific-worker.md).
- [Versiones y manifiestos de datasets](./dataset-versioning.md),
  [migración de manifiestos](../database/migrations/018_create_training_manifests.sql),
  [bucket privado de artefactos](../database/migrations/028_create_private_model_artifacts_bucket.sql),
  [tabla científica anterior](../database/migrations/019_create_scientific_jobs_table.sql),
  [migración de trabajos](../database/migrations/022_scientific_jobs_idempotency.sql),
  [columna de versión de dataset en trabajos públicos](../database/migrations/030_add_dataset_version_id_to_public_scientific_jobs.sql),
  [alcance organizacional](../database/migrations/023_scientific_jobs_organization_scope.sql),
  [referencias de estimación](../database/migrations/027_link_estimation_jobs.sql) y
  [resultados de predicción](../database/migrations/025_create_scientific_predictions.sql),
  [alcance organizacional de predicciones](../database/migrations/026_add_organization_scope_to_scientific_predictions.sql).
