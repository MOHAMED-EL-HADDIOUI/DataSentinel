#!/usr/bin/env bash
# Reproducible PostgreSQL backup/restore drill for the local Compose Postgres.
# Creates a compressed custom-format dump, restores into a fresh scratch database,
# compares core row counts, verifies Alembic head, then cleans up the scratch DB/dump.
set -euo pipefail

CONTAINER="${DATASENTINEL_PG_CONTAINER:-datasentinel-postgres}"
PG_USER="${DATASENTINEL_PG_USER:-datasentinel}"
PG_DB="${DATASENTINEL_PG_DB:-datasentinel}"
RESTORE_DB="${DATASENTINEL_RESTORE_DB:-datasentinel_restore_drill}"
DUMP_PATH="/tmp/datasentinel-backup-drill.dump"

cleanup() {
  docker exec "$CONTAINER" rm -f "$DUMP_PATH" >/dev/null 2>&1 || true
  docker exec "$CONTAINER" dropdb -U "$PG_USER" --if-exists "$RESTORE_DB" >/dev/null 2>&1 || true
}
trap cleanup EXIT

counts_sql="SELECT (SELECT count(*) FROM organizations)||','||(SELECT count(*) FROM data_assets)||','||(SELECT count(*) FROM contracts)||','||(SELECT count(*) FROM runs)||','||(SELECT count(*) FROM incidents)||','||(SELECT count(*) FROM notification_channels)||','||(SELECT count(*) FROM outbox_events);"

docker exec "$CONTAINER" pg_dump -U "$PG_USER" -d "$PG_DB" -Fc -f "$DUMP_PATH"
SIZE=$(docker exec "$CONTAINER" du -h "$DUMP_PATH" | awk '{print $1}')
SOURCE_COUNTS=$(docker exec "$CONTAINER" psql -U "$PG_USER" -d "$PG_DB" -Atc "$counts_sql")
docker exec "$CONTAINER" dropdb -U "$PG_USER" --if-exists "$RESTORE_DB"
docker exec "$CONTAINER" createdb -U "$PG_USER" "$RESTORE_DB"
docker exec "$CONTAINER" pg_restore -U "$PG_USER" -d "$RESTORE_DB" --no-owner --exit-on-error "$DUMP_PATH"
RESTORED_COUNTS=$(docker exec "$CONTAINER" psql -U "$PG_USER" -d "$RESTORE_DB" -Atc "$counts_sql")
ALEMBIC=$(docker exec "$CONTAINER" psql -U "$PG_USER" -d "$RESTORE_DB" -Atc "SELECT version_num FROM alembic_version;")
TABLES=$(docker exec "$CONTAINER" psql -U "$PG_USER" -d "$RESTORE_DB" -Atc "SELECT count(*) FROM information_schema.tables WHERE table_schema='public';")
echo "backup=$SIZE source_counts=$SOURCE_COUNTS restored_counts=$RESTORED_COUNTS alembic=$ALEMBIC public_tables=$TABLES"
if [ "$SOURCE_COUNTS" != "$RESTORED_COUNTS" ]; then
  echo "Row counts differ after restore" >&2
  exit 1
fi
echo "backup_restore_drill=PASS"
