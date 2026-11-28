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
organización propietaria. La respuesta y el evento usan el UUID `sub` del JWT
como actor; el evento registra `action: publish`, `resource_type:
library_resource_version`, el UUID de versión, la organización y `event_date`
UTC. `metadata` contiene exclusivamente el número de versión.

El evento se escribe en `public.audit_events`, cuya fecha es `event_date` y
cuyo registro es inmutable ante `UPDATE`. No se copian título, atribución,
fuente, licencia, cuerpo/archivo, tokens ni otros datos de la versión al evento.
La implementación solo consulta los identificadores, estado y número de
versión necesarios.

Limitaciones del esquema/flujo actual:

- `library.resource_versions` no tiene `published_at`; la fecha de publicación
  se conserva en `audit_events.event_date`.
- La tabla de auditoría y la transición de estado se escriben en dos llamadas
  PostgREST, no en una transacción. Si falla la inserción de auditoría después
  de publicar, la API responde `500` explícitamente, pero el estado permanece
  `published` y el evento no queda garantizado.
- La migración de biblioteca concede acceso a `service_role`, pero el esquema
  `library` debe estar habilitado en los esquemas expuestos por la API REST de
  Supabase para que PostgREST lo resuelva.
- La migración `008_create_audit_events_table.sql` no declara un `GRANT` explícito
  para `service_role`; el despliegue debe confirmar que sus permisos efectivos
  permiten insertar eventos. Si no, el endpoint devuelve `500` tras publicar.
- El logger general de la API usa el nombre `audit_logs` y suprime fallos; este
  flujo escribe directamente a `audit_events` para usar la tabla definida por
  migración y no ocultar errores de auditoría.
