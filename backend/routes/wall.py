"""The Surface's wall dashboard: its page, its one read, and its mode.

The page is served by Flask at /wall (a blueprint route outranks the SPA
catch-all), so the kiosk just opens `http://<luna>/wall`. It is a page of its
own rather than a view in the React app: it runs for weeks unattended on a
3.7 GB tablet, and wants none of the app's shell. See
docs/home-server/README.md, section 5.

No token of its own yet: /api/wall sits behind the ordinary check_auth, which
is open off network mode and on localhost, where Luna will run once it moves
onto the Surface.
"""
import os

from flask import Blueprint, abort, jsonify, request, send_from_directory

from backend.db.connection import get_db
from backend.wall import payload

bp = Blueprint('wall', __name__)

STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), 'wall', 'static')


def wall_root() -> str:
    """Where the radar's base map lives. It is drawn once for Home and copied
    here; the page draws the radar on a plain background without it."""
    return os.environ.get('WALL_ROOT', './data/wall')


@bp.get('/api/wall')
def read_wall():
    return jsonify(payload.build(get_db()))


@bp.get('/api/wall/settings')
def get_wall_settings():
    return jsonify({'mode': payload.get_mode(get_db())})


@bp.patch('/api/wall/settings')
def update_wall_settings():
    body = request.get_json(silent=True) or {}
    mode = body.get('mode')
    if mode not in payload.MODES:
        return jsonify({'error': f'mode must be one of {", ".join(payload.MODES)}'}), 400
    return jsonify({'mode': payload.set_mode(get_db(), mode)})


@bp.get('/wall')
@bp.get('/wall/')
def page():
    response = send_from_directory(STATIC_DIR, 'index.html')
    # The kiosk runs for weeks; a reload must pick up a new build of the page.
    response.headers['Cache-Control'] = 'no-cache'
    return response


@bp.get('/wall/radar-base.jpg')
def radar_base():
    root = os.path.abspath(wall_root())
    if not os.path.isfile(os.path.join(root, 'radar-base.jpg')):
        abort(404)
    return send_from_directory(root, 'radar-base.jpg')
