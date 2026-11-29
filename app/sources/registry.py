"""Build adapters from configuration. One entry per adapter kind."""

from __future__ import annotations

import logging
from collections.abc import Callable

from app.sources.base import Source, SourceAdapter
from app.sources.oebb_hafas import OebbHafas
from app.sources.salzburg_svv import SalzburgSvv
from app.sources.wienerlinien_ogd import WienerLinienOgd

log = logging.getLogger(__name__)

_FACTORIES: dict[str, Callable[[Source], SourceAdapter]] = {
    WienerLinienOgd.kind: WienerLinienOgd,
    # Salzburg buses/trams via the HAFAS HAMM gate (reverse engineered, see the
    # module docstring for the envelope and the two enum traps)
    SalzburgSvv.kind: SalzburgSvv,
    # ÖBB / Scotty: all Austrian rail+bus, via the OEBB.1 StationBoard schema
    # (TripSearch is still unsolved — see the module docstring)
    OebbHafas.kind: OebbHafas,
    # "gtfs_svv":    GtfsSvv,     <- fallback path, docs/DATA_SOURCES.md S4
}


def build(source: Source) -> SourceAdapter:
    try:
        factory = _FACTORIES[source.kind]
    except KeyError:
        known = sorted(_FACTORIES)
        raise ValueError(f"unknown source kind {source.kind!r}; known: {known}") from None
    log.info("building source %s (kind=%s)", source.id, source.kind)
    return factory(source)


def build_all(sources: list[Source]) -> dict[str, SourceAdapter]:
    return {s.id: build(s) for s in sources}
