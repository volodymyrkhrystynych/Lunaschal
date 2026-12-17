"""The location trail (backend/location/): the phone's upload route, the
Journal's list of mapped days, and each day's picture."""
import logging
import re
import threading
from datetime import date, timedelta

from flask import Blueprint, Response, jsonify, request, send_file

from backend.day_boundary import day_key_for
from backend.db.connection import get_db
from backend.food import location as meal_location
from backend.journal import location as entry_location
from backend.location import days, drawing, ingest, patterns, timelapse, work_calendar

log = logging.getLogger(__name__)

bp = Blueprint('location', __name__, url_prefix='/api/location')

_DAY = re.compile(r'^\d{4}-\d{2}-\d{2}$')


@bp.post('/points')
def upload_points():
    try:
        result = ingest.ingest(request.get_json(silent=True))
    except ingest.BatchError as e:
        return jsonify({'error': str(e)}), 400
    stay_days, span = result.pop('stayDays'), result.pop('span')
    db = get_db()
    # The points are stored; the phone must get its ack and drop them, so
    # nothing derived below may fail the request. Each is redone by the next
    # upload that touches the same days.
    try:
        work_calendar.sync_days(db, stay_days)
    except Exception:
        log.exception('work calendar sync failed for %s', stay_days)
    if span:
        try:
            meal_location.fill_between(db, *span)
            entry_location.fill_between(db, *span)
        except Exception:
            log.exception('location fill failed for %s', span)
    return jsonify(result)


@bp.get('/journal')
def journal():
    return jsonify(days.journal_days())


@bp.get('/patterns')
def location_patterns():
    """Weekly office days, hours at work and commute times over the last
    `days` days (default 8 weeks)."""
    try:
        span = min(max(int(request.args.get('days', 56)), 7), 366)
    except ValueError:
        return jsonify({'error': 'days must be a number'}), 400
    start = (date.fromisoformat(day_key_for()) - timedelta(days=span - 1)).isoformat()
    result = patterns.build(days.summaries_since(start))
    return jsonify({**result, 'days': span, 'since': start})


@bp.get('/days/<day>/map.png')
def day_map(day: str):
    if not _DAY.match(day):
        return jsonify({'error': 'day must be YYYY-MM-DD'}), 400
    drawn = days.map_png(day)
    if drawn is None:
        return jsonify({'error': 'no trail recorded that day'}), 404
    png, ver = drawn
    resp = Response(png, mimetype='image/png')
    # A URL naming the current version names these exact bytes forever; any
    # other URL (no ?v=, or an old one) must be asked again next time.
    resp.headers['Cache-Control'] = ('private, max-age=31536000, immutable'
                                     if request.args.get('v') == ver else 'no-cache')
    return resp


@bp.get('/days/<day>/geo')
def day_geo(day: str):
    """The day for the phone's native map (DayMapView.swift)."""
    if not _DAY.match(day):
        return jsonify({'error': 'day must be YYYY-MM-DD'}), 400
    data = days.geo(day)
    if data is None:
        return jsonify({'error': 'no trail recorded that day'}), 404
    return jsonify(data)


@bp.put('/days/<day>/drawing')
def save_drawing(day: str):
    """Compare-and-set on `revision`: 409 with the current drawing when another
    device saved first, so the phone can merge by stroke id and retry."""
    if not _DAY.match(day):
        return jsonify({'error': 'day must be YYYY-MM-DD'}), 400
    if request.content_length and request.content_length > 8 * 1024 * 1024:
        return jsonify({'error': 'drawing is too large'}), 413
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or type(body.get('revision')) is not int:
        return jsonify({'error': 'a drawing revision is required'}), 400
    try:
        strokes = drawing.validate(body.get('strokes'))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    db = get_db()
    revision = drawing.save(db, day, body['revision'], strokes)
    if revision is None:
        return jsonify({'error': 'the drawing changed on another device', 'current': drawing.read(db, day)}), 409
    ver = days.version(day)
    # The card's picture now has the drawing in it, under a new URL.
    return jsonify({'revision': revision, 'imageUrl': days.image_url(day, ver) if ver else None})


@bp.get('/timelapses')
def timelapses():
    """Every month with a rendered video, as the Journal feed's cards."""
    return jsonify(timelapse.journal_months())


def _timelapse_file(month: str, suffix: str, mimetype: str):
    path = timelapse.current_file(month)
    if path is None:
        return jsonify({'error': 'no video for that month'}), 404
    path = timelapse.poster_path(path) if suffix == 'jpg' else path
    if not path.is_file():
        return jsonify({'error': 'no video for that month'}), 404
    # Ranged and conditional: AVPlayer and <video> both seek by Range.
    resp = send_file(path, mimetype=mimetype, conditional=True)
    ver = path.stem[len(month) + 1:]
    resp.headers['Cache-Control'] = ('private, max-age=31536000, immutable'
                                     if request.args.get('v') == ver else 'no-cache')
    return resp


@bp.get('/timelapses/<month>.mp4')
def timelapse_video(month: str):
    return _timelapse_file(month, 'mp4', 'video/mp4')


@bp.get('/timelapses/<month>.jpg')
def timelapse_poster(month: str):
    return _timelapse_file(month, 'jpg', 'image/jpeg')


@bp.post('/timelapses/<month>')
def render_timelapse(month: str):
    """Render a month now, in the background: for months before the
    scheduler's three, or to redo one without waiting for the morning."""
    try:
        timelapse.month_days(month)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    if month >= timelapse.month_key(day_key_for()):
        return jsonify({'error': 'that month is not over yet'}), 400
    if timelapse.version(month) is None:
        return jsonify({'error': 'no trail recorded that month'}), 404
    if timelapse.is_current(month):
        return jsonify({'status': 'current'})

    def work():
        try:
            timelapse.render_month(month)
        except Exception:
            log.exception('timelapse %s failed', month)

    threading.Thread(target=work, daemon=True, name=f'timelapse-{month}').start()
    return jsonify({'status': 'rendering'}), 202
