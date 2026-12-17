"""A day's trail as the Journal sees it: the feed's list of days, and the
picture for one of them, drawn on first view and cached until its inputs move.

The picture is derived, never stored as a record. Its file name carries a
*version*, a hash of everything drawn into it (the day's fixes, where each
entry, meal, purchase and event pinned on it landed, the renderer itself), so a point uploaded late or an
entry written after the last view changes the URL rather than serving a stale
image under the old one. That is what makes "redrawn if late data arrives"
free: there is no job to schedule and nothing to invalidate.
"""
import hashlib
import logging
import time
from collections import OrderedDict
from datetime import datetime, timezone

from backend.day_boundary import day_bounds, day_key_for
from backend.db.connection import get_db
from backend.journal_moment import journal_moment
from backend.location import commute, drawing, pins, render, tiles, trail, whereabouts
from backend.location.storage import location_root, map_path
from backend.place_roles import list_periods, roles_for_day

log = logging.getLogger(__name__)

# Bump when the drawing changes, so every cached map is redrawn on next view.
RENDER_VERSION = 5


_FIX_COLUMNS = 'id, fix_ts, latitude, longitude, kind, accuracy_m, departed_ts, place_id, activity'


# WorkoutRoute.swift's point ids: wr-<route UUID>-<index>.
_ROUTE_PREFIX = 'wr-'


def to_fix(r) -> trail.Fix:
    return trail.Fix(r['fix_ts'], r['latitude'], r['longitude'], r['kind'], r['accuracy_m'],
                     r['departed_ts'], r['place_id'], r['activity'],
                     r['id'].rsplit('-', 1)[0] if r['id'].startswith(_ROUTE_PREFIX) else None)


def fixes(day: str) -> list[trail.Fix]:
    """The day's fixes as every reader sees them -- the map, the commutes, the
    briefing -- with the phone's and a Watch route's tracks already reconciled."""
    rows = get_db().execute(
        f'SELECT {_FIX_COLUMNS} FROM location_points WHERE day_key=? ORDER BY fix_ts', (day,)).fetchall()
    return trail.prefer_routes([to_fix(r) for r in rows])


def day_pins(day: str, now: float | None = None) -> list[pins.Pin]:
    """Everything recorded that day, placed where the phone was (pins.py)."""
    return pins.day_pins(day, time.time() if now is None else now)


def _pins_by_day(rows, now: float) -> dict[str, list[pins.Pin]]:
    """One pin pass over the span of `rows` (_DAY_STATS rows), grouped by day."""
    days = [r['day_key'] for r in rows]
    if not days:
        return {}
    return pins.by_day(pins.pins_between(day_bounds(min(days))[0], day_bounds(max(days))[1], now))


def _version(point_stats: tuple, day_pins: list, roles: list, drawn: int = 0) -> str:
    # The role places are drawn into the picture (home and work visits are
    # coloured), so a new Home, or a corrected Work radius, is a new picture.
    # So is every saved drawing: `drawn` is its revision.
    h = hashlib.sha1(repr((RENDER_VERSION, tuple(point_stats), drawn,
                           pins.version_key(day_pins),
                           sorted(roles, key=lambda r: r.place_id))).encode())
    return h.hexdigest()[:16]


_DAY_STATS = ('SELECT day_key, COUNT(*) AS n, MAX(received_at) AS received, MAX(fix_ts) AS last_fix,'
              ' COUNT(departed_ts) AS departures,'
              ' SUM(kind = \'visit\' AND COALESCE(departed_ts, ?) - fix_ts >= ?) AS places'
              ' FROM location_points')


def _stats_key(row) -> tuple:
    return (row['n'], row['received'], row['last_fix'], row['departures'])


def version(day: str) -> str | None:
    """The current picture's version, or None when the day has no trail."""
    now = time.time()
    row = get_db().execute(_DAY_STATS + ' WHERE day_key=? GROUP BY day_key',
                           (now, trail.MIN_DWELL_S, day)).fetchone()
    if row is None:
        return None
    return _version(_stats_key(row), day_pins(day, now), roles_for_day(list_periods(get_db()), day),
                    drawing.read(get_db(), day)['revision'])


def image_url(day: str, ver: str) -> str:
    return f'/api/location/days/{day}/map.png?v={ver}'


def journal_days() -> list[dict]:
    """One card per day the phone recorded a trail, newest first.

    Only days with a trail: a located entry on its own was already on the map
    the entry's own card shows, and a card for every such day would fill years
    of history the moment this shipped. Each card sits at the last second of
    its day (journal_moment's `unworked_at_day_end`), so it reads as the day's
    summary, above that day's last entry.
    """
    db = get_db()
    now = time.time()
    rows = db.execute(_DAY_STATS + ' GROUP BY day_key ORDER BY day_key DESC',
                      (now, trail.MIN_DWELL_S)).fetchall()
    by_day = _pins_by_day(rows, now)
    drawn = drawing.revisions(db)
    periods = list_periods(db)
    out = []
    for row in rows:
        day = row['day_key']
        day_pins_ = by_day.get(day, [])
        roles = roles_for_day(periods, day)
        ver = _version(_stats_key(row), day_pins_, roles, drawn.get(day, 0))
        pin_counts = pins.counts(day_pins_)
        summary = day_summary(day, ver, roles, now)
        at = journal_moment(None, day_bounds(day)[0], unworked_at_day_end=True)
        out.append({
            'date': day,
            'archivedAt': datetime.fromtimestamp(at, tz=timezone.utc).isoformat(),
            'pointCount': row['n'],
            'placeCount': row['places'] or 0,
            # Journal entries only: what older phone builds read.
            'entryCount': pin_counts['journal'],
            'pinCounts': pin_counts,
            'imageUrl': image_url(day, ver),
            'drawn': drawn.get(day, 0) > 0,
            'whereabouts': summary['whereabouts'],
            'commutes': summary['commutes'],
        })
    return out


# Derived per-day summaries, keyed by the day's picture version: that hash
# already moves with every input (fixes, roles), so a stale entry is simply
# never asked for again. Today is never cached — an ongoing stay grows.
_SUMMARIES: OrderedDict[tuple[str, str], dict] = OrderedDict()
_SUMMARY_LIMIT = 1000


def day_summary(day: str, ver: str | None, roles: list, now: float) -> dict:
    """{whereabouts, commutes} for one day — what the map card says in words,
    and what the weekly patterns are built from."""
    key = (day, ver or '')
    cacheable = ver is not None and day != day_key_for(int(now))
    if cacheable and key in _SUMMARIES:
        _SUMMARIES.move_to_end(key)
        return _SUMMARIES[key]
    result = {'whereabouts': None, 'commutes': []}
    if roles:
        day_fixes = fixes(day)
        stays = whereabouts.stays(day_fixes, roles, now)
        result = {'whereabouts': whereabouts.summarize(stays, day_bounds(day), now),
                  'commutes': commute.commutes(stays, day_fixes)}
    if cacheable:
        _SUMMARIES[key] = result
        while len(_SUMMARIES) > _SUMMARY_LIMIT:
            _SUMMARIES.popitem(last=False)
    return result


def summaries_since(start_day: str) -> list[tuple[str, dict]]:
    """(day, day_summary) for every trail day on or after `start_day`."""
    db = get_db()
    now = time.time()
    rows = db.execute(_DAY_STATS + ' WHERE day_key >= ? GROUP BY day_key ORDER BY day_key',
                      (now, trail.MIN_DWELL_S, start_day)).fetchall()
    periods = list_periods(db)
    by_day = _pins_by_day(rows, now)
    drawn = drawing.revisions(db)
    out = []
    for row in rows:
        day = row['day_key']
        roles = roles_for_day(periods, day)
        ver = _version(_stats_key(row), by_day.get(day, []), roles, drawn.get(day, 0))
        out.append((day, day_summary(day, ver, roles, now)))
    return out


def map_png(day: str) -> tuple[bytes, str] | None:
    """The day's picture and its version, drawn now if not already cached.
    None when the day has no trail."""
    ver = version(day)
    if ver is None:
        return None
    path = map_path(day, ver)
    try:
        return path.read_bytes(), ver
    except FileNotFoundError:
        pass
    now = time.time()
    cleaned = trail.clean(fixes(day))
    roles = roles_for_day(list_periods(get_db()), day)
    places = trail.places(cleaned, now)
    png = render.render(cleaned, trail.segments(cleaned), places,
                        day_pins(day, now), tiles.fetch_tile,
                        place_roles=[(m.role if (m := whereabouts.match(p, roles)) else None) for p in places],
                        strokes=drawing.read(get_db(), day)['strokes'])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_bytes(png)
        tmp.replace(path)
        # Older versions of this day are never served again.
        for old in path.parent.glob(f'{day}-*.png'):
            if old != path:
                old.unlink(missing_ok=True)
    except OSError as e:
        log.warning('could not cache day map %s: %s', path, e)
    return png, ver


def _polylines(segments: list[trail.Segment]) -> list[dict]:
    """Consecutive segments of one style and one kind joined into a line, so
    the phone draws a walk as one polyline rather than a hundred."""
    out: list[dict] = []
    for seg in segments:
        mode = seg.b.kind if seg.style == 'track' else None
        last = out[-1] if out else None
        if last and last['style'] == seg.style and last['mode'] == mode and last['_end'] is seg.a:
            last['coords'].append([seg.b.lat, seg.b.lon, seg.b.ts])
        else:
            out.append({'style': seg.style, 'mode': mode,
                        'coords': [[seg.a.lat, seg.a.lon, seg.a.ts], [seg.b.lat, seg.b.lon, seg.b.ts]]})
        out[-1]['_end'] = seg.b
    for line in out:
        del line['_end']
    return out


def geo(day: str) -> dict | None:
    """The day as data rather than a picture, for the phone's native map:
    the cleaned trail as polylines, the stays with their Home/Work role, the
    pins, and the drawing. None when the day has no trail."""
    db = get_db()
    now = time.time()
    raw = fixes(day)
    if not raw:
        return None
    cleaned = trail.clean(raw)
    roles = roles_for_day(list_periods(db), day)
    stays = []
    for p in trail.places(cleaned, now):
        match = whereabouts.match(p, roles)
        stays.append({'lat': p.lat, 'lon': p.lon, 'arrived': p.ts, 'departed': p.departed,
                      'role': match.role if match else None})
    return {
        'date': day,
        'lines': _polylines(trail.segments(cleaned)),
        # A day with fixes but no line between them (one fix, or only stays)
        # still shows where they were, as the picture does.
        'points': [[f.lat, f.lon, f.ts] for f in cleaned] if len(cleaned) < 2 else [],
        'stays': stays,
        'pins': [{'kind': p.kind, 'id': p.id, 'ts': p.ts, 'lat': p.lat, 'lon': p.lon, 'label': p.label}
                 for p in day_pins(day, now)],
        'drawing': drawing.read(db, day),
    }
