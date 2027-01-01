import json
import re
import time
from urllib.parse import urlparse
from flask import Blueprint, jsonify, request, send_file
from ulid import ULID
from backend import authorship
from backend.ai.provider import is_ai_configured
from backend.ai.writing import summarize_discussion
from backend.day_boundary import day_key_for
from backend.db.connection import build_update, get_db, row_to_dict
from backend.imaging import HEIC_EXTS, transcode_to_jpeg
from backend.writing import goal as writing_goal
from backend.writing import photos as writing_photos
from backend.writing import canon_browser, canon_import, canon_tools, gacha, grimoire_import, revisioned
from backend.writing import rolls as writing_rolls
from backend.writing import chapters as writing_chapters
from backend.writing import notes as writing_notes

bp = Blueprint('writing', __name__, url_prefix='/api/writing')

_CLIENT_ID = re.compile(r'^[0-9A-HJKMNP-TV-Z]{26}$')
MAX_STATS_DAYS = 366


def _client_or_new_id(body: dict) -> str | None:
    """The ULID a client minted, so a create can happen offline and be replayed,
    or a fresh one. None when the client sent something else."""
    value = body.get('id')
    if value is None:
        return str(ULID())
    return value if isinstance(value, str) and _CLIENT_ID.match(value) else None


def _captured_at(body: dict, now: int) -> int:
    """When the words were written: a client's claim, never after now."""
    value = body.get('capturedAt')
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        return now
    return min(value, now)


def _touch_project(db, project_id: str | None, now: int) -> None:
    """A project's `updated_at` is how a client learns the book changed."""
    if project_id:
        db.execute('UPDATE writing_projects SET updated_at=? WHERE id=?', (now, project_id))


# --- Projects ---

def _project_dict(row) -> dict:
    out = row_to_dict(row)
    out['gachaEnabled'] = bool(row['gacha_enabled'])
    out['grimoireEnabled'] = bool(row['grimoire_enabled'])
    out['gachaFilters'] = writing_rolls.filters_of(row)
    return out


@bp.get('/projects')
def list_projects():
    rows = get_db().execute(
        'SELECT * FROM writing_projects ORDER BY updated_at DESC'
    ).fetchall()
    return jsonify([_project_dict(r) for r in rows])


@bp.post('/projects')
def create_project():
    body = request.json or {}
    title = body.get('title', '').strip()
    if not title:
        return jsonify({'error': 'title required'}), 400
    now = int(time.time())
    id = str(ULID())
    get_db().execute(
        'INSERT INTO writing_projects(id, title, description, created_at, updated_at) VALUES (?,?,?,?,?)',
        (id, title, body.get('description'), now, now),
    )
    get_db().commit()
    return jsonify({'id': id}), 201


@bp.get('/projects/<project_id>')
def get_project(project_id):
    row = get_db().execute('SELECT * FROM writing_projects WHERE id=?', (project_id,)).fetchone()
    if not row:
        return jsonify({'error': 'Not found'}), 404
    return jsonify(_project_dict(row))


@bp.patch('/projects/<project_id>')
def update_project(project_id):
    body = request.json or {}
    updates: dict = {'updated_at': int(time.time())}
    if 'title' in body:
        updates['title'] = body['title'].strip()
    if 'description' in body:
        updates['description'] = body['description']
    if 'dailyWordGoal' in body:
        goal = body['dailyWordGoal']
        if goal is not None and (isinstance(goal, bool) or not isinstance(goal, int) or goal <= 0):
            return jsonify({'error': 'dailyWordGoal must be a positive whole number or null'}), 400
        updates['daily_word_goal'] = goal
    for key, column in (('gachaEnabled', 'gacha_enabled'), ('grimoireEnabled', 'grimoire_enabled')):
        if key in body:
            if not isinstance(body[key], bool):
                return jsonify({'error': f'{key} must be true or false'}), 400
            updates[column] = int(body[key])
    if 'gachaFilters' in body:
        filters = body['gachaFilters']
        if not isinstance(filters, dict):
            return jsonify({'error': 'gachaFilters must be an object'}), 400
        updates['gacha_filters'] = json.dumps({k: bool(filters.get(k)) for k in gacha.FILTERS})
    if 'grimoirePointsPer1000' in body:
        rate = body['grimoirePointsPer1000']
        if isinstance(rate, bool) or not isinstance(rate, int) or not 0 <= rate <= 1_000_000:
            return jsonify({'error': 'grimoirePointsPer1000 must be a whole number of points'}), 400
        updates['grimoire_points_per_1000'] = rate
    if 'grimoireBonusPoints' in body:
        bonus = body['grimoireBonusPoints']
        if isinstance(bonus, bool) or not isinstance(bonus, int) or abs(bonus) > 100_000_000:
            return jsonify({'error': 'grimoireBonusPoints must be a whole number'}), 400
        updates['grimoire_bonus_points'] = bonus
    build_update(get_db(), 'writing_projects', updates, 'id=?', (project_id,))
    get_db().commit()
    return jsonify({'success': True})


@bp.get('/projects/<project_id>/bundle')
def project_bundle(project_id):
    """A whole book, bodies included: what the phone keeps on disk to read and
    edit it offline. Every revision is read in the one call, so the copy is
    self-consistent."""
    db = get_db()
    project = db.execute('SELECT * FROM writing_projects WHERE id=?', (project_id,)).fetchone()
    if not project:
        return jsonify({'error': 'Not found'}), 404
    chapters = db.execute(
        'SELECT * FROM writing_chapters WHERE project_id=? ORDER BY position ASC', (project_id,)
    ).fetchall()
    notes = db.execute(
        'SELECT * FROM writing_context_docs WHERE project_id=? ORDER BY created_at ASC', (project_id,)
    ).fetchall()
    return jsonify({
        'project': _project_dict(project),
        'chapters': authorship.attach(db, 'writing_chapters', [row_to_dict(r) for r in chapters]),
        'notes': authorship.attach(db, 'writing_context_docs', [row_to_dict(r) for r in notes]),
    })


@bp.get('/projects/<project_id>/stats')
def project_stats(project_id):
    """Net words per 4am day, newest first, and the day's goal. Days with no
    writing are simply absent, and a day that cut more than it added is
    negative: rounding that up to zero is the reader's choice."""
    db = get_db()
    project = db.execute('SELECT daily_word_goal FROM writing_projects WHERE id=?', (project_id,)).fetchone()
    if not project:
        return jsonify({'error': 'Not found'}), 404
    days = max(1, min(request.args.get('days', default=7, type=int), MAX_STATS_DAYS))
    rows = db.execute(
        'SELECT day, words FROM writing_daily_words WHERE project_id=? ORDER BY day DESC LIMIT ?',
        (project_id, days),
    ).fetchall()
    today = day_key_for()
    return jsonify({
        'today': today,
        'todayWords': next((r['words'] for r in rows if r['day'] == today), 0),
        'dailyWordGoal': project['daily_word_goal'],
        'days': [{'day': r['day'], 'words': r['words']} for r in rows],
    })


@bp.delete('/projects/<project_id>')
def delete_project(project_id):
    db = get_db()
    db.execute('DELETE FROM conversations WHERE writing_project_id=?', (project_id,))
    db.execute('DELETE FROM writing_projects WHERE id=?', (project_id,))
    db.commit()
    writing_photos.delete_project_dir(project_id)
    return jsonify({'success': True})


# --- The writing goal ---

@bp.get('/goal')
def get_goal():
    days = max(1, min(request.args.get('days', default=14, type=int), MAX_STATS_DAYS))
    return jsonify(writing_goal.state(get_db(), days))


@bp.put('/goal')
def put_goal():
    body = request.json or {}
    try:
        writing_goal.set_goal(get_db(), body.get('unit'), body.get('amount'))
    except writing_goal.GoalRejected as e:
        return jsonify({'error': str(e)}), 400
    return jsonify(writing_goal.state(get_db()))


@bp.put('/sessions/<session_id>')
def put_session(session_id):
    body = request.json or {}
    if _client_or_new_id({'id': session_id}) is None:
        return jsonify({'error': 'id must be a ULID'}), 400
    try:
        writing_goal.record_session(get_db(), session_id, body.get('seconds'), body.get('startedAt'))
    except writing_goal.GoalRejected as e:
        return jsonify({'error': str(e)}), 400
    return jsonify({'success': True})


# --- Photos ---

@bp.post('/projects/<project_id>/photos')
def upload_photo(project_id):
    db = get_db()
    if not db.execute('SELECT 1 FROM writing_projects WHERE id=?', (project_id,)).fetchone():
        return jsonify({'error': 'Not found'}), 404
    photo_id = _client_or_new_id(request.form)
    if photo_id is None:
        return jsonify({'error': 'id must be a ULID'}), 400
    # A replay after a lost reply: checked before the file is read.
    if db.execute('SELECT 1 FROM writing_photos WHERE id=?', (photo_id,)).fetchone():
        return jsonify({'id': photo_id})
    file = request.files.get('file')
    ext = writing_photos.upload_ext(file.mimetype, file.filename) if file else None
    if ext is None:
        return jsonify({'error': 'An image file is required'}), 400
    stored = 'jpg' if ext in HEIC_EXTS else ext
    path = writing_photos.photo_path(project_id, photo_id, stored)
    if path is None:
        return jsonify({'error': 'Not found'}), 404
    path.parent.mkdir(parents=True, exist_ok=True)
    if ext in HEIC_EXTS:
        if not transcode_to_jpeg(file, path):
            return jsonify({'error': "Couldn't read that image"}), 400
    else:
        file.save(path)
    if path.stat().st_size > writing_photos.MAX_BYTES:
        path.unlink()
        return jsonify({'error': 'That image is too large'}), 400
    db.execute('INSERT INTO writing_photos(id, project_id, path, created_at) VALUES (?,?,?,?)',
               (photo_id, project_id, str(path), int(time.time())))
    db.commit()
    return jsonify({'id': photo_id})


@bp.get('/photos/<photo_id>')
def get_photo(photo_id):
    row = get_db().execute('SELECT path FROM writing_photos WHERE id=?', (photo_id,)).fetchone()
    path = writing_photos.resolve_stored_path(row['path']) if row else None
    if path is None or not path.exists():
        return jsonify({'error': 'Not found'}), 404
    return send_file(path.resolve(), mimetype=writing_photos.MIMETYPES.get(path.suffix[1:]), max_age=31536000)


# --- Chapters ---

@bp.get('/projects/<project_id>/chapters')
def list_chapters(project_id):
    db = get_db()
    rows = db.execute(
        'SELECT id, project_id, title, position, revision, created_at, updated_at FROM writing_chapters WHERE project_id=? ORDER BY position ASC',
        (project_id,),
    ).fetchall()
    return jsonify(authorship.attach(db, 'writing_chapters', [row_to_dict(r) for r in rows]))


@bp.post('/projects/<project_id>/chapters')
def create_chapter(project_id):
    body = request.json or {}
    title = body.get('title', '').strip()
    if not title:
        return jsonify({'error': 'title required'}), 400
    id = _client_or_new_id(body)
    if id is None:
        return jsonify({'error': 'id must be a ULID'}), 400
    db = get_db()
    if not db.execute('SELECT 1 FROM writing_projects WHERE id=?', (project_id,)).fetchone():
        return jsonify({'error': 'Not found'}), 404
    row = db.execute(
        'SELECT COALESCE(MAX(position), -1) + 1 AS next_pos FROM writing_chapters WHERE project_id=?',
        (project_id,),
    ).fetchone()
    position = body.get('position', row['next_pos'])
    now = int(time.time())
    # A replay of a create the phone queued offline lands here and changes nothing.
    db.execute(
        'INSERT OR IGNORE INTO writing_chapters(id, project_id, title, content, position, created_at, updated_at) VALUES (?,?,?,?,?,?,?)',
        (id, project_id, title, '', position, now, now),
    )
    db.execute('UPDATE writing_projects SET updated_at=? WHERE id=?', (now, project_id))
    db.commit()
    return jsonify({'id': id}), 201


@bp.put('/projects/<project_id>/chapters/order')
def order_chapters(project_id):
    """Set the whole order at once. It must name exactly the project's chapters:
    a list from before a chapter was added elsewhere would otherwise drop it to
    an arbitrary place."""
    ids = (request.json or {}).get('ids')
    if not isinstance(ids, list):
        return jsonify({'error': 'ids required'}), 400
    db = get_db()
    existing = {r['id'] for r in db.execute(
        'SELECT id FROM writing_chapters WHERE project_id=?', (project_id,))}
    if len(ids) != len(existing) or set(ids) != existing:
        return jsonify({'error': 'the chapter list has changed; reload and try again'}), 409
    now = int(time.time())
    db.executemany('UPDATE writing_chapters SET position=? WHERE id=?',
                   [(position, id) for position, id in enumerate(ids)])
    _touch_project(db, project_id, now)
    db.commit()
    return jsonify({'success': True})


@bp.get('/chapters/<chapter_id>')
def get_chapter(chapter_id):
    db = get_db()
    row = db.execute('SELECT * FROM writing_chapters WHERE id=?', (chapter_id,)).fetchone()
    if not row:
        return jsonify({'error': 'Not found'}), 404
    return jsonify(authorship.attach(db, 'writing_chapters', [row_to_dict(row)])[0])


def _conflict_response(conflict: revisioned.DocumentConflict):
    return jsonify({'error': 'changed on another device', 'conflict': True,
                    'current': row_to_dict(conflict.current)}), 409


@bp.patch('/chapters/<chapter_id>')
def update_chapter(chapter_id):
    body = request.json or {}
    now = int(time.time())
    try:
        base = revisioned.base_revision_of(body)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    text: dict = {}
    if 'title' in body:
        text['title'] = body['title'].strip()
    if 'content' in body:
        text['content'] = body['content']
    extra = {'position': int(body['position'])} if 'position' in body else None
    db = get_db()
    with revisioned.LOCK:
        try:
            row, revision = revisioned.save(
                db, 'writing_chapters', chapter_id, text, extra=extra, base_revision=base, now=now,
                before_write=lambda db, id, at: writing_chapters.snapshot(db, id, source='edit', now=at))
        except revisioned.DocumentMissing:
            return jsonify({'error': 'Not found'}), 404
        except revisioned.DocumentConflict as e:
            return _conflict_response(e)
        if 'content' in text:
            writing_chapters.record_words(db, row['project_id'], row['content'], text['content'],
                                          _captured_at(body, now))
        _touch_project(db, row['project_id'], now)
        db.commit()
    return jsonify({'success': True, 'revision': revision,
                    'authorship': authorship.attach(get_db(), 'writing_chapters', [{'id': chapter_id}])[0].get('authorship')})


@bp.get('/chapters/<chapter_id>/revisions')
def list_chapter_revisions(chapter_id):
    rows = get_db().execute(
        'SELECT id, chapter_id, title, content, source, message_id, created_at'
        ' FROM writing_chapter_revisions WHERE chapter_id=?'
        ' ORDER BY created_at DESC, id DESC',
        (chapter_id,),
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@bp.post('/chapters/<chapter_id>/revisions/<rev_id>/restore')
def restore_chapter_revision(chapter_id, rev_id):
    db = get_db()
    if not writing_chapters.restore(db, chapter_id, rev_id):
        return jsonify({'error': 'Not found'}), 404
    db.commit()
    row = db.execute('SELECT * FROM writing_chapters WHERE id=?', (chapter_id,)).fetchone()
    return jsonify(authorship.attach(db, 'writing_chapters', [row_to_dict(row)])[0])


@bp.delete('/chapters/<chapter_id>')
def delete_chapter(chapter_id):
    db = get_db()
    row = db.execute('SELECT project_id FROM writing_chapters WHERE id=?', (chapter_id,)).fetchone()
    db.execute('DELETE FROM writing_chapters WHERE id=?', (chapter_id,))
    _touch_project(db, row['project_id'] if row else None, int(time.time()))
    db.commit()
    return jsonify({'success': True})


# --- Notes (stored in the writing_context_docs table) ---

@bp.get('/projects/<project_id>/notes')
def list_notes(project_id):
    db = get_db()
    rows = db.execute(
        'SELECT id, project_id, title, doc_type, pinned, revision, created_at, updated_at FROM writing_context_docs WHERE project_id=? ORDER BY created_at ASC',
        (project_id,),
    ).fetchall()
    return jsonify(authorship.attach(db, 'writing_context_docs', [row_to_dict(r) for r in rows]))


@bp.post('/projects/<project_id>/notes')
def create_note(project_id):
    body = request.json or {}
    title = body.get('title', '').strip()
    if not title:
        return jsonify({'error': 'title required'}), 400
    id = _client_or_new_id(body)
    if id is None:
        return jsonify({'error': 'id must be a ULID'}), 400
    now = int(time.time())
    db = get_db()
    if not db.execute('SELECT 1 FROM writing_projects WHERE id=?', (project_id,)).fetchone():
        return jsonify({'error': 'Not found'}), 404
    # A replay of a create the phone queued offline lands here and changes nothing.
    db.execute(
        'INSERT OR IGNORE INTO writing_context_docs(id, project_id, title, content, doc_type, created_at, updated_at) VALUES (?,?,?,?,?,?,?)',
        (id, project_id, title, body.get('content', ''), writing_notes.normalize_doc_type(body.get('docType')), now, now),
    )
    _touch_project(db, project_id, now)
    db.commit()
    return jsonify({'id': id}), 201


@bp.get('/notes/<doc_id>')
def get_note(doc_id):
    db = get_db()
    row = db.execute('SELECT * FROM writing_context_docs WHERE id=?', (doc_id,)).fetchone()
    if not row:
        return jsonify({'error': 'Not found'}), 404
    return jsonify(authorship.attach(db, 'writing_context_docs', [row_to_dict(row)])[0])


@bp.patch('/notes/<doc_id>')
def update_note(doc_id):
    body = request.json or {}
    now = int(time.time())
    try:
        base = revisioned.base_revision_of(body)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    text: dict = {}
    if 'title' in body:
        text['title'] = body['title'].strip()
    if 'content' in body:
        text['content'] = body['content']
    # Only text changes move updated_at and leave a revision: a pin is not an
    # edit, and moving updated_at for one would make every pending update card
    # for this note go stale for no reason.
    extra: dict = {}
    if 'docType' in body:
        extra['doc_type'] = writing_notes.normalize_doc_type(body['docType'])
    if 'pinned' in body:
        extra['pinned'] = 1 if body['pinned'] else 0
    db = get_db()
    with revisioned.LOCK:
        try:
            row, revision = revisioned.save(
                db, 'writing_context_docs', doc_id, text, extra=extra, base_revision=base, now=now,
                before_write=lambda db, id, at: writing_notes.snapshot(db, id, source='edit', now=at))
        except revisioned.DocumentMissing:
            return jsonify({'error': 'Not found'}), 404
        except revisioned.DocumentConflict as e:
            return _conflict_response(e)
        _touch_project(db, row['project_id'], now)
        db.commit()
    return jsonify({'success': True, 'revision': revision,
                    'authorship': authorship.attach(get_db(), 'writing_context_docs', [{'id': doc_id}])[0].get('authorship')})


@bp.get('/notes/<doc_id>/revisions')
def list_note_revisions(doc_id):
    rows = get_db().execute(
        'SELECT id, doc_id, title, content, source, message_id, created_at'
        ' FROM writing_context_doc_revisions WHERE doc_id=?'
        ' ORDER BY created_at DESC, id DESC',
        (doc_id,),
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@bp.post('/notes/<doc_id>/revisions/<rev_id>/restore')
def restore_note_revision(doc_id, rev_id):
    db = get_db()
    if not writing_notes.restore(db, doc_id, rev_id):
        return jsonify({'error': 'Not found'}), 404
    db.commit()
    row = db.execute('SELECT * FROM writing_context_docs WHERE id=?', (doc_id,)).fetchone()
    return jsonify(authorship.attach(db, 'writing_context_docs', [row_to_dict(row)])[0])


@bp.delete('/notes/<doc_id>')
def delete_note(doc_id):
    db = get_db()
    row = db.execute('SELECT project_id FROM writing_context_docs WHERE id=?', (doc_id,)).fetchone()
    db.execute('DELETE FROM writing_context_docs WHERE id=?', (doc_id,))
    _touch_project(db, row['project_id'] if row else None, int(time.time()))
    db.commit()
    return jsonify({'success': True})


# --- Discussions (writing-scoped conversations) ---

@bp.get('/projects/<project_id>/conversations')
def list_discussions(project_id):
    rows = get_db().execute(
        'SELECT * FROM conversations WHERE writing_project_id=? ORDER BY updated_at DESC',
        (project_id,),
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


# A selection is a passage to work on, not a chapter to paste: past this the
# prompt would be carrying a chapter, which writing_read already reads.
MAX_PASSAGE_CHARS = 6000


def _passage_title(passage: str | None) -> str | None:
    if not passage:
        return None
    words = ' '.join(passage.split())
    return 'Rewrite: ' + (words if len(words) <= 40 else words[:40].rstrip() + '…')


@bp.post('/projects/<project_id>/conversations')
def create_discussion(project_id):
    body = request.json or {}
    now = int(time.time())
    id = str(ULID())
    db = get_db()
    chapter_id = body.get('chapterId')
    if chapter_id is not None and not db.execute(
            'SELECT 1 FROM writing_chapters WHERE id=? AND project_id=?',
            (chapter_id, project_id)).fetchone():
        return jsonify({'error': 'that chapter is not in this project'}), 400
    passage = body.get('passage')
    if passage is not None:
        if not isinstance(passage, str) or not passage.strip() or chapter_id is None:
            return jsonify({'error': 'a passage needs its text and the chapter it is from'}), 400
        if len(passage) > MAX_PASSAGE_CHARS:
            return jsonify({'error': f'select under {MAX_PASSAGE_CHARS:,} characters'}), 400
    db.execute(
        'INSERT INTO conversations(id, title, writing_project_id, writing_chapter_id, writing_passage,'
        ' created_at, updated_at) VALUES (?,?,?,?,?,?,?)',
        (id, body.get('title') or _passage_title(passage) or 'New Discussion', project_id, chapter_id,
         passage, now, now),
    )
    db.commit()
    return jsonify({'id': id}), 201


@bp.post('/conversations/<conv_id>/summarize')
def summarize_conversation(conv_id):
    db = get_db()
    conv = db.execute(
        'SELECT * FROM conversations WHERE id=? AND writing_project_id IS NOT NULL',
        (conv_id,),
    ).fetchone()
    if not conv:
        return jsonify({'error': 'Not found'}), 404
    if not is_ai_configured():
        return jsonify({'error': 'AI provider not configured'}), 400
    msgs = db.execute(
        "SELECT role, content FROM messages WHERE conversation_id=? "
        "AND role IN ('user', 'assistant') ORDER BY created_at ASC",
        (conv_id,),
    ).fetchall()
    if not msgs:
        return jsonify({'error': 'Nothing to summarize yet'}), 400
    project = db.execute(
        'SELECT title, description FROM writing_projects WHERE id=?',
        (conv['writing_project_id'],),
    ).fetchone()
    transcript = '\n\n'.join(
        f"{'Author' if m['role'] == 'user' else 'Assistant'}: {m['content']}" for m in msgs
    )
    result = summarize_discussion(transcript, project['title'], project['description'])
    if not result:
        return jsonify({'error': 'Summarization failed'}), 502
    now = int(time.time())
    note_id = str(ULID())
    db.execute(
        'INSERT INTO writing_context_docs(id, project_id, title, content, doc_type, created_at, updated_at) VALUES (?,?,?,?,?,?,?)',
        (note_id, conv['writing_project_id'], result['title'], result['content'], 'note', now, now),
    )
    # A summary of the discussion, written by the model.
    authorship.mark_ai(db, 'writing_context_docs', note_id, 'title', result['title'])
    authorship.mark_ai(db, 'writing_context_docs', note_id, 'content', result['content'])
    db.commit()
    row = db.execute('SELECT * FROM writing_context_docs WHERE id=?', (note_id,)).fetchone()
    return jsonify(row_to_dict(row)), 201


# --- Canon sources (Fandom wiki dumps, see backend/writing/canon_import.py) ---

def _canon_dict(row) -> dict:
    out = row_to_dict(row)
    out.pop('filename', None)
    live = canon_browser.progress(row) or canon_import.progress(row['id'])
    if live:
        out['progress'] = live
    return out


@bp.get('/canon')
def list_canon():
    rows = get_db().execute(
        'SELECT * FROM writing_canon_sources ORDER BY created_at DESC'
    ).fetchall()
    return jsonify([_canon_dict(r) for r in rows])


def _new_canon_row(name: str, source_url: str | None = None) -> str:
    now = int(time.time())
    source_id = str(ULID())
    get_db().execute(
        'INSERT INTO writing_canon_sources(id, name, source_url, status, created_at, updated_at)'
        " VALUES (?,?,?,'importing',?,?)",
        (source_id, name or 'Canon wiki', source_url, now, now),
    )
    get_db().commit()
    return source_id


@bp.post('/canon')
def upload_canon():
    """A dump file the user already has. Streamed to disk under CANON_ROOT and
    parsed on a background thread; the row reports progress until then."""
    upload = request.files.get('file')
    if upload is None or not upload.filename:
        return jsonify({'error': 'file required'}), 400
    name = (request.form.get('name') or '').strip()
    source_id = _new_canon_row(name)
    root = canon_tools.canon_root()
    root.mkdir(parents=True, exist_ok=True)
    staged = root / f'.{source_id}.upload'
    written = 0
    with staged.open('wb') as out:
        while chunk := upload.stream.read(1 << 20):
            written += len(chunk)
            if written > canon_import.MAX_DOWNLOAD_BYTES:
                out.close()
                staged.unlink(missing_ok=True)
                get_db().execute('DELETE FROM writing_canon_sources WHERE id=?', (source_id,))
                get_db().commit()
                return jsonify({'error': 'That file is too large to be a pages dump'}), 413
            out.write(chunk)
    canon_import.start(source_id, path=staged, name=name)
    return jsonify({'id': source_id}), 202


@bp.post('/canon/fetch')
def fetch_canon():
    """A wiki URL, crawled through the MediaWiki API by the browser extension's
    Canon tab (backend/writing/canon_browser.py) — Fandom refuses the server.
    A link straight to a dump file is still downloaded here, as before."""
    body = request.json or {}
    url = (body.get('url') or '').strip()
    if not url.startswith(('http://', 'https://')):
        return jsonify({'error': 'url must be an http(s) link'}), 400
    name = (body.get('name') or '').strip()
    if urlparse(url).path.lower().endswith(canon_import._DUMP_SUFFIXES):
        source_id = _new_canon_row(name, url)
        canon_import.start(source_id, url=url, name=name)
        return jsonify({'id': source_id}), 202
    try:
        source_id = canon_browser.create(name, url)
    except canon_import.CanonImportError as e:
        return jsonify({'error': str(e)}), 400
    return jsonify({'id': source_id, 'method': 'browser'}), 202


# The extension's Canon tab (extension/canon.html) carries the crawl's requests.

def _crawl_client() -> str | None:
    return (request.json or {}).get('clientId') if request.is_json else None


@bp.post('/canon/browser/connect')
def canon_browser_connect():
    try:
        return jsonify(canon_browser.connect(_crawl_client()))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400


@bp.post('/canon/browser/poll')
def canon_browser_poll():
    try:
        return jsonify(canon_browser.poll(_crawl_client()))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400


@bp.post('/canon/browser/disconnect')
def canon_browser_disconnect():
    canon_browser.disconnect(_crawl_client())
    return jsonify({'success': True})


@bp.post('/canon/browser/<source_id>/result')
def canon_browser_result(source_id):
    if (request.content_length or 0) > canon_browser.MAX_BODY_BYTES:
        return jsonify({'error': 'That batch is too large'}), 413
    body = request.json or {}
    try:
        return jsonify(canon_browser.submit(
            source_id, body.get('clientId'), token=body.get('token') or '',
            outcome=body.get('outcome') or '', body=body.get('body'), message=body.get('message')))
    except canon_browser.CrawlConflict as e:
        return jsonify({'error': str(e)}), 409
    except ValueError as e:
        return jsonify({'error': str(e)}), 400


@bp.patch('/canon/<source_id>')
def rename_canon(source_id):
    name = ((request.json or {}).get('name') or '').strip()
    if not name:
        return jsonify({'error': 'name required'}), 400
    get_db().execute('UPDATE writing_canon_sources SET name=?, updated_at=? WHERE id=?',
                     (name, int(time.time()), source_id))
    get_db().commit()
    return jsonify({'success': True})


@bp.delete('/canon/<source_id>')
def delete_canon(source_id):
    db = get_db()
    row = db.execute('SELECT status, filename, method FROM writing_canon_sources WHERE id=?',
                     (source_id,)).fetchone()
    if row is None:
        return jsonify({'error': 'Not found'}), 404
    if row['status'] == 'importing' and row['method'] != 'browser':
        return jsonify({'error': 'Wait for the import to finish'}), 409
    if row['method'] == 'browser':
        # A crawl has no thread to wait for: deleting it is how it is cancelled.
        canon_browser.cancel(source_id)
    if row['filename']:
        canon_tools.path_for(dict(row)).unlink(missing_ok=True)
    db.execute('DELETE FROM writing_canon_sources WHERE id=?', (source_id,))
    db.commit()
    return jsonify({'success': True})


@bp.get('/projects/<project_id>/canon')
def project_canon(project_id):
    rows = get_db().execute(
        'SELECT source_id FROM writing_project_canon WHERE project_id=?', (project_id,)
    ).fetchall()
    return jsonify({'sourceIds': [r['source_id'] for r in rows]})


@bp.put('/projects/<project_id>/canon')
def set_project_canon(project_id):
    ids = (request.json or {}).get('sourceIds')
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        return jsonify({'error': 'sourceIds must be a list of ids'}), 400
    db = get_db()
    if not db.execute('SELECT 1 FROM writing_projects WHERE id=?', (project_id,)).fetchone():
        return jsonify({'error': 'Not found'}), 404
    known = {r['id'] for r in db.execute('SELECT id FROM writing_canon_sources').fetchall()}
    unknown = [i for i in ids if i not in known]
    if unknown:
        return jsonify({'error': f'unknown canon source {unknown[0]}'}), 400
    now = int(time.time())
    db.execute('DELETE FROM writing_project_canon WHERE project_id=?', (project_id,))
    db.executemany(
        'INSERT INTO writing_project_canon(project_id, source_id, created_at) VALUES (?,?,?)',
        [(project_id, i, now) for i in dict.fromkeys(ids)],
    )
    db.commit()
    return jsonify({'sourceIds': list(dict.fromkeys(ids))})


# The phone's canon browser: the same project-scoped search and read the
# discussion's canon_search / canon_read run, so a person sees exactly what the
# model can see — and nothing from a wiki this book is not linked to.

@bp.get('/projects/<project_id>/canon/search')
def search_project_canon(project_id):
    try:
        limit = max(1, min(int(request.args.get('limit', 20)), 50))
    except ValueError:
        limit = 20
    return jsonify(canon_tools.CanonTools(project_id).hits(request.args.get('q', ''), limit))


@bp.get('/projects/<project_id>/canon/read')
def read_project_canon(project_id):
    try:
        return jsonify(canon_tools.CanonTools(project_id).article(request.args.get('id', '')))
    except LookupError:
        return jsonify({'error': 'Not found'}), 404


# --- Chaos Gacha and Celestial Grimoire (backend/writing/rolls.py) ---

def _project_row(project_id: str):
    return get_db().execute('SELECT * FROM writing_projects WHERE id=?', (project_id,)).fetchone()


def _split(ledger: list[dict]) -> dict:
    return {'kept': [r for r in ledger if r['rerolledAt'] is None],
            'rerolled': [r for r in ledger if r['rerolledAt'] is not None]}


@bp.get('/projects/<project_id>/gacha')
def gacha_state(project_id):
    project = _project_row(project_id)
    if project is None:
        return jsonify({'error': 'Not found'}), 404
    return jsonify({
        'enabled': bool(project['gacha_enabled']),
        'filters': writing_rolls.filters_of(project),
        'tiers': [{'name': n, 'min': lo, 'avg': avg, 'max': hi,
                   'colour': gacha.rarity_label(avg)[1]} for n, lo, avg, hi in gacha.TIERS],
        'categories': [*gacha.CATEGORIES, 'random'],
        'counts': gacha.counts(),
        'credit': gacha.CREDIT,
        **_split(writing_rolls.ledger(get_db(), project_id, 'gacha')),
    })


@bp.post('/projects/<project_id>/gacha/roll')
def gacha_roll(project_id):
    project = _project_row(project_id)
    if project is None:
        return jsonify({'error': 'Not found'}), 404
    body = request.json or {}
    try:
        result = writing_rolls.roll(get_db(), project, 'gacha',
                                    category=body.get('category'), tier=body.get('tier'))
    except writing_rolls.RollError as e:
        return jsonify({'error': str(e)}), 400
    return jsonify(result), 201


def _grimoire_payload(project) -> dict:
    """Points, domains and the ledger — not the entries, which the
    compendium makes thousands of; those are their own route, read only when
    the list is opened rather than after every roll."""
    db = get_db()
    domains = db.execute(
        'SELECT domain, COUNT(*) AS n FROM writing_grimoire_entries WHERE project_id=?'
        " AND domain != '' GROUP BY domain ORDER BY MIN(position)", (project['id'],)).fetchall()
    count = db.execute('SELECT COUNT(*) FROM writing_grimoire_entries WHERE project_id=?',
                       (project['id'],)).fetchone()[0]
    return {
        'enabled': bool(project['grimoire_enabled']),
        'points': writing_rolls.grimoire_points(db, project),
        'domains': [{'name': r['domain'], 'count': r['n']} for r in domains],
        'entryCount': count,
        'importSource': grimoire_import.DEFAULT_SHEET_URL,
        'importCredit': grimoire_import.CREDIT,
        **_split(writing_rolls.ledger(db, project['id'], 'grimoire')),
    }


@bp.get('/projects/<project_id>/grimoire')
def grimoire_state(project_id):
    project = _project_row(project_id)
    if project is None:
        return jsonify({'error': 'Not found'}), 404
    return jsonify(_grimoire_payload(project))


@bp.get('/projects/<project_id>/grimoire/entries')
def grimoire_entries(project_id):
    if _project_row(project_id) is None:
        return jsonify({'error': 'Not found'}), 404
    rows = get_db().execute(
        'SELECT * FROM writing_grimoire_entries WHERE project_id=? ORDER BY position, created_at',
        (project_id,)).fetchall()
    return jsonify({'entries': [writing_rolls.entry_dict(r) for r in rows]})


@bp.post('/projects/<project_id>/grimoire/import')
def import_grimoire(project_id):
    """Fetch the Celestial Grimoire compendium (or the author's copy of it)
    and add its perks to this book's list."""
    if _project_row(project_id) is None:
        return jsonify({'error': 'Not found'}), 404
    url = (request.json or {}).get('url')
    if url is not None and not isinstance(url, str):
        return jsonify({'error': 'url must be text'}), 400
    try:
        grimoire_import.export_url(url)
        entries = grimoire_import.parse_workbook(grimoire_import.fetch(url))
    except grimoire_import.GrimoireImportError as e:
        return jsonify({'error': str(e)}), 400
    db = get_db()
    result = grimoire_import.add_entries(db, project_id, entries)
    if result['added']:
        _touch_project(db, project_id, int(time.time()))
    db.commit()
    return jsonify(result), 201


def _entry_fields(body: dict, *, partial: bool) -> dict | str:
    out: dict = {}
    if 'name' in body or not partial:
        name = body.get('name')
        if not isinstance(name, str) or not name.strip():
            return 'name required'
        out['name'] = name.strip()[:200]
    for key in ('domain', 'description'):
        if key in body:
            if not isinstance(body[key], str):
                return f'{key} must be text'
            out[key] = body[key].strip()[:200 if key == 'domain' else grimoire_import.MAX_DESCRIPTION]
    if 'cost' in body or not partial:
        cost = body.get('cost', 0)
        if isinstance(cost, bool) or not isinstance(cost, int) or not 0 <= cost <= 100_000_000:
            return 'cost must be a whole number of points'
        out['cost'] = cost
    return out


@bp.post('/projects/<project_id>/grimoire/entries')
def create_grimoire_entry(project_id):
    project = _project_row(project_id)
    if project is None:
        return jsonify({'error': 'Not found'}), 404
    body = request.json or {}
    fields = _entry_fields(body, partial=False)
    if isinstance(fields, str):
        return jsonify({'error': fields}), 400
    entry_id = _client_or_new_id(body)
    if entry_id is None:
        return jsonify({'error': 'id must be a ULID'}), 400
    db = get_db()
    now = int(time.time())
    position = db.execute('SELECT COALESCE(MAX(position), -1) + 1 FROM writing_grimoire_entries'
                          ' WHERE project_id=?', (project_id,)).fetchone()[0]
    db.execute(
        'INSERT OR IGNORE INTO writing_grimoire_entries(id, project_id, name, domain, cost, description,'
        ' position, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)',
        (entry_id, project_id, fields['name'], fields.get('domain', ''), fields['cost'],
         fields.get('description', ''), position, now, now))
    _touch_project(db, project_id, now)
    db.commit()
    row = db.execute('SELECT * FROM writing_grimoire_entries WHERE id=?', (entry_id,)).fetchone()
    return jsonify(writing_rolls.entry_dict(row)), 201


@bp.patch('/projects/<project_id>/grimoire/entries/<entry_id>')
def update_grimoire_entry(project_id, entry_id):
    fields = _entry_fields(request.json or {}, partial=True)
    if isinstance(fields, str):
        return jsonify({'error': fields}), 400
    db = get_db()
    now = int(time.time())
    cur = build_update(db, 'writing_grimoire_entries', {**fields, 'updated_at': now},
                       'id=? AND project_id=?', (entry_id, project_id))
    if cur.rowcount == 0:
        return jsonify({'error': 'Not found'}), 404
    _touch_project(db, project_id, now)
    db.commit()
    row = db.execute('SELECT * FROM writing_grimoire_entries WHERE id=?', (entry_id,)).fetchone()
    return jsonify(writing_rolls.entry_dict(row))


@bp.delete('/projects/<project_id>/grimoire/entries/<entry_id>')
def delete_grimoire_entry(project_id, entry_id):
    """What was already rolled from it stays rolled: a roll copies the entry."""
    db = get_db()
    cur = db.execute('DELETE FROM writing_grimoire_entries WHERE id=? AND project_id=?',
                     (entry_id, project_id))
    if cur.rowcount == 0:
        return jsonify({'error': 'Not found'}), 404
    _touch_project(db, project_id, int(time.time()))
    db.commit()
    return jsonify({'success': True})


@bp.post('/projects/<project_id>/grimoire/roll')
def grimoire_roll(project_id):
    project = _project_row(project_id)
    if project is None:
        return jsonify({'error': 'Not found'}), 404
    domain = (request.json or {}).get('domain')
    if domain is not None and not isinstance(domain, str):
        return jsonify({'error': 'domain must be text'}), 400
    try:
        result = writing_rolls.roll(get_db(), project, 'grimoire', category=(domain or '').strip())
    except writing_rolls.RollError as e:
        return jsonify({'error': str(e)}), 400
    return jsonify(result), 201


@bp.post('/projects/<project_id>/rolls/<roll_id>/reroll')
def reroll(project_id, roll_id):
    project = _project_row(project_id)
    if project is None:
        return jsonify({'error': 'Not found'}), 404
    try:
        result = writing_rolls.reroll(get_db(), project, roll_id)
    except LookupError:
        return jsonify({'error': 'Not found'}), 404
    except writing_rolls.RollError as e:
        return jsonify({'error': str(e)}), 400
    return jsonify(result), 201


@bp.patch('/projects/<project_id>/rolls/<roll_id>')
def update_roll(project_id, roll_id):
    note = (request.json or {}).get('note')
    if not isinstance(note, str):
        return jsonify({'error': 'note must be text'}), 400
    db = get_db()
    now = int(time.time())
    cur = db.execute('UPDATE writing_rolls SET note=?, updated_at=? WHERE id=? AND project_id=?',
                     (note[:writing_rolls.MAX_NOTE], now, roll_id, project_id))
    if cur.rowcount == 0:
        return jsonify({'error': 'Not found'}), 404
    db.commit()
    return jsonify(writing_rolls.roll_dict(
        db.execute('SELECT * FROM writing_rolls WHERE id=?', (roll_id,)).fetchone()))
