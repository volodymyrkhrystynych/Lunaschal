"""Photos inside a chapter or note.

The text holds `![](photo:<id>)` where the picture sits, so it moves, restores
and syncs with the words around it. A file is kept until its book is deleted:
removing the marker must not break the revisions that still have it.
"""
import re

from backend.storage import IdScopedStorage, is_safe_name

MARKER = re.compile(r'!\[\]\(photo:[0-9A-Za-z_-]+\)')

MIMETYPES = {'jpg': 'image/jpeg', 'png': 'image/png', 'webp': 'image/webp', 'gif': 'image/gif'}
_MIME_EXT = {
    'image/jpeg': 'jpg', 'image/png': 'png', 'image/webp': 'webp', 'image/gif': 'gif',
    'image/heic': 'heic', 'image/heif': 'heif',
}
MAX_BYTES = 25 * 1024 * 1024

_storage = IdScopedStorage('WRITING_ROOT', './data/writing')

writing_root = _storage.root
project_dir = _storage.dir
delete_project_dir = _storage.delete_dir
resolve_stored_path = _storage.resolve_stored_path


def photo_path(project_id: str, photo_id: str, ext: str):
    directory = project_dir(project_id)
    if directory is None or not is_safe_name(photo_id) or ext not in MIMETYPES:
        return None
    return directory / f'{photo_id}.{ext}'


def upload_ext(mime: str | None, filename: str | None) -> str | None:
    """Mime before suffix: a phone uploads `image.jpg` that is really HEIC."""
    if mime and mime.lower() in _MIME_EXT:
        return _MIME_EXT[mime.lower()]
    ext = (filename or '').rsplit('.', 1)[-1].lower()
    ext = 'jpg' if ext in ('jpeg', 'jpe') else ext
    return ext if ext in MIMETYPES or ext in ('heic', 'heif') else None
