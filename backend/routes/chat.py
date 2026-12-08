import time
import json
import logging
import threading
from flask import Blueprint, jsonify, request, Response, send_file, stream_with_context
from ulid import ULID
from backend import authorship
from backend.db.connection import build_update, get_db, row_to_dict
from backend.weather import entry as entry_weather
from backend.chat import storage as chat_storage
from backend.chat import compaction as chat_compaction
from backend.chat import autoreply
from backend.capture_time import optional_capture_time
from backend.day_boundary import day_key_for
from backend.geo import coord_pair
from backend.imaging import HEIC_EXTS, transcode_to_jpeg
from backend.ai import jobs
from backend.ai.service import InferencePaused, Preempted, refusal
from backend.ai.provider import chat_vision_enabled, is_ai_configured
from backend.ai.chat_title import generate_conversation_title
from backend.delegate import chat as delegate_chat
from backend.delegate import runs
from backend.todo_recurrence import parse_due_date
from backend.writing import discuss as writing_discuss
from backend.writing import chapters as writing_chapters
from backend.writing import notes as writing_notes

bp = Blueprint('chat', __name__, url_prefix='/api/chat')

logger = logging.getLogger(__name__)


@bp.get('/conversations')
def list_conversations():
    rows = get_db().execute(
        'SELECT * FROM conversations WHERE writing_project_id IS NULL AND idea_id IS NULL ORDER BY updated_at DESC'
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@bp.get('/today')
def get_today():
    """The current chat day's conversation with its messages, or null if none yet.

    `mode` is a leftover of the retired Web Search tab, which kept its own
    conversation per day. Only 'chat' is reachable now; the parameter stays so
    the old rows remain addressable.
    """
    mode = request.args.get('mode', 'chat')
    db = get_db()
    row = db.execute(
        'SELECT * FROM conversations WHERE day_key=? AND writing_project_id IS NULL AND idea_id IS NULL AND mode=?',
        (day_key_for(), mode),
    ).fetchone()
    if not row:
        return jsonify(None)
    conv = row_to_dict(row)
    msgs = db.execute(
        'SELECT * FROM messages WHERE conversation_id=? ORDER BY created_at', (conv['id'],)
    ).fetchall()
    conv['messages'] = _refresh_gaming_cards(db, _enrich_with_attachments(db, [row_to_dict(m) for m in msgs]))
    return jsonify(conv)


def _refresh_gaming_cards(db, messages: list[dict]) -> list[dict]:
    """Pending unlock/start cards show today's required habits as they are
    now, not as they were when the card was staged (backend/gaming/session.py)."""
    from backend.gaming.session import refresh_required
    return refresh_required(db, messages, day_key_for())


@bp.get('/journal-conversations')
def journal_conversations():
    """Past chat days for the Journal feed (excludes the current live day).

    Both 'chat' and the retired 'websearch' mode qualify: those days already
    happened, and dropping them from the feed would erase history rather than
    retire a feature.
    """
    rows = get_db().execute(
        '''SELECT c.id, c.title, c.day_key, c.mode, c.created_at, c.updated_at,
                  (SELECT COUNT(*) FROM messages m
                   WHERE m.conversation_id = c.id AND m.role IN ('user', 'assistant')) AS message_count
           FROM conversations c
           WHERE c.day_key IS NOT NULL AND c.day_key < ? AND c.writing_project_id IS NULL AND c.idea_id IS NULL
             AND EXISTS (SELECT 1 FROM messages m2
                         WHERE m2.conversation_id = c.id AND m2.role IN ('user', 'assistant'))
           ORDER BY c.day_key DESC''',
        (day_key_for(),),
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@bp.get('/conversations/<id>')
def get_conversation(id):
    db = get_db()
    row = db.execute('SELECT * FROM conversations WHERE id=?', (id,)).fetchone()
    if not row:
        return jsonify(None)
    conv = row_to_dict(row)
    msgs = db.execute(
        'SELECT * FROM messages WHERE conversation_id=? ORDER BY created_at', (id,)
    ).fetchall()
    conv['messages'] = _refresh_gaming_cards(db, _enrich_with_attachments(db, [row_to_dict(m) for m in msgs]))
    return jsonify(conv)


@bp.post('/conversations')
def create_conversation():
    """Find-or-create the current chat day's conversation. Titles stay NULL
    until the nightly title job fills them in. `mode` defaults to 'chat' —
    see get_today for why the column outlived the tab."""
    body = request.get_json(silent=True) or {}
    mode = body.get('mode', 'chat')
    db = get_db()
    dk = day_key_for()
    existing = db.execute(
        'SELECT id FROM conversations WHERE day_key=? AND writing_project_id IS NULL AND idea_id IS NULL AND mode=?',
        (dk, mode),
    ).fetchone()
    if existing:
        return jsonify({'id': existing['id']}), 200
    now = int(time.time())
    id = str(ULID())
    db.execute(
        'INSERT INTO conversations(id, title, day_key, mode, created_at, updated_at) VALUES (?,?,?,?,?,?)',
        (id, None, dk, mode, now, now),
    )
    db.commit()
    return jsonify({'id': id}), 201


@bp.post('/conversations/<id>/generate-title')
def generate_title(id):
    """Synchronously (re)generate an AI title for one conversation."""
    db = get_db()
    msgs = db.execute(
        'SELECT role, content, metadata FROM messages WHERE conversation_id=? ORDER BY created_at',
        (id,),
    ).fetchall()
    title = generate_conversation_title([dict(m) for m in msgs])
    if not title:
        return jsonify({'title': None})
    db.execute('UPDATE conversations SET title=? WHERE id=?', (title, id))
    db.commit()
    return jsonify({'title': title})


@bp.patch('/conversations/<id>/title')
def update_title(id):
    body = request.json or {}
    title = body.get('title', '')
    get_db().execute(
        'UPDATE conversations SET title=?, updated_at=? WHERE id=?',
        (title, int(time.time()), id),
    )
    get_db().commit()
    return jsonify({'success': True})


@bp.delete('/conversations/<id>')
def delete_conversation(id):
    get_db().execute('DELETE FROM conversations WHERE id=?', (id,))
    get_db().commit()
    # The rows cascade; the photo files on disk don't. Storage is scoped by
    # conversation precisely so this is one call.
    chat_storage.delete_conversation_dir(id)
    return jsonify({'success': True})


@bp.post('/conversations/<id>/messages')
def add_message(id):
    body = request.json or {}
    msg_id = str(ULID())
    now = int(time.time())
    db = get_db()
    db.execute(
        'INSERT INTO messages(id, conversation_id, role, content, metadata, raw_content, created_at)'
        ' VALUES (?,?,?,?,?,?,?)',
        (msg_id, id, body.get('role'), body.get('content'), body.get('metadata'),
         (body.get('rawContent') or '').strip() or None, now),
    )
    _bind_attachments(db, id, msg_id, body.get('attachmentIds') or [])
    db.execute('UPDATE conversations SET updated_at=? WHERE id=?', (now, id))
    db.commit()
    return jsonify({'id': msg_id}), 201


@bp.post('/conversations/<id>/break')
def start_new_chat(id):
    """Close the current segment and optionally carry a compact handoff.

    The break is committed before the LLM job starts, so New Chat still works
    when inference is unavailable. Its system-message status lets the existing
    Chat poll notice when the background compaction finishes.
    """
    db = get_db()
    exists = db.execute(
        'SELECT 1 FROM conversations WHERE id=? AND writing_project_id IS NULL '
        'AND idea_id IS NULL', (id,),
    ).fetchone()
    if not exists:
        return jsonify({'error': 'Conversation not found'}), 404
    body = request.get_json(silent=True) or {}
    result = chat_compaction.create_break(
        id, carry_context=body.get('carryContext', True) is not False,
    )
    return jsonify(result), 201


# --- Photo attachments ---
#
# The chat model is text-only on purpose (llama/presets.ini sets
# `mmproj-auto = false` on [qwen36]; docs/learnings/moe-expert-placement.md says
# why the card has no room for a projector). So a photo reaches the conversation
# as *text*: the CPU-only omni model reads it, and `description` is injected into
# the turn by backend/delegate/chat.py. Nothing here ever sends image content
# parts through backend/ai/llm.py.

MAX_IMAGE_BYTES = 25 * 1024 * 1024

_UNSUPPORTED_IMAGE = 'Unsupported file type — images only'

_ATTACHMENT_COLS = (
    'id, conversation_id, message_id, path, mime, kind,'
    ' description, description_status, description_error,'
    ' transcript, transcript_status, transcript_error,'
    ' latitude, longitude, position, created_at'
)


def _attachment_dict(row) -> dict:
    d = row_to_dict(row)
    # `path` is a server-side filesystem location; the client gets a URL instead.
    d.pop('path', None)
    d['url'] = f'/api/chat/attachments/{row["id"]}/file'
    return d


def _load_attachment(attachment_id: str):
    return get_db().execute(
        f'SELECT {_ATTACHMENT_COLS} FROM chat_attachments WHERE id=?', (attachment_id,)
    ).fetchone()


def _enrich_with_attachments(db, messages: list[dict]) -> list[dict]:
    if not messages:
        return messages
    authorship.attach(db, 'messages', messages)
    ids = [m['id'] for m in messages]
    placeholders = ','.join('?' * len(ids))
    rows = db.execute(
        f'SELECT {_ATTACHMENT_COLS} FROM chat_attachments'
        f' WHERE message_id IN ({placeholders}) ORDER BY position, created_at',
        ids,
    ).fetchall()
    by_message: dict[str, list[dict]] = {}
    for r in rows:
        by_message.setdefault(r['message_id'], []).append(_attachment_dict(r))
    for m in messages:
        m['attachments'] = by_message.get(m['id'], [])
    return messages


def _bind_attachments(db, conversation_id: str, message_id: str, attachment_ids) -> None:
    """Claim the photos staged before this message existed.

    Scoped to the conversation and to rows still unbound, so a replayed request
    can never steal an attachment off an earlier message.
    """
    if not isinstance(attachment_ids, list):
        return
    for position, attachment_id in enumerate(attachment_ids):
        if not isinstance(attachment_id, str):
            continue
        db.execute(
            'UPDATE chat_attachments SET message_id=?, position=?'
            ' WHERE id=? AND conversation_id=? AND message_id IS NULL',
            (message_id, position, attachment_id, conversation_id),
        )


def _store_attachment(conversation_id: str, file, position: int, coords=None):
    """Save one uploaded photo against `conversation_id`.

    Returns `(attachment_dict, None)` on success and `(None, (error, status))`
    on a rejected upload — the journal `_store_attachment` contract.

    `coords` is where the device was when the photo was attached, kept as a
    fallback for the photo's own EXIF GPS rather than a replacement: EXIF says
    where the picture was taken, this says where its owner was a moment ago.
    """
    ext = chat_storage.resolve_ext(file.mimetype, file.filename)
    # `resolve_ext` answers for audio too now, and this is the photo door: a
    # voice clip arriving here would be stored with no transcription queued and
    # then handed to the vision model as a picture.
    if ext is None or chat_storage.kind_for_ext(ext) != 'image':
        return None, (_UNSUPPORTED_IMAGE, 400)

    # HEIC has to become JPEG here or nothing downstream can read it: browsers
    # won't render it and backend/ai/images.py refuses to send one to the model.
    is_heic = ext in HEIC_EXTS
    mime = file.mimetype
    if is_heic:
        ext, mime = 'jpg', 'image/jpeg'

    attachment_id = str(ULID())
    path = chat_storage.attachment_path(conversation_id, attachment_id, ext)
    if path is None:
        return None, (_UNSUPPORTED_IMAGE, 400)
    path.parent.mkdir(parents=True, exist_ok=True)

    if is_heic:
        if not transcode_to_jpeg(file, path):
            path.unlink(missing_ok=True)
            return None, ('could not read that image', 400)
    else:
        # Streamed to disk rather than read() into memory — this also runs on a
        # handheld with 8 GB of RAM.
        file.save(path)

    # Rollback deletes the one file, never the directory: unlike journal
    # attachments, the directory here is the whole conversation's.
    size = path.stat().st_size
    if size == 0:
        path.unlink(missing_ok=True)
        return None, ('file is empty', 400)
    if size > MAX_IMAGE_BYTES:
        path.unlink(missing_ok=True)
        return None, ('file is too large', 413)

    # With the chat model reading photos itself there is nothing to pre-read:
    # the picture goes into the turn as an image part (backend/chat/context.py),
    # and describing it first would spend a CPU-bound 12B generation on text
    # nobody consumes. NULL status, not 'running' — the composer must not show a
    # spinner for work that is never going to happen.
    pre_read = not chat_vision_enabled()

    now = int(time.time())
    db = get_db()
    try:
        db.execute(
            'INSERT INTO chat_attachments(id, conversation_id, message_id, path, mime,'
            " kind, description_status, latitude, longitude, position, created_at)"
            " VALUES (?,?,NULL,?,?,'image',?,?,?,?,?)",
            (attachment_id, conversation_id, str(path), mime,
             'running' if pre_read else None,
             coords[0] if coords else None, coords[1] if coords else None,
             position, now),
        )
        db.commit()
    except Exception:
        path.unlink(missing_ok=True)
        raise

    if pre_read:
        _read_attachment_bg(attachment_id, str(path))
    return _attachment_dict(_load_attachment(attachment_id)), None


def _do_read_attachment(path: str) -> str:
    from backend.ai.images import read_chat_photo

    p = chat_storage.resolve_stored_path(path)
    if p is None or not p.is_file():
        raise RuntimeError('The image file is missing')
    return read_chat_photo(p)


def _read_attachment_bg(attachment_id: str, path: str, *, now: bool = False) -> None:
    """Read the photo into text on the shared background worker.

    Fire-and-forget by design: a failure costs this turn the picture, never the
    upload or the message. The row records why, so the composer can say the
    photo wasn't read instead of quietly pretending the model saw it.
    """
    def _run():
        try:
            text, status, error = _do_read_attachment(path), 'done', None
        except (InferencePaused, Preempted):
            # The photo read runs on whatever `llama_vision_model` points at,
            # and `_repoint_vision_at_qwen36` points it at the chat model — so
            # this is GPU-lane work that a pause really does stop. Neither
            # exception is a failure of this photo: the llm_jobs row is what
            # remembers, and the worker requeues it. Recording 'error' here
            # would tell the composer the model refused to read a picture it
            # was never shown.
            raise
        except Exception as e:
            text, status, error = None, 'error', str(e) or 'Failed'
            logger.warning('Reading chat photo %s failed: %s', attachment_id, e)
        try:
            db = get_db()
            updates = {'description_status': status, 'description_error': error}
            if text is not None:
                updates['description'] = text
            build_update(db, 'chat_attachments', updates, 'id=?', (attachment_id,))
            db.commit()
        except Exception as e:
            logger.warning('Failed to record photo description for %s: %s', attachment_id, e)

    if now:
        _run()
    else:
        jobs.enqueue('chat.read_attachment', attachment_id, {'path': path})


@bp.post('/conversations/<id>/attachments')
def upload_attachments(id):
    db = get_db()
    if not db.execute('SELECT 1 FROM conversations WHERE id=?', (id,)).fetchone():
        return jsonify({'error': 'Not found'}), 404

    files = [f for f in request.files.getlist('image') if f]
    if not files:
        return jsonify({'error': 'image required'}), 400

    row = db.execute(
        'SELECT COALESCE(MAX(position), -1) + 1 AS n FROM chat_attachments'
        ' WHERE conversation_id=? AND message_id IS NULL',
        (id,),
    ).fetchone()
    position = row['n']

    # Best-effort: the browser sends these only when the user has granted
    # location and the reading arrived in time. Absent is the normal case, not
    # an error.
    coords = coord_pair(request.form.get('latitude'), request.form.get('longitude'))

    saved = []
    for f in files:
        attachment, err = _store_attachment(id, f, position + len(saved), coords)
        if err:
            # Anything already saved stays: the user attached several photos and
            # one being a .txt is no reason to throw the good ones away.
            if not saved:
                message, status = err
                return jsonify({'error': message}), status
            continue
        saved.append(attachment)
    return jsonify(saved), 201


@bp.get('/attachments/<attachment_id>')
def get_attachment(attachment_id):
    """One attachment row — polled by the composer while its photo is being read."""
    row = _load_attachment(attachment_id)
    if not row:
        return jsonify({'error': 'Not found'}), 404
    return jsonify(_attachment_dict(row))


@bp.get('/attachments/<attachment_id>/file')
def get_attachment_file(attachment_id):
    row = get_db().execute(
        'SELECT path, mime FROM chat_attachments WHERE id=?', (attachment_id,)
    ).fetchone()
    if not row:
        return jsonify({'error': 'Not found'}), 404
    path = chat_storage.resolve_stored_path(row['path'])
    if path is None or not path.is_file():
        return jsonify({'error': 'Not found'}), 404
    return send_file(path, mimetype=row['mime'] or None, conditional=True)


@bp.delete('/attachments/<attachment_id>')
def delete_attachment(attachment_id):
    """Remove a staged photo before it is sent.

    Only while `message_id IS NULL`: once a photo is part of a sent message it is
    part of what was said, and the reply may already have been built on it.
    """
    db = get_db()
    row = db.execute(
        'SELECT path, message_id FROM chat_attachments WHERE id=?', (attachment_id,)
    ).fetchone()
    if not row:
        return jsonify({'error': 'Not found'}), 404
    if row['message_id'] is not None:
        return jsonify({'error': 'That photo has already been sent'}), 409
    path = chat_storage.resolve_stored_path(row['path'])
    if path is not None:
        path.unlink(missing_ok=True)
    db.execute('DELETE FROM chat_attachments WHERE id=?', (attachment_id,))
    db.commit()
    return jsonify({'success': True})


# --- Voice messages ---------------------------------------------------------
#
# A dictated chat message. It mirrors POST /api/food/recordings, which mirrors
# POST /api/journal/recordings, because all three answer the same question: the
# phone holds the audio until the server confirms it and re-POSTs on every
# reconnect, so both ids come from the client and a replay must be a no-op —
# checked before the file is read, so a retry does not stream the recording to
# disk again to discover it was already there.
#
# What this one adds on the end is the reply. Everything else in the app stops at
# "the transcript is filed"; here the transcript *is* a question, and the whole
# point of the feature is that nobody has to be holding the phone when it gets
# answered. See backend/chat/autoreply.py.

MAX_AUDIO_BYTES = 100 * 1024 * 1024

_UNSUPPORTED_AUDIO = 'Unsupported file type — audio only'


def _append_message_text(db, message_id: str, text: str, *, source: str | None = None) -> None:
    """Add a clip's transcript to the end of a message.

    A blank line between clips, not a space — the same rule the food log's
    `_append_entry_text` follows, and for the same reason: the gap is the pause
    that was taken, and it is the only thing distinguishing "one thought, said
    twice" from a run-on sentence. A message that was typed *and* dictated keeps
    the typed half first, because that is the order it happened in.
    """
    row = db.execute('SELECT content FROM messages WHERE id=?', (message_id,)).fetchone()
    if row is None:
        return
    existing = (row['content'] or '').strip()
    merged = f'{existing}\n\n{text}' if existing else text
    authorship.record_change(db, 'messages', message_id, 'content', merged,
                             author=authorship.SPEECH, source=source)
    db.execute('UPDATE messages SET content=? WHERE id=?', (merged, message_id))


def _transcribe_recording_bg(attachment_id: str, message_id: str, path: str,
                             *, now: bool = False) -> None:
    """Transcribe one voice message, fold it into the message, then answer it.

    `InferencePaused` and `Preempted` are re-raised rather than recorded: both
    mean this clip has not been transcribed *yet*, and the `llm_jobs` row is what
    remembers to come back to it. Writing 'error' would tell the chat the model
    refused to listen to a recording it was never played.
    """
    def _run():
        from backend.routes import stt as stt_routes

        try:
            p = chat_storage.resolve_stored_path(path)
            if p is None or not p.is_file():
                raise RuntimeError('The recording is missing')
            text = stt_routes.transcribe_file(p)
            status, error = 'done', None
        except (InferencePaused, Preempted):
            raise
        except Exception as e:
            text, status, error = None, 'error', str(e) or 'Failed'
            logger.warning('Transcribing chat recording %s failed: %s', attachment_id, e)

        db = get_db()
        prior = db.execute(
            'SELECT transcript FROM chat_attachments WHERE id=?', (attachment_id,)
        ).fetchone()
        # Only the first time this clip produces a transcript. A re-run has to
        # refresh the clip's own text without pasting it into the message a
        # second time — the rule journal attachments and meal clips both follow.
        first_time = not (prior and prior['transcript'])
        updates = {'transcript_status': status, 'transcript_error': error}
        if text is not None:
            updates['transcript'] = text
        build_update(db, 'chat_attachments', updates, 'id=?', (attachment_id,))
        if text is not None and first_time:
            _append_message_text(db, message_id, text, source=attachment_id)
        db.commit()

        # Committed above, before the run starts: the reply is allowed to fail,
        # and when it does the question and its audio still have to be sitting in
        # the conversation afterwards.
        if text is None:
            return
        row = db.execute(
            'SELECT conversation_id FROM messages WHERE id=?', (message_id,)
        ).fetchone()
        if row is None:
            return
        try:
            autoreply.start_reply(row['conversation_id'], message_id)
        except (InferencePaused, Preempted):
            # The transcript is saved, so re-running this job is cheap and lands
            # on `first_time = False`. Let the job row bring it back.
            raise
        except Exception as e:
            logger.warning('Auto-reply for chat recording %s failed: %s', attachment_id, e)

    if now:
        _run()
    else:
        jobs.enqueue('chat.transcribe_recording', attachment_id,
                     {'message_id': message_id, 'path': path})


@bp.post('/conversations/<id>/recordings')
def create_recording(id):
    """Store a dictated message: its audio now, its words shortly after.

    Both ids are the client's, and the conversation is created if it is not
    there yet. A clip can outrun the conversation it belongs to — the composer
    creates it first, but a boot sweep after a crash sends only the clip — and
    the alternative to `INSERT OR IGNORE` is a 404 that strands the audio.

    A conversation created this way is filed under the day the clip was spoken
    (`capturedAt`, sent by the phone), so a replay landing the next day still
    goes to that day rather than the one it arrived on.
    """
    audio = request.files.get('audio')
    if audio is None or not audio.filename:
        return jsonify({'error': 'Missing audio file'}), 400
    attachment_id = (request.form.get('attachmentId') or '').strip()
    message_id = (request.form.get('messageId') or '').strip()
    if not attachment_id or not message_id:
        return jsonify({'error': 'attachmentId and messageId are required'}), 400

    db = get_db()
    # Before the file is read: a replay must not stream the recording to disk
    # again only to discover the row is already there.
    existing = _load_attachment(attachment_id)
    if existing:
        return jsonify({
            'id': message_id,
            'attachment': _attachment_dict(existing),
        }), 201

    ext = chat_storage.resolve_ext(audio.mimetype, audio.filename)
    # An explicit kind beats the extension, the way the food route's does: this
    # request is holding a voice memo, and `recording.webm` on its own does not
    # say so.
    if ext is None or chat_storage.kind_for_ext(ext) != 'audio':
        return jsonify({'error': _UNSUPPORTED_AUDIO}), 400
    path = chat_storage.attachment_path(id, attachment_id, ext)
    if path is None:
        return jsonify({'error': _UNSUPPORTED_AUDIO}), 400

    # When it was spoken, as the recording device says: a clip sent by a
    # background sync at 03:00 was not the user awake at 03:00 (backend/sleep.py
    # counts this row), and it belongs to the day it was said on.
    try:
        captured_at = optional_capture_time(request.form)
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    clock = int(time.time())
    # A capture time from the future is a wrong clock, not a plan.
    now = min(captured_at, clock) if captured_at is not None else clock
    db.execute(
        'INSERT OR IGNORE INTO conversations(id, title, day_key, mode, created_at, updated_at)'
        " VALUES (?,NULL,?,'chat',?,?)",
        (id, day_key_for(now), now, now),
    )
    db.execute(
        'INSERT OR IGNORE INTO messages(id, conversation_id, role, content, metadata,'
        " status, created_at) VALUES (?,?,'user',?,NULL,'done',?)",
        (message_id, id, (request.form.get('text') or '').strip(), now),
    )
    # The photos staged while this was being spoken. Bound here rather than by
    # add_message, because a dictated message never goes through add_message.
    _bind_attachments(db, id, message_id, _parse_attachment_ids(request.form.get('attachmentIds')))
    db.commit()

    path.parent.mkdir(parents=True, exist_ok=True)
    # Streamed to disk rather than read() into memory — this also runs on a
    # handheld with 8 GB of RAM, and a recording has no size limit until it is
    # on disk to measure.
    audio.save(path)
    size = path.stat().st_size
    if size == 0 or size > MAX_AUDIO_BYTES:
        path.unlink(missing_ok=True)
        _discard_empty_message(db, message_id)
        db.commit()
        return jsonify({
            'error': 'That recording was empty' if size == 0 else 'That recording is too large'
        }), 400 if size == 0 else 413

    # `position` puts the clip after whatever photos this message carries: the
    # picture was attached first, and the clip is what was said about it.
    row = db.execute(
        'SELECT COALESCE(MAX(position), -1) + 1 AS n FROM chat_attachments WHERE message_id=?',
        (message_id,),
    ).fetchone()
    db.execute(
        'INSERT INTO chat_attachments(id, conversation_id, message_id, path, mime,'
        " kind, transcript_status, position, created_at)"
        " VALUES (?,?,?,?,?,'audio','running',?,?)",
        (attachment_id, id, message_id, str(path), audio.mimetype, row['n'], now),
    )
    # Arrival, not capture: the list sorts by it and must not move backwards.
    db.execute('UPDATE conversations SET updated_at=? WHERE id=?', (clock, id))
    db.commit()
    _transcribe_recording_bg(attachment_id, message_id, str(path))

    return jsonify({
        'id': message_id,
        'attachment': _attachment_dict(_load_attachment(attachment_id)),
    }), 201


def _parse_attachment_ids(raw) -> list:
    """The photos this message is claiming. Anything unparseable means "none"
    rather than an error: the ids are a binding hint, and refusing the whole
    recording over a malformed one would lose the audio."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [str(x) for x in parsed] if isinstance(parsed, list) else []


def _discard_empty_message(db, message_id: str) -> None:
    """Roll back a message this request may have just created.

    Only while it is still empty and carries nothing — a replay arriving beside
    a real message must not delete it. The food route's rollback rule.
    """
    db.execute(
        "DELETE FROM messages WHERE id=? AND content='' AND role='user'"
        ' AND NOT EXISTS (SELECT 1 FROM chat_attachments WHERE message_id=?)',
        (message_id, message_id),
    )


@bp.post('/briefing/run')
def run_briefing_now():
    """Generate today's overnight briefing on demand (also used by the daemon)."""
    from backend.briefing_job import run_briefing
    from backend.ai.llm import EmptyCompletion
    try:
        result = run_briefing(force=True)
    except EmptyCompletion as e:
        return jsonify({'error': f'The model returned no usable briefing ({e}). '
                                 'Try a different chat/briefing model.'}), 502
    if result is None:
        return jsonify({'error': 'AI provider not configured or nothing to brief'}), 400
    return jsonify(result)


class _AcceptRejected(ValueError):
    """A proposal's data failed validation — 400, proposal stays pending."""


class _GenerationFailed(RuntimeError):
    """The LLM call an accept required came back empty — 502, proposal stays
    pending so the user can retry."""


def _accept_calendar(db, data: dict, ctx: dict) -> dict:
    day = ctx.get('reconstructionDay')
    if day:
        from backend.briefing_events import validate_event, calendar_for_day, _title
        try:
            validated = validate_event(data, day)
        except (ValueError, TypeError) as e:
            raise _AcceptRejected(str(e)) from e
        if any(_title(e['title']) == _title(validated['title']) for e in calendar_for_day(db, day)):
            raise _AcceptRejected('An event with this title already exists on that day; review or dismiss this suggestion')
        data.clear()
        data.update(validated)
    title = (data.get('title') or '').strip()
    if not title:
        raise _AcceptRejected('title required')
    when = (data.get('date') or '').strip()
    _, err = parse_due_date(when)
    if err or not when:
        raise _AcceptRejected('date must be a real date as YYYY-MM-DD')

    # all_day is explicitly the whole day, not merely untimed, so setting it
    # clears the clock rather than sitting alongside one. Rows with a NULL time
    # and all_day=0 predate the flag and stay merely untimed.
    all_day = data.get('allDay') is True
    start = None if all_day else ((data.get('time') or '').strip() or None)
    end = None if all_day else ((data.get('endTime') or '').strip() or None)

    # The six colour categories, ticked by hand on the card. Validated through
    # the same helper the calendar routes use, so a card can't put the column in
    # a state a manual edit there never could -- and, like that path, ticking any
    # stamps classified_at so the background classifier leaves the choice alone.
    from backend.routes.calendar import _category_tags_field
    category_cols, cat_err = _category_tags_field(data)
    if cat_err:
        raise _AcceptRejected(cat_err)

    now = int(time.time())
    id = str(ULID())
    description = data.get('description', '')
    if day and data.get('location'):
        description = f"{description}\n\nLocation: {data['location']}".strip()
    db.execute(
        'INSERT INTO calendar_events(id, title, description, date, time, end_time,'
        ' all_day, tags, category_tags, classified_at, created_at)'
        ' VALUES (?,?,?,?,?,?,?,?,?,?,?)',
        (id, title, description, when, start, end,
         1 if all_day else 0, json.dumps(data.get('tags', [])),
         category_cols.get('category_tags'), category_cols.get('classified_at'), now),
    )
    # Proposed by the assistant: its words, even where the card was tweaked
    # before Accept (the card does not say which fields were).
    authorship.mark_ai(db, 'calendar_events', id, 'title', title)
    authorship.mark_ai(db, 'calendar_events', id, 'description', description)
    if 'classified_at' not in category_cols:
        jobs.enqueue('calendar.classify', id, commit=False)
    return {'id': id}


def _accept_screenshot_titles(db, data: dict, ctx: dict) -> dict:
    """Rename each listed screenshot run, skipping any that stopped being
    unnamed while the card waited (renamed by hand, or deleted). Only a card
    where nothing at all could be renamed is refused: the rest of a batch is
    still what the user approved."""
    from backend.journal import screenshot_titles
    items = data.get('items')
    if not isinstance(items, list) or not items:
        raise _AcceptRejected('there are no screenshot runs on this card')
    for item in items:
        if not isinstance(item, dict):
            raise _AcceptRejected('each run needs an entryId and a title')
        # Checked up front so one bad name refuses the whole card while it is
        # still pending and editable, rather than half-applying it.
        try:
            screenshot_titles.clean_title(item.get('title'))
        except screenshot_titles.RenameRejected as e:
            raise _AcceptRejected(str(e)) from e
    renamed, skipped = [], []
    for item in items:
        try:
            renamed.append(screenshot_titles.rename_run(
                db, str(item.get('entryId') or ''), item.get('title')))
        except screenshot_titles.RenameRejected as e:
            skipped.append({'entryId': item.get('entryId'), 'reason': str(e)})
    if not renamed:
        raise _AcceptRejected(skipped[0]['reason'] if len(skipped) == 1 else
                              'none of these runs are still named "Screenshots"')
    return {'renamed': len(renamed), 'skipped': skipped}


def _accept_todo(db, data: dict, ctx: dict) -> dict:
    """A to-do card for *today's* bar: yesterday's unfinished item carried
    over by the briefing, or something the journal pass heard the user say
    they need to do. Idempotent on title, since the plan or a chat turn may
    have added the same thing in the meantime. An item that restates an open
    to-do or habit goes in linked to it (backend/day_plan.py)."""
    from backend import day_plan
    from backend.routes.tasks import _parse_due
    from backend.ai.todo import todo_title_and_notes
    from backend.todo_recurrence import parse_priority
    title = (data.get('title') or '').strip()
    if not title:
        raise _AcceptRejected('title required')
    if len(title) > 500:
        raise _AcceptRejected('title is too long')
    priority, err = parse_priority(data.get('priority'))
    if err:
        raise _AcceptRejected(err)
    due, err = _parse_due(data.get('due'))
    if err:
        raise _AcceptRejected(err)
    notes = data.get('notes')
    notes = (notes.strip() or None) if isinstance(notes, str) else None
    reason = data.get('reason') if isinstance(data.get('reason'), str) else None
    # A sentence for a title is split, the whole of it kept in the notes; the
    # link below is still matched against what the card said.
    said = title
    title, notes = todo_title_and_notes(said, notes)

    today = day_key_for()
    for row in db.execute('SELECT id, title FROM chat_todos WHERE day_key=?', (today,)):
        if day_plan.normalize_title(row['title']) == day_plan.normalize_title(title):
            return {'id': row['id']}
    # The card names its source; only a source that still exists is kept. A
    # journal entry is provenance, a to-do or habit is a live link.
    source = None
    source_type, source_id = data.get('sourceType'), data.get('sourceId')
    if source_type in day_plan.LIST_SOURCES and day_plan.source_open(db, source_type, source_id):
        source = (source_type, source_id)
    if source is None:
        source = day_plan.resolve_list_source(db, today, said)
    if source is not None:
        # Already in the bar under another wording: that row is this card.
        same = db.execute('SELECT id FROM chat_todos WHERE day_key=? AND source_type=? AND source_id=?',
                          (today, *source)).fetchone()
        if same:
            return {'id': same['id']}
    if source is None and source_type == 'journal' and isinstance(source_id, str) and db.execute(
            'SELECT 1 FROM journal_entries WHERE id=?', (source_id,)).fetchone():
        source = ('journal', source_id)
    now = int(time.time())
    return {'id': day_plan.insert_bar_row(db, today, title, now, notes=notes, due=due,
                                          priority=priority, source=source, reason=reason)}


def _accept_todo_review(db, data: dict, ctx: dict) -> dict:
    """The briefing's "you keep skipping this" card. Accepting applies the
    choice on it; dismissing it (no handler) keeps suggesting the item, at the
    backoff's spacing.

    - `drop`: stop suggesting it. A to-do moves to the archive list (still
      there, off the active plan); a habit or goal only stops being nudged.
    - `snooze`: out of the plan for a week.
    - `breakdown`: split into small first steps, added to today's bar; the
      original sits out a week while those get done.
    """
    from datetime import date, timedelta
    from backend import day_plan
    from backend.ai.todo import break_down_todo
    key = data.get('itemKey')
    choice = data.get('choice')
    if not isinstance(key, str) or not key:
        raise _AcceptRejected('itemKey required')
    if choice not in ('drop', 'snooze', 'breakdown'):
        raise _AcceptRejected("choice must be 'drop', 'snooze' or 'breakdown'")
    row = db.execute('SELECT title FROM chat_todo_suggestions WHERE item_key=?', (key,)).fetchone()
    if not row:
        raise _AcceptRejected('that suggestion no longer exists')
    now = int(time.time())
    today = day_key_for()
    week = (date.fromisoformat(today) + timedelta(days=8)).isoformat()
    source_type, source_id = day_plan.parse_key(key)
    if choice == 'drop':
        day_plan.drop(db, key, now)
        if source_type == 'todo':
            db.execute("UPDATE todos SET list='archive', updated_at=? WHERE id=? AND done=0",
                       (now, source_id))
        return {'choice': 'drop'}
    if choice == 'snooze':
        day_plan.snooze(db, key, week, now)
        return {'choice': 'snooze', 'until': week}
    title = day_plan.source_title(db, source_type, source_id) or row['title']
    try:
        steps = break_down_todo(title)
    except (InferencePaused, Preempted):
        raise
    except Exception as e:  # noqa: BLE001 — the model is down; the card stays open
        raise _GenerationFailed('Could not break that down right now') from e
    if not steps:
        raise _GenerationFailed('Could not break that down right now')
    from backend.routes.tasks import add_to_bar
    created = add_to_bar(db, today, [{'title': s, 'notes': f'A first step of: {title}'} for s in steps],
                         now)
    day_plan.snooze(db, key, week, now)
    return {'choice': 'breakdown', 'steps': [r['title'] for r in created]}


def _accept_habit_plan(db, data: dict, ctx: dict) -> dict:
    """An if-then plan from the morning review, for an obstacle that keeps
    coming back: accepting it makes the plan that habit's cue. The card is
    editable, so the cue is whatever the user left in it."""
    task_id = data.get('taskId')
    cue = data.get('cue')
    if not isinstance(task_id, str) or not task_id:
        raise _AcceptRejected('taskId required')
    if not isinstance(cue, str) or not cue.strip():
        raise _AcceptRejected('cue required')
    if len(cue) > 200:
        raise _AcceptRejected('cue is too long')
    if not db.execute('UPDATE daily_tasks SET cue=?, updated_at=? WHERE id=?',
                      (cue.strip(), int(time.time()), task_id)).rowcount:
        raise _AcceptRejected('that habit no longer exists')
    return {'id': task_id}


def _accept_gaming(kind: str):
    """The three gaming cards (backend/gaming/lock.py's accept_card): unlock
    after work, start on a day off, an hour more. The first two can free the
    GPU in the same tap when the user left that ticked. Model-free, since the
    GPU is about to be handed to a game."""
    def accept(db, data: dict, ctx: dict) -> dict:
        from backend.gaming import lock
        try:
            state = lock.accept_card(db, kind, data)
        except ValueError as e:
            raise _AcceptRejected(str(e)) from e
        paused = False
        if kind != 'extend_gaming' and data.get('pauseInference') is True:
            from backend.routes.settings import pause_inference_now
            paused = bool(pause_inference_now().get('paused'))
        current = state.get('session') or {}
        return {'day': state['day'], 'rating': state['ratingAtUnlock'], 'pausedInference': paused,
                'stopAt': current.get('stopAt'), 'budgetMinutes': current.get('budgetMinutes'),
                'earnedBy': state.get('earnedBy')}
    return accept


def _accept_habit(db, data: dict, ctx: dict) -> dict:
    """A habit the morning briefing suggested, with its if-then cue. Goes
    through the same cap as one typed in; a full list is a refusal the card
    shows rather than an eleventh habit."""
    from backend.routes.tasks import insert_daily_task
    title = (data.get('title') or '').strip()
    if not title or len(title) > 200:
        raise _AcceptRejected('title must be 1–200 characters')
    cue = data.get('cue') if isinstance(data.get('cue'), str) else None
    for row in db.execute('SELECT id, title FROM daily_tasks'):
        if row['title'].strip().lower() == title.lower():
            return {'id': row['id']}
    try:
        return {'id': insert_daily_task(db, title, cue=cue)}
    except ValueError as exc:
        raise _AcceptRejected(str(exc))


def _accept_calorie(db, data: dict, ctx: dict) -> dict:
    description = (data.get('description') or '').strip()
    if not description:
        raise _AcceptRejected('description required')
    calories = data.get('calories')
    if isinstance(calories, bool) or not isinstance(calories, int) or not (0 <= calories <= 20000):
        raise _AcceptRejected('calories must be an integer from 0 to 20000')

    now = int(time.time())
    id = str(ULID())
    day = data.get('date') or day_key_for()
    db.execute(
        'INSERT INTO calorie_logs(id, date, description, calories, created_at) VALUES (?,?,?,?,?)',
        (id, day, description, calories, now),
    )
    return {'id': id}


def _accept_flashcards(db, data: dict, ctx: dict) -> dict:
    from backend.ai.learning_generation import generate_cards
    from backend.routes.learning import _insert_cards
    from backend.tags import tags_json

    topic = (data.get('topic') or '').strip()
    if not topic:
        raise _AcceptRejected('topic required')
    related = db.execute(
        'SELECT content FROM journal_entries WHERE content LIKE ? LIMIT 3',
        (f'%{topic}%',),
    ).fetchall()
    text = f'Topic to learn: {topic}'
    if related:
        context = '\n\n---\n\n'.join(r['content'] for r in related)
        text += f"\n\nRelated notes from the user's journal:\n{context}"
    cards = generate_cards(text)
    if not cards:
        raise _GenerationFailed('No cards could be generated')
    ids = _insert_cards(
        cards, folder_id=data.get('folderId'), tags=tags_json(data.get('tags')),
        source_type='chat', source_id=None, derived_from=None,
        generation_context=text[:8000],
    )
    return {'count': len(ids)}


def _accept_recipe_link(db, data: dict, ctx: dict) -> dict:
    """Link a food entry to the recipe backend/food/recipe_match.py suspected
    it was cooked from. Both ids come off the proposal, not the (non-editable)
    card, so there's nothing here to validate beyond "do they still exist"."""
    entry_id = (data.get('entryId') or '').strip()
    recipe_id = (data.get('recipeId') or '').strip()
    if not entry_id or not recipe_id:
        raise _AcceptRejected('missing entry or recipe')
    if not db.execute('SELECT 1 FROM food_entries WHERE id=?', (entry_id,)).fetchone():
        raise _AcceptRejected('food entry no longer exists')
    recipe = db.execute('SELECT title FROM recipes WHERE id=?', (recipe_id,)).fetchone()
    if not recipe:
        raise _AcceptRejected('recipe no longer exists')
    db.execute(
        'UPDATE food_entries SET recipe_id=?, updated_at=? WHERE id=?',
        (recipe_id, int(time.time()), entry_id),
    )
    return {'recipeId': recipe_id, 'recipeTitle': recipe['title']}


def _accept_recipe(db, data: dict, ctx: dict) -> dict:
    from backend.routes.cookbook import _insert_recipe

    title = (data.get('title') or '').strip()
    if not title:
        raise _AcceptRejected('title required')
    content = (data.get('content') or '').strip()
    if not content:
        raise _AcceptRejected('content required')
    raw_tags = data.get('tags')
    tags = [t.strip() for t in raw_tags if isinstance(t, str) and t.strip()] \
        if isinstance(raw_tags, list) else []

    id = _insert_recipe(title, content, tags or None)
    return {'id': id}


def _source_user_message(db, message_id: str):
    """The user message this assistant reply was answering.

    A food proposal's two most important pieces — the photo and the exact words
    the user said — are not in the payload the model staged, and deliberately
    can't be: they are not the model's to write and not the card's to edit. They
    come from here instead, at accept time.
    """
    row = db.execute(
        'SELECT conversation_id, created_at FROM messages WHERE id=?', (message_id,)
    ).fetchone()
    if not row:
        return None
    # `created_at` is second-resolution and a whole exchange fits inside one
    # second, so the ULID is what actually orders these — the same reason
    # repo_snapshots queries tie-break on `id`. Comparing on the timestamp alone
    # picked up whatever the user typed *after* the reply.
    return db.execute(
        "SELECT id, content, raw_content FROM messages"
        " WHERE conversation_id=? AND role='user'"
        ' AND (created_at < ? OR (created_at = ? AND id < ?))'
        ' ORDER BY created_at DESC, id DESC LIMIT 1',
        (row['conversation_id'], row['created_at'], row['created_at'], message_id),
    ).fetchone()


def _device_position(db, message_id: str | None):
    """The device coordinates recorded when this message's photos were attached.

    The fallback behind EXIF, and it earns its place: iOS re-encodes an image
    that goes through the clipboard or a share sheet and drops its GPS, which is
    exactly what the composer's paste and drop paths produce. Without this a
    pasted meal photo is unlocatable even though the phone knew perfectly well
    where it was.
    """
    if not message_id:
        return None
    row = db.execute(
        'SELECT latitude, longitude FROM chat_attachments'
        ' WHERE message_id=? AND latitude IS NOT NULL AND longitude IS NOT NULL'
        ' ORDER BY position, created_at LIMIT 1',
        (message_id,),
    ).fetchone()
    return (row['latitude'], row['longitude']) if row else None


def _copy_attachments_to_food(db, message_id: str | None, entry_id: str) -> list:
    """Copy the message's photos and voice clips into the food entry's storage.

    Copied, not moved: they are part of what was said in the chat and stay on
    that message. Returns the new food-side paths **of the photos only** — the
    caller reads EXIF off them, and an audio file has none.

    A clip's kind is carried across rather than assumed. The meal already gets
    its words (they are in the message's own text by the time a proposal can be
    accepted), so this is about the recording itself: filed as `audio` it plays
    in the food log beside the plate, filed as `image` it is a picture nothing
    can render. Its transcript comes with it so the meal does not re-transcribe
    a clip that has already been through STT once.
    """
    import shutil

    from backend.food import storage as food_storage

    if not message_id:
        return []
    rows = db.execute(
        'SELECT id, path, mime, kind, transcript FROM chat_attachments WHERE message_id=?'
        ' ORDER BY position, created_at',
        (message_id,),
    ).fetchall()

    now = int(time.time())
    photos = []
    for position, row in enumerate(rows):
        source = chat_storage.resolve_stored_path(row['path'])
        if source is None or not source.is_file():
            continue
        media_id = str(ULID())
        ext = source.suffix.lower().lstrip('.')
        dest = food_storage.media_path(entry_id, media_id, ext)
        if dest is None:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            shutil.copyfile(source, dest)
        except OSError as e:
            # One that can't be copied costs the entry its picture, never the
            # entry — the meal and what was said about it still matter.
            logger.warning('Copying chat attachment %s into food entry failed: %s',
                           row['id'], e)
            continue
        kind = row['kind'] or 'image'
        transcript = row['transcript'] if kind == 'audio' else None
        db.execute(
            'INSERT INTO food_media(id, entry_id, kind, path, mime, position,'
            ' transcript, transcript_status, created_at)'
            ' VALUES (?,?,?,?,?,?,?,?,?)',
            (media_id, entry_id, kind, str(dest), row['mime'], position,
             transcript, 'done' if transcript else 'idle', now),
        )
        if kind == 'image':
            photos.append(dest)
    return photos


def _accept_food(db, data: dict, ctx: dict) -> dict:
    """Write a real food entry, not just a calorie count.

    `food_entries` already carries the raw/cleaned split this needs
    (`raw_content` verbatim, `notes` tidied), so what the user actually said
    survives in the food log the same way it does in a journal entry.
    """
    from backend.food.exif import extract_photo_meta
    from backend.tags import tags_json

    dish = (data.get('dish') or '').strip()
    if not dish:
        raise _AcceptRejected('dish required')

    calories = data.get('calories')
    if calories is not None:
        if isinstance(calories, bool) or not isinstance(calories, int) or not (0 <= calories <= 20000):
            raise _AcceptRejected('calories must be an integer from 0 to 20000')

    rating = data.get('rating')
    if rating is not None:
        if isinstance(rating, bool) or not isinstance(rating, int) or not (1 <= rating <= 5):
            raise _AcceptRejected('rating must be an integer from 1 to 5')

    raw_tags = data.get('tags')
    tags = [t.strip() for t in raw_tags if isinstance(t, str) and t.strip()] \
        if isinstance(raw_tags, list) else []

    source = _source_user_message(db, ctx.get('messageId'))
    # The dictated transcript in preference to the corrected text: raw_content is
    # only ever set when the two differ, and this column's whole job is to hold
    # what was actually said.
    raw_content = None
    if source is not None:
        raw_content = (source['raw_content'] or source['content'] or '').strip() or None

    now = int(time.time())
    entry_id = str(ULID())
    db.execute(
        'INSERT INTO food_entries(id, raw_content, dish, place, notes, rating, tags,'
        ' created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)',
        (entry_id, raw_content, dish, (data.get('place') or '').strip() or None,
         (data.get('notes') or '').strip() or None, rating,
         tags_json(tags) if tags else None, now, now),
    )

    photos = _copy_attachments_to_food(db, source['id'] if source else None, entry_id)

    # The photo is the source of truth for when and where the meal happened —
    # the same override backend/routes/food.py's create_entry applies, and it
    # matters more here, since the chat about a meal can come hours after it.
    overrides: dict = {}
    for p in photos:
        meta = extract_photo_meta(p)
        if meta['taken_at'] and 'created_at' not in overrides:
            overrides['created_at'] = meta['taken_at']
        if meta['latitude'] is not None and 'latitude' not in overrides:
            overrides['latitude'] = meta['latitude']
            overrides['longitude'] = meta['longitude']

    # Only when the photo itself said nothing. EXIF is where the picture was
    # taken; this is where the phone was when it was attached, which is the same
    # place often enough to be worth having and never better than the EXIF.
    if 'latitude' not in overrides:
        device = _device_position(db, source['id'] if source else None)
        if device:
            overrides['latitude'], overrides['longitude'] = device

    if overrides:
        build_update(db, 'food_entries', overrides, 'id=?', (entry_id,))
    entry_weather.nudge()

    result = {'id': entry_id, 'photos': len(photos)}
    if calories is not None:
        # A meal is a food entry; a calorie count is a Lifestyle row. Writing
        # both keeps the two views agreeing without merging the tables.
        day = data.get('date') or day_key_for(overrides.get('created_at', now))
        calorie_id = str(ULID())
        db.execute(
            'INSERT INTO calorie_logs(id, date, description, calories, created_at)'
            ' VALUES (?,?,?,?,?)',
            (calorie_id, day, dish, calories, now),
        )
        result['calorieLogId'] = calorie_id
    return result


# `flashcard_draft` is the one kind that never reaches here — it drafts
# flashcards immediately with no accept/dismiss step, and backend/delegate/
# runs.py filters it out before a proposal ever gets a persisted id.
def _accept_writing_note(db, data: dict, ctx: dict) -> dict:
    """A new note in the project the discussion belongs to. The project comes
    from the message's conversation, never from the card: the card is
    editable, and a project id on it would be a field that files a note into
    another book."""
    project_id = writing_notes.project_for_message(db, ctx.get('messageId'))
    if not project_id:
        raise _AcceptRejected('this discussion is no longer attached to a project')
    try:
        note_id = writing_notes.create(
            db, project_id, title=data.get('title') or '',
            content=data.get('content') or '', doc_type=data.get('docType'))
    except writing_notes.NoteRejected as e:
        raise _AcceptRejected(str(e)) from e
    # Proposed by the discussion: the model's words, even if tweaked on the card.
    made = db.execute('SELECT title, content FROM writing_context_docs WHERE id=?',
                      (note_id,)).fetchone()
    authorship.mark_ai(db, 'writing_context_docs', note_id, 'title', made['title'])
    authorship.mark_ai(db, 'writing_context_docs', note_id, 'content', made['content'])
    return {'id': note_id}


def _accept_writing_note_update(db, data: dict, ctx: dict) -> dict:
    project_id = writing_notes.project_for_message(db, ctx.get('messageId'))
    if not project_id:
        raise _AcceptRejected('this discussion is no longer attached to a project')
    try:
        return writing_notes.apply_update(
            db, project_id, note_id=str(data.get('noteId') or ''),
            mode=str(data.get('mode') or 'append'),
            content=data.get('content') or '',
            base_updated_at=data.get('baseUpdatedAt'),
            base_revision=data.get('baseRevision'),
            message_id=ctx.get('messageId'))
    except writing_notes.NoteRejected as e:
        raise _AcceptRejected(str(e)) from e


def _accept_writing_chapter_update(db, data: dict, ctx: dict) -> dict:
    project_id = writing_notes.project_for_message(db, ctx.get('messageId'))
    if not project_id:
        raise _AcceptRejected('this discussion is no longer attached to a project')
    try:
        return writing_chapters.apply_update(
            db, project_id, chapter_id=str(data.get('chapterId') or ''),
            mode=str(data.get('mode') or 'append'),
            content=data.get('content') or '', find=data.get('find'),
            message_id=ctx.get('messageId'))
    except writing_chapters.ChapterRejected as e:
        raise _AcceptRejected(str(e)) from e


_ACCEPT_HANDLERS = {
    'writing_note': _accept_writing_note,
    'writing_note_update': _accept_writing_note_update,
    'writing_chapter_update': _accept_writing_chapter_update,
    'calendar': _accept_calendar,
    'screenshot_titles': _accept_screenshot_titles,
    'calorie': _accept_calorie,
    'food': _accept_food,
    'recipe': _accept_recipe,
    'recipe_link': _accept_recipe_link,
    'flashcards': _accept_flashcards,
    'todo': _accept_todo,
    'todo_review': _accept_todo_review,
    'habit_plan': _accept_habit_plan,
    'habit': _accept_habit,
    'unlock_gaming': _accept_gaming('unlock_gaming'),
    'start_gaming': _accept_gaming('start_gaming'),
    'extend_gaming': _accept_gaming('extend_gaming'),
}


_proposal_resolution_lock = threading.Lock()


@bp.post('/proposals/<message_id>/<proposal_id>')
def resolve_proposal(message_id, proposal_id):
    # Two devices can approve at once. Read, write the event, and update the
    # metadata under one lock so both cannot observe the same pending card.
    # This app shares one SQLite connection across its request threads.
    with _proposal_resolution_lock:
        return _resolve_proposal(message_id, proposal_id)


def _resolve_proposal(message_id, proposal_id):
    """Accept or dismiss one delegate confirm card in place. A proposal is
    stamped with a stable id and 'pending' status the moment the run that
    staged it finishes, so this is the only place one ever leaves that state
    — surviving a reload or a dropped connection exactly like the reply
    itself now does."""
    body = request.json or {}
    action = body.get('action')
    if action not in ('accept', 'dismiss'):
        return jsonify({'error': "action must be 'accept' or 'dismiss'"}), 400

    db = get_db()
    row = db.execute('SELECT metadata FROM messages WHERE id=?', (message_id,)).fetchone()
    if not row:
        return jsonify({'error': 'message not found'}), 404
    meta = json.loads(row['metadata']) if row['metadata'] else {}
    proposals = meta.get('proposals')
    if not isinstance(proposals, list):
        return jsonify({'error': 'message has no proposals'}), 404
    proposal = next(
        (p for p in proposals if isinstance(p, dict) and p.get('id') == proposal_id), None
    )
    if not proposal:
        return jsonify({'error': 'proposal not found'}), 404
    # Only pending proposals are actionable — a resolved card can't flip.
    if proposal.get('status') != 'pending':
        return jsonify({'error': 'proposal already resolved'}), 400

    if action == 'dismiss':
        proposal['status'] = 'dismissed'
        if proposal.get('kind') == 'todo':
            # Turned down: neither the journal pass nor the briefing offers it
            # again for a few days (backend/day_plan.py).
            from backend import day_plan
            day_plan.record_card_dismissal(db, proposal.get('data') or {}, day_key_for(), int(time.time()))
    else:
        handler = _ACCEPT_HANDLERS.get(proposal.get('kind'))
        if handler is None:
            return jsonify({'error': f"unknown proposal kind {proposal.get('kind')!r}"}), 400
        # The card is editable, so the accepted values are whatever the user
        # has in front of them, not what the model first staged. Edited data
        # replaces the staged payload wholesale and goes through the same
        # handler — the handlers are the validation boundary, and nothing
        # arriving here is trusted just because a proposal exists.
        edited = body.get('data')
        if edited is not None and not isinstance(edited, dict):
            return jsonify({'error': 'data must be an object'}), 400
        data = edited if edited is not None else (proposal.get('data') or {})
        try:
            # `ctx` carries what the payload deliberately can't: which message
            # this card hangs off, so a handler can reach the photo and the
            # verbatim transcript without either becoming an editable field.
            result = handler(db, data, {'messageId': message_id,
                                       'reconstructionDay': proposal.get('reconstructionDay')})
        except _AcceptRejected as e:
            # Left 'pending' on purpose: a card that failed validation is one
            # the user still has to fix, so it must not collapse to a resolved
            # line that quietly lost their edit.
            return jsonify({'error': str(e)}), 400
        except _GenerationFailed as e:
            return jsonify({'error': str(e)}), 502
        # Stored back so a reload renders what was actually saved rather than
        # what was originally proposed.
        proposal['data'] = data
        proposal['result'] = result
        proposal['status'] = 'accepted'

    proposal['resolvedAt'] = int(time.time())
    meta['proposals'] = proposals
    db.execute('UPDATE messages SET metadata=? WHERE id=?', (json.dumps(meta), message_id))
    db.commit()

    # A newly-accepted food entry may be a homemade match for something
    # already in the recipe collection. Deferred to here (rather than inside
    # _accept_food) and run only after the commit above, since a background
    # thread opens its own connection and would otherwise race the write.
    if action == 'accept' and proposal.get('kind') == 'food' and proposal.get('result', {}).get('id'):
        from backend.food.recipe_match import check_homemade_recipe_match
        jobs.enqueue('food.recipe_match', proposal['result']['id'])

    return jsonify({'proposal': proposal})


def _format_event(kind: str, payload) -> str:
    if kind == 'step':
        return f'data: {json.dumps(payload)}\n\n'
    if kind == 'done':
        return f'data: {json.dumps({"done": True, **payload})}\n\n'
    return f'data: {json.dumps({kind: payload})}\n\n'


_TOOLSETS = ('chat', 'research', 'none')


def _toolset_for(body: dict, system_prompt: str) -> str:
    """Which tools this request's reply gets — explicit opt-in, else the old rule.

    The old rule was `tools_enabled = not system_prompt`, and it has to stay
    the default: the voice listener, task nudges and the morning check-in all
    post their own prompt, all speak their replies aloud, and for them a
    gathering turn is latency before the first spoken word with nowhere to show
    a step or read a clarifying question. The Writing discussion also posts a
    prompt but *is* a screen, so it asks for 'research' by name.

    An unrecognised value falls back rather than 400-ing: this is a streaming
    endpoint whose error path is a `data:` frame after a 200 has already gone
    out, and a typo in a client should cost the tools, not the reply.
    """
    asked = (body.get('toolset') or '').strip().lower()
    if asked in _TOOLSETS:
        return asked
    return 'chat' if not system_prompt else 'none'


def _writing_scope_for(body: dict, toolset: str) -> str | None:
    """The writing project this reply may recall from, or None.

    Gated on the toolset, so the Chat tab cannot acquire a project's chapters
    by adding a field, and the voice listener's 'none' stays 'none'.

    The existence check is not a safety boundary — the id is only ever bound
    into `project_id = ?`, so a made-up one returns no rows — it is there so
    the *prompt* stays honest. Telling the model it can read the project's
    other chapters and then answering every call with "nothing found" is the
    failure `discuss.system_prompt` warns about: a tool that always fails is
    worse than one that was never offered. Falls back rather than 400-ing,
    for `_toolset_for`'s reason.
    """
    if toolset != 'research':
        return None
    project_id = (body.get('writingProjectId') or '').strip()
    if not project_id:
        return None
    row = get_db().execute(
        'SELECT 1 FROM writing_projects WHERE id=?', (project_id,)
    ).fetchone()
    if row is None:
        logger.warning('chat/stream: unknown writingProjectId %s', project_id)
        return None
    return project_id


@bp.post('/stream')
def stream():
    """The Chat tab's one streaming endpoint.

    Four event kinds go out, all under SSE's single `data:` framing:
    `{tool: ...}` as each delegate tool call finishes, `{thinking: ...}` and
    `{content: ...}` as the reply streams, and one `{done: true, steps,
    sources, proposals}` before `[DONE]`. The browser persists `steps`/`sources`
    onto the assistant message and turns `proposals` into confirm cards — the
    live events are gone after a reload, so the same trace has to arrive twice.

    A `conversationId` in the body means this is the Chat tab talking to a
    real conversation it wants recorded — the reply then generates on a
    background thread (backend/delegate/runs.py) instead of inside this
    request, so a dropped connection doesn't lose it: the thread checkpoints
    the assistant row itself and finishes it regardless of who's still
    listening. Callers with no conversation to record into (the voice
    listener, morning check-in, Writing discussions — none of which have
    anywhere durable to put the reply) keep the original inline path.
    """
    if not is_ai_configured():
        return jsonify({'error': 'AI provider not configured'}), 400
    body = request.json or {}
    messages = body.get('messages', [])
    system_prompt = body.get('systemPrompt', '')
    conversation_id = body.get('conversationId')
    toolset = _toolset_for(body, system_prompt)
    writing_project_id = _writing_scope_for(body, toolset)
    # A Writing discussion's conversation row says which project it is, so the
    # server builds its prompt, picks its tools and asserts its scope — and
    # whatever the client sent for any of the three is ignored. That is what
    # lets the iOS app take part without a copy of the prompt, and what makes
    # the scope a server fact rather than a field in a request body.
    writing = writing_discuss.run_config(conversation_id)
    if writing:
        toolset, system_prompt, writing_project_id = writing

    if conversation_id:
        message_id = str(ULID())
        now = int(time.time())
        db = get_db()
        db.execute(
            "INSERT INTO messages(id, conversation_id, role, content, metadata,"
            " status, created_at) VALUES (?,?,'assistant','',NULL,'streaming',?)",
            (message_id, conversation_id, now),
        )
        db.commit()
        q = runs.start(message_id, messages, system_prompt,
                       toolset=toolset,
                       conversation_id=conversation_id,
                       writing_project_id=writing_project_id)

        def generate():
            relayed = 0
            drained = False
            started = time.monotonic()
            try:
                # First frame, and inside the try with everything else: a client
                # that hangs up before the first token is exactly the case worth
                # hearing about.
                yield f'data: {json.dumps({"messageId": message_id})}\n\n'
                while True:
                    kind, payload = q.get()
                    if kind == '_end':
                        drained = True
                        break
                    relayed += 1
                    yield _format_event(kind, payload)
                yield 'data: [DONE]\n\n'
            finally:
                # The run itself is unaffected — it owns the row and finishes
                # regardless (that is the whole point of the background
                # thread). But whether the *browser* stopped listening is the
                # one fact that separates "the reply was slow" from "the
                # connection dropped and the reply came back from the row",
                # and it is invisible from either side otherwise.
                if not drained:
                    logger.warning(
                        'Chat stream disconnected mid-reply after %.1fs and %d events '
                        '(message %s); the run continues in the background',
                        time.monotonic() - started, relayed, message_id,
                    )

        return Response(
            stream_with_context(generate()),
            mimetype='text/event-stream',
            headers={'Cache-Control': 'no-cache', 'Connection': 'keep-alive'},
        )

    # Acquired here, in the view, rather than inside generate(): the generator
    # body does not run until Werkzeug pulls the first item, so acquiring there
    # would leave the window between "user pressed Enter" and "first token"
    # looking idle to background work. Released in the generator's finally,
    # which also runs on GeneratorExit when the client disconnects mid-stream.
    def generate():
        try:
            # A caller-supplied systemPrompt means this is not the Chat tab —
            # it's the voice listener, a task nudge or the morning check-in,
            # none of which have a card to confirm anything on.
            for kind, payload in delegate_chat.stream_reply(
                messages, system_prompt, toolset=toolset,
                writing_project_id=writing_project_id,
            ):
                yield _format_event(kind, payload)
            yield 'data: [DONE]\n\n'
        except InferencePaused as e:
            # The SSE response is already 200 by the time this can happen, so a
            # 503 is not available — the flag on the frame is what lets the
            # client show the Resume banner instead of a red error.
            message, flags = refusal(e)
            yield f'data: {json.dumps({"error": message, **flags})}\n\n'
        except Exception as e:
            yield f'data: {json.dumps({"error": str(e)})}\n\n'

    return Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'Connection': 'keep-alive'},
    )
