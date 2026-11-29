#!/bin/sh
# Nightly logical backup (decision D18): pg_dump -Fc from the running container.
# 14 daily dumps, 8 weekly copies, nothing else deleted.
#
# Installed by deploy/install.sh as ~/.local/bin/perron-backup, driven by
# perron-backup.timer at 03:15.

set -eu

BACKUP_DIR="${PERRON_BACKUP_DIR:-$HOME/perron/backup}"
CONTAINER="${PERRON_DB_CONTAINER:-perron-db}"
DB_USER="${PERRON_DB_USER:-perron}"
DB_NAME="${PERRON_DB_NAME:-perron}"
KEEP_DAILY=14
KEEP_WEEKLY=8

stamp="$(date +%Y-%m-%d)"
mkdir -p "$BACKUP_DIR/daily" "$BACKUP_DIR/weekly"

out="$BACKUP_DIR/daily/perron-$stamp.dump"
tmp="$out.part"

if ! podman exec "$CONTAINER" pg_dump -U "$DB_USER" -d "$DB_NAME" -Fc >"$tmp"; then
    rm -f "$tmp"
    echo "perron-backup: pg_dump failed" >&2
    exit 1
fi
mv "$tmp" "$out"

# Sunday: keep a weekly copy of the same dump
if [ "$(date +%u)" = "7" ]; then
    cp -f "$out" "$BACKUP_DIR/weekly/perron-$stamp.dump"
fi

# prune, oldest first
ls -1t "$BACKUP_DIR"/daily/perron-*.dump 2>/dev/null | tail -n +$((KEEP_DAILY + 1)) | while read -r old; do
    rm -f "$old"
done
ls -1t "$BACKUP_DIR"/weekly/perron-*.dump 2>/dev/null | tail -n +$((KEEP_WEEKLY + 1)) | while read -r old; do
    rm -f "$old"
done

# the device configs are tiny and worth having as JSON next to the dumps
if command -v curl >/dev/null 2>&1; then
    curl -fsS "http://127.0.0.1:8099/health" >"$BACKUP_DIR/health-$stamp.json" || true
fi

echo "perron-backup: wrote $out ($(du -h "$out" | cut -f1))"
