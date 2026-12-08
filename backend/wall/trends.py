"""The wall's "Last 12 weeks" rows: one per measure, each its own scale.

Thirteen values per row, oldest first: twelve full weeks and then this week so
far, which the page draws dashed because it isn't over. A week with nothing
to measure is None for an average (sleep: no night was recorded) and 0 for a
count (a week without a workout is a measurement, the rule
`backend/lifestyle/trends.weekly_series` already keeps).

Every measure is computed on its own and a failure drops only that row: a
broken location summary must not take the whole wall down with it.
"""
import logging
import threading
import time
from datetime import date, timedelta

from backend.day_boundary import day_bounds, day_key_for
from backend.lifestyle.trends import week_start, weekly_series

log = logging.getLogger(__name__)

WEEKS = 13
# The page polls every 30 s and most of this reads 91 days of rows, so it is
# recomputed at most this often.
TTL = 10 * 60

_lock = threading.Lock()
_cache: dict = {}


def _days(first: date, last: date):
    d = first
    while d <= last:
        yield d.isoformat()
        d += timedelta(days=1)


def _row(key: str, label: str, unit: str, values: list) -> dict:
    return {'key': key, 'label': label, 'unit': unit, 'values': values}


def _weekly(per_day: dict[str, float], today: date, name: str) -> list[float]:
    weeks = weekly_series({d: {name: v} for d, v in per_day.items()}, today, WEEKS)
    return [w.get(name, 0) for w in weeks]


def _weekly_mean(per_day: dict[str, float], today: date) -> list[float | None]:
    sums = weekly_series({d: {'v': v, 'n': 1} for d, v in per_day.items()}, today, WEEKS)
    return [round(w['v'] / w['n'], 1) if w.get('n') else None for w in sums]


def sleep_row(db, first: date, today: date) -> dict:
    """Hours asleep per night, averaged over the nights recorded that week."""
    from backend.apple_health.nights import samples_for_day, sleep_summary
    per_day = {}
    for day in _days(first, today):
        minutes = sleep_summary(day, samples_for_day(day))['asleepMinutes']
        if minutes:
            per_day[day] = minutes / 60
    return _row('sleep', 'Sleep', 'h', _weekly_mean(per_day, today))


def focus_row(db, first: date, today: date, now: int) -> dict:
    """Hours switched to work on the Watch, reading folded in as the
    activity rail does (`activity_state.day_minutes`)."""
    from backend.activity_state import day_minutes
    per_day = {}
    for day in _days(first, today):
        minutes = day_minutes(db, day, now)
        if minutes:
            per_day[day] = minutes['work'] / 60
    return _row('focus', 'Focus', 'h', [round(v, 1) for v in _weekly(per_day, today, 'h')])


def outside_row(db, first: date, today: date, now: int) -> dict:
    """Waking hours away from Home and Work, on days the phone's trail met a
    role place — the trail cannot tell a park from an office it doesn't know,
    so this is "out", not a measured outdoors."""
    from backend import sleep
    from backend.location.days import summaries_since
    per_day = {}
    for day, summary in summaries_since(first.isoformat()):
        where = summary.get('whereabouts')
        if not where:
            continue
        awake = sleep.resolve_day(day, now)
        start, end = day_bounds(day)
        wake = awake['wakeAt'] or start
        bed = awake['sleepAt'] or min(end, now)
        if bed <= wake:
            continue
        home = (where.get('home') or {}).get('seconds', 0)
        work = sum(w['seconds'] for w in where.get('work') or [])
        per_day[day] = max(0, bed - wake - home - work) / 3600
    return _row('outside', 'Outside', 'h', [round(v, 1) for v in _weekly(per_day, today, 'h')])


def workouts_row(db, first: date, today: date) -> dict:
    """Workout sessions, logged or imported from Apple Health (those are
    projected into the same table)."""
    rows = db.execute(
        'SELECT date AS day, COUNT(*) AS n FROM workout_sessions WHERE date >= ? GROUP BY date',
        (first.isoformat(),),
    ).fetchall()
    return _row('workouts', 'Workouts', '', _weekly({r['day']: r['n'] for r in rows}, today, 'n'))


def counted_rows(db, first: date, today: date) -> list[dict]:
    from backend.lifestyle.trend_counts import day_counts
    counts = day_counts(db, day_bounds(first.isoformat())[0])
    out = []
    for name, key, label in (('journalEntries', 'journal', 'Journal'),
                             ('applications', 'applications', 'Applications')):
        per_day = {d: c[name] for d, c in counts.items() if name in c}
        out.append(_row(key, label, '', _weekly(per_day, today, 'n')))
    return out


def compute(db, now: int | None = None) -> list[dict]:
    now = int(time.time()) if now is None else now
    today = date.fromisoformat(day_key_for(now))
    first = week_start(today) - timedelta(weeks=WEEKS - 1)
    measures = (
        ('sleep', lambda: [sleep_row(db, first, today)]),
        ('focus', lambda: [focus_row(db, first, today, now)]),
        ('outside', lambda: [outside_row(db, first, today, now)]),
        ('workouts', lambda: [workouts_row(db, first, today)]),
        ('counts', lambda: counted_rows(db, first, today)),
    )
    rows: list[dict] = []
    for name, fn in measures:
        try:
            rows.extend(fn())
        except Exception:
            log.exception('wall trend %s failed', name)
    # A row that has never had a value is a measure this install doesn't
    # record (no Watch, no trail); an empty line would just read as zero.
    return [r for r in rows if any(v for v in r['values'])]


def cached(db, now: int | None = None) -> list[dict]:
    now = int(time.time()) if now is None else now
    key = day_key_for(now)
    with _lock:
        hit = _cache.get('rows')
        if hit and hit[0] == key and now - hit[1] < TTL:
            return hit[2]
    rows = compute(db, now)
    with _lock:
        _cache['rows'] = (key, now, rows)
    return rows


def clear_cache() -> None:
    with _lock:
        _cache.clear()
