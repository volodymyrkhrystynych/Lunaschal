"""Everything the wall dashboard shows, in one read-only payload.

The Surface on the wall (docs/home-server/README.md, section 5) loads
`wall/index.html` and polls `GET /api/wall` for this. It is a display, so the
payload carries only what may sit on a wall in a shared room: no weight,
spending, journal text, selfies or email. Journal entries and applications
appear as weekly counts only.

Every section is built on its own and a failure leaves that section empty
(`None` or `[]`) rather than failing the whole payload: a wall that loses its
weather should still show the time and the to-dos.

Weather is fetched for the saved **Home** (else the configured default) and
kept in memory, never written to `lifestyle_weather_hours`. That table follows
the phone's location and backs every journal entry's weather; a wall in the
living room has no business moving it.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import date, datetime, timedelta

from backend.day_boundary import day_bounds, day_key_for

log = logging.getLogger(__name__)

WEATHER_TTL = 30 * 60      # seconds a fetched forecast is reused
WEATHER_RETRY = 10 * 60    # after a failed fetch, polls wait this long to try again
WEATHER_MAX_AGE = 6 * 3600 # an older forecast is not shown at all
TRENDS_TTL = 15 * 60       # the trend rows read ~90 days of spans and nights
TREND_WEEKS = 13           # 12 full weeks, then this one so far
HABIT_DAYS = 14
MAX_TODOS = 12
TODO_CHARS = 60
HABIT_CHARS = 18

# Open-Meteo / WMO weather codes, as words a wall can show.
WMO = {0: 'clear', 1: 'mostly clear', 2: 'partly cloudy', 3: 'cloudy', 45: 'fog', 48: 'fog',
       51: 'light drizzle', 53: 'drizzle', 55: 'drizzle', 56: 'freezing drizzle',
       57: 'freezing drizzle', 61: 'light rain', 63: 'rain', 65: 'heavy rain',
       66: 'freezing rain', 67: 'freezing rain', 71: 'light snow', 73: 'snow',
       75: 'heavy snow', 77: 'snow grains', 80: 'showers', 81: 'showers',
       82: 'heavy showers', 85: 'snow showers', 86: 'snow showers',
       95: 'thunderstorms', 96: 'thunderstorms', 99: 'thunderstorms'}
WET_FROM = 51              # codes at or above this are precipitation
WET_CHANCE = 50            # a chance of rain at or above this counts as wet

_lock = threading.Lock()
_weather_cache: dict = {}  # {'key': (lat, lon), 'at': ts, 'hours': [...], 'failed_at': ts}
_trends_cache: dict = {}   # {'day': day_key, 'at': ts, 'rows': [...]}
# Past days' Sleep and Focus, for today's 4am day: ~90 days of nights and
# activity spans are ~1,500 statements, so each past day is computed once a day
# and only today is recomputed on every rebuild.
_day_cache: dict = {}      # {'day': today's key, 'values': {(kind, day_key): value}}


def reset() -> None:
    """Forget cached weather and trends (tests)."""
    with _lock:
        _weather_cache.clear()
        _trends_cache.clear()
        _day_cache.clear()


def build(db, now: float | None = None) -> dict:
    now = time.time() if now is None else now
    today = day_key_for(now)
    payload = {'generatedAt': int(now), 'day': today}
    sections = {
        'weather': lambda: weather(db, now),
        'events': lambda: events(db, today),
        'tomorrow': lambda: events(db, _shift(today, 1)),
        'todos': lambda: todos(db),
        'habits': lambda: habits(db, today),
        'trends': lambda: trends(db, today, now),
    }
    empty = {'weather': None}
    for name, make in sections.items():
        try:
            payload[name] = make()
        except Exception:  # one broken section must not blank the wall
            log.exception('wall: %s section failed', name)
            payload[name] = empty.get(name, [])
    payload['briefing'] = briefing(db, today, payload)
    return payload


def _shift(day_key: str, days: int) -> str:
    return (date.fromisoformat(day_key) + timedelta(days=days)).isoformat()


def _clip(text: str, limit: int) -> str:
    text = ' '.join((text or '').split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + '…'


# ---------------------------------------------------------------- weather

def _home(db) -> tuple[float, float] | None:
    from backend.place_roles import current_home
    home = current_home(db)
    if home is not None:
        return home.lat, home.lon
    row = db.execute('SELECT weather_default_lat, weather_default_lon FROM settings LIMIT 1').fetchone()
    if row and row['weather_default_lat'] is not None and row['weather_default_lon'] is not None:
        return row['weather_default_lat'], row['weather_default_lon']
    return None


def _forecast(lat: float, lon: float, now: float) -> list[dict] | None:
    """Home's hours, fetched at most every WEATHER_TTL. A failed fetch falls
    back to the last forecast while it is under WEATHER_MAX_AGE, and the next
    attempt waits WEATHER_RETRY, so polls do not each sit out the timeout."""
    from backend.weather import fetch
    with _lock:
        same = _weather_cache.get('key') == (lat, lon)
        if same and now - _weather_cache.get('at', 0) < WEATHER_TTL:
            return _weather_cache['hours']
        backing_off = same and now - _weather_cache.get('failed_at', 0) < WEATHER_RETRY
    if not backing_off:
        try:
            hours = fetch.fetch_hourly(lat, lon)
        except Exception as e:
            log.warning('wall: forecast fetch failed: %s', e)
            with _lock:
                if not same:
                    _weather_cache.clear()
                    _weather_cache['key'] = (lat, lon)
                _weather_cache['failed_at'] = now
        else:
            with _lock:
                _weather_cache.clear()
                _weather_cache.update(key=(lat, lon), at=now, hours=hours)
            return hours
    with _lock:
        if (_weather_cache.get('key') == (lat, lon) and _weather_cache.get('hours')
                and now - _weather_cache.get('at', 0) < WEATHER_MAX_AGE):
            return _weather_cache['hours']
    return None


def _wet(hour: dict) -> bool:
    chance = hour.get('precip_prob_pct')
    if chance is not None:
        return chance >= WET_CHANCE and hour['weather_code'] >= WET_FROM
    return hour['weather_code'] >= WET_FROM


def _chance(hour: dict) -> int:
    """Chance of rain for the bar chart. Open-Meteo's when it sent one; else
    drawn from the condition, so an hour of rain still shows as rain."""
    chance = hour.get('precip_prob_pct')
    if chance is not None:
        return int(round(chance))
    return 70 if hour['weather_code'] >= WET_FROM else 0


def weather(db, now: float) -> dict | None:
    home = _home(db)
    if home is None:
        return None
    hours = _forecast(home[0], home[1], now)
    return summarize_weather(hours, now) if hours else None


def summarize_weather(hours: list[dict], now: float) -> dict | None:
    """The wall's weather from Open-Meteo hours (pure, for tests)."""
    if not hours:
        return None
    hours = sorted(hours, key=lambda h: h['hour_ts'])
    current = min(hours, key=lambda h: abs(h['hour_ts'] + 1800 - now))
    today_key = day_key_for(now)
    start, end = day_bounds(today_key)
    t_start, t_end = day_bounds(_shift(today_key, 1))
    day = [h for h in hours if start <= h['hour_ts'] < end] or [current]
    hour_start = now - now % 3600
    ahead = [h for h in hours if hour_start <= h['hour_ts'] < end]
    tomorrow = [h for h in hours if t_start <= h['hour_ts'] < t_end]

    def cond(h):
        return WMO.get(h['weather_code'], 'unknown')

    rest_wet = [h for h in ahead if _wet(h)]
    low_ahead = round(min(h['temperature_c'] for h in (ahead or [current])))
    # The hour it is now is judged by what it is doing, not by a chance: a
    # forecast hour of rain at 40% must not read "dry" beside "light rain".
    if current['weather_code'] >= WET_FROM:
        dry = next((h for h in ahead if not _wet(h)), None)
        say = (f'{cond(current).capitalize()} until about {datetime.fromtimestamp(dry["hour_ts"]).hour}'
               if dry else f'{cond(current).capitalize()} for the rest of the day')
    elif rest_wet:
        say = f'{cond(rest_wet[0]).capitalize()} from about {datetime.fromtimestamp(rest_wet[0]["hour_ts"]).hour}'
    else:
        say = f'Dry for the rest of the day, low {low_ahead}°'
    if tomorrow:
        wet_t = [h for h in tomorrow if _wet(h)]
        say_tomorrow = (f'Tomorrow: {cond(wet_t[0]) if wet_t else "dry"}, '
                        f'high {round(max(h["temperature_c"] for h in tomorrow))}°')
    else:
        say_tomorrow = None

    return {
        'tempC': round(current['temperature_c']),
        'feelsC': round(current['apparent_c']) if current.get('apparent_c') is not None else None,
        'humidityPct': round(current['humidity_pct']) if current.get('humidity_pct') is not None else None,
        'condition': cond(current),
        'highC': round(max(h['temperature_c'] for h in day)),
        'lowC': round(min(h['temperature_c'] for h in day)),
        # [hour of day, °C, chance of rain %] for the next 14 hours
        'hours': [[datetime.fromtimestamp(h['hour_ts']).hour, round(h['temperature_c']), _chance(h)]
                  for h in [h for h in hours if h['hour_ts'] >= hour_start][:14]],
        'chanceFromForecast': any(h.get('precip_prob_pct') is not None for h in ahead),
        'say': say,
        'sayTomorrow': say_tomorrow,
    }


# ---------------------------------------------------------------- calendar

def events(db, day_key: str) -> list[list[str]]:
    from backend.calendar_query import events_in_range
    out = []
    for e in events_in_range(db, day_key, day_key):
        when = 'All day' if e.get('all_day') or not e.get('time') else e['time']
        out.append([when, _clip(e.get('title') or '(untitled)', TODO_CHARS)])
    # All-day first, then by time.
    return sorted(out, key=lambda r: ('' if r[0] == 'All day' else r[0]))


# ---------------------------------------------------------------- to-dos and habits

def todos(db) -> list[str]:
    rows = db.execute(
        "SELECT title FROM todos WHERE list='todo' AND done=0"
        # What is due soonest, then what matters most (priority 5 is highest,
        # as the briefing reads it), then the oldest.
        " ORDER BY due IS NULL, due, priority DESC, created_at LIMIT ?",
        (MAX_TODOS,)).fetchall()
    return [_clip(r['title'], TODO_CHARS) for r in rows]


def habits(db, today: str) -> list[list]:
    """[name, current streak, done today (0/1), last 14 days: 1 done, 2 excused, 0 not]"""
    from backend.habit_streaks import current_streak
    from backend.routes.tasks import excused_habit_days
    done: dict[str, set[str]] = {}
    for c in db.execute('SELECT task_id, date FROM daily_task_completions'):
        done.setdefault(c['task_id'], set()).add(c['date'])
    excused = excused_habit_days(db)
    days = [_shift(today, -i) for i in range(HABIT_DAYS - 1, -1, -1)]
    out = []
    for t in db.execute('SELECT id, title FROM daily_tasks ORDER BY position'):
        mine = done.get(t['id'], set())
        off = excused.get(t['id'], set()) | excused.get(None, set())
        strip = [1 if d in mine else 2 if d in off else 0 for d in days]
        out.append([_clip(t['title'], HABIT_CHARS), current_streak(mine, today, off),
                    1 if today in mine else 0, strip])
    return out


# ---------------------------------------------------------------- trends

def trends(db, today: str, now: float) -> list[list]:
    with _lock:
        if _trends_cache.get('day') == today and now - _trends_cache.get('at', 0) < TRENDS_TTL:
            return _trends_cache['rows']
    rows = _build_trends(db, today, now)
    with _lock:
        _trends_cache.update(day=today, at=now, rows=rows)
    return rows


def _build_trends(db, today: str, now: float) -> list[list]:
    """[name, unit, 13 weekly values]: 12 full Monday-start weeks, then this
    one so far. Each row is guarded on its own, so a gap in one source shows
    as zeros on that line only."""
    from backend.lifestyle.trends import week_start
    end = date.fromisoformat(today)
    first = week_start(end) - timedelta(weeks=TREND_WEEKS - 1)
    mondays = [first + timedelta(weeks=i) for i in range(TREND_WEEKS)]
    days = [(first + timedelta(days=i)).isoformat() for i in range((end - first).days + 1)]

    def weekly(per_day: dict[str, float], how: str, scale: float = 1, digits: int = 1) -> list:
        out = []
        for m in mondays:
            vals = [per_day.get((m + timedelta(days=i)).isoformat()) for i in range(7)
                    if m + timedelta(days=i) <= end]
            if how == 'mean':
                known = [v for v in vals if v]
                out.append(round(sum(known) / len(known) / scale, digits) if known else 0)
            else:
                total = sum(v or 0 for v in vals) / scale
                out.append(round(total, digits) if digits else int(total))
        return out

    def guarded(name, unit, make):
        try:
            return [name, unit, make()]
        except Exception:
            log.exception('wall: %s trend failed', name)
            return [name, unit, [0] * TREND_WEEKS]

    with _lock:
        if _day_cache.get('day') != today:
            _day_cache.clear()
            _day_cache.update(day=today, values={})
        known = _day_cache['values']

    def per_day(kind, compute):
        out = {}
        for d in days:
            if d != today and (kind, d) in known:
                out[d] = known[(kind, d)]
                continue
            out[d] = compute(d)
            if d != today:
                known[(kind, d)] = out[d]
        return out

    def sleep_series():
        return weekly(per_day('sleep', lambda d: night_minutes(db, d)), 'mean', scale=60)

    def focus_series():
        from backend import activity_state
        work = per_day('focus', lambda d: activity_state.totals(activity_state.day_spans(db, d, int(now)))['work'])
        return weekly(work, 'sum', scale=3600)

    sessions = db.execute(
        'SELECT date, location_type, duration_minutes FROM workout_sessions WHERE date >= ? AND date <= ?',
        (days[0], days[-1])).fetchall()
    outside: dict[str, float] = {}
    workouts: dict[str, float] = {}
    for s in sessions:
        if s['location_type'] == 'outside':
            outside[s['date']] = outside.get(s['date'], 0) + (s['duration_minutes'] or 0)
        else:
            workouts[s['date']] = workouts.get(s['date'], 0) + 1

    def counts(key):
        from backend.lifestyle.trend_counts import weekly_counts
        by_week = {w['weekStart']: w for w in weekly_counts(db, TREND_WEEKS, end)}
        return [by_week.get(m.isoformat(), {}).get(key, 0) for m in mondays]

    return [
        guarded('Sleep', 'h', sleep_series),
        guarded('Focus', 'h', focus_series),
        guarded('Outside', 'h', lambda: weekly(outside, 'sum', scale=60)),
        guarded('Workouts', '', lambda: weekly(workouts, 'sum', digits=0)),
        guarded('Journal', '', lambda: counts('journalEntries')),
        guarded('Applications', '', lambda: counts('applications')),
    ]


def night_minutes(db, day_key: str) -> float | None:
    """Minutes slept in the night that ended as `day_key` began: Apple Health's
    asleep time, else the hand-entered bedtime and wake (`sleep_logs`, the
    previous day's sleep_at to this day's wake_at), as time in bed. The
    activity-derived guess is left out: it is a window, not a measurement."""
    from backend.apple_health.nights import samples_for_day, sleep_summary
    asleep = sleep_summary(day_key, samples_for_day(day_key))['asleepMinutes']
    if asleep:
        return asleep
    rows = {r['date']: r for r in db.execute(
        'SELECT date, wake_at, sleep_at FROM sleep_logs WHERE date IN (?, ?)',
        (_shift(day_key, -1), day_key))}
    bed = rows.get(_shift(day_key, -1))
    wake = rows.get(day_key)
    if bed and wake and bed['sleep_at'] and wake['wake_at'] and wake['wake_at'] > bed['sleep_at']:
        minutes = (wake['wake_at'] - bed['sleep_at']) / 60
        return minutes if minutes < 18 * 60 else None
    return None


# ---------------------------------------------------------------- briefing

def briefing(db, today: str, payload: dict) -> str:
    """One morning line from what is already in the payload, plus last night."""
    parts = []
    try:
        slept = night_minutes(db, today)
        if slept:
            parts.append(f'Slept {slept / 60:.1f} h.')
    except Exception:
        log.exception('wall: briefing sleep failed')
    timed = [e for e in payload.get('events') or [] if e[0] != 'All day']
    parts.append(f'{timed[0][1]} at {timed[0][0]}.' if timed else 'Nothing on the calendar.')
    near = [h[0] for h in payload.get('habits') or [] if not h[2] and h[1] >= 3]
    if near:
        parts.append(f'Keep the {near[0]} streak going.' if len(near) == 1
                     else f'{len(near)} streaks to keep going today.')
    return ' '.join(parts)
