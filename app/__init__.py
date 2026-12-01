"""Perron — departure board backend.

Layout:
    app/sources/    one adapter per data network, all returning Departure
    app/i18n/       message catalogs (en, de)
    app/tools/      CLI helpers (live probe, stop sync)
"""

from app.version import VERSION as __version__  # noqa: F401
