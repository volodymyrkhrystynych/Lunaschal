"""Turning photos the right way up after upload, and undoing it.

The EXIF tag is applied everywhere already; this is for photos whose tag is
wrong, typically a phone pointed straight down. One background job per photo
asks `backend/ai/orientation.py` and rotates the stored file only on a clear
answer.

Two columns on each media table:
- `image_version` counts rewrites of the file and only ever goes up, so clients
  that cache by id know their copy is old.
- `auto_rotation` is NULL until the photo has been judged, then the quarter
  turns clockwise applied by the app (0 = nothing, or undone, or rotated by hand).

The question goes to the *chat* model, so the switch that says it can see is
`llama_chat_vision` ("Chat model reads photos"), not the caption model's.

Anything that reads the photo waits for the verdict: see `await_verdict`.
"""
import logging
import time
from pathlib import Path

from backend.ai import jobs, service
from backend.db.connection import get_db
from backend.food import storage as food_storage
from backend.journal import storage as journal_storage
from backend.spending import storage as spending_storage

logger = logging.getLogger(__name__)

TABLES = {
    'journal_attachments': journal_storage,
    'food_media': food_storage,
    'spending_media': spending_storage,
}

# Live Photos are left out: their motion clip would stay unrotated beside them.
_ELIGIBLE = {
    'journal_attachments': "kind='image' AND is_screenshot=0 AND motion_path IS NULL",
    'food_media': "kind='image'",
    'spending_media': "kind='image'",
}


# How long a photo's reader waits for the verdict. Past this it reads the photo
# as it is: a pause left on for days must not hold every caption behind it.
VERDICT_WAIT_SECONDS = 12 * 3600


def enabled() -> bool:
    from backend.ai.provider import chat_vision_enabled

    row = get_db().execute('SELECT auto_rotate_photos FROM settings LIMIT 1').fetchone()
    return bool(row and row['auto_rotate_photos']) and chat_vision_enabled()


def await_verdict(media_id: str) -> None:
    """Called by a background job that reads a photo, before it reads it.

    A queued `photo.orient` for the photo runs first, inline, so the caption
    sees the photo the right way up even when the two jobs were picked out of
    order. If it cannot run now (the GPU is paused or llama-server is down, or a
    chat took the lane), this raises the same exception, and the reader is
    requeued behind it instead of reading a sideways photo on the CPU lane.
    A verdict older than `VERDICT_WAIT_SECONDS`, or the feature switched off,
    is not waited for.
    """
    db = get_db()
    row = db.execute(
        "SELECT id, created_at FROM llm_jobs WHERE kind='photo.orient' AND target_id=?"
        " AND status='pending' ORDER BY created_at LIMIT 1", (media_id,)).fetchone()
    if row is None or not enabled():
        return
    if time.time() - (row['created_at'] or 0) > VERDICT_WAIT_SECONDS:
        return
    error = jobs.process_one(row['id']).get('error')
    if error == 'unreachable':
        raise service.InferenceUnreachable('waiting for the photo orientation check')
    if error == 'paused':
        raise service.InferencePaused('waiting for the photo orientation check')
    if error == 'preempted':
        raise service.Preempted('waiting for the photo orientation check')


def queue(table: str, media_id: str, *, commit: bool = True) -> None:
    """Call before queueing anything that reads the photo: jobs run in order."""
    if enabled() and _candidate(table, media_id) is not None:
        jobs.enqueue('photo.orient', media_id, {'table': table}, commit=commit)


def _candidate(table: str, media_id: str) -> Path | None:
    """The file of a photo still waiting to be judged."""
    row = get_db().execute(
        f'SELECT path FROM {table} WHERE id=? AND auto_rotation IS NULL'
        f' AND image_version=0 AND {_ELIGIBLE[table]}', (media_id,)).fetchone()
    if not row:
        return None
    path = TABLES[table].resolve_stored_path(row['path'])
    if path is None or not path.is_file() or path.suffix.lower() not in ('.jpg', '.jpeg'):
        return None
    return path


def orient(table: str, media_id: str) -> None:
    from backend.ai.orientation import clockwise_turns_needed

    # Switched off since this was queued: leave the photo as it is.
    if not enabled():
        return
    path = _candidate(table, media_id)
    if path is None:
        return
    turns = clockwise_turns_needed(path)
    # The model took a while: the photo may have been rotated or deleted since.
    if _candidate(table, media_id) is None:
        return
    if not turns:
        get_db().execute(f'UPDATE {table} SET auto_rotation=0 WHERE id=?', (media_id,))
        get_db().commit()
        return
    rotate(table, media_id, path, turns, auto_rotation=turns)
    logger.info('Rotated %s %s by %d degrees', table, media_id, turns * 90)


def rotate(table: str, media_id: str, path: Path, turns: int, *, auto_rotation: int = 0) -> None:
    """Rewrite a stored photo and record it. Raises without changing anything
    if the image cannot be re-encoded."""
    from backend.imaging import rotate_clockwise

    size = rotate_clockwise(path, turns)
    db = get_db()
    size_sql = ', size=?' if table == 'journal_attachments' else ''
    db.execute(
        f'UPDATE {table} SET image_version=image_version+1, auto_rotation=?{size_sql} WHERE id=?',
        (auto_rotation, *([size] if size_sql else []), media_id))
    db.commit()
    if table == 'journal_attachments':
        from backend.routes.journal import _notify_subscribers

        row = db.execute('SELECT entry_id FROM journal_attachments WHERE id=?',
                         (media_id,)).fetchone()
        if row:
            _notify_subscribers(row['entry_id'])


def undo(table: str, media_id: str) -> tuple[dict, int]:
    """Put an automatically rotated photo back. Returns (body, status).

    Replaying it is a no-op: `auto_rotation` is 0 afterwards.
    """
    row = get_db().execute(
        f'SELECT path, auto_rotation FROM {table} WHERE id=?', (media_id,)).fetchone()
    if not row:
        return {'error': 'Not found'}, 404
    if row['auto_rotation']:
        path = TABLES[table].resolve_stored_path(row['path'])
        if path is None or not path.is_file():
            return {'error': 'Image file not found'}, 404
        try:
            rotate(table, media_id, path, 4 - row['auto_rotation'])
        except Exception as e:
            return {'error': f'Could not rotate image: {e}'}, 422
    return {'success': True}, 200


def versioned(url: str, row) -> str:
    """`url`, changed whenever the file behind it was rewritten."""
    return f'{url}?v={row["image_version"]}' if row['image_version'] else url
