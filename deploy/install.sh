#!/bin/sh
# Install Perron on perron-host (rootless podman + systemd quadlets).
#
#   ./deploy/install.sh            # build image, install units, start
#   ./deploy/install.sh --no-build # units only (image already built)
#
# Idempotent: re-running upgrades the image and restarts the API.
set -eu

REPO="$(cd "$(dirname "$0")/.." && pwd)"
HOME_DIR="${HOME}"
QUADLET_DIR="$HOME_DIR/.config/containers/systemd"
PERRON_DIR="$HOME_DIR/perron"
IMAGE="localhost/perron-api:latest"

build=1
[ "${1:-}" = "--no-build" ] && build=0

echo "== directories"
mkdir -p "$QUADLET_DIR" "$PERRON_DIR/data" "$PERRON_DIR/backup"

if [ ! -f "$PERRON_DIR/perron.env" ]; then
    cp "$REPO/deploy/perron.env.example" "$PERRON_DIR/perron.env"
    chmod 600 "$PERRON_DIR/perron.env"
    echo "!! created $PERRON_DIR/perron.env — set POSTGRES_PASSWORD and the URL, then re-run"
    exit 1
fi

if [ "$build" = "1" ]; then
    echo "== building $IMAGE"
    commit="$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null || true)"
    podman build --build-arg "PERRON_COMMIT=$commit" \
        -t "$IMAGE" -f "$REPO/deploy/Containerfile" "$REPO"
fi

# The catalog of free activities lives in the data dir (a volume), not in the
# image: /app/data is shadowed by Volume=%h/perron/data, so a file baked into the
# image would be invisible at runtime. Copy it once and never overwrite — the user
# is expected to edit this list.
if [ -f "$REPO/data/activities.json" ] && [ ! -f "$PERRON_DIR/data/activities.json" ]; then
    install -m 0644 "$REPO/data/activities.json" "$PERRON_DIR/data/activities.json"
    echo "== seeded activities.json into $PERRON_DIR/data"
fi

echo "== installing units"
install -m 0644 "$REPO/deploy/quadlet/perron.network" "$QUADLET_DIR/"
install -m 0644 "$REPO/deploy/quadlet/perron-db.container" "$QUADLET_DIR/"
install -m 0644 "$REPO/deploy/quadlet/perron-api.container" "$QUADLET_DIR/"
# plain units, not quadlets: those must live in ~/.config/systemd/user/
install -m 0644 "$REPO/deploy/quadlet/perron-backup.service" "$HOME_DIR/.config/systemd/user/"
install -m 0644 "$REPO/deploy/quadlet/perron-backup.timer" "$HOME_DIR/.config/systemd/user/"
# the activity catalog rots quietly (dead links, an empty season), so it gets a check
install -m 0644 "$REPO/deploy/quadlet/perron-activities-check.service" "$HOME_DIR/.config/systemd/user/"
install -m 0644 "$REPO/deploy/quadlet/perron-activities-check.timer" "$HOME_DIR/.config/systemd/user/"
install -m 0755 "$REPO/deploy/backup.sh" "$HOME_DIR/.local/bin/perron-backup" 2>/dev/null \
    || { mkdir -p "$HOME_DIR/.local/bin"; install -m 0755 "$REPO/deploy/backup.sh" "$HOME_DIR/.local/bin/perron-backup"; }

systemctl --user daemon-reload
# Quadlet-generated units cannot be `enable`d ("transient or generated"); the
# generator honours [Install] WantedBy=default.target at boot, so just start them.
#
# The API is **restarted**, not started: `systemctl start` on a unit that is
# already running is a no-op, so a re-run after a rebuild kept serving the old
# image — the upgrade this script advertises silently did nothing (found
# 2026-11-24, when the new code was live on disk and absent from the container).
# The database is only started: it never needs the new image, and restarting it
# would drop connections for no reason.
systemctl --user start perron-db.service
systemctl --user restart perron-api.service
systemctl --user enable --now perron-backup.timer
systemctl --user enable --now perron-activities-check.timer

echo "== status"
systemctl --user --no-pager status perron-db.service perron-api.service --lines=5 || true
echo
echo "next: HAProxy vhost board.example.org -> 127.0.0.1:8099 (docs/DEPLOY.md), then /setup"
