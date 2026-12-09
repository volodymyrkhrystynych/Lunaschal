"""What the user drew on a day's map: strokes in latitude/longitude, so a line
drawn around a park stays around the park whatever the map's framing.

The phone draws on a native map (apple/App/DayMapView.swift) and converts each
finished stroke from screen points to coordinates; the server only stores and
validates them, and paints them into the day's picture (render.py) so the feed
card and the web show the same drawing.

Saving is a compare-and-set on `revision`, the newspaper markup's pattern
(backend/routes/newspaper_issues.py): a save based on a revision that is no
longer current is refused with the current drawing, and the phone merges by
stroke id and retries. Every stroke carries a client-minted id for that.
"""
import json
import math
import re
import threading
import time

MAX_STROKES = 2000
MAX_STROKE_POINTS = 10_000
MAX_POINTS = 100_000
TOOLS = ('pen', 'highlight')
MIN_WIDTH, MAX_WIDTH = 0.5, 60.0  # screen points, as drawn

_ID = re.compile(r'^[A-Za-z0-9_-]{8,64}$')
_COLOR = re.compile(r'^#[0-9a-fA-F]{6}$')

lock = threading.Lock()


def _finite(value) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('not a finite number')
    return float(value)


def validate(strokes) -> list[dict]:
    """Rebuild the strokes from what is allowed, or raise ValueError."""
    if not isinstance(strokes, list):
        raise ValueError('strokes must be a list')
    if len(strokes) > MAX_STROKES:
        raise ValueError(f'more than {MAX_STROKES} strokes')
    out, total, seen = [], 0, set()
    for i, stroke in enumerate(strokes):
        if not isinstance(stroke, dict):
            raise ValueError(f'stroke {i} is not an object')
        sid = stroke.get('id')
        if not isinstance(sid, str) or not _ID.match(sid):
            raise ValueError(f'stroke {i} has no valid id')
        if sid in seen:
            raise ValueError(f'stroke id {sid} appears twice')
        seen.add(sid)
        tool = stroke.get('tool', 'pen')
        if tool == 'highlighter':
            tool = 'highlight'
        if tool not in TOOLS:
            raise ValueError(f'stroke {i} tool must be pen or highlight')
        color = stroke.get('color')
        if not isinstance(color, str) or not _COLOR.match(color):
            raise ValueError(f'stroke {i} color must be #rrggbb')
        width = _finite(stroke.get('width'))
        if not MIN_WIDTH <= width <= MAX_WIDTH:
            raise ValueError(f'stroke {i} width out of range')
        points = stroke.get('points')
        if not isinstance(points, list) or not 1 <= len(points) <= MAX_STROKE_POINTS:
            raise ValueError(f'stroke {i} needs 1 to {MAX_STROKE_POINTS} points')
        total += len(points)
        if total > MAX_POINTS:
            raise ValueError(f'more than {MAX_POINTS} points in all')
        clean = []
        for p in points:
            if not isinstance(p, list) or len(p) not in (2, 3):
                raise ValueError(f'stroke {i} has a malformed point')
            lat, lon = _finite(p[0]), _finite(p[1])
            if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                raise ValueError(f'stroke {i} has a point out of range')
            point = [round(lat, 7), round(lon, 7)]
            if len(p) == 3:
                pressure = _finite(p[2])
                if not 0 <= pressure <= 1:
                    raise ValueError(f'stroke {i} pressure must be 0..1')
                point.append(round(pressure, 3))
            clean.append(point)
        out.append({'id': sid, 'tool': tool, 'color': color.lower(), 'width': round(width, 2),
                    'points': clean})
    return out


def read(db, day: str) -> dict:
    row = db.execute('SELECT strokes, revision FROM location_drawings WHERE day_key=?', (day,)).fetchone()
    if row is None:
        return {'revision': 0, 'strokes': []}
    return {'revision': row['revision'], 'strokes': json.loads(row['strokes'])}


def revisions(db) -> dict[str, int]:
    """Every drawn day's revision: what the map versions hash, in one query."""
    return {r['day_key']: r['revision'] for r in db.execute('SELECT day_key, revision FROM location_drawings')}


def save(db, day: str, base_revision: int, strokes: list[dict]) -> int | None:
    """Store `strokes` if `base_revision` is still current. The new revision,
    or None when another device saved first."""
    with lock:
        db.execute('INSERT OR IGNORE INTO location_drawings (day_key, strokes, revision, updated_at)'
                   " VALUES (?, '[]', 0, ?)", (day, int(time.time())))
        cursor = db.execute('UPDATE location_drawings SET strokes=?, revision=revision+1, updated_at=?'
                            ' WHERE day_key=? AND revision=?',
                            (json.dumps(strokes, separators=(',', ':')), int(time.time()), day, base_revision))
        db.commit()
    return base_revision + 1 if cursor.rowcount else None
