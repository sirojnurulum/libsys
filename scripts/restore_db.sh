#!/usr/bin/env bash
set -euo pipefail
umask 077

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

ENV_FILE="${ENV_FILE:-.env.prod}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
BACKUP_FILE="${1:-}"

if [ -z "$BACKUP_FILE" ] || [ ! -f "$BACKUP_FILE" ]; then
  echo "Pemakaian: $0 <berkas-backup.sql.gz>" >&2
  exit 1
fi
if [ ! -f "$ENV_FILE" ]; then
  echo "Berkas env $ENV_FILE tidak ditemukan. Salin dari .env.prod.example." >&2
  exit 1
fi

gzip -t "$BACKUP_FILE"
read -r -p "Restore $BACKUP_FILE ke database produksi? Data saat ini dapat tertimpa. Ketik YA: " confirm
if [ "$confirm" != "YA" ]; then
  echo "Restore dibatalkan." >&2
  exit 1
fi

gunzip -c "$BACKUP_FILE" | docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" exec -T db \
  sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" --set ON_ERROR_STOP=1'
echo "Restore selesai."
