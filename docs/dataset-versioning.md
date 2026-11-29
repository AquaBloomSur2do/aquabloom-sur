# Persistencia mínima de versiones de datasets

Para enlazar un dataset y su versión con una escena, un modelo y un trabajo de
ejecución mediante identificadores sintéticos, consulta el
[manifiesto de evidencia del piloto](./manifiesto-evidencia-piloto.md).

Las migraciones `013_create_dataset_versioning_schema.sql` y
`014_enforce_dataset_organization_isolation.sql` definen el versionado dentro
del esquema PostgreSQL `dataset`, separado de `public`, y su aislamiento por
organización.

## Modelo

- `dataset.datasets`: identidad y metadatos básicos del dataset.
- `dataset.datasets.organization_id`: organización propietaria del dataset.
- `dataset.versions`: versiones numeradas de cada dataset; la numeración es
  positiva y única dentro del dataset.
- `dataset.memberships`: escenas pertenecientes a una versión, referenciadas por
  proveedor e identificador externo para no acoplar la persistencia a una tabla
  de escenas que no existe en el esquema actual.
- `dataset.decisions`: historial de decisiones `accepted` o `rejected` sobre una
  pertenencia, con actor, fecha y motivo opcional.

Las relaciones de versión, pertenencia y decisión eliminan sus registros
dependientes al borrar el registro padre. Los identificadores de usuario son
opcionales y se establecen a `NULL` al eliminar una cuenta. El acceso de lectura
y escritura de servicio queda limitado a `service_role`. RLS permite a usuarios
autenticados con membership activa de su organización y rol `admin`,
`administrador`, `supervisor`, `investigador` o `auditor` leer los datasets.
Solo `admin`, `administrador` y `supervisor` pueden insertar decisiones; un
miembro sin rol reconocido no puede leer ni decidir. `anon` no tiene acceso al
esquema.

La restricción `datasets_organization_required` se agrega como `NOT VALID` para
mantener inaccesibles filas antiguas sin propietario y exigir `organization_id`
en registros nuevos o actualizados. Asigna una organización a cualquier dataset
existente antes de validar esa restricción. La lectura y escritura quedan
limitadas a `service_role` mediante grants y RLS; no se crean políticas de acceso
directo para `anon` ni `authenticated`.

La migración crea el esquema y las tablas, pero no agrega `dataset` a los
esquemas expuestos por la API REST de Supabase. Si un servicio necesita acceder
al esquema por PostgREST, debe añadirse explícitamente en la configuración de
esquemas expuestos y usar el cliente con el esquema `dataset`.

## Fixture científico reproducible

El raster sintético Sentinel-2 del piloto se genera desde
`apps/satellite/scripts/prepare_pilot_data.py`. Desde `apps/satellite`, ejecútalo
con `python scripts/prepare_pilot_data.py --seed 20250115` para regenerar el
raster y `data/metadata.json`. La metadata registra `pilot-fixture-v1`, el
identificador de escena sintética, la semilla y el origen sintético de B04, B05
y `water_mask`; la semilla determina los valores espectrales del raster.

El endpoint existente
`GET /api/v1/datasets/{dataset_id}/versions/{version_id}/manifest` incluye esos
datos bajo `pilot_fixture` y los incorpora al checksum del manifiesto. La
etiqueta `dataset_version` identifica la versión del fixture; `version_id` y
`version_number` del manifiesto siguen identificando la versión persistida del
dataset en PostgreSQL.

## Metadatos de reproducibilidad de entrenamiento (S2-158)

Al completar un trabajo de entrenamiento, `scientific_jobs.result` incluye un
objeto `reproducibility` junto con las métricas y predicciones. Registra el
`dataset_version_id`, la estrategia y proporción de partición, los tamaños de
entrenamiento y validación, la configuración recibida, `APP_VERSION` y
`ENVIRONMENT`. El baseline actual usa una partición secuencial 80/20 y no usa
aleatoriedad, por lo que `seed` se guarda como `null`.

El endpoint de estado del trabajo devuelve este objeto desde el resultado
persistido. En desarrollo, `code_version` usa `dev` si `APP_VERSION` no está
definida; en staging se recomienda configurar `APP_VERSION` con la versión o
identificador de commit desplegado.

El mismo valor normalizado de `APP_VERSION` queda registrado como
`reproducibility.processing_revision` y como
`pilot_report.provenance.processing_revision`. Si la variable está ausente o
vacía, ambos campos quedan como `null` y el informe agrega una limitación
explícita; `code_version` conserva su fallback histórico `dev`.

## Prueba de aislamiento

Ejecuta `database/tests/014_dataset_rls_isolation.sql` en una base Supabase de
desarrollo/staging con permisos de administrador, después de aplicar las
migraciones 013 y 014. El script crea usuarios y datos de prueba dentro de una
transacción y termina con `ROLLBACK`. Comprueba lectura desde otra organización,
lectura y aprobación con rol sin permiso, lectura de un investigador de la
organización propietaria y aprobación por un supervisor.

## Revisión desde la aplicación

La interfaz web de revisión consume `GET /api/v1/datasets/review` y
`POST /api/v1/datasets/memberships/{membership_id}/decisions`. La API comprueba
la membership activa del usuario y su rol antes de listar datos o registrar una
decisión. Para que el cliente Supabase del backend consulte `dataset`, ese
esquema debe estar habilitado en la configuración **Exposed schemas** de la API
de Supabase, además de tener aplicadas las migraciones 013 y 014.

### Auditoría y correlación de decisiones

Al registrar una decisión, la API inserta un evento en `public.audit_events`
después de persistir `dataset.decisions`. El evento identifica el dataset padre
con `resource_type: dataset` y `resource_id`; su metadata permitida incluye
`decision_id`, `membership_id`, `version_id`, `version_number`, la decisión y
`correlation_id`. El actor viene del `sub` autenticado y `event_date` usa el
valor predeterminado de la tabla. No se copian `reason`, identificadores de
escena ni contenido del recurso al evento.

El middleware conserva un `X-Correlation-ID` válido o acepta `X-Request-ID`;
si no recibe ninguno genera un UUID. La ruta usa el valor de `request.state` y
resuelve uno como respaldo cuando se ejecuta sin el middleware. El esquema no
tiene columna `correlation_id`, por lo que se guarda en `metadata`.

La decisión y el evento son dos escrituras PostgREST, no una transacción. Si
falla la segunda, la API devuelve `500` explícitamente, pero la decisión ya
queda persistida. La migración 008 no declara `GRANT` explícito para
`service_role`; debe verificarse su permiso efectivo de inserción. El contrato
de revisión de biblioteca describe otro flujo, pero no existe endpoint runtime
de esas decisiones en `apps/api`; esta auditoría cubre el flujo de Dataset que
sí está implementado.

La publicación consume `POST /api/v1/datasets/versions/{version_id}/publish`,
sin payload. Requiere una membership activa con rol `admin`, `administrador` o
`supervisor`; devuelve el identificador de la versión, su estado `published` y
`published_at`. La migración 017 agrega esta última columna.

## Archivos de Entrenamiento (Training Files) - S2-137
Para garantizar la integridad y seguridad (Zero Trust), los archivos de entrenamiento se generan automáticamente cuando una versión transiciona al estado `PUBLISHED`.

*   **Formato:** CSV UTF-8.
*   **Columnas Estándar:** `temperatura`, `clorofila_a`, `turbidez`, `ph` (obtenidas dinámicamente del manifiesto).
*   **Límite de Tamaño:** 1 MiB máximo por archivo.
*   **Seguridad e Integridad:**
    *   Se almacena en Supabase Storage (Bucket privado `training_files`).
    *   La BD exige un checksum estrictamente formateado (SHA-256 de 64 caracteres).
    *   Para evitar la fuga de URLs firmadas, la descarga del archivo se sirve mediante un proxy en la API (`/versions/{version_id}/training-file/download`) que exige validar el JWT por cada petición HTTP.



## Fronteras de Dominio con Ingesta (Sprint 2 - S2-129)

El módulo `Dataset` ha sido separado estructuralmente del módulo `Ingestion`.
* **Ingesta (`imports.py`):** Su responsabilidad termina al validar y almacenar archivos como "candidatos".
* **Dataset (`datasets.py`):** Es el único componente autorizado para evaluar candidatos y decidir su pertenencia a una versión oficial.

### Reglas de Negocio del Dataset
* **Pertenencia explícita:** Las importaciones no se convierten automáticamente en registros oficiales. Deben ser incorporadas mediante el endpoint `/candidates/validate` y `/versions/{version_id}/candidates`.
* **Inmutabilidad:** Una vez que una versión alcanza el estado `PUBLISHED`, es inmutable.
* **Aislamiento Organizacional:** Solo los usuarios con rol de aprobación (`admin`, `supervisor`) dentro de la organización propietaria pueden modificar el estado o registrar decisiones.

### Integración en el API Gateway
El módulo Dataset reside dentro del servicio `Core` y sus rutas (`/api/v1/datasets`) son servidas directamente por la aplicación FastAPI principal, mientras que las solicitudes a dominios satelitales y científicos son derivadas mediante el proxy del Gateway interno.
