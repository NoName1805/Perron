"""Check the activity catalog: structure, links, and seasonal staleness.

Run it in the API container (it has httpx and sees `/app/data`):

    podman exec perron-api python -m app.tools.check_activities
    podman exec perron-api python -m app.tools.check_activities --offline

Exit code is the contract for the weekly timer: 0 = nothing to do, 1 = at least
one dead link, 2 = the catalog itself is broken (invalid JSON, empty, duplicate
ids). A journal line every week is the whole point: a free-activity list rots
quietly, and a link that 404s is invisible on a 1-bit panel.

It never edits the catalog. Repairs are a human decision; this only says what is
wrong, and writes `activities-report.json` next to the catalog so the web UI (or
you) can look at the last run without reading journald.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

CATALOG_DEFAULT = Path("data/activities.json")
REQUIRED = ("id", "title", "detail", "area")
UA = "perron/0.12 (+activity catalog check; weekly)"


def catalog_path(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit)
    data_dir = os.environ.get("PERRON_DATA_DIR")
    if data_dir:
        candidate = Path(data_dir) / "activities.json"
        if candidate.exists():
            return candidate
    return CATALOG_DEFAULT


def validate(raw: str) -> tuple[list[dict[str, Any]], list[str]]:
    """Parse and structurally validate. Returns (entries, problems)."""
    problems: list[str] = []
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        return [], [f"invalid JSON: {exc}"]

    items = payload.get("activities")
    if not isinstance(items, list) or not items:
        return [], ["no activities[] list"]

    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            problems.append(f"#{index}: not an object")
            continue
        missing = [key for key in REQUIRED if not str(item.get(key) or "").strip()]
        if missing:
            problems.append(f"#{index} {item.get('id')!r}: missing {', '.join(missing)}")
            continue
        ident = str(item["id"])
        if ident in seen:
            problems.append(f"duplicate id {ident!r}")
            continue
        seen.add(ident)
        rule = item.get("when") or {}
        if not isinstance(rule, dict):
            problems.append(f"{ident}: when must be an object")
            continue
        for key, low, high in (("weekdays", 0, 6), ("months", 1, 12)):
            values = rule.get(key)
            if values is None:
                continue
            if not isinstance(values, list) or any(
                not isinstance(day, int) or not low <= day <= high for day in values
            ):
                problems.append(f"{ident}: when.{key} must be ints {low}..{high}")
        entries.append(item)
    return entries, problems


def availability(entries: list[dict[str, Any]], when: datetime) -> dict[str, Any]:
    """How many entries can appear *today*, and which ones.

    An earlier version flagged "past season" and was pure noise: a beach entry in
    November is not broken, it is simply out of season until May. What matters is
    coverage — if nothing fits today, the widget on the wall shows "keine Idee".
    """
    from app.providers.activities import fits  # one rule set, not two

    today = [str(item["id"]) for item in entries if fits(item, when)]
    return {"available_today": len(today), "ids": today}


def check_links(entries: list[dict[str, Any]], timeout: float = 10.0) -> dict[str, Any]:
    """HEAD (then GET) every entry that has a link. Never raises."""
    import httpx

    results: dict[str, Any] = {}
    with httpx.Client(
        timeout=httpx.Timeout(timeout, connect=5.0),
        headers={"User-Agent": UA},
        follow_redirects=True,
    ) as client:
        for item in entries:
            url = str(item.get("link") or "").strip()
            if not url:
                continue
            status: int | None = None
            error: str | None = None
            try:
                response = client.head(url)
                if response.status_code in (403, 405, 501):  # many sites refuse HEAD
                    response = client.get(url)
                status = response.status_code
            except Exception as exc:  # DNS, TLS, timeout — all "unreachable"
                error = f"{type(exc).__name__}: {exc}"
            results[str(item["id"])] = {
                "url": url,
                "status": status,
                "ok": status is not None and 200 <= status < 400,
                "error": error,
            }
    return results


def build_report(entries: list[dict[str, Any]], problems: list[str],
                 links: dict[str, Any], coverage: dict[str, Any]) -> dict[str, Any]:
    dead = {ident: info for ident, info in links.items() if not info["ok"]}
    return {
        "checked_at": datetime.now().astimezone().replace(microsecond=0).isoformat(),
        "entries": len(entries),
        "problems": problems,
        "coverage": coverage,
        "links_checked": len(links),
        "dead_links": dead,
        "ok": not problems and not dead and coverage.get("available_today", 0) > 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate the free-activity catalog.")
    parser.add_argument("--catalog", default=None, help="path to activities.json")
    parser.add_argument("--offline", action="store_true", help="skip the HTTP link check")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)

    path = catalog_path(args.catalog)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        print(f"catalog not found: {path}", file=sys.stderr)
        return 2

    entries, problems = validate(raw)
    if problems and not entries:
        print("catalog is broken:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 2

    now = datetime.now().astimezone()
    links = {} if args.offline else check_links(entries)
    report = build_report(entries, problems, links, availability(entries, now))

    try:
        (path.parent / "activities-report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    except OSError as exc:  # a read-only mount is not a reason to fail the check
        print(f"could not write the report: {exc}", file=sys.stderr)

    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"{report['entries']} activities, {report['links_checked']} links checked "
              f"({report['checked_at']})")
        for problem in problems:
            print(f"  ! {problem}")
        for ident, info in report["dead_links"].items():
            print(f"  x {ident}: {info['status'] or info['error']} {info['url']}")
        coverage = report["coverage"]
        print(f"  available today: {coverage['available_today']} of {report['entries']}")
        if not coverage["available_today"]:
            print("  ! nothing fits today — the widget would show 'keine Idee'")
        if report["ok"]:
            print("  all good")

    if problems:
        return 2
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
