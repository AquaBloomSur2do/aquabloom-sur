# Imagen de producción del Core/Gateway (FastAPI) para Kubero UCT.
# Contexto de build: raíz del repositorio (`docker build -f apps/api/Dockerfile .`).
#
# - Sin secretos en la imagen: DATABASE_URL, JWT_SECRET, etc. llegan como
#   variables de entorno de la app en Kubero.
# - Compatible con los valores por defecto de seguridad de Kubero: usuario
#   NO root con UID numérico (runAsNonRoot) y sistema de archivos raíz de solo
#   lectura (no escribe bytecode; /tmp es el único directorio escribible).
FROM python:3.12-slim

# Dependencia nativa de rasterio en tiempo de ejecución.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libexpat1 \
    && rm -rf /var/lib/apt/lists/*

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONPATH=/app \
    PORT=8000

WORKDIR /app

# Dependencias primero para aprovechar la caché de capas.
COPY apps/api/requirements.txt ./apps/api/requirements.txt
RUN pip install -r apps/api/requirements.txt

# Código: el Core importa módulos de satellite y scientific del monorepo.
COPY apps/api/app ./apps/api/app
COPY apps/satellite/app ./apps/satellite/app
COPY apps/scientific/app ./apps/scientific/app

# Revisión desplegada (la informan /api/v1/health y /api/v1/version).
ARG GIT_SHA=unknown
ENV GIT_SHA=${GIT_SHA} \
    APP_REVISION=${GIT_SHA}

# Usuario sin privilegios con UID/GID numéricos (requisito de runAsNonRoot).
RUN groupadd --system --gid 10001 appgroup \
    && useradd --system --uid 10001 --gid appgroup --no-create-home appuser
USER 10001:10001

EXPOSE 8000

# `exec` deja a uvicorn como PID 1 para recibir SIGTERM y apagar limpio.
# El ingress de Kubero termina el TLS y reenvía por HTTP con `X-Forwarded-Proto: https`:
# `--proxy-headers` + `--forwarded-allow-ips` hacen que uvicorn lo respete, así las
# redirecciones (p. ej. la barra final) salen con `https://`. Al pod solo se llega por el
# ingress del clúster; `FORWARDED_ALLOW_IPS` permite restringirlo más adelante.
CMD ["sh", "-c", "exec uvicorn apps.api.app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips \"${FORWARDED_ALLOW_IPS:-*}\""]
