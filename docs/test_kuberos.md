# Evidencia de verificación: imágenes y autodeploy para Kubero UCT

| Campo | Valor |
|---|---|
| Fecha | 2026-12-01 |
| Rama | `chore/kubero-autodeploy` |
| Base | `origin/main` = `6f784a3` (*Merge pull request #352 from AquaBloomSur2do/feat/api-pg-core-base*), integrada por fast-forward con `git merge origin/main --no-edit` |
| Cambios evaluados | `apps/api/Dockerfile`, `apps/web/Dockerfile`, `apps/web/nginx.conf`, `.dockerignore`, `apps/web/.dockerignore`, `compose.yaml` (`target: dev` en `web`), `.github/workflows/deploy-api-kubero.yml`, `.github/workflows/deploy-web-kubero.yml` |
| Entorno | Local con Docker, contra **PostgreSQL 17.12** real (`postgres:17.12`, contenedor `aquabloom-pg-real-dev`, `127.0.0.1:5433`) |
| Estado general | ✅ **Todas las verificaciones locales en PASS.** El despliegue en `kubero.inf.uct.cl` **todavía no se ejecutó**: ver la sección 6. |

> **Alcance honesto:**
> - Todo lo de este documento se ejecutó localmente, simulando el hardening por defecto de Kubero: raíz de solo lectura, `/tmp` escribible, sin root, sin capabilities y `no-new-privileges`.
> - No se publicó ninguna imagen en ghcr.io ni se llamó al API de Kubero. Los dominios `*.inf.uct.cl` que aparecen son **ejemplos** de configuración, no URLs desplegadas.
> - Las imágenes se construyeron desde el árbol de trabajo de la rama: el código de `main` (`6f784a3`) más los cambios de Kubero, todavía sin commit. `GIT_SHA` = `git rev-parse --short HEAD` = `6f784a3`.

## 1. Resumen de verificaciones

| # | Verificación | Comando (resumido) | Resultado observado | Estado |
|---|---|---|---|---|
| 1 | Esquema real en PostgreSQL 17.12 limpio | `psql -v ON_ERROR_STOP=1 < apps/api/tests/schema_pg_real.sql` | exit 0, 39 tablas, `PostgreSQL 17.12` | PASS |
| 2 | Build de la imagen API | `docker build -f apps/api/Dockerfile --build-arg GIT_SHA=6f784a3 .` | 560 MB · `User=10001:10001` · `8000/tcp` | PASS |
| 3 | La imagen API no contiene archivos locales | `find /app -name .env* -o -name .venv -o -name tests -o -name *.sql` | 0 coincidencias; 0 variables `SUPABASE*` | PASS |
| 4 | Precondiciones de esquema dentro del contenedor endurecido | `docker exec … python -m apps.api.app.core.database` | `Precondiciones de esquema: ok`, exit 0 | PASS |
| 5 | `GET /` | `curl -i :8000/` | 200, `ambiente: production` | PASS |
| 6 | `GET /health/live` | `curl -i :8000/health/live` | 200 | PASS |
| 7 | `GET /api/v1/health` | `curl -i :8000/api/v1/health` | 200, `engine: postgresql`, `revision: 6f784a3` | PASS |
| 8 | `GET /api/v1/version` | `curl -i :8000/api/v1/version` | 200, `commit: 6f784a3` | PASS |
| 9 | Ruta inexistente | `curl -i :8000/api/v1/ruta-inexistente` | 404 con `X-Correlation-ID` y `correlation_id` | PASS |
| 10 | Token falso, sin bypass | `curl -i :8000/auth/me -H "Authorization: Bearer token-falso"` | 401 `INVALID_TOKEN` | PASS |
| 11 | Caída de PostgreSQL | `docker stop aquabloom-pg-real-dev` + `curl` | 503 `degraded` | PASS |
| 12 | Recuperación sin reiniciar la API | `docker start aquabloom-pg-real-dev` + `curl` | 200 `ok`, `RestartCount=0` | PASS |
| 13 | Apagado limpio de la API | `docker stop` | `Application shutdown complete.`, `ExitCode=0` | PASS |
| 14 | Protección del build web sin `VITE_SUPABASE_*` | `docker build --target production` sin esas variables | falla a propósito (exit 1) | PASS |
| 15 | Build de la imagen web | `docker build --target production …` | 77,3 MB · `User=101` · `8080/tcp` · nginx 1.27.5 | PASS |
| 16 | Rutas SPA y health de la web | `curl -I /`, `/login`, `/lakes`, `/dashboard`, `/healthz` | 200 en las 5 | PASS |
| 17 | Caché de assets y 404 | `curl -I /assets/*.js` y `/assets/no-existe.js` | 200 `public, max-age=31536000, immutable` · 404 | PASS |
| 18 | Etapa `dev` (compose) | `docker build --target dev` | `pnpm dev --host`, `5173/tcp` | PASS |
| 19 | `compose.yaml` con `target: dev` | `docker compose config` (+ staging) | válido | PASS |
| 20 | Workflows de autodeploy | `yaml.safe_load` + `actionlint 1.7.12` (con shellcheck) | 0 problemas en 4 workflows | PASS |
| 21 | Lint | `ruff check apps/api/ scripts/verify_deployment_health_catalog.py` | `All checks passed!` | PASS |
| 22 | Suite API contra PostgreSQL 17.12 real | `REQUIRE_PG_INTEGRATION=1 pytest apps/api/tests/ -q -rs` | **500 passed** (0 failed, 0 skipped) | PASS |
| 23 | Suite Satellite | `pytest apps/satellite/tests/ -q` | **41 passed**, incluido `test_independent_deploy` (2) | PASS |
| 24 | Suite Scientific (regresión) | `pytest apps/scientific/tests/ -q` | **329 passed** | PASS |
| 25 | Contrato OpenAPI | `python scripts/export_candidate_openapi.py --check …` | `OK … rutas=62 compatible` | PASS |

## 2. Base de datos de prueba

```
$ docker exec -i aquabloom-pg-real-dev psql -q -o /dev/null -v ON_ERROR_STOP=1 -U aquabloom -d aquabloom < apps/api/tests/schema_pg_real.sql
exit=0 (0 errores)
PostgreSQL 17.12 (Debian 17.12-1.pgdg13+1) on x86_64-pc-linux-gnu, compiled by gcc (Debian 14.2.0-19) 14.2.0, 64-bit
tablas=39
```

- El contenedor se recreó vacío antes de la corrida.
- `schema_pg_real.sql` es idéntico al de `origin/main` y solo contiene DDL, sin datos.
- Después de las suites quedaron **0 filas residuales** en `users`, `organizations`, `lakes` y `auth_sessions`.

## 3. Imagen API en modo Kubero

### 3.1 Build e inspección

```
$ docker build -f apps/api/Dockerfile --build-arg GIT_SHA=6f784a3 -t aquabloom-sur-api:kubero-local .
sha256:19d895f1bd080df44fddad66892fc2212c3c11da826b1088172ac01ae61becd2

imagen=aquabloom-sur-api:kubero-local tamaño=560MB id=19d895f1bd08
User=10001:10001 ExposedPorts={"8000/tcp":{}} Cmd=["sh","-c","exec uvicorn apps.api.app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
PYTHONDONTWRITEBYTECODE=1
PORT=8000
GIT_SHA=6f784a3
APP_REVISION=6f784a3

$ ls /app/apps   ->   api  satellite  scientific
env/venv/tests encontrados: 0          # .env, .env.*, .venv, tests, *.sql
variables SUPABASE en la imagen: 0
uid=10001(appuser) gid=10001(appgroup) groups=10001(appgroup)
```

### 3.2 Ejecución con el hardening de Kubero y sin Supabase

```
$ docker run -d --name aquabloom-api-kubero-test --network host --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges -e ENVIRONMENT=production -e DATABASE_URL=postgresql://aquabloom:***@127.0.0.1:5433/aquabloom -e JWT_SECRET=<sintético-48-chars> -e ALLOW_REGISTRATION=false -e CORS_ORIGINS=https://aquabloom-sur.inf.uct.cl aquabloom-sur-api:kubero-local

ReadonlyRootfs=true Tmpfs={"/tmp":""} CapDrop=["ALL"] SecurityOpt=["no-new-privileges"] User=10001:10001
variables SUPABASE en el contenedor: 0

$ docker exec aquabloom-api-kubero-test python -m apps.api.app.core.database
Precondiciones de esquema: ok
exit=0
```

### 3.3 `curl -i` contra el contenedor

```
$ curl -i http://127.0.0.1:8000/
HTTP/1.1 200 OK
x-correlation-id: 5149a0ee-ab00-46b3-84eb-6befb083479f
{"message":"API inicializada en ambiente: production"}

$ curl -i http://127.0.0.1:8000/health/live
HTTP/1.1 200 OK
x-correlation-id: 00688602-fb74-4dc0-823f-9a7962287540
{"status":"ok","service":"AquaBloom Sur"}

$ curl -i http://127.0.0.1:8000/api/v1/health
HTTP/1.1 200 OK
x-correlation-id: b25c8187-cb41-4c7a-bd9b-585b80044b0e
{"service":"AquaBloom Sur","version":"v1","revision":"6f784a3","status":"ok","database":{"status":"ok","engine":"postgresql"}}

$ curl -i http://127.0.0.1:8000/api/v1/version
HTTP/1.1 200 OK
x-correlation-id: 385202c9-0bf3-4d11-976d-60531d3f0d00
{"service":"AquaBloom Sur","version":"v1","commit":"6f784a3"}

$ curl -i http://127.0.0.1:8000/api/v1/ruta-inexistente
HTTP/1.1 404 Not Found
x-correlation-id: 99f515e3-7f0c-4780-84b1-ae5f54443773
{"error":"Not Found","message":"Not Found","correlation_id":"99f515e3-7f0c-4780-84b1-ae5f54443773"}

$ curl -i http://127.0.0.1:8000/auth/me -H "Authorization: Bearer token-falso"
HTTP/1.1 401 Unauthorized
www-authenticate: Bearer
x-correlation-id: 06f80422-3243-424e-95bd-341fa265b933
{"error":"Unauthorized","message":"Token JWT alterado o inválido.","details":{"code":"INVALID_TOKEN"},"correlation_id":"06f80422-3243-424e-95bd-341fa265b933"}

$ docker stop aquabloom-pg-real-dev
$ curl -i http://127.0.0.1:8000/api/v1/health
HTTP/1.1 503 Service Unavailable
x-correlation-id: 29648f2d-6d9a-48e9-861e-427f02fa7ccc
{"service":"AquaBloom Sur","version":"v1","revision":"6f784a3","status":"degraded","database":{"status":"error","engine":"postgresql"}}

$ docker start aquabloom-pg-real-dev   # la API NO se reinicia
$ curl -i http://127.0.0.1:8000/api/v1/health
HTTP/1.1 200 OK
x-correlation-id: de04f3f3-8389-468c-890f-e9df9eb16478
{"service":"AquaBloom Sur","version":"v1","revision":"6f784a3","status":"ok","database":{"status":"ok","engine":"postgresql"}}

StartedAt de la API: 2026-12-01T06:15:40.261408271Z RestartCount=0
```

### 3.4 Apagado limpio

```
$ docker stop aquabloom-api-kubero-test
$ docker logs aquabloom-api-kubero-test   (sin líneas de peticiones)
Router opcional deshabilitado | module=apps.api.app.gateway.executions_bridge | exception_type=ValidationError
Router opcional deshabilitado | module=apps.scientific.app.domains.execution.controller_execution | exception_type=ValidationError
INFO:     Started server process [1]
INFO:     Waiting for application startup.
INFO:     Application startup complete.
INFO:     Uvicorn running on http://0.0.0.0:8000 (Press CTRL+C to quit)
INFO:     Shutting down
INFO:     Waiting for application shutdown.
INFO:     Application shutdown complete.
INFO:     Finished server process [1]
ExitCode=0 OOMKilled=false
$ docker rm aquabloom-api-kubero-test      ->  puerto 8000 en uso: 0
```

Los dos avisos `Router opcional deshabilitado` son **esperados**: las rutas de `apps/scientific` y `executions` necesitan configuración de Supabase y se desmontan hasta que Tanda 1 las migre (C12 de la revisión del PR #352).

## 4. Imagen Web en modo Kubero

### 4.1 Build e inspección

Al momento de esta corrida, `main` **aún contiene** `apps/web/src/lib/supabase.ts`: el frontend con auth propia no está fusionado. Ese archivo lanza un error si faltan `VITE_SUPABASE_*`. Con esas variables vacías, Vite reemplaza la condición por una constante y el bundle queda reducido a un `throw`. Por eso el Dockerfile corta el build en ese caso, y para esta prueba se usaron **valores sintéticos**, no credenciales reales: `https://sintetico.supabase.invalid` y `sintetico-no-real`.

```
$ docker build -f apps/web/Dockerfile --target production --build-arg VITE_API_URL=https://api-aquabloom-sur.inf.uct.cl/api/v1 apps/web   # sin VITE_SUPABASE_*
exit=1 -> ERROR: el frontend actual aún requiere VITE_SUPABASE_URL y VITE_SUPABASE_ANON_KEY

$ docker build -f apps/web/Dockerfile --target production --build-arg VITE_API_URL=https://api-aquabloom-sur.inf.uct.cl/api/v1 --build-arg VITE_SUPABASE_URL=https://sintetico.supabase.invalid --build-arg VITE_SUPABASE_ANON_KEY=sintetico-no-real -t aquabloom-sur-web:kubero-local apps/web
sha256:6d70cd19fe1e3238b62aaafefec1de8bf15604b6ecbea2be4180cfbcd9b93437
imagen=aquabloom-sur-web:kubero-local tamaño=77.3MB
User=101 ExposedPorts={"8080/tcp":{}}
base: "Alpine Linux v3.21" nginx 1.27.5          # nginxinc/nginx-unprivileged:1.27-alpine
bundle: 1675849 bytes
VITE_API_URL en bundle: 1 archivo(s)
.env en imagen: 0
```

### 4.2 Ejecución con hardening y `curl -I`

```
$ docker run -d --name aquabloom-web-kubero-test -p 127.0.0.1:8088:8080 --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges aquabloom-sur-web:kubero-local
ReadonlyRootfs=true CapDrop=["ALL"] User=101 Estado=running
id dentro del contenedor: uid=101(nginx) gid=101(nginx) groups=101(nginx)

$ curl -I http://127.0.0.1:8088/            -> HTTP/1.1 200 OK · Content-Type: text/html · Cache-Control: no-cache
$ curl -I http://127.0.0.1:8088/login       -> HTTP/1.1 200 OK · Content-Type: text/html · Cache-Control: no-cache
$ curl -I http://127.0.0.1:8088/lakes       -> HTTP/1.1 200 OK · Content-Type: text/html · Cache-Control: no-cache
$ curl -I http://127.0.0.1:8088/dashboard   -> HTTP/1.1 200 OK · Content-Type: text/html · Cache-Control: no-cache
$ curl -I http://127.0.0.1:8088/healthz     -> HTTP/1.1 200 OK · Content-Type: text/plain
$ curl -I http://127.0.0.1:8088/assets/index-T4n9nCzp.js
HTTP/1.1 200 OK
Content-Type: application/javascript
Cache-Control: public, max-age=31536000, immutable
$ curl -I http://127.0.0.1:8088/assets/no-existe.js   -> HTTP/1.1 404 Not Found

errores en logs de nginx: 0
contenedor eliminado; puerto 8088 en uso: 0

$ docker build -f apps/web/Dockerfile --target dev -t aquabloom-sur-web:dev-check apps/web
dev OK: Cmd=["pnpm","dev","--host"] ExposedPorts={"5173/tcp":{}}
```

### 4.3 `compose.yaml`

Se agregó `target: dev` en `services.web.build`. Así `docker compose up web` sigue usando el servidor Vite de desarrollo, y la etapa por defecto del Dockerfile queda para Kubero.

```
compose config OK | web.build = {'context': '…/apps/web', 'dockerfile': 'Dockerfile', 'target': 'dev'}
compose + staging config OK
apps/satellite/tests/test_independent_deploy.py: 2 passed
```

## 5. Workflows de autodeploy y suites de pruebas

### 5.1 Workflows

```
yaml.safe_load OK .github/workflows/deploy-api-kubero.yml | triggers=['push', 'workflow_dispatch'] | push.branches=['main'] | paths=5 | jobs=['build', 'deploy'] | if=["github.ref == 'refs/heads/main'"]
yaml.safe_load OK .github/workflows/deploy-web-kubero.yml | triggers=['push', 'workflow_dispatch'] | push.branches=['main'] | paths=2 | jobs=['build', 'deploy'] | if=["github.ref == 'refs/heads/main'"]
$ actionlint (rhysd/actionlint 1.7.12, incluye shellcheck) deploy-api-kubero.yml deploy-web-kubero.yml ci.yml satellite-ci.yml
actionlint: 0 problemas en 4 workflows
```

- **Disparo:** solo `push` a `main` (con filtro de `paths`) o `workflow_dispatch`. Cada job además exige `github.ref == 'refs/heads/main'`, así que **no corre en PR ni en ramas de trabajo**.
- **Publicación:** `ghcr.io/<owner-en-minúsculas>/aquabloom-sur-{api,web}` con etiquetas `latest` y `sha-<commit>`.
- **Redeploy:** `GET https://kubero.inf.uct.cl/api/apps/<KUBERO_PIPELINE>/production/<app>/restart` con `Authorization: Bearer ${{ secrets.KUBERO_TOKEN }}`. Un código distinto de 200 hace fallar el job.
- **Verificación posterior de la API:** opcional, con la variable `KUBERO_API_PUBLIC_URL`. Espera hasta que `/api/v1/version` devuelva el commit nuevo.
- `ci.yml` y `satellite-ci.yml` no se modificaron: son idénticos a `origin/main`.

### 5.2 Lint, pruebas y contrato

```
$ ruff check apps/api/ scripts/verify_deployment_health_catalog.py
All checks passed!

$ REQUIRE_PG_INTEGRATION=1 TEST_DATABASE_URL=… DATABASE_URL=… JWT_SECRET=… ENVIRONMENT=development PYTHONPATH=. pytest apps/api/tests/ -q -rs
500 passed in 18.90s

$ … pytest apps/api/tests/test_pg_core_base.py -q
54 passed in 6.87s

$ JWT_SECRET=… PYTHONPATH=. pytest apps/satellite/tests/ -q
41 passed in 0.90s
  test_satellite_has_no_cross_service_imports PASSED
  test_compose_declares_isolated_build_and_deployment_for_satellite PASSED

$ JWT_SECRET=… PYTHONPATH=. pytest apps/scientific/tests/ -q
329 passed in 16.08s

$ JWT_SECRET=… PYTHONPATH=. python scripts/export_candidate_openapi.py --check contracts/openapi/gateway-candidate.json
OK: Contrato candidato 'contracts/openapi/gateway-candidate.json' (commit=a3fb510, rutas=62) compatible con la API actual.
```

Las suites de satellite y scientific se ejecutan por separado: comparten el nombre de paquete `tests` y fallan al recolectarlas juntas, algo que ya ocurría en `main`.

## 6. Verificación en vivo en kubero.inf.uct.cl (post-merge a main)

**Pendiente.** Completar después de fusionar este PR a `main` y pegar la evidencia real debajo de cada punto. Los nombres son sugerencias: usar los que se creen de verdad y **no** tocar los pipelines existentes `facu` ni `web`.

### GitHub (`AquaBloomSur2do/aquabloom-sur`)
- [ ] La organización permite paquetes públicos y Actions puede escribir paquetes.
- [ ] Secret `KUBERO_TOKEN`: token personal de Kubero (Perfil → Tokens de API), cuyo dueño pertenece al equipo del pipeline.
- [ ] Variables: `KUBERO_PIPELINE`, `KUBERO_API_APP`, `KUBERO_WEB_APP`, `VITE_API_URL` (con `/api/v1`) y, opcionalmente, `KUBERO_API_PUBLIC_URL`.
- [ ] Mientras `main` tenga `apps/web/src/lib/supabase.ts`: Variables `VITE_SUPABASE_URL` y `VITE_SUPABASE_ANON_KEY` (valores públicos del proyecto).
- [ ] Ejecución manual de **Deploy API to Kubero** y **Deploy Web to Kubero** en `main`: build en verde.
- [ ] Paquetes `aquabloom-sur-api` y `aquabloom-sur-web` en ghcr.io marcados como **Public**.

### Kubero
- [ ] Pipeline propio creado (Dominio `inf.uct.cl`, fase Production, equipo del grupo).
- [ ] App `api`:
  - puerto `8000`, imagen `ghcr.io/aquabloomsur2do/aquabloom-sur-api:latest`, SSL;
  - health check `/health/live` (90 / 3 / 10).
- [ ] Variables de la app `api`: `ENVIRONMENT=production`, `DATABASE_URL`, `JWT_SECRET` (nuevo, de 32 caracteres o más), `ALLOW_REGISTRATION=false` y `CORS_ORIGINS`. Ninguna variable `SUPABASE_*`.
- [ ] Addon PostgreSQL 17 en `api` (host `api-postgres`, `sslmode=disable`) y esquema creado según la decisión del equipo.
- [ ] App `web`: puerto `8080`, imagen `ghcr.io/aquabloomsur2do/aquabloom-sur-web:latest`, SSL, health check `/healthz`.
- [ ] El paso "Reiniciar la app en Kubero" de ambos workflows muestra `API: 200` y `Web: 200`.

### Evidencia a pegar
- [ ] `python -m apps.api.app.core.database` desde **Acciones → Abrir consola** del pod `api` → `Precondiciones de esquema: ok`
- [ ] `curl -i https://<dominio-api>/health/live` → 200
- [ ] `curl -i https://<dominio-api>/api/v1/health` → 200 con `"engine":"postgresql"` y `revision` = commit de `main`
- [ ] `curl -i https://<dominio-api>/api/v1/version` → `commit` = commit de `main`
- [ ] `curl -I https://<dominio-web>/` y `https://<dominio-web>/login` → 200
- [ ] Registros de Kubero (pestaña Run) de `api` con `Application startup complete.`
