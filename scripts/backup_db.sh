#!/usr/bin/env bash
set -euo pipefail
umask 077

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

ENV_FILE="${ENV_FILE:-.env.prod}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
BACKUP_DIR="${BACKUP_DIR:-backups}"
RETENTION_DAYS="${RETENTION_DAYS:-14}"

if [ ! -f "$ENV_FILE" ]; then
  echo "Berkas env $ENV_FILE tidak ditemukan. Salin dari .env.prod.example." >&2
  exit 1
fi

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

timestamp="$(date +%Y%m%d-%H%M%S)"
tmp_file="$BACKUP_DIR/.libsys-$timestamp.sql.gz.tmp"
final_file="$BACKUP_DIR/libsys-$timestamp.sql.gz"

cleanup() {
  rm -f "$tmp_file"
}
trap cleanup EXIT

docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" exec -T db \
  sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' | gzip -c > "$tmp_file"
chmod 600 "$tmp_file"
gzip -t "$tmp_file"
mv "$tmp_file" "$final_file"
chmod 600 "$final_file"
trap - EXIT

find "$BACKUP_DIR" -type f -name 'libsys-*.sql.gz' -mtime +"$RETENTION_DAYS" -delete
echo "Backup selesai: $final_file"
