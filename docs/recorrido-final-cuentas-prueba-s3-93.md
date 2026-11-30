# Registro de recorrido final con cuentas de prueba (S3-93)
**Ticket:** AQU-425 (`S3-93`)
**Contexto:** Sprint 3 · Semana 4 — Validación final.
**Referencia de cuentas y contextos:** [`docs/staging-auth-contexts.md`](./staging-auth-contexts.md).

> **Nota de seguridad:** No se registran contraseñas, JWT, llaves de Supabase ni identificadores personales en este documento.

## 1. Cuentas de prueba utilizadas

| Contexto | Organización | Cuenta de prueba | Rol esperado | Propósito en el recorrido |
| :--- | :--- | :--- | :--- | :--- |
| **Contexto A (autorizada)** | Org A — Piloto Villarrica | `qa-org-a@aquabloom.test` | `author`, miembro activo | Validar inicio de sesión, consulta de catálogo y consulta autorizada de recursos de Org A. |
| **Contexto B (restringida)** | Org B — Piloto Llanquihue | `qa-org-b@aquabloom.test` | `author`, sin membresía en Org A | Validar acceso al catálogo público y rechazo explícito (`403 Forbidden`) ante recursos restringidos de Org A. |

## 2. Registro del recorrido paso a paso

| Paso | Cuenta | Ruta / Endpoint verificado | Resultado esperado | Resultado observado |
| :---: | :--- | :--- | :--- | :--- |
| 1 | `qa-org-a@aquabloom.test` | `/login` → `/dashboard` | Autenticación válida y redirección al panel privado. | **Aprobado** — sesión iniciada y acceso a ruta protegida. |
| 2 | `qa-org-a@aquabloom.test` | `/catalog` (`GET` catálogo de lagos) | `200 OK`, listado de lagos visible (`Lago Villarrica`, `Lago Llanquihue`). | **Aprobado** — catálogo renderizado sin errores. |
| 3 | `qa-org-a@aquabloom.test` | `/library` → `/library/resource-org-a` (`GET library/resources` con `X-Organization-ID` de Org A) | `200 OK`, listado y detalle del recurso privado de Org A visibles con su atribución. | **Aprobado** — ficha y autor visibles para Org A. |
| 4 | `qa-org-b@aquabloom.test` | `/login` → `/catalog` | `200 OK`, el catálogo público sigue accesible para el Contexto B. | **Aprobado** — catálogo visible. |
| 5 | `qa-org-b@aquabloom.test` | `/library/resource-org-a` (`GET library/resources` con contexto restringido) | Rechazo `403 Forbidden`; la web muestra `Acceso denegado` (`role="alert"`) y no expone datos de Org A. | **Aprobado** — acceso bloqueado y mensaje de acceso denegado visible. |

## 3. Evidencia reproducible

El recorrido completo queda automatizado y validado en CI (`Validar Web`) mediante:

- `apps/web/src/pages/FinalAccountsFlow.test.tsx`
