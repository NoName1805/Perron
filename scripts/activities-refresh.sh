#!/usr/bin/env bash
# Weekly-ish maintenance for the free-activity catalog.
#
#   scripts/activities-refresh.sh              # check links + draft 3 candidates
#   DRAFT=0 scripts/activities-refresh.sh      # only check, no LLM
#   COUNT=5 scripts/activities-refresh.sh
#
# Two halves, deliberately different in what they are allowed to do:
#
#   1. **the check runs unattended** — `app/tools/check_activities.py` validates the
#      catalog and every link. Dead links are facts, so nobody has to approve them.
#   2. **new content is only *drafted*** — the model writes proposals into
#      `data/activities-candidates.json`, never into the live catalog. A free-activity
#      list shown on a wall is a factual claim ("the museum is free"), and a model
#      that invents an opening time is exactly the failure this project is trying not
#      to have. Promotion is one explicit command: `app/tools/promote_activities.py`.
set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO" || exit 1
LOGDIR="$REPO/loop-logs"
mkdir -p "$LOGDIR"
LOG="$LOGDIR/activities-$(date +%Y%m%d-%H%M).log"
PY="$REPO/.venv/bin/python"
MODEL="${MODEL:-deepseek/deepseek-v4.1-flash}"
COUNT="${COUNT:-3}"
DRAFT="${DRAFT:-1}"
CLAUDE_BIN="${CLAUDE_BIN:-$(command -v claude-or || true)}"
[ -x "$CLAUDE_BIN" ] || CLAUDE_BIN="$HOME/.local/bin/claude-or"

say() { printf '%s\n' "$*" | tee -a "$LOG"; }

say "== check $(date '+%F %T')"
"$PY" -m app.tools.check_activities 2>&1 | tee -a "$LOG"
check_rc=${PIPESTATUS[0]}
say "check exit: $check_rc (0 ok, 1 dead link, 2 broken catalog)"

if [ "$DRAFT" = "0" ]; then
    exit "$check_rc"
fi
if [ ! -x "$CLAUDE_BIN" ]; then
    say "no claude-or — skipping the draft half (check only)"
    exit "$check_rc"
fi

existing="$("$PY" - <<'PY'
import json, pathlib
data = json.loads(pathlib.Path("data/activities.json").read_text(encoding="utf-8"))
print("\n".join(f'- {a["id"]}: {a["title"]} ({a["area"]})' for a in data["activities"]))
PY
)"

prompt="$(cat <<PROMPT
You maintain a list of FREE, recurring, group-friendly activities in Vienna for an
e-paper board (data/activities.json). Propose exactly $COUNT NEW entries.

Already in the list — do not repeat these, and do not propose variations of them:
$existing

Rules, all of them hard:
- FREE. No activity that normally costs money, no "free with a ticket".
- RECURRING, not an event: a place, a walk, a free permanent museum, a market day,
  a free viewing area. Nothing that expires next week.
- GROUP-FRIENDLY: something 2-6 people can do together.
- True and checkable. Do not invent opening hours, prices, addresses or URLs.
  Omit "link" entirely unless you are certain the exact URL exists.
- German, one sentence of detail (max ~120 chars), "area" like "1020, Augarten".
- "when": {"weekdays": [0-6] (0=Monday) and/or "months": [1-12]}; {} = always.
- "tags": 2-3 lowercase German words, e.g. ["park","draußen"].

Answer with JSON only, no prose, no code fence:

{"activities":[{"id":"slug-mit-strichen","title":"…","detail":"…","area":"…","tags":["…"],"when":{}}]}
PROMPT
)"

say "== drafting $COUNT candidates with $MODEL"
"$CLAUDE_BIN" -p --model "$MODEL" --dangerously-skip-permissions "$prompt" \
    >"$LOGDIR/activities-draft-$(date +%Y%m%d-%H%M).raw" 2>>"$LOG"

# Validate whatever came back and keep only usable, non-duplicate proposals.
"$PY" - "$COUNT" <<'PY' 2>&1 | tee -a "$LOG"
import json, pathlib, re, sys, unicodedata
from datetime import datetime

count = int(sys.argv[1])
raw_dir = pathlib.Path("loop-logs")
latest = max(raw_dir.glob("activities-draft-*.raw"), key=lambda p: p.stat().st_mtime, default=None)
if latest is None:
    print("no draft output"); sys.exit(0)
text = latest.read_text(encoding="utf-8", errors="replace")
match = re.search(r"\{.*\}", text, re.S)
if not match:
    print("draft contained no JSON object"); sys.exit(0)
try:
    payload = json.loads(match.group(0))
except json.JSONDecodeError as exc:
    print(f"draft JSON invalid: {exc}"); sys.exit(0)

def fold(value: str) -> str:
    return unicodedata.normalize("NFKD", value.casefold()).encode("ascii", "ignore").decode()

catalog = json.loads(pathlib.Path("data/activities.json").read_text(encoding="utf-8"))
known_ids = {a["id"] for a in catalog["activities"]}
known_titles = {fold(a["title"]) for a in catalog["activities"]}

kept, rejected = [], []
for item in payload.get("activities") or []:
    if not isinstance(item, dict):
        rejected.append(("?", "not an object")); continue
    missing = [k for k in ("id", "title", "detail", "area") if not str(item.get(k) or "").strip()]
    if missing:
        rejected.append((item.get("id", "?"), f"missing {missing}")); continue
    ident = re.sub(r"[^a-z0-9-]+", "-", fold(str(item["id"]))).strip("-")[:40]
    if not ident:
        rejected.append((item.get("id"), "empty id")); continue
    if ident in known_ids:
        rejected.append((ident, "id already in catalog")); continue
    if fold(str(item["title"])) in known_titles:
        rejected.append((ident, "same title already in catalog")); continue
    rule = item.get("when") or {}
    if not isinstance(rule, dict) or any(
        k in rule and (not isinstance(rule[k], list) or not all(isinstance(v, int) for v in rule[k]))
        for k in ("weekdays", "months")
    ):
        rejected.append((ident, "bad when")); continue
    item["id"] = ident
    item["detail"] = str(item["detail"])[:160]
    item["tags"] = [str(t).lower()[:16] for t in (item.get("tags") or [])][:4]
    if item.get("link") and not str(item["link"]).startswith("http"):
        item.pop("link", None)   # a broken field is worse than a missing one
    kept.append(item)
    known_ids.add(ident)
    known_titles.add(fold(str(item["title"])))
    if len(kept) == count:
        break

out = pathlib.Path("data/activities-candidates.json")
out.write_text(json.dumps({
    "proposed_at": datetime.now().astimezone().replace(microsecond=0).isoformat(),
    "note": "Drafted by scripts/activities-refresh.sh. NOT live. Review, then: "
            "python -m app.tools.promote_activities --apply",
    "activities": kept,
}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

print(f"kept {len(kept)} of {len(payload.get('activities') or [])} proposals -> {out}")
for item in kept:
    print(f"  + {item['title']} ({item['area']})")
for ident, why in rejected:
    print(f"  - rejected {ident}: {why}")
PY

say "review data/activities-candidates.json, then: .venv/bin/python -m app.tools.promote_activities --apply"
exit "$check_rc"
