"""The wall dashboard: its page and its one read-only data endpoint.

`GET /wall` serves `wall/index.html`. The page carries no data, so like every
non-`/api/` path it needs no session. `GET /api/wall` is exempt from the session
check (backend/app.py `_EXEMPT_PATHS`) and guarded instead by its own
`WALL_TOKEN`, sent as `Authorization: Bearer …`. That token can read this one
payload and nothing else, so the kiosk never holds the user's password or a
session cookie. No token configured means the endpoint is off, not open.
The kiosk passes the token in the page URL's fragment (`/wall#token=…`), which
the browser never sends to the server or writes to its logs.
"""
import hmac
import os
from pathlib import Path

from flask import Blueprint, abort, jsonify, request, send_file

from backend import wall
from backend.db.connection import get_db

bp = Blueprint('wall', __name__)

PAGE = Path(__file__).resolve().parents[2] / 'wall' / 'index.html'
RADAR_BASE = './data/wall/radar-base.jpg'


def _authorized(header: str | None) -> bool:
    expected = os.environ.get('WALL_TOKEN', '')
    if not expected or not header or not header.startswith('Bearer '):
        return False
    return hmac.compare_digest(header[len('Bearer '):].strip().encode(), expected.encode())


@bp.get('/wall')
def page():
    # no-cache: the kiosk reloads into a new deploy instead of a stale copy.
    response = send_file(PAGE, mimetype='text/html', max_age=0)
    response.headers['Cache-Control'] = 'no-cache'
    return response


@bp.get('/wall/radar-base.jpg')
def radar_base():
    """The darkened OpenStreetMap image under the radar loop, drawn for one
    Home and so kept out of the repo: `./data/wall/radar-base.jpg`, or
    `WALL_RADAR_BASE`. Absent, the page draws the radar on its plain dark
    background."""
    # Absolute against the server's working directory, like every other data
    # root: send_file resolves a relative path against the app's root_path
    # (backend/), which is not where ./data is.
    path = os.path.abspath(os.environ.get('WALL_RADAR_BASE') or RADAR_BASE)
    if not os.path.isfile(path):
        abort(404)
    return send_file(path, mimetype='image/jpeg', max_age=86400)


@bp.get('/api/wall')
def data():
    if not _authorized(request.headers.get('Authorization')):
        return jsonify({'error': 'Unauthorized'}), 401
    response = jsonify(wall.build(get_db()))
    response.headers['Cache-Control'] = 'no-store'
    return response
