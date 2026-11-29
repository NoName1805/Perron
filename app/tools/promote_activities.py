"""Promote drafted activity candidates into the live catalog.

    python -m app.tools.promote_activities            # show what would happen
    python -m app.tools.promote_activities --apply     # write, with a backup

Why a separate, explicit step: `scripts/activities-refresh.sh` lets a model
*draft* new entries, and a board on a wall turns those drafts into factual claims
("this museum is free"). The check in `check_activities.py` catches structural
mistakes and dead links; only a human can catch "the opening hours are wrong".
So this command exists to be run by that human, on purpose.

Backups: the catalog is copied to `activities.json.bak-YYYYmmdd-HHMMSS` before it
is rewritten, and entries are appended in order, so a bad promotion is one small
edit away from being undone.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

from app.tools.check_activities import catalog_path, validate


def fold(value: str) -> str:
    return unicodedata.normalize("NFKD", str(value).casefold()).encode("ascii", "ignore").decode()


def candidates_path(catalog: Path, explicit: str | None = None) -> Path:
    return Path(explicit) if explicit else catalog.parent / "activities-candidates.json"


def merge(
    catalog: dict[str, Any], candidates: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    """Append candidates that are new. Returns (new_activities, rejected)."""
    existing = list(catalog.get("activities") or [])
    ids = {str(item.get("id")) for item in existing}
    titles = {fold(item.get("title", "")) for item in existing}
    added: list[dict[str, Any]] = []
    rejected: list[tuple[str, str]] = []
    for item in candidates:
        ident = str(item.get("id") or "").strip()
        title = str(item.get("title") or "").strip()
        if not ident or not title:
            rejected.append((ident or "?", "missing id or title"))
            continue
        if ident in ids:
            rejected.append((ident, "id already present"))
            continue
        if fold(title) in titles:
            rejected.append((ident, "title already present"))
            continue
        ids.add(ident)
        titles.add(fold(title))
        added.append(item)
    return added, rejected


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Merge drafted activities into the catalog.")
    parser.add_argument("--catalog", default=None)
    parser.add_argument("--candidates", default=None)
    parser.add_argument("--apply", action="store_true", help="write the catalog (default: dry run)")
    args = parser.parse_args(argv)

    catalog_file = catalog_path(args.catalog)
    cand_file = candidates_path(catalog_file, args.candidates)
    if not cand_file.exists():
        print(f"no candidates at {cand_file} — run scripts/activities-refresh.sh first")
        return 2

    catalog = json.loads(catalog_file.read_text(encoding="utf-8"))
    payload = json.loads(cand_file.read_text(encoding="utf-8"))
    candidates = payload.get("activities") or []

    # validate the candidates with the same rules as the catalog
    scratch = json.dumps({"activities": candidates}, ensure_ascii=False)
    valid, problems = validate(scratch)
    for problem in problems:
        print(f"  ! candidate problem: {problem}")

    added, rejected = merge(catalog, valid)
    for ident, why in rejected:
        print(f"  - skipped {ident}: {why}")

    if not added:
        print("nothing to add")
        return 0

    print(f"{len(added)} new activit{'y' if len(added) == 1 else 'ies'}:")
    for item in added:
        print(f"  + {item['title']} — {item['area']}")

    if not args.apply:
        print("\ndry run. Write with: python -m app.tools.promote_activities --apply")
        return 0

    backup = catalog_file.with_name(
        f"{catalog_file.name}.bak-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    )
    shutil.copy2(catalog_file, backup)
    catalog["activities"] = list(catalog.get("activities") or []) + added
    catalog_file.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    print(f"wrote {catalog_file} (+{len(added)}), backup at {backup.name}")
    print("the board picks it up on its next render; no restart needed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
