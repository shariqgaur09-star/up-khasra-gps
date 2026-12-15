#!/usr/bin/env bash
# Back up the database (pg_dump custom format) and the object-storage bucket.
#   ENV_FILE=.env scripts/backup.sh            -> backups/<UTC timestamp>/
# Schedule it, e.g. cron:  0 2 * * *  cd /srv/up-khasra-gps && make backup >> backups/backup.log 2>&1
# Copy backups off the host (another disk/site); a backup on the same disk is not a backup.
set -euo pipefail
cd "$(dirname "$0")/.."

ENV_FILE=${ENV_FILE:-.env}
BACKUP_DIR=${BACKUP_DIR:-backups}
KEEP_DAYS=${KEEP_DAYS:-14}
MC_IMAGE=${MC_IMAGE:-cgr.dev/chainguard/minio-client@sha256:fb4aa7b83201397efcee6753428b18c680b8853ee5d9f2e6eb658bc2a1a113c4}
COMPOSE=(docker compose --env-file "$ENV_FILE")
set -a; . "$ENV_FILE"; set +a
BUCKET=${MINIO_BUCKET:-khasra-maps}

ts=$(date -u +%Y%m%dT%H%M%SZ)
dest="$BACKUP_DIR/$ts"
mkdir -p "$dest/storage"
echo "[backup] $ts -> $dest"

echo "[backup] database"
"${COMPOSE[@]}" exec -T db pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --no-owner > "$dest/database.dump"

echo "[backup] object storage bucket $BUCKET"
minio_id=$("${COMPOSE[@]}" ps -q minio)
docker run --rm -u 0 --network "container:$minio_id" \
  -e "MC_HOST_src=http://${MINIO_ROOT_USER}:${MINIO_ROOT_PASSWORD}@127.0.0.1:9000" \
  -v "$PWD/$dest/storage:/backup" "$MC_IMAGE" mirror --quiet "src/$BUCKET" /backup

alembic_rev=$("${COMPOSE[@]}" exec -T db psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT version_num FROM alembic_version")
{
  echo "created_utc=$ts"
  echo "alembic_revision=$alembic_rev"
  echo "bucket=$BUCKET"
} > "$dest/MANIFEST"
(cd "$dest" && find . -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 shasum -a 256 > SHA256SUMS)

echo "[backup] pruning backups older than $KEEP_DAYS days"
find "$BACKUP_DIR" -mindepth 1 -maxdepth 1 -type d -name '20*Z' -mtime +"$KEEP_DAYS" -exec rm -rf {} +

echo "[backup] done: $(du -sh "$dest" | cut -f1) in $dest"
