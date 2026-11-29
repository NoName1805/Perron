"""Weather without an API key — Open-Meteo.

Chosen because it asks for **no account and no key** (a fresh install works
without the user signing up anywhere), answers plain JSON over HTTPS, and ships
its own geocoder — so the board carries no hardcoded city and the user picks any
place by name in the web UI.

    geocoding  https://geocoding-api.open-meteo.com/v1/search?name=Wien&count=8
    forecast   https://api.open-meteo.com/v1/forecast?latitude=..&longitude=..
                 &current=temperature_2m,apparent_temperature,relative_humidity_2m,
                          weather_code,wind_speed_10m,is_day
                 &daily=temperature_2m_max,temperature_2m_min,
                        precipitation_probability_max
                 &timezone=auto&forecast_days=3

Licence: Open-Meteo data is CC BY 4.0 — attribution lives in the web UI footer
(`base.html`) and in `docs/DATA_SOURCES.md`.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.config import settings
from app.sources.cache import TTLCache

log = logging.getLogger(__name__)

UA = "perron/0.10 (+https://board.example.org)"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
AIR_URL = "https://air-quality-api.open-meteo.com/v1/air-quality"
#: Open-Meteo's European AQI bands (EEA). Shown as words, not colours: the panel
#: is 1-bit, so "gut/mäßig/schlecht" carries the meaning.
AQI_BANDS = ((20, "sehr gut", "very good"), (40, "gut", "good"), (60, "mäßig", "moderate"),
             (80, "schlecht", "poor"), (100, "sehr schlecht", "very poor"))

#: WMO 4677 weather codes -> (short text de, short text en, glyph).
#: The glyph is carried in the data but **not drawn**: whether a symbol exists
#: depends on which bold face the host has (Noto vs DejaVu differ), and a missing
#: one renders as a tofu box — unacceptable on a panel that is read from 3 m.
_WMO: dict[int, tuple[str, str, str]] = {
    0: ("Klar", "clear", "☀"),
    1: ("Heiter", "mostly clear", "☀"),
    2: ("Wolkig", "partly cloudy", "⛅"),
    3: ("Bedeckt", "overcast", "☁"),
    45: ("Nebel", "fog", "≡"),
    48: ("Reifnebel", "rime fog", "≡"),
    51: ("Sprühregen", "drizzle", "☂"),
    53: ("Sprühregen", "drizzle", "☂"),
    55: ("Sprühregen", "drizzle", "☂"),
    56: ("Glatteis", "freezing drizzle", "☂"),
    57: ("Glatteis", "freezing drizzle", "☂"),
    61: ("Regen", "rain", "☂"),
    63: ("Regen", "rain", "☂"),
    65: ("Starkregen", "heavy rain", "☂"),
    66: ("Glatter Regen", "freezing rain", "☂"),
    67: ("Glatter Regen", "freezing rain", "☂"),
    71: ("Schneefall", "snow", "❄"),
    73: ("Schneefall", "snow", "❄"),
    75: ("Starkschnee", "heavy snow", "❄"),
    77: ("Schneegriesel", "snow grains", "❄"),
    80: ("Schauer", "showers", "☂"),
    81: ("Schauer", "showers", "☂"),
    82: ("Starkschauer", "heavy showers", "☂"),
    85: ("Schneeschauer", "snow showers", "❄"),
    86: ("Schneeschauer", "snow showers", "❄"),
    95: ("Gewitter", "thunderstorm", "⚡"),
    96: ("Gewitter/Hagel", "thunderstorm/hail", "⚡"),
    99: ("Gewitter/Hagel", "thunderstorm/hail", "⚡"),
}

_cache: TTLCache[dict[str, Any]] = TTLCache(
    settings().weather_ttl_s, max_stale_s=6 * 3600
)
_air_cache: TTLCache[dict[str, Any]] = TTLCache(1800, max_stale_s=12 * 3600)
_geo_cache: TTLCache[list[dict[str, Any]]] = TTLCache(24 * 3600, max_stale_s=30 * 24 * 3600)


def _describe(code: int, lang: str) -> tuple[str, str]:
    de, en, glyph = _WMO.get(int(code), ("—", "—", " "))
    return (de if lang.startswith("de") else en), glyph


def _client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(6.0, connect=4.0),
        headers={"User-Agent": UA, "Accept": "application/json"},
        follow_redirects=True,
    )


# --------------------------------------------------------------------- geocoding
def search(query: str, *, count: int = 8, lang: str = "de") -> list[dict[str, Any]]:
    """Places matching `query`. Empty list on any failure — never raises."""
    query = (query or "").strip()
    if len(query) < 2:
        return []

    def fetch() -> list[dict[str, Any]]:
        with _client() as client:
            resp = client.get(
                GEOCODE_URL,
                params={
                    "name": query,
                    "count": count,
                    "language": lang[:2],
                    "format": "json",
                },
            )
            resp.raise_for_status()
            payload = resp.json()
        out: list[dict[str, Any]] = []
        for hit in payload.get("results") or []:
            name = str(hit.get("name") or "").strip()
            if not name:
                continue
            admin = str(hit.get("admin1") or "").strip()
            country = str(hit.get("country") or "").strip()
            detail = ", ".join(part for part in (admin, country) if part)
            out.append(
                {
                    "name": name,
                    "detail": detail,
                    "label": f"{name} ({detail})" if detail else name,
                    "lat": round(float(hit.get("latitude") or 0.0), 4),
                    "lon": round(float(hit.get("longitude") or 0.0), 4),
                    "timezone": str(hit.get("timezone") or ""),
                    "country_code": str(hit.get("country_code") or ""),
                    "population": int(hit.get("population") or 0),
                }
            )
        return out

    try:
        return _geo_cache.get_or_fetch(f"{lang[:2]}:{query.casefold()}:{count}", fetch).value or []
    except Exception as exc:  # pragma: no cover - defensive
        log.warning("geocoding %r failed: %s", query, exc)
        return []


# ---------------------------------------------------------------------- forecast
def _fetch_forecast(lat: float, lon: float, lang: str, days: int) -> dict[str, Any]:
    with _client() as client:
        resp = client.get(
            FORECAST_URL,
            params={
                "latitude": lat,
                "longitude": lon,
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,"
                "weather_code,wind_speed_10m,is_day,precipitation",
                "daily": "temperature_2m_max,temperature_2m_min,"
                "precipitation_probability_max,weather_code,sunrise,sunset",
                "timezone": "auto",
                "forecast_days": max(1, min(7, days)),
            },
        )
        resp.raise_for_status()
        payload = resp.json()

    current = payload.get("current") or {}
    daily = payload.get("daily") or {}

    def first(seq: Any) -> Any:
        return seq[0] if isinstance(seq, list) and seq else None

    tmax_seq = daily.get("temperature_2m_max") or []
    tmin_seq = daily.get("temperature_2m_min") or []
    prob_seq = daily.get("precipitation_probability_max") or []
    day_codes = daily.get("weather_code") or []
    dates = daily.get("time") or []

    forecast: list[dict[str, Any]] = []
    for index, day in enumerate(dates[:days]):
        raw_code = day_codes[index] if index < len(day_codes) else None
        desc, glyph = _describe(-1 if raw_code is None else int(raw_code), lang)
        forecast.append(
            {
                "date": day,
                "tmax": tmax_seq[index] if index < len(tmax_seq) else None,
                "tmin": tmin_seq[index] if index < len(tmin_seq) else None,
                "precip_prob": prob_seq[index] if index < len(prob_seq) else None,
                "desc": desc,
                "glyph": glyph,
            }
        )

    sunrises = daily.get("sunrise") or []
    sunsets = daily.get("sunset") or []

    return {
        "temp": current.get("temperature_2m"),
        "feels": current.get("apparent_temperature"),
        "humidity": current.get("relative_humidity_2m"),
        "wind_kmh": current.get("wind_speed_10m"),
        "precipitation": current.get("precipitation"),
        "code": current.get("weather_code"),
        "is_day": bool(current.get("is_day", 1)),
        "tmax": first(tmax_seq),
        "tmin": first(tmin_seq),
        "precip_prob": first(prob_seq),
        "forecast": forecast,
        "sunrise": sunrises[0] if sunrises else None,
        "sunset": sunsets[0] if sunsets else None,
        "units": "°C",
        "timezone": payload.get("timezone"),
        "attribution": "Open-Meteo",
    }


def observe(lat: float, lon: float, *, place: str = "", lang: str = "de") -> dict[str, Any]:
    """Current conditions plus the first daily row, ready for `weather.now`."""
    key = f"{round(lat, 3)}:{round(lon, 3)}:{lang[:2]}:1"
    entry = _cache.get_or_fetch(key, lambda: _fetch_forecast(lat, lon, lang, 1))
    data = dict(entry.value or {})
    if not data:
        return {"stale": True, "error": entry.error or "no data", "place": place}
    # NB: `code or -1` would turn 0 (clear sky) into "unknown" — 0 is a real code
    code = data.get("code")
    desc, glyph = _describe(-1 if code is None else int(code), lang)
    data.update({"place": place or "", "desc": desc, "glyph": glyph, "stale": not entry.ok})
    return data


def days(
    lat: float, lon: float, *, place: str = "", lang: str = "de", count: int = 3
) -> dict[str, Any]:
    """A multi-day strip for `weather.days`."""
    key = f"{round(lat, 3)}:{round(lon, 3)}:{lang[:2]}:{count}"
    entry = _cache.get_or_fetch(key, lambda: _fetch_forecast(lat, lon, lang, count))
    data = dict(entry.value or {})
    if not data:
        return {"stale": True, "error": entry.error or "no data", "place": place}
    data.update({"place": place or "", "stale": not entry.ok})
    return data


def _aqi_word(value: float | None, lang: str) -> str:
    if value is None:
        return "—"
    for limit, de, en in AQI_BANDS:
        if value <= limit:
            return de if lang.startswith("de") else en
    return "sehr schlecht" if lang.startswith("de") else "very poor"


def air(lat: float, lon: float, *, place: str = "", lang: str = "de") -> dict[str, Any]:
    """Air quality + pollen (Open-Meteo's air-quality API, also keyless).

    Pollen is why this exists: a departure board by the door is exactly where you
    want "Birkenpollen hoch" before you leave the house.
    """
    key = f"{round(lat, 3)}:{round(lon, 3)}"

    def fetch() -> dict[str, Any]:
        with _client() as client:
            resp = client.get(
                AIR_URL,
                params={
                    "latitude": lat,
                    "longitude": lon,
                    "current": "european_aqi,pm2_5,pm10,birch_pollen,grass_pollen,"
                    "ragweed_pollen",
                    "timezone": "auto",
                },
            )
            resp.raise_for_status()
            payload = resp.json()
        current = payload.get("current") or {}
        return {
            "aqi": current.get("european_aqi"),
            "pm25": current.get("pm2_5"),
            "pm10": current.get("pm10"),
            "birch": current.get("birch_pollen"),
            "grass": current.get("grass_pollen"),
            "ragweed": current.get("ragweed_pollen"),
        }

    entry = _air_cache.get_or_fetch(key, fetch)
    data = dict(entry.value or {})
    if not data:
        return {"stale": True, "error": entry.error or "no data", "place": place}
    aqi = data.get("aqi")
    data.update({
        "place": place or "",
        "aqi_word": _aqi_word(aqi if isinstance(aqi, (int, float)) else None, lang),
        "stale": not entry.ok,
        "attribution": "Open-Meteo",
    })
    return data


__all__ = ["air", "days", "observe", "search"]
