#!/usr/bin/env bash
# Superseded by scripts/loop/run.py (worker + independent verifier + worktrees).
# Kept for reference: this version lets the worker grade its own diff.
#
# Overnight improvement loop — one backlog task at a time, verified before commit.
#
#   scripts/claude-loop.sh                 # 10 tasks, then stop
#   MAX_ITER=20 BUDGET_MIN=480 scripts/claude-loop.sh
#
# Why it is built this way (each guard exists because of a failure mode):
#
#   * **git branch `chatbox/ui-loop`** — master stays exactly as it was, so the
#     board's working state can never be broken by an agent at 03:00.
#   * **the test suite is the gate.** A commit happens only when
#     `pytest -q` is green *and* the iteration added at least one test, because
#     "it compiles" is not "it is better". Otherwise everything is reverted.
#   * **a path filter** — a diff touching `deploy/`, `firmware/`, `migrations/`,
#     `case/` or `.gitignore` is thrown away even if the tests pass. Those are the
#     things a UI agent has no business editing, and one of them is a live
#     deployment.
#   * **time and iteration caps** — it stops on its own; nothing runs unattended
#     past the budget.
#   * **one task per iteration** — small diffs make the revert cheap and the log
#     readable in the morning.
#
# The log per iteration is loop-logs/iter-<n>-<task>.log and the summary at the
# end is loop-logs/SUMMARY.md.

set -uo pipefail

REPO="$(cd "$(dirname "$0")/.." && pwd)"
BACKLOG="$REPO/docs/UI_BACKLOG.md"
LOGDIR="$REPO/loop-logs"
BRANCH="chatbox/ui-loop"
MAX_ITER="${MAX_ITER:-10}"
BUDGET_MIN="${BUDGET_MIN:-420}"
MODEL="${MODEL:-deepseek/deepseek-v4.1-flash}"
PROTECTED='^(deploy/|firmware/|migrations/|case/|\.gitignore)'

cd "$REPO" || exit 1
mkdir -p "$LOGDIR"
START=$SECONDS

say() { printf '%s %s\n' "$(date +%H:%M:%S)" "$*" | tee -a "$LOGDIR/run.log"; }

# under systemd-run the PATH is not a login shell's, so resolve explicitly
CLAUDE_BIN="${CLAUDE_BIN:-$(command -v claude-or || true)}"
[ -x "$CLAUDE_BIN" ] || CLAUDE_BIN="$HOME/.local/bin/claude-or"
[ -x "$CLAUDE_BIN" ] || { say "claude-or not found (looked in PATH and ~/.local/bin)"; exit 1; }
export PATH="$PATH:$HOME/.local/bin"

git rev-parse --is-inside-work-tree >/dev/null 2>&1 || { say "not a git repo"; exit 1; }
git checkout -q "$BRANCH" 2>/dev/null || git checkout -q -b "$BRANCH"
say "branch $(git branch --show-current), model $MODEL, max $MAX_ITER iterations, budget ${BUDGET_MIN}min"

{
  echo "# Overnight UI loop — $(date '+%Y-%m-%d %H:%M')"
  echo
  echo "| # | task | result | commit |"
  echo "| - | ---- | ------ | ------ |"
} > "$LOGDIR/SUMMARY.md"

for ((i = 1; i <= MAX_ITER; i++)); do
  if (( (SECONDS - START) / 60 >= BUDGET_MIN )); then
    say "budget reached after $((i - 1)) iterations — stopping"
    break
  fi

  line="$(grep -m1 '^- \[ \]' "$BACKLOG" || true)"
  [ -z "$line" ] && { say "backlog is empty — stopping"; break; }

  task="$(printf '%s' "$line" | sed -e 's/^- \[ \] //')"
  slug="$(printf '%s' "$task" | sed -e 's/^\(T[0-9]*\).*/\1/' | tr -c 'A-Za-z0-9._-' '_' | cut -c1-24)"
  log="$LOGDIR/iter-${i}-${slug}.log"
  say "iteration $i: $slug"

  tests_before="$(grep -rc '^def test_' "$REPO/tests" 2>/dev/null | awk -F: '{s+=$2} END {print s+0}')"

  prompt="$(cat <<PROMPT
You are improving the web UI of Perron, a self-hosted e-paper departure board.
Work in $REPO. Read docs/UI_BACKLOG.md and implement exactly this one task:

    $task

Hard rules:
- Only files under app/ and tests/ may be modified. Never touch deploy/, firmware/,
  migrations/, case/ or .gitignore.
- No new dependencies. No framework: the UI is Jinja2 + HTMX + plain CSS/JS.
- User-visible strings in German, code comments in English.
- Add or extend a test in tests/ that fails without your change.
- Finish by running: .venv/bin/python -m pytest -q   and make it pass.
- Keep the diff small and focused. If the task is not achievable in one focused
  change, do the most valuable half and say so in one line at the end.
Print a final line: RESULT: done|partial — one sentence.
PROMPT
)"

  timeout 1800 "$CLAUDE_BIN" -p --model "$MODEL" --dangerously-skip-permissions \
      "$prompt" >"$log" 2>&1
  rc=$?

  tests_after="$(grep -rc '^def test_' "$REPO/tests" 2>/dev/null | awk -F: '{s+=$2} END {print s+0}')"
  touched="$(git status --porcelain | awk '{print $2}' | tr '\n' ' ')"
  protected_hit="$(git status --porcelain | awk '{print $2}' | grep -E "$PROTECTED" | tr '\n' ' ')"

  result="reverted"
  commit="-"

  if [ -n "$protected_hit" ]; then
    say "  impossible: touched protected paths ($protected_hit) — reverting"
  elif [ -z "$touched" ]; then
    say "  no changes produced"
    result="no-op"
  elif (( tests_after <= tests_before )); then
    say "  no new test ($tests_before -> $tests_after) — reverting"
  elif .venv/bin/python -m pytest -q >>"$log" 2>&1; then
    git add -A
    if git commit -q -m "ui: ${task}

Automated by scripts/claude-loop.sh (model: $MODEL).
Tests: $tests_before -> $tests_after." ; then
      commit="$(git rev-parse --short HEAD)"
      result="committed"
      say "  committed $commit"
      # tick the first unchecked task (python, so the pattern cannot mangle the file)
      .venv/bin/python - "$BACKLOG" <<'TICK'
import sys, pathlib
path = pathlib.Path(sys.argv[1])
lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
for index, line in enumerate(lines):
    if line.startswith("- [ ]"):
        lines[index] = line.replace("- [ ]", "- [x]", 1)
        break
path.write_text("".join(lines), encoding="utf-8")
TICK
      git add docs/UI_BACKLOG.md && git commit -q --amend --no-edit
    else
      say "  commit failed — reverting"
      git reset -q HEAD~1 2>/dev/null || true
      git checkout -- . && git clean -qfd app tests
      result="revert"
    fi
  else
    say "  tests failed — reverting"
    git checkout -- . 2>/dev/null
    git clean -qfd app tests 2>/dev/null
    result="revert"
  fi

  echo "| $i | ${task:0:60} | $result | \`$commit\` |" >> "$LOGDIR/SUMMARY.md"
done

say "done: $(( (SECONDS - START) / 60 )) min"
{
  echo
  echo "Branch: \`$BRANCH\`. Review with: \`git log --oneline master..$BRANCH\`"
  echo "Undo one commit: \`git revert <sha>\`. Drop everything: \`git checkout master && git branch -D $BRANCH\`"
} >> "$LOGDIR/SUMMARY.md"
