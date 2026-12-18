"""The away profile's REST surface: what it is doing, and its settings.

The loop does the work (backend/away/scheduler.py); this only reports and
configures. See backend/away/controller.py for what each profile means.
"""
import time

from flask import Blueprint, jsonify, request

from backend.away import presence, profile
from backend.db.connection import get_db
from backend.host import desktop_features

bp = Blueprint('away', __name__, url_prefix='/api/away')


@bp.errorhandler(ValueError)
def invalid(error):
    return jsonify({'error': str(error)}), 400


def status(db) -> dict:
    state = profile.state(db)
    try:
        seen = presence.read(db, time.time())
        reading = {'state': seen.state, 'reason': seen.reason, 'at': seen.evidence_ts}
    except Exception as e:                  # a status page must not 500 on a bad trail
        reading = {'state': 'unknown', 'reason': f'could not read the trail: {e}', 'at': None}
    return {
        'settings': profile.settings(db),
        'state': {'applied': state['applied'], 'appliedAt': state['applied_at'],
                  'pendingSince': state['pending_since'], 'homeModel': state['home_model'],
                  'closedApps': [e.get('name') for e in state['snapshot']],
                  'lastError': state['last_error']},
        'presence': reading,
        'desktopFeatures': desktop_features(),
    }


@bp.get('')
def get_status():
    return jsonify(status(get_db()))


@bp.patch('/settings')
def patch_settings():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ValueError('expected a JSON object')
    if (body.get('enabled') is True or body.get('mode') in ('away',)) and not desktop_features():
        raise ValueError('The away profile closes windows on the desktop, and this server is not it')
    db = get_db()
    profile.update_settings(db, body)
    return jsonify(status(db))
