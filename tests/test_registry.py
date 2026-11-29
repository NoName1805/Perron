"""Registry: extension seam is safe — unknown kinds fail loudly, never silently."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.sources.base import Source
from app.sources.registry import _FACTORIES, build

REPO = Path(__file__).resolve().parent.parent


def _source(kind: str) -> Source:
    return Source(id="x", kind=kind, label="x", options={})


def test_known_kind_builds() -> None:
    adapter = build(_source("wienerlinien_ogd"))
    assert adapter.kind == "wienerlinien_ogd"
    adapter.close()


def test_unknown_kind_raises_with_known_list() -> None:
    with pytest.raises(ValueError) as exc:
        build(_source("does_not_exist"))
    message = str(exc.value)
    assert "does_not_exist" in message
    # the message must name the alternatives, otherwise debugging is guesswork
    for kind in _FACTORIES:
        assert kind in message


def test_repo_sources_json_only_uses_registered_kinds() -> None:
    """Guards against a config typo silently blanking a board.

    `Runtime.load()` skips unknown kinds on purpose (so one bad entry cannot
    take the app down), which means a typo would only show up as a warning in
    /health. This test turns that into a red build instead.
    """
    path = REPO / "data" / "sources.json"
    if not path.exists():
        pytest.skip("no deployment config in this checkout")
    data = json.loads(path.read_text(encoding="utf-8"))
    sources = data.get("sources") if isinstance(data, dict) else data
    unknown = [s["kind"] for s in sources if s["kind"] not in _FACTORIES]
    assert not unknown, f"unregistered source kinds in data/sources.json: {unknown}"


def test_shipped_sources_are_the_ones_we_support() -> None:
    """Scope guard: Wien (OGD) + Salzburg (HAFAS) ship; ÖBB does not yet.

    It used to assert "exactly one source" while SVV was v2. Now that the SVV
    adapter exists, the guard is about *intent*: a new network must be a
    deliberate change here too, not a stray line in `sources.json`.
    """
    path = REPO / "data" / "sources.json"
    if not path.exists():
        pytest.skip("no deployment config in this checkout")
    data = json.loads(path.read_text(encoding="utf-8"))
    sources = data.get("sources") if isinstance(data, dict) else data
    kinds = {s["kind"] for s in sources}
    assert kinds == {"wienerlinien_ogd", "salzburg_svv"}, (
        "shipped sources changed; update docs/EXTENDING.md and this test together"
    )
    assert "hafas_oebb" not in kinds, "ÖBB is still open — see docs/EXTENDING.md"
