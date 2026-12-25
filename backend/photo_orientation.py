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
"""
import logging
from pathlib import Path

from backend.ai import jobs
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


def enabled() -> bool:
    from backend.ai.images import is_vision_configured

    row = get_db().execute('SELECT auto_rotate_photos FROM settings LIMIT 1').fetchone()
    return bool(row and row['auto_rotate_photos']) and is_vision_configured()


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
