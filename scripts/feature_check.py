#!/usr/bin/env python3
"""Feature matrix — exercise every feature of the product, offline, and say so.

    .venv/bin/python scripts/feature_check.py            # human table
    .venv/bin/python scripts/feature_check.py --quiet     # exit code only

Why this exists next to `tests/`: the suite proves behaviours in isolation; this
walks the *product* the way a person would — opens every page, posts without a
CSRF token, pairs a device, fetches a frame twice, renders every widget in every
slot size — and prints one line per feature. It is the thing to run before saying
"it works" and before showing it to anyone.

It uses a throwaway SQLite database and a stubbed fetcher, so: no network, no
production data, no side effects. Exit code 1 if anything fails.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"
results: list[tuple[str, str, str]] = []


def check(name: str, fn) -> None:
    try:
        detail = fn() or ""
        results.append((PASS, name, str(detail)))
    except AssertionError as exc:
        results.append((FAIL, name, str(exc) or "assertion"))
    except Exception as exc:
        results.append((FAIL, name, f"{type(exc).__name__}: {exc}"))


# --------------------------------------------------------------------- stub data
def stub(widget: dict, _page: dict) -> dict:
    """Plausible data for every widget type, so rendering is tested, not the network."""
    import datetime as dt

    from app.sources.base import Departure

    now = dt.datetime.now().astimezone()
    dep = Departure(source_id="wl", line="U1", mode="metro", towards="Oberlaa",
                    planned=now + dt.timedelta(minutes=3), platform="2")
    kind = widget.get("type", "")
    base = {
        "transit.monitor": {"departures": [("U1 Oberlaa", dep), ("U1 Leopoldau", dep)],
                            "upcoming": {("U1", "Oberlaa"): [dep]}, "label": "Nestroyplatz"},
        "transit.next": {"next": dep, "departures": [("U1 Oberlaa", dep)]},
        "weather.now": {"place": "Wien", "temp": 3.4, "tmax": 5.0, "tmin": -1.2,
                        "desc": "Bedeckt", "precip_prob": 20, "wind_kmh": 8.0},
        "weather.days": {"place": "Wien", "forecast": [
            {"date": str(now.date()), "tmax": 5, "tmin": -1, "precip_prob": 20},
            {"date": str(now.date()), "tmax": 4, "tmin": -2, "precip_prob": 60}]},
        "weather.air": {"aqi": 31, "aqi_word": "gut", "pm25": 9.0, "birch": 4.0},
        "sun.times": {"sunrise": f"{now:%Y-%m-%d}T07:15", "sunset": f"{now:%Y-%m-%d}T16:06"},
        "clock.time": {"label": "Wien"},
        "system.status": {"label": "Nestroyplatz", "system": {"battery_mv": 4000, "rssi": -70}},
        "text.static": {"text": "Hallo"},
        "banner": {"text": "Hinweis", "right": "jetzt"},
        "plan.catch": {"plan": {"title": "U1 Oberlaa", "target": "Hbf", "go_minutes": 7},
                       "phase": "approach"},
        "plan.leave": {"plan": {"title": "5A Griegstraße", "target": "Hbf", "go_minutes": 12,
                                "leave_at": "16:49", "departs_at": "16:56"},
                       "phase": "approach"},
        "stocks.quote": {"stocks": [{"symbol": "AAPL", "price": 352.5, "change_pct": 1.0}]},
        "countdown": {"label": "Weihnachten", "days": 25},
        "battery.big": {"system": {"battery_mv": 4000, "rssi": -70}},
        "activity.today": {"activity": {"title": "Augarten", "detail": "Barock, weite Wege.",
                                        "area": "1020, Augarten"}},
        "egg": {},
    }
    data = dict(base.get(kind, {}))
    data.setdefault("system", {"battery_mv": 4000, "rssi": -70})
    return data


# ------------------------------------------------------------------------- app
def main(argv: list[str]) -> int:
    quiet = "--quiet" in argv
    tmp = tempfile.mkdtemp(prefix="perron-feature-")
    os.environ["PERRON_DATA_DIR"] = tmp
    os.environ["PERRON_DATABASE_URL"] = f"sqlite:///{tmp}/feature.db"
    os.environ["PERRON_ALLOWED_HOSTS"] = "testserver,localhost"
    os.environ["PERRON_BASE_URL"] = "http://testserver"
    os.environ["PERRON_AUTO_SYNC_STOPS"] = "0"
    os.environ["PERRON_SWEEPER_ENABLED"] = "0"
    os.environ["PERRON_DOCS_ENABLED"] = "1"   # we test /docs exists when asked for

    from fastapi.testclient import TestClient

    from app.main import app

    ACCOUNT = {"email": "a@b.at", "password": "correct horse battery", "display_name": "A"}

    def signed_in(client) -> None:
        """The database lives for the whole run, so /setup only works once."""
        client.post("/setup", data=ACCOUNT, follow_redirects=True)
        client.post("/login", data={"email": ACCOUNT["email"], "password": ACCOUNT["password"],
                                    "next": "/"}, follow_redirects=True)
        assert client.get("/account").status_code == 200, "could not sign in"

    # ------------------------------------------------------------------ pages
    def pages() -> str:
        opened = []
        with TestClient(app) as client:
            signed_in(client)
            for path in ("/", "/plans", "/sources", "/invites", "/account", "/enroll",
                         "/health", "/api", "/api/catalog", "/api/pages", "/login",
                         "/manifest.webmanifest", "/sw.js", "/static/style.css",
                         "/static/icons/icon-192.png", "/static/offline.html", "/docs"):
                response = client.get(path)
                assert response.status_code == 200, f"{path} -> {response.status_code}"
                opened.append(path)
            # anonymous pages redirect to /login instead of 500/403
            anon = TestClient(app)
            for path in ("/account", "/devices/x", "/geo", "/home-search", "/search"):
                response = anon.get(path, follow_redirects=False)
                assert response.status_code in (303, 307), f"{path} anon -> {response.status_code}"
        return f"{len(opened)} pages, 5 anonymous redirects"

    # ------------------------------------------------------------- csrf gate
    def csrf() -> str:
        with TestClient(app) as client:
            signed_in(client)
            # a device that really belongs to the signed-in user, so the 403 can
            # only come from the missing token (not from "not yours" / "not found")
            from sqlalchemy import select

            from app.db import session_scope
            from app.models import Device

            with session_scope() as db:
                device = db.scalar(select(Device))
                if device is None:
                    device = Device(hardware_id="CSRF-1", label="csrf", state="claimed")
                    db.add(device)
                    db.commit()
                device_id = str(device.id)

            tested = 0
            for suffix, payload in (("label", {"label": "x"}), ("home", {"clear": "1"}),
                                    ("rotation", {"dwell_s": "60"})):
                path = f"/devices/{device_id}/{suffix}"
                response = client.post(path, data=payload, follow_redirects=False)
                assert response.status_code == 403, f"{path} without csrf -> {response.status_code}"
                tested += 1
        return f"{tested} POST routes refuse a missing token"

    # ------------------------------------------------------------ device api
    def device_api() -> str:
        import secrets
        import time as _time


        with TestClient(app) as client:
            signed_in(client)
            started = client.post("/api/v1/device/enroll",
                                  json={"hardware_id": "FEATURE-1", "chip_model": "x",
                                        "fw_version": "0", "label": "Küche"}).json()
            import re as _re

            html = client.get("/enroll").text
            csrf_token = _re.search(r'name="csrf-token"\s+content="([^"]+)"', html).group(1)
            client.post("/enroll", data={"code": started["code"], "label": "Küche",
                                         "csrf_token": csrf_token})
            token = client.post("/api/v1/device/enroll/poll",
                                json={"token": started["poll_token"]}).json()["device_token"]

            headers = {"Authorization": f"Bearer {token}"}
            frame = client.get("/api/v1/device/frame", headers=headers)
            assert frame.status_code == 200 and len(frame.content) == 26928, "frame"
            etag = frame.headers["ETag"]
            again = client.get("/api/v1/device/frame",
                               headers={**headers, "If-None-Match": etag})
            assert again.status_code == 304, f"304 path -> {again.status_code}"
            assert client.get("/api/v1/device/frame").status_code == 401, "unsigned frame"
            beat = client.post("/api/v1/device/heartbeat", headers=headers,
                               json={"battery_mv": 3990, "rssi": -60, "config_version": 1})
            assert beat.status_code == 200 and "next_wake_s" in beat.json(), "heartbeat"
            # a signed request with a wrong signature must be rejected
            bad = {**headers, "X-Perron-Time": str(int(_time.time())),
                   "X-Perron-Nonce": secrets.token_hex(6), "X-Perron-Signature": "00" * 32}
            assert client.get("/api/v1/device/frame", headers=bad).status_code == 401, "bad sig"
        return "enroll → claim → 200/304 → 401 unsigned → heartbeat"

    # ---------------------------------------------------------- widget matrix
    def widgets() -> str:
        from app.render.canvas import Canvas, Rect
        from app.render.page import LAYOUTS, render_page
        from app.render.widgets import REGISTRY

        sizes = [(792, 272), (516, 236), (396, 118), (270, 78), (270, 92), (250, 40)]
        rendered = 0
        skipped = 0
        problems = []
        from app.render.widgets import MIN_SIZE

        for name in sorted(REGISTRY):
            min_w, min_h = MIN_SIZE.get(name, (0, 0))
            for width, height in sizes:
                if width < min_w or height < min_h:
                    skipped += 1   # the UI refuses this combination (validate_page)
                    continue
                page = {"id": "t", "layout": "fullscreen", "locale": "de",
                        "widgets": [{"type": name, "slot": "main", "options": {}}]}
                # render each widget directly into the target rect
                from app.render.widgets import Ctx

                canvas = Canvas()
                try:
                    options = {"text": "Perron", "date": "2026-12-24",
                               "symbols": ["AAPL"], "place": "Wien"} if name in (
                        "text.static", "countdown", "stocks.quote") else {}
                    REGISTRY[name](Ctx(canvas=canvas, rect=Rect(0, 0, width, height),
                                       options=options, locale="de",
                                       data=stub({"type": name}, {})))
                except Exception as exc:
                    problems.append(f"{name} @{width}x{height}: {exc}")
                    continue
                extent = canvas.to_mono().getextrema()
                if extent == (255, 255):
                    problems.append(f"{name} @{width}x{height}: drew nothing")
                rendered += 1
            # and once through the real pipeline in each layout slot
            for layout, slots in LAYOUTS.items():
                for slot in slots:
                    page = {"id": "t", "layout": layout, "locale": "de",
                            "widgets": [{"type": name, "slot": slot, "options": {}}]}
                    frame = render_page(page, fetch=stub)
                    assert len(frame.data) == 26928, f"{name} in {layout}/{slot}"
        assert not problems, "; ".join(problems[:4])
        return (f"{len(REGISTRY)} widgets × {len(sizes)} sizes "
                f"({skipped} below MIN_SIZE, refused by the UI) + every layout slot")

    # ------------------------------------------------------------- plumbing
    def migrations() -> str:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        config = Config(str(REPO / "alembic.ini"))
        config.set_main_option("script_location", str(REPO / "migrations"))
        script = ScriptDirectory.from_config(config)
        heads = script.get_heads()
        assert len(heads) == 1, f"{len(heads)} heads: {heads}"
        return f"single head {heads[0][:12]}"

    def activities() -> str:
        import datetime as dt

        from app.providers import activities as act
        from app.tools.check_activities import validate

        raw = (REPO / "data/activities.json").read_text(encoding="utf-8")
        entries, problems = validate(raw)
        assert not problems, problems[:2]
        pick = act.today(dt.datetime.now().astimezone())
        assert pick.get("title"), "nothing available today"
        return f"{len(entries)} entries, today: {pick['title'][:32]}"

    def summaries() -> str:
        folder = REPO / "summaries"
        txt = {p.stem for p in folder.glob("*.txt")}
        md = {p.stem for p in folder.glob("*.md")}
        assert txt <= md, f"missing written summary for {sorted(txt - md)}"
        return f"{len(txt)} audio summaries, each with a written one"

    def firmware() -> str:
        from app.render.canvas import BYTES_PER_ROW, HEIGHT

        ini = (REPO / "firmware/platformio.ini").read_text(encoding="utf-8")
        assert "board_build.partitions = default_8MB.csv" in ini, "8 MB partition table"
        cfg = (REPO / "firmware/include/config.h").read_text(encoding="utf-8")
        assert "PERRON_SERVER_DEFAULT \"https://board.example.org\"" in cfg, "server default"
        return f"frame {BYTES_PER_ROW * HEIGHT} B, 8 MB part table, https default"

    checks = [
        ("pages: every page opens", pages),
        ("security: CSRF enforced", csrf),
        ("device API: enroll/claim/frame/304", device_api),
        ("widgets: every type, every size, every slot", widgets),
        ("db: one migration head", migrations),
        ("activities: catalog + today", activities),
        ("summaries: audio has text", summaries),
        ("firmware: partition + server", firmware),
    ]
    for name, fn in checks:
        check(name, fn)

    width = max(len(name) for _, name, _ in results)
    failures = 0
    for status, name, detail in results:
        if status == FAIL:
            failures += 1
        if not quiet or status == FAIL:
            print(f"{status:4}  {name:<{width}}  {detail}")
    print(f"\n{len(results) - failures}/{len(results)} feature checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
