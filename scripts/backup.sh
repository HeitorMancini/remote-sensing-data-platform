#!/usr/bin/env bash
set -euo pipefail

# Backup diário do PostgreSQL + PostGIS rodando no container Docker
# Uso manual: ./scripts/backup.sh
# Cron no Ubuntu Server (todo dia às 03:00):
#   0 3 * * * cd /opt/remote-sensing && /opt/remote-sensing/scripts/backup.sh >> /var/log/agro_backup.log 2>&1

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
BACKUP_DIR="${PROJECT_DIR}/backups"
RETENTION_DAYS=7

if [ -f "${PROJECT_DIR}/.env" ]; then
  # shellcheck disable=SC1091
  source "${PROJECT_DIR}/.env"
fi

DB_USER="${POSTGRES_USER:-agro_user}"
DB_NAME="${POSTGRES_DB:-agro_poc}"
CONTAINER_NAME="agro_postgis"
TIMESTAMP="$(date +%Y%m%d_%H%M%S)"
OUT_FILE="${BACKUP_DIR}/${DB_NAME}_${TIMESTAMP}.dump"

if [ -n "${CONTAINER_CMD:-}" ]; then
  RUNTIME="$CONTAINER_CMD"
elif command -v docker >/dev/null 2>&1; then
  RUNTIME="docker"
elif command -v podman >/dev/null 2>&1; then
  RUNTIME="podman"
else
  echo "[$(date -Iseconds)] ERRO: nem docker nem podman encontrado no PATH." >&2
  exit 1
fi

mkdir -p "$BACKUP_DIR"

echo "[$(date -Iseconds)] Iniciando backup de ${DB_NAME} via ${RUNTIME}..."
"$RUNTIME" exec "$CONTAINER_NAME" pg_dump -U "$DB_USER" -d "$DB_NAME" -Fc > "$OUT_FILE"

if [ -s "$OUT_FILE" ]; then
  echo "[$(date -Iseconds)] Backup concluído: $OUT_FILE ($(du -h "$OUT_FILE" | cut -f1))"
else
  echo "[$(date -Iseconds)] ERRO: arquivo de backup vazio!" >&2
  rm -f "$OUT_FILE"
  exit 1
fi

find "$BACKUP_DIR" -type f -name "*.dump" -mtime "+${RETENTION_DAYS}" -delete
echo "[$(date -Iseconds)] Limpeza de backups com mais de ${RETENTION_DAYS} dias concluída."
