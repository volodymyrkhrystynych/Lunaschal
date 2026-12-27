import json
import logging
import queue
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from flask import Blueprint, Response, jsonify, request, send_file, stream_with_context
from ulid import ULID
from backend import authorship
from backend import photo_orientation
from backend.db.connection import build_update, get_db, row_to_dict, search_journal_fts
from backend.capture_time import optional_capture_time as _optional_capture_time
from backend.capture_time import parse_capture_time as _parse_capture_time
from backend.day_boundary import day_bounds, day_key_for
from backend.weather import entry as entry_weather
from backend.geo import coord_pair
from backend.ai.journal import (
    PolishUnavailable,
    polish_journal_entry,
    generate_journal_metadata,
    generate_fic_commentary_metadata,
)
from backend.ai import jobs
from backend.ai.service import InferencePaused, Preempted, refusal
from backend import youtube_history
from backend.journal import archive, context_prompts, playable, storage, voice_drafts, web_archive, youtube_import
from backend.journal import location as entry_location
from backend.journal import photo_events
from backend.journal import refile
from backend.journal import video as journal_video
from backend.imaging import HEIC_EXTS, transcode_to_jpeg
from backend.learning.review_cards import carry_review_card, ensure_review_card
from backend.study import youtube
from backend.tags import tags_json

logger = logging.getLogger(__name__)

bp = Blueprint('journal', __name__, url_prefix='/api/journal')

_subscribers: list[queue.Queue] = []
_subscribers_lock = threading.Lock()
_screenshot_lock = threading.Lock()


def _notify_subscribers(entry_id: str) -> None:
    with _subscribers_lock:
        for q in _subscribers:
            q.put(entry_id)


@bp.get('/events')
def events():
    q: queue.Queue = queue.Queue()
    with _subscribers_lock:
        _subscribers.append(q)

    def generate():
        try:
            while True:
                try:
                    entry_id = q.get(timeout=30)
                    yield f'data: {json.dumps({"id": entry_id})}\n\n'
                except queue.Empty:
                    yield ': heartbeat\n\n'
        finally:
            with _subscribers_lock:
                _subscribers.remove(q)

    return Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'},
    )


def _enrich_with_curated_tags(db, dicts: list[dict]) -> list[dict]:
    if not dicts:
        return dicts
    ids = [d['id'] for d in dicts]
    placeholders = ','.join('?' * len(ids))
    tag_rows = db.execute(
        f'SELECT jec.entry_id, ct.name'
        f' FROM journal_entry_curated_tags jec'
        f' JOIN curated_tags ct ON ct.id = jec.tag_id'
        f' WHERE jec.entry_id IN ({placeholders})',
        ids,
    ).fetchall()
    tag_map: dict[str, list[str]] = {}
    for tr in tag_rows:
        tag_map.setdefault(tr['entry_id'], []).append(tr['name'])
    for d in dicts:
        d['curatedTags'] = tag_map.get(d['id'], [])
    return dicts


def _enrich_with_fic_refs(db, dicts: list[dict]) -> list[dict]:
    if not dicts:
        return dicts
    ids = [d['id'] for d in dicts]
    placeholders = ','.join('?' * len(ids))
    ref_rows = db.execute(
        f'SELECT jefr.journal_entry_id, jefr.fic_id, f.title AS fic_title,'
        f' jefr.chapter_id, fc.title AS chapter_title'
        f' FROM journal_entry_fic_refs jefr'
        f' JOIN fics f ON f.id = jefr.fic_id'
        f' LEFT JOIN fic_chapters fc ON fc.id = jefr.chapter_id'
        f' WHERE jefr.journal_entry_id IN ({placeholders})',
        ids,
    ).fetchall()
    ref_map: dict[str, list[dict]] = {}
    for r in ref_rows:
        ref_map.setdefault(r['journal_entry_id'], []).append({
            'ficId': r['fic_id'],
            'ficTitle': r['fic_title'],
            'chapterId': r['chapter_id'],
            'chapterTitle': r['chapter_title'],
        })
    for d in dicts:
        d['ficRefs'] = ref_map.get(d['id'], [])
    return dicts


def _enrich_with_idea_refs(db, dicts: list[dict]) -> list[dict]:
    """Attach the idea a dictated entry belongs to, when it still exists.

    Read through a join rather than trusted from the column: `idea_id` is
    cleared when an idea is deleted, but only where foreign keys are on for that
    connection — and a link pill that opens a 404 is worse than no pill. The
    title falls back to the idea's first line the way the Ideas list does
    (backend/research/idea_text.py), so an idea whose title has not been
    generated yet is still recognisable here.
    """
    if not dicts:
        return dicts
    from backend.research.idea_text import display_title

    ids = [d['id'] for d in dicts if d.get('ideaId')]
    titles: dict[str, str] = {}
    if ids:
        placeholders = ','.join('?' * len(ids))
        rows = db.execute(
            f'SELECT i.id, i.title, i.raw_content, i.content FROM ideas i'
            f' JOIN journal_entries je ON je.idea_id = i.id'
            f' WHERE je.id IN ({placeholders})',
            ids,
        ).fetchall()
        titles = {r['id']: display_title(dict(r)) for r in rows}
    for d in dicts:
        idea_id = d.get('ideaId')
        if idea_id and idea_id in titles:
            d['ideaTitle'] = titles[idea_id]
        else:
            # The idea is gone (or there never was one): drop the dangling id
            # too, so the client has one thing to test rather than two.
            d['ideaId'] = None
            d['ideaTitle'] = None
    return dicts


@bp.get('')
def list_entries():
    limit = min(int(request.args.get('limit', 50)), 100)
    offset = int(request.args.get('offset', 0))
    curated_tag_id = request.args.get('curated_tag_id')
    db = get_db()
    if curated_tag_id:
        rows = db.execute(
            'SELECT je.* FROM journal_entries je'
            ' JOIN journal_entry_curated_tags jec ON je.id = jec.entry_id'
            ' WHERE jec.tag_id = ?'
            ' ORDER BY je.created_at DESC LIMIT ? OFFSET ?',
            (curated_tag_id, limit, offset),
        ).fetchall()
    else:
        rows = db.execute(
            'SELECT * FROM journal_entries ORDER BY created_at DESC LIMIT ? OFFSET ?',
            (limit, offset),
        ).fetchall()
    dicts = [row_to_dict(r) for r in rows]
    return jsonify(_enrich_with_attachments(
        db,
        _enrich_with_fic_refs(
            db, _enrich_with_idea_refs(db, _enrich_with_curated_tags(db, dicts))
        ),
    ))


@bp.get('/search')
def search():
    query = request.args.get('query', '').strip()
    limit = min(int(request.args.get('limit', 50)), 100)
    if not query:
        return jsonify([])
    fts = search_journal_fts(query, limit)
    if not fts:
        return jsonify([])
    db = get_db()
    id_rank = {r['id']: r['rank'] for r in fts}
    placeholders = ','.join('?' * len(id_rank))
    rows = db.execute(
        f'SELECT * FROM journal_entries WHERE id IN ({placeholders})',
        list(id_rank),
    ).fetchall()
    dicts = sorted([row_to_dict(r) for r in rows], key=lambda d: id_rank.get(d['id'], 0))
    return jsonify(_enrich_with_attachments(
        db,
        _enrich_with_fic_refs(
            db, _enrich_with_idea_refs(db, _enrich_with_curated_tags(db, dicts))
        ),
    ))


@bp.get('/<id>')
def get_entry(id):
    db = get_db()
    row = db.execute('SELECT * FROM journal_entries WHERE id=?', (id,)).fetchone()
    if not row:
        return jsonify({'error': 'Not found'}), 404
    return jsonify(_enrich_with_attachments(
        db, _enrich_with_idea_refs(db, [row_to_dict(row)])
    )[0])


@bp.post('/context-prompts/prepare')
def prepare_context_prompts():
    # Only the phone's Daily page asks for today's (`{"includeToday": true}`);
    # the web's Chat cards are the backlog and nothing else.
    body = request.get_json(silent=True)
    include_today = isinstance(body, dict) and body.get('includeToday') is True
    db = get_db()
    entries = [row_to_dict(row) for row in context_prompts.prepare(db, include_today=include_today)]
    return jsonify(_enrich_with_context_event(db, _enrich_with_attachments(db, entries)))


@bp.get('/context-prompts/backlog')
def context_prompt_backlog():
    """Every entry waiting for context, a page at a time: the phone's Context
    feed. `before` is the previous page's `next` cursor."""
    before = None
    raw = request.args.get('before')
    if raw:
        stamp, _, last_id = raw.partition(':')
        try:
            before = (int(stamp), last_id)
        except ValueError:
            return jsonify({'error': 'before must be <created_at>:<id>'}), 400
        if not last_id:
            return jsonify({'error': 'before must be <created_at>:<id>'}), 400
    try:
        limit = int(request.args.get('limit', context_prompts.BACKLOG_PAGE))
    except ValueError:
        return jsonify({'error': 'limit must be a number'}), 400
    db = get_db()
    rows, cursor = context_prompts.backlog(db, before=before, limit=limit)
    entries = [row_to_dict(row) for row in rows]
    return jsonify({
        'items': _enrich_with_context_event(db, _enrich_with_attachments(db, entries)),
        'next': f'{cursor[0]}:{cursor[1]}' if cursor else None,
    })


_CONTEXT_EVENT_SQL = (
    'SELECT s.entry_id, e.id, e.description, e.category_tags, e.classified_at'
    ' FROM journal_screenshot_sessions s'
    ' JOIN calendar_events e ON e.id = s.calendar_event_id'
)


def _context_event(db, entry_id: str):
    """The calendar event a context answer also describes: the screenshot
    run's, found through its session. An ordinary event that merely links to
    the entry (`calendar_events.journal_id`) is not one; its categories are
    the person's to set in Calendar."""
    return db.execute(f'{_CONTEXT_EVENT_SQL} WHERE s.entry_id=?', (entry_id,)).fetchone()


def _enrich_with_context_event(db, entries: list[dict]) -> list[dict]:
    """`calendarEvent: {id, categoryTags}` on each prompt whose entry has an
    event, so the context screen can offer its categories for confirming."""
    if not entries:
        return entries
    ids = [entry['id'] for entry in entries]
    rows = db.execute(
        f'{_CONTEXT_EVENT_SQL} WHERE s.entry_id IN ({",".join("?" * len(ids))})', ids,
    ).fetchall()
    events = {row['entry_id']: row for row in rows}
    for entry in entries:
        event = events.get(entry['id'])
        entry['calendarEvent'] = None if event is None else {
            'id': event['id'],
            'categoryTags': _json_list(event['category_tags']),
        }
    return entries


def _json_list(raw) -> list:
    try:
        value = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


@bp.post('/<id>/context-prompt/suggest-categories')
def suggest_context_categories(id):
    """Categories for a context answer not saved yet, for the person to
    confirm before saving. Someone is waiting: a P1 call, 503 while paused."""
    from backend.ai import calendar as calendar_ai
    from backend.ai.provider import is_ai_configured

    body = request.get_json(silent=True) or {}
    content = body.get('content', '') if isinstance(body, dict) else ''
    if not isinstance(content, str):
        return jsonify({'error': 'content must be a string'}), 400
    db = get_db()
    entry = db.execute('SELECT title FROM journal_entries WHERE id=?', (id,)).fetchone()
    if entry is None:
        return jsonify({'error': 'Not found'}), 404
    linked = calendar_ai.linked_entry_context(db, id, words=content)
    if not linked or not is_ai_configured():
        return jsonify({'categories': []})
    try:
        categories = calendar_ai.suggest_categories(
            calendar_ai.category_prompt_text(entry['title'], None, linked))
    except InferencePaused:
        raise
    except Exception as e:
        # A suggestion is optional: the person can tick chips, or save and let
        # the classifier decide. A dead model is a 502, not a traceback.
        logger.warning('Category suggestion failed for %s: %s', id, e)
        return jsonify({'error': 'Could not suggest categories right now'}), 502
    return jsonify({'categories': categories})


def _apply_context_to_event(db, entry_id: str, content: str, categories: dict) -> None:
    """A context answer describes the screenshot run's event too: its words
    become the event's description if it has none, and the categories the
    person confirmed are its tags. Without confirmed ones the classifier
    judges it from those words: clearing `classified_at` here is what makes
    `_append_entry_text` (which runs next) queue it, once. Runs before the
    entry's text is appended, so the classifier reads the new words."""
    event = _context_event(db, entry_id)
    if event is None:
        return
    updates = dict(categories)
    if content and not (event['description'] or '').strip():
        authorship.record_change(db, 'calendar_events', event['id'], 'description', content,
                                 author=authorship.USER)
        updates['description'] = content
    if 'classified_at' not in categories:
        updates.update(classified_at=None, classification_error=None)
    if updates:
        build_update(db, 'calendar_events', updates, 'id=?', (event['id'],))


def _reclassify_context_event(db, entry_id: str) -> None:
    """A transcript landed on an entry whose event has never been judged."""
    event = _context_event(db, entry_id)
    if event is not None and event['classified_at'] is None:
        jobs.enqueue('calendar.classify', event['id'], commit=False)


@bp.post('/<id>/context-prompt')
def resolve_context_prompt(id):
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict):
        return jsonify({'error': 'Expected an object'}), 400
    action = body.get('action')
    content = body.get('content', '')
    if action not in ('save', 'dismiss'):
        return jsonify({'error': 'action must be save or dismiss'}), 400
    if action == 'save' and (not isinstance(content, str) or not content.strip()):
        return jsonify({'error': 'Context is required'}), 400
    categories: dict = {}
    if action == 'save' and body.get('categories') is not None:
        from backend.routes.calendar import _category_tags_field
        categories, error = _category_tags_field({'categoryTags': body['categories']})
        if error:
            return jsonify({'error': error}), 400
    db = get_db()
    with context_prompts.lock:
        row = db.execute('SELECT * FROM journal_entries WHERE id=?', (id,)).fetchone()
        if row is None:
            return jsonify({'error': 'Not found'}), 404
        if row['context_prompt_status'] != 'pending':
            if action == 'save' and row['context_prompt_status'] == 'dismissed':
                return jsonify({'error': 'This prompt was dismissed. Open the entry in Journal to add context.'}), 409
            if action == 'save':
                existing = (row['raw_content'] or row['content'] or '').strip()
                if existing != content.strip() and not existing.startswith(content.strip() + '\n\n'):
                    return jsonify({'error': 'This entry already has different context. Open it in Journal to edit it.'}), 409
            # Lost responses/replayed clicks cannot append the context twice.
            return jsonify({'success': True})
        if action == 'save':
            if (row['content'] or '').strip() or (row['raw_content'] or '').strip():
                return jsonify({'error': 'This entry already has context. Open it in Journal to edit it.'}), 409
            _apply_context_to_event(db, id, content.strip(), categories)
            _append_entry_text(db, id, content.strip())
        db.execute(
            'UPDATE journal_entries SET context_prompt_status=? WHERE id=?',
            ('answered' if action == 'save' else 'dismissed', id),
        )
        db.commit()
    _notify_subscribers(id)
    if action == 'save':
        _generate_metadata_bg(id, content.strip())
    return jsonify({'success': True})


def create_journal_entry(
    content: str,
    raw_content: str | None,
    created_at: int,
    *,
    title: str | None = None,
    tags=None,
    entry_id: str | None = None,
    polish: bool = False,
    pending_attachments: int = 0,
    coords: tuple[float, float] | None = None,
    auto_file: bool = False,
    goal_id: str | None = None,
) -> str | None:
    """Inserts a journal entry and kicks off background metadata generation
    (and, if `polish` and `raw_content` is set, background polish — the STT
    dictation path). `entry_id` lets a caller supply its own id for an
    idempotent replay (e.g. an offline-queued create, or a scheduler's
    catch-up promotion); a collision is a no-op and returns None.

    `pending_attachments` is how many files the client is about to upload
    against this id. Attachments necessarily arrive *after* the entry — they
    need its id — so without this the title would always be generated from the
    text alone, before any photo had been captioned. Given it, metadata waits.

    `coords` is the device fix the composer asked for, if the user pressed its
    location button. It is the entry's own location and the fallback for any
    photo on it that carries no GPS EXIF of its own — which is every picture
    taken through the camera rather than picked from the library.

    `auto_file` is the phone's Capture tab saying this could also have been a
    meal or a purchase: once its attachments settle it is read, and it may be
    moved out of the journal (see `autofile_entry`). An id that was already moved
    is a replay of that capture's create, and must not bring the entry back.

    `goal_id` marks the entry a goal change left behind (backend/goals/) — set
    in the INSERT itself, so the goal judge never sees it as evidence.

    A composer mints its entry id at the first recorded chunk, so a clip can
    reach `create_recording_entry` *before* this does — the boot sweep after a
    crash sends only the clip, and an offline queue can replay in either order.
    That leaves a row already here, created empty by the recording route, and a
    plain `INSERT OR IGNORE` would silently drop the words typed alongside the
    audio. So an existing row that is still empty is filled in instead; one that
    already has text is a genuine replay and is left alone.
    """
    id = entry_id or str(ULID())
    db = get_db()
    if entry_id and refile.refiled_to(db, entry_id):
        return None
    latitude, longitude = coords if coords else (None, None)
    source = 'device' if coords else None
    cur = db.execute(
        'INSERT OR IGNORE INTO journal_entries(id, content, raw_content, title, tags,'
        ' latitude, longitude, location_source, auto_file, goal_id, created_at, updated_at)'
        ' VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
        (id, content, raw_content, title, tags_json(tags),
         latitude, longitude, source, int(auto_file), goal_id, created_at, created_at),
    )
    # With no fix of its own, where the phone's trail was at that moment.
    if cur.rowcount and not coords:
        entry_location.fill(db, id)
    db.commit()
    if cur.rowcount == 0:
        if not content.strip():
            return None
        # COALESCE on the coordinates rather than a plain assignment: the
        # recording route may have located the row already, and a create with
        # no fix (button not pressed, permission refused) must not erase it.
        # A device fix arriving with the words replaces a trail lookup the
        # recording route made: measured beats looked up.
        adopted = db.execute(
            "UPDATE journal_entries SET content=?, raw_content=?, updated_at=?,"
            " latitude=COALESCE(?, latitude), longitude=COALESCE(?, longitude),"
            " location_source=COALESCE(?, location_source), auto_file=?"
            " WHERE id=? AND content='' AND COALESCE(raw_content, '')=''",
            (content, raw_content, created_at, latitude, longitude, source,
             int(auto_file), id),
        )
        if adopted.rowcount and not coords:
            entry_location.fill(db, id)
        db.commit()
        if not adopted.rowcount:
            return None
        # Deliberately falls through: the entry now has the text it was created
        # with, so it still needs its polish and its title. Its clips' own
        # transcripts append after this, and their passes re-run over the lot.
        _notify_subscribers(id)
        entry_weather.nudge()
        if polish and raw_content:
            _polish_bg(id, raw_content)
        _after_create(id, content, title, tags, pending_attachments, auto_file)
        return id
    _notify_subscribers(id)
    entry_weather.nudge()
    if polish and raw_content:
        _polish_bg(id, raw_content)
    _after_create(id, content, title, tags, pending_attachments, auto_file)
    return id


def _after_create(id: str, content: str, title, tags, pending_attachments: int,
                  auto_file: bool) -> None:
    """Title the entry — or, for a capture that may not be a journal entry at
    all, decide that first."""
    if title and tags:
        return
    _generate_metadata_bg(id, content, expect_attachments=pending_attachments,
                          auto_file=auto_file)


def _queue_todays_newspaper() -> None:
    """The day's first entry is one of the two triggers for downloading that
    day's newspaper (the other is a random time between 5 and 7 am — see
    `backend/newspapers/scheduler.py`). Never allowed to fail the save."""
    try:
        from backend.newspapers import scheduler as newspaper_scheduler
        newspaper_scheduler.queue_for_journal_entry()
    except Exception:
        pass


@bp.post('')
def create_entry():
    body = request.json or {}
    try:
        captured_at = _optional_capture_time(body)
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    raw_content = body.get('raw_content', '').strip()
    content = body.get('content', '').strip()

    try:
        replaces = _replaced_ids(body.get('replaces'))
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400

    try:
        pending = int(body.get('pendingAttachments') or 0)
    except (TypeError, ValueError):
        pending = 0
    # Clamped: this only ever delays a title, but an unbounded value from the
    # wire would park a thread on a condition that can never become true until
    # the cap ran out.
    pending = max(0, min(pending, 20))

    if raw_content:
        # STT path: save immediately with raw text, polish in background
        content = raw_content
    else:
        raw_content = None
        # An entry whose whole content is a photograph is a real entry, and the
        # composer offers Save for one: its button is enabled on a staged file
        # with no text at all. Refusing it here used to 400 that save, and the
        # cost did not stop at the error -- the photo is queued behind the
        # create in JOURNAL_LANE, so it then POSTed against an entry id that
        # would never exist, and its 404 is deliberately treated as "the create
        # is still coming" rather than terminal. One rejected save left a file
        # retrying forever, once per app launch.
        #
        # `pending` is what makes the empty body legible: it says files are on
        # their way to this id, which is the same promise that already makes
        # title generation wait for their captions. Empty with nothing coming is
        # still an accident and still refused.
        if not content and not pending:
            return jsonify({'error': 'content required'}), 400

    title = body.get('title') or None
    tags = body.get('tags') or None

    now = int(time.time())
    # Accept a client-supplied ULID so an offline-queued create replays
    # idempotently: create_journal_entry's INSERT OR IGNORE makes a duplicate
    # a no-op, and a None return means we've already saved this entry.
    id = body.get('id') or str(ULID())
    create_journal_entry(
        content, raw_content, captured_at if captured_at is not None else now,
        title=title, tags=tags, entry_id=id, polish=True,
        pending_attachments=pending,
        # Absent unless the composer's location button was pressed and the
        # device answered. `coord_pair` drops a half-sent pair rather than
        # storing a row that looks located and isn't.
        coords=coord_pair(body.get('latitude'), body.get('longitude')),
        # The phone's body is all strings; only its Capture tab sends this.
        auto_file=body.get('autoFile') in (True, '1', 'true'),
    )
    # A JSON true from the web, the string 'true' from the iPad, whose body is
    # all strings.
    if body.get('forReview') in (True, 'true'):
        # The notebook's For review switch: the pages come back as a learning
        # card. Before the replaced entries go, so a re-filed notebook keeps
        # the card it had, and its schedule, rather than starting over.
        db = get_db()
        carry_review_card(db, replaces, id)
        ensure_review_card(db, id)
        db.commit()
    if replaces:
        # An iPad newspaper filed again later in the day stands in for the
        # entry it was filed as before, so the day keeps one. After the insert,
        # so a create that fails leaves the old entry where it was; a replay
        # finds them already gone.
        db = get_db()
        for old in replaces:
            if old != id:
                delete_journal_entry(db, old)
        db.commit()
    _queue_todays_newspaper()
    return jsonify({'id': id}), 201


def _replaced_ids(value) -> list[str]:
    """`replaces` as the iPad sends it: comma-separated entry ULIDs."""
    if value in (None, ''):
        return []
    if not isinstance(value, str):
        raise ValueError('replaces must be comma-separated ids')
    ids = [_client_id(part) for part in value.split(',')]
    if any(i is None for i in ids):
        raise ValueError('replaces must be comma-separated ids')
    return ids


def _entry_coords(entry_id: str) -> tuple[float | None, float | None]:
    """The entry's own location, or `(None, None)`.

    Applies to every kind of attachment, not just images: a voice clip recorded
    on the spot was recorded somewhere, and it has no EXIF to read.
    """
    row = get_db().execute(
        'SELECT latitude, longitude FROM journal_entries WHERE id=?',
        (entry_id,),
    ).fetchone()
    if row is None or row['latitude'] is None or row['longitude'] is None:
        return None, None
    return row['latitude'], row['longitude']


def _attachment_polish_context(entry_id: str) -> str | None:
    """Non-speech descriptions of the entry's audio/video attachments, offered
    to the polish model as context for fixing a misheard word — the
    description comes from a different model/listener, and may have gotten a
    name right that raw_content's speech-to-text did not (see the 'Context:'
    handling in backend/ai/journal.py's system prompt)."""
    rows = get_db().execute(
        "SELECT name, description FROM journal_attachments"
        " WHERE entry_id=? AND kind IN ('audio','video','youtube')"
        " AND description_status='done' AND description IS NOT NULL",
        (entry_id,),
    ).fetchall()
    if not rows:
        return None
    return '\n'.join(f"{r['name']}: {r['description']}" for r in rows)


def _polish_context(entry_id: str) -> str | None:
    """Everything the polish model can check a misheard word against: the
    standing memory document (names already known about the user) plus the
    entry's own audio/video attachment descriptions. The same two references
    Chat dictation's now-removed correction pass used, folded into Journal's
    polish instead — one place to fix a misheard word, not two."""
    from backend.memory import get_memory

    parts = []
    memory = get_memory()
    if memory and memory.strip():
        parts.append(f'Things already known about the user:\n{memory.strip()}')
    attachments = _attachment_polish_context(entry_id)
    if attachments:
        parts.append(f"This entry's audio/video attachments:\n{attachments}")
    return '\n\n'.join(parts) if parts else None


@bp.post('/<id>/polish')
def polish_entry(id):
    row = get_db().execute('SELECT * FROM journal_entries WHERE id=?', (id,)).fetchone()
    if not row:
        return jsonify({'error': 'Not found'}), 404
    source = row['raw_content'] or ''
    if not source.strip():
        return jsonify({'error': 'No original transcription to polish'}), 400
    try:
        polished = polish_journal_entry(source, context=_polish_context(id))
    except PolishUnavailable as e:
        # Leave `content` exactly as it is. Writing the raw transcript back here
        # is what used to make an offline llama-server look like a broken button.
        # Both are 503, but a *paused* GPU is a state the user can fix from
        # Settings, so it is flagged for the banner rather than reported as
        # another way the model is broken.
        # An unreachable server raises a subclass of the pause, so it lands here
        # too; `refusal` gives it its own wording rather than "press Resume".
        if getattr(e, 'paused', False):
            message, flags = refusal(e.__cause__)
            return jsonify({'error': message, **flags}), 503
        return jsonify({'error': f'Polish unavailable: {e}'}), 503
    db = get_db()
    db.execute(
        'UPDATE journal_entries SET content=?, updated_at=? WHERE id=?',
        (polished, int(time.time()), id),
    )
    if polished == source:
        # Nothing to polish: the body is the transcript again and takes its
        # spans, recordings included (authorship.MIRRORS), as _polish_bg leaves it.
        authorship.clear(db, 'journal_entries', id, 'content')
    else:
        authorship.mark_ai(db, 'journal_entries', id, 'content', polished)
    db.commit()
    _notify_subscribers(id)
    # Regenerate title/tags from the polished text if they're missing
    entry = row_to_dict(db.execute('SELECT * FROM journal_entries WHERE id=?', (id,)).fetchone())
    if not entry.get('title') or not entry.get('tags'):
        _generate_metadata_bg(id, polished)
    return jsonify({'success': True, 'content': polished})


@bp.patch('/<id>')
def update_entry(id):
    body = request.json or {}
    updates: dict = {'updated_at': int(time.time())}
    if 'content' in body:
        updates['content'] = body['content']
    if 'title' in body:
        updates['title'] = body['title']
    if 'tags' in body:
        updates['tags'] = tags_json(body['tags'])
    db = get_db()
    authorship.record_edits(db, 'journal_entries', id, updates)
    build_update(db, 'journal_entries', updates, 'id=?', (id,))
    if any(field in body for field in ('content', 'title', 'tags')):
        _close_screenshot_session(db, id)
    db.commit()
    if 'content' in body:
        photo_events.enqueue(id)
    return jsonify({'success': True})


@bp.delete('/<id>')
def delete_entry(id):
    db = get_db()
    delete_journal_entry(db, id)
    db.commit()
    return jsonify({'success': True})


def delete_journal_entry(db, id):
    """Shared deletion side effects; caller owns the transaction."""
    session = db.execute(
        'SELECT calendar_event_id FROM journal_screenshot_sessions WHERE entry_id=?',
        (id,),
    ).fetchone()
    if session:
        # A run gets an event only after its second screenshot.
        if session['calendar_event_id']:
            db.execute('DELETE FROM calendar_events WHERE id=?',
                       (session['calendar_event_id'],))
    # A completed voice draft remains as replay/history after promotion. Its
    # entry link has no cascading delete because deleting the draft itself
    # would let a late upload replay recreate work the user just removed.
    photo_events.forget_entry(db, id)
    # Whatever still points at the entry is the user's own event now: an edited
    # photo event whose photos went (its ledger row with them), or one linked
    # some other way. `journal_id` has no ON DELETE, so leaving the link would
    # make the foreign key refuse the delete below.
    db.execute('UPDATE calendar_events SET journal_id=NULL WHERE journal_id=?', (id,))
    db.execute('UPDATE journal_voice_drafts SET entry_id=NULL WHERE entry_id=?', (id,))
    db.execute('DELETE FROM journal_entries WHERE id=?', (id,))


# --- Merging voice-only entries -----------------------------------------------
#
# A recording made with the bottom bar's Record button (create_recording_entry,
# below) lands as its own entry with no body text. If it turns out to belong
# with something already written that day, the entry as a whole is pointless —
# only merging is: fold its one attachment into another entry and delete the
# now-empty husk. Restricted to "nothing but a single recording" so a merge can
# never silently drop text or other attachments the source entry was carrying.

def _local_day(created_at: int) -> str:
    return day_key_for(created_at)


def _close_screenshot_session(db, entry_id: str) -> None:
    """Close one screenshot run when its entry gains user-authored context."""
    db.execute(
        'UPDATE journal_screenshot_sessions SET is_open=0, updated_at=?'
        ' WHERE entry_id=? AND is_open=1',
        (int(time.time()), entry_id),
    )


def _is_voice_only_entry(db, entry_id: str) -> bool:
    row = db.execute(
        'SELECT content FROM journal_entries WHERE id=?', (entry_id,)
    ).fetchone()
    if row is None or (row['content'] or '').strip():
        return False
    attachments = db.execute(
        'SELECT kind FROM journal_attachments WHERE entry_id=?', (entry_id,)
    ).fetchall()
    return len(attachments) == 1 and attachments[0]['kind'] == 'audio'


# --- the one-time recording backfill -----------------------------------------

@bp.get('/backfill/recordings')
def recording_backfill_status():
    """What a run would do, and how the running one is getting on.

    Both halves in one response because the panel shows one or the other and
    never both: before a run it is "112 clips, 24 entries", during it a bar.
    """
    from backend.journal import backfill

    return jsonify({**backfill.counts(), 'progress': backfill.status()})


@bp.post('/backfill/recordings')
def start_recording_backfill():
    from backend.journal import backfill

    if not backfill.start():
        return jsonify({'error': 'Already running'}), 409
    return jsonify(backfill.status()), 202


@bp.get('/<id>/merge-candidates')
def merge_candidates(id):
    """Other entries from the same local day as `id`, for the merge picker —
    matches the day window backend/routes/calendar.py's related-journals
    uses, since journal timestamps are local unix seconds either way."""
    db = get_db()
    row = db.execute(
        'SELECT created_at FROM journal_entries WHERE id=?', (id,)
    ).fetchone()
    if not row:
        return jsonify({'error': 'Not found'}), 404
    day = _local_day(row['created_at'])
    start, end = day_bounds(day)
    rows = db.execute(
        'SELECT * FROM journal_entries WHERE created_at >= ? AND created_at < ? AND id != ?'
        ' ORDER BY created_at DESC',
        (start, end, id),
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@bp.post('/<id>/merge')
def merge_entry(id):
    body = request.json or {}
    target_id = body.get('targetId')
    if not target_id:
        return jsonify({'error': 'targetId required'}), 400
    if target_id == id:
        return jsonify({'error': 'Cannot merge an entry into itself'}), 400

    db = get_db()
    source = db.execute('SELECT * FROM journal_entries WHERE id=?', (id,)).fetchone()
    if not source:
        return jsonify({'error': 'Not found'}), 404
    target = db.execute(
        'SELECT * FROM journal_entries WHERE id=?', (target_id,)
    ).fetchone()
    if not target:
        return jsonify({'error': 'Target entry not found'}), 404

    if not _is_voice_only_entry(db, id):
        return jsonify({
            'error': 'Only an entry with nothing but a single recording can be merged into another entry',
        }), 400
    if _local_day(source['created_at']) != _local_day(target['created_at']):
        return jsonify({'error': 'Entries must be from the same day'}), 400

    attachment = db.execute(
        'SELECT id FROM journal_attachments WHERE entry_id=?', (id,)
    ).fetchone()
    next_position = db.execute(
        'SELECT COALESCE(MAX(position), -1) + 1 AS next FROM journal_attachments'
        ' WHERE entry_id=?',
        (target_id,),
    ).fetchone()['next']
    db.execute(
        'UPDATE journal_attachments SET entry_id=?, position=? WHERE id=?',
        (target_id, next_position, attachment['id']),
    )
    _close_screenshot_session(db, target_id)
    db.execute('DELETE FROM journal_entries WHERE id=?', (id,))
    db.commit()
    _notify_subscribers(target_id)

    # The target has just gained a recording, and with it whatever was said and
    # heard in it — none of which was there when it was titled. This is the
    # third of the three late arrivals `_retitle_bg` exists for, and the only
    # one the user triggers by hand.
    _retitle_bg(target_id)

    merged = row_to_dict(
        db.execute('SELECT * FROM journal_entries WHERE id=?', (target_id,)).fetchone()
    )
    return jsonify(_enrich_with_attachments(
        db,
        _enrich_with_fic_refs(
            db, _enrich_with_idea_refs(db, _enrich_with_curated_tags(db, [merged]))
        ),
    )[0])


def _polish_bg(journal_id: str, raw_content: str, *, now: bool = False) -> None:
    def _run():
        try:
            polished = polish_journal_entry(
                raw_content, context=_polish_context(journal_id)
            )
            if polished == raw_content:
                return
        except PolishUnavailable as e:
            # The entry is already saved with its raw text as `content`; nothing
            # to undo, and nobody is waiting on a response.
            print(f'Background polish unavailable for {journal_id}: {e}')
            return
        try:
            db = get_db()
            db.execute(
                'UPDATE journal_entries SET content=?, updated_at=? WHERE id=?',
                (polished, int(time.time()), journal_id),
            )
            authorship.mark_ai(db, 'journal_entries', journal_id, 'content', polished)
            db.commit()
            _notify_subscribers(journal_id)
        except Exception as e:
            print(f'Background polish failed for {journal_id}: {e}')

    if now:
        _run()
    else:
        jobs.enqueue('journal.polish', journal_id, {'raw_content': raw_content})


# --- Attachments -------------------------------------------------------------
#
# Audio clips and photos hung off an entry. Two things shape the design:
#
# - Transcription and captioning are opt-in per attachment, never automatic on
#   upload. A voice memo attached to an entry is often kept *as audio* — the
#   point is to have the recording, not a wall of text — and on this hardware a
#   transcription is a real cost (Whisper/Parakeet on CPU) that shouldn't be
#   spent on every upload.
# - They run on the shared single-worker background executor and report through
#   `transcript_status`, so the request returns immediately and the existing
#   /events SSE stream tells the client when the text has landed.

# A phone voice memo of a long walk is tens of MB; a photo off the same phone is
# a few; a minute of 4K video is a few hundred. All three are generous ceilings
# whose job is to stop a mis-picked file from filling the disk, not to be a
# meaningful limit on real attachments. Uploads stream to disk rather than being
# read into memory, so a large video costs disk, not RAM.
MAX_AUDIO_BYTES = 100 * 1024 * 1024
MAX_IMAGE_BYTES = 25 * 1024 * 1024
MAX_VIDEO_BYTES = 1024 * 1024 * 1024
# A Live Photo's clip is three seconds; anything near this is not one.
MAX_MOTION_BYTES = 100 * 1024 * 1024

# A `file` attachment is anything the media tables didn't claim. The cap sits
# between audio and video: generous enough for a PDF, a zip or a spreadsheet,
# not so generous that a mis-picked disk image fills ./data.
MAX_FILE_BYTES = 250 * 1024 * 1024

_MAX_BYTES_BY_KIND = {
    'audio': MAX_AUDIO_BYTES,
    'image': MAX_IMAGE_BYTES,
    'video': MAX_VIDEO_BYTES,
    'file': MAX_FILE_BYTES,
}

_UNSUPPORTED_TYPE = 'Unsupported file type'

_DEFAULT_NAMES = {
    'audio': 'Audio', 'video': 'Video', 'image': 'Photo', 'file': 'File',
}

_ATTACHMENT_COLS = (
    'id, entry_id, kind, name, path, mime, size, position,'
    ' transcript, transcript_status, transcript_error,'
    ' description, description_status, description_error,'
    ' latitude, longitude, exif, source_url, duration_seconds, thumb_path,'
    ' import_status, import_error, captured_at, motion_path, motion_mime,'
    ' motion_size, image_version, auto_rotation, created_at'
)


def _attachment_dict(row) -> dict:
    d = row_to_dict(row)
    # `path` and `thumb_path` are server-side filesystem locations; the client
    # gets URLs instead.
    d.pop('path', None)
    thumb = d.pop('thumbPath', None)
    # A Live Photo's clip is served by its own route, so the path never leaves.
    d.pop('motionPath', None)
    d['hasMotion'] = bool(row['motion_path'])
    if row['motion_path']:
        d['motionUrl'] = f'/api/journal/attachments/{row["id"]}/motion'
    # Only when there is something to serve. A youtube attachment exists from
    # the moment the link is pasted and has no file until the download lands —
    # handing the client a URL to it then is a broken <video> on every card.
    if row['path']:
        d['url'] = photo_orientation.versioned(f'/api/journal/attachments/{row["id"]}/file', row)
    if thumb:
        d['thumbnailUrl'] = f'/api/journal/attachments/{row["id"]}/thumbnail'
    # Stored as text, handed over as an object — a client that got a JSON string
    # back would have to parse it a second time to read one tag. Unparseable is
    # treated as absent: the column is written only by us, so a row that fails
    # here is corrupt rather than differently shaped, and failing the whole
    # attachment list over one bad blob would hide the entry.
    if d.get('exif'):
        try:
            d['exif'] = json.loads(d['exif'])
        except (TypeError, ValueError):
            d['exif'] = None
    return d


def _enrich_with_attachments(db, dicts: list[dict]) -> list[dict]:
    if not dicts:
        return dicts
    authorship.attach(db, 'journal_entries', dicts)
    ids = [d['id'] for d in dicts]
    placeholders = ','.join('?' * len(ids))
    rows = db.execute(
        f'SELECT {_ATTACHMENT_COLS} FROM journal_attachments'
        f' WHERE entry_id IN ({placeholders})'
        f' ORDER BY position, created_at',
        ids,
    ).fetchall()
    by_entry: dict[str, list[dict]] = {}
    for r in rows:
        by_entry.setdefault(r['entry_id'], []).append(_attachment_dict(r))
    for d in dicts:
        d['attachments'] = by_entry.get(d['id'], [])
    return dicts


def _load_attachment(attachment_id: str):
    return get_db().execute(
        f'SELECT {_ATTACHMENT_COLS} FROM journal_attachments WHERE id=?',
        (attachment_id,),
    ).fetchone()


@bp.get('/<id>/attachments')
def list_attachments(id):
    db = get_db()
    rows = db.execute(
        f'SELECT {_ATTACHMENT_COLS} FROM journal_attachments WHERE entry_id=?'
        f' ORDER BY position, created_at',
        (id,),
    ).fetchall()
    return jsonify([_attachment_dict(r) for r in rows])


def _store_attachment(
    entry_id: str, file, name: str | None, attachment_id: str | None = None,
    *, media_only: bool = False, created_at: int | None = None,
    captured_at: int | None = None, motion=None, screenshot: bool = False,
):
    """Save one uploaded file as an attachment of `entry_id`.

    Returns `(attachment_dict, None)` on success and `(None, (error, status))`
    on a rejected upload. Split out of the upload route so the one-shot
    recording route below can reuse it — the two differ only in where the entry
    comes from, not in how a file becomes an attachment.

    `media_only` refuses the `file` catch-all kind. The composer's attach-a-file
    button wants that catch-all; the recording route does not — a `text/plain`
    arriving there means the phone sent the wrong blob, and storing it as a
    curiosity would hide a bug behind a 201.

    `attachment_id` lets a caller supply the id instead of minting one. Only the
    recording route does: a phone holds its audio until the upload is confirmed,
    so the same clip is re-POSTed until it lands, and a client-chosen id is what
    lets the replay be recognized (see `create_recording_entry`).

    `captured_at` is when the photo or video was *taken*, as the phone read it
    off the file; without it the file's own EXIF or QuickTime date is used.
    `motion` is a Live Photo's paired clip, accepted only beside an image.
    `screenshot` marks an image from the screenshot shortcut, so its caption
    transcribes the screen instead of describing a photo.
    """
    # NOT `or not file.filename`: a voice memo dragged out of the iOS Voice Memos
    # app arrives as a File with an empty name, and rejecting it here turned a
    # working drag-and-drop into "file is required". A nameless upload is fine —
    # the mime type carries the extension and _DEFAULT_NAMES carries the label.
    ext, kind = storage.resolve_upload(file.mimetype, file.filename)
    if media_only and kind == 'file':
        return None, (_UNSUPPORTED_TYPE + ' — audio, video or images only', 400)
    motion_ext = None
    if motion is not None:
        motion_ext, motion_kind = storage.resolve_upload(motion.mimetype, motion.filename)
        if kind != 'image' or motion_kind != 'video':
            return None, ('motion is a Live Photo clip: a video beside an image', 400)
    # iPhone stills arrive as HEIC, which only Safari can draw. Re-encoded once
    # here, keeping the EXIF (date, GPS) — the food log's rule, for its reason.
    heic = kind == 'image' and ext in HEIC_EXTS
    if heic:
        ext = 'jpg'

    # The user's label for the attachment. Falling back to the filename keeps a
    # list of attachments readable even when someone skips naming them.
    name = (name or '').strip()
    if not name:
        name = (file.filename or '').rsplit('/', 1)[-1] or _DEFAULT_NAMES[kind]

    attachment_id = attachment_id or str(ULID())
    path = storage.attachment_path(attachment_id, ext)
    if path is None:
        return None, (_UNSUPPORTED_TYPE, 400)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Streamed to disk rather than read() into memory: a phone video is happily
    # several hundred MB, and this app also runs on a handheld with 8 GB of RAM.
    if heic:
        if not transcode_to_jpeg(file, path):
            storage.delete_attachment_dir(attachment_id)
            return None, ('could not read this HEIC photo', 400)
    else:
        file.save(path)
    mime = 'image/jpeg' if heic else (file.mimetype or None)

    size = path.stat().st_size
    if size == 0:
        storage.delete_attachment_dir(attachment_id)
        return None, ('file is empty', 400)
    if size > _MAX_BYTES_BY_KIND[kind]:
        storage.delete_attachment_dir(attachment_id)
        return None, ('file is too large', 413)

    motion_path = motion_size = None
    if motion is not None:
        motion_path = storage.motion_path(attachment_id, motion_ext)
        if motion_path is None:
            storage.delete_attachment_dir(attachment_id)
            return None, (_UNSUPPORTED_TYPE, 400)
        motion.save(motion_path)
        motion_size = motion_path.stat().st_size
        if motion_size == 0 or motion_size > MAX_MOTION_BYTES:
            storage.delete_attachment_dir(attachment_id)
            return None, ('motion clip is empty or too large', 413 if motion_size else 400)

    # A photo should be located by where it was taken, not where it was
    # uploaded from — same helper the food log uses (backend/food/exif.py).
    # Falling back to the entry's own fix is the whole reason that fix is asked
    # for: iOS hands a picture taken through the browser's camera input over
    # with its GPS EXIF stripped, so for anything not picked out of the library
    # the EXIF read above finds nothing and this is the only location there is.
    # EXIF still wins when it exists — it says where the picture was taken,
    # while the entry's fix only says where it was written.
    #
    # The rest of the EXIF is kept alongside it, whole. The location is pulled
    # out into its own columns because the app reasons about it — a map, a
    # fallback, a validator; the block is the record of the photograph itself
    # and is read back for display, never queried.
    latitude = longitude = None
    exif_block = None
    duration = None
    has_poster = False
    if kind == 'image':
        from backend.food.exif import extract_exif_block, extract_photo_meta
        meta = extract_photo_meta(path)
        latitude, longitude = meta['latitude'], meta['longitude']
        block = extract_exif_block(path)
        exif_block = json.dumps(block) if block else None
        # The phone's date wins: it read OffsetTimeOriginal, and EXIF's bare
        # wall-clock time is only as right as the server's own timezone.
        if captured_at is None:
            captured_at = meta['taken_at']
    elif kind == 'video':
        # A probe and one decoded frame — under a second for a local file, and
        # no model involved, so done here rather than queued.
        probed = journal_video.probe(path)
        duration = probed['duration_seconds']
        if captured_at is None:
            captured_at = probed['captured_at']
        latitude, longitude = probed['latitude'], probed['longitude']
        poster = storage.thumb_path(attachment_id)
        has_poster = poster is not None and journal_video.make_poster(path, poster)
    if latitude is None:
        latitude, longitude = _entry_coords(entry_id)

    # Non-speech audio description auto-fires on upload (unlike the transcript,
    # which stays opt-in) as long as an audio model is actually configured —
    # otherwise every clip would land with a dead 'no model configured' error.
    from backend.ai.audio_description import is_audio_configured
    auto_describe = kind in ('audio', 'video') and is_audio_configured()
    description_status = 'running' if auto_describe else 'idle'

    # A photo's caption now fires on upload too, on the same terms, because the
    # entry's *title* is generated from it (see `_generate_metadata_bg`). Waiting
    # for someone to press Transcribe means the title never sees the picture,
    # which was the whole complaint. Audio/video transcription stays opt-in: it
    # is minutes of Whisper, not one vision call.
    from backend.ai.images import is_vision_configured
    auto_caption = kind == 'image' and is_vision_configured()
    transcript_status = 'running' if auto_caption else 'idle'

    db = get_db()
    position = db.execute(
        'SELECT COALESCE(MAX(position), -1) + 1 AS next FROM journal_attachments'
        ' WHERE entry_id=?',
        (entry_id,),
    ).fetchone()['next']
    try:
        # OR IGNORE, not plain INSERT: with a client-supplied id, two replays of
        # the same recording can race past the caller's existence check. Losing
        # that race must be a no-op — the `raise` below would rmtree the winner's
        # file out from under a perfectly good row.
        cur = db.execute(
            'INSERT OR IGNORE INTO journal_attachments'
            '(id, entry_id, kind, name, path, mime, size, position,'
            ' transcript_status, description_status, latitude, longitude, exif,'
            ' duration_seconds, thumb_path, captured_at, motion_path, motion_mime,'
            ' motion_size, is_screenshot, created_at)'
            ' VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (attachment_id, entry_id, kind, name, str(path), mime,
             size, position, transcript_status, description_status,
             latitude, longitude, exif_block,
             duration, str(storage.thumb_path(attachment_id)) if has_poster else None,
             captured_at, str(motion_path) if motion_path else None,
             (motion.mimetype or None) if motion is not None else None, motion_size,
             1 if screenshot and kind == 'image' else 0,
             created_at if created_at is not None else int(time.time())),
        )
        db.commit()
    except Exception:
        # Don't leave a file on disk that no row points at.
        storage.delete_attachment_dir(attachment_id)
        raise
    if cur.rowcount == 0:
        return _attachment_dict(_load_attachment(attachment_id)), None

    _notify_subscribers(entry_id)
    if kind == 'image' and not screenshot:
        photo_events.enqueue(entry_id)
    if auto_describe:
        _describe_attachment_bg(attachment_id, entry_id, str(path), name)
    photo_orientation.queue('journal_attachments', attachment_id)
    if auto_caption:
        _transcribe_attachment_bg(attachment_id, entry_id, kind, str(path), name)
    return _attachment_dict(_load_attachment(attachment_id)), None


@bp.post('/<id>/attachments')
def upload_attachment(id):
    """Attach a file to an entry that already exists.

    **Replaying this request must be a no-op**, for the same reason the
    recording route's replay must be: the composer now holds a staged photo in
    IndexedDB and re-POSTs it until the server confirms it, so a retry after a
    response that never made it back is the normal case on a phone. An optional
    client-supplied `attachmentId` is what lets the replay be recognized, and
    the early return below happens *before* the file is read so a replay does
    not stream the picture to disk again to discover it was already there.

    Without the id (paste and drop on the desktop, which upload once and
    surface their own error) every call mints a fresh one and behaves as it
    always has.
    """
    try:
        attachment_id = _client_id(request.form.get('attachmentId'))
        captured_at = _optional_capture_time(request.form)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    if attachment_id:
        existing = _load_attachment(attachment_id)
        if existing is not None:
            # Answer as if we'd just saved it so the client lets go of its local
            # copy — the whole point of the retry loop. Deliberately not checked
            # against `id`: an attachment we already hold is stored, and moving
            # it would be a stranger outcome than ignoring the duplicate POST.
            db = get_db()
            _close_screenshot_session(db, existing['entry_id'])
            db.commit()
            return jsonify(_attachment_dict(existing)), 201

    if refile.refiled_to(get_db(), id):
        return _forward_upload(id, attachment_id, lambda: {'id': attachment_id, 'entryId': id})

    entry = get_db().execute(
        'SELECT id FROM journal_entries WHERE id=?', (id,)
    ).fetchone()
    if not entry:
        return jsonify({'error': 'Not found'}), 404

    file = request.files.get('file')
    if file is None:
        return jsonify({'error': 'file is required'}), 400

    attachment, failure = _store_attachment(
        id, file, request.form.get('name'), attachment_id,
        captured_at=captured_at, motion=request.files.get('motion'),
    )
    if failure is not None:
        message, status = failure
        return jsonify({'error': message}), status
    db = get_db()
    _close_screenshot_session(db, id)
    db.commit()
    return jsonify(attachment), 201


def _forward_upload(entry_id: str, attachment_id: str | None, ack, *, audio: bool = False):
    """An upload for a journal entry that auto-filing has moved to the food
    log or the spending ledger. The phone sent it to the journal id because
    that is what it saved; it is answered the way the journal route would, so
    the capture is not failed for something the server did.

    `ack` builds the response body once `attachment_id` is settled — the replay
    of a part that was moved with the entry, or a part arriving late, which is
    stored on the entry where it now is."""
    db = get_db()
    if attachment_id and refile.forwarded_media(db, entry_id, attachment_id):
        return jsonify(ack()), 201
    file = request.files.get('file')
    if file is None:
        return jsonify({'error': 'file is required'}), 400
    if attachment_id is None:
        return jsonify({'error': 'This entry was filed elsewhere; send the attachment id'}), 409
    kind = 'audio' if audio and (file.mimetype or '').startswith('audio/') else None
    if not refile.store_forwarded(db, entry_id, file, attachment_id, kind=kind):
        return jsonify({'error': 'This entry was filed as a meal or a purchase,'
                                 ' which cannot hold this file'}), 409
    return jsonify(ack()), 201


def _capture_local_parts(attachment) -> tuple[str, str]:
    """Local date/time preserved in a screenshot's timestamp name."""
    try:
        captured = datetime.strptime(attachment['name'], '%Y-%m-%d %H:%M:%S')
    except ValueError:
        # A closed screenshot entry may have had an attachment renamed before
        # one was deleted. Its absolute capture instant remains a sound fallback.
        captured = datetime.fromtimestamp(attachment['created_at'])
    return captured.date().isoformat(), captured.strftime('%H:%M:%S')


def _sync_screenshot_event(db, session) -> None:
    """Recompute capture bounds and keep an event only for two or more shots."""
    attachments = db.execute(
        "SELECT id, name, created_at FROM journal_attachments WHERE entry_id=? AND kind='image'"
        ' ORDER BY created_at, id',
        (session['entry_id'],),
    ).fetchall()
    if not attachments:
        if session['calendar_event_id']:
            db.execute('DELETE FROM calendar_events WHERE id=?',
                       (session['calendar_event_id'],))
        return

    ordered = db.execute(
        'SELECT id FROM journal_attachments WHERE entry_id=? ORDER BY created_at, id',
        (session['entry_id'],),
    ).fetchall()
    for position, attachment in enumerate(ordered):
        db.execute(
            'UPDATE journal_attachments SET position=? WHERE id=?',
            (position, attachment['id']),
        )

    first = attachments[0]
    last = attachments[-1]
    first_date, first_time = _capture_local_parts(first)
    last_date, last_time = _capture_local_parts(last)
    db.execute(
        'UPDATE journal_screenshot_sessions SET first_captured_at=?,'
        ' last_captured_at=?, first_local_date=?, first_local_time=?,'
        ' last_local_date=?, last_local_time=?, updated_at=? WHERE entry_id=?',
        (first['created_at'], last['created_at'], first_date, first_time,
         last_date, last_time, int(time.time()), session['entry_id']),
    )
    db.execute(
        'UPDATE journal_entries SET created_at=MIN(created_at, ?),'
        ' updated_at=MAX(updated_at, ?) WHERE id=?',
        (first['created_at'], last['created_at'], session['entry_id']),
    )

    event_id = session['calendar_event_id']
    if len(attachments) < 2:
        if event_id:
            db.execute('DELETE FROM calendar_events WHERE id=?', (event_id,))
        return

    if not event_id:
        event_id = str(ULID())
        db.execute(
            'INSERT INTO calendar_events(id, title, date, time, end_time,'
            ' journal_id, created_at) VALUES (?,?,?,?,?,?,?)',
            (event_id, 'Screenshots', first_date, first_time[:5],
             last_time[:5], session['entry_id'], int(time.time())),
        )
        authorship.mark_ai(db, 'calendar_events', event_id, 'title', 'Screenshots')
        db.execute(
            'UPDATE journal_screenshot_sessions SET calendar_event_id=?'
            ' WHERE entry_id=?',
            (event_id, session['entry_id']),
        )
    # Calendar stores minute precision. A lower end time is already understood
    # as crossing midnight by the day view, so a run can span the date line.
    db.execute(
        'UPDATE calendar_events SET date=?, time=?, end_time=? WHERE id=?',
        (first_date, first_time[:5], last_time[:5], event_id),
    )


@bp.post('/screenshots')
def upload_screenshot():
    """Append one durable global capture to the current screenshot run.

    The attachment id is client-minted and checked before reading the file, so
    retrying after a lost response creates neither another picture nor another
    entry. The backend owns grouping because manual journal edits and recording
    entries happen here too; the listener cannot reliably observe those.
    """
    try:
        attachment_id = _client_id(request.form.get('attachmentId'))
        captured = _parse_capture_time(request.form.get('capturedAt'))
    except ValueError as exc:
        return jsonify({'error': str(exc)}), 400
    if attachment_id is None:
        return jsonify({'error': 'attachmentId required'}), 400

    with _screenshot_lock:
        existing = _load_attachment(attachment_id)
        if existing is not None:
            db = get_db()
            session = db.execute(
                'SELECT * FROM journal_screenshot_sessions WHERE entry_id=?',
                (existing['entry_id'],),
            ).fetchone()
            if session is not None:
                # The first attempt may have committed the attachment and lost
                # its connection before extending the event. Replay converges
                # that last step too, even when the session has since closed.
                _sync_screenshot_event(db, session)
                _merge_overlapping_screenshots(existing['entry_id'])
                db.commit()
            existing = _load_attachment(attachment_id)
            return jsonify({
                'id': existing['entry_id'],
                'attachment': _attachment_dict(_load_attachment(attachment_id)),
            }), 201

        file = request.files.get('file')
        if file is None:
            return jsonify({'error': 'file is required'}), 400
        if storage.resolve_upload(file.mimetype, file.filename)[1] != 'image':
            return jsonify({'error': 'file must be an image'}), 400

        db = get_db()
        from backend.journal.overlap import recording_for_interval
        captured_at = int(captured.timestamp())
        recording_id = recording_for_interval(db, captured_at, captured_at)
        session = db.execute(
            'SELECT * FROM journal_screenshot_sessions WHERE entry_id=?',
            (recording_id,),
        ).fetchone() if recording_id else db.execute(
            'SELECT * FROM journal_screenshot_sessions WHERE is_open=1'
            ' ORDER BY last_captured_at DESC LIMIT 1'
        ).fetchone()
        created_entry = False
        local_date = captured.date().isoformat()
        local_time = captured.strftime('%H:%M:%S')
        if session is None:
            entry_id = recording_id or str(ULID())
            if not recording_id:
                db.execute(
                    'INSERT INTO journal_entries(id, content, raw_content, title, tags,'
                    ' created_at, updated_at) VALUES (?,?,?,?,?,?,?)',
                    (entry_id, '', None, 'Screenshots', None,
                     captured_at, captured_at),
                )
                entry_location.fill(db, entry_id)
            now = int(time.time())
            db.execute(
                'INSERT INTO journal_screenshot_sessions('
                ' entry_id, calendar_event_id, is_open, first_captured_at,'
                ' last_captured_at, first_local_date, first_local_time,'
                ' last_local_date, last_local_time, created_at, updated_at)'
                ' VALUES (?,NULL,?,?,?,?,?,?,?,?,?)',
                (entry_id, 0 if recording_id else 1, captured_at, captured_at, local_date,
                 local_time, local_date, local_time, now, now),
            )
            db.commit()
            session = db.execute(
                'SELECT * FROM journal_screenshot_sessions WHERE entry_id=?',
                (entry_id,),
            ).fetchone()
            created_entry = not recording_id

        name = captured.strftime('%Y-%m-%d %H:%M:%S')
        try:
            attachment, failure = _store_attachment(
                session['entry_id'], file, name, attachment_id,
                media_only=True, created_at=captured_at, screenshot=True,
            )
        except Exception:
            if created_entry:
                if session['calendar_event_id']:
                    db.execute('DELETE FROM calendar_events WHERE id=?',
                               (session['calendar_event_id'],))
                db.execute('DELETE FROM journal_entries WHERE id=?',
                           (session['entry_id'],))
                db.commit()
            raise
        if failure is not None:
            if created_entry:
                if session['calendar_event_id']:
                    db.execute('DELETE FROM calendar_events WHERE id=?',
                               (session['calendar_event_id'],))
                db.execute('DELETE FROM journal_entries WHERE id=?',
                           (session['entry_id'],))
                db.commit()
            message, status = failure
            return jsonify({'error': message}), status

        _sync_screenshot_event(db, session)
        # A run may grow across a recording interval after the audio arrived.
        target_id = _merge_overlapping_screenshots(session['entry_id'])
        db.commit()
        _notify_subscribers(target_id)
        return jsonify({'id': target_id, 'attachment': _attachment_dict(
            _load_attachment(attachment_id))}), 201


def _merge_overlapping_screenshots(entry_id):
    from backend.journal.overlap import merge_screenshot_runs, recording_for_interval
    db = get_db()
    session = db.execute('SELECT * FROM journal_screenshot_sessions WHERE entry_id=?',
                         (entry_id,)).fetchone()
    target_id = entry_id
    if session:
        target_id = recording_for_interval(db, session['first_captured_at'],
                                           session['last_captured_at']) or entry_id
    removed = merge_screenshot_runs(db, target_id)
    if removed:
        session = db.execute('SELECT * FROM journal_screenshot_sessions WHERE entry_id=?',
                             (target_id,)).fetchone()
        _sync_screenshot_event(db, session)
        db.commit()
        for source in removed:
            _notify_subscribers(source)
        _notify_subscribers(target_id)
        _retitle_bg(target_id)
    return target_id if entry_id in removed else entry_id


def _finish_recording_overlap(attachment_id, captured_at, duration):
    """Also run on replay, in case a process stopped just after saving audio."""
    attachment = _load_attachment(attachment_id)
    if captured_at is None or attachment['kind'] != 'audio':
        return
    if attachment['duration_seconds'] is None:
        if duration is None:
            from backend.ai.audio_description import _probe_duration
            duration = _probe_duration(Path(attachment['path']))
        if duration is None:
            return
    with _screenshot_lock:
        db = get_db()
        db.execute('UPDATE journal_attachments SET duration_seconds=COALESCE(duration_seconds, ?)'
                   ' WHERE id=?', (duration, attachment_id))
        db.commit()
        _merge_overlapping_screenshots(attachment['entry_id'])


_ULID_RE = re.compile(r'^[0-9A-HJKMNP-TV-Z]{26}$')


def _client_id(value: str | None) -> str | None:
    """A client-supplied ULID, or None if absent. Raises ValueError on a
    malformed one rather than falling back to a fresh id — an attachment id
    becomes a directory name, and silently substituting a different id would
    also break the very replay the client is counting on.
    """
    value = (value or '').strip()
    if not value:
        return None
    if not _ULID_RE.match(value):
        raise ValueError('id must be a ULID')
    return value


def _link_recording_idea(entry_id: str, idea_id: str, repo_id=None) -> None:
    """Open the idea half of an Ideas-tab recording and point the entry at it."""
    from backend.routes.ideas import create_recording_idea

    create_recording_idea(idea_id, repo_id)
    db = get_db()
    db.execute('UPDATE journal_entries SET idea_id=? WHERE id=?', (idea_id, entry_id))
    db.commit()


def _link_recording_todo(entry_id: str, todo_id: str) -> None:
    """Mark a recording's entry as the Watch's To-do: once its words land,
    `todo.from_entry` makes the to-do under `todo_id`.

    Set once and never moved, so a replay carrying the same id changes nothing.
    A replay that arrives after the words already landed (the first call stored
    the clip and died before this link) queues the to-do itself, since the
    transcript will not land a second time to do it.
    """
    db = get_db()
    db.execute('UPDATE journal_entries SET todo_id=? WHERE id=? AND todo_id IS NULL',
               (todo_id, entry_id))
    row = db.execute('SELECT raw_content FROM journal_entries WHERE id=?', (entry_id,)).fetchone()
    if row and (row['raw_content'] or '').strip():
        jobs.enqueue('todo.from_entry', entry_id, commit=False)
    db.commit()


def _link_recording_fic(entry_id: str, fic_id: str, chapter_id: str | None) -> None:
    """Point a recording's entry at the fic (and chapter) it was dictated over.

    The reader's commentary microphone sends these ids *with* the upload rather
    than linking in a second request, for the same reason `ideaId` is on this
    endpoint at all: the upload is replayed until it lands, so a link made by a
    separate call is the one step in the sequence that a dropped connection can
    lose — leaving the commentary in the journal with nothing saying which
    chapter it was about.

    Idempotent like every other half of this route: the same (entry, fic,
    chapter) triple inserts once. A fic or chapter that no longer exists is
    dropped rather than failing the upload — the audio is the irreplaceable
    half, and an entry that lost its link is still the entry.
    """
    db = get_db()
    if not db.execute('SELECT id FROM fics WHERE id=?', (fic_id,)).fetchone():
        print(f'Recording {entry_id} references unknown fic {fic_id}; link skipped')
        return
    if chapter_id and not db.execute(
        'SELECT id FROM fic_chapters WHERE id=? AND fic_id=?', (chapter_id, fic_id)
    ).fetchone():
        print(f'Recording {entry_id} references unknown chapter {chapter_id}; '
              'linking to the fic alone')
        chapter_id = None
    existing = db.execute(
        'SELECT id FROM journal_entry_fic_refs'
        ' WHERE journal_entry_id=? AND fic_id=? AND chapter_id IS ?',
        (entry_id, fic_id, chapter_id),
    ).fetchone()
    if existing:
        return
    db.execute(
        'INSERT INTO journal_entry_fic_refs(id, journal_entry_id, fic_id, chapter_id, created_at)'
        ' VALUES (?,?,?,?,?)',
        (str(ULID()), entry_id, fic_id, chapter_id, int(time.time())),
    )
    db.commit()


@bp.post('/recordings')
def create_recording_entry():
    """Save a recording as a journal entry, optionally transcribing it.

    Both bottom-bar journal buttons finish here. Record leaves the entry body
    empty; Journal passes `transcribe=true`, which queues the stored attachment
    for transcription into the entry body. Uploading first means the original
    recording survives either path and any later transcription failure.

    Entry and attachment are created in one request so a failed upload can't
    leave an empty entry behind — the entry row is removed if the file is
    rejected.

    **Replaying this request must be a no-op.** The phone keeps a recording in
    IndexedDB until the server confirms it landed, and re-POSTs it on every
    reconnect until then — so a retry after a response that never made it back
    is the normal case, not an edge case. `id` and `attachmentId` therefore come
    from the client, and both halves are idempotent: `INSERT OR IGNORE` for the
    entry (as in `create_entry`), and an early return on an attachment id we
    already hold. The attachment check comes *first*, before the file is read,
    so a replay doesn't stream a hundred megabytes to disk to discover it was
    already there.

    `ideaId` is the Ideas tab's Record button, where the same clip is also an
    idea. One upload, one transcription, two rows: the entry below and an empty
    idea, linked by `journal_entries.idea_id` and filled in together when the
    transcript lands. That id is the client's too, for the same replay reason.

    `ficId` (with an optional `chapterId`) is the fanfic reader's commentary
    microphone, and rides along here for the same reason: the entry it makes is
    commentary *on a chapter*, and the link that says so has to survive the
    replay loop along with the audio. See `_link_recording_fic`.
    """
    try:
        from backend.journal.overlap import duration_seconds
        duration = duration_seconds(request.form.get('durationSeconds'))
        captured_at = _optional_capture_time(request.form)
        entry_id = _client_id(request.form.get('id'))
        attachment_id = _client_id(request.form.get('attachmentId'))
        idea_id = _client_id(request.form.get('ideaId'))
        fic_id = _client_id(request.form.get('ficId'))
        chapter_id = _client_id(request.form.get('chapterId'))
        todo_id = _client_id(request.form.get('todoId'))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    db = get_db()
    transcribe = request.form.get('transcribe', '').lower() in ('1', 'true', 'yes')

    if attachment_id:
        existing = _load_attachment(attachment_id)
        if existing is not None:
            if idea_id:
                # Converge rather than assume: the first call could have stored
                # the file and died before writing the idea. Both statements are
                # idempotent, so a normal replay changes nothing.
                _link_recording_idea(existing['entry_id'], idea_id,
                                     request.form.get('repoId'))
            if fic_id:
                # Same convergence, same reason: a first call that stored the
                # clip and died before the link would otherwise leave the
                # commentary permanently detached from its chapter.
                _link_recording_fic(existing['entry_id'], fic_id, chapter_id)
            if todo_id:
                _link_recording_todo(existing['entry_id'], todo_id)
            if transcribe:
                _queue_attachment_transcription(
                    existing, into_entry=True, skip_completed=True
                )
            db = get_db()
            _close_screenshot_session(db, existing['entry_id'])
            db.commit()
            if not idea_id and not fic_id and not todo_id:
                _finish_recording_overlap(attachment_id, captured_at, duration)
            # Already stored. Answer as if we'd just saved it so the client
            # clears its local copy — the whole point of the retry loop.
            return jsonify(
                {'id': existing['entry_id'], 'attachment': _attachment_dict(
                    _load_attachment(attachment_id))}
            ), 201

    if entry_id and refile.refiled_to(db, entry_id):
        # Before the INSERT OR IGNORE below, which would otherwise bring the
        # moved entry back as an empty journal entry holding this clip.
        return _forward_upload(
            entry_id, attachment_id,
            lambda: {'id': entry_id, 'attachment': {'id': attachment_id}}, audio=True,
        )

    file = request.files.get('file')
    if file is None:
        return jsonify({'error': 'file is required'}), 400

    now = int(time.time())
    entry_id = entry_id or str(ULID())
    cur = db.execute(
        'INSERT OR IGNORE INTO journal_entries(id, content, raw_content, title,'
        ' tags, created_at, updated_at) VALUES (?,?,?,?,?,?,?)',
        (entry_id, '', None, (request.form.get('title') or '').strip() or None,
         None, captured_at if captured_at is not None else now, now),
    )
    db.commit()
    # Only an entry this request created may be cleaned up below: a replay whose
    # file is rejected must not delete the entry an earlier call got right.
    created_entry = cur.rowcount > 0
    if created_entry:
        # A recording carries no fix (the Watch has none, nor does the bottom
        # bar's Record): the trail says where it was made.
        if entry_location.fill(db, entry_id):
            db.commit()
        entry_weather.nudge()

    def _rollback_entry():
        if not created_entry:
            return
        db.execute('DELETE FROM journal_entries WHERE id=?', (entry_id,))
        db.commit()

    try:
        attachment, failure = _store_attachment(
            entry_id, file, request.form.get('name') or 'Recording', attachment_id,
            media_only=True,
            created_at=captured_at,
        )
    except Exception:
        _rollback_entry()
        raise
    if failure is not None:
        _rollback_entry()
        message, status = failure
        return jsonify({'error': message}), status

    # A recording attached from the editor adds a different kind of context to
    # an existing screenshot entry. A newly-created recording entry already
    # closes the prior session through the database insert trigger.
    _close_screenshot_session(db, entry_id)
    db.commit()

    if idea_id:
        # After the file, not before: a rejected upload rolls the entry back,
        # and an idea left pointing at nothing would be a permanently empty row
        # in the backlog with no recording to explain it.
        _link_recording_idea(entry_id, idea_id, request.form.get('repoId'))

    if fic_id:
        # After the file for the same reason: a fic ref to a rolled-back entry
        # would put a dead row in the reader's commentary history.
        _link_recording_fic(entry_id, fic_id, chapter_id)

    if todo_id:
        # After the file too: the to-do is made from this entry's words, and an
        # entry rolled back has none.
        _link_recording_todo(entry_id, todo_id)

    # Only an explicit capture start makes a duration a real time interval.
    # Old clients that send upload time implicitly must never match by accident.
    # Nor a clip that is also an idea, a commentary or a to-do: merging it into
    # a neighbouring entry would move the words its other half is made from.
    if not idea_id and not fic_id and not todo_id:
        _finish_recording_overlap(attachment['id'], captured_at, duration)
        attachment = _attachment_dict(_load_attachment(attachment['id']))

    _notify_subscribers(entry_id)
    if transcribe:
        _queue_attachment_transcription(_load_attachment(attachment['id']), into_entry=True)
    if created_entry:
        _queue_todays_newspaper()
    return jsonify({'id': entry_id, 'attachment': attachment, 'ideaId': idea_id,
                    'ficId': fic_id, 'todoId': todo_id}), 201


@bp.patch('/attachments/<attachment_id>')
def update_attachment(attachment_id):
    body = request.json or {}
    if 'name' not in body:
        return jsonify({'error': 'name required'}), 400
    name = (body.get('name') or '').strip()
    if not name:
        return jsonify({'error': 'name cannot be empty'}), 400
    db = get_db()
    cur = build_update(db, 'journal_attachments', {'name': name}, 'id=?', (attachment_id,))
    db.commit()
    if not cur.rowcount:
        return jsonify({'error': 'Not found'}), 404
    row = _load_attachment(attachment_id)
    _close_screenshot_session(db, row['entry_id'])
    db.commit()
    _notify_subscribers(row['entry_id'])
    return jsonify(_attachment_dict(row))


@bp.post('/attachments/<attachment_id>/rotate')
def rotate_attachment(attachment_id):
    """Permanently rotate one journal photo 90 degrees clockwise."""
    row = _load_attachment(attachment_id)
    if not row:
        return jsonify({'error': 'Not found'}), 404
    if row['kind'] != 'image':
        return jsonify({'error': 'Only image attachments can be rotated'}), 400
    path = storage.resolve_stored_path(row['path'])
    if path is None or not path.is_file():
        return jsonify({'error': 'Image file not found'}), 404

    try:
        photo_orientation.rotate('journal_attachments', attachment_id, path, 1)
    except Exception as e:
        return jsonify({'error': f'Could not rotate image: {e}'}), 422
    return jsonify(_attachment_dict(_load_attachment(attachment_id)))


@bp.post('/attachments/<attachment_id>/undo-rotation')
def undo_attachment_rotation(attachment_id):
    body, status = photo_orientation.undo('journal_attachments', attachment_id)
    return jsonify(body), status


@bp.delete('/attachments/<attachment_id>')
def delete_attachment(attachment_id):
    db = get_db()
    row = _load_attachment(attachment_id)
    if not row:
        return jsonify({'error': 'Not found'}), 404
    entry_id = row['entry_id']
    # Cancel first, so a download thread still running reads its absence from
    # the progress registry as cancellation and stops writing to a dead row.
    youtube_import.cancel_progress(attachment_id)
    db.execute('DELETE FROM journal_attachments WHERE id=?', (attachment_id,))
    db.commit()
    storage.delete_attachment_dir(attachment_id)
    if row['kind'] == 'youtube':
        archive.delete_archived_dir(attachment_id)
        # Deleting the attachment alone un-writes the watch it marked, unless
        # the entry still carries another attachment of the same video.
        vid = youtube.parse_video_id(row['source_url'] or row['name'] or '')
        if vid and not any(
            youtube.parse_video_id(r['source_url'] or r['name'] or '') == vid
            for r in db.execute(
                "SELECT source_url, name FROM journal_attachments"
                " WHERE entry_id=? AND kind='youtube'", (entry_id,)).fetchall()
        ):
            youtube_history.unmark_journaled(vid, entry_id)
    photo_events.enqueue(entry_id)
    _notify_subscribers(entry_id)
    return jsonify({'success': True})


@bp.get('/attachments/<attachment_id>/file')
def get_attachment_file(attachment_id):
    row = get_db().execute(
        'SELECT path, mime, name, kind FROM journal_attachments WHERE id=?',
        (attachment_id,),
    ).fetchone()
    if not row:
        return jsonify({'error': 'Not found'}), 404
    path = _resolve_attachment_path(row['path'])
    if path is None or not path.is_file():
        return jsonify({'error': 'Not found'}), 404
    # The iPhone app asks for a clip it can play: AVFoundation cannot open the
    # WebM a desktop recording is (backend/journal/playable.py).
    if request.args.get('playable') == '1' and playable.needs_copy(path, row['kind']):
        try:
            copy = playable.aac_copy(path)
        except playable.PlayableUnavailable as e:
            return jsonify({'error': str(e)}), 415
        return send_file(copy, mimetype='audio/mp4', conditional=True)
    # conditional=True so <audio> range requests work — seeking in a long voice
    # memo otherwise re-downloads the whole file on every scrub.
    return send_file(path, mimetype=row['mime'] or None, conditional=True)


@bp.get('/attachments/<attachment_id>/motion')
def get_attachment_motion(attachment_id):
    """A Live Photo's clip — the still is `/file`. Range-served, since the
    iPhone streams it into PHLivePhoto rather than downloading it first."""
    row = get_db().execute(
        'SELECT motion_path, motion_mime FROM journal_attachments WHERE id=?',
        (attachment_id,),
    ).fetchone()
    if not row or not row['motion_path']:
        return jsonify({'error': 'Not found'}), 404
    path = storage.resolve_stored_path(row['motion_path'])
    if path is None or not path.is_file():
        return jsonify({'error': 'Not found'}), 404
    return send_file(path, mimetype=row['motion_mime'] or 'video/quicktime', conditional=True)


@bp.post('/<entry_id>/attachments/link')
def attach_link(entry_id):
    """Attach a link to an entry: a YouTube video, or any other web page.

    A YouTube link is downloaded here (backend/journal/youtube_import.py). Any
    other link becomes a `kind='webpage'` row in `import_status='queued'` and is
    printed to a PDF later by the user's own browser, through the extension
    (backend/journal/web_archive.py) — nothing is spawned for it here.

    The row is created synchronously and the bytes arrive minutes later, so this
    returns 201 with an attachment already in `import_status='importing'` — the
    card can show itself downloading instead of the composer blocking on a
    thirty-minute fetch.

    Replay is a no-op, same contract as the upload route above: an optional
    client-supplied `attachmentId` is what lets a re-POST be recognised, and the
    early return happens before the download thread is spawned so a retry does
    not start a second one.
    """
    body = request.get_json(silent=True) or {}
    url = (body.get('url') or '').strip()
    if not url:
        return jsonify({'error': 'Missing url'}), 400
    try:
        attachment_id = _client_id(body.get('attachmentId'))
        captured_at = _optional_capture_time(body)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    if attachment_id:
        existing = _load_attachment(attachment_id)
        if existing is not None:
            db = get_db()
            _close_screenshot_session(db, existing['entry_id'])
            db.commit()
            return jsonify(_attachment_dict(existing)), 201
    else:
        attachment_id = str(ULID())

    db = get_db()
    entry = db.execute(
        'SELECT id FROM journal_entries WHERE id=?', (entry_id,)
    ).fetchone()
    if entry is None:
        # The create is still in flight, or it never landed. The client does not
        # race this: the link is queued in the same lane as the entry's own
        # create and started behind it, exactly as a staged photo is.
        return jsonify({'error': 'Entry not found'}), 404

    # Rejected here as well as in the worker: this is the one caller that can
    # answer the user directly, and a 400 beats a card that appears only to
    # fail. The worker still checks, because it is also reached by a retry.
    is_video = youtube.parse_video_id(url) is not None
    if not is_video:
        try:
            url = web_archive.valid_link(url)
        except ValueError as e:
            return jsonify({'error': str(e)}), 400

    position = db.execute(
        'SELECT COALESCE(MAX(position), -1) + 1 AS next FROM journal_attachments'
        ' WHERE entry_id=?',
        (entry_id,),
    ).fetchone()['next']

    # `transcript_status` stays 'idle', not 'running': whether this video has
    # been transcribed is a different question from whether it has finished
    # downloading, and `import_status` is the column that answers the second.
    # `_attachments_settled` reads both, and holds the entry's title until this
    # row leaves 'importing' — a video is the whole subject of an entry that
    # says "watched this", so titling before it has been read titles from
    # nothing. The long cap (`_METADATA_VIDEO_WAIT_SECONDS`) is what bounds the
    # wait for a fetch that never resolves.
    cur = db.execute(
        'INSERT OR IGNORE INTO journal_attachments'
        '(id, entry_id, kind, name, path, position, source_url,'
        " import_status, created_at)"
        " VALUES (?,?,?,?,'',?,?,?,?)",
        (attachment_id, entry_id,
         'youtube' if is_video else 'webpage', url, position, url,
         'importing' if is_video else 'queued',
         captured_at if captured_at is not None else int(time.time())),
    )
    db.commit()

    # OR IGNORE, and the rowcount matters: two replays of the same link can both
    # pass the existence check above before either has inserted. Losing that
    # race must be a no-op — spawning the thread anyway is a second yt-dlp
    # process writing into the same directory as the first.
    if cur.rowcount:
        _close_screenshot_session(db, entry_id)
        db.commit()
        _notify_subscribers(entry_id)
        if is_video:
            youtube_import.start_progress(attachment_id, 'queued')
            youtube_import.start_import_bg(attachment_id, entry_id, url)
    return jsonify(_attachment_dict(_load_attachment(attachment_id))), 201


@bp.post('/attachments/<attachment_id>/retry')
def retry_attachment_import(attachment_id):
    """Try a failed link again: re-download a video, or re-queue a page.

    For a page that needed a login, this is the second half of the fix — sign
    in to the site in the archiving browser, then press Retry.
    """
    row = _load_attachment(attachment_id)
    if not row:
        return jsonify({'error': 'Not found'}), 404
    if row['kind'] == 'webpage':
        if not web_archive.retry(attachment_id):
            return jsonify({'error': 'This page is not waiting on a retry'}), 409
    elif row['kind'] == 'youtube':
        if row['import_status'] != 'error':
            return jsonify({'error': 'This video is not waiting on a retry'}), 409
        db = get_db()
        db.execute(
            "UPDATE journal_attachments SET import_status='importing', import_error=NULL"
            ' WHERE id=?',
            (attachment_id,),
        )
        db.commit()
        youtube_import.start_progress(attachment_id, 'queued')
        youtube_import.start_import_bg(attachment_id, row['entry_id'], row['source_url'])
    else:
        return jsonify({'error': 'Only links can be retried'}), 400
    _notify_subscribers(row['entry_id'])
    return jsonify(_attachment_dict(_load_attachment(attachment_id)))


# --- Web page archiving, driven by the browser extension ----------------------
#
# The extension's archive tab (extension/archive.html) polls these, prints the
# page in the user's own logged-in browser and posts the PDF back. See
# backend/journal/web_archive.py for why the server never fetches it itself.

def _archive_body() -> dict:
    return request.get_json(silent=True) or {}


@bp.post('/web-archive/connect')
def web_archive_connect():
    try:
        return jsonify(web_archive.connect(_archive_body().get('clientId')))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400


@bp.post('/web-archive/poll')
def web_archive_poll():
    try:
        return jsonify(web_archive.poll(_archive_body().get('clientId')))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400


@bp.post('/web-archive/disconnect')
def web_archive_disconnect():
    web_archive.disconnect(_archive_body().get('clientId'))
    return jsonify({'success': True})


@bp.post('/web-archive/<attachment_id>/result')
def web_archive_result(attachment_id):
    """Multipart: a `meta` JSON field (clientId, outcome, title, finalUrl,
    message), plus `pdf` and an optional JPEG `poster` when the outcome is ok."""
    try:
        meta = json.loads(request.form.get('meta') or '{}')
    except ValueError:
        return jsonify({'error': 'meta is not JSON'}), 400
    if not isinstance(meta, dict):
        return jsonify({'error': 'meta is not an object'}), 400

    def _read(name: str, cap: int) -> bytes | None:
        f = request.files.get(name)
        if f is None:
            return None
        data = f.read(cap + 1)
        if len(data) > cap:
            raise ValueError(f'{name} is too large')
        return data

    try:
        entry_id = web_archive.submit(
            attachment_id, meta.get('clientId'),
            outcome=meta.get('outcome'),
            title=meta.get('title') if isinstance(meta.get('title'), str) else None,
            final_url=meta.get('finalUrl') if isinstance(meta.get('finalUrl'), str) else None,
            message=meta.get('message') if isinstance(meta.get('message'), str) else None,
            pdf=_read('pdf', web_archive.MAX_PDF_BYTES),
            poster=_read('poster', web_archive.MAX_POSTER_BYTES),
        )
    except web_archive.ArchiveConflict as e:
        return jsonify({'error': str(e)}), 409
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    _notify_subscribers(entry_id)
    return jsonify(_attachment_dict(_load_attachment(attachment_id)))


@bp.get('/attachments/<attachment_id>/import-status')
def attachment_import_status(attachment_id):
    """What the download is doing right now, for the card's progress line.

    `{'done': True}` when the registry has nothing: either it finished, or this
    process never started it (a restart), and the row's own `import_status` is
    the durable answer in both cases.
    """
    row = get_db().execute(
        'SELECT kind, import_status FROM journal_attachments WHERE id=?',
        (attachment_id,),
    ).fetchone()
    if row is not None and row['kind'] == 'webpage':
        # No registry: the row is the whole state. What the card can't read off
        # the row is whether any browser is coming for it.
        return jsonify({
            'done': row['import_status'] != 'queued',
            'phase': row['import_status'],
            'archiverOnline': web_archive.online(),
        })
    return jsonify(youtube_import.get_progress(attachment_id) or {'done': True})


@bp.get('/attachments/<attachment_id>/thumbnail')
def get_attachment_thumbnail(attachment_id):
    """The video's poster. On the SSD even when the video is on the archive
    drive, so this still answers with the drive unplugged."""
    row = get_db().execute(
        'SELECT thumb_path FROM journal_attachments WHERE id=?', (attachment_id,)
    ).fetchone()
    if not row or not row['thumb_path']:
        return jsonify({'error': 'Not found'}), 404
    path = storage.resolve_stored_path(row['thumb_path'])
    if path is None or not path.is_file():
        return jsonify({'error': 'Not found'}), 404
    return send_file(path, mimetype='image/jpeg', conditional=True)


@bp.post('/attachments/<attachment_id>/transcribe')
def transcribe_attachment(attachment_id):
    """Queue transcription (audio/video) or captioning (image) for one attachment.

    Returns 202 immediately; the result arrives on the row and is pushed to the
    client through the /events stream.
    """
    row = _load_attachment(attachment_id)
    if not row:
        return jsonify({'error': 'Not found'}), 404
    # `file` is the catch-all kind behind the composer's attach-a-file button.
    # There is no model that reads an arbitrary blob, and queueing one would
    # park the row in 'running' until it errored.
    # A webpage's `transcript` is the PDF's own text, written when it lands.
    if row['kind'] in ('file', 'webpage'):
        return jsonify({'error': 'This attachment type cannot be transcribed'}), 400
    if row['kind'] == 'youtube' and row['import_status'] != 'ready':
        return jsonify({'error': 'The video is still downloading'}), 409
    if row['transcript_status'] == 'running':
        return jsonify({'error': 'Already running'}), 409
    _queue_attachment_transcription(row)
    return jsonify(_attachment_dict(_load_attachment(attachment_id))), 202


def _queue_attachment_transcription(
    row, *, into_entry: bool = False, skip_completed: bool = False
) -> None:
    """Queue one attachment once; upload replays may safely call this again."""
    if row['transcript_status'] == 'running' or (
        skip_completed and row['transcript_status'] == 'done'
    ):
        return
    db = get_db()
    db.execute(
        "UPDATE journal_attachments SET transcript_status='running', transcript_error=NULL"
        ' WHERE id=?',
        (row['id'],),
    )
    db.commit()
    _notify_subscribers(row['entry_id'])
    _transcribe_attachment_bg(row['id'], row['entry_id'], row['kind'],
                              row['path'], row['name'], into_entry=into_entry)


@bp.post('/attachments/<attachment_id>/describe-audio')
def describe_audio_attachment(attachment_id):
    """Queue non-speech audio description for an audio/video attachment.

    Separate from /transcribe: this asks a different, audio-capable model what
    is happening in the recording beyond the words said — see
    backend/ai/audio_description.py. Returns 202 immediately; the result
    arrives on the row and is pushed to the client through the /events stream.
    """
    db = get_db()
    row = _load_attachment(attachment_id)
    if not row:
        return jsonify({'error': 'Not found'}), 404
    if row['kind'] not in ('audio', 'video'):
        return jsonify({'error': 'Only audio and video attachments can be described'}), 400
    if row['description_status'] == 'running':
        return jsonify({'error': 'Already running'}), 409

    db.execute(
        "UPDATE journal_attachments SET description_status='running', description_error=NULL"
        ' WHERE id=?',
        (attachment_id,),
    )
    db.commit()
    _notify_subscribers(row['entry_id'])
    _describe_attachment_bg(attachment_id, row['entry_id'], row['path'], row['name'])
    return jsonify(_attachment_dict(_load_attachment(attachment_id))), 202


def _do_attachment_audio_description(path: str, name: str) -> str:
    from backend.ai.audio_description import describe_audio

    p = storage.resolve_stored_path(path)
    if p is None or not p.is_file():
        raise RuntimeError('The recording is missing')
    return describe_audio(p, hint=name)


def _describe_attachment_bg(attachment_id: str, entry_id: str, path: str,
                            name: str, *, now: bool = False) -> None:
    def _run():
        try:
            text = _do_attachment_audio_description(path, name)
            status, error = 'done', None
        except (InferencePaused, Preempted):
            # Neither is a failure of this attachment, and neither is this
            # function's to record: the llm_jobs row is what remembers, and the
            # worker requeues it. Writing 'error' here — which is what the
            # catch-all below did — turned "the GPU is off for the evening" into
            # a permanent failure with a job marked `done` behind it, which is
            # how an evening of screenshots ended up with no captions and
            # nothing queued to make them. Leaving the row alone means it reads
            # `idle` after an upload and `running` after the retry button, and
            # `_reset_stale_attachment_transcripts` turns the second into the
            # first on the next restart — all three of which are true while the
            # job waits, and none of which is an error the user must clear.
            raise
        except Exception as e:
            text, status, error = None, 'error', str(e) or 'Failed'
            print(f'Attachment audio description failed for {attachment_id}: {e}')

        try:
            db = get_db()
            updates = {'description_status': status, 'description_error': error}
            if text is not None:
                updates['description'] = text
            build_update(db, 'journal_attachments', updates, 'id=?', (attachment_id,))
            db.commit()
            _notify_subscribers(entry_id)
        except Exception as e:
            print(f'Failed to record audio description result for {attachment_id}: {e}')
            return

        # The description is context the entry's own text can never hold, and
        # for a clip saved by the bottom bar's Record button it is the only
        # account of the entry there is — so the title is regenerated now that
        # it exists. Deliberately *not* waited on by `_attachments_settled`
        # (which would delay every dictated entry's title for a line that only
        # colours it): retitling after the fact is what buys that back.
        if text:
            _retitle_bg(entry_id)

    if now:
        _run()
    else:
        jobs.enqueue('journal.describe_audio', attachment_id,
                     {'entry_id': entry_id, 'path': path, 'name': name})


def _resolve_attachment_path(path: str):
    """The file behind an attachment row, or None.

    Two roots, because a downloaded video is the one attachment whose bytes are
    not under JOURNAL_ROOT — it lives on the archive drive
    (backend/journal/archive.py). Tried in turn rather than selected by `kind`,
    so every caller that has a path but no row stays a one-argument call.

    That is safe because neither resolver is a prefix test it can be talked out
    of: each one independently requires the path to still be a direct grandchild
    of *its own* root, so a `path` column that has since been tampered with
    resolves to None under both.
    """
    if not path:
        return None
    return storage.resolve_stored_path(path) or archive.resolve_archived_path(path)


def _do_attachment_audio(path: str) -> str:
    """Transcribe an audio, video *or downloaded YouTube* attachment.

    The work itself lives in `stt.transcribe_file`, shared with the food log's
    meal clips — this resolves the stored path first, which is journal-specific.
    A video container needs no special handling: every STT backend goes through
    ffmpeg, which reads the audio track out without caring about the frames.
    """
    # Imported here rather than at module scope: the STT module pulls in numpy
    # and (for the local backend) torch, and the journal blueprint is imported
    # by tests that have no business paying for that.
    from backend.routes import stt as stt_routes

    p = _resolve_attachment_path(path)
    if p is None or not p.is_file():
        raise RuntimeError('The recording is missing')
    return stt_routes.transcribe_file(p)


def _summarize_youtube_bg(
    attachment_id: str, entry_id: str, title: str = '', *, now: bool = False
) -> None:
    """Write the few sentences saying what a watched video was about.

    Lands on `description`, beside the transcript in `transcript` — the same
    split the audio attachments use, where the transcript is the record and the
    description is the summary of it.

    Never touches the entry's own text. The entry is the user's commentary; a
    summary folded into it would be an AI paragraph inside the one field the
    journal promises is verbatim.
    """
    def _run():
        from backend.ai.youtube import summarize_video

        try:
            row = get_db().execute(
                'SELECT transcript, name FROM journal_attachments WHERE id=?',
                (attachment_id,),
            ).fetchone()
            if row is None:
                return
            transcript = row['transcript'] or ''
            if not transcript.strip():
                # Nothing to summarize, and nothing more coming. Say so rather
                # than returning: `_attachments_settled` reads this column, and
                # a 'running' nobody will ever resolve parks the entry's title
                # for the whole video cap.
                _clear_summary_pending(attachment_id)
                return
            text = summarize_video(title or row['name'] or '', transcript)
            status, error = ('done', None) if text else ('idle', None)
        except (InferencePaused, Preempted):
            # Same contract as _transcribe_attachment_bg's: the llm_jobs row is
            # what remembers, and recording 'error' here would turn a paused
            # evening into a permanent failure behind a job marked done.
            raise
        except Exception as e:
            text, status, error = None, 'error', str(e) or 'Failed'
            print(f'Video summarization failed for {attachment_id}: {e}')

        try:
            db = get_db()
            updates = {'description_status': status, 'description_error': error}
            if text:
                updates['description'] = text
            build_update(db, 'journal_attachments', updates, 'id=?', (attachment_id,))
            db.commit()
            _notify_subscribers(entry_id)
        except Exception as e:
            print(f'Failed to record video summary for {attachment_id}: {e}')

    if now:
        _run()
    else:
        _queue_video_summary(attachment_id, entry_id, title)


def _clear_summary_pending(attachment_id: str) -> None:
    """Take a video's summary out of 'running' when none is coming after all."""
    try:
        db = get_db()
        db.execute(
            "UPDATE journal_attachments SET description_status='idle'"
            " WHERE id=? AND description_status='running'",
            (attachment_id,),
        )
        db.commit()
    except Exception as e:
        print(f'Failed to clear summary state for {attachment_id}: {e}')


def _queue_video_summary(attachment_id: str, entry_id: str, title: str) -> None:
    """Queue the summary, and record that it is queued.

    The column is what makes 'the summary is coming' distinguishable from 'there
    will never be one' — both were 'idle' before, and `_attachments_settled`
    cannot hold the title for a state it cannot see. Written before the enqueue,
    so the worker can never resolve it ahead of the row that says it is pending.
    """
    try:
        db = get_db()
        db.execute(
            "UPDATE journal_attachments SET description_status='running',"
            ' description_error=NULL WHERE id=?',
            (attachment_id,),
        )
        db.commit()
    except Exception as e:
        print(f'Failed to mark summary pending for {attachment_id}: {e}')
    jobs.enqueue('journal.summarize_youtube', attachment_id,
                 {'entry_id': entry_id, 'title': title})


def _retitle_bg(entry_id: str, *, now: bool = False) -> None:
    """Regenerate an entry's title and tags from everything now known about it.

    The one entry point for "something arrived late". Three things can: a clip's
    transcript, a clip's non-speech description, and a whole recording merged in
    from another entry. None of them is on screen when the entry is created, and
    two of them are minutes of model work behind it.

    It reads the body itself rather than taking it as an argument, because every
    caller is a background worker that has been holding a stale copy since
    before the transcript it just wrote.

    `now=True` runs it on this thread instead of queueing it — the backfill
    wants its progress count to mean "entries actually titled", which a job it
    merely enqueued would not.
    """
    _generate_metadata_bg(entry_id, _entry_raw_text(entry_id) or '', now=now)


def _do_attachment_caption(path: str, name: str) -> str:
    from backend.ai.images import caption_image

    p = storage.resolve_stored_path(path)
    if p is None or not p.is_file():
        raise RuntimeError('The image file is missing')
    return caption_image(p, hint=name)


def _do_screenshot_caption(path: str) -> str:
    from backend.ai.images import caption_screenshot

    p = storage.resolve_stored_path(path)
    if p is None or not p.is_file():
        raise RuntimeError('The image file is missing')
    return caption_screenshot(p)


def _is_screenshot(attachment_id: str) -> bool:
    row = get_db().execute(
        'SELECT is_screenshot FROM journal_attachments WHERE id=?', (attachment_id,)
    ).fetchone()
    return bool(row and row['is_screenshot'])


def _deliver_idea_transcript(entry_id: str, text: str) -> None:
    """Hand the transcript to the idea this entry was dictated for, if any.

    The link is re-read here rather than captured when the transcription was
    queued: minutes can pass, and an idea deleted in between should take no
    further writes. `apply_recording_transcript` is guarded on the same thing
    from its side.
    """
    row = get_db().execute(
        'SELECT idea_id FROM journal_entries WHERE id=?', (entry_id,)
    ).fetchone()
    if not row or not row['idea_id']:
        return
    from backend.routes.ideas import apply_recording_transcript

    # The entry's raw spans name each clip; the idea keeps them.
    raw = authorship.current(get_db(), 'journal_entries', entry_id, 'raw_content')
    apply_recording_transcript(row['idea_id'], text,
                               spans=raw[1] if raw and raw[0] == text else None)


def _deliver_todo_transcript(entry_id: str) -> None:
    """Queue the to-do this entry was dictated for, if it was one. The job
    reads the entry's words itself, so a later clip is in them too."""
    row = get_db().execute('SELECT todo_id FROM journal_entries WHERE id=?',
                           (entry_id,)).fetchone()
    if row and row['todo_id']:
        jobs.enqueue('todo.from_entry', entry_id)


def _append_entry_text(db, entry_id: str, text: str, *, author: str = authorship.USER,
                       source: str | None = None) -> None:
    """Add a clip's transcript to the end of an entry's body.

    Both columns move together: `raw_content` is what the polish pass reads and
    `content` is what the feed shows until that pass replaces it, so an entry
    whose polish has not run yet still reads correctly.

    A blank line between clips, not a space — the gap is the pause the user
    took, and it is the only thing distinguishing "one thought, said twice"
    from a run-on sentence.
    """
    row = db.execute(
        'SELECT content, raw_content FROM journal_entries WHERE id=?', (entry_id,)
    ).fetchone()
    if row is None:
        return
    existing = (row['raw_content'] or row['content'] or '').strip()
    merged = f'{existing}\n\n{text}' if existing else text
    # Diffed against whichever column `existing` came from, so a clip landing
    # on a typed entry with no raw text yet keeps the typing as typing.
    basis = 'raw_content' if (row['raw_content'] or '').strip() else 'content'
    was = authorship.current(db, 'journal_entries', entry_id, basis)
    if was is not None:
        authorship.store(db, 'journal_entries', entry_id, 'raw_content', merged,
                         authorship.merge_edit(was[0], was[1], merged, author=author, source=source))
    db.execute(
        'UPDATE journal_entries SET content=?, raw_content=?, updated_at=? WHERE id=?',
        (merged, merged, int(time.time()), entry_id),
    )
    # The body is the raw text again until the next polish (authorship.MIRRORS).
    authorship.clear(db, 'journal_entries', entry_id, 'content')
    _close_screenshot_session(db, entry_id)
    _reclassify_context_event(db, entry_id)


def _entry_raw_text(entry_id: str) -> str | None:
    row = get_db().execute(
        'SELECT content, raw_content FROM journal_entries WHERE id=?', (entry_id,)
    ).fetchone()
    if row is None:
        return None
    return row['raw_content'] or row['content'] or None


def _transcribe_attachment_bg(
    attachment_id: str, entry_id: str, kind: str, path: str, name: str,
    *, into_entry: bool = False, now: bool = False,
) -> None:
    def _run():
        nonlocal entry_id
        try:
            # Video takes the speech path, not the vision one: what is worth
            # keeping from a clip filmed to talk into is what was said.
            if kind in ('audio', 'video', 'youtube'):
                text = _do_attachment_audio(path)
            elif _is_screenshot(attachment_id):
                text = _do_screenshot_caption(path)
            else:
                text = _do_attachment_caption(path, name)
            status, error = 'done', None
        except (InferencePaused, Preempted):
            # Neither is a failure of this attachment, and neither is this
            # function's to record: the llm_jobs row is what remembers, and the
            # worker requeues it. Writing 'error' here — which is what the
            # catch-all below did — turned "the GPU is off for the evening" into
            # a permanent failure with a job marked `done` behind it, which is
            # how an evening of screenshots ended up with no captions and
            # nothing queued to make them. Leaving the row alone means it reads
            # `idle` after an upload and `running` after the retry button, and
            # `_reset_stale_attachment_transcripts` turns the second into the
            # first on the next restart — all three of which are true while the
            # job waits, and none of which is an error the user must clear.
            raise
        except Exception as e:
            text, status, error = None, 'error', str(e) or 'Failed'
            print(f'Attachment transcription failed for {attachment_id}: {e}')

        try:
            db = get_db()
            # Whether this attachment has ever produced a transcript before.
            # Read *before* the update, because it is what decides between
            # appending to the entry and merely refreshing the clip's own text:
            # re-running Transcribe on a clip must not paste it into the entry
            # a second time.
            prior = db.execute(
                'SELECT transcript, entry_id FROM journal_attachments WHERE id=?',
                (attachment_id,),
            ).fetchone()
            if prior is None:
                return
            # A late caption belongs to the entry the screenshot lives in now,
            # including a merge performed while the model was running.
            entry_id = prior['entry_id']
            first_time = not (prior and prior['transcript'])

            updates = {'transcript_status': status, 'transcript_error': error}
            if text is not None:
                updates['transcript'] = text
            build_update(db, 'journal_attachments', updates, 'id=?', (attachment_id,))

            merge = text is not None and into_entry and first_time
            if merge:
                # Appended, not assigned. A composer stages several clips
                # against one entry and they are uploaded in record order, so
                # the entry reads as one passage with a blank line where each
                # pause was — the transcript of a second thought used to
                # overwrite the first.
                _append_entry_text(db, entry_id, text, author=authorship.SPEECH,
                                   source=attachment_id)
            db.commit()
            _notify_subscribers(entry_id)

            if merge:
                # The whole entry so far, not this clip alone: polish and
                # titling both read the body, and handing them one clip out of
                # three titles the entry after its first sentence.
                body = _entry_raw_text(entry_id) or text
                # Re-run per clip rather than waiting for the last one. It is
                # not possible to know here that a later clip is coming — its
                # upload may not have reached the server yet, so "no attachment
                # is still running" can be true in the gap between two of them,
                # and a pass skipped on that basis would never happen at all.
                # Running again is safe because these three jobs share one FIFO
                # worker: the version enqueued from the last clip is the last
                # one to write, and it is the one that saw the whole text.
                #
                # The idea first: it is the tab the recording was made in, so
                # it is the one being watched.
                _deliver_idea_transcript(entry_id, body)
                _deliver_todo_transcript(entry_id)
                _polish_bg(entry_id, body)
                _generate_metadata_bg(entry_id, body)

            # A recording transcribed *without* being merged — the attachment's
            # own Transcribe button, or a clip merged in from another entry —
            # has words the body has never seen, and `_metadata_context` now
            # reaches them. The merge branch above has already retitled, so this
            # is only for the case it skipped.
            if not merge and text and kind in ('audio', 'video'):
                _retitle_bg(entry_id)
            elif text and kind == 'image' and db.execute(
                "SELECT 1 FROM journal_attachments WHERE entry_id=?"
                " AND kind='audio' AND duration_seconds > 0 LIMIT 1", (entry_id,),
            ).fetchone():
                _retitle_bg(entry_id)

            if kind == 'image':
                photo_events.enqueue(entry_id)

            # A watched video's words are not the entry's words (so `merge` is
            # false for one), but they are the only thing the summary can be
            # written from — and this is the point at which they exist. Queued
            # here rather than beside the transcription job because the two
            # share one FIFO worker: enqueued together, the summarizer would run
            # first and read an empty transcript.
            if kind == 'youtube' and text:
                _queue_video_summary(attachment_id, entry_id, name)
        except Exception as e:
            print(f'Failed to record transcription result for {attachment_id}: {e}')

    if now:
        _run()
    else:
        jobs.enqueue('journal.transcribe_attachment', attachment_id,
                     {'entry_id': entry_id, 'kind': kind, 'path': path,
                      'name': name, 'into_entry': into_entry})


# --- Voice drafts -------------------------------------------------------------
#
# A clip recorded via the STT listener's Journal hotkey. Unlike /recordings
# above (an intentionally text-free entry), a voice draft is meant to become
# entry text — but instead of transcribing it on the spot with whichever
# single STT model happens to be loaded, several local backends transcribe it
# in the background and the main LLM reconciles their outputs into one entry.
# See backend/journal/voice_drafts.py for the pipeline; these routes are thin
# wrappers over it.

@bp.post('/voice-drafts')
def create_voice_draft():
    try:
        draft_id = _client_id(request.form.get('id'))
    except ValueError as e:
        return jsonify({'error': str(e)}), 400
    if not draft_id:
        return jsonify({'error': 'id required'}), 400

    file = request.files.get('audio')
    if file is None:
        return jsonify({'error': 'audio is required'}), 400

    draft, failure = voice_drafts.create_draft(draft_id, file)
    if failure is not None:
        message, status = failure
        return jsonify({'error': message}), status
    return jsonify(draft), 201


@bp.get('/voice-drafts')
def list_voice_drafts():
    return jsonify(voice_drafts.list_drafts())


@bp.get('/voice-drafts/<id>/file')
def get_voice_draft_file(id):
    row = get_db().execute(
        'SELECT path, mime FROM journal_voice_drafts WHERE id=?', (id,)
    ).fetchone()
    if not row:
        return jsonify({'error': 'Not found'}), 404
    path = voice_drafts.resolve_stored_path(row['path'])
    if path is None or not path.is_file():
        return jsonify({'error': 'Not found'}), 404
    return send_file(path, mimetype=row['mime'] or None, conditional=True)


@bp.delete('/voice-drafts/<id>')
def delete_voice_draft(id):
    if not voice_drafts.delete_draft(id):
        return jsonify({'error': 'Not found, or already promoted to an entry'}), 404
    return jsonify({'success': True})


@bp.post('/voice-drafts/<id>/retry')
def retry_voice_draft(id):
    if not voice_drafts.retry_draft(id):
        return jsonify({'error': 'Not found, or not in an error state'}), 404
    return jsonify({'success': True})


# How long the title waits for a photo to be captioned before giving up and
# titling the text alone. Generous on purpose: one full-res photo through a
# CPU-resident projector was measured at 55-113 s, and several attachments queue
# behind each other on one background worker. The cap exists for the case that
# never resolves — an upload that failed after the entry was created, or a tab
# closed between the two requests — not as a latency budget.
_METADATA_WAIT_SECONDS = 300.0

# The same cap for an entry with a video on it. Much larger because the work is
# of a different order: yt-dlp fetching a talk, then a transcription pass over
# it, then the summary — none of which the composer waits for. The title is what
# waits instead, and an entry whose video never resolves is titled from its own
# text at the end of this rather than never.
_METADATA_VIDEO_WAIT_SECONDS = 1800.0
_METADATA_POLL_SECONDS = 2.0


# Live metadata waiters: the thread, and the event that tells it to give up.
# A dict rather than a set of pairs so a waiter can remove itself by the one
# handle it has — a set of tuples invites a `discard(thread)` that silently
# matches nothing and leaks the entry. Only ever touched under the lock;
# `cancel_metadata_waits`/`wait_metadata_idle` are the drain contract every
# other background worker in this app already exposes.
_metadata_waiters: dict[threading.Thread, threading.Event] = {}
_metadata_waiters_lock = threading.Lock()


def cancel_metadata_waits() -> None:
    """Tell every waiting metadata thread to give up.

    Production never calls this — a wait is at most `_METADATA_WAIT_SECONDS` and
    the process outlives it. The test suite does, before it closes the database
    these threads read.
    """
    with _metadata_waiters_lock:
        stops = list(_metadata_waiters.values())
    for stop in stops:
        stop.set()


def wait_metadata_idle(timeout: float = 10.0) -> bool:
    """Block until the waiting threads are gone. True if they went.

    Pair it with `cancel_metadata_waits()`; on its own it would sit through the
    full cap.
    """
    deadline = time.monotonic() + timeout
    with _metadata_waiters_lock:
        threads = list(_metadata_waiters)
    for thread in threads:
        thread.join(max(0.0, deadline - time.monotonic()))
    return not any(thread.is_alive() for thread in threads)


# How much of an attachment's own words may reach the title call. The same
# number and the same head-first truncation as `_CHAPTER_TEXT_MAX_CHARS` in
# backend/ai/journal.py, for the same reason: context that outweighs the entry
# stops being context.
_MEDIA_TEXT_MAX_CHARS = 2000


def _clip(text: str) -> str:
    text = text.strip()
    if len(text) > _MEDIA_TEXT_MAX_CHARS:
        return text[:_MEDIA_TEXT_MAX_CHARS] + '…'
    return text


def _metadata_context(entry_id: str) -> str | None:
    """What is attached to the entry, for the title/tags call.

    Photos and watched videos. A video is the same relationship to an entry that
    a fic chapter is to reader commentary (`generate_fic_commentary_metadata`):
    "watched this" plus a link is the entry that most needs a title and the one
    with the least to build it from, and the import pipeline has already produced
    both a transcript and a summary of exactly what it was about.

    **Recordings are here too, and the rule for them has two halves.** Their
    non-speech description (`backend/ai/audio_description.py` — the rain, the
    café, the dog) always comes: it is the one account of a clip that the
    entry's own text can never contain, and for an entry made by the bottom
    bar's Record button it is the only account of anything at all. Their
    *transcript* comes only when the entry's body does not already contain it —
    the dictation path appends it verbatim through `_append_entry_text`, and
    feeding it back would title the entry from a duplicate of itself. That is
    the old blanket exclusion of audio, narrowed to the case it was actually
    about: a clip merged in from another entry, or transcribed without being
    merged, has words the body has never seen.

    The summary is preferred over the transcript: it is what a model call was
    already spent condensing, and it is short enough to read as one line. The
    transcript is the fallback for a video whose summary failed, or that the GPU
    was paused through. Each line labels itself; the system prompt is told what
    the labels mean, rather than the block carrying one heading for all of them.
    """
    db = get_db()
    rows = db.execute(
        'SELECT kind, name, transcript, transcript_status,'
        ' description, description_status, is_screenshot'
        ' FROM journal_attachments'
        " WHERE entry_id=? AND kind IN ('image','youtube','webpage','audio','video')"
        ' ORDER BY position',
        (entry_id,),
    ).fetchall()
    body = _entry_raw_text(entry_id) or ''
    lines: list[str] = []
    for r in rows:
        transcribed = r['transcript_status'] == 'done' and r['transcript']
        described = r['description_status'] == 'done' and r['description']
        if r['kind'] == 'image':
            if transcribed:
                label = 'Screenshot' if r['is_screenshot'] else 'Photo'
                lines.append(f"{label} — {r['name']}: {r['transcript']}")
            continue
        if r['kind'] == 'webpage':
            if transcribed:
                lines.append(
                    f"""Web page "{r['name']}", what it says — {_clip(r['transcript'])}"""
                )
            continue
        if r['kind'] == 'youtube':
            if described:
                lines.append(f"""Video "{r['name']}" — {r['description']}""")
            elif transcribed:
                lines.append(
                    f"""Video "{r['name']}", what was said — {_clip(r['transcript'])}"""
                )
            continue
        label = 'Recording' if r['kind'] == 'audio' else 'Video'
        if described:
            lines.append(f"""{label} "{r['name']}" — {r['description']}""")
        # Containment, not a flag: `into_entry` is known when the transcription
        # is queued and forgotten by the time anything asks this. The append is
        # verbatim, so "is it already in the body" is exactly answerable.
        if transcribed and r['transcript'].strip() not in body:
            lines.append(
                f"""{label} "{r['name']}", what was said — {_clip(r['transcript'])}"""
            )
    return '\n'.join(lines) or None


def _fic_commentary_metadata_input(entry_id: str) -> dict | None:
    """The fic/chapter this entry is commentary on, for the title/tags call.

    Distinct from `_enrich_with_fic_refs` (the API response shape): this pulls
    the fic's description and the chapter's own text, which
    `generate_fic_commentary_metadata` needs to make sense of commentary as
    short as "loved this twist!!" — the reply is the entry's subject, the
    fic/chapter are what it's a reply to. An entry can in principle carry more
    than one ref; the first is what the title speaks to.
    """
    row = get_db().execute(
        'SELECT f.title AS fic_title, f.description AS fic_description,'
        ' fc.title AS chapter_title, fc.content_text AS chapter_text'
        ' FROM journal_entry_fic_refs jefr'
        ' JOIN fics f ON f.id = jefr.fic_id'
        ' LEFT JOIN fic_chapters fc ON fc.id = jefr.chapter_id'
        ' WHERE jefr.journal_entry_id=?'
        ' ORDER BY jefr.created_at LIMIT 1',
        (entry_id,),
    ).fetchone()
    return dict(row) if row else None


def _attachments_settled(entry_id: str, expected: int) -> bool:
    """True once every attachment the client said it would upload has arrived
    and none of it is still being read.

    Both halves are needed. Counting rows alone races the upload requests, which
    the composer sends one at a time after the create; checking statuses alone
    would look settled at the instant the entry exists, before any of them is
    there.

    A video is unsettled for longer than a photo, and through two more columns:
    it is still downloading while `import_status='importing'`, and its summary is
    still queued while `description_status='running'`. Both are checked for
    `kind='youtube'` only — an audio attachment's ambient description auto-fires
    on upload and never reaches `_metadata_context`, so waiting on it would buy
    the title nothing.
    """
    rows = get_db().execute(
        'SELECT kind, import_status, transcript_status, description_status'
        ' FROM journal_attachments WHERE entry_id=?',
        (entry_id,),
    ).fetchall()
    if len(rows) < expected:
        return False
    for r in rows:
        if r['transcript_status'] == 'running':
            return False
        if r['kind'] == 'youtube' and (
            r['import_status'] == 'importing'
            or r['description_status'] == 'running'
        ):
            return False
        # A shared page is the subject of the entry the way a video is, and
        # waits under the same long cap: the browser printing it may not be
        # open yet, and an entry titled from nothing is the failure to avoid.
        if r['kind'] == 'webpage' and r['import_status'] == 'queued':
            return False
    return True


def _descriptions_settled(entry_id: str) -> bool:
    """No clip on the entry is still being listened to.

    The title does not wait for this (see `_attachments_settled`); auto-filing
    does, because for a clip recorded without transcription the description is
    the only account the classifier gets of what was said over the plate.
    """
    return get_db().execute(
        "SELECT 1 FROM journal_attachments WHERE entry_id=? AND description_status='running'"
        ' LIMIT 1', (entry_id,),
    ).fetchone() is None


def autofile_entry(entry_id: str) -> None:
    """The `journal.autofile` job: read a settled phone capture and move it to
    the food log or the spending ledger when that is what it is; otherwise
    title it as the journal entry it stays.

    A paused or preempted classification propagates, leaving the job pending
    and the entry untitled until it can run. Anything else lands in the journal.
    """
    from backend.ai.autofile import classify_capture

    db = get_db()
    targets = refile.moveable_to(db, entry_id)
    if targets:
        has_video = db.execute(
            "SELECT 1 FROM journal_attachments WHERE entry_id=? AND kind='video' LIMIT 1",
            (entry_id,),
        ).fetchone() is not None
        readings = (_metadata_context(entry_id) or '').splitlines()
        kind = classify_capture(_entry_raw_text(entry_id) or '', readings, has_video=has_video)
        if kind in targets and refile.refile_entry(db, entry_id, kind):
            return
    row = db.execute('SELECT content, title, tags FROM journal_entries WHERE id=?',
                     (entry_id,)).fetchone()
    if row and (not row['title'] or not row['tags']):
        jobs.enqueue('journal.metadata', entry_id, {'content': row['content']})


def _entry_has_video(entry_id: str) -> bool:
    """Whether the entry has a watched video on it, and so gets the long cap.

    Asked per poll rather than once when the waiter starts: the link row is
    inserted by `attach_link`, a separate request that lands *after* the create
    the waiter was spawned from, so at start it is usually not there yet.
    """
    return get_db().execute(
        "SELECT 1 FROM journal_attachments WHERE entry_id=?"
        " AND kind IN ('youtube','webpage') LIMIT 1",
        (entry_id,),
    ).fetchone() is not None


def _generate_metadata_bg(
    journal_id: str, content: str, *, expect_attachments: int = 0,
    now: bool = False, auto_file: bool = False,
) -> None:
    def _run():
        try:
            fic_ref = _fic_commentary_metadata_input(journal_id)
            if fic_ref:
                meta = generate_fic_commentary_metadata(
                    content,
                    fic_title=fic_ref['fic_title'],
                    fic_description=fic_ref['fic_description'],
                    chapter_title=fic_ref['chapter_title'],
                    chapter_text=fic_ref['chapter_text'],
                )
            else:
                meta = generate_journal_metadata(content, _metadata_context(journal_id))
            if not meta:
                return
            updates: dict = {}
            if meta.get('title'):
                updates['title'] = meta['title']
            if meta.get('tags'):
                updates['tags'] = tags_json(meta['tags'])
            if not updates:
                return
            db = get_db()
            build_update(db, 'journal_entries', updates, 'id=?', (journal_id,))
            if 'title' in updates:
                authorship.mark_ai(db, 'journal_entries', journal_id, 'title', updates['title'])
            db.commit()
            _notify_subscribers(journal_id)
        except Exception as e:
            print(f'Background metadata generation failed for {journal_id}: {e}')

    if now:
        _run()
        return
    # A capture that may be a meal or a purchase is sorted before it is titled:
    # titling one that then leaves the journal is a model call for nothing.
    settled_kind = 'journal.autofile' if auto_file else 'journal.metadata'
    if expect_attachments <= 0:
        jobs.enqueue(settled_kind, journal_id, {'content': content})
        return

    stop = threading.Event()

    def _wait_then_run():
        try:
            started = time.monotonic()
            deadline = started + _METADATA_WAIT_SECONDS
            settled = False
            while time.monotonic() < deadline:
                try:
                    if _attachments_settled(journal_id, expect_attachments) and (
                        not auto_file or _descriptions_settled(journal_id)
                    ):
                        settled = True
                        break
                    if _entry_has_video(journal_id):
                        deadline = started + _METADATA_VIDEO_WAIT_SECONDS
                except Exception as e:
                    print(f'Metadata wait failed for {journal_id}: {e}')
                    break
                # `stop.wait`, not `time.sleep`: it doubles as the cancellation
                # point, so a cancelled waiter goes away now rather than in up
                # to a poll interval — which is the difference between the test
                # suite draining cleanly and closing the database underneath it.
                if stop.wait(_METADATA_POLL_SECONDS):
                    return
            if stop.is_set():
                return
            # Out of time is not settled: sorting a capture whose photo never
            # arrived would move half of it, so it stays in the journal.
            jobs.enqueue(settled_kind if settled else 'journal.metadata',
                         journal_id, {'content': content})
        finally:
            with _metadata_waiters_lock:
                _metadata_waiters.pop(waiter, None)

    # A plain daemon thread, deliberately NOT a queued job. That queue has a
    # single worker shared with the captioning jobs this is waiting for, so a job
    # that blocked on them would head-of-line block the work that unblocks it —
    # a guaranteed deadlock until the cap expired. Nothing here touches a model;
    # it sleeps and reads one indexed row set.
    #
    # It is registered because it is *not* on one of the app's executors, and
    # therefore not covered by any of their `wait_idle`s. It reads the
    # module-global SQLite connection, so a test that closes that connection
    # while this thread is mid-query segfaults the interpreter rather than
    # raising — see backend/tests/conftest.py, which drains every other
    # background worker for exactly this reason. Registering it is what lets it
    # be drained too.
    waiter = threading.Thread(
        target=_wait_then_run, daemon=True, name=f'journal-meta-{journal_id[:8]}'
    )
    with _metadata_waiters_lock:
        _metadata_waiters[waiter] = stop
    waiter.start()
