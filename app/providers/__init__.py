"""Data providers that are not transit adapters: weather and markets.

Adapters in `app/sources` answer one question — "departures at this stop" — and
own the fair-use budgets of the transit networks. Everything else a widget needs
(a temperature, a share price) lives here: one module per upstream, **keyless**
wherever possible so a fresh install needs no accounts at all.

Both providers go through the same `TTLCache`, which gives them single-flight and
stale-serving: a dead upstream degrades to the last value instead of a blank cell.
"""
