# The agent loop

One task at a time, from `docs/UI_BACKLOG.md`, with a worker, a gate and an
**independent verifier**. It exists because the earlier loop
(`scripts/claude-loop.sh`) let the model that wrote a diff decide whether the
diff was good; a second, fresh run is what turns that into a review.

```
backlog ──▶ worker (worktree) ──▶ gate ──▶ verifier ──▶ commit on loop/<date>
                    │                          │
                    └──── revert ◀── REJECT ───┘
```

## Roles

| role | what it does | may write |
| --- | --- | --- |
| worker | implements exactly one backlog task, test first | `app/`, `tests/` only |
| gate | `pytest -q` and `ruff check app tests` in the task worktree | — |
| verifier | fresh run, reads the task + diff + gate output, answers PASS/REJECT | nothing (read-only agent) |
| loop | creates worktrees, enforces paths, commits on PASS, ticks/blocks the task | `docs/UI_BACKLOG.md` |

## Run it

```bash
.venv/bin/python scripts/loop/run.py --dry-run     # what it would pick, no model
.venv/bin/python scripts/loop/run.py               # up to 6 tasks / 4 hours
MAX_ITER=2 BUDGET_MIN=90 .venv/bin/python scripts/loop/run.py
```

Environment:

| variable | default | meaning |
| --- | --- | --- |
| `MAX_ITER` | `6` | tasks per run |
| `BUDGET_MIN` | `240` | wall-clock budget |
| `LOOP_MODEL` | CLI default | `provider/model`, e.g. `openrouter/deepseek/deepseek-v4.1-flash` |
| `LOOP_BASE` | `main` | branch the review branch is cut from |
| `LOOP_VERIFIER_AGENT` | `plan` | read-only agent for the verifier; empty = none |
| `OPENCODE_CLI` | auto | path to `opencode-cli` |
| `TASK_TIMEOUT` | `1800` | seconds per worker run |
| `VERIFY_TIMEOUT` | `600` | seconds per verifier run |

The loop creates:

* `loop/<date>` — the review branch (integration worktree, outside the repo);
* `../perron-loop-worktrees/task-N` — one worktree per task, removed afterwards;
* `loop-logs/iter-N-*.log` — worker/verifier output per task;
* `loop-logs/SUMMARY.md` — the morning report (task, result, commit, reason);
* `loop-logs/state.json` — attempt counts.

## Safety rules (enforced in code)

* a worker's diff may only touch `app/` and `tests/`; anything else reverts the
  iteration;
* `deploy/`, `firmware/`, `migrations/`, `case/`, `.gitignore`, `.env` and the
  device Wi-Fi headers are refused even if a worker tries;
* a task must change at least one file under `tests/`;
* the verifier runs after the gate and can reject a green diff; if it modifies
  the tree, that is an automatic reject;
* two failed attempts mark the task `- [!] … — blockiert: reason`, so the loop
  never spins on the same idea;
* **the loop never pushes, never deploys, never touches `main`.** It leaves a
  review branch; a human merges it.

## Schedule it

A user timer is enough; no daemon, no service:

```ini
# ~/.config/systemd/user/perron-loop.service
[Service]
Type=oneshot
WorkingDirectory=/home/klol/Documents/AI/Perron
ExecStart=/home/klol/Documents/AI/Perron/.venv/bin/python scripts/loop/run.py
Environment=MAX_ITER=4 BUDGET_MIN=180
```

```ini
# ~/.config/systemd/user/perron-loop.timer
[Timer]
OnCalendar=*-*-* 02:00
Persistent=true

[Install]
WantedBy=timers.target
```

`systemctl --user enable --now perron-loop.timer`. Logs: `journalctl --user -u
perron-loop` plus the loop's own `loop-logs/`.

## What belongs in the backlog

Good tasks are small, testable and have a mechanical acceptance criterion:
a widget, a theme, an endpoint with a test, a copy fix, a coverage gap. Bad
tasks need taste, a human decision, hardware, or a credential — those must not
be queued. Never queue deploys, firmware changes, migrations or anything that
touches secrets.

## Morning review

```bash
git log --oneline main..loop/2026-12-01
git diff main..loop/2026-12-01
```

Merge the commits you trust; `git revert <sha>` undoes one. If the branch is
noise, `git branch -D loop/2026-12-01` and the worktrees are already gone.