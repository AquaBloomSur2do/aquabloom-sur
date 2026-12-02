# Evidencia de verificación: imágenes y autodeploy para Kubero UCT

| Campo | Valor |
|---|---|
| Fecha | 2026-12-01 |
| Rama | `chore/kubero-autodeploy` |
| Base | `origin/main` = `6f784a3` (*Merge pull request #352 from AquaBloomSur2do/feat/api-pg-core-base*), integrada por fast-forward con `git merge origin/main --no-edit` |
| Cambios evaluados | `apps/api/Dockerfile`, `apps/web/Dockerfile`, `apps/web/nginx.conf`, `.dockerignore`, `apps/web/.dockerignore`, `compose.yaml` (`target: dev` en `web`), `.github/workflows/deploy-api-kubero.yml`, `.github/workflows/deploy-web-kubero.yml` |
| Entorno | Local con Docker, contra **PostgreSQL 17.12** real (`postgres:17.12`, contenedor `aquabloom-pg-real-dev`, `127.0.0.1:5433`) |
| Estado general | ✅ **Todas las verificaciones locales en PASS**, primero sobre `6f784a3` (secciones 1 a 5) y de nuevo sobre `main` = `b3a17bd` con #363 y #351 (sección 7). En `kubero.inf.uct.cl` la app `api` ya corre la imagen de esta rama (`6f784a3`); la configuración y la evidencia en vivo están en la sección 6. |

> **Alcance honesto: qué se probó en local y qué ya está en vivo.**
> - **Local** (secciones 1 a 5 sobre `6f784a3`, sección 7 sobre `b3a17bd` y sección 8 sobre `4e2dc4a`): imágenes construidas desde el árbol de la rama y ejecutadas simulando el hardening de Kubero (raíz de solo lectura, `/tmp` escribible, sin root, sin capabilities y `no-new-privileges`) contra PostgreSQL 17.12 desechable.
> - **En vivo en `kubero.inf.uct.cl`** (sección 6): la app `api` del pipeline `aquabloom-sur` ya corre en `https://api-aquabloom-sur.inf.uct.cl` con una imagen anterior (`6f784a3`). La app `web` (`https://aquabloom-sur.inf.uct.cl`) está creada, pero **todavía no está arriba**: `/healthz` responde 503 hasta que el workflow publique `aquabloom-sur-web` en ghcr.io y el paquete sea público.
> - Los workflows de este PR **aún no se han ejecutado**: corren solo en `main`, así que el primer autodeploy ocurre al fusionar.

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
| 14 | Protección del build web sin `VITE_SUPABASE_*` | `docker build --target production` sin esas variables | falla a propósito (exit 1). **Reemplazada en la sección 7**: con #351 en `main` el build web solo exige `VITE_API_URL`. | PASS |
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

> **Actualización (sección 7):** #351 ya está en `main` y eliminó `apps/web/src/lib/supabase.ts`. El Dockerfile y el workflow web ya no reciben `VITE_SUPABASE_*`; lo que sigue documenta la corrida anterior sobre `6f784a3`.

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
- **Verificación posterior de la API:** con la variable `KUBERO_API_PUBLIC_URL` (obligatoria desde la sección 7). Espera hasta que `/api/v1/version` devuelva el commit nuevo y exige `/api/v1/health` = 200 con `status` y `database.status` en `ok`.
- **Configuración faltante:** si falta `KUBERO_TOKEN`, `KUBERO_PIPELINE` o la variable de la app, el job **falla** con un `::error::` que nombra exactamente lo que falta (antes solo avisaba).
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

## 6. Configuración y verificación en vivo en kubero.inf.uct.cl

### 6.1 Evidencia ya obtenida en Kubero (imagen de esta rama, antes del merge)

Pipeline `aquabloom-sur`, app `api`, dominio `https://api-aquabloom-sur.inf.uct.cl`. Sin contraseñas ni tokens.

```
# Consola del pod `api` (Acciones → Abrir consola), reportado por el equipo:
$ python -m apps.api.app.core.database
Precondiciones de esquema: ok

# curl HTTPS desde fuera del clúster, 2026-12-01:
$ curl -s https://api-aquabloom-sur.inf.uct.cl/                 -> 200 {"message":"API inicializada en ambiente: production"}
$ curl -s https://api-aquabloom-sur.inf.uct.cl/health/live      -> 200 {"status":"ok","service":"AquaBloom Sur"}
$ curl -s https://api-aquabloom-sur.inf.uct.cl/api/v1/health    -> 200 {"service":"AquaBloom Sur","version":"v1","revision":"6f784a3","status":"ok","database":{"status":"ok","engine":"postgresql"}}
$ curl -s https://api-aquabloom-sur.inf.uct.cl/api/v1/version   -> 200 {"service":"AquaBloom Sur","version":"v1","commit":"6f784a3"}
$ curl -s https://api-aquabloom-sur.inf.uct.cl/auth/me          -> 401 {"error":"HTTP Error","message":"Not authenticated",…}
$ curl -s https://api-aquabloom-sur.inf.uct.cl/api/v1/stations  -> 404 {"error":"Not Found","message":"Not Found",…}
```

- La imagen corre en `production`, sin Supabase y conectada a PostgreSQL (`api-postgres`).
- Esa imagen es `6f784a3`, **anterior** a #362, #363 y #351. Por eso `GET /api/v1/lakes` responde 500 y `/api/v1/scenes` y `/api/v1/observations` responden 503: el catálogo y las observaciones sobre PostgreSQL llegan con el redespliegue desde `main`.
- El esquema de `api-postgres` **no necesita cambios**: `git diff 6f784a3..origin/main -- apps/api/tests/schema_pg_real.sql` está vacío, y la sección 7 confirma `Precondiciones de esquema: ok` con el código de `main`.

### 6.2 Variables de la app `api` en Kubero

| Variable | Valor | Notas |
|---|---|---|
| `ENVIRONMENT` | `production` | Activa el arranque estricto: sin `DATABASE_URL` válida la API no arranca. |
| `DATABASE_URL` | `postgresql://<usuario>:<clave>@api-postgres:5432/<base>?sslmode=disable` | **Sin espacios al inicio ni al final** al pegarla en Kubero; un espacio inicial rompe la conexión. |
| `JWT_SECRET` | aleatorio, 32 caracteres o más | Propio de producción. Cambiarlo invalida todas las sesiones. |
| `MFA_ENCRYPTION_KEY` | base64url de 32 bytes | **Nueva desde #361.** Opcional: sin ella, `/auth/mfa/*` y el login de cuentas con MFA responden 503. Con un valor **mal formado la API no arranca**. Generar con `python -c "import base64, secrets; print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())"`. No cambiarla después de enrolar cuentas. |
| `ALLOW_REGISTRATION` | `false` | Registro público cerrado. |
| `CORS_ORIGINS` | `https://<dominio-web>` | Separados por coma si hay más de uno. |

- **No definir** `APP_REVISION` ni `GIT_SHA` en Kubero: la imagen ya los trae con el commit del build, y un valor fijo en Kubero haría que `/api/v1/version` mostrara siempre el mismo commit (el workflow fallaría al verificar).
- **No definir** ninguna variable `SUPABASE_*`.

### 6.3 GitHub Actions (`AquaBloomSur2do/aquabloom-sur`)

| Tipo | Nombre | Valor |
|---|---|---|
| Secret | `KUBERO_TOKEN` | Token personal de Kubero (Perfil → Tokens de API) de un integrante del equipo `integra_II_IV_grupo8`. **Dueño actual: Jaime** (token propio del grupo, distinto del `aquabloom-github-actions` que usa 4to año). |
| Variable | `KUBERO_PIPELINE` | `aquabloom-sur` |
| Variable | `KUBERO_API_APP` | `api` |
| Variable | `KUBERO_WEB_APP` | nombre de la app web en Kubero |
| Variable | `KUBERO_API_PUBLIC_URL` | `https://api-aquabloom-sur.inf.uct.cl` (obligatoria: verifica commit y salud) |
| Variable | `VITE_API_URL` | `https://api-aquabloom-sur.inf.uct.cl/api/v1` |
| Variable | `KUBERO_WEB_PUBLIC_URL` | `https://<dominio-web>` (opcional: verifica `/healthz`) |

- Borrar las variables `VITE_SUPABASE_URL` y `VITE_SUPABASE_ANON_KEY` si existen: ya no se usan.
- **Rotar `KUBERO_TOKEN`** (vence, el dueño lo revoca o deja el equipo): otro integrante del equipo crea un token en Kubero → *Settings → Secrets and variables → Actions → KUBERO_TOKEN → Update* → *Run workflow* de **Deploy API to Kubero** para confirmar `API: 200` → recién entonces borrar el token anterior en Kubero. Actualizar el dueño en esta tabla.
- **Cambiar `VITE_API_URL` no redespliega la web**: las variables no entran en el filtro de `paths`. Después de cambiarla, ejecutar **Deploy Web to Kubero** con *Run workflow* (`workflow_dispatch`) en `main`.
- **ghcr.io:** los jobs piden `packages: write`. Después del primer push, en cada paquete (`aquabloom-sur-api`, `aquabloom-sur-web`) → *Package settings* → *Manage Actions access* → agregar el repositorio con rol **Write**, y marcarlo **Public** (o configurar credenciales de pull en Kubero).

### 6.4 Checklist post-merge
- [ ] Apps de Kubero apuntando a la **imagen** `ghcr.io/aquabloomsur2do/aquabloom-sur-{api,web}:latest` con *pull* en cada reinicio (no a un build desde la rama).
- [ ] Ejecución de **Deploy API to Kubero** y **Deploy Web to Kubero** en `main`, ambas en verde (`API: 200`, `Web: 200`).
- [ ] `curl -s https://api-aquabloom-sur.inf.uct.cl/api/v1/version` → `commit` = commit de `main`.
- [ ] `curl -s https://api-aquabloom-sur.inf.uct.cl/api/v1/lakes` → 200.
- [ ] `python -m apps.api.app.core.database` en la consola del pod → `Precondiciones de esquema: ok`.
- [ ] `curl -I https://<dominio-web>/` y `/login` → 200, y `curl -s https://<dominio-web>/version.txt` = commit de `main`.
- [ ] `curl -si https://api-aquabloom-sur.inf.uct.cl/api/v1/lakes/ | grep -i location` → `https://…` (no `http://`).

### 6.5 Datos de demo (sintéticos)
- `scripts/seed_demo_sintetico.py`: semilla idempotente (organización, usuario `investigador` sin MFA, 3 lagos con organización, estaciones, muestras, escenas y estimaciones). No contiene contraseñas: la genera y la imprime una vez, o la toma de `SEED_PASSWORD`. Se pega en la consola del pod `api` con `python - <<'PY' … PY`.
- `scripts/verify_demo_apk.sh`: recorre el flujo de la APK con `curl` (login → lagos → `geom` → estaciones → estimaciones → observaciones). Pide la contraseña con `read -s`. Cada corrida crea 1 observación sintética (`POST /api/v1/observations` real); con `SKIP_WRITE=1` solo hace lecturas, lo recomendado para verificar producción después de un deploy.

## 7. Re-verificación tras integrar `main` (`b3a17bd`: #362, #363 y #351)

Merge de `origin/main` en la rama sin conflictos. Cambios de esta corrida:
- `apps/web/Dockerfile` y `deploy-web-kubero.yml`: sin `VITE_SUPABASE_*`; `VITE_API_URL` es la única variable del build.
- Ambos workflows fallan con `::error::` si falta un secret o una variable; el de la API exige `KUBERO_API_PUBLIC_URL` y valida `/api/v1/health`; el de la web verifica `/healthz` si existe `KUBERO_WEB_PUBLIC_URL`.

```
$ docker build -f apps/api/Dockerfile --build-arg GIT_SHA=b3a17bd -t aquabloom-sur-api:kubero-local .
User=10001:10001 Ports={"8000/tcp":{}}

$ docker build -f apps/web/Dockerfile --target production --build-arg VITE_API_URL=https://api-aquabloom-sur.inf.uct.cl/api/v1 -t aquabloom-sur-web:kubero-local apps/web
User=101 Ports={"8080/tcp":{}} · VITE_API_URL en bundle: 1 archivo · "supabase" en bundle: 0
$ docker build -f apps/web/Dockerfile --target production apps/web      # sin VITE_API_URL
exit=1 (falla a propósito)

# API: ENVIRONMENT=production, --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges,
# PostgreSQL 17.12 desechable con schema_pg_real.sql y MFA_ENCRYPTION_KEY definida.
id: uid=10001(appuser) gid=10001(appgroup)
python -m apps.api.app.core.database -> Precondiciones de esquema: ok
/health/live 200 · /api/v1/health 200 (revision b3a17bd, database ok) · /api/v1/version 200 (commit b3a17bd)
/api/v1/lakes 200 · /auth/me 401 · /api/v1/observations 401 · /api/v1/stations 404
logs: "Application startup complete." (y los 2 avisos esperados de "Router opcional deshabilitado")

# Web con el mismo hardening: / 200 · /login 200 · /lakes 200 · /healthz 200 · errores en nginx: 0

# Flujo de la APK contra la imagen local con datos SINTÉTICOS:
login 200 → GET /lakes (sin geom) → GET /lakes/{id} (Polygon cerrado [lon, lat]) → /stations (Point [lon, lat])
→ /estimates (2 items) → POST /observations 201 → GET /observations (1)

$ actionlint 1.7.12 (con shellcheck) sobre los 4 workflows -> 0 problemas
$ ruff check apps/api/ scripts/verify_deployment_health_catalog.py -> All checks passed!
$ REQUIRE_PG_INTEGRATION=1 pytest apps/api/tests/ -q   (PostgreSQL 17.12) -> 774 passed
$ pytest apps/satellite/tests/ -q -> 35 passed
$ python scripts/export_candidate_openapi.py --check contracts/openapi/gateway-candidate.json -> OK (rutas=71)
```

## 8. Correcciones de la revisión (head `4e2dc4a` + cambios)

### 8.1 Redirecciones con `https://` detrás del ingress
El ingress de Kubero termina el TLS y reenvía al pod por HTTP con `X-Forwarded-Proto: https`; uvicorn lo ignoraba (solo confía en `127.0.0.1`), así que las redirecciones bajaban a `http://`. El `CMD` de `apps/api/Dockerfile` agrega `--proxy-headers --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-*}"`.

```
# Producción hoy (imagen 6f784a3):
$ curl -si https://api-aquabloom-sur.inf.uct.cl/api/v1/lakes/ | grep -iE "^HTTP|^location"
HTTP/1.1 307 Temporary Redirect
location: http://api-aquabloom-sur.inf.uct.cl/api/v1/lakes

# Local, simulando el ingress desde otra IP de la red de Docker
# (curl -H "Host: api-aquabloom-sur.inf.uct.cl" -H "X-Forwarded-Proto: https" -H "X-Forwarded-For: 203.0.113.9" http://api:8000/api/v1/lakes/):
imagen anterior  -> 307 · location: http://api-aquabloom-sur.inf.uct.cl/api/v1/lakes
imagen corregida -> 307 · location: https://api-aquabloom-sur.inf.uct.cl/api/v1/lakes
/api/v1/lakes (sin barra) -> 200 en ambas · id -u = 10001
```

### 8.2 La web confirma la versión desplegada
El build escribe `dist/version.txt` con `GIT_SHA`, y nginx lo sirve con `Cache-Control: no-store`. El workflow web espera a que `/version.txt` muestre el commit nuevo, igual que la API con `/api/v1/version`, y además exige `/healthz` = 200.

```
$ curl -si http://127.0.0.1:8097/version.txt   ->  200 · Cache-Control: no-store · 4e2dc4a
Script "Verificar la web en producción" (extraído del YAML): EXPECTED=4e2dc4a -> exit 0 · EXPECTED=zzzzzzz -> ::error:: exit 1
$ actionlint 1.7.12 (con shellcheck) sobre los 4 workflows -> 0 problemas
```

### 8.3 Scripts de demo versionados
`scripts/seed_demo_sintetico.py` (ruff check y format OK) y `scripts/verify_demo_apk.sh` (`bash -n` OK), probados contra la imagen corregida: la semilla corre dos veces sin duplicar y el flujo termina en `OK: flujo completo de la APK verificado.` (`POST /observations` 201).
