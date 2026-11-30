# Verificación de salud y catálogo tras el despliegue (S3-74)

## Resumen de ejecución

- **Ticket:** `S3-74` — Verificar salud y catálogo tras el despliegue
- **Revisión candidata comprobada:** `349e8b67ddc6369337f2711d1613db91cef07109` (`349e8b6`)
- **Servicio / Versión:** `AquaBloom Sur` (`v1`)
- **Fecha de verificación (UTC):** `2026-11-30T01:48:01.009636+00:00`
- **URL comprobada (HTTPS TLS local):** `https://127.0.0.1:8444`
- **Estado de despliegue remoto:** pendiente (aún no existe una URL pública HTTPS desplegada; la verificación en vivo se ejecutó sobre el Gateway levantado con TLS/OpenSSL y conectado al Supabase configurado en `apps/api/.env`).

## Evidencia de corrida HTTPS contra el Gateway

| Verificación | URL | HTTP | Estado | Duración | Correlación | Resumen |
| :--- | :--- | :---: | :---: | ---: | :--- | :--- |
| Versión desplegada | `https://127.0.0.1:8444/api/v1/version` | `200` | `passed` | 0.140s | `s3-74-b97b3789c3c2` | `service=AquaBloom Sur`, `version=v1`, `commit=349e8b67ddc6369337f2711d1613db91cef07109` |
| Salud del Gateway | `https://127.0.0.1:8444/api/v1/health` | `200` | `passed` | 2.504s | `s3-74-a68812b7cae9` | `status=degraded`, `database=ok`, `unhealthy=satellite,scientific` (ejecución aislada del Gateway con `--allow-degraded-dependencies`) |
| Catálogo de lagos (Panguipulli) | `https://127.0.0.1:8444/api/v1/lakes?page=1&limit=100` | `200` | `failed` | 0.140s | `s3-74-b7c95773a0ac` | La base conectada devolvió `{"items":[],"page":1,"page_size":100,"total":0}`; el registro de **Panguipulli** aún no está cargado en esa instancia. |

## Bloqueos externos registrados (sin datos inventados)

1. **Sin entorno remoto HTTPS desplegado:** la comprobación contra la URL pública final queda pendiente del despliegue en la nube.
2. **Catálogo sin semilla de Panguipulli en la BD conectada:** `/api/v1/lakes` respondió `200 OK` con `total: 0`, por lo que debe cargarse el registro de Panguipulli antes de la verificación final en el entorno remoto.
3. **Servicios auxiliares apagados durante la corrida aislada:** `satellite` y `scientific` devolvieron timeout en `/api/v1/health`, mientras `database` respondió `ok`.

## Verificación automatizada local

- `ruff check scripts/verify_deployment_health_catalog.py apps/api/tests/test_deployment_health_catalog.py`: **All checks passed**.
- `PYTHONPATH=. python -m pytest apps/api/tests/test_deployment_health_catalog.py -v`: **12 passed** (incluye rechazo de `http://` y URLs con credenciales, paginación de `/api/v1/lakes` encontrando **Lago Panguipulli**, validación de commit esperado, modo degradado controlado, CLI con exportación JSON/Markdown e integración contra las rutas reales de `apps.api.app.main:app`).

## Comando reproducible para el despliegue HTTPS remoto

Una vez desplegada la revisión candidata sobre HTTPS y poblado el catálogo con Panguipulli:

~~~bash
python scripts/verify_deployment_health_catalog.py \
  --base-url https://<dominio-gateway-desplegado> \
  --expected-commit 349e8b6 \
  --format markdown
~~~
