#!/usr/bin/env python3
"""Perron agent loop — worker, gate, independent verifier, one task at a time.

    scripts/loop/run.py                 # run until the budget or the backlog ends
    scripts/loop/run.py --dry-run       # print what it would do, call no model
    MAX_ITER=3 LOOP_MODEL=provider/model scripts/loop/run.py

Why this exists: `scripts/claude-loop.sh` had the worker grade its own work. A
model that wrote the diff is the worst judge of whether the diff is good, so
this loop adds a **second, fresh run** that sees the task, the diff and the gate
output and answers PASS or REJECT. It also gives every task its own git
worktree, so a bad run cannot poison the next one.

Hard rules, enforced here and not by trust:

* a worker may only touch `app/` and `tests/`;
* the gate is `pytest` + `ruff`, run in the task worktree with that tree first
  on `sys.path`;
* a task needs at least one changed file under `tests/`;
* nothing is committed unless the verifier says PASS;
* the loop never pushes, never deploys, never touches `deploy/`, `firmware/`,
  `migrations/`, `case/`, `.gitignore` or `.env`;
* after two failed attempts the task is marked `[!]` with the reason instead of
  being retried forever.

The loop commits on a review branch (`loop/YYYY-MM-DD`), ticked tasks included.
You merge it in the morning; the loop has no credentials to push anywhere.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PROMPTS = Path(__file__).resolve().parent / "prompts"
DEFAULT_BACKLOG = REPO / "docs" / "UI_BACKLOG.md"
DEFAULT_WORKTREES = REPO.parent / "perron-loop-worktrees"

#: A worker may only touch these trees. Everything else is a reject.
ALLOWED = ("app/", "tests/")

#: Even inside the allowed trees, these are never a worker's business.
FORBIDDEN = re.compile(
    r"(^|/)(deploy|firmware|migrations|case|\.github)(/|$)"
    r"|^\.gitignore$|^\.env$|(^|/)wifi_dev\.h$|(^|/)server_dev\.h$"
    r"|(^|/)\.env\.example$"
)

VERDICT = re.compile(r"VERDICT:\s*(PASS|REJECT)\s*:?\s*(.*)", re.IGNORECASE)


@dataclass
class Result:
    returncode: int
    out: str
    err: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def tail(self, lines: int = 40) -> str:
        text = (self.out + "\n" + self.err).strip().splitlines()
        return "\n".join(text[-lines:])


def run(cmd: list[str], cwd: Path, *, timeout: int | None = None,
        env: dict[str, str] | None = None) -> Result:
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd), text=True, capture_output=True, timeout=timeout,
            env={**os.environ, **(env or {})},
        )
        return Result(proc.returncode, proc.stdout or "", proc.stderr or "")
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        err = exc.stderr if isinstance(exc.stderr, str) else ""
        return Result(124, out or "", (err or "") + f"\n[timed out after {timeout}s]")
    except FileNotFoundError as exc:
        return Result(127, "", str(exc))


def git(*args: str, cwd: Path = REPO, timeout: int = 120) -> Result:
    return run(["git", *args], cwd, timeout=timeout)


# ------------------------------------------------------------------ backlog
def first_task(backlog: Path) -> str | None:
    """The first unchecked task, or None. `[x]` and `[!]` are skipped."""
    if not backlog.exists():
        return None
    for line in backlog.read_text(encoding="utf-8").splitlines():
        if line.startswith("- [ ]"):
            return line[len("- [ ]"):].strip()
    return None


def _replace_line(backlog: Path, task: str, replacement: str) -> bool:
    lines = backlog.read_text(encoding="utf-8").splitlines(keepends=True)
    needle = f"- [ ] {task}"
    for index, line in enumerate(lines):
        if line.rstrip("\n") == needle:
            lines[index] = replacement + ("\n" if line.endswith("\n") else "")
            backlog.write_text("".join(lines), encoding="utf-8")
            return True
    return False


def tick_task(backlog: Path, task: str) -> bool:
    return _replace_line(backlog, task, f"- [x] {task}")


def block_task(backlog: Path, task: str, reason: str) -> bool:
    clean = " ".join(reason.split())[:160]
    return _replace_line(backlog, task, f"- [!] {task} — blockiert: {clean}")


# ------------------------------------------------------------------- safety
def allowed_paths(paths: list[str]) -> bool:
    return all(path.startswith(ALLOWED) for path in paths)


def forbidden_paths(paths: list[str]) -> list[str]:
    return [path for path in paths if FORBIDDEN.search(path)]


def changed_paths(worktree: Path) -> list[str]:
    """Paths the worker touched, including untracked files."""
    result = git("status", "--porcelain", cwd=worktree)
    paths: list[str] = []
    for line in result.out.splitlines():
        if len(line) < 4:
            continue
        path = line[3:].strip()
        if " -> " in path:  # rename: take the destination
            path = path.split(" -> ", 1)[1]
        paths.append(path.strip('"'))
    return paths


def parse_verdict(text: str) -> tuple[bool, str]:
    for line in reversed(text.splitlines()):
        match = VERDICT.search(line)
        if match:
            return match.group(1).upper() == "PASS", match.group(2).strip()
    return False, "no VERDICT line"


# -------------------------------------------------------------------- loop
class Loop:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        self.backlog = Path(args.backlog).resolve()
        try:
            self.backlog_rel = self.backlog.relative_to(REPO)
        except ValueError:
            self.backlog_rel = Path("docs/UI_BACKLOG.md")
        self.worktrees = Path(args.worktrees).resolve()
        self.branch = args.branch or f"loop/{datetime.now():%Y-%m-%d}"
        self.base = args.base
        self.cli = resolve_cli(args.cli)
        self.model = args.model or os.environ.get("LOOP_MODEL", "")
        self.verifier_agent = args.verifier_agent
        self.logs = REPO / "loop-logs"
        self.logs.mkdir(exist_ok=True)
        self.state_path = self.logs / "state.json"
        self.state = self._load_state()
        self.integration = self.worktrees / "integration"
        self.rows: list[dict[str, str]] = []

    # ------------------------------------------------------------- plumbing
    def _load_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return {"attempts": {}}

    def _save_state(self) -> None:
        self.state_path.write_text(json.dumps(self.state, indent=2, ensure_ascii=False))

    def _attempts(self, task: str) -> int:
        return int(self.state["attempts"].get(task, 0))

    def _bump(self, task: str) -> int:
        self.state["attempts"][task] = self._attempts(task) + 1
        self._save_state()
        return self.state["attempts"][task]

    def _child_env(self, worktree: Path) -> dict[str, str]:
        # the worktree's code must win over the editable install in the venv
        return {"PYTHONPATH": str(worktree), "PYTHONDONTWRITEBYTECODE": "1"}

    def prepare(self) -> bool:
        if not (REPO / ".git").exists():
            print("not a git repository")
            return False
        if git("rev-parse", "--verify", "--quiet", self.branch).returncode != 0:
            created = git("branch", self.branch, self.base)
            if not created.ok:
                print(created.err)
                return False
        self.worktrees.mkdir(parents=True, exist_ok=True)
        if not self.integration.exists():
            added = git("worktree", "add", "-q", str(self.integration), self.branch)
            if not added.ok:
                print(added.err)
                return False
        else:
            git("-C", str(self.integration), "checkout", "-q", self.branch)
        # the backlog the loop edits lives on the review branch
        return True

    def _cleanup(self, worktree: Path, branch: str, merged: bool) -> None:
        git("worktree", "remove", "--force", str(worktree))
        if merged:
            git("branch", "-D", branch)
        else:
            git("branch", "-D", branch)

    # --------------------------------------------------------------- phases
    def worker(self, worktree: Path, task: str) -> Result:
        prompt = (PROMPTS / "worker.md").read_text(encoding="utf-8")
        prompt = (prompt.replace("{{TASK}}", task)
                        .replace("{{REPO}}", str(worktree))
                        .replace("{{VENV}}", str(REPO / ".venv")))
        cmd = [self.cli, "run", "--agent", "build", "--auto", "--archived"]
        if self.model:
            cmd += ["--model", self.model]
        cmd.append(prompt)
        return run(cmd, worktree, timeout=self.args.task_timeout,
                   env=self._child_env(worktree))

    def gate(self, worktree: Path) -> Result:
        python = REPO / ".venv" / "bin" / "python"
        ruff = REPO / ".venv" / "bin" / "ruff"
        tests = run([str(python), "-m", "pytest", "-q"], worktree,
                    timeout=self.args.gate_timeout, env=self._child_env(worktree))
        if not tests.ok:
            return tests
        return run([str(ruff), "check", "app", "tests"], worktree, timeout=180,
                   env=self._child_env(worktree))

    def verifier(self, worktree: Path, task: str, gate: Result) -> tuple[bool, str]:
        git("add", "-N", ".", cwd=worktree)
        diff = git("diff", "--no-color", cwd=worktree).out
        git("reset", "-q", cwd=worktree)
        if len(diff) > 60_000:
            diff = diff[:60_000] + "\n[... diff truncated ...]"
        prompt = (PROMPTS / "verifier.md").read_text(encoding="utf-8")
        prompt = (prompt.replace("{{TASK}}", task)
                        .replace("{{DIFF}}", diff or "(empty)")
                        .replace("{{GATE}}", gate.tail(30) or "(no output)"))
        cmd = [self.cli, "run", "--archived"]
        if self.verifier_agent:
            cmd += ["--agent", self.verifier_agent]
        if self.model:
            cmd += ["--model", self.model]
        cmd.append(prompt)
        before = changed_paths(worktree)
        result = run(cmd, worktree, timeout=self.args.verify_timeout,
                     env=self._child_env(worktree))
        after = changed_paths(worktree)
        if after != before:
            return False, "verifier modified the tree"
        if not result.ok:
            return False, f"verifier run failed: {result.tail(3)}"
        return parse_verdict(result.out + "\n" + result.err)

    # ------------------------------------------------------------------ one
    def iterate(self, index: int) -> bool:
        """One task. Returns False when the backlog is exhausted."""
        branch_backlog = self.integration / self.backlog_rel
        task = first_task(branch_backlog)
        if task is None:
            return False
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", task.split("—")[0])[:32].strip("-")
        task_branch = f"{self.branch}-task-{index}-{slug}"
        worktree = self.worktrees / f"task-{index}"
        log = self.logs / f"iter-{index}-{slug}.log"
        started = time.monotonic()
        row = {"n": str(index), "task": task[:80], "result": "", "commit": "-",
               "note": ""}

        def say(text: str) -> None:
            print(f"[{time.strftime('%H:%M:%S')}] {text}", flush=True)
            with log.open("a", encoding="utf-8") as fh:
                fh.write(f"{text}\n")

        say(f"task: {task}")
        added = git("worktree", "add", "-q", "-b", task_branch, str(worktree), self.branch)
        if not added.ok:
            say(f"could not create worktree: {added.err.strip()}")
            row.update(result="error", note="worktree")
            self.rows.append(row)
            return True

        merged = False
        try:
            work = self.worker(worktree, task)
            say(f"worker exit {work.returncode} in {time.monotonic() - started:.0f}s")
            with log.open("a", encoding="utf-8") as fh:
                fh.write("\n--- worker ---\n" + work.tail(60) + "\n")

            paths = changed_paths(worktree)
            if not work.ok and not paths:
                raise RuntimeError(f"worker failed: {work.tail(2)}")
            if not paths:
                raise RuntimeError("no changes")
            blocked = forbidden_paths(paths)
            if blocked:
                raise RuntimeError(f"protected paths: {', '.join(blocked)}")
            if not allowed_paths(paths):
                bad = [p for p in paths if not p.startswith(ALLOWED)]
                raise RuntimeError(f"outside app/ and tests/: {', '.join(bad[:3])}")
            if not any(path.startswith("tests/") for path in paths):
                raise RuntimeError("no test changed")

            gate = self.gate(worktree)
            if not gate.ok:
                raise RuntimeError("gate failed: " + gate.tail(2).replace("\n", " ")[:140])
            say("gate green")

            passed, note = self.verifier(worktree, task, gate)
            say(f"verifier: {'PASS' if passed else 'REJECT'} {note}")
            if not passed:
                raise RuntimeError(f"verifier: {note or 'rejected'}")

            tick_task(worktree / self.backlog_rel, task)
            git("add", "-A", cwd=worktree)
            message = (f"loop: {task}\n\nAutomated by scripts/loop/run.py.\n"
                       f"Gate: pytest + ruff green; verifier: PASS.")
            commit = git("-c", "user.name=perron-loop", "-c", "user.email=loop@localhost",
                         "commit", "-q", "-m", message, cwd=worktree)
            if not commit.ok:
                raise RuntimeError("commit failed: " + commit.err.strip()[:120])
            sha = git("rev-parse", "--short", "HEAD", cwd=worktree).out.strip()

            merged_ok = git("-C", str(self.integration), "merge", "--ff-only", task_branch)
            if not merged_ok.ok:
                raise RuntimeError("merge failed: " + merged_ok.err.strip()[:120])
            merged = True
            row.update(result="committed", commit=sha)
            say(f"committed {sha}")
        except Exception as exc:  # the loop must survive a bad task
            reason = str(exc)
            attempts = self._bump(task)
            say(f"reverted: {reason} (attempt {attempts})")
            row.update(result="reverted", note=reason[:120])
            if attempts >= self.args.max_attempts:
                block_task(self.integration / self.backlog_rel, task, reason)
                git("-C", str(self.integration), "add", "docs/UI_BACKLOG.md")
                git("-C", str(self.integration), "-c", "user.name=perron-loop",
                    "-c", "user.email=loop@localhost", "commit", "-q",
                    "-m", f"loop: block {task.split('—')[0].strip()}\n\n{reason[:200]}")
                row.update(result="blocked", note=reason[:120])
                say("marked blocked")
        finally:
            self._cleanup(worktree, task_branch, merged)
        self.rows.append(row)
        return True

    # ------------------------------------------------------------------ run
    def run_all(self) -> int:
        if self.args.dry_run:
            task = first_task(self.backlog)
            print(f"branch: {self.branch} (base {self.base})")
            print(f"worktrees: {self.worktrees}")
            print(f"backlog: {self.backlog}")
            print(f"next task: {task or '(empty)'}")
            print(f"cli: {self.cli or 'not found'}")
            return 0
        if not self.cli:
            print("opencode CLI not found; set OPENCODE_CLI")
            return 2
        if not self.prepare():
            return 2

        start = time.monotonic()
        for index in range(1, self.args.max_iter + 1):
            if (time.monotonic() - start) / 60 >= self.args.budget_min:
                print("budget reached")
                break
            if not self.iterate(index):
                print("backlog empty")
                break
        self.write_summary()
        return 0

    def write_summary(self) -> None:
        summary = self.logs / "SUMMARY.md"
        with summary.open("w", encoding="utf-8") as fh:
            fh.write(f"# Agent loop — {datetime.now():%Y-%m-%d %H:%M}\n\n")
            fh.write(f"Branch: `{self.branch}` (base `{self.base}`)\n\n")
            fh.write("| # | task | result | commit | note |\n")
            fh.write("| - | ---- | ------ | ------ | ---- |\n")
            for row in self.rows:
                fh.write(f"| {row['n']} | {row['task']} | {row['result']} | "
                         f"`{row['commit']}` | {row['note']} |\n")
            fh.write("\nReview:\n\n```\n")
            fh.write(f"git log --oneline {self.base}..{self.branch}\n")
            fh.write(f"git diff {self.base}..{self.branch}\n")
            fh.write(f"git checkout {self.branch}\n")
            fh.write("```\n")
        print(f"summary: {summary}")


def resolve_cli(explicit: str | None) -> str:
    if explicit:
        return explicit
    if os.environ.get("OPENCODE_CLI"):
        return os.environ["OPENCODE_CLI"]
    found = shutil.which("opencode-cli") or shutil.which("opencode")
    if found:
        return found
    candidates = sorted(
        Path.home().glob(
            ".var/app/ai.opencode.opencode/config/ai.opencode.desktop/cli/*/opencode-cli"
        )
    )
    return str(candidates[-1]) if candidates else ""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backlog", default=str(DEFAULT_BACKLOG))
    parser.add_argument("--worktrees", default=str(DEFAULT_WORKTREES))
    parser.add_argument("--branch", default="")
    parser.add_argument("--base", default=os.environ.get("LOOP_BASE", "main"))
    parser.add_argument("--cli", default=None)
    parser.add_argument("--model", default="")
    parser.add_argument("--verifier-agent", default=os.environ.get("LOOP_VERIFIER_AGENT", "plan"))
    parser.add_argument("--max-iter", type=int, default=int(os.environ.get("MAX_ITER", "6")))
    parser.add_argument("--budget-min", type=int, default=int(os.environ.get("BUDGET_MIN", "240")))
    parser.add_argument("--max-attempts", type=int, default=2)
    parser.add_argument("--task-timeout", type=int,
                        default=int(os.environ.get("TASK_TIMEOUT", "1800")))
    parser.add_argument("--verify-timeout", type=int,
                        default=int(os.environ.get("VERIFY_TIMEOUT", "600")))
    parser.add_argument("--gate-timeout", type=int,
                        default=int(os.environ.get("GATE_TIMEOUT", "600")))
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.dry_run:
        return Loop(args).run_all()
    return Loop(args).run_all()


if __name__ == "__main__":
    sys.exit(main())