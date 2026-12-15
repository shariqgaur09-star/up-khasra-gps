# syntax=docker/dockerfile:1.7
# Build context: repository root (needs frontend/ and deploy/nginx/).
FROM node:24-alpine AS build
WORKDIR /app
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# Optional: your own basemap tile service (public OSM tiles are not for production load).
ARG VITE_BASEMAP_TILES
ENV VITE_BASEMAP_TILES=${VITE_BASEMAP_TILES}
RUN npm run build

FROM nginx:1.29-alpine AS runtime
RUN apk add --no-cache openssl && mkdir -p /etc/nginx/snippets /etc/nginx/certs
COPY deploy/nginx/default.conf /etc/nginx/conf.d/default.conf
COPY deploy/nginx/app.conf /etc/nginx/snippets/app.conf
COPY deploy/nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY --chmod=755 deploy/nginx/40-tls-certificate.sh /docker-entrypoint.d/40-tls-certificate.sh
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 8080 8443
HEALTHCHECK --interval=15s --timeout=3s --retries=3 \
    CMD wget -q -O /dev/null http://127.0.0.1:8080/ || exit 1
