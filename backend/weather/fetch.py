"""Hourly weather from Open-Meteo — free, keyless, and the source for the
Lifestyle tab's weather card (backend/weather/sync.py).

The base URL is a hardcoded app constant, not attacker/LLM-chosen, so this
uses a plain `requests.get` with a timeout rather than the SSRF-guarded
fetcher in backend/research/web.py (that machinery exists specifically for
URLs an LLM picked; see backend/newspapers/scraper.py for the same plain-fetch
convention against another fixed third-party host).
"""
import time
from datetime import datetime

import requests

OPEN_METEO_URL = 'https://api.open-meteo.com/v1/forecast'
FETCH_TIMEOUT = 15

# past_days=1 + forecast_days=2 covers the widest window a 4am-anchored
# Lunaschal "day" can span: at 04:01 local the day just starting still needs
# hours from Open-Meteo's *previous* calendar date, and at 23:59 it still
# needs hours from the *next* one. sync.py filters this down to the requested
# day_key's own [start, end) window.
HOURLY_VARS = ('temperature_2m,relative_humidity_2m,weather_code,wet_bulb_temperature_2m,'
               'apparent_temperature,wind_speed_10m,wind_gusts_10m,is_day')

# Open-Meteo's forecast endpoint serves at most this many past days; an entry
# captured earlier than that would need the separate archive API.
MAX_PAST_DAYS = 92


def fetch_hourly(lat: float, lon: float, past_days: int = 1) -> list[dict]:
    """Hourly readings around today, oldest first.

    Each item: {hour_ts, weather_code, temperature_c, wet_bulb_c, humidity_pct,
    apparent_c, wind_kmh, gust_kmh, is_day}. `apparent_c` is Open-Meteo's
    feels-like temperature, which folds in wind chill and humidity. `past_days`
    reaches further back for a capture that was uploaded late.

    `hour_ts` is a unix second timestamp for the start of that local hour —
    Open-Meteo returns naive local time strings (`timezone=auto` resolves the
    offset from the coordinates), parsed with the same "one user, one
    timezone, naive datetimes" assumption backend/day_boundary.py uses.

    Raises on a non-200 response or a malformed payload; the caller
    (sync.sync_day) catches so one bad fetch doesn't wipe out existing rows.
    """
    resp = requests.get(
        OPEN_METEO_URL,
        params={
            'latitude': lat,
            'longitude': lon,
            'hourly': HOURLY_VARS,
            'temperature_unit': 'celsius',
            'wind_speed_unit': 'kmh',
            'timezone': 'auto',
            'past_days': max(1, min(past_days, MAX_PAST_DAYS)),
            'forecast_days': 2,
        },
        timeout=FETCH_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()
    hourly = data['hourly']

    times = hourly['time']
    temps = hourly['temperature_2m']
    humidity = hourly['relative_humidity_2m']
    codes = hourly['weather_code']
    def optional(name):
        return hourly.get(name) or [None] * len(times)

    wet_bulb = optional('wet_bulb_temperature_2m')
    apparent = optional('apparent_temperature')
    wind = optional('wind_speed_10m')
    gusts = optional('wind_gusts_10m')
    is_day = optional('is_day')

    out = []
    for i, t in enumerate(times):
        out.append({
            'hour_ts': int(time.mktime(datetime.fromisoformat(t).timetuple())),
            'weather_code': codes[i],
            'temperature_c': temps[i],
            'wet_bulb_c': wet_bulb[i],
            'humidity_pct': humidity[i],
            'apparent_c': apparent[i],
            'wind_kmh': wind[i],
            'gust_kmh': gusts[i],
            'is_day': is_day[i],
        })
    return out


def fetch_sun_times(lat: float, lon: float) -> dict:
    """day_key -> {sunrise_ts, sunset_ts} for the same multi-day window
    fetch_hourly covers, via Open-Meteo's `daily=sunrise,sunset`. Its own
    request rather than folded into fetch_hourly, so a sun-times outage can't
    take down the hourly forecast that already works.

    Open-Meteo's `daily.time[i]` is a plain `YYYY-MM-DD` string, which matches
    backend.day_boundary.day_key_for()'s format directly.
    """
    resp = requests.get(
        OPEN_METEO_URL,
        params={
            'latitude': lat,
            'longitude': lon,
            'daily': 'sunrise,sunset',
            'timezone': 'auto',
            'past_days': 1,
            'forecast_days': 2,
        },
        timeout=FETCH_TIMEOUT,
    )
    resp.raise_for_status()
    daily = resp.json()['daily']
    times = daily['time']
    sunrise = daily['sunrise']
    sunset = daily['sunset']

    return {
        times[i]: {
            'sunrise_ts': int(time.mktime(datetime.fromisoformat(sunrise[i]).timetuple())),
            'sunset_ts': int(time.mktime(datetime.fromisoformat(sunset[i]).timetuple())),
        }
        for i in range(len(times))
    }


# The wall dashboard's forecast (backend/wall/weather.py): conditions now, the
# next day of hours with their chance of precipitation, and a few days ahead.
# Its own request rather than fetch_hourly's, because it wants fields that
# function's callers never store, and none of what it returns is written to
# lifestyle_weather_hours — that table records where the user *was*, and the
# wall always shows Home.
FORECAST_DAYS = 6


def fetch_forecast(lat: float, lon: float) -> dict:
    """{current, hours, days} for (lat, lon), times as local unix seconds.

    current: {temperature_c, apparent_c, humidity_pct, weather_code, is_day}
    hours: [{hour_ts, temperature_c, precip_pct, weather_code, is_day}] from
      the start of today, oldest first
    days: [{day, weather_code, max_c, min_c, precip_pct}] from today

    Raises on a non-200 response or a malformed payload, like fetch_hourly.
    """
    resp = requests.get(
        OPEN_METEO_URL,
        params={
            'latitude': lat,
            'longitude': lon,
            'current': 'temperature_2m,apparent_temperature,relative_humidity_2m,'
                       'weather_code,is_day',
            'hourly': 'temperature_2m,precipitation_probability,weather_code,is_day',
            'daily': 'weather_code,temperature_2m_max,temperature_2m_min,'
                     'precipitation_probability_max',
            'temperature_unit': 'celsius',
            'timezone': 'auto',
            'forecast_days': FORECAST_DAYS,
        },
        timeout=FETCH_TIMEOUT,
    )
    resp.raise_for_status()
    data = resp.json()

    def ts(value: str) -> int:
        return int(time.mktime(datetime.fromisoformat(value).timetuple()))

    cur = data['current']
    hourly = data['hourly']
    daily = data['daily']

    def column(block: dict, name: str, n: int) -> list:
        return block.get(name) or [None] * n

    nh = len(hourly['time'])
    precip_h = column(hourly, 'precipitation_probability', nh)
    is_day_h = column(hourly, 'is_day', nh)
    nd = len(daily['time'])
    precip_d = column(daily, 'precipitation_probability_max', nd)
    return {
        'current': {
            'temperature_c': cur['temperature_2m'],
            'apparent_c': cur.get('apparent_temperature'),
            'humidity_pct': cur.get('relative_humidity_2m'),
            'weather_code': cur.get('weather_code'),
            'is_day': cur.get('is_day'),
        },
        'hours': [
            {
                'hour_ts': ts(t),
                'temperature_c': hourly['temperature_2m'][i],
                'precip_pct': precip_h[i],
                'weather_code': hourly['weather_code'][i],
                'is_day': is_day_h[i],
            }
            for i, t in enumerate(hourly['time'])
        ],
        'days': [
            {
                'day': d,
                'weather_code': daily['weather_code'][i],
                'max_c': daily['temperature_2m_max'][i],
                'min_c': daily['temperature_2m_min'][i],
                'precip_pct': precip_d[i],
            }
            for i, d in enumerate(daily['time'])
        ],
    }
