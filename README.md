# AquaBloom Sur

Plataforma científica colaborativa para apoyar el estudio de lagos del sur de Chile. AquaBloom Sur reúne una interfaz web, una API y un catálogo de lagos y estaciones para organizar información y flujos de trabajo relacionados con la estimación de clorofila-a mediante teledetección (Sentinel-2) y modelos de aprendizaje automático.

Este repositorio es un monorepo: el frontend (`apps/web`) y la API (`apps/api`) se desarrollan desde sus propias carpetas y comparten el contrato OpenAPI de `contracts/openapi/gateway-candidate.json`.

Para comandos de operación, variables de entorno, consulta de fallos y
recuperación básica, consulta la [guía de operación mínima](docs/operacion-minima.md).
Las reglas para trabajar sobre la base de datos están en
[`CONTEXTO_MIGRACION_POSTGRES.md`](CONTEXTO_MIGRACION_POSTGRES.md), y el recorrido de un dato
de punta a punta, en [`ANALISIS_FINAL.md`](ANALISIS_FINAL.md).

## Stack Tecnológico

| Área | Tecnologías |
| --- | --- |
| Frontend | React 19, TypeScript 6, Vite 8, React Router, pnpm |
| Autenticación | Propia de la API: JWT HS256, sesiones revocables en PostgreSQL y MFA TOTP opcional |
| Backend | Python 3.12, FastAPI, Pydantic v2, Pydantic Settings, Uvicorn, psycopg 3 |
| Datos | PostgreSQL 17.12 propio; esquema de referencia en `apps/api/tests/schema_pg_real.sql` |
| Satélite | Copernicus Data Space (Sentinel-2) desde `apps/api/app/domains/acquisition` |
| Pruebas y calidad | pytest, Ruff, Vitest, ESLint, TypeScript |
| Despliegue | Docker y Kubero (`api`, `web` y `satellite-estimation-worker`) |

## Requisitos Previos

- Git para clonar el repositorio y trabajar con ramas.
- Node.js 20 o superior y pnpm (`npm install --global pnpm` o Corepack).
- Python 3.12 y `pip`. La imagen de la API usa `python:3.12-slim`.
- Un PostgreSQL 17 con el esquema de `apps/api/tests/schema_pg_real.sql` (por ejemplo, el contenedor local descrito en `CONTEXTO_MIGRACION_POSTGRES.md`).
- Docker, solo si se va a trabajar con contenedores.

## Instalación y Ejecución Local

Los comandos se ejecutan desde la **raíz del repositorio**: los módulos de la API se importan como `apps.api.app...`.

### Backend

1. Crea un entorno virtual e instala dependencias. `pytest` y `ruff` son de desarrollo y no están en `requirements.txt`:

	```bash
	python3.12 -m venv .venv
	source .venv/bin/activate          # Windows: .\.venv\Scripts\Activate.ps1
	python -m pip install -r apps/api/requirements.txt pytest ruff
	```

2. Crea el archivo de entorno a partir de la plantilla y complétalo (nunca lo subas al repositorio):

	```bash
	cp apps/api/.env.example apps/api/.env
	```

	| Variable | Uso |
	| --- | --- |
	| `ENVIRONMENT` | `development`, `staging` o `production`. En staging y producción la configuración se valida al arrancar. |
	| `CORS_ORIGINS` | Orígenes web permitidos, separados por comas. Para Vite local: `http://localhost:5173`. |
	| `DATABASE_URL` | Conexión a PostgreSQL. Obligatoria. |
	| `JWT_SECRET` | Secreto del JWT propio, de al menos 32 caracteres. Obligatorio. |
	| `MFA_ENCRYPTION_KEY` | Clave AES-256-GCM de los secretos TOTP. Sin ella, `/auth/mfa/*` responde 503. |
	| `STORAGE_ROOT` | Carpeta de archivos subidos. Obligatoria en producción. |
	| `INTERNAL_SERVICE_TOKEN` | Token de la API interna (`X-Internal-Token`). |
	| `SATELLITE_PREVIEW_ENABLED`, `SATELLITE_ACQUISITION_ENABLED`, `COPERNICUS_CLIENT_ID`, `COPERNICUS_CLIENT_SECRET` | Vista previa y adquisición Sentinel-2. Las credenciales viven solo en el entorno (Kubero). |

3. Inicia la API:

	```bash
	PYTHONPATH=. uvicorn apps.api.app.main:app --reload --host 127.0.0.1 --port 8000
	```

	El estado está en `http://localhost:8000/api/v1/health` y la documentación OpenAPI en `http://localhost:8000/docs`.

4. Valida estilo y pruebas (las pruebas de integración necesitan un PostgreSQL desechable; ver `CONTEXTO_MIGRACION_POSTGRES.md`):

	```bash
	ruff check apps/api scripts
	PYTHONPATH=. pytest apps/api/tests/ -q -p no:cacheprovider
	```

### Frontend

1. Instala dependencias y crea el archivo de entorno:

	```bash
	cd apps/web
	pnpm install --frozen-lockfile
	cp .env.example .env
	```

	| Variable | Uso |
	| --- | --- |
	| `VITE_API_URL` | URL base de la API. Local: `http://localhost:8000/api/v1` (es también el valor por defecto). |

	Las variables `VITE_` se incorporan al bundle del navegador: nunca guardes secretos en ellas.

2. Inicia Vite con `pnpm dev` y abre `http://localhost:5173`, con la API corriendo en otra terminal.

3. Comprobaciones:

	```bash
	pnpm lint
	pnpm test
	pnpm build
	```

### Lista de Verificación de Ejecución

- [ ] Node.js, pnpm, Python 3.12 y Git están instalados.
- [ ] Las dependencias de `apps/api/requirements.txt`, pytest y Ruff están instaladas en el entorno virtual activo.
- [ ] `apps/api/.env` tiene `DATABASE_URL`, `JWT_SECRET` y `CORS_ORIGINS=http://localhost:5173`.
- [ ] `ruff check apps/api` y las pruebas terminan correctamente desde la raíz.
- [ ] `/api/v1/health` responde en `http://localhost:8000`.
- [ ] `pnpm lint`, `pnpm test` y `pnpm build` terminan correctamente desde `apps/web`.
- [ ] No se añadieron archivos `.env`, claves ni tokens al control de versiones.

## Scripts y Comandos Disponibles

### Frontend (`apps/web`)

| Comando | Descripción |
| --- | --- |
| `pnpm dev` | Servidor de desarrollo de Vite con recarga en caliente. |
| `pnpm lint` | ESLint sobre la aplicación web. |
| `pnpm test` | Pruebas con Vitest (jsdom). |
| `pnpm build` | Comprueba TypeScript y genera la versión de producción en `dist/`. |
| `pnpm preview` | Sirve localmente el último build. |
| `pnpm format` | Formatea `src/` con Prettier. |

### Backend (desde la raíz)

| Comando | Descripción |
| --- | --- |
| `PYTHONPATH=. uvicorn apps.api.app.main:app --reload --port 8000` | Inicia FastAPI en modo de desarrollo. |
| `PYTHONPATH=. pytest apps/api/tests/` | Ejecuta las pruebas de la API. |
| `ruff check apps/api scripts` | Análisis estático con Ruff. |
| `python -m apps.api.app.core.database` | Verifica que el esquema de `DATABASE_URL` tenga lo que la API necesita (solo lectura). |
| `python scripts/export_candidate_openapi.py --check contracts/openapi/gateway-candidate.json` | Comprueba que el contrato OpenAPI publicado coincida con la API. |

## Estructura del Proyecto y Arquitectura Limpia

La API es un único servicio FastAPI organizado por dominios. Cada dominio separa sus responsabilidades en cinco capas:

1. **`controller_*.py` (Presentación):** endpoints de FastAPI (`@router`), dependencias HTTP (usuario, permisos) y códigos de estado. **Prohibido:** lógica de negocio o SQL.
2. **`schemas_*.py` (Contratos/DTO):** modelos Pydantic v2 de entrada y salida; generan el OpenAPI.
3. **`service_*.py` (Aplicación):** orquesta el caso de uso, abre la conexión o transacción y traduce errores de dominio a HTTP.
4. **`domain_*.py` (Dominio):** reglas puras del negocio (validaciones, transiciones de estado, cálculos). **Prohibido:** FastAPI o acceso a datos.
5. **`model_*.py` (Datos):** el único lugar con SQL (psycopg 3 sobre `get_db_connection`).

```text
aquabloom-sur/
├── apps/
│   ├── api/                       # API FastAPI (única)
│   │   ├── app/
│   │   │   ├── core/              # Configuración, BD, auth JWT/MFA, errores, permisos
│   │   │   ├── gateway/           # Salud de la API y de PostgreSQL
│   │   │   └── domains/           # acquisition, catalog, dashboard, dataset, estimates,
│   │   │                          # executions, identity, ingestion, internal, library,
│   │   │                          # observations, pilot_reports, samples
│   │   └── tests/                 # pytest (integración contra PostgreSQL real)
│   ├── ops/                       # Herramienta del simulacro de recuperación (S3-92)
│   └── web/                       # Frontend React / Vite / TypeScript
│       └── src/                   # pages, components, services (apiClient), types
├── contracts/openapi/             # Contratos OpenAPI publicados
├── scripts/                       # Exportación del contrato, CI candidato, verificaciones
└── compose.yaml                   # API + web para desarrollo con Docker
```

## Docker

`compose.yaml` levanta la API (puerto 5000) y la web de desarrollo (puerto 3000). La API toma su configuración de `apps/api/.env`, incluida `DATABASE_URL`; el compose no incluye PostgreSQL.

```bash
docker compose up --build
```

## Documentación

- [Operación mínima](docs/operacion-minima.md)
- [Versionado de datasets](docs/dataset-versioning.md)
- [Retención de resultados piloto](docs/politica-retencion-resultados-piloto.md)
- [Manifiesto de evidencia del piloto (S3-44)](docs/manifiesto-evidencia-piloto.md)

Los documentos de `docs/` sobre el worker científico con Redis, los microservicios `satellite`/`scientific` y Supabase son **históricos**: describen la arquitectura anterior a la migración a PostgreSQL propio.

## Guía de Contribución

1. Actualiza `main` y crea una rama por tarea con el identificador del ticket: `feat/AQU-XXX-nombre-tarea` (o `fix/`, `docs/`, `chore/`).

2. Mantén los cambios enfocados. No incluyas archivos `.env`, credenciales ni artefactos generados (`node_modules/`, `.venv/`, `dist/`, `__pycache__/`).

3. Usa commits semánticos `tipo(área): resumen`:

	```text
	feat(api): agrega filtro por organización
	fix(web): corrige redirección al iniciar sesión
	docs: documenta el arranque local
	test(api): cubre validación de permisos
	```

4. Antes del Pull Request, ejecuta las comprobaciones de lo que tocaste: `ruff check` y pytest en la API; `pnpm lint`, `pnpm test` y `pnpm build` en la web. Si cambia una ruta o un schema, regenera el contrato OpenAPI.

5. Abre el Pull Request hacia `main` con el objetivo, el ticket, las pruebas ejecutadas y cualquier variable de entorno nueva.

### Reglas arquitectónicas (revisión de código)

Los revisores deben pedir cambios en cualquier Pull Request que viole estas reglas, aunque la aplicación funcione:

- **SQL solo en `model_`:** ningún `controller_` ni `service_` ejecuta SQL.
- **Sin HTTP en dominio y modelos:** `domain_` y `model_` no importan `HTTPException` ni leen tokens o headers. Lanzan errores estándar (`ValueError`, `LookupError` o excepciones propias) que el `service_` traduce a HTTP.
- **Esquema real:** el código se adapta a `schema_pg_real.sql`; no se crean migraciones para acomodar el código.
- **Contratos estrictos:** Pydantic v2 (`model_config`), sin sintaxis v1 (`class Config:`).
