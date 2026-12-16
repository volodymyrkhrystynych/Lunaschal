"""What the day map pins: everything the user recorded that day, placed where
the phone was at that moment.

Four sources -- journal entries, meals, purchases, and calendar events (at
their start). Each is placed by the trail (`lookup.fix_near`), **not** by any
coordinates the row carries: the phone, Watch and iPad travel together, so the
trail is the one record of where a moment happened that every source shares,
and a single rule means a meal logged on the iPad and an entry dictated on the
Watch land on the same line the map draws. The row's own fix is only the
fallback for a moment the trail has nothing near (tracking off, phone dead),
and a calendar event has none, so it is left off the map instead.

Two kinds of row are not the user's moment and are skipped: a journal entry
filed for a merged pull request (dated at the merge, wherever the user was),
and a calendar event the work calendar wrote from the trail itself -- that one
is already the Work visit drawn on the map.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from backend.calendar_query import events_in_range
from backend.day_boundary import day_bounds, day_key_for
from backend.db.connection import get_db
from backend.location.lookup import fix_near

KINDS = ('journal', 'food', 'spending', 'calendar')
LABEL_MAX = 60


@dataclass(frozen=True)
class Pin:
    kind: str
    id: str
    ts: int
    lat: float
    lon: float
    label: str

    @property
    def coord(self) -> tuple[float, float]:
        return self.lat, self.lon


def _label(*parts) -> str:
    for part in parts:
        text = ' '.join(str(part or '').split())
        if text:
            return text if len(text) <= LABEL_MAX else text[:LABEL_MAX - 1].rstrip() + '…'
    return ''


def _money(cents) -> str:
    return f'${cents / 100:,.2f}' if cents else ''


def _rows(db, start: int, end: int) -> list[tuple]:
    """(kind, id, ts, own_lat, own_lon, label) for every recorded moment in [start, end)."""
    out = []
    for r in db.execute(
            'SELECT id, created_at, latitude, longitude, title, content FROM journal_entries'
            ' WHERE created_at >= ? AND created_at < ?'
            ' AND id NOT IN (SELECT entry_id FROM merged_prs WHERE entry_id IS NOT NULL)',
            (start, end)):
        out.append(('journal', r['id'], r['created_at'], r['latitude'], r['longitude'],
                    _label(r['title'], r['content'])))
    for r in db.execute(
            'SELECT id, created_at, latitude, longitude, dish, place, raw_content FROM food_entries'
            ' WHERE created_at >= ? AND created_at < ?', (start, end)):
        out.append(('food', r['id'], r['created_at'], r['latitude'], r['longitude'],
                    _label(r['dish'], r['raw_content'], r['place'])))
    for r in db.execute(
            'SELECT id, created_at, latitude, longitude, merchant, category, amount_cents FROM spending_logs'
            ' WHERE created_at >= ? AND created_at < ?', (start, end)):
        label = ' · '.join(p for p in (_label(r['merchant'], r['category']), _money(r['amount_cents'])) if p)
        out.append(('spending', r['id'], r['created_at'], r['latitude'], r['longitude'], label))
    out.extend(_calendar_rows(db, start, end))
    return out


def _calendar_rows(db, start: int, end: int) -> list[tuple]:
    """Timed occurrences whose start falls in [start, end), recurring ones expanded."""
    # A 4am day spans two calendar dates (its own from 04:00, the next to
    # 04:00), so the date window is widened a day each side and the exact
    # moments are filtered afterwards.
    first = datetime.fromtimestamp(start).date() - timedelta(days=1)
    last = datetime.fromtimestamp(end).date() + timedelta(days=1)
    written = {r['event_id'] for r in db.execute(
        'SELECT event_id FROM work_attendance WHERE event_id IS NOT NULL')}
    out = []
    for ev in events_in_range(db, first.isoformat(), last.isoformat()):
        if ev.get('all_day') or not ev.get('time') or ev['id'] in written:
            continue
        try:
            at = datetime.combine(date.fromisoformat(ev['date']),
                                  datetime.strptime(ev['time'], '%H:%M').time())
        except (TypeError, ValueError):
            continue
        ts = int(at.timestamp())
        if start <= ts < end:
            # The id names the occurrence, not the series: a daily event pinned
            # twice in a week is two pins, and the map's version must see both.
            out.append(('calendar', f"{ev['id']}@{ev['date']}", ts, None, None, _label(ev.get('title'))))
    return out


def pins_between(start: int, end: int, now: float) -> list[Pin]:
    """Every pin in [start, end), oldest first. Nothing in the future: a
    calendar event later today has not happened anywhere yet."""
    db = get_db()
    pins = []
    for kind, item_id, ts, own_lat, own_lon, label in _rows(db, start, min(end, int(now) + 1)):
        where = fix_near(db, ts)
        if where is None and own_lat is not None and own_lon is not None:
            where = (own_lat, own_lon)
        if where is not None:
            pins.append(Pin(kind, item_id, int(ts), where[0], where[1], label))
    pins.sort(key=lambda p: (p.ts, KINDS.index(p.kind), p.id))
    return pins


def day_pins(day: str, now: float) -> list[Pin]:
    return pins_between(*day_bounds(day), now)


def by_day(pins: list[Pin]) -> dict[str, list[Pin]]:
    out: dict[str, list[Pin]] = {}
    for p in pins:
        out.setdefault(day_key_for(p.ts), []).append(p)
    return out


def counts(pins: list[Pin]) -> dict[str, int]:
    return {kind: sum(1 for p in pins if p.kind == kind) for kind in KINDS}


def version_key(pins: list[Pin]) -> list[tuple]:
    """What the map's version hashes: where each pin landed. Coordinates
    rather than ids alone, because a pin moves when a late trail upload gives
    its moment a closer fix."""
    return [(p.kind, p.id, p.ts, round(p.lat, 6), round(p.lon, 6)) for p in pins]
