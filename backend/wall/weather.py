"""The wall dashboard's weather: always at Home, refreshed every few minutes.

Not `backend.weather.sync.ensure_today`, for two reasons. That function fetches
once per day and never again (a GET must not hit Open-Meteo on every render),
which is right for the Lifestyle card and wrong for a screen that is looked at
all day; and it follows the phone's trail, because the Lifestyle card records
where the user *was*. The wall hangs in the flat, so it shows the flat.

The forecast is held in memory for `TTL` seconds. A failed refresh keeps
serving the last good one, marked stale, rather than blanking the biggest
thing on the wall because one request timed out.
"""
import threading
import time
from datetime import datetime

from backend.weather import fetch

TTL = 15 * 60
# How far ahead the hourly chart and the summary look.
HOURS_AHEAD = 14
# A chance of precipitation at or above this reads as "likely".
LIKELY_PCT = 40

# Open-Meteo's weather_code is WMO table 4677; the labels match
# src/lib/weather.ts's WMO_CODES so the wall and the app say the same thing.
LABELS = {
    0: 'Clear', 1: 'Mainly clear', 2: 'Partly cloudy', 3: 'Overcast',
    45: 'Fog', 48: 'Freezing fog',
    51: 'Light drizzle', 53: 'Drizzle', 55: 'Dense drizzle',
    56: 'Freezing drizzle', 57: 'Dense freezing drizzle',
    61: 'Light rain', 63: 'Rain', 65: 'Heavy rain',
    66: 'Freezing rain', 67: 'Heavy freezing rain',
    71: 'Light snow', 73: 'Snow', 75: 'Heavy snow', 77: 'Snow grains',
    80: 'Light showers', 81: 'Showers', 82: 'Violent showers',
    85: 'Snow showers', 86: 'Heavy snow showers',
    95: 'Thunderstorm', 96: 'Thunderstorm with hail',
    99: 'Severe thunderstorm with hail',
}
_SNOW = {71, 73, 75, 77, 85, 86}
_WET = {51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99} | _SNOW

_lock = threading.Lock()
_cache: dict[tuple[float, float], tuple[float, dict]] = {}


def label(code) -> str:
    return LABELS.get(code, 'Unknown') if code is not None else 'Unknown'


def humidity_word(pct) -> str | None:
    """Relative humidity as a word: under 30% is dry, over 60% feels damp."""
    if pct is None:
        return None
    return 'low' if pct < 30 else 'medium' if pct <= 60 else 'high'


def home_location(db) -> tuple[float, float, str] | None:
    """The current Home, else the configured default. Never the trail."""
    from backend.place_roles import current_home
    home = current_home(db)
    if home is not None:
        return home.lat, home.lon, 'home'
    row = db.execute(
        'SELECT weather_default_lat, weather_default_lon FROM settings LIMIT 1'
    ).fetchone()
    if row and row['weather_default_lat'] is not None and row['weather_default_lon'] is not None:
        return row['weather_default_lat'], row['weather_default_lon'], 'default'
    return None


def _wet(hour: dict) -> bool:
    return (hour.get('precip_pct') or 0) >= LIKELY_PCT or hour.get('weather_code') in _WET


def _kind(hour: dict) -> str:
    code, temp = hour.get('weather_code'), hour.get('temperature_c')
    if code in _SNOW or (code not in _WET and temp is not None and temp <= 0):
        return 'Snow'
    return 'Rain'


def _clock(ts: int) -> str:
    return f'{datetime.fromtimestamp(ts).hour}:00'


def summarize(ahead: list[dict]) -> str:
    """One line about the hours ahead, oldest first, the current hour first:
    how long the wet spell lasts, or when the next one starts."""
    if not ahead:
        return ''
    if _wet(ahead[0]):
        now_label = label(ahead[0].get('weather_code'))
        if ahead[0].get('weather_code') not in _WET:
            now_label = f'{_kind(ahead[0])} likely'
        for h in ahead[1:]:
            if not _wet(h):
                return f'{now_label} until about {_clock(h["hour_ts"])}'
        return f'{now_label} for the next {len(ahead)} hours'
    for h in ahead[1:]:
        if _wet(h):
            return f'{_kind(h)} likely from about {_clock(h["hour_ts"])}'
    return f'Dry for the next {len(ahead)} hours'


def tomorrow_line(day: dict | None) -> str | None:
    if not day:
        return None
    wet = (day.get('precip_pct') or 0) >= LIKELY_PCT or day.get('weather_code') in _WET
    what = label(day.get('weather_code')).lower() if wet else 'dry'
    high = day.get('max_c')
    return f'Tomorrow: {what}' + (f', high {round(high)}°' if high is not None else '')


def shape(raw: dict, now: float) -> dict:
    """Open-Meteo's forecast -> what the page draws. Pure."""
    cur = raw['current']
    # Open-Meteo's hours are local wall-clock hours; compare by the hour that
    # contains `now` rather than assuming the offset lines up with UTC.
    current_hour = datetime.fromtimestamp(now).replace(minute=0, second=0, microsecond=0)
    hour_start = int(current_hour.timestamp())
    ahead = [h for h in raw['hours'] if h['hour_ts'] >= hour_start][:HOURS_AHEAD]
    today_key = datetime.fromtimestamp(now).date().isoformat()
    days = raw['days']
    today = next((d for d in days if d['day'] == today_key), None)
    later = [d for d in days if d['day'] > today_key]
    return {
        'now': {
            'temperature': cur['temperature_c'],
            'feelsLike': cur.get('apparent_c'),
            'humidity': cur.get('humidity_pct'),
            'humidityWord': humidity_word(cur.get('humidity_pct')),
            'code': cur.get('weather_code'),
            'label': label(cur.get('weather_code')),
            'isDay': bool(cur.get('is_day')) if cur.get('is_day') is not None else None,
        },
        'today': {
            'high': today['max_c'] if today else None,
            'low': today['min_c'] if today else None,
        },
        'summary': summarize(ahead),
        'tomorrow': tomorrow_line(later[0] if later else None),
        'hours': [
            {'ts': h['hour_ts'], 'temperature': h['temperature_c'],
             'precip': h['precip_pct'], 'code': h['weather_code']}
            for h in ahead
        ],
        'days': [
            {'day': d['day'], 'code': d['weather_code'], 'label': label(d['weather_code']),
             'high': d['max_c'], 'low': d['min_c'], 'precip': d['precip_pct']}
            for d in later
        ],
    }


def for_wall(db, now: float | None = None) -> dict | None:
    """The weather block of GET /api/wall, or None when there is no Home and
    no default location to show weather for."""
    now = time.time() if now is None else now
    location = home_location(db)
    if location is None:
        return None
    lat, lon, source = location
    key = (round(lat, 3), round(lon, 3))
    with _lock:
        cached = _cache.get(key)
    raw, fetched_at, stale = None, None, False
    if cached and now - cached[0] < TTL:
        fetched_at, raw = cached
    else:
        try:
            raw = fetch.fetch_forecast(lat, lon)
            fetched_at = now
            with _lock:
                _cache[key] = (now, raw)
        except Exception:
            if cached:
                fetched_at, raw = cached
                stale = True
    base = {'location': {'latitude': lat, 'longitude': lon, 'source': source}}
    if raw is None:
        return {**base, 'available': False}
    return {**base, 'available': True, 'fetchedAt': int(fetched_at), 'stale': stale,
            **shape(raw, now)}


def clear_cache() -> None:
    with _lock:
        _cache.clear()
