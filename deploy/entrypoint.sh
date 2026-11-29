#!/bin/sh
# Migrations are the schema authority in production: run them, then serve.
set -eu

if [ "${PERRON_SKIP_MIGRATIONS:-0}" != "1" ]; then
    echo "perron: alembic upgrade head"
    alembic upgrade head
fi

exec "$@"
