"""YouTube watch history API: the extension posts what it read off the history
page, the clients list it. See backend/youtube_history.py."""
from flask import Blueprint, jsonify, request

from backend import youtube_history

bp = Blueprint('youtube_history', __name__, url_prefix='/api/youtube-history')


@bp.get('')
def list_items():
    try:
        return jsonify(youtube_history.list_history(
            limit=request.args.get('limit', 200, type=int),
            offset=request.args.get('offset', 0, type=int),
            include_journaled=request.args.get('journaled', '1') != '0',
            day=request.args.get('day'),
        ))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400


@bp.get('/status')
def get_status():
    return jsonify(youtube_history.status())


@bp.post('/ingest')
def ingest():
    body = request.get_json(silent=True) or {}
    try:
        return jsonify(youtube_history.ingest(body.get('items')))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400


@bp.post('/<history_id>/dismiss')
def dismiss(history_id):
    if not youtube_history.dismiss(history_id):
        return jsonify({'error': 'Not found'}), 404
    return jsonify({'ok': True})


@bp.post('/<history_id>/restore')
def restore(history_id):
    if not youtube_history.restore(history_id):
        return jsonify({'error': 'Not found'}), 404
    return jsonify({'ok': True})


@bp.delete('')
def purge():
    """Forget stored history, sparing rows linked to a journal entry and rows
    the user hid (a re-sync would bring them back as new, unjournaled and
    visible). `?all=1` is the explicit full wipe. `?dismissed=1` narrows to
    hidden rows (they reappear visible on the next sync); `?before=YYYY-MM-DD`
    to older watches."""
    try:
        removed = youtube_history.purge(
            dismissed_only=request.args.get('dismissed') == '1',
            before=request.args.get('before'),
            everything=request.args.get('all') == '1',
        )
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    return jsonify({'removed': removed})
