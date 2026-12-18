"""A month of movement as a video: the trail drawn over one fixed map, day by
day, with a dot for where the phone was and the day's pins appearing as their
moments pass.

Rendered by the server with Pillow (the same tiles, colours and framing as
the day maps, render.py) and encoded by ffmpeg, frames piped in as raw RGB.
Like the day pictures it is derived, never a record: its file name carries a
version hashed from the month's trail and pins, so a point uploaded late
makes the file stale and the scheduler (timelapse_scheduler.py) draws it again.

Time is not linear. A day is a fixed number of frames, and inside it the
frames are spent where the phone moved: five-minute stretches with movement
weigh `MOVING_WEIGHT` times a still one, so a night at home passes in a blink
and the walk to work is watchable.

    python -m backend.location.timelapse 2026-11     # render one month now
"""
import bisect
import hashlib
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from PIL import Image, ImageDraw

from backend.day_boundary import day_bounds, day_key_for
from backend.db.connection import get_db
from backend.location import pins, render, tiles, trail
from backend.location.storage import location_root

log = logging.getLogger(__name__)

# Bump when the drawing changes, so every month is rendered again.
RENDER_VERSION = 1

SIZE = (1280, 720)
PAD = 60
FPS = 30
FRAMES_PER_DAY = 48          # 1.6 s a day: about 50 s for a month
EMPTY_DAY_FRAMES = 6         # a day with no trail still ticks past
HOLD_FRAMES = 2 * FPS        # the finished month, held at the end
BIN_S = 5 * 60
MOVING_WEIGHT = 12.0
# Coordinates outside these quantiles don't set the framing: one trip out of
# town would otherwise shrink the month's home streets to a dot. Only once
# there are enough fixes for a quantile to mean anything.
FRAME_QUANTILE = 0.02
FRAME_MIN_FIXES = 50

PAST = (*render.ROUTE, 110)
TODAY = (*render.ROUTE, 255)
HEAD = (220, 38, 38)

_MONTH = re.compile(r'^\d{4}-(0[1-9]|1[0-2])$')
_render_lock = threading.Lock()


class TimelapseUnavailable(RuntimeError):
    """ffmpeg is missing or failed; nothing was written."""


# --- the month's data ---

def month_days(month: str) -> list[str]:
    if not _MONTH.match(month):
        raise ValueError('month must be YYYY-MM')
    first = date.fromisoformat(f'{month}-01')
    nxt = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return [(first + timedelta(days=i)).isoformat() for i in range((nxt - first).days)]


def month_key(day: str) -> str:
    return day[:7]


@dataclass
class Day:
    key: str
    start: int
    end: int
    fixes: list[trail.Fix]
    segments: list[trail.Segment]
    pins: list[pins.Pin]


def _load(month: str, now: float) -> list[Day]:
    from backend.location import days as day_maps  # days imports render; keep the module graph flat
    keys = month_days(month)
    lo, hi = day_bounds(keys[0])[0], day_bounds(keys[-1])[1]
    by_day = pins.by_day(pins.pins_between(lo, hi, now))
    out = []
    for key in keys:
        cleaned = trail.clean(day_maps.fixes(key))
        out.append(Day(key, *day_bounds(key), cleaned, trail.segments(cleaned), by_day.get(key, [])))
    return out


_STATS = ('SELECT COUNT(*) AS n, MAX(received_at) AS received, MAX(fix_ts) AS last_fix,'
          ' COUNT(departed_ts) AS departures FROM location_points WHERE day_key BETWEEN ? AND ?')


def version(month: str, now: float | None = None) -> str | None:
    """The month's current video version, or None when it has no trail."""
    keys = month_days(month)
    row = get_db().execute(_STATS, (keys[0], keys[-1])).fetchone()
    if not row['n']:
        return None
    lo, hi = day_bounds(keys[0])[0], day_bounds(keys[-1])[1]
    month_pins = pins.pins_between(lo, hi, now if now is not None else datetime.now().timestamp())
    h = hashlib.sha1(repr((RENDER_VERSION, tuple(row), pins.version_key(month_pins))).encode())
    return h.hexdigest()[:16]


def months_with_trail() -> list[str]:
    return [r['m'] for r in get_db().execute(
        'SELECT DISTINCT substr(day_key, 1, 7) AS m FROM location_points ORDER BY m')]


# --- time ---

def frame_times(start: float, end: float, moving: list[tuple[float, float]], frames: int) -> list[float]:
    """`frames` moments across [start, end), spent where the phone moved.

    The span is cut into BIN_S bins; a bin overlapping any interval in
    `moving` weighs MOVING_WEIGHT, any other 1. Frame i is the moment at
    which the cumulative weight reaches (i + 0.5) / frames of the total —
    so with no movement the frames are evenly spaced.
    """
    if frames <= 0 or end <= start:
        return []
    n = max(1, math.ceil((end - start) / BIN_S))
    edges = [start + i * (end - start) / n for i in range(n + 1)]
    weights = []
    for i in range(n):
        a, b = edges[i], edges[i + 1]
        weights.append(MOVING_WEIGHT if any(x < b and y > a for x, y in moving) else 1.0)
    cum = [0.0]
    for w in weights:
        cum.append(cum[-1] + w)
    total = cum[-1]
    out = []
    for i in range(frames):
        target = (i + 0.5) / frames * total
        j = min(max(bisect.bisect_right(cum, target) - 1, 0), n - 1)
        within = (target - cum[j]) / weights[j]
        out.append(edges[j] + within * (edges[j + 1] - edges[j]))
    return out


def moving_spans(segments: list[trail.Segment]) -> list[tuple[float, float]]:
    """When the phone was going somewhere: every segment that covers ground."""
    return [(_left(s.a), s.b.ts) for s in segments
            if s.b.ts > _left(s.a) and trail.distance_m(s.a, s.b) > 30]


def _left(fix: trail.Fix) -> float:
    """When the phone set off from `fix`. A stay is dated at its arrival, so a
    day at the office would otherwise count as movement until the trip home."""
    if fix.kind in trail.STAY_KINDS and fix.departed:
        return max(fix.ts, fix.departed)
    return fix.ts


def position_at(fixes: list[trail.Fix], t: float) -> tuple[float, float] | None:
    """Where the phone was at `t`: interpolated between the fixes around it,
    the last fix after the day's last, None before the first."""
    if not fixes or t < fixes[0].ts:
        return None
    i = bisect.bisect_right([f.ts for f in fixes], t)
    if i >= len(fixes):
        last = fixes[-1]
        return last.lat, last.lon
    a, b = fixes[i - 1], fixes[i]
    left = _left(a)
    if t <= left:
        return a.lat, a.lon
    f = (t - left) / (b.ts - left) if b.ts > left else 1.0
    return a.lat + (b.lat - a.lat) * f, a.lon + (b.lon - a.lon) * f


# --- framing ---

def _quantile(values: list[float], q: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, max(0, round(q * (len(values) - 1))))]


def framing_coords(days: list[Day]) -> list[tuple[float, float]]:
    coords = [(f.lat, f.lon) for d in days for f in d.fixes]
    if len(coords) < FRAME_MIN_FIXES:
        return coords + [p.coord for d in days for p in d.pins]
    lats, lons = [c[0] for c in coords], [c[1] for c in coords]
    lo_lat, hi_lat = _quantile(lats, FRAME_QUANTILE), _quantile(lats, 1 - FRAME_QUANTILE)
    lo_lon, hi_lon = _quantile(lons, FRAME_QUANTILE), _quantile(lons, 1 - FRAME_QUANTILE)
    return [(lo_lat, lo_lon), (hi_lat, hi_lon)]


# --- drawing ---

class _Canvas:
    """One frame's layers: the map, earlier days (faded, drawn once each),
    the current day (drawn as its segments are passed), and on top the dot,
    the pins and the date."""

    def __init__(self, days: list[Day], size, fetch_tile):
        coords = framing_coords(days)
        self.size = size
        self.z, self.left, self.top = render.frame(coords, size, PAD)
        self.base = render.tile_base(self.z, self.left, self.top, size, fetch_tile).convert('RGBA')
        self.past = Image.new('RGBA', size, (0, 0, 0, 0))
        self.today = Image.new('RGBA', size, (0, 0, 0, 0))
        self.font = render._font(30)
        self.small = render._font(18)

    def px(self, lat, lon):
        x, y = render.world_px(lat, lon, self.z)
        return x - self.left, y - self.top

    def _line(self, layer, seg, fill, width):
        draw = ImageDraw.Draw(layer)
        a, b = self.px(seg.a.lat, seg.a.lon), self.px(seg.b.lat, seg.b.lon)
        if seg.style == 'jump':
            render._dashed(draw, a, b, (*fill[:3], fill[3] // 2), max(1, width // 2), dash=10, gap=8)
            return
        draw.line([a, b], fill=fill, width=width)
        r = width / 2
        for p in (a, b):
            draw.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=fill)

    def start_day(self):
        self.today = Image.new('RGBA', self.size, (0, 0, 0, 0))

    def end_day(self, day: Day):
        for seg in day.segments:
            self._line(self.past, seg, PAST, 3)

    def add_today(self, seg):
        self._line(self.today, seg, TODAY, 5)

    def compose(self, day: Day, t: float, head, passed_pins, progress: float) -> Image.Image:
        image = self.base.copy()
        image.alpha_composite(self.past)
        image.alpha_composite(self.today)
        draw = ImageDraw.Draw(image)
        for pin in passed_pins:
            x, y = self.px(pin.lat, pin.lon)
            colour = render.PIN_COLOURS.get(pin.kind, render.ENTRY)
            r = 7
            shape = draw.rounded_rectangle if pin.kind == 'calendar' else draw.ellipse
            shape([x - r - 2, y - r - 2, x + r + 2, y + r + 2], fill=render.WHITE)
            shape([x - r, y - r, x + r, y + r], fill=colour)
        if head is not None:
            x, y = self.px(*head)
            draw.ellipse([x - 14, y - 14, x + 14, y + 14], fill=(*HEAD, 70))
            draw.ellipse([x - 8, y - 8, x + 8, y + 8], fill=render.WHITE)
            draw.ellipse([x - 6, y - 6, x + 6, y + 6], fill=HEAD)
        when = datetime.fromtimestamp(t)
        label = when.strftime('%a %-d %b') if sys.platform != 'win32' else when.strftime('%a %d %b')
        clock = when.strftime('%H:%M')
        draw.rounded_rectangle([16, 16, 260, 98], radius=12, fill=(255, 255, 255, 225))
        draw.text((30, 24), label, fill=(30, 30, 30), font=self.font)
        draw.text((30, 64), clock, fill=(90, 90, 90), font=self.small)
        # The month's progress, along the bottom.
        w, h = self.size
        draw.rectangle([0, h - 6, w, h], fill=(255, 255, 255, 160))
        draw.rectangle([0, h - 6, round(w * progress), h], fill=(*render.ROUTE, 255))
        render.attribution(image)
        return image


def frames(days: list[Day], size=SIZE, fetch_tile=None, frames_per_day=FRAMES_PER_DAY):
    """Every frame of the month, in order, as RGB images."""
    canvas = _Canvas(days, size, fetch_tile or tiles.fetch_tile)
    last_head = None
    total = len(days)
    image = None
    for index, day in enumerate(days):
        canvas.start_day()
        count = frames_per_day if day.fixes else EMPTY_DAY_FRAMES
        times = frame_times(day.start, day.end, moving_spans(day.segments), count)
        drawn = 0
        for t in times:
            while drawn < len(day.segments) and day.segments[drawn].b.ts <= t:
                canvas.add_today(day.segments[drawn])
                drawn += 1
            head = position_at(day.fixes, t) or last_head
            passed = [p for p in day.pins if p.ts <= t]
            progress = (index + (t - day.start) / (day.end - day.start)) / total
            image = canvas.compose(day, t, head, passed, progress)
            yield image.convert('RGB')
        canvas.end_day(day)
        if day.fixes:
            last_head = (day.fixes[-1].lat, day.fixes[-1].lon)
    if image is not None:
        # The whole month, every day faded alike, held at the end.
        canvas.start_day()
        last = days[-1]
        final = canvas.compose(last, last.end - 1, last_head, [], 1.0).convert('RGB')
        for _ in range(HOLD_FRAMES):
            yield final


# --- files ---

def video_path(month: str, ver: str) -> Path:
    if not _MONTH.match(month) or not re.fullmatch(r'[0-9a-f]{1,40}', ver):
        raise ValueError('bad month or version')
    return location_root() / 'timelapse' / f'{month}-{ver}.mp4'


def poster_path(video: Path) -> Path:
    return video.with_suffix('.jpg')


def current_file(month: str) -> Path | None:
    """The newest rendered video for `month`, current or not: a stale video
    is still worth watching until its replacement is done."""
    if not _MONTH.match(month):
        return None
    found = sorted((location_root() / 'timelapse').glob(f'{month}-*.mp4'), key=lambda p: p.stat().st_mtime)
    return found[-1] if found else None


def _untiled(ver: str) -> str:
    """The version a video gets when map tiles were missing from it: still
    worth watching, never current, so it is drawn again. Its own version,
    because the file is served as immutable and the redraw needs a new URL."""
    return ver + 'b'


def is_current(month: str) -> bool:
    ver = version(month)
    return ver is not None and video_path(month, ver).is_file()


def _encode(images, out: Path, size, fps=FPS) -> None:
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg is None:
        raise TimelapseUnavailable('ffmpeg is not installed')
    cmd = [ffmpeg, '-nostdin', '-loglevel', 'error', '-y',
           '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{size[0]}x{size[1]}', '-r', str(fps), '-i', '-',
           '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '23', '-pix_fmt', 'yuv420p',
           '-movflags', '+faststart', '-f', 'mp4', str(out)]
    if shutil.which('nice'):
        cmd = ['nice', '-n', '10', *cmd]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for image in images:
            proc.stdin.write(image.tobytes())
        proc.stdin.close()
        err = proc.stderr.read()
        if proc.wait(timeout=600) != 0:
            raise TimelapseUnavailable(f'ffmpeg failed: {err.decode(errors="replace")[-300:]}')
    except (BrokenPipeError, subprocess.TimeoutExpired) as e:
        proc.kill()
        err = proc.stderr.read() if proc.stderr else b''
        raise TimelapseUnavailable(f'ffmpeg failed: {err.decode(errors="replace")[-300:]}') from e
    finally:
        # Drawing a frame can raise too, and ffmpeg would wait on its stdin for good.
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        try:
            proc.stdin.close()
        except OSError:  # unsent bytes of a frame it will never read
            pass
        proc.stderr.close()


def render_month(month: str, *, size=SIZE, fetch_tile=None, frames_per_day=FRAMES_PER_DAY) -> Path | None:
    """Render `month` if its current version isn't on disk. The video's path,
    or None when the month has no trail. One render at a time."""
    with _render_lock:
        now = datetime.now().timestamp()
        ver = version(month, now)
        if ver is None:
            return None
        out = video_path(month, ver)
        if out.is_file():
            return out
        out.parent.mkdir(parents=True, exist_ok=True)
        _sweep_partials(out.parent)
        partial = out.with_name(f'.{out.stem}.{os.getpid()}.part.mp4')
        last = {}
        missing = []

        def tile(z, x, y):
            image = (fetch_tile or tiles.fetch_tile)(z, x, y)
            if image is None and tiles.tile_url():  # with tiles off, plain is the finished look
                missing.append((z, x, y))
            return image

        def keep_last(images):
            for image in images:
                last['image'] = image
                yield image

        days = _load(month, now)
        try:
            _encode(keep_last(frames(days, size, tile, frames_per_day)), partial, size)
            if missing:
                log.warning('timelapse %s: %d map tiles unavailable, will be drawn again', month, len(missing))
                out = video_path(month, _untiled(ver))
            if 'image' in last:
                last['image'].save(poster_path(out), 'JPEG', quality=85)
            os.replace(partial, out)
        finally:
            partial.unlink(missing_ok=True)
        for old in out.parent.glob(f'{month}-*'):
            if old.stem != out.stem:
                old.unlink(missing_ok=True)
        log.info('timelapse %s rendered: %s', month, out.name)
        return out


def _sweep_partials(folder: Path) -> None:
    """Files a render left when the server stopped under it. An hour old at
    least: one run from the command line may be going on beside this one."""
    for path in folder.glob('.*.part.mp4'):
        try:
            if time.time() - path.stat().st_mtime > 3600:
                path.unlink()
        except OSError:
            pass


def video_url(month: str, ver: str) -> str:
    return f'/api/location/timelapses/{month}.mp4?v={ver}'


def journal_months() -> list[dict]:
    """One card per month with a rendered video, newest first, filed at the
    last second of the month's last 4am day so it reads as the month's close."""
    out = []
    root = location_root() / 'timelapse'
    months = sorted({p.name[:7] for p in root.glob('*.mp4') if _MONTH.match(p.name[:7])}, reverse=True)
    for month in months:
        path = current_file(month)
        if path is None:
            continue
        ver = path.stem[len(month) + 1:]
        last_day = month_days(month)[-1]
        filed = day_bounds(last_day)[1] - 1
        out.append({
            'month': month,
            'archivedAt': datetime.fromtimestamp(filed, tz=timezone.utc).isoformat(),
            'videoUrl': video_url(month, ver),
            'posterUrl': f'/api/location/timelapses/{month}.jpg?v={ver}',
        })
    return out


def finished_months(today: str, back: int = 3) -> list[str]:
    """The `back` calendar months before the one `today` (a 4am day key) is in."""
    first = date.fromisoformat(today).replace(day=1)
    out = []
    for _ in range(back):
        first = (first - timedelta(days=1)).replace(day=1)
        out.append(first.strftime('%Y-%m'))
    return sorted(out)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    from backend.db.connection import init_db
    init_db()
    for m in sys.argv[1:] or finished_months(day_key_for())[-1:]:
        print(m, render_month(m))
