"""The maintenance half of the activity catalog: validation, promotion, coverage.

These are the pieces that let the list be *maintained* (a weekly check, a drafting
step, an explicit promotion) instead of written once and slowly rotting. They are
tested offline — the link check is the only part that touches the network and it is
exercised with a stub.
"""

from __future__ import annotations

import datetime as dt
import json

import pytest


def _entry(**over):
    base = {"id": "test-entry", "title": "Test", "detail": "Etwas.", "area": "1010, Test",
            "tags": ["park"], "when": {}}
    base.update(over)
    return base


# --------------------------------------------------------------------- validate
def test_validate_accepts_a_good_catalog():
    from app.tools.check_activities import validate

    entries, problems = validate(json.dumps({"activities": [_entry()]}))
    assert problems == []
    assert len(entries) == 1


@pytest.mark.parametrize("payload,needle", [
    ("not json", "invalid JSON"),
    (json.dumps({}), "no activities[] list"),
    (json.dumps({"activities": []}), "no activities[] list"),
    (json.dumps({"activities": [{"id": "x"}]}), "missing"),
    (json.dumps({"activities": [_entry(), _entry()]}), "duplicate id"),
    (json.dumps({"activities": [_entry(when={"weekdays": [9]})]}), "weekdays"),
    (json.dumps({"activities": [_entry(when={"months": [13]})]}), "months"),
])
def test_validate_rejects(payload, needle):
    from app.tools.check_activities import validate

    _, problems = validate(payload)
    assert any(needle in problem for problem in problems), problems


# ------------------------------------------------------------------------ merge
def test_merge_skips_duplicates_and_appends_the_rest():
    from app.tools.promote_activities import merge

    catalog = {"activities": [_entry(id="a", title="Augarten")]}
    added, rejected = merge(catalog, [
        _entry(id="a", title="Etwas anderes"),
        _entry(id="b", title="augarten"),          # same title, folded
        _entry(id="c", title="Neuer Park"),
    ])
    assert [item["id"] for item in added] == ["c"]
    assert {why for _, why in rejected} == {"id already present", "title already present"}


def test_promote_is_a_dry_run_by_default(tmp_path, capsys):
    from app.tools.promote_activities import main

    catalog = tmp_path / "activities.json"
    catalog.write_text(json.dumps({"activities": [_entry(id="a")]}), encoding="utf-8")
    (tmp_path / "activities-candidates.json").write_text(
        json.dumps({"activities": [_entry(id="b", title="B")]}), encoding="utf-8")

    assert main(["--catalog", str(catalog)]) == 0
    assert len(json.loads(catalog.read_text())["activities"]) == 1
    assert "dry run" in capsys.readouterr().out


def test_promote_applies_with_a_backup(tmp_path):
    from app.tools.promote_activities import main

    catalog = tmp_path / "activities.json"
    catalog.write_text(json.dumps({"activities": [_entry(id="a")]}), encoding="utf-8")
    (tmp_path / "activities-candidates.json").write_text(
        json.dumps({"activities": [_entry(id="b", title="B")]}), encoding="utf-8")

    assert main(["--catalog", str(catalog), "--apply"]) == 0
    data = json.loads(catalog.read_text())
    assert [item["id"] for item in data["activities"]] == ["a", "b"]
    assert list(tmp_path.glob("activities.json.bak-*")), "a backup must exist"


def test_promote_without_candidates_explains_itself(tmp_path, capsys):
    from app.tools.promote_activities import main

    catalog = tmp_path / "activities.json"
    catalog.write_text(json.dumps({"activities": [_entry()]}), encoding="utf-8")
    assert main(["--catalog", str(catalog)]) == 2
    assert "refresh.sh" in capsys.readouterr().out


# ------------------------------------------------------------------- coverage
def test_availability_counts_todays_entries():
    from app.tools.check_activities import availability

    monday = dt.datetime(2026, 11, 23, 12)     # weekday 0
    entries = [
        _entry(id="always"),
        _entry(id="weekend", when={"weekdays": [5, 6]}),
        _entry(id="summer", when={"months": [6, 7]}),
    ]
    report = availability(entries, monday)
    assert report["available_today"] == 1
    assert report["ids"] == ["always"]


def test_link_check_flags_dead_entries(monkeypatch):
    from app.tools import check_activities

    class FakeResponse:
        def __init__(self, status):
            self.status_code = status

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def head(self, url):
            return FakeResponse(404 if "dead" in url else 200)

        def get(self, url):
            return FakeResponse(200)

    monkeypatch.setattr("httpx.Client", FakeClient)
    result = check_activities.check_links([
        _entry(id="good", link="https://example.com/ok"),
        _entry(id="bad", link="https://example.com/dead"),
        _entry(id="nolink"),
    ])
    assert result["good"]["ok"] is True
    assert result["bad"]["ok"] is False
    assert "nolink" not in result


# --------------------------------------------------------------- the real list
def test_live_catalog_passes_its_own_check():
    """The shipped catalog must satisfy the rules the weekly timer enforces."""
    from app.tools.check_activities import availability, catalog_path, validate

    raw = catalog_path().read_text(encoding="utf-8")
    entries, problems = validate(raw)
    assert problems == []
    assert len(entries) >= 20
    coverage = availability(entries, dt.datetime.now().astimezone())
    assert coverage["available_today"] > 0
