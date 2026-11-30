"""ÖBB adapter tests — offline, against the recorded response shape.

The fixture is trimmed from a real `StationBoard` answer (Wien Hbf, 2026-11-25)
and keeps the two things that made this adapter hard: the response is
**index-based** (`jnyL[].prodX` → `common.prodL[prodX]`), and the printable line
name is `nameS` ("REX 3"), not `name` ("REX 3 (Zug-Nr. 22751)").
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

TZ = ZoneInfo("Europe/Vienna")

FIXTURE = {
    "common": {
        "prodL": [
            {"name": "REX 3 (Zug-Nr. 22751)", "nameS": "REX 3",
             "prodCtx": {"catOut": "REX     ", "catOutS": "REX", "line": "3", "num": "22751"}},
            {"name": "U1", "nameS": "U1", "prodCtx": {"catOut": "U ", "catOutS": "U", "line": "1"}},
        ],
        "locL": [{"name": "Wien Hbf", "extId": "1290401"}],
    },
    "jnyL": [
        {
            "date": "20261125",
            "prodX": 0,
            "dirTxt": "Wr.Neustadt Hbf",
            "stbStop": {"locX": 0, "dTimeS": "171200", "dTimeR": "171500",
                        "dPltfS": {"txt": "8A-B"}, "dPltfR": {"txt": "8A-B"},
                        "dProgType": "PROGNOSED"},
        },
        {
            "date": "20261125",
            "prodX": 1,
            "dirTxt": "Leopoldau",
            "stbStop": {"locX": 0, "dTimeS": "170800", "dPltfS": {"txt": "1"}},
        },
        {  # the past: must be dropped
            "date": "20261125",
            "prodX": 1,
            "dirTxt": "Oberlaa",
            "stbStop": {"locX": 0, "dTimeS": "070000", "dPltfS": {"txt": "2"}},
        },
    ],
}


def test_parse_resolves_indices_and_realtime():
    from app.sources.oebb_hafas import OebbHafas

    now = dt.datetime(2026, 11, 25, 17, 0, tzinfo=TZ)
    deps = OebbHafas._parse(FIXTURE, "oebb", now, horizon_min=120)

    assert [d.line for d in deps] == ["U1", "REX 3"]          # sorted, past dropped
    rex = deps[1]
    assert rex.towards == "Wr.Neustadt Hbf"
    assert rex.when.hour == 17 and rex.when.minute == 15      # realtime wins
    assert rex.is_realtime is True
    assert rex.platform == "8A-B"
    assert rex.mode == "train"

    u1 = deps[0]
    assert u1.when.minute == 8                                # planned time only
    assert u1.is_realtime is False
    assert u1.mode == "metro"


def test_parse_respects_the_horizon():
    from app.sources.oebb_hafas import OebbHafas

    now = dt.datetime(2026, 11, 25, 17, 0, tzinfo=TZ)
    deps = OebbHafas._parse(FIXTURE, "oebb", now, horizon_min=10)
    # 17:08 is inside 10 minutes, 17:15 is not
    assert [d.line for d in deps] == ["U1"]
    assert OebbHafas._parse(FIXTURE, "oebb", now, horizon_min=5) == []


def test_line_naming_prefers_the_short_form():
    """`name` carries the course number in parentheses; a board must not print it."""
    from app.sources.oebb_hafas import OebbHafas

    now = dt.datetime(2026, 11, 25, 17, 0, tzinfo=TZ)
    deps = OebbHafas._parse(FIXTURE, "oebb", now, horizon_min=120)
    assert all("Zug-Nr" not in d.line for d in deps)


def test_registry_knows_the_kind():
    from app.sources.base import Source
    from app.sources.registry import build

    adapter = build(Source(id="oebb", kind="oebb_hafas", options={}, label="ÖBB"))
    assert adapter.source.id == "oebb"
    assert adapter.health()["endpoint"].endswith("mgate.exe")


def test_unknown_kind_still_fails_loudly():
    from app.sources.base import Source
    from app.sources.registry import build

    with pytest.raises(ValueError):
        build(Source(id="x", kind="nope", options={}, label="x"))


def test_public_stops_endpoint_is_wired(client, monkeypatch):
    """Regression: a stray decorator once bound /api/stops to the rate-limit
    helper, so the endpoint answered `null` with a 200."""
    from app import runtime as rt
    from app.sources.base import StopRef

    class Stub:
        def search_stops(self, query, limit=12):
            return [StopRef(source_id="wl", stop_id="1", name="Testplatz")]

    monkeypatch.setitem(rt.runtime.adapters, "wl", Stub())
    response = client.get("/api/stops", params={"q": "Tes", "source": "wl"})
    assert response.status_code == 200
    assert response.json()["stops"][0]["name"] == "Testplatz"


def test_stop_search_is_cached_per_query(monkeypatch):
    """Typing hits LocMatch, so the same prefix must not reach the gate twice."""
    from app.sources.base import Source
    from app.sources.oebb_hafas import OebbHafas

    adapter = OebbHafas(Source(id="oebb", kind="oebb_hafas", label="ÖBB", options={}))
    calls: list[list[dict]] = []

    def fake_call(services):
        calls.append(services)
        return [{"res": {"match": {"locL": [
            {"name": "Wien Hbf", "extId": "1290401"},
            {"name": "Wien Mitte", "extId": "1290402"},
        ]}}}]

    monkeypatch.setattr(adapter, "_call", fake_call)

    first = adapter.search_stops("wien")
    second = adapter.search_stops("WIEN")  # casefold: the same key
    assert [s.name for s in first] == ["Wien Hbf", "Wien Mitte"]
    assert second == first
    assert len(calls) == 1

    adapter.search_stops("linz")
    assert len(calls) == 2


def test_stop_search_failure_is_empty_not_an_exception(monkeypatch):
    from app.sources.base import Source, SourceError
    from app.sources.oebb_hafas import OebbHafas

    adapter = OebbHafas(Source(id="oebb", kind="oebb_hafas", label="ÖBB", options={}))

    def boom(_services):
        raise SourceError("oebb", "gate down")

    monkeypatch.setattr(adapter, "_call", boom)
    assert adapter.search_stops("wien") == []
