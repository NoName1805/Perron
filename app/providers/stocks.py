"""Share prices without an API key — Yahoo Finance chart endpoint.

Every "free" quote API grew a key or a paywall (Stooq's CSV endpoint now 404s,
IEX Cloud is gone), but the chart JSON the Yahoo web app itself uses is open and
answers a single symbol with everything a board wants. It is **best effort**: the
edge rate-limits per IP (429) on bursts, so calls are spaced, retried with
backoff, cached for 10 min and served stale for up to 12 h. A board that cannot
reach it shows the last price it knew, not an error:

    https://query1.finance.yahoo.com/v8/finance/chart/AAPL?range=1d&interval=1d
    -> chart.result[0].meta.regularMarketPrice / regularMarketChangePercent

One request per symbol, `TTLCache`-cached with single-flight, stale-serving on
failure. Symbols are Yahoo's own (`AAPL`, `^GSPC`, `EURUSD=X`, `ATX` for Vienna)
— the UI tells the user that, since a plain ticker is ambiguous.
"""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from app.config import settings
from app.sources.cache import TTLCache

log = logging.getLogger(__name__)

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0 Safari/537.36"
)
CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"

_cache: TTLCache[dict[str, Any]] = TTLCache(
    settings().markets_ttl_s, min_interval_s=60, max_stale_s=12 * 3600
)


def _fetch_one(symbol: str, *, attempts: int = 3) -> dict[str, Any]:
    """One symbol, with one backoff retry.

    Measured 2026-11-24: Yahoo answers **429 "Edge: Too Many Requests"** to a
    request with no User-Agent at all, and rate-limits bursts of them — three
    symbols fired back-to-back failed, the same three spaced out succeeded. So:
    always send a UA, space the calls, and retry once before giving up.
    """
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            with httpx.Client(
                timeout=httpx.Timeout(6.0, connect=4.0),
                headers={"User-Agent": UA, "Accept": "application/json,text/plain,*/*"},
                follow_redirects=True,
            ) as client:
                resp = client.get(
                    CHART_URL.format(symbol=symbol), params={"range": "1d", "interval": "1d"}
                )
                resp.raise_for_status()
                payload = resp.json()
            break
        except httpx.HTTPStatusError as exc:
            last_error = exc
            if exc.response.status_code == 429 and attempt + 1 < attempts:
                # exponential: Yahoo's edge limit is per-IP and bursty
                time.sleep(2.0 * (attempt + 1))
                continue
            raise
    else:  # pragma: no cover - loop always breaks or raises
        raise last_error or RuntimeError("quote fetch failed")

    results = ((payload.get("chart") or {}).get("result") or [])
    if not results:
        raise ValueError(f"no chart data for {symbol}")
    meta = results[0].get("meta") or {}
    price = meta.get("regularMarketPrice")
    change = meta.get("regularMarketChangePercent")
    if price is None:
        raise ValueError(f"no price for {symbol}")
    return {
        "symbol": str(meta.get("symbol") or symbol),
        "name": str(meta.get("shortName") or meta.get("longName") or ""),
        "price": float(price),
        "change_pct": float(change) if change is not None else None,
        "currency": str(meta.get("currency") or ""),
        "exchange": str(meta.get("fullExchangeName") or meta.get("exchangeName") or ""),
    }


def quotes(symbols: list[str], *, lang: str = "de") -> dict[str, Any]:
    """Quotes for the given symbols. Failed symbols are simply absent."""
    out: list[dict[str, Any]] = []
    stale = False
    for index, raw in enumerate(symbols):
        if index:
            time.sleep(1.5)  # burst protection: Yahoo 429s on back-to-back calls
        symbol = str(raw or "").strip().upper()
        if not symbol:
            continue
        entry = _cache.get_or_fetch(symbol, lambda s=symbol: _fetch_one(s))
        if entry.value:
            out.append(dict(entry.value))
            stale = stale or not entry.ok
        else:
            log.info("quote for %s unavailable: %s", symbol, entry.error)
    return {"stocks": out, "stale": stale}


__all__ = ["quotes"]
