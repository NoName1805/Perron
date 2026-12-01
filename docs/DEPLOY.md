# Deploying Perron

> This page describes the reference deployment (a Fedora homelab with rootless
> Podman and HAProxy in front). The host names and `board.example.org` in this
> page are placeholders; substitute your own. If you just want it running, use
> `compose.yaml` in the repository root instead.

Target: one VM (`perron-host`, Fedora Server, rootless Podman), two containers,
HAProxy in front via haproxy-manager, DNS `board.example.org` → VIP `<edge-vip>`.

`/health` answers with the release and the commit that is actually running, e.g.
`0.11.0+3a3fc38`: `deploy/install.sh` passes `PERRON_COMMIT` as a build arg, and
the app falls back to `git rev-parse` when it runs from a checkout. Set
`PERRON_VERSION` to override the whole string for a one-off build.

```
internet ──▶ HAProxy (edge-01/02, VIP <edge-vip>)
                 │  TLS, Let's Encrypt via haproxy-manager
                 ▼
          perron-host:8099  ── perron-api (uvicorn, 1 worker)
                 │
                 ▼  perron network, perron-db:5432
            perron-db (postgres 17, volume perron-db-data,
                       also published on 127.0.0.1:5433 for psql)
```

## 1. Install

```bash
git clone <repo> ~/perron-src && cd ~/perron-src
./deploy/install.sh          # builds localhost/perron-api:latest, installs quadlets
```

The first run stops after creating `~/perron/perron.env`. Fill in:

```bash
POSTGRES_PASSWORD=$(openssl rand -base64 24 | tr -d '/+=')
PERRON_DATABASE_URL=postgresql+psycopg://perron:$POSTGRES_PASSWORD@perron-db:5432/perron
```

> [!warning] `127.0.0.1:5433` does **not** work in the API container
> With rootless Podman on Fedora, each container gets its own network namespace
> (pasta), so `127.0.0.1` inside `perron-api` is the *API's* loopback, not the
> host's. The first bring-up on perron-host died on exactly this:
> `connection to server at "127.0.0.1", port 5433 failed: Connection refused`.
> Both quadlets therefore join `perron.network` and the API dials `perron-db:5432`
> by container name. The DB keeps its `127.0.0.1:5433` publish so you can still
> `psql` from the host.

then run `./deploy/install.sh --no-build` again. The API image runs
`alembic upgrade head` in its entrypoint, so the schema is created on first
start — no manual `create_all()`.

The example env already sets the production posture: `PERRON_SECURE_COOKIES=1`,
`PERRON_ALLOW_ANON_FRAMES=0`, `PERRON_DEVICE_SIGNING=required`,
`PERRON_TRUST_PROXY=1`, `PERRON_ALLOWED_HOSTS=board.example.org`,
`PERRON_HEALTH_DETAIL=0`. See `docs/AUDIT.md` for why each exists.

```bash
systemctl --user status perron-api perron-db
curl -s localhost:8099/health | jq .
```

`install.sh` *starts* the units and lets the quadlet generator handle boot
(`[Install] WantedBy=default.target`). It cannot `systemctl --user enable` them —
generated units are transient and enable fails with "Unit … is transient or
generated". The backup `perron-backup.{service,timer}` are plain units and are
installed into `~/.config/systemd/user/`, not the quadlet directory.

## 2. HAProxy (haproxy-manager)

In the haproxy-manager UI (`:8080`, HAProxy edge on `edge-01/02`):

| field | value |
| --- | --- |
| hostname | `board.example.org` |
| backend | `perron-host:8099` (HTTP, no TLS upstream) |
| TLS | Let's Encrypt via acme.sh, as for the other 19 hostnames |
| health check | `GET /health`, expect `200`, **Host header `board.example.org`** |
| timeouts | connect 5 s, server 30 s (a cold frame render is ~1 s) |

> **The Host header is not optional.** The app runs `TrustedHostMiddleware`
> (`PERRON_ALLOWED_HOSTS`), so a check that arrives as `Host: be_ubahn` is
> answered with `400` and the pool flips DOWN — the vhost then serves for ~10 s
> after each publish and 503s afterwards. Checked 2026-11-24: `be_ubahn` → 400,
> `ubahn` → 400, `board.example.org` → 200. If the field is empty, HAProxy sends the
> backend name.

Then DNS: `board.example.org A <edge-vip>`.

Make sure the API knows it is behind a proxy — the quadlet starts uvicorn with
`--proxy-headers --forwarded-allow-ips=*` so `X-Forwarded-Proto` yields correct
`https` URLs and `Secure` cookies work (`PERRON_SECURE_COOKIES=1`).

## 3. First run

```bash
curl -s https://board.example.org/health
```

Open `https://board.example.org/setup`, create the admin account, then pair the two
boards (`/enroll`). After both are paired set `PERRON_ALLOW_ANON_FRAMES=0` (it is
already 0 in the example env) and restart:

```bash
systemctl --user restart perron-api
```

## 4. Backups

`perron-backup.timer` runs `~/perron/backup.sh` at 03:15: `pg_dump -Fc` into
`~/perron/backup/daily/`, 14 daily + 8 weekly, pruned oldest-first. Restore:

```bash
systemctl --user stop perron-api
podman exec -i perron-db pg_restore -U perron -d perron --clean --if-exists < perron-2026-11-20.dump
systemctl --user start perron-api
```

Verify a restore twice a year — an untested backup is a rumour. The device
configs live in the database, so this dump *is* the whole product state.

## 5. Upgrades

```bash
cd ~/perron-src && git pull && ./deploy/install.sh   # rebuild + restart
```

Migrations run in the entrypoint; if a migration fails the container exits and
the old image is still on disk (`podman images`).

## 6. Things that must stay true

* **`--workers 1`.** Sessions, the login throttle, the device rate limiter and
  the plan sweeper are in-process. Scaling out means moving them to Redis first.
* **One sweeper.** The quadlets run a single API container; a second one would
  evaluate plans twice (harmless for phases, noisy for `plan_events`).
* **Timezone.** The container sets `TZ` from `PERRON_TIMEZONE`; plans are
  wall-clock and evaluated in Europe/Vienna.
* **Fonts.** `fonts-dejavu-core` is in the image on purpose. Without it Pillow
  falls back to a bitmap font and every frame looks broken.
