#!/usr/bin/env bash
# Restore a backup made by scripts/backup.sh.
#   scripts/restore.sh backups/<ts> --verify   non-destructive: restore the database into a
#                                              scratch DB, compare row counts, drop it
#   scripts/restore.sh backups/<ts>            REPLACE the live database and bucket contents
set -euo pipefail
cd "$(dirname "$0")/.."

src=${1:?usage: scripts/restore.sh <backup dir> [--verify|--yes]}
mode=${2:-}
ENV_FILE=${ENV_FILE:-.env}
MC_IMAGE=${MC_IMAGE:-cgr.dev/chainguard/minio-client@sha256:fb4aa7b83201397efcee6753428b18c680b8853ee5d9f2e6eb658bc2a1a113c4}
COMPOSE=(docker compose --env-file "$ENV_FILE")
set -a; . "$ENV_FILE"; set +a
BUCKET=${MINIO_BUCKET:-khasra-maps}

[ -f "$src/database.dump" ] || { echo "no database.dump in $src" >&2; exit 1; }
echo "[restore] checking checksums"
(cd "$src" && shasum -a 256 -c --quiet SHA256SUMS)

psql() { "${COMPOSE[@]}" exec -T db psql -U "$POSTGRES_USER" -v ON_ERROR_STOP=1 "$@"; }
TABLES="villages map_versions khasra_plots map_control_points users audit_logs"
counts() { for t in $TABLES; do printf '%s=%s ' "$t" "$(psql -d "$1" -tAc "SELECT count(*) FROM $t")"; done; }

if [ "$mode" = "--verify" ]; then
  scratch="restore_check_$(date +%s)"
  psql -d postgres -qc "CREATE DATABASE $scratch"
  trap 'psql -d postgres -qc "DROP DATABASE IF EXISTS $scratch WITH (FORCE)"' EXIT
  "${COMPOSE[@]}" exec -T db pg_restore -U "$POSTGRES_USER" -d "$scratch" --no-owner --exit-on-error < "$src/database.dump"
  restored=$(counts "$scratch")
  echo "[verify] restored: $restored"
  echo "[verify] live:     $(counts "$POSTGRES_DB")"
  files=$(find "$src/storage" -type f | wc -l | tr -d ' ')
  echo "[verify] storage objects in backup: $files"
  echo "[verify] OK — backup restores cleanly (live counts may differ if data changed since)"
  exit 0
fi

if [ "$mode" != "--yes" ]; then
  read -r -p "This REPLACES database '$POSTGRES_DB' and bucket '$BUCKET'. Type RESTORE to continue: " answer
  [ "$answer" = "RESTORE" ] || { echo "aborted"; exit 1; }
fi
echo "[restore] stopping api and worker"
"${COMPOSE[@]}" stop api worker
echo "[restore] database"
"${COMPOSE[@]}" exec -T db pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner --exit-on-error < "$src/database.dump"
echo "[restore] object storage"
minio_id=$("${COMPOSE[@]}" ps -q minio)
docker run --rm -u 0 --network "container:$minio_id" \
  -e "MC_HOST_dst=http://${MINIO_ROOT_USER}:${MINIO_ROOT_PASSWORD}@127.0.0.1:9000" \
  -v "$PWD/$src/storage:/backup:ro" "$MC_IMAGE" mirror --quiet --overwrite /backup "dst/$BUCKET"
echo "[restore] starting api and worker"
"${COMPOSE[@]}" up -d --wait api worker
echo "[restore] done: $(counts "$POSTGRES_DB")"
