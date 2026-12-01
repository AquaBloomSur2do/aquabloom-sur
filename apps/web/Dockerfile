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
ARG VITE_API_URL
# Legado: el frontend actual de `main` todavía inicializa Supabase Auth. Se dejan
# de usar cuando se fusione el frontend con auth propia.
ARG VITE_SUPABASE_URL=""
ARG VITE_SUPABASE_ANON_KEY=""
ENV VITE_API_URL=${VITE_API_URL} \
    VITE_SUPABASE_URL=${VITE_SUPABASE_URL} \
    VITE_SUPABASE_ANON_KEY=${VITE_SUPABASE_ANON_KEY}
COPY . .
RUN test -n "$VITE_API_URL" || (echo "ERROR: falta el build-arg VITE_API_URL" >&2; exit 1)
# Mientras exista el cliente Supabase legado, sin sus variables el bundle queda
# reducido a un `throw` (Vite reemplaza la condición por una constante): fallar aquí.
RUN if [ -f src/lib/supabase.ts ] && { [ -z "$VITE_SUPABASE_URL" ] || [ -z "$VITE_SUPABASE_ANON_KEY" ]; }; then \
      echo "ERROR: el frontend actual aún requiere VITE_SUPABASE_URL y VITE_SUPABASE_ANON_KEY" >&2; exit 1; \
    fi
RUN pnpm run build

FROM nginxinc/nginx-unprivileged:1.27-alpine AS production
ENV NGINX_ENTRYPOINT_QUIET_LOGS=1
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080
