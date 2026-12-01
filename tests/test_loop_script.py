"""The loop's rules are code, so they can be tested without calling a model.

The worker/verifier runs need a model and a network; the parts that decide
whether a task may be committed — backlog parsing, path policy, verdict
parsing — are pure and are pinned here.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = importlib.util.spec_from_file_location("perron_loop", ROOT / "scripts/loop/run.py")
loop = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
sys.modules["perron_loop"] = loop  # dataclasses look the module up while exec'ing
SPEC.loader.exec_module(loop)


def _backlog(tmp_path: Path) -> Path:
    path = tmp_path / "backlog.md"
    path.write_text(
        "# Backlog\n\n"
        "- [x] T1 — done\n"
        "- [ ] T13 — Blueprint theme\n"
        "- [ ] T14 — Noir theme\n"
        "- [!] T15 — blocked: no room\n",
        encoding="utf-8",
    )
    return path


def test_the_first_unchecked_task_is_next(tmp_path):
    assert loop.first_task(_backlog(tmp_path)) == "T13 — Blueprint theme"


def test_ticking_moves_to_the_next_task(tmp_path):
    path = _backlog(tmp_path)

    assert loop.tick_task(path, "T13 — Blueprint theme") is True
    assert loop.first_task(path) == "T14 — Noir theme"
    assert "- [x] T13 — Blueprint theme" in path.read_text(encoding="utf-8")


def test_blocking_keeps_the_reason_on_one_line(tmp_path):
    path = _backlog(tmp_path)

    assert loop.block_task(path, "T13 — Blueprint theme", "verifier: no test\nsecond line")
    text = path.read_text(encoding="utf-8")
    assert "- [!] T13 — Blueprint theme — blockiert: verifier: no test second line" in text
    assert loop.first_task(path) == "T14 — Noir theme"


def test_blocking_a_task_that_is_not_there_is_a_no_op(tmp_path):
    path = _backlog(tmp_path)
    before = path.read_text(encoding="utf-8")
    assert loop.block_task(path, "T99 — missing", "nope") is False
    assert path.read_text(encoding="utf-8") == before


def test_only_app_and_tests_are_allowed():
    assert loop.allowed_paths(["app/render/widgets.py", "tests/test_x.py"])
    assert not loop.allowed_paths(["app/main.py", "docs/AGENT_LOOP.md"])
    assert not loop.allowed_paths(["deploy/install.sh"])


def test_protected_paths_are_refused_even_under_the_allowed_trees():
    assert loop.forbidden_paths(["app/main.py", "tests/test_x.py"]) == []
    assert loop.forbidden_paths(["deploy/install.sh"])
    assert loop.forbidden_paths(["firmware/include/wifi_dev.h"])
    assert loop.forbidden_paths([".gitignore"])
    assert loop.forbidden_paths([".env"])


def test_a_verdict_line_is_found_even_after_prose():
    assert loop.parse_verdict("looks fine\nVERDICT: PASS") == (True, "")
    assert loop.parse_verdict("nope\nVERDICT: REJECT: no test") == (False, "no test")
    assert loop.parse_verdict("verdict: reject: weakened assertion")[0] is False


def test_a_missing_verdict_is_a_reject():
    passed, reason = loop.parse_verdict("I could not decide.")
    assert passed is False and reason == "no VERDICT line"


def test_the_prompts_carry_their_placeholders():
    worker = (ROOT / "scripts/loop/prompts/worker.md").read_text(encoding="utf-8")
    verifier = (ROOT / "scripts/loop/prompts/verifier.md").read_text(encoding="utf-8")
    assert "{{TASK}}" in worker and "{{REPO}}" in worker
    assert "RESULT: done|partial" in worker
    for name in ("{{TASK}}", "{{DIFF}}", "{{GATE}}"):
        assert name in verifier
    assert "VERDICT: PASS" in verifier and "VERDICT: REJECT" in verifier