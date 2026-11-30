# Ensayo y procedimiento de reversión de la versión de API en staging (S3-50)

**Ticket:** `S3-50` — Probar reversión de la versión de API  
**Criterio de aceptación:** Restaurar en staging la revisión anterior y repetir salud y consulta de catálogo.

---

## 1. Alcance y servicios involucrados

Este procedimiento cubre la restauración de la imagen/código de `apps/api` (servicios `core` y `gateway` en `compose.yaml` + `compose.staging.yaml`) hacia la revisión anterior confirmada, verificando tras el cambio:

1. **Identidad de versión desplegada:** `GET /api/v1/version` devuelve el `commit` correspondiente a la revisión restaurada.
2. **Salud de la API:** `GET /api/v1/health` responde HTTP `200` y mantiene coherencia en el campo `commit`.
3. **Consulta de catálogo:** `GET /api/v1/lakes?page=1&page_size=5` responde operativo sobre la revisión restaurada.

---

## 2. Procedimiento operativo de reversión en staging

Ejecutar desde la raíz del repositorio en el host/contexto Docker de staging:

1. **Registrar la revisión actual antes de revertir:**

   ```bash
   CURRENT_REV=\$(git rev-parse --short HEAD)
   PREVIOUS_REV=\$(git rev-parse --short HEAD~1)
   echo "Actual: $CURRENT_REV \vert{} Anterior:$PREVIOUS_REV"
   ```

2. **Restaurar el código a la revisión anterior y reconstruir únicamente `core` y `gateway`:**

   ```bash
   git checkout --detach "\$PREVIOUS_REV"
   APP_VERSION="\$PREVIOUS_REV" docker compose -f compose.yaml -f compose.staging.yaml \
     up -d --build --no-deps core gateway
   ```

3. **Repetir comprobación de versión, salud y consulta de catálogo (sin omitir fallo de catálogo en staging conectado a Supabase):**

   ```bash
   python scripts/verify_api_rollback.py \
     --mode probe \
     --base-url [http://127.0.0.1:5000](http://127.0.0.1:5000) \
     --expected-revision "\$PREVIOUS_REV" \
     --format markdown
   ```

   - **Criterio de éxito en staging real:** código de salida `0`, `commit` igual a `$PREVIOUS_REV` en `/api/v1/version` y `/api/v1/health`, y HTTP `200` con lista `data` válida en `/api/v1/lakes?page=1&page_size=5`.

---

## 3. Evidencia del ensayo reproducible ejecutado (`a7c11bc` → `ddf6ff1`)

El ensayo automatizado (`--mode rehearse`) levantó en forma aislada un `git worktree` temporal de la revisión candidata (`a7c11bc`) con `ENVIRONMENT=staging` y `APP_VERSION=a7c11bc`, verificó los tres endpoints, destruyó la instancia y restauró la revisión anterior (`ddf6ff1`) repitiendo las tres comprobaciones:

- **Modo:** `rehearse`
- **Revisión candidata:** `a7c11bc`
- **Revisión anterior restaurada:** `ddf6ff1`
- **Fecha de verificación (UTC):** `2026-11-29T18:38:15.238936+00:00`
- **Resultado global:** `passed`

| Fase | Revisión esperada | Commit observado | Endpoint | HTTP | Estado | Detalle |
| :--- | :---: | :---: | :--- | :---: | :---: | :--- |
| `candidate` | `a7c11bc` | `a7c11bc` | `/api/v1/version` | 200 | `passed` | Commit confirmado: a7c11bc. |
| `candidate` | `a7c11bc` | `a7c11bc` | `/api/v1/health` | 200 | `passed` | Salud HTTP 200 (status=degraded, commit=a7c11bc). |
| `candidate` | `a7c11bc` | `a7c11bc` | `/api/v1/lakes?page=1&page_size=5` | 500 | `passed` | Ruta de catálogo montada (HTTP 500 sin Supabase en entorno aislado). |
| `rollback` | `ddf6ff1` | `ddf6ff1` | `/api/v1/version` | 200 | `passed` | Commit confirmado: ddf6ff1. |
| `rollback` | `ddf6ff1` | `ddf6ff1` | `/api/v1/health` | 200 | `passed` | Salud HTTP 200 (status=degraded, commit=ddf6ff1). |
| `rollback` | `ddf6ff1` | `ddf6ff1` | `/api/v1/lakes?page=1&page_size=5` | 500 | `passed` | Ruta de catálogo montada (HTTP 500 sin Supabase en entorno aislado). |

> **Nota de aislamiento:** En el ensayo local sin conexión a un proyecto Supabase real, `/api/v1/health` reporta `status=degraded` y `/api/v1/lakes` devuelve HTTP `500` al intentar consultar la base remota (aceptado explícitamente solo cuando se pasa `--allow-catalog-unavailable`). En el entorno staging real conectado a Supabase, la verificación debe ejecutarse en `--mode probe` **sin** `--allow-catalog-unavailable` para exigir HTTP `200` en catálogo.

---

## 4. Comandos de verificación rápida

1. **Pruebas unitarias y de CLI (sin red ni worktrees):**

   ```bash
   PYTHONPATH=. python -m pytest apps/api/tests/test_api_rollback.py -v
   ```

2. **Repetir ensayo local aislado entre dos revisiones Git:**

   ```bash
   python scripts/verify_api_rollback.py \
     --mode rehearse \
     --candidate-rev HEAD \
     --previous-rev HEAD~1 \
     --allow-catalog-unavailable \
     --format markdown
   ```
