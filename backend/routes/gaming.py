"""The gaming lock's REST surface: its state, its settings, the override,
and buying an hour more from the Gaming lock screen.

The normal way to unlock is the chat — `end_workday` stages an `unlock_gaming`
card and accepting it lifts the lock (backend/routes/chat.py). The override
here is the way round the review, and costs a reason and a missed item in the
day's review. See backend/gaming/lock.py.
"""
from flask import Blueprint, jsonify, request

from backend.db.connection import get_db
from backend.gaming import lock

bp = Blueprint('gaming', __name__, url_prefix='/api/gaming')


@bp.errorhandler(ValueError)
def invalid(error):
    return jsonify({'error': str(error)}), 400


@bp.get('')
def get_status():
    return jsonify(lock.status(get_db()))


@bp.patch('/settings')
def patch_settings():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise ValueError('expected a JSON object')
    db = get_db()
    lock.update_settings(db, body)
    return jsonify(lock.status(db))


@bp.post('/override')
def override():
    body = request.get_json(silent=True) or {}
    reason = body.get('reason')
    if not isinstance(reason, str):
        raise ValueError('reason required')
    db = get_db()
    state = lock.lift(db, 'override', reason=reason)
    if body.get('pauseInference') is True:
        from backend.routes.settings import pause_inference_now
        pause_inference_now()
    return jsonify(state)


@bp.post('/extend')
def extend():
    """An hour more for a to-do finished since the session last grew — the
    same trade the chat's Another hour card makes. With no `id`, the hour is
    free only when no to-do is open."""
    body = request.get_json(silent=True) or {}
    if body.get('skip') is True:
        # A skip point instead of a to-do and the exercise (backend/gaming/skips.py).
        return jsonify(lock.extend(get_db(), None, skip=True))
    choice = None
    if body.get('id') is not None:
        if body.get('kind') not in lock.CHOICE_KINDS or not isinstance(body.get('id'), str):
            raise ValueError("kind must be 'todo', 'chat_todo' or 'habit', with an id")
        choice = {'kind': body['kind'], 'id': body['id']}
    return jsonify(lock.extend_with(get_db(), choice))


@bp.put('/exercise')
def log_exercise():
    """Log one of the next step's exercises from a card: `{name, reps}` makes
    what the card logged for it exactly `reps` (0 takes it back out). The
    tick sends the target; the reps field sends what was typed. The sets are
    real workout sets (backend/gaming/exercise.py set_reps). Returns the
    step's exercise state."""
    body = request.get_json(silent=True)
    if not isinstance(body, dict) or not isinstance(body.get('name'), str):
        raise ValueError('expected {"name": ..., "reps": ...}')
    step = body.get('step')
    if step is not None and (isinstance(step, bool) or not isinstance(step, int)):
        raise ValueError('step must be a whole number')
    return jsonify(lock.log_exercise(get_db(), body['name'], body.get('reps'), step))
