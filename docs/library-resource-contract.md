# Contrato mínimo de recurso de biblioteca (S3-07)

**Objetivo:** definir los metadatos mínimos de un recurso de biblioteca sin
confundir su publicación con la creación o publicación de un dataset.

## Representación del recurso

El contrato mínimo requiere todos los campos de la tabla. Si un dato no aplica
o se desconoce, se representa explícitamente como se indica; no se omiten
propiedades requeridas.

| Campo | Tipo | Regla |
| :--- | :--- | :--- |
| `title` | string | Obligatorio, no vacío después de quitar espacios, máximo 200 caracteres. |
| `author` | objeto | Obligatorio. Usa `status` (`known` o `unknown`) y `name` según el [formato de atribución](./library-attribution-format.md); `orcid` es opcional. |
| `type` | string | Obligatorio. Identificador estable en minúsculas, entre 1 y 64 caracteres; ejemplos: `dataset`, `model`, `document`. Los ejemplos no forman una lista cerrada. |
| `license` | objeto o `null` | Obligatorio. Si existe, requiere `spdx_id` y admite `url`, según el [formato de atribución](./library-attribution-format.md). `null` significa que no se declaró licencia; no concede permisos de reutilización. |
| `lake_id` | UUID o `null` | Obligatorio. Identifica el lago asociado; `null` indica que el recurso no corresponde a un único lago. |
| `visibility` | string | Obligatorio. Admite `private` o `public`. `private` no aparece en el catálogo público; `public` permite descubrir el recurso en él. |

## Ejemplo

```json
{
  "title": "Guía de monitoreo del Lago Villarrica",
  "author": {
    "status": "known",
    "name": "Equipo de monitoreo"
  },
  "type": "document",
  "license": {
    "spdx_id": "CC-BY-4.0",
    "url": "https://creativecommons.org/licenses/by/4.0/"
  },
  "lake_id": "44444444-4444-4444-8444-444444444444",
  "visibility": "private"
}
```

## Regla de publicación e independencia de Dataset

Publicar un recurso de biblioteca solo cambia su disponibilidad dentro de la
biblioteca. No debe crear, publicar, actualizar ni eliminar datasets,
versiones, membresías o manifiestos; tampoco debe invocar el flujo de
publicación de versiones de Dataset. La regla se mantiene aunque
`type` tenga el valor `dataset`: publicar el recurso no publica ni modifica
ningún dataset.

## Auditoría de publicación de versión

`POST /api/v1/library/versions/{version_id}/publish` publica únicamente una
versión en estado `approved` y requiere una membresía activa `org_admin` en la
organización propietaria. `X-Organization-ID` es opcional; si se envía y no
coincide con la organización propietaria, devuelve `404` con el mensaje
genérico de versión inexistente. La respuesta y el evento usan el UUID `sub`
del JWT como actor; `published_by` y `published_at` también se persisten en
`library.resource_versions` mediante la migración `034`, con la misma identidad
y fecha UTC que `actor` y `event_date` en el evento.

El evento registra `action: publish`, `resource_type: library_resource_version`,
el UUID de versión, la organización y `event_date` UTC. `metadata` contiene
exclusivamente el número de versión; no se copia contenido privado.

Sin membresía activa en la organización propietaria, la solicitud devuelve
`404` con un mensaje genérico para evitar enumerar versiones. La precedencia
es `404` por versión/recurso inexistente, discrepancia de organización o falta
de membresía activa; `403` para un miembro sin rol `org_admin`; y `409` para
un estado distinto de `approved` o una actualización condicional que perdió
una carrera concurrente.

El evento se escribe en `public.audit_events`, cuya fecha es `event_date` y
cuyo registro es inmutable ante `UPDATE`. No se copian título, atribución,
fuente, licencia, cuerpo/archivo, tokens ni otros datos de la versión al evento.
La implementación solo consulta los identificadores, estado y número de
versión necesarios.

Limitaciones del flujo actual:

- La migración `034_add_library_version_publication.sql` añade
  `published_by` y `published_at` a `library.resource_versions`; las versiones
  existentes conservan esos campos nulos hasta que se publiquen.
- La tabla de auditoría y la transición de estado se escriben en dos llamadas
  PostgREST, no en una transacción. Si falla la inserción de auditoría después
  de publicar, la API responde `500` explícitamente, pero el estado y los
  metadatos de publicación permanecen guardados y el evento no queda
  garantizado.
- La migración de biblioteca concede acceso a `service_role`, pero el esquema
  `library` debe estar habilitado en los esquemas expuestos por la API REST de
  Supabase para que PostgREST lo resuelva.
- La migración `008_create_audit_events_table.sql` no declara un `GRANT` explícito
  para `service_role`; el despliegue debe confirmar que sus permisos efectivos
  permiten insertar eventos. Si no, el endpoint devuelve `500` tras publicar.
- El logger general de la API usa el nombre `audit_logs` y suprime fallos; este
  flujo escribe directamente a `audit_events` para usar la tabla definida por
  migración y no ocultar errores de auditoría.

## Creación de un recurso en borrador (S3-30)

`POST /api/v1/library/resources` crea un recurso y su primera versión
`draft` en una única operación. Requiere un JWT válido, el encabezado
`X-Organization-ID` y una membresía activa en esa organización con rol
`author` u `org_admin`. El identificador del recurso se conserva para las
operaciones posteriores de la biblioteca.

El cuerpo usa `resource_type` para el campo `type` del contrato y requiere
`title`, `author`, `license` y `source`. También admite `version` (por defecto
`1.0.0`), `lake_id` (por defecto `null`) y `visibility` (por defecto
`private`). `license` debe enviarse incluso cuando su valor sea `null`.
La respuesta exitosa es `201 Created` e incluye el recurso y el identificador
de su versión inicial. Un título ya usado por la misma organización responde
`409 Conflict`.

La creación no envía la versión a revisión ni la publica. La operación no
crea ni modifica datasets, versiones de dataset, membresías o manifiestos.

## Crear y consultar versiones (S3-31)

`POST /api/v1/library/resources/{resource_id}/versions` agrega una versión
inmutable al recurso. Requiere una membresía activa `author` u `org_admin` en
`X-Organization-ID`; el cuerpo incluye `version`, `author`, `license` y
`source`. La nueva versión queda en `draft`, y un SemVer ya usado para ese
recurso responde `409 Conflict`. Un recurso inexistente o ajeno a la
organización responde `404 Not Found`.

Cada versión se consulta individualmente con
`GET /api/v1/library/resources/{resource_id}/versions/{version_id}`. Cualquier
miembro activo de la organización propietaria puede consultar sus datos de
atribución y estado, sin alterar las versiones anteriores.

## Crear y consultar una versión con atribución (S3-12)

`POST /api/v1/library/versions` recibe `resource_id` y un objeto `attribution`
que requiere `author`, `license`, `version` y `source`. La clave `license` es
obligatoria, aunque su valor puede ser `null` para registrar explícitamente
que no se declaró una licencia; `source.name` no puede faltar ni estar vacío.
Un autor con `status: "unknown"` debe tener `name` y `orcid` nulos.

La operación requiere un JWT cuyo `sub` sea un UUID y una membresía activa
`author` u `org_admin` en la organización propietaria del recurso. Un recurso
inexistente o perteneciente a otra organización devuelve `404`, y un miembro
sin rol de creación recibe `403`. La versión se persiste en
`library.resource_versions` con estado `draft` y `created_by` derivado del JWT.
La respuesta conserva todos los datos de atribución. `GET
/api/v1/library/versions/{version_id}` devuelve esa misma atribución; usuarios
sin acceso a borradores ajenos reciben `404`, mientras las versiones
publicadas de recursos públicos son consultables.

## Listado autorizado de recursos (S3-32)

`GET /api/v1/library/resources` requiere un JWT y una membresía activa indicada
por `X-Organization-ID`. Devuelve los recursos de esa organización, incluso
los privados y con versiones en borrador, y los recursos públicos de otras
organizaciones solo si tienen una versión `published`. Para recursos propios
selecciona la versión más reciente; para recursos públicos ajenos devuelve la
versión publicada más reciente. No incluye borradores ni recursos privados de
otras organizaciones. Los filtros y la paginación quedan fuera de este alcance.
