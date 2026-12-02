# Frontend AquaBloom Sur (Vite + React). Contexto de build: apps/web.
#
# Etapas:
#   dev         servidor de desarrollo de Vite (puerto 5173), usado por compose.yaml
#               con `target: dev`.
#   build       compila la SPA con las variables VITE_* recibidas como build-args.
#   production  (por defecto) Nginx sin root en el puerto 8080 para Kubero UCT.
#
# Las variables VITE_* se incrustan en el bundle durante el build y son PÚBLICAS:
# nunca pasar secretos por aquí.

FROM node:20-alpine AS deps
WORKDIR /app
RUN corepack enable && corepack prepare pnpm@9 --activate
COPY package.json pnpm-lock.yaml ./
RUN pnpm install --frozen-lockfile

FROM deps AS dev
COPY . .
EXPOSE 5173
CMD ["pnpm", "dev", "--host"]

FROM deps AS build
# URL pública de la API, incluyendo /api/v1 (p. ej. https://api-dominio.inf.uct.cl/api/v1).
# Es la única variable del build: la web usa la auth propia de la API (/auth/*).
ARG VITE_API_URL
ENV VITE_API_URL=${VITE_API_URL}
COPY . .
RUN test -n "$VITE_API_URL" || (echo "ERROR: falta el build-arg VITE_API_URL" >&2; exit 1)
RUN pnpm run build
# Commit del build, servido en /version.txt para que el workflow confirme el despliegue.
# Se declara después del build para no invalidar su caché.
ARG GIT_SHA=unknown
RUN printf '%s\n' "$GIT_SHA" > dist/version.txt

FROM nginxinc/nginx-unprivileged:1.27-alpine AS production
ENV NGINX_ENTRYPOINT_QUIET_LOGS=1
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
