# Production deployment guide

This guide deploys the stack defined in [docker-compose.yml](../docker-compose.yml) on a
single Linux host (Ubuntu 24.04 LTS or similar, 4 vCPU / 8 GB RAM / SSD is a
reasonable start for a district). For larger scale see [Scaling](#scaling).

> The application is an **informational** lookup tool. Keep the legal disclaimer
> visible and do not present results as certified land records.

## 1. Prerequisites

* Docker Engine 27+ with Compose v2, `make`, `openssl`.
* A DNS name (e.g. `khasra.example.gov.in`) pointing at the host.
* A CA-issued TLS certificate for that name (Let's Encrypt or your organisation's CA).
  **HTTPS is mandatory**: browsers only allow GPS location on secure origins.
* Firewall: allow inbound 443 (and 80 only for redirects/ACME). Do **not** expose
  5432, 6379, 9000, 9001 or 8000; compose binds them to 127.0.0.1 already.

## 2. Configuration

```bash
git clone <repo> /srv/up-khasra-gps && cd /srv/up-khasra-gps
cp .env.example .env && chmod 600 .env
```

Set at least:

| Variable | Production value |
|---|---|
| `ENVIRONMENT` | `production` (the API refuses default/short secrets and wildcard CORS) |
| `SECRET_KEY` | `openssl rand -hex 32` |
| `POSTGRES_PASSWORD`, `MINIO_ROOT_PASSWORD` | long random values |
| `S3_ACCESS_KEY` / `S3_SECRET_KEY` | a **dedicated MinIO user** limited to the bucket (see below), not the root account |
| `CORS_ORIGINS` | `'["https://khasra.example.gov.in"]'` (single quotes keep the JSON intact) |
| `LOG_JSON` | `true` (structured logs for your log collector) |
| `WEB_HOST_PORT` / `WEB_HTTPS_HOST_PORT` | `80` / `443` (or keep 8080/8443 behind a load balancer) |
| `GPS_ACCURACY_*`, `GEOREF_*`, `VALIDATION_*` | review with the revenue/GIS team |
| `VITE_BASEMAP_TILES` (build arg, see §6) | your own or a contracted tile service |

Scoped MinIO user (once, after first start):

```bash
docker compose exec minio sh -c 'cat > /tmp/p.json <<EOF
{"Version":"2012-10-17","Statement":[{"Effect":"Allow","Action":["s3:GetObject","s3:PutObject","s3:ListBucket","s3:GetBucketLocation"],"Resource":["arn:aws:s3:::khasra-maps","arn:aws:s3:::khasra-maps/*"]}]}
EOF'
# then with the MinIO client: mc admin policy create, mc admin user add, mc admin policy attach
```

## 3. TLS certificates

Mount the certificate and key into the web container as `/etc/nginx/certs/tls.crt`
and `/etc/nginx/certs/tls.key` (full chain in `tls.crt`). With a compose override:

```yaml
# docker-compose.override.yml
services:
  web:
    volumes:
      - /etc/letsencrypt/live/khasra.example.gov.in/fullchain.pem:/etc/nginx/certs/tls.crt:ro
      - /etc/letsencrypt/live/khasra.example.gov.in/privkey.pem:/etc/nginx/certs/tls.key:ro
```

When certificates are mounted, no self-signed certificate is generated. Reload nginx
after renewal: `docker compose exec web nginx -s reload`.

Recommended hardening for production (add to `deploy/nginx/default.conf`):
redirect the port-8080 server to HTTPS (`return 301 https://$host$request_uri;` except
`/api/v1/health/live`), and add
`add_header Strict-Transport-Security "max-age=31536000" always;` to the HTTPS server
once HTTPS is confirmed working. Alternatively terminate TLS at your load balancer.

## 4. First start

```bash
make up                                   # builds images, migrates, seeds roles + village metadata
docker compose run --rm migrate python -m app.cli create-user \
  --email you@example.org --name "Your Name" --role super_admin
```

Sign in at `https://<host>/admin`. Create further accounts under **Users**; give each
person only the roles they need (`gis_operator` digitizes, `reviewer` verifies —
the four-eyes rule prevents verifying one's own plots — `admin` publishes).

Never run `make demo` in production (it is refused when `ENVIRONMENT=production`).

## 5. Onboarding a village (no code changes)

1. **Admin → Villages → Add a village** (or `POST /api/v1/admin/villages`).
2. **Upload** the official cadastral map (PDF/scan/GeoTIFF/Shapefile) with its source authority.
3. **Georeference** (raster): place ≥ 6 well-spread control points and ≥ 2 check points,
   choose the metric target CRS (UTM 43N `EPSG:32643` or 44N `EPSG:32644` for UP),
   check residuals, save.
4. **Digitize** plots (draw) or **import** them (GeoJSON/Shapefile, confirm CRS).
5. A **reviewer** verifies every plot against the source map.
6. **Validate**, resolve errors, review warnings, **publish**. The village is now live
   in GPS lookup. Earlier versions can be restored with **Roll back**.

## 6. Basemap tiles

Public `tile.openstreetmap.org` tiles must not be used for production traffic
(OSM tile usage policy). Build the web image with your tile URL:

```bash
docker compose build --build-arg VITE_BASEMAP_TILES='https://tiles.example.gov.in/{z}/{x}/{y}.png' web
```

Keep the attribution of your tile provider.

## 7. Backups and restore

```bash
make backup            # backups/<UTC timestamp>/: database.dump, storage/, MANIFEST, SHA256SUMS
make backup-verify     # restores the latest backup into a scratch DB and compares row counts
scripts/restore.sh backups/<timestamp>       # full restore (asks for confirmation)
```

* Schedule daily: `0 2 * * * cd /srv/up-khasra-gps && make backup >> backups/backup.log 2>&1`
* Run `make backup-verify` weekly and alert on failure.
* **Copy `backups/` off the host** (another site or object store, encrypted). Old local
  backups are pruned after `KEEP_DAYS` (default 14).
* Originals of cadastral maps are irreplaceable provenance: keep long-term copies.

## 8. Monitoring

* **Health**: `GET /api/v1/health` (DB, PostGIS, Redis, storage; 503 if degraded) and
  `GET /api/v1/health/live`. Containers have Docker health checks.
* **Metrics**: Prometheus format at `http://127.0.0.1:8000/metrics` (not exposed by
  nginx): request counts/latency by route template and status, and GPS lookups by
  result status. Scrape from the host or an internal network.
* **Logs**: JSON to stdout (`LOG_JSON=true`), each line with a `request_id` that is
  also returned as `X-Request-ID` and stored in the audit log.
* **Audit**: Admin → Audit log (`GET /api/v1/admin/audit-logs`).

Alert on: health 503, 5xx rate, worker unhealthy, failed processing jobs, backup failures,
disk usage of the PostgreSQL and MinIO volumes.

## 9. Upgrades

```bash
git pull && make backup && make up      # migrations run automatically before the API starts
```

Read the changelog for migrations; restore with `scripts/restore.sh` if needed.

## 10. Security checklist

- [ ] `ENVIRONMENT=production`, strong unique secrets, `.env` mode 600, not in git
- [ ] HTTPS with a CA certificate; HTTP redirects; HSTS once stable
- [ ] Only 443 (and 80) reachable from outside
- [ ] Scoped MinIO credentials for the application
- [ ] Least-privilege roles; departed staff deactivated (Admin → Users)
- [ ] Off-site, tested backups
- [ ] OS and image updates applied regularly (`docker compose pull`, rebuild)
- [ ] Privacy: lookup coordinates are not stored by the application, but reverse
      proxies/access logs may record query strings — configure log retention accordingly

## Scaling

* Run more `api` replicas behind nginx and more `worker` replicas (`WORKER_CONCURRENCY`).
* Use managed PostgreSQL/PostGIS and S3-compatible storage (set `S3_ENDPOINT_URL`).
* For very large villages (tens of thousands of plots), serve plots as vector tiles
  (e.g. `ST_AsMVT`) instead of one GeoJSON per village.
