import itertools
import json
import os
import random
import re
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from ulid import ULID

_DB_PATH = os.environ.get('DATABASE_URL', './data/lunaschal.db')
_conn: sqlite3.Connection | None = None


class _SerializedCursor(sqlite3.Cursor):
    """A cursor whose whole result is read before anyone else may touch the
    connection; fetches then serve that copy. See SerializedConnection."""

    def __init__(self, connection):
        super().__init__(connection)
        self._lock = connection.lock
        self._rows = iter(())

    def _run(self, statement, *args):
        with self._lock:
            statement(*args)
            self._rows = iter(super().fetchall() if self.description else ())
        return self

    def execute(self, sql, parameters=(), /):
        return self._run(super().execute, sql, parameters)

    def executemany(self, sql, parameters, /):
        return self._run(super().executemany, sql, parameters)

    def executescript(self, script, /):
        return self._run(super().executescript, script)

    def fetchone(self):
        return next(self._rows, None)

    def fetchmany(self, size=None):
        return list(itertools.islice(self._rows, self.arraysize if size is None else size))

    def fetchall(self):
        return list(self._rows)

    def __iter__(self):
        return self

    def __next__(self):
        return next(self._rows)


class SerializedConnection(sqlite3.Connection):
    """The one connection every thread shares, made safe to share.

    `check_same_thread=False` only promises that SQLite will not crash. A read
    is many steps (execute, then fetch row by row) and any of them could
    interleave with another thread's, and identical SQL shares one cached
    statement, so a second reader resetting it left the first with no rows, a
    row repeated, or columns NULL that the schema says cannot be: a NOT NULL
    date reached the client as null and crashed Settings, and the same race is
    the source of `bad parameter or other API misuse` and `another row
    available` in the logs. So each statement and the reading of its result
    happen as one step under this lock.

    This does not isolate transactions: threads still share one, and a commit
    still commits whatever any thread had pending. That is unchanged.
    """

    def __init__(self, *args, **kwargs):
        self.lock = threading.RLock()
        super().__init__(*args, **kwargs)

    def cursor(self, factory=_SerializedCursor):
        return super().cursor(factory)

    def execute(self, sql, parameters=(), /):
        return self.cursor().execute(sql, parameters)

    def executemany(self, sql, parameters, /):
        return self.cursor().executemany(sql, parameters)

    def executescript(self, script, /):
        return self.cursor().executescript(script)

    def commit(self):
        with self.lock:
            super().commit()

    def rollback(self):
        with self.lock:
            super().rollback()

    def __exit__(self, *exc_info):
        with self.lock:
            return super().__exit__(*exc_info)

TIMESTAMP_COLS = frozenset({
    'earned_at', 'redeemed_at',
    'created_at', 'updated_at', 'next_review', 'completed_at',
    'posted_at', 'last_checked_at', 'last_opened_at', 'edited_at', 'started_at', 'ended_at', 'due',
    'source_favorited_at', 'source_followed_at',
    'generated_at', 'last_researched_at', 'assessed_at', 'answered_at',
    'researched_at', 'last_practiced_at', 'last_recall_at',
    'received_at', 'classified_at', 'last_synced_at', 'token_expires_at',
    'finished_at', 'hour_ts', 'sunrise_ts', 'sunset_ts',
    # Job applications. 'fetched_at' also exists on email_images, which never
    # goes through row_to_dict today — and ISO is the right shape there too if
    # it ever does, so this is a widening rather than a special case.
    'applied_at', 'closed_at', 'purge_after', 'purged_at', 'fetched_at',
    'scanned_at', 'queued_at', 'last_run_at', 'triage_at', 'occurred_at',
    'added_at', 'archived_at', 'archive_restored_at', 'ready_at',
    'captured_at', 'last_seen_at', 'digested_at',
    'briefed_at', 'auth_error_at', 'connected_at', 'refresh_expires_at',
})

CAMEL_CACHE: dict[str, str] = {}


def _to_camel(s: str) -> str:
    if s not in CAMEL_CACHE:
        parts = s.split('_')
        CAMEL_CACHE[s] = parts[0] + ''.join(p.capitalize() for p in parts[1:])
    return CAMEL_CACHE[s]


def mapping_to_dict(m: dict) -> dict:
    """Same conversion as `row_to_dict`, for plain dicts that never came
    straight off a cursor (e.g. calendar occurrences built by the expander)."""
    d = {}
    for key, val in m.items():
        if key in TIMESTAMP_COLS and val is not None:
            val = datetime.fromtimestamp(val, tz=timezone.utc).isoformat()
        d[_to_camel(key)] = val
    return d


def row_to_dict(row: sqlite3.Row) -> dict:
    return mapping_to_dict({key: row[key] for key in row.keys()})


def build_update(
    db: sqlite3.Connection, table: str, updates: dict, where: str, params: tuple = ()
) -> sqlite3.Cursor:
    """Run `UPDATE {table} SET col=?, ... WHERE {where}` for a dict of column ->
    new value, appending `params` after the update values (typically the row id
    referenced by `where`, e.g. `build_update(db, 'recipes', updates, 'id=?', (id,))`).
    Returns the cursor (e.g. for `.rowcount`); the caller still calls `db.commit()`."""
    set_clause = ', '.join(f'{k}=?' for k in updates)
    return db.execute(
        f'UPDATE {table} SET {set_clause} WHERE {where}', [*updates.values(), *params]
    )


from backend.db.wiki_repo_migration import (
    ensure_snapshot_repo, ensure_wiki_life_kind, ensure_wiki_repo_scope,
)


def get_db() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        Path(_DB_PATH).parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(_DB_PATH, check_same_thread=False, factory=SerializedConnection)
        _conn.row_factory = sqlite3.Row
        _conn.execute('PRAGMA journal_mode=WAL')
        _conn.execute('PRAGMA foreign_keys=ON')
        # REPLACE's implicit deletes must emit device-sync tombstones too.
        _conn.execute('PRAGMA recursive_triggers=ON')
    return _conn


def _ensure_fanfic_request_interval(db):
    cols = {r[1] for r in db.execute('PRAGMA table_info(fanfic_site_limits)')}
    if 'request_interval' not in cols:
        db.execute('ALTER TABLE fanfic_site_limits ADD COLUMN request_interval INTEGER NOT NULL DEFAULT 600')
        db.commit()
    for name, definition in (
        ('retrieval_mode', "TEXT NOT NULL DEFAULT 'http'"),
        ('browser_client', 'TEXT'),
        ('browser_seen', 'REAL NOT NULL DEFAULT 0'),
    ):
        if name not in cols:
            db.execute(f'ALTER TABLE fanfic_site_limits ADD COLUMN {name} {definition}')
    db.commit()


def _ensure_workout_quick_entry(db):
    for table, columns in {
        'workout_sessions': {'capture_kind': 'TEXT', 'started_at': 'INTEGER', 'ended_at': 'INTEGER',
                             'intensity_source': 'TEXT'},
        'workout_exercises': {'logged_at': 'INTEGER', 'logged_order': 'INTEGER'},
    }.items():
        existing = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
        for name, sql_type in columns.items():
            if name not in existing:
                db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {sql_type}')
    db.commit()


def _ensure_chat_todo_source(db):
    cols = {r[1] for r in db.execute('PRAGMA table_info(chat_todos)')}
    upgrading = 'source_type' not in cols
    for name in ('source_type', 'source_id', 'reason'):
        if name not in cols:
            db.execute(f'ALTER TABLE chat_todos ADD COLUMN {name} TEXT')
    if 'source_prev_due' not in cols:
        db.execute('ALTER TABLE chat_todos ADD COLUMN source_prev_due INTEGER')
    if upgrading:
        _mark_legacy_bar_judged(db)
    # Here rather than in schema.sql, which runs before the columns exist on an
    # older database.
    db.execute('CREATE INDEX IF NOT EXISTS idx_chat_todos_source ON chat_todos(source_type, source_id)')
    db.commit()


def _mark_legacy_bar_judged(db):
    """Bar rows from before links existed must not be tallied as skips. Ticking
    a to-do or habit in Tasks never ticked its bar row then, so a habit done
    every day but restated in the bar would read as a week of skips on the
    first briefing — and, being unlinked, get a to-do's long hold instead of a
    habit's. Each such row's suggestion is recorded as already judged through
    its last day, with no streak."""
    from backend import day_plan
    now = int(time.time())
    rows = db.execute('SELECT title, MAX(day_key) AS last_day FROM chat_todos GROUP BY title').fetchall()
    latest: dict[str, tuple[str, str]] = {}
    for r in rows:
        key = day_plan.suggestion_key(None, None, r['title'])
        if key not in latest or r['last_day'] > latest[key][1]:
            latest[key] = (r['title'], r['last_day'])
    for key, (title, last_day) in latest.items():
        db.execute(
            'INSERT OR IGNORE INTO chat_todo_suggestions(item_key, title, last_judged_day, updated_at)'
            ' VALUES (?,?,?,?)',
            (key, title, last_day, now),
        )


def _ensure_health_lifestyle(db):
    from backend.apple_health.lifestyle import KG_PER_LB, reconcile
    cols = {r[1] for r in db.execute('PRAGMA table_info(body_weight_logs)')}
    for name in ('weight_unit', 'health_sample_id'):
        if name not in cols:
            db.execute(f'ALTER TABLE body_weight_logs ADD COLUMN {name} TEXT')
    # Row-level latch: a normalized value must never pass the cutoff twice.
    db.execute("UPDATE body_weight_logs SET weight=CASE WHEN weight>=140 THEN weight*? ELSE weight END,"
               " weight_unit='kg' WHERE weight_unit IS NULL", (KG_PER_LB,))
    # Health imports default to outside now. Nobody can pick 'unassigned' by
    # hand, so this only reaches imports nobody has placed yet.
    db.execute("UPDATE workout_sessions SET location_type='outside'"
               " WHERE capture_kind='health' AND location_type='unassigned' AND id IN"
               " (SELECT l.session_id FROM health_workout_links l JOIN health_workouts w ON w.id=l.health_id"
               "  WHERE json_extract(w.metadata, '$.HKIndoorWorkout') IS NOT 1)")
    reconcile(db)
    db.commit()


def init_db() -> None:
    db = get_db()
    # The phone's authorship re-send triggers sit on text_authorship but name
    # the tables they re-send (journal_entries, food_entries, spending_logs), so
    # a rebuild migration's DROP does not take them with it -- and its RENAME
    # then fails validating them against a table that is momentarily gone.
    # `_ensure_mobile_sync` puts them back after every migration has run.
    for row in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'"
                          " AND name GLOB 'mobile_sync_authorship_*'").fetchall():
        db.execute(f'DROP TRIGGER "{row[0]}"')
    schema = (Path(__file__).parent / 'schema.sql').read_text()
    db.executescript(schema)
    db.commit()
    _ensure_workout_quick_entry(db)
    _ensure_health_lifestyle(db)
    # Drop password_hash if it exists from an older schema
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'password_hash' in cols:
        db.execute('ALTER TABLE settings DROP COLUMN password_hash')
        db.commit()
    # Drop ollama_bg_model — CPU-inference background model concept removed
    if 'ollama_bg_model' in cols:
        db.execute('ALTER TABLE settings DROP COLUMN ollama_bg_model')
        db.commit()
    _init_fts(db)
    _init_recipes_fts(db)
    # Before _init_wiki_fts, not after: the rebuild reassigns wiki_articles'
    # rowids and DROP TABLE takes the FTS triggers with it, so the index has to
    # be recreated on the new table. _init_wiki_fts does exactly that.
    ensure_wiki_repo_scope(db)
    # Also before _init_wiki_fts, and for the same rowid reason.
    ensure_wiki_life_kind(db)
    _init_wiki_fts(db)
    _init_fanfic_fts(db)
    _init_emails_fts(db)
    _init_messages_fts(db)
    _drop_vector_tables(db)
    _ensure_fanfic_request_interval(db)
    _ensure_network_code(db)
    _ensure_newspaper_downloads(db)
    _ensure_newspaper_last_read_at(db)
    _ensure_writing_project_id(db)
    _ensure_writing_note_pinned(db)
    _ensure_writing_editor_columns(db)
    _ensure_writing_overhaul_columns(db)
    _ensure_writing_goal_columns(db)
    _ensure_conversation_day_key(db)
    _ensure_conversation_mode(db)
    _ensure_websearch_settings(db)
    _ensure_stt_shortcuts(db)
    _ensure_stt_model_settings(db)
    _ensure_journal_raw_content(db)
    _ensure_journal_context_prompts(db)
    _ensure_journal_idea_id(db)
    _ensure_journal_todo_id(db)
    _ensure_journal_auto_file(db)
    _ensure_journal_screenshot_event_threshold(db)
    _ensure_journal_attachment_youtube(db)
    _ensure_journal_attachment_capture(db)
    _ensure_journal_attachment_webpage(db)
    _ensure_journal_entry_digest(db)
    _migrate_flashcards_to_learning(db)
    _ensure_prevent_sleep(db)
    _ensure_briefing_settings(db)
    # After it: the old briefing_goals text becomes the overarching goal.
    _ensure_goal_horizons(db)
    _ensure_coach_columns(db)
    _ensure_gaming_lock_settings(db)
    _ensure_away_profile_settings(db)
    _ensure_gaming_session(db)
    _ensure_todo_estimates(db)
    _ensure_gaming_doable(db)
    _ensure_gaming_skip_steps(db)
    _ensure_push_device_columns(db)
    _ensure_research_settings(db)
    _ensure_timeout_settings(db)
    _ensure_message_finished_at(db)
    _ensure_chat_compactions(db)
    # Order matters in both directions: after the _ensure_* above so both
    # provider columns exist, and before the fold below so a blanked research
    # provider lets the fold rescue a key configured under the old tab — and so
    # the fold cannot copy a retired provider name forward.
    _clear_retired_search_provider(db)
    # After both column sets exist: it reads one and writes the other.
    _migrate_websearch_search_to_research(db)
    _ensure_idea_assessment_columns(db)
    ensure_snapshot_repo(db)
    _ensure_conversation_idea_id(db)
    _reset_stale_idea_research(db)
    _ensure_email_settings(db)
    _ensure_email_body_html(db)
    _ensure_provider_message_id(db)
    _ensure_provider_outlook_imap(db)
    # After it: the rebuild above copies only the columns it knows.
    _ensure_email_connection(db)
    _ensure_microsoft_oauth_settings(db)
    _ensure_job_settings(db)
    _ensure_job_triage_columns(db)
    _ensure_job_distance_columns(db)
    _ensure_job_archive_columns(db)
    _ensure_workday_board_facets(db)
    _ensure_backup_settings(db)
    _ensure_files_settings(db)
    _ensure_knowledge_settings(db)
    _ensure_learnings_inbox_settings(db)
    _ensure_llm_generation_settings(db)
    # Must run after the two above: it drops the graded reasoning_effort columns
    # they used to own, reading their values first.
    _ensure_llama_server_settings(db)
    # After it: llama_vision_model is a llama-server-era column, so there is no
    # point adding it to a settings table that migration is still reshaping.
    _ensure_llama_vision_model(db)
    _ensure_llama_audio_model(db)
    _ensure_llama_chat_vision(db)
    # After all four alias columns exist: it clears the ones naming presets that
    # llama/presets.ini no longer defines.
    _migrate_gemma_aliases_to_qwen36(db)
    # After it, and separately latched: it repairs the rows that one was meant
    # to fix and left behind, and points vision at the projector [qwen36] has
    # since grown.
    _repoint_vision_at_qwen36(db)
    _ensure_attachment_description_columns(db)
    _ensure_journal_attachment_location(db)
    _ensure_journal_attachment_exif(db)
    _ensure_journal_entry_location(db)
    _ensure_location_point_columns(db)
    _ensure_todo_completed_at(db)
    _ensure_todo_list_columns(db)
    _ensure_todo_priority(db)
    _merge_chores_into_todos(db)
    _ensure_task_event_columns(db)
    _ensure_calendar_recurrence(db)
    _ensure_calendar_categories(db)
    _ensure_calendar_map_day(db)
    _ensure_fic_review_columns(db)
    _ensure_fic_folder_position(db)
    _ensure_fic_folder_origin(db)
    _ensure_fic_update_pending(db)
    _ensure_fic_deep_scan_columns(db)
    _ensure_fic_library_dates(db)
    _ensure_fic_chapter_source_html(db)
    from backend.db.fic_sources_migration import ensure_fic_sources
    ensure_fic_sources(db)
    _ensure_fic_source_dates(db)
    _ensure_fic_source_missing(db)
    _ensure_fic_shelf(db)
    _ensure_collection_scan_retry(db)
    _ensure_fic_like_push(db)
    _ensure_site_cookie_user_agent(db)
    _repair_escaped_image_fallbacks(db)
    _restyle_fic_chapters(db)
    _ensure_paper_archive_requested(db)
    _ensure_paper_content_updated_at(db)
    _ensure_food_location(db)
    _ensure_food_recipe_match_status(db)
    _ensure_food_media_transcript(db)
    _ensure_food_descriptions(db)
    _migrate_spending_entries(db)
    _ensure_hf_token(db)
    _ensure_weather_settings(db)
    _ensure_weather_detail(db)
    _ensure_meeting_speaker_names(db)
    _ensure_meeting_echo_cancel(db)
    _ensure_meeting_source(db)
    _ensure_meeting_pause_columns(db)
    _ensure_meeting_whisper_columns(db)
    _migrate_workout_intensity_to_stars(db)
    _ensure_message_status(db)
    _ensure_message_raw_content(db)
    _ensure_chat_attachment_location(db)
    _ensure_chat_attachment_recording(db)
    _ensure_practice_recall_columns(db)
    _ensure_piano_attempt_metrics(db)
    _ensure_learning_attempts_speech_requested(db)
    _ensure_learning_review(db)
    _ensure_study_position(db)
    _ensure_study_paper(db)
    _ensure_study_archive_requested(db)
    _ensure_torrent_settings(db)
    _ensure_inference_pause_settings(db)
    _ensure_photo_orientation(db)
    # Before mobile sync, so a replica bootstrap already carries the spans.
    _ensure_authorship(db)
    _ensure_mobile_sync(db)
    _ensure_code_agent_settings(db)
    _ensure_agent_task_checks(db)
    _ensure_pr_journal_settings(db)
    _ensure_chat_todo_source(db)
    # No _reset_stale_torrents() belongs below: the torrent client runs in its
    # own container and outlives this process, so Lunaschal never holds an
    # in-flight torrent state that a restart could orphan. See the comment on
    # the `torrents` table in schema.sql.
    _reset_stale_fic_downloads(db)
    _reset_stale_knowledge_downloads(db)
    _reset_stale_study_imports(db)
    _reset_stale_canon_imports(db)
    _reset_stale_meetings(db)
    _reset_stale_attachment_transcripts(db)
    _reset_stale_journal_youtube_imports(db)
    _reset_stale_chat_attachment_descriptions(db)
    _reset_stale_message_runs(db)
    _reset_stale_voice_drafts(db)
    _reset_stale_llm_jobs(db)
    _requeue_jobs_lost_to_a_pause(db)
    _reset_stale_agent_tasks(db)


def _ensure_authorship(db: sqlite3.Connection) -> None:
    """Revision tables keep each revision's spans, and rows written before
    spans existed get their speech-to-text spans found once.

    The backfill is latched by a sentinel row rather than re-run on every
    start: it is idempotent, but it would otherwise re-scan every raw text that
    never had a recording, each time the server came up.
    """
    for table in ('writing_chapter_revisions', 'writing_context_doc_revisions'):
        cols = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
        if 'spans' not in cols:
            db.execute(f'ALTER TABLE {table} ADD COLUMN spans TEXT')
    latched = db.execute(
        "SELECT 1 FROM text_authorship WHERE target='_backfill' AND row_id='speech' AND field='v1'"
    ).fetchone()
    if not latched:
        from backend import authorship
        authorship.backfill(db)
        db.execute(
            "INSERT OR IGNORE INTO text_authorship(target, row_id, field, spans, text, updated_at)"
            " VALUES ('_backfill', 'speech', 'v1', '[]', '', ?)", (int(time.time()),))
    db.commit()


def _ensure_mobile_sync(db: sqlite3.Connection) -> None:
    from backend.mobile_sync.schema import ensure
    ensure(db)


def _ensure_inference_pause_settings(db: sqlite3.Connection) -> None:
    """Whether the GPU lane is switched off, and since when.

    On `settings` rather than in memory because a pause is measured in hours —
    a gaming evening outlives at least one Flask reload, and coming back from a
    restart with 22 GB quietly reloaded onto the card is exactly the failure the
    switch exists to prevent. See backend/ai/service.py.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'inference_paused' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN inference_paused INTEGER DEFAULT 0')
    if 'inference_paused_at' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN inference_paused_at INTEGER')
    db.commit()


def _reset_stale_llm_jobs(db: sqlite3.Connection) -> None:
    """A job that was mid-flight when the process died goes back in the queue.

    Safe because every handler is re-runnable: the work is an enrichment of a
    row that is already saved, so the worst case of running one twice is that
    it is written twice. Leaving it `running` would be the real bug — a status
    no worker will ever move again, on work nothing will ever do.
    """
    db.execute("UPDATE llm_jobs SET status='pending', started_at=NULL"
               " WHERE status='running'")
    db.commit()


def _requeue_jobs_lost_to_a_pause(db: sqlite3.Connection) -> None:
    """Put back the enrichment jobs that a paused GPU silently threw away.

    `InferencePaused` is an ordinary `Exception`, and the feature functions the
    job worker calls wrap their model call in `except Exception` so a failed
    enrichment cannot break the row it was enriching. So a pause was recorded as
    a permanent failure on the attachment, the handler returned normally, and
    the worker marked the job `done` — leaving nothing pending to run when the
    switch went back on. backend/ai/service.py's `deferred_reason` stops that
    happening again; this repairs the rows it already happened to.

    Matched on the wording rather than on a status alone, so an attachment that
    failed for a real reason keeps its error and its Transcribe button. Latched,
    because it is a repair of a finite historical set and not a sweep: the fixed
    worker cannot produce another one.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'paused_jobs_requeued' in cols:
        return
    db.execute('ALTER TABLE settings ADD COLUMN paused_jobs_requeued'
               ' INTEGER NOT NULL DEFAULT 0')

    now = int(time.time())
    for status_col, error_col, kind in (
        ('transcript_status', 'transcript_error', 'journal.transcribe_attachment'),
        ('description_status', 'description_error', 'journal.describe_audio'),
    ):
        rows = db.execute(
            'SELECT id, entry_id, kind, path, name FROM journal_attachments'
            f' WHERE {status_col} = ? AND {error_col} LIKE ?',
            ('error', 'GPU inference is paused%'),
        ).fetchall()
        for row in rows:
            payload = {'entry_id': row['entry_id'], 'path': row['path'],
                       'name': row['name']}
            if kind == 'journal.transcribe_attachment':
                # `into_entry` is False on the repair for the same reason the
                # Transcribe button leaves it False: appending a caption to an
                # entry is something the original upload decides, and doing it
                # now would paste text into an entry the user has since read.
                payload.update({'kind': row['kind'], 'into_entry': False})
            db.execute(
                'INSERT OR IGNORE INTO llm_jobs (id, kind, target_id, payload,'
                " status, created_at) VALUES (?,?,?,?,'pending',?)",
                (str(ULID()), kind, row['id'], json.dumps(payload), now),
            )
            db.execute(
                f'UPDATE journal_attachments SET {status_col}=?, {error_col}=NULL'
                ' WHERE id=?',
                ('idle', row['id']),
            )
        if rows:
            print(f'Requeued {len(rows)} {kind} job(s) lost to a paused GPU')

    db.commit()


def _ensure_network_code(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'network_code' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN network_code TEXT')
        db.commit()
    row = db.execute('SELECT id, network_code FROM settings LIMIT 1').fetchone()
    now = int(time.time())
    code = str(random.randint(100000, 999999))
    if row is None:
        db.execute(
            'INSERT INTO settings(id, network_code, created_at, updated_at) VALUES(1, ?, ?, ?)',
            (code, now, now),
        )
        db.commit()
    elif not row['network_code']:
        db.execute('UPDATE settings SET network_code=? WHERE id=1', (code,))
        db.commit()


def _ensure_stt_shortcuts(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'stt_screenshot_key' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN stt_screenshot_key TEXT')
        db.commit()
    if 'stt_paste_key' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN stt_paste_key TEXT')
        db.commit()
    if 'stt_voice_key' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN stt_voice_key TEXT')
        db.commit()
    if 'stt_journal_key' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN stt_journal_key TEXT')
        db.commit()


def _ensure_stt_model_settings(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    for col in ('stt_backend', 'tts_backend', 'whisper_model', 'stt_device'):
        if col not in cols:
            db.execute(f'ALTER TABLE settings ADD COLUMN {col} TEXT')
    if 'voice_pipeline_enabled' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN voice_pipeline_enabled INTEGER DEFAULT 1')
    if 'transcribe_polish_enabled' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN transcribe_polish_enabled INTEGER DEFAULT 1')
    db.commit()


def _ensure_todo_completed_at(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(todos)')}
    if 'completed_at' not in cols:
        db.execute('ALTER TABLE todos ADD COLUMN completed_at INTEGER')
        # Best guess for todos completed before this column existed: their
        # last update was the moment they were checked off.
        db.execute('UPDATE todos SET completed_at=updated_at WHERE done=1')
        db.commit()


def _ensure_task_event_columns(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(task_events)')}
    added = False
    # Which list the task lived on ('todo'/'chores'/'archive' or 'daily'), shown
    # as a qualifier on the Journal notification.
    if 'task_list' not in cols:
        db.execute('ALTER TABLE task_events ADD COLUMN task_list TEXT')
        added = True
    # Snapshot of the task's notes, revealed when the notification is expanded.
    if 'detail' not in cols:
        db.execute('ALTER TABLE task_events ADD COLUMN detail TEXT')
        added = True
    if added:
        db.commit()


def _ensure_todo_priority(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(todos)')}
    if 'priority' not in cols:
        # 1 (very unimportant) … 5 (very important); 3 is neutral so existing
        # todos keep their relative order until a priority is set.
        db.execute('ALTER TABLE todos ADD COLUMN priority INTEGER NOT NULL DEFAULT 3')
        db.commit()


def _ensure_todo_list_columns(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(todos)')}
    added = False
    for col, decl in (
        ('list', "TEXT NOT NULL DEFAULT 'todo'"),
        ('notes', 'TEXT'),
        ('due', 'INTEGER'),
        ('repeat_interval', 'INTEGER'),
        ('repeat_unit', 'TEXT'),
    ):
        if col not in cols:
            db.execute(f'ALTER TABLE todos ADD COLUMN {col} {decl}')
            added = True
    if added:
        db.commit()


def _merge_chores_into_todos(db: sqlite3.Connection) -> None:
    """Fold the retired 'chores' list into 'todo'.

    Chores were never their own table — just todos with list='chores' — and the
    Lifestyle tab now shows one merged list, so the discriminator has nothing
    left to discriminate. Idempotent by construction: nothing can write 'chores'
    any more (`normalize_list` folds it at the API boundary), so the second run
    matches no rows.

    `task_events.task_list` is deliberately left alone. Those completions really
    did come off a Chores list, and the Journal feed still labels them that way.
    """
    changed = db.execute("UPDATE todos SET list='todo' WHERE list='chores'").rowcount
    if changed:
        db.commit()


def _ensure_calendar_recurrence(db: sqlite3.Connection) -> None:
    """Recurrence rule and all-day columns on calendar_events.

    The exceptions table itself is a plain CREATE TABLE IF NOT EXISTS in
    schema.sql; only the added columns need the ALTER dance.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(calendar_events)')}
    added = False
    for col, decl in (
        ('repeat_freq', 'TEXT'),
        ('repeat_interval', 'INTEGER'),
        ('repeat_byweekday', 'TEXT'),
        ('repeat_until', 'TEXT'),
        # Backfills to 0, so events that predate the flag stay merely untimed
        # rather than being retroactively relabelled as all-day.
        ('all_day', 'INTEGER NOT NULL DEFAULT 0'),
        # No REFERENCES here: SQLite can't add an FK constraint to an existing
        # table via ALTER, and the column is a breadcrumb, not an invariant.
        ('split_from', 'TEXT'),
    ):
        if col not in cols:
            db.execute(f'ALTER TABLE calendar_events ADD COLUMN {col} {decl}')
            added = True
    if added:
        db.commit()


def _ensure_calendar_categories(db: sqlite3.Connection) -> None:
    """AI-assigned category tags on calendar_events (leisure/work/exercise/
    family/outside/indoors — see backend/ai/calendar.py), kept separate from
    the existing free-text `tags` column so a user-typed pill can never
    collide with a classifier result.

    `classified_at IS NULL` is the "still pending" state, for both
    never-transcribed events and previously-failed classifications — same
    idiom as `emails.classified_at` (backend/ai/email.py), so a crash
    mid-classification needs no separate in-progress flag to reset.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(calendar_events)')}
    added = False
    for col, decl in (
        ('category_tags', 'TEXT'),
        ('classified_at', 'INTEGER'),
        ('classification_error', 'TEXT'),
    ):
        if col not in cols:
            db.execute(f'ALTER TABLE calendar_events ADD COLUMN {col} {decl}')
            added = True
    if added:
        db.commit()


def _ensure_fic_source_dates(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(fics)')}
    for name in ('source_favorited_at', 'source_followed_at'):
        if name not in cols:
            db.execute(f'ALTER TABLE fics ADD COLUMN {name} INTEGER')
    db.commit()


def _ensure_fic_source_missing(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(fics)')}
    if 'source_missing_at' not in cols:
        db.execute('ALTER TABLE fics ADD COLUMN source_missing_at INTEGER')
    db.commit()


def _ensure_collection_scan_retry(db: sqlite3.Connection) -> None:
    """When a deferred collection scan may be picked up again, and how many
    times running it has already been deferred. Both default to 0, which is
    exactly the state a scan that has never failed is in, so existing rows
    need no backfill."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(fanfic_collection_scans)')}
    if 'retry_after' not in cols:
        db.execute('ALTER TABLE fanfic_collection_scans'
                   ' ADD COLUMN retry_after INTEGER NOT NULL DEFAULT 0')
    if 'attempts' not in cols:
        db.execute('ALTER TABLE fanfic_collection_scans'
                   ' ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0')
    db.commit()


def _ensure_fic_shelf(db: sqlite3.Connection) -> None:
    """Reading shelves. A fic never opened and with nothing marked read has not
    been started, so it lands on to_read; everything else is reading. The
    CHECK in schema.sql is not repeated here -- the route and the mobile edit
    validate the value, and a rebuild from schema.sql brings the constraint."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(fics)')}
    if 'shelf' in cols:
        return
    db.execute("ALTER TABLE fics ADD COLUMN shelf TEXT NOT NULL DEFAULT 'reading'")
    db.execute('ALTER TABLE fics ADD COLUMN shelved_at INTEGER')
    db.execute(
        "UPDATE fics SET shelf='to_read' WHERE last_opened_at IS NULL"
        ' AND NOT EXISTS (SELECT 1 FROM fic_chapter_reads r WHERE r.fic_id=fics.id)')
    db.commit()


def _ensure_fic_like_push(db: sqlite3.Connection) -> None:
    """Likes asked for from the Library, and the scans' pass bookkeeping that
    the Backlog is derived from. Existing reaction rows were all read off the
    site, which is the column default."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(fic_chapter_reactions)')}
    if 'source' not in cols:
        db.execute("ALTER TABLE fic_chapter_reactions ADD COLUMN source TEXT NOT NULL DEFAULT 'site'")
    if 'pending' not in cols:
        db.execute('ALTER TABLE fic_chapter_reactions ADD COLUMN pending TEXT')
    if 'push_error' not in cols:
        db.execute('ALTER TABLE fic_chapter_reactions ADD COLUMN push_error TEXT')
    if 'push_attempts' not in cols:
        db.execute('ALTER TABLE fic_chapter_reactions ADD COLUMN push_attempts INTEGER NOT NULL DEFAULT 0')
    if 'push_after' not in cols:
        db.execute('ALTER TABLE fic_chapter_reactions ADD COLUMN push_after INTEGER NOT NULL DEFAULT 0')
    for table in ('fanfic_watched_scans', 'fanfic_bookmark_scans', 'fanfic_collection_scans'):
        if 'pass_started_at' not in {r[1] for r in db.execute(f'PRAGMA table_info({table})')}:
            db.execute(f'ALTER TABLE {table} ADD COLUMN pass_started_at INTEGER')
    db.commit()


def _ensure_fic_review_columns(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(fics)')}
    if 'rating' not in cols:
        db.execute('ALTER TABLE fics ADD COLUMN rating INTEGER CHECK(rating BETWEEN 1 AND 5)')
    if 'review' not in cols:
        db.execute('ALTER TABLE fics ADD COLUMN review TEXT')
    db.commit()


def _ensure_fic_folder_position(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(fic_folders)')}
    if 'position' not in cols:
        db.execute('ALTER TABLE fic_folders ADD COLUMN position INTEGER NOT NULL DEFAULT 0')
        # Backfill with the creation order the folder list used until now.
        rows = db.execute('SELECT id FROM fic_folders ORDER BY created_at, rowid').fetchall()
        db.executemany('UPDATE fic_folders SET position=? WHERE id=?',
                       [(i, r['id']) for i, r in enumerate(rows)])
        db.commit()


def _ensure_fic_folder_origin(db: sqlite3.Connection) -> None:
    """Who made this folder, and who filed each fic into it.

    Every pre-existing folder and membership is the user's own work, so both
    default to 'manual' — which is also what keeps the personal-tag sync off
    them, since it only ever deletes rows it filed itself. The CHECK
    constraints in schema.sql are deliberately not reproduced here: ALTER
    TABLE ADD COLUMN cannot add one, and the values are written from a
    closed set in code."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(fic_folders)')}
    if 'origin' not in cols:
        db.execute("ALTER TABLE fic_folders ADD COLUMN origin TEXT NOT NULL DEFAULT 'manual'")
    item_cols = {r[1] for r in db.execute('PRAGMA table_info(fic_folder_items)')}
    if 'origin' not in item_cols:
        db.execute("ALTER TABLE fic_folder_items ADD COLUMN origin TEXT NOT NULL DEFAULT 'manual'")
    db.commit()


def _ensure_learning_attempts_speech_requested(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(learning_attempts)')}
    if 'speech_requested' not in cols:
        db.execute('ALTER TABLE learning_attempts ADD COLUMN speech_requested INTEGER NOT NULL DEFAULT 0')
        db.commit()


def _ensure_learning_review(db: sqlite3.Connection) -> None:
    """Review cards (`learning_cards.kind`) and the For review folder they live
    in. The folder is made here rather than on the first review card so it is
    always in the list, and a folder the user already called "For review" is
    adopted instead of colliding with the UNIQUE name."""
    from backend.learning.review_cards import ensure_review_folder
    cols = {r[1] for r in db.execute('PRAGMA table_info(learning_cards)')}
    if 'kind' not in cols:
        db.execute("ALTER TABLE learning_cards ADD COLUMN kind TEXT NOT NULL DEFAULT 'qa'"
                   " CHECK(kind IN ('qa','review'))")
    cols = {r[1] for r in db.execute('PRAGMA table_info(learning_folders)')}
    if 'system_key' not in cols:
        db.execute('ALTER TABLE learning_folders ADD COLUMN system_key TEXT')
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_learning_folders_system'
               ' ON learning_folders(system_key) WHERE system_key IS NOT NULL')
    ensure_review_folder(db)
    db.commit()


def _ensure_fic_update_pending(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(fics)')}
    if 'update_pending' not in cols:
        db.execute('ALTER TABLE fics ADD COLUMN update_pending INTEGER NOT NULL DEFAULT 0')
        db.commit()


def _ensure_fic_deep_scan_columns(db: sqlite3.Connection) -> None:
    """Columns for the deep update scan: whether the queued check should be a
    deep one, and the per-chapter edit timestamp that scan compares against.

    `edited_at` is left NULL on existing rows on purpose — a post carrying no
    "Last edited" notice parses to None too, so unchanged chapters compare
    equal and the first deep scan doesn't rewrite the whole library."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(fics)')}
    if 'deep_pending' not in cols:
        db.execute('ALTER TABLE fics ADD COLUMN deep_pending INTEGER NOT NULL DEFAULT 0')
    chapter_cols = {r[1] for r in db.execute('PRAGMA table_info(fic_chapters)')}
    if 'edited_at' not in chapter_cols:
        db.execute('ALTER TABLE fic_chapters ADD COLUMN edited_at INTEGER')
    db.commit()


def _ensure_fic_library_dates(db: sqlite3.Connection) -> None:
    """Dates that distinguish content changes from the reader opening a fic."""
    fic_cols = {r[1] for r in db.execute('PRAGMA table_info(fics)')}
    if 'last_opened_at' not in fic_cols:
        db.execute('ALTER TABLE fics ADD COLUMN last_opened_at INTEGER')
    chapter_cols = {r[1] for r in db.execute('PRAGMA table_info(fic_chapters)')}
    if 'updated_at' not in chapter_cols:
        db.execute('ALTER TABLE fic_chapters ADD COLUMN updated_at INTEGER')
        db.execute(
            'UPDATE fic_chapters SET updated_at=COALESCE(edited_at, created_at)'
            ' WHERE updated_at IS NULL'
        )
    db.commit()


def _ensure_fic_chapter_source_html(db: sqlite3.Connection) -> None:
    chapter_cols = {r[1] for r in db.execute('PRAGMA table_info(fic_chapters)')}
    if 'source_html' not in chapter_cols:
        db.execute('ALTER TABLE fic_chapters ADD COLUMN source_html TEXT')
        db.commit()


def _restyle_fic_chapters(db: sqlite3.Connection) -> None:
    """Re-derive stored forum chapters from their `source_html` once per
    `CHAPTER_HTML_VERSION`, so a change to how posts are normalized or
    sanitized reaches the library without a re-download. Chapters saved
    before `source_html` existed have nothing to re-derive from; only
    "Re-download all chapters" restyles those."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'fic_chapter_html_version' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN fic_chapter_html_version INTEGER NOT NULL DEFAULT 0')
        db.commit()
    from backend.fanfic.restyle import CHAPTER_HTML_VERSION, restyle_chapters
    row = db.execute('SELECT fic_chapter_html_version FROM settings LIMIT 1').fetchone()
    if row is not None and row[0] >= CHAPTER_HTML_VERSION:
        return
    restyle_chapters(db)
    db.execute('UPDATE settings SET fic_chapter_html_version=?', (CHAPTER_HTML_VERSION,))
    db.commit()


def _ensure_site_cookie_user_agent(db: sqlite3.Connection) -> None:
    """cf_clearance is validated by Cloudflare against the User-Agent that
    solved the challenge — a hardcoded scraper UA that doesn't match the
    browser session the cookie came from gets the request re-challenged
    even with an otherwise-valid cookie. Store the UA alongside each site's
    cookie so requests can be made with the browser's own value instead."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(site_cookies)')}
    if 'user_agent' not in cols:
        db.execute('ALTER TABLE site_cookies ADD COLUMN user_agent TEXT')
        db.commit()


def _repair_escaped_image_fallbacks(db: sqlite3.Connection) -> None:
    """One-time cleanup of XenForo <noscript> image fallbacks left as escaped,
    visible markup by the pre-`clean_content_tags` sanitizer. The marker column
    keeps this off the startup path once it has run — the scan is over every
    chapter's HTML."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'fic_escaped_img_repair' in cols:
        return
    db.execute('ALTER TABLE settings ADD COLUMN fic_escaped_img_repair INTEGER NOT NULL DEFAULT 0')
    db.commit()

    from backend.fanfic.sanitize import (
        count_words, html_to_text, strip_escaped_image_fallbacks,
    )

    rows = db.execute(
        "SELECT id, content_html FROM fic_chapters WHERE content_html LIKE '%&lt;img%'"
    ).fetchall()
    for row in rows:
        fixed = strip_escaped_image_fallbacks(row['content_html'])
        if fixed == row['content_html']:
            continue
        text = html_to_text(fixed)
        db.execute(
            'UPDATE fic_chapters SET content_html=?, content_text=?, word_count=?, updated_at=?'
            ' WHERE id=?',
            (fixed, text, count_words(text), int(time.time()), row['id']),
        )
    db.execute('UPDATE settings SET fic_escaped_img_repair=1')
    db.commit()


def _ensure_paper_archive_requested(db: sqlite3.Connection) -> None:
    if not db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='papers'").fetchone():
        return
    cols = {r[1] for r in db.execute('PRAGMA table_info(papers)')}
    if 'archive_requested_at' not in cols:
        db.execute('ALTER TABLE papers ADD COLUMN archive_requested_at INTEGER')
        db.commit()


def _ensure_paper_content_updated_at(db: sqlite3.Connection) -> None:
    """When the paper was last drawn on, as opposed to last touched.

    `papers.updated_at` moves for a rename and for the archive flag itself, so
    it cannot answer "when did the drawing stop" -- which is what the Journal
    card is timestamped with. Backfilled from the pages, which have carried an
    honest content timestamp all along; papers with no pages fall back to
    updated_at, the best guess available for them.
    """
    if not db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='papers'").fetchone():
        return
    cols = {r[1] for r in db.execute('PRAGMA table_info(papers)')}
    if 'content_updated_at' not in cols:
        db.execute('ALTER TABLE papers ADD COLUMN content_updated_at INTEGER')
        db.execute(
            'UPDATE papers SET content_updated_at = COALESCE('
            ' (SELECT MAX(updated_at) FROM paper_pages WHERE paper_id = papers.id),'
            ' updated_at)'
        )
        db.commit()


def _ensure_food_location(db: sqlite3.Connection) -> None:
    if not db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='food_entries'").fetchone():
        return
    cols = {r[1] for r in db.execute('PRAGMA table_info(food_entries)')}
    if 'latitude' not in cols:
        db.execute('ALTER TABLE food_entries ADD COLUMN latitude REAL')
    if 'longitude' not in cols:
        db.execute('ALTER TABLE food_entries ADD COLUMN longitude REAL')
    db.commit()


def _ensure_food_descriptions(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(food_media)')}
    for name, definition in (
        ('description', 'TEXT'),
        ('description_status', "TEXT NOT NULL DEFAULT 'idle'"),
        ('description_error', 'TEXT'),
    ):
        if name not in cols:
            db.execute(f'ALTER TABLE food_media ADD COLUMN {name} {definition}')
    cols = {r[1] for r in db.execute('PRAGMA table_info(food_entries)')}
    if 'generated_notes' not in cols:
        db.execute('ALTER TABLE food_entries ADD COLUMN generated_notes TEXT')
    db.commit()


def _migrate_spending_entries(db: sqlite3.Connection) -> None:
    """Widen the typed-only spending log into an entry a receipt can open.

    A receipt photo or a spoken clip arrives with no category and no amount —
    those come later, from the structuring pass — so both lose their NOT NULL,
    and the amount's CHECK has to admit NULL. SQLite cannot relax a constraint
    in place, so the table is rebuilt once, latched on `raw_content`. Must run
    before `_ensure_mobile_sync`, which re-creates the change triggers the DROP
    takes with it.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(spending_logs)')}
    if not cols or 'raw_content' in cols:
        return
    db.execute("""
        CREATE TABLE spending_logs_new (
            id TEXT PRIMARY KEY,
            date TEXT NOT NULL,
            category TEXT,
            amount_cents INTEGER CHECK(amount_cents IS NULL OR (amount_cents > 0 AND amount_cents <= 100000000)),
            merchant TEXT,
            raw_content TEXT,
            notes TEXT,
            generated_notes TEXT,
            latitude REAL,
            longitude REAL,
            created_at INTEGER NOT NULL,
            updated_at INTEGER
        )
    """)
    db.execute("""
        INSERT INTO spending_logs_new (id, date, category, amount_cents, created_at, updated_at)
        SELECT id, date, category, amount_cents, created_at, created_at FROM spending_logs
    """)
    db.execute('DROP TABLE spending_logs')
    db.execute('ALTER TABLE spending_logs_new RENAME TO spending_logs')
    db.execute('CREATE INDEX IF NOT EXISTS idx_spending_logs_date ON spending_logs(date)')
    db.commit()


def _ensure_photo_orientation(db: sqlite3.Connection) -> None:
    """Automatic photo rotation (backend/photo_orientation.py)."""
    for table in ('journal_attachments', 'food_media', 'spending_media'):
        cols = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
        if 'image_version' not in cols:
            db.execute(f'ALTER TABLE {table} ADD COLUMN image_version INTEGER NOT NULL DEFAULT 0')
        if 'auto_rotation' not in cols:
            db.execute(f'ALTER TABLE {table} ADD COLUMN auto_rotation INTEGER')
    if 'auto_rotate_photos' not in {r[1] for r in db.execute('PRAGMA table_info(settings)')}:
        db.execute('ALTER TABLE settings ADD COLUMN auto_rotate_photos INTEGER NOT NULL DEFAULT 1')
    db.commit()


def _ensure_food_media_transcript(db: sqlite3.Connection) -> None:
    """Meal clips: the transcript and its status, beside the photos.

    Same three columns `journal_attachments` carries, for the same reason — a
    transcription that failed has to be distinguishable from one that has not
    been asked for, or the only honest thing the UI can say is nothing.
    """
    if not db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='food_media'"
    ).fetchone():
        return
    cols = {r[1] for r in db.execute('PRAGMA table_info(food_media)')}
    if 'transcript' not in cols:
        db.execute('ALTER TABLE food_media ADD COLUMN transcript TEXT')
    if 'transcript_status' not in cols:
        db.execute(
            "ALTER TABLE food_media ADD COLUMN transcript_status TEXT NOT NULL"
            " DEFAULT 'idle'"
        )
    if 'transcript_error' not in cols:
        db.execute('ALTER TABLE food_media ADD COLUMN transcript_error TEXT')
    db.commit()


def _ensure_food_recipe_match_status(db: sqlite3.Connection) -> None:
    """NULL = not checked yet for a homemade/existing-recipe match; 'proposed'
    = a link was offered in chat; 'none' = checked, nothing to offer. Purely an
    idempotency guard — see backend/food/recipe_match.py — so the background
    check never re-fires for the same entry."""
    if not db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='food_entries'").fetchone():
        return
    cols = {r[1] for r in db.execute('PRAGMA table_info(food_entries)')}
    if 'recipe_match_status' not in cols:
        db.execute('ALTER TABLE food_entries ADD COLUMN recipe_match_status TEXT')
        db.commit()


def _migrate_workout_intensity_to_stars(db: sqlite3.Connection) -> None:
    """Fold `workout_sessions.intensity_rating` from the old 1-10 RPE onto the
    1-5 star scale, exactly once.

    The mapping is ceil(v/2) — expressed here as SQLite integer division
    `(v + 1) / 2` — so 1-2 -> 1 … 9-10 -> 5.

    **This must never run twice**, and it can't be made self-detecting: "convert
    the rows above 5" would leave a genuine old 4 (light, ~2 stars) sitting at 4
    stars, and re-running the fold would crush a real 4 down to 2. So a marker
    column on `settings` records that it has happened, the same one-shot pattern
    `_repair_escaped_image_fallbacks` uses; its *existence* is the marker, so a
    settings table with no row still latches.
    """
    if not db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='workout_sessions'"
    ).fetchone():
        return
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'workout_intensity_five_star' in cols:
        return
    db.execute(
        'ALTER TABLE settings ADD COLUMN workout_intensity_five_star INTEGER NOT NULL DEFAULT 0'
    )
    db.execute(
        'UPDATE workout_sessions SET intensity_rating = (intensity_rating + 1) / 2'
        ' WHERE intensity_rating IS NOT NULL AND intensity_rating > 0'
    )
    db.execute('UPDATE settings SET workout_intensity_five_star=1')
    db.commit()


def _ensure_message_status(db: sqlite3.Connection) -> None:
    """`status`/`error` on `messages`, for chat replies that now generate on a
    background thread (backend/delegate/runs.py) instead of inside the request
    that streams them — a dropped connection no longer has to lose the reply,
    because the thread checkpoints it here regardless of who's listening.
    Existing rows default to 'done': every one of them is already a finished
    reply from before this column existed."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(messages)')}
    if 'status' not in cols:
        db.execute(
            "ALTER TABLE messages ADD COLUMN status TEXT NOT NULL DEFAULT 'done'"
            " CHECK(status IN ('streaming','done','error'))"
        )
    if 'error' not in cols:
        db.execute('ALTER TABLE messages ADD COLUMN error TEXT')
    db.commit()


def _ensure_message_raw_content(db: sqlite3.Connection) -> None:
    """`raw_content` on `messages`: what was actually dictated, before the
    transcript-correction pass rewrote it and before the user edited it in the
    composer. Same contract as `journal_entries.raw_content` — NULL when the
    message was typed, and never overwritten once set. Existing rows stay NULL,
    which is correct: none of them went through a correction pass."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(messages)')}
    if 'raw_content' not in cols:
        db.execute('ALTER TABLE messages ADD COLUMN raw_content TEXT')
    db.commit()


def _ensure_chat_attachment_location(db: sqlite3.Connection) -> None:
    """Device coordinates on a chat photo, as a fallback for its EXIF GPS.

    The EXIF is the better answer — it says where the photo was *taken* — but it
    is routinely absent: iOS re-encodes and strips location whenever an image
    goes through the clipboard or a share sheet, which is exactly what the chat
    composer's paste and drop paths produce. Measured on a real upload: the same
    iPhone photo arrived as plain JPEG with Make, Model, DateTime and GPSInfo all
    gone, where the Food tab's file picker delivered the untouched MPO original.

    Existing rows stay NULL, which is honest: nothing recorded a position for
    them."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(chat_attachments)')}
    if 'latitude' not in cols:
        db.execute('ALTER TABLE chat_attachments ADD COLUMN latitude REAL')
    if 'longitude' not in cols:
        db.execute('ALTER TABLE chat_attachments ADD COLUMN longitude REAL')
    db.commit()


def _ensure_chat_attachment_recording(db: sqlite3.Connection) -> None:
    """Voice clips in the chat, beside the photos.

    `kind` defaults to 'image' so every row written before this reads as what it
    already was. The transcript columns are the three `journal_attachments` and
    `food_media` both carry, for the same reason they do: a transcription that
    failed has to be distinguishable from one that was never asked for.

    Deliberately *not* paired with a stale reset in `init_db`. The transcription
    is an `llm_jobs` row, and `_reset_stale_llm_jobs` requeues a job that died
    mid-flight -- so a clip still 'running' at startup really does have work
    coming, and rewriting it to 'idle' would say otherwise.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(chat_attachments)')}
    if 'kind' not in cols:
        db.execute(
            "ALTER TABLE chat_attachments ADD COLUMN kind TEXT NOT NULL"
            " DEFAULT 'image'"
        )
    if 'transcript' not in cols:
        db.execute('ALTER TABLE chat_attachments ADD COLUMN transcript TEXT')
    if 'transcript_status' not in cols:
        db.execute('ALTER TABLE chat_attachments ADD COLUMN transcript_status TEXT')
    if 'transcript_error' not in cols:
        db.execute('ALTER TABLE chat_attachments ADD COLUMN transcript_error TEXT')
    db.commit()


def _reset_stale_chat_attachment_descriptions(db: sqlite3.Connection) -> None:
    """Same reasoning as _reset_stale_attachment_transcripts: reading a photo
    runs on a background worker whose state dies with the process. 'error'
    rather than 'idle' because a chat attachment has no re-read button — the
    photo simply didn't make it into that turn's context, and the row should
    say so instead of claiming to still be working."""
    db.execute(
        "UPDATE chat_attachments SET description_status='error',"
        " description_error='Interrupted by an app restart.'"
        " WHERE description_status='running'"
    )
    db.commit()


def _reset_stale_fic_downloads(db: sqlite3.Connection) -> None:
    """A fic's in-memory download progress (backend/fanfic/download.py's
    `_dl_progress`) never survives a process restart, but the persisted
    `download_status='downloading'` row does — if the process died (or the
    dev server's autoreloader restarted it) mid-download, the fic is left
    permanently stuck 'downloading' with no thread left to finish it. Since
    this runs once at startup, before any download thread exists in this
    process, any row still marked 'downloading' here is necessarily orphaned."""
    db.execute(
        "UPDATE fics SET update_pending=1 WHERE download_status='downloading'"
        " AND source_type IN ('fanfiction','ao3','patreon')"
    )
    db.execute(
        "UPDATE fics SET download_status='error',"
        " download_error='Interrupted by an app restart — click Update to retry.'"
        " WHERE download_status='downloading'"
    )
    db.commit()


def _ensure_study_position(db: sqlite3.Connection) -> None:
    """Where you left off in a source. One column, not two: `kind` already says
    whether the number is a page or a second."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(study_sources)')}
    if 'position' not in cols:
        db.execute('ALTER TABLE study_sources ADD COLUMN position REAL')
        db.commit()


def _ensure_study_paper(db: sqlite3.Connection) -> None:
    """The second note mode: a handwriting paper beside the Notebook file.

    `paper_id` is an ordinary papers(id) — Study borrows a whole paper rather
    than modelling pages again, the way idea_sketches borrows a single
    paper_pages row — so the ADD COLUMN must default to NULL, which is also
    what SQLite requires of an added column carrying a REFERENCES clause.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(study_sources)')}
    changed = False
    if 'paper_id' not in cols:
        db.execute(
            'ALTER TABLE study_sources ADD COLUMN paper_id TEXT'
            ' REFERENCES papers(id) ON DELETE SET NULL'
        )
        changed = True
    if 'note_mode' not in cols:
        db.execute(
            "ALTER TABLE study_sources ADD COLUMN note_mode TEXT NOT NULL"
            " DEFAULT 'note' CHECK(note_mode IN ('note','paper'))"
        )
        changed = True
    if changed:
        db.commit()


def _ensure_study_archive_requested(db: sqlite3.Connection) -> None:
    """The Journal flag, the same one papers carry.

    Left NULL on every existing source, so a library built before this column
    stays a library -- filing is a gesture the user makes, never a default.
    """
    if not db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='study_sources'").fetchone():
        return
    cols = {r[1] for r in db.execute('PRAGMA table_info(study_sources)')}
    if 'archive_requested_at' not in cols:
        db.execute('ALTER TABLE study_sources ADD COLUMN archive_requested_at INTEGER')
        db.commit()


def _reset_stale_knowledge_downloads(db: sqlite3.Connection) -> None:
    """Same orphaning as _reset_stale_fic_downloads, resolved the other way.

    A row still 'queued', 'downloading' or 'verifying' at startup has no
    worker left to finish it. Queued rows also need recovery because the
    worker only starts on queue/resume gestures. Each row is reset to
    **'paused', not 'error'**: the `.part` file and `downloaded_bytes` are the
    entire point of a resumable transfer, so the bytes already on disk are an
    asset to be kept rather than a failure to be reported. Nor is it restarted
    automatically — deciding on its own to pull the remaining 90 GB of a Stack
    Overflow archive is not something a startup path gets to do. Resume is a
    button.
    """
    if not db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
        " AND name='knowledge_downloads'"
    ).fetchone():
        return
    db.execute(
        "UPDATE knowledge_downloads SET status='paused',"
        " error='Interrupted by an app restart — press Resume to continue.',"
        " updated_at=? WHERE status IN ('queued','downloading','verifying')",
        (int(time.time()),),
    )
    db.commit()


def _reset_stale_study_imports(db: sqlite3.Connection) -> None:
    """Same reasoning as _reset_stale_fic_downloads: a study import runs on a
    daemon thread (and, for YouTube, a yt-dlp subprocess), neither of which
    survives the process. Reset to 'error' rather than 'idle' — nothing re-arms
    an import on its own, the library's Retry is what starts it again."""
    db.execute(
        "UPDATE study_sources SET import_status='error',"
        " import_error='Interrupted by an app restart — retry the import.'"
        " WHERE import_status='importing'"
    )
    db.commit()


def _reset_stale_attachment_transcripts(db: sqlite3.Connection) -> None:
    """Same reasoning as _reset_stale_fic_downloads: transcription/captioning
    runs on a background worker whose state dies with the process, so a row
    still 'running' at startup has no thread left behind it. Reset to 'idle'
    rather than 'error' — nothing was lost, the button is simply clickable
    again."""
    db.execute(
        "UPDATE journal_attachments SET transcript_status='idle'"
        " WHERE transcript_status='running'"
    )
    db.execute(
        "UPDATE journal_attachments SET description_status='idle'"
        " WHERE description_status='running'"
    )
    # The food log's meal clips ride the same queue and die the same way.
    db.execute(
        "UPDATE food_media SET transcript_status='idle'"
        " WHERE transcript_status='running'"
    )
    db.commit()


def _reset_stale_journal_youtube_imports(db: sqlite3.Connection) -> None:
    """Same reasoning as _reset_stale_study_imports, for a journal entry's video
    attachment: the download is a daemon thread driving a yt-dlp subprocess, and
    neither survives the process. 'error' rather than 'idle' — nothing re-arms a
    download on its own, the card's Retry is what starts it again."""
    db.execute(
        "UPDATE journal_attachments SET import_status='error',"
        " import_error='Interrupted by an app restart — retry the import.'"
        " WHERE import_status='importing'"
    )
    db.commit()


def _reset_stale_voice_drafts(db: sqlite3.Connection) -> None:
    """Same reasoning as _reset_stale_fic_downloads: the multi-model STT +
    merge job (backend/journal/voice_drafts.py) runs on a daemon thread whose
    state dies with the process, so a row still 'processing' at startup has no
    thread left behind it. Reset to 'error' rather than 'idle' — there is no
    button that re-arms it on its own, the drafts dropdown's Retry is what
    starts it again."""
    db.execute(
        "UPDATE journal_voice_drafts SET status='error',"
        " error='Interrupted by an app restart.'"
        " WHERE status='processing'"
    )
    db.commit()


def _reset_stale_message_runs(db: sqlite3.Connection) -> None:
    """Same reasoning as _reset_stale_fic_downloads: a chat reply's generation
    thread (backend/delegate/runs.py) dies with the process, but a row it left
    'streaming' persists — reset to 'error' so the reply reads as failed
    rather than stuck forever, with whatever partial content it had checkpointed
    kept in place."""
    db.execute(
        "UPDATE messages SET status='error', error='Interrupted by an app restart.'"
        " WHERE status='streaming'"
    )
    db.commit()


def _ensure_pr_journal_settings(db: sqlite3.Connection) -> None:
    """The repositories whose merged PRs are filed into the Journal
    (backend/github_prs/), a JSON list of `owner/name`. Empty by default — the
    code is public, and a clone must not start filing its author's PRs into
    somebody else's journal.

    An early build kept one repository in `pr_journal_repo`; a database that
    ran it keeps that repository rather than going quiet."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'pr_journal_repos' not in cols:
        db.execute("ALTER TABLE settings ADD COLUMN pr_journal_repos TEXT NOT NULL DEFAULT '[]'")
        if 'pr_journal_repo' in cols:
            row = db.execute('SELECT pr_journal_repo FROM settings LIMIT 1').fetchone()
            if row and (row[0] or '').strip():
                db.execute('UPDATE settings SET pr_journal_repos=?',
                           (json.dumps([row[0].strip()]),))
        db.commit()


def _ensure_code_agent_settings(db: sqlite3.Connection) -> None:
    """The Code tab's settings and the per-repo test command.

    `github_agent_token` is the *machine* account's token, never the owner's:
    the `main` ruleset's bypass list holds the owner, so only a second account
    makes GitHub itself refuse an agent push to main. See docs/code-agent.md.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'github_agent_token' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN github_agent_token TEXT')
    if 'code_agent_harness' not in cols:
        db.execute("ALTER TABLE settings ADD COLUMN code_agent_harness TEXT NOT NULL DEFAULT 'pi'")
    # The agent's web research (backend/codeagent/lookups.py): on unless
    # switched off, and only ever through Tavily on this key — a key of its
    # own, so the agent's searches neither spend nor depend on the app's
    # Brave/SearXNG provider. No key, no web tool.
    if 'code_agent_web' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN code_agent_web INTEGER NOT NULL DEFAULT 1')
    if 'code_agent_tavily_key' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN code_agent_tavily_key TEXT')
    repo_cols = {r[1] for r in db.execute('PRAGMA table_info(repos)')}
    if 'agent_test_command' not in repo_cols:
        # '' means the agent's own default (backend/codeagent/tasks.py).
        db.execute("ALTER TABLE repos ADD COLUMN agent_test_command TEXT NOT NULL DEFAULT ''")
    db.commit()


def _ensure_agent_task_checks(db: sqlite3.Connection) -> None:
    """Code tasks grew a question mode (phase 'ask', the statuses 'answering' /
    'answered'), then a way to finish one (phase 'finish', status 'finished').
    Keyed on the newest value, so a table from before either is rebuilt once.
    SQLite cannot widen a CHECK in place, so an older
    `agent_tasks` is rebuilt from schema.sql's own statement, as goals are.
    foreign_keys is off for the swap, outside the transaction, because the
    events and approvals cascade from this table: with it on, the DROP would
    take every task's log with it."""
    row = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='agent_tasks'").fetchone()
    if not row or "'finished'" in row[0]:
        return
    schema = (Path(__file__).parent / 'schema.sql').read_text()
    ddl = re.search(r'CREATE TABLE IF NOT EXISTS agent_tasks \(.*?\n\);', schema, re.S).group(0)
    cols = ', '.join(r[1] for r in db.execute('PRAGMA table_info(agent_tasks)'))
    db.commit()
    db.execute('PRAGMA foreign_keys=OFF')
    try:
        db.execute('BEGIN')
        db.execute(ddl.replace('IF NOT EXISTS agent_tasks (', 'agent_tasks_new (', 1))
        db.execute(f'INSERT INTO agent_tasks_new ({cols}) SELECT {cols} FROM agent_tasks')
        db.execute('DROP TABLE agent_tasks')
        db.execute('ALTER TABLE agent_tasks_new RENAME TO agent_tasks')
        db.execute('CREATE INDEX IF NOT EXISTS idx_agent_tasks_status ON agent_tasks(status, created_at)')
        db.execute('CREATE INDEX IF NOT EXISTS idx_agent_tasks_updated ON agent_tasks(updated_at DESC)')
        # Only the two tables that point at this one: an unrelated orphan
        # elsewhere in a long-lived database must not stop the app starting.
        # A database from before approvals existed has no agent_approvals yet.
        children = [r[0] for r in db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name IN ('agent_task_events', 'agent_approvals')")]
        fk_problems = [p for child in children
                       for p in db.execute(f'PRAGMA foreign_key_check({child})').fetchall()]
        if fk_problems:
            raise RuntimeError(f'agent_tasks migration broke FK integrity: {fk_problems}')
        db.execute('COMMIT')
    except Exception:
        # BEGIN itself may have failed, or SQLite may have rolled back already;
        # a ROLLBACK then would raise and bury the error that matters.
        if db.in_transaction:
            db.execute('ROLLBACK')
        raise
    finally:
        db.execute('PRAGMA foreign_keys=ON')


def _reset_stale_agent_tasks(db: sqlite3.Connection) -> None:
    """A coding task in flight when the process died lost its ACP connection
    with it — the agent ran as a child of `docker exec`. It is parked as
    `interrupted`, never restarted: the user decides whether to continue, and
    the container is left for that continue to reuse."""
    db.execute(
        "UPDATE agent_tasks SET status='interrupted', "
        "error='Interrupted by an app restart.', updated_at=? "
        "WHERE status IN ('answering','planning','running','testing')",
        (int(time.time()),),
    )
    db.commit()


def _ensure_hf_token(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'hf_token' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN hf_token TEXT')
        db.commit()


def _ensure_weather_settings(db: sqlite3.Connection) -> None:
    """Fallback location for the weather card, used when no geolocation fix
    has ever been logged. Raw lat/lon rather than a geocoded place name — no
    geocoding dependency, matching the food-entry location columns."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'weather_default_lat' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN weather_default_lat REAL')
    if 'weather_default_lon' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN weather_default_lon REAL')
    if 'weather_default_label' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN weather_default_label TEXT')
    db.commit()


def _ensure_weather_detail(db: sqlite3.Connection) -> None:
    """Feels-like, wind and day/night on the hourly rows, and the per-entry
    weather snapshot on journal and food entries (backend/weather/entry.py)."""
    hours = {r[1] for r in db.execute('PRAGMA table_info(lifestyle_weather_hours)')}
    for column, kind in (('apparent_c', 'REAL'), ('wind_kmh', 'REAL'), ('gust_kmh', 'REAL'), ('is_day', 'INTEGER')):
        if column not in hours:
            db.execute(f'ALTER TABLE lifestyle_weather_hours ADD COLUMN {column} {kind}')
    for table in ('journal_entries', 'food_entries'):
        cols = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
        if 'weather' not in cols:
            db.execute(f'ALTER TABLE {table} ADD COLUMN weather TEXT')
        if 'weather_checked_at' not in cols:
            db.execute(f'ALTER TABLE {table} ADD COLUMN weather_checked_at INTEGER')
    db.commit()


def _ensure_meeting_echo_cancel(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'meeting_echo_cancel' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN meeting_echo_cancel INTEGER DEFAULT 0')
        db.commit()


def _ensure_meeting_speaker_names(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(meetings)')}
    if 'speaker_names' not in cols:
        db.execute('ALTER TABLE meetings ADD COLUMN speaker_names TEXT')
        db.commit()


def _ensure_meeting_source(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(meetings)')}
    if 'source' not in cols:
        db.execute("ALTER TABLE meetings ADD COLUMN source TEXT NOT NULL DEFAULT 'live'")
        db.commit()


def _ensure_meeting_pause_columns(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(meetings)')}
    if 'pause_requested' not in cols:
        db.execute('ALTER TABLE meetings ADD COLUMN pause_requested INTEGER NOT NULL DEFAULT 0')
    if 'mic_offset_seconds' not in cols:
        db.execute('ALTER TABLE meetings ADD COLUMN mic_offset_seconds REAL NOT NULL DEFAULT 0')
    if 'mic_segments_partial' not in cols:
        db.execute('ALTER TABLE meetings ADD COLUMN mic_segments_partial TEXT')
    if 'system_offset_seconds' not in cols:
        db.execute('ALTER TABLE meetings ADD COLUMN system_offset_seconds REAL NOT NULL DEFAULT 0')
    if 'system_segments_partial' not in cols:
        db.execute('ALTER TABLE meetings ADD COLUMN system_segments_partial TEXT')
    db.commit()


def _ensure_meeting_whisper_columns(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(meetings)')}
    if 'whisper_model' not in cols:
        db.execute("ALTER TABLE meetings ADD COLUMN whisper_model TEXT NOT NULL DEFAULT 'large-v3'")
    if 'whisper_device' not in cols:
        db.execute("ALTER TABLE meetings ADD COLUMN whisper_device TEXT NOT NULL DEFAULT 'cpu'")
    db.commit()


def _reset_stale_meetings(db: sqlite3.Connection) -> None:
    """Meeting recordings (ffmpeg Popen handles) and transcription threads never
    survive a process restart, but the persisted status does — any row still
    'recording' or 'transcribing' at startup is necessarily orphaned, UNLESS it
    was deliberately paused (checkpointed cleanly, no thread to lose) or is
    still awaiting the user to pick a model and start transcription (no thread
    was ever spawned for it in the first place).

    A 'recording' row has no checkpoint at all — the ffmpeg capture is simply
    gone — so its phase is reset to 'error' too. A 'transcribing' row DOES have
    a checkpoint (offset + partial segments, or a fully-finished track once
    past transcribing_mic), and _run()'s resume logic branches on the exact
    phase string to know which track to continue — so phase must be left
    untouched, exactly like _set_error does for an in-process exception.
    Only status/error are updated here; retry then resumes from the same
    point a mid-pipeline crash would have."""
    db.execute(
        "UPDATE meetings SET status='error', phase='error',"
        " error='Interrupted by an app restart.'"
        " WHERE status='recording'"
    )
    db.execute(
        "UPDATE meetings SET status='error',"
        " error='Interrupted by an app restart.'"
        " WHERE status='transcribing'"
        " AND phase NOT IN ('paused_mic','paused_system','awaiting_start')"
    )
    db.commit()


def _ensure_prevent_sleep(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'prevent_sleep' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN prevent_sleep INTEGER DEFAULT 0')
        db.commit()


def _ensure_briefing_settings(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'briefing_enabled' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN briefing_enabled INTEGER DEFAULT 1')
    if 'briefing_hour' not in cols:
        # Local hour the overnight briefing fires in; must be >= the 4am chat-day
        # rollover so the message lands in today's fresh conversation.
        db.execute('ALTER TABLE settings ADD COLUMN briefing_hour INTEGER DEFAULT 5')
    if 'briefing_model' not in cols:
        # Optional model override for the overnight briefing. NULL falls back to
        # the default chat model; the briefing runs while the user sleeps, so a
        # slower/larger model is fine here.
        db.execute('ALTER TABLE settings ADD COLUMN briefing_model TEXT')
    if 'briefing_goals' not in cols:
        # Free-text personal goals / current focus the user maintains; fed into
        # the briefing as standing context so the secretary knows what they're
        # working towards.
        db.execute('ALTER TABLE settings ADD COLUMN briefing_goals TEXT')
    # briefing_reasoning_effort is gone — thinking is now the boolean
    # briefing_thinking, owned by _ensure_llama_server_settings.
    if 'briefing_max_tokens' not in cols:
        # Output-token ceiling for the briefing completion. The briefing runs
        # overnight, so this is deliberately generous.
        db.execute('ALTER TABLE settings ADD COLUMN briefing_max_tokens INTEGER DEFAULT 16384')
    if 'briefing_thinking_budget' not in cols:
        # Token cap on every overnight pass's thinking channel, used only while
        # briefing_thinking is on. Default mirrors backend/ai/llm.py's
        # OVERNIGHT_THINKING_BUDGET.
        db.execute('ALTER TABLE settings ADD COLUMN briefing_thinking_budget INTEGER DEFAULT 49152')
    if 'briefing_num_ctx' not in cols:
        # Retired, twice over: the context window was first collapsed into one
        # shared setting, and is now fixed at llama-server load time and not
        # settable per request at all. Nothing reads this column; it stays only so
        # the migration remains an append-only ALTER.
        db.execute('ALTER TABLE settings ADD COLUMN briefing_num_ctx INTEGER DEFAULT 8192')
    db.commit()


def _ensure_research_settings(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'repo_context_enabled' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN repo_context_enabled INTEGER DEFAULT 1')
    if 'repo_context_hour' not in cols:
        # 03:00 deliberately: the chat-title sweep owns 02:00-03:00 and the
        # briefing owns 05:00-07:00, so a 03:00-05:00 window contends with
        # neither for the two llama slots.
        db.execute('ALTER TABLE settings ADD COLUMN repo_context_hour INTEGER DEFAULT 3')
    if 'research_search_provider' not in cols:
        # '' | 'brave' | 'searxng'. Empty means the research agent
        # has no web access and says so, rather than guessing.
        db.execute("ALTER TABLE settings ADD COLUMN research_search_provider TEXT DEFAULT ''")
    if 'research_search_key' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN research_search_key TEXT')
    if 'research_searxng_url' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN research_searxng_url TEXT')
    if 'research_enabled' not in cols:
        # Off by default: the research loop makes outbound web requests, which
        # is not something to start doing without being asked.
        db.execute('ALTER TABLE settings ADD COLUMN research_enabled INTEGER DEFAULT 0')
    if 'code_wiki_articles' not in cols:
        # Module notes written per nightly pass, per repo. 0 turns it off.
        # Six because a full churn on a 25 tok/s local model is hours of GPU
        # time that mostly rewrites articles which did not change; at this rate
        # a repo's wiki fills in over a week or two and then tracks change.
        db.execute('ALTER TABLE settings ADD COLUMN code_wiki_articles INTEGER DEFAULT 6')
    db.commit()


def _ensure_timeout_settings(db: sqlite3.Connection) -> None:
    """Wall-clock budgets for a reply and for the research tools.

    Everything bounding these paths before now was a *count* -- turns, fetches,
    tokens -- so a run that took an hour was inside every limit it had. These
    are the deadlines, and each has its own number because the three are not
    the same kind of wait: a delegate web_search sits between Enter and the
    first token, a deep pass is expected to take a while, and the chat budget
    is the outer bound both of them are clamped to.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'chat_timeout_enabled' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN chat_timeout_enabled INTEGER DEFAULT 1')
    if 'chat_timeout_seconds' not in cols:
        # 15 minutes. Long enough that a slow but working reply is never cut
        # off, short enough that a wedged one does not hang the tab all day.
        db.execute('ALTER TABLE settings ADD COLUMN chat_timeout_seconds INTEGER DEFAULT 900')
    if 'research_timeout_enabled' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN research_timeout_enabled INTEGER DEFAULT 1')
    if 'research_search_timeout_seconds' not in cols:
        db.execute(
            'ALTER TABLE settings ADD COLUMN research_search_timeout_seconds INTEGER DEFAULT 120')
    if 'research_deep_timeout_seconds' not in cols:
        db.execute(
            'ALTER TABLE settings ADD COLUMN research_deep_timeout_seconds INTEGER DEFAULT 600')
    db.commit()


def _ensure_message_finished_at(db: sqlite3.Connection) -> None:
    """When a reply stopped generating, as opposed to when it was asked for.

    Deliberately a new column rather than moving `created_at`: the ULID/
    timestamp pair in backend/routes/chat.py's `_previous_user_message` and the
    transcript queries' ORDER BY both depend on created_at meaning "when the
    row was made".
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(messages)')}
    if 'finished_at' not in cols:
        db.execute('ALTER TABLE messages ADD COLUMN finished_at INTEGER')
    db.commit()


def _ensure_idea_assessment_columns(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(ideas)')}
    if 'assessment_id' not in cols:
        # Denormalized pointer at the newest idea_assessments row, so the list
        # endpoint does not need a correlated subquery per idea.
        db.execute('ALTER TABLE ideas ADD COLUMN assessment_id TEXT')
    if 'user_verdict' not in cols:
        # The user's own call, which always beats the agent's. Recording the
        # correction is what keeps the feature trustworthy.
        db.execute('ALTER TABLE ideas ADD COLUMN user_verdict TEXT')
    if 'user_verdict_note' not in cols:
        db.execute('ALTER TABLE ideas ADD COLUMN user_verdict_note TEXT')
    if 'research_state' not in cols:
        db.execute("ALTER TABLE ideas ADD COLUMN research_state TEXT DEFAULT 'idle'")
    if 'research_error' not in cols:
        db.execute('ALTER TABLE ideas ADD COLUMN research_error TEXT')
    if 'researched_at' not in cols:
        # When the background loop last researched this idea. Drives the
        # cooldown, so a quiet backlog doesn't get re-researched every tick.
        db.execute('ALTER TABLE ideas ADD COLUMN researched_at INTEGER')
    if 'repo_id' not in cols:
        # Which registered repository this idea is about. Nullable on purpose:
        # an idea with no repo is a plain product thought and keeps working
        # exactly as before, it just gets no code tools.
        db.execute('ALTER TABLE ideas ADD COLUMN repo_id TEXT REFERENCES repos(id)')
    if 'recording_text' not in cols:
        # The spoken half of raw_content, so a second clip can replace it
        # without disturbing anything typed alongside it. Empty for every idea
        # that predates staged clips, which is exactly right: nothing of theirs
        # came from a recording that is still arriving.
        db.execute(
            "ALTER TABLE ideas ADD COLUMN recording_text TEXT NOT NULL DEFAULT ''"
        )
    db.commit()


def _ensure_conversation_idea_id(db: sqlite3.Connection) -> None:
    """Second discriminator on conversations, after writing_project_id.

    Every query that means "a general chat conversation" now has to exclude
    both, or idea discussions surface in the Chat tab — see the six call sites
    that filter `writing_project_id IS NULL AND idea_id IS NULL`.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(conversations)')}
    if 'idea_id' not in cols:
        db.execute(
            'ALTER TABLE conversations ADD COLUMN idea_id TEXT REFERENCES ideas(id)'
        )
        db.commit()


def _reset_stale_idea_research(db: sqlite3.Connection) -> None:
    """Same reasoning as _reset_stale_fic_downloads: a row still 'running' at
    startup has no worker thread left behind it. Reset to 'idle' rather than
    'error' — nothing was lost, the button is simply clickable again."""
    db.execute(
        "UPDATE ideas SET research_state='idle'"
        " WHERE research_state IN ('queued','running')"
    )
    db.commit()


def _ensure_email_settings(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'email_sync_enabled' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN email_sync_enabled INTEGER DEFAULT 1')
    if 'email_sync_interval_minutes' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN email_sync_interval_minutes INTEGER DEFAULT 15')
    if 'google_oauth_client_id' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN google_oauth_client_id TEXT')
    if 'google_oauth_client_secret' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN google_oauth_client_secret TEXT')
    db.commit()


def _ensure_location_point_columns(db: sqlite3.Connection) -> None:
    """Two optional facts the phone now sends with a trail point: which saved
    place a geofence ('region') stay was at, and what Core Motion said the
    user was doing (walking/cycling/automotive...), which is what tells a
    commute by bike from one by car."""
    cols = {r['name'] for r in db.execute('PRAGMA table_info(location_points)')}
    if 'place_id' not in cols:
        db.execute('ALTER TABLE location_points ADD COLUMN place_id TEXT')
    if 'activity' not in cols:
        db.execute('ALTER TABLE location_points ADD COLUMN activity TEXT')
    db.commit()


def _ensure_backup_settings(db: sqlite3.Connection) -> None:
    """Where the nightly backup writes, and how many DB snapshots it keeps.

    These live in `settings` because the Settings → Backup panel is the source
    of truth for them; `ops/backup.sh` asks the DB rather than the other way
    round (see backend/ops/backup_config.py).

    The seed matters more than the columns. `ops/backup.env` was the source of
    truth until now, so adding an empty column would silently unconfigure a
    working backup at exactly the moment the user upgrades — the same class of
    quiet failure this whole panel exists to prevent. So on the migration that
    first creates the column, the existing `BACKUP_HDD_PATH` is copied in.
    Reading a file from a migration is unusual and deliberate: it happens once,
    only when the column is genuinely new, and never overwrites a value the
    user has since set.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    fresh = 'backup_path' not in cols
    if fresh:
        db.execute('ALTER TABLE settings ADD COLUMN backup_path TEXT')
    if 'backup_retention_days' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN backup_retention_days INTEGER DEFAULT 14')

    if fresh:
        from backend.ops.backup_config import seed_from_env_file
        seed_from_env_file(db)
    db.commit()


def _ensure_files_settings(db: sqlite3.Connection) -> None:
    """Where the Files tab's cloud-drive root lives, per Settings → Files.

    Same shape as `_ensure_backup_settings` just above, minus the env-file
    seed — the Files root never had an env-file predecessor to migrate off
    of, only the `FILES_ROOT` env var, which `_files_root()` in
    `backend/routes/files.py` still falls back to when this column is empty.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'files_root' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN files_root TEXT')
    db.commit()


def _ensure_knowledge_settings(db: sqlite3.Connection) -> None:
    """Directory containing user-managed, read-only Kiwix ZIM archives."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'knowledge_root' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN knowledge_root TEXT')
    db.commit()


def _ensure_learnings_inbox_settings(db: sqlite3.Connection) -> None:
    """Where coding agents write their daily learnings files, and the folder
    the cards made from them land in (backend/learning/lessons.py). Both are
    optional: with no path, import is upload-only; with no folder, the cards
    are unfiled."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'learnings_inbox_path' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN learnings_inbox_path TEXT')
    if 'learnings_folder_id' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN learnings_folder_id TEXT')
    db.commit()


def _ensure_job_settings(db: sqlite3.Connection) -> None:
    """Retention policy for tailored resumes, plus the singleton profile row.

    Defaults encode the two triggers the feature was asked for: purge six
    months after applying, and purge sooner once a rejection lands (after a
    grace period, so a resume is never yanked out from under a reply that is
    still being read).
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'job_retention_days' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN job_retention_days INTEGER DEFAULT 180')
    if 'job_purge_on_rejection' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN job_purge_on_rejection INTEGER DEFAULT 1')
    if 'job_rejection_grace_days' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN job_rejection_grace_days INTEGER DEFAULT 30')
    # Adzuna is the only source that needs credentials; the company boards are
    # public. Absent keys leave the adapter inert rather than failing.
    if 'adzuna_app_id' not in cols:
        db.execute("ALTER TABLE settings ADD COLUMN adzuna_app_id TEXT DEFAULT ''")
    if 'adzuna_app_key' not in cols:
        db.execute("ALTER TABLE settings ADD COLUMN adzuna_app_key TEXT DEFAULT ''")
    # The one switch that stops the jobs scheduler reaching out or spending the
    # model. Deliberately a flag the scheduler reads rather than a mass update
    # of `enabled` across the three source tables: a pause that rewrote 140
    # rows would lose which of them the user had switched off by hand, and
    # Resume would silently turn those back on. Nothing per-source is touched.
    if 'jobs_paused' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN jobs_paused INTEGER NOT NULL DEFAULT 0')
    db.commit()

    profile_cols = {r[1] for r in db.execute('PRAGMA table_info(job_profile)')}
    for field in (
        'work_authorization', 'salary_expectation', 'notice_period',
        'availability_date', 'relocation_willingness', 'security_clearance',
        'eeo_answers',
        'allowed_locations', 'soft_preferences', 'company_blacklist',
        # The postal address, in the parts application forms ask for.
        'street_address', 'city', 'region', 'postal_code', 'country',
    ):
        if field not in profile_cols:
            db.execute(
                f"ALTER TABLE job_profile ADD COLUMN {field} TEXT NOT NULL DEFAULT ''"
            )
    for field in ('remote_only', 'avoid_clearance_roles'):
        if field not in profile_cols:
            db.execute(f'ALTER TABLE job_profile ADD COLUMN {field} INTEGER NOT NULL DEFAULT 0')
    if 'soft_salary_floor' not in profile_cols:
        db.execute('ALTER TABLE job_profile ADD COLUMN soft_salary_floor REAL')
    # Nullable rather than NOT NULL DEFAULT 0, because NULL is load-bearing:
    # it means "no radius", where 0 would mean "nothing further than the anchor
    # itself" and would empty the feed.
    if 'max_distance_km' not in profile_cols:
        db.execute('ALTER TABLE job_profile ADD COLUMN max_distance_km REAL')
    # Nullable for the same reason: NULL means "no age limit", where 0 would
    # mean "nothing posted before today" and would empty the feed.
    if 'max_posting_age_days' not in profile_cols:
        db.execute('ALTER TABLE job_profile ADD COLUMN max_posting_age_days INTEGER')
    # When the resume half of the profile last changed, which is what the
    # phone's monthly "update your profile" reminder counts from. `updated_at`
    # cannot be it: it moves for a feed-preference edit, which says nothing
    # about whether the resume is current, and never for a role, bullet, skill
    # or deletion, which live in other tables. NULL means never edited.
    if 'edited_at' not in profile_cols:
        db.execute('ALTER TABLE job_profile ADD COLUMN edited_at INTEGER')
        # Best available guess for an existing profile: its newest child row.
        # Not `job_profile.updated_at`, which a feed-preference edit moves —
        # counting it would make a profile whose experience is six months old
        # look fresh because the commute radius changed yesterday, the very
        # thing this column exists to avoid. Deletions and contact-only edits
        # left no trace here either, so this errs early (or NULL, no reminder
        # until the next edit), never late.
        db.execute(
            """
            UPDATE job_profile SET edited_at = (
                SELECT MAX(t) FROM (
                    SELECT MAX(updated_at) AS t FROM profile_roles
                    UNION ALL SELECT MAX(updated_at) FROM profile_bullets
                    UNION ALL SELECT MAX(updated_at) FROM profile_skills
                    UNION ALL SELECT MAX(updated_at) FROM profile_education
                    UNION ALL SELECT MAX(updated_at) FROM profile_answers
                )
            ) WHERE id = 1
            """
        )
    db.commit()

    app_cols = {r[1] for r in db.execute('PRAGMA table_info(applications)')}
    if 'queued_at' not in app_cols:
        db.execute('ALTER TABLE applications ADD COLUMN queued_at INTEGER')
    if 'queue_error' not in app_cols:
        db.execute('ALTER TABLE applications ADD COLUMN queue_error TEXT')
    if 'cover_letter_required' not in app_cols:
        db.execute('ALTER TABLE applications ADD COLUMN cover_letter_required INTEGER NOT NULL DEFAULT 0')
    db.commit()

    resume_cols = {r[1] for r in db.execute('PRAGMA table_info(resume_versions)')}
    if 'review' not in resume_cols:
        db.execute('ALTER TABLE resume_versions ADD COLUMN review TEXT')
        db.commit()

    # The profile is read on every tailoring call and edited field by field, so
    # it is far simpler for it to always exist than for every caller to handle
    # its absence. INSERT OR IGNORE keeps that idempotent.
    now = int(time.time())
    db.execute(
        'INSERT OR IGNORE INTO job_profile (id, created_at, updated_at) VALUES (1, ?, ?)',
        (now, now),
    )
    # Older applications predate event history. Preserve their current known
    # stage with an explicitly approximate migration event rather than making
    # them disappear from conversion counts.
    db.execute(
        """INSERT INTO application_status_events
           (id, application_id, status, source, occurred_at)
           SELECT lower(hex(randomblob(16))), a.id, a.status, 'migration',
                  COALESCE(a.closed_at, a.applied_at, a.updated_at, a.created_at)
           FROM applications a
           WHERE NOT EXISTS (SELECT 1 FROM application_status_events e
                             WHERE e.application_id=a.id)"""
    )
    db.commit()


def _ensure_job_triage_columns(db: sqlite3.Connection) -> None:
    """Where the feed triage verdict lives.

    The board adapters pull every open posting on a board, so the feed has
    always been a whole job board with a sort applied. `backend/jobs/triage.py`
    and `backend/ai/job_triage.py` decide what is worth showing; these columns
    are where that decision is cached, which is the whole reason a model can
    afford to make it — a posting is judged once, not on every sync.

    `triage_state` carries no CHECK constraint. SQLite cannot ALTER one in, and
    rebuilding the table for it would be the same bad trade that made
    `queued_at` a column rather than a tenth `applications.status`. The states
    are 'pending' | 'kept' | 'rejected' | 'error', enforced by the one module
    that writes them.

    Existing rows default to 'pending', which is correct: they have never been
    triaged, and the feed shows pending rows exactly as it does today. That is
    what keeps this migration from emptying the feed of a user who never turns
    the model on.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(jobs)')}
    if 'triage_state' not in cols:
        db.execute("ALTER TABLE jobs ADD COLUMN triage_state TEXT NOT NULL DEFAULT 'pending'")
    if 'triage_reason' not in cols:
        db.execute("ALTER TABLE jobs ADD COLUMN triage_reason TEXT NOT NULL DEFAULT ''")
    if 'triage_fit' not in cols:
        db.execute("ALTER TABLE jobs ADD COLUMN triage_fit TEXT NOT NULL DEFAULT ''")
    if 'triage_summary' not in cols:
        db.execute("ALTER TABLE jobs ADD COLUMN triage_summary TEXT NOT NULL DEFAULT ''")
    if 'triage_flags' not in cols:
        db.execute('ALTER TABLE jobs ADD COLUMN triage_flags TEXT')
    if 'triage_at' not in cols:
        db.execute('ALTER TABLE jobs ADD COLUMN triage_at INTEGER')
    if 'triage_error' not in cols:
        db.execute('ALTER TABLE jobs ADD COLUMN triage_error TEXT')
    # The gazetteer key an `inferred` distance was measured to. Without it the
    # reading could not be re-measured when the commute anchor (the current
    # Home) moves, and it would keep the old origin's kilometres forever.
    if 'distance_place' not in cols:
        db.execute("ALTER TABLE jobs ADD COLUMN distance_place TEXT NOT NULL DEFAULT ''")
    db.commit()

    # The worker scans for pending rows on every tick, and the feed filters on
    # state. Both are hot enough on a few thousand postings to want the index.
    db.execute(
        'CREATE INDEX IF NOT EXISTS idx_jobs_triage_state '
        'ON jobs(triage_state) WHERE dismissed = 0'
    )

    settings_cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'job_triage_enabled' not in settings_cols:
        db.execute('ALTER TABLE settings ADD COLUMN job_triage_enabled INTEGER DEFAULT 1')
    db.commit()


def _ensure_job_distance_columns(db: sqlite3.Connection) -> None:
    """Kilometres from the commute anchor, cached beside `match_score`.

    Both are deterministic functions of a posting and the same argument applies
    to both: computing one at sync time is what lets the feed sort the moment a
    200-job sync lands, without a model call and without a second pass.

    `distance_km` is nullable and NULL is load-bearing — it means the gazetteer
    did not recognise the place, which is a different thing from "far away" and
    must never be rendered as a number. Existing rows start NULL and stay that
    way until `sync.recompute_distances` runs, exactly as `match_score` did:
    the feed's default ordering does not consult this column, so a database
    that has not been backfilled reads no differently than it does today.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(jobs)')}
    if 'distance_km' not in cols:
        db.execute('ALTER TABLE jobs ADD COLUMN distance_km REAL')
    if 'distance_precision' not in cols:
        db.execute("ALTER TABLE jobs ADD COLUMN distance_precision TEXT NOT NULL DEFAULT ''")
    # What the *body* says about where the work happens, as distinct from
    # `jobs.remote`, which is the board's own structured field. Deliberately a
    # second column rather than an overwrite: a model correcting an employer's
    # own answer in place would be unauditable, and the two disagreeing is
    # exactly the signal worth keeping ("Remote" that means two days in a
    # Toronto office). '' means nothing has read the body yet.
    if 'work_location' not in cols:
        db.execute("ALTER TABLE jobs ADD COLUMN work_location TEXT NOT NULL DEFAULT ''")
    db.commit()

    # Only the distance sort reads it, and only over the feed's own predicate.
    db.execute(
        'CREATE INDEX IF NOT EXISTS idx_jobs_distance '
        'ON jobs(distance_km) WHERE dismissed = 0'
    )
    db.commit()


def _ensure_job_archive_columns(db: sqlite3.Connection) -> None:
    """When a posting left the user's attention, and when it last came back.

    `archived_at` is set by `backend/jobs/archive.py`'s week-old sweep and by a
    dismissal. It is a timestamp rather than a flag because the Archive tab is
    chronological and its search window is measured from it — `updated_at`
    cannot serve, since a board re-listing the posting bumps it every night.

    `archive_restored_at` is what the sweep measures a restored posting from.
    Without it a restore would be undone on the next tick: the posting is
    still more than a week old by `created_at`.

    Dismissed rows predating the column are backfilled from `created_at`, the
    nearest honest bound — the dismissal itself was never recorded, and
    stamping them with the migration's own time would put every one of them at
    the top of the Archive as if dismissed today.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(jobs)')}
    if 'archived_at' not in cols:
        db.execute('ALTER TABLE jobs ADD COLUMN archived_at INTEGER')
        db.execute('UPDATE jobs SET archived_at=created_at WHERE dismissed=1')
    if 'archive_restored_at' not in cols:
        db.execute('ALTER TABLE jobs ADD COLUMN archive_restored_at INTEGER')
    db.commit()
    db.execute(
        'CREATE INDEX IF NOT EXISTS idx_jobs_archived '
        'ON jobs(archived_at) WHERE archived_at IS NOT NULL'
    )
    db.commit()


def _ensure_workday_board_facets(db: sqlite3.Connection) -> None:
    """Re-derive each Workday board's location facets from its stored URL.

    `workday.parse_board_url` used to keep only host/tenant/site, so a board
    registered as
    `abbott.wd5.myworkdayjobs.com/abbottcareers?Location_Country=a30a87ed…`
    was polled with `appliedFacets: {}` and returned the whole global board —
    which is why boards curated to Canada were producing Mumbai and Taipei
    postings, and why a large board could spend all 200 of its `MAX_POSTINGS`
    before reaching a Canadian row.

    The URL is on the row, so this needs no re-registration and no network: the
    scope the user originally chose is re-read from what they typed. Idempotent
    because it is derived, not accumulated — re-running it recomputes the same
    params. A row whose params already match is left alone so `updated_at` does
    not churn, and a URL that no longer parses is skipped rather than failing
    startup for every other board.
    """
    from backend.jobs.sources import workday

    try:
        rows = db.execute('SELECT id, url, params FROM workday_boards').fetchall()
    except sqlite3.OperationalError:
        return  # Table predates this feature; schema.sql creates it above.

    for row in rows:
        try:
            derived = workday.parse_board_url(row['url'] or '')
        except Exception:
            continue
        if not derived.get('facets') and not derived.get('searchText'):
            continue
        try:
            current = json.loads(row['params'] or '{}')
        except ValueError:
            current = {}
        if not isinstance(current, dict):
            current = {}
        if current.get('facets') == derived.get('facets') and \
                current.get('searchText', '') == derived.get('searchText', ''):
            continue
        db.execute('UPDATE workday_boards SET params=? WHERE id=?',
                   (json.dumps({**current, **derived}), row['id']))
    db.commit()


def _ensure_email_body_html(db: sqlite3.Connection) -> None:
    """Add emails.body_html for mail synced before HTML was kept.

    Left empty rather than backfilled: the HTML is not recoverable from the
    stored text, so filling it would need a re-fetch of every message from
    Gmail. EmailDetail falls back to body_text when this is empty, so old
    mail keeps rendering exactly as it did — it just doesn't gain formatting
    until (and unless) it is re-synced.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(emails)')}
    if 'body_html' not in cols:
        db.execute("ALTER TABLE emails ADD COLUMN body_html TEXT NOT NULL DEFAULT ''")
    db.commit()


def _ensure_provider_message_id(db: sqlite3.Connection) -> None:
    """Rename emails.gmail_id -> provider_message_id: Outlook and generic-IMAP
    accounts write their own native message id (an IMAP UID) into this column
    too, and the Gmail-branded name was actively misleading once this stopped
    being a Gmail-only feature (see backend/email/sync.py, imap_client.py).
    SQLite 3.25+ RENAME COLUMN updates the inline UNIQUE(account_id, gmail_id)
    constraint automatically, so this is a single statement, not a rebuild.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(emails)')}
    if 'gmail_id' in cols and 'provider_message_id' not in cols:
        db.execute('ALTER TABLE emails RENAME COLUMN gmail_id TO provider_message_id')
    db.commit()


def _ensure_provider_outlook_imap(db: sqlite3.Connection) -> None:
    """Widen email_accounts.provider to allow 'outlook' and 'imap', and add
    the IMAP-only columns (host/port/username/password, uid_validity/uid_next
    sync cursor) those providers need.

    SQLite has no ALTER TABLE for CHECK constraints, so this is the
    documented 12-step rebuild procedure rather than a guarded ADD COLUMN
    like every other migration in this file. Detection reads the table's own
    stored DDL (PRAGMA table_info only reports columns, not CHECK clauses) —
    the presence of 'imap' in the CHECK is what proves the rebuild already
    ran. foreign_keys is a no-op inside a transaction, so it must be toggled
    outside BEGIN/COMMIT, and this app runs on one long-lived connection —
    getting that toggle wrong would silently leave FK enforcement off for the
    rest of the process's life, so the ON/OFF calls bracket the whole
    try/finally rather than living inside it.
    """
    row = db.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='email_accounts'"
    ).fetchone()
    if row and row['sql'] and "'imap'" in row['sql']:
        return

    db.execute('PRAGMA foreign_keys=OFF')
    try:
        db.execute('BEGIN')
        db.execute("""
            CREATE TABLE email_accounts_new (
                id TEXT PRIMARY KEY,
                provider TEXT NOT NULL DEFAULT 'gmail'
                    CHECK(provider IN ('gmail','outlook','imap')),
                email_address TEXT NOT NULL,
                access_token TEXT,
                refresh_token TEXT,
                token_expires_at INTEGER,
                scope TEXT,
                history_id TEXT,
                imap_host TEXT,
                imap_port INTEGER,
                imap_username TEXT,
                imap_password TEXT,
                uid_validity INTEGER,
                uid_next INTEGER,
                last_synced_at INTEGER,
                last_sync_error TEXT,
                sync_enabled INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL,
                UNIQUE(provider, email_address)
            )
        """)
        db.execute("""
            INSERT INTO email_accounts_new
                (id, provider, email_address, access_token, refresh_token,
                 token_expires_at, scope, history_id, last_synced_at,
                 last_sync_error, sync_enabled, created_at, updated_at)
            SELECT id, provider, email_address, access_token, refresh_token,
                   token_expires_at, scope, history_id, last_synced_at,
                   last_sync_error, sync_enabled, created_at, updated_at
            FROM email_accounts
        """)
        db.execute('DROP TABLE email_accounts')
        db.execute('ALTER TABLE email_accounts_new RENAME TO email_accounts')
        fk_problems = db.execute('PRAGMA foreign_key_check').fetchall()
        if fk_problems:
            raise RuntimeError(f'email_accounts migration broke FK integrity: {fk_problems}')
        db.execute('COMMIT')
    except Exception:
        db.execute('ROLLBACK')
        raise
    finally:
        db.execute('PRAGMA foreign_keys=ON')


def _ensure_email_connection(db: sqlite3.Connection) -> None:
    """Connection health, importance, and what the agent has been shown.

    `email_brief_since` is stamped once and is what keeps the existing archive
    out of the chat. Marking every old row instead would fire `emails_au` for
    each, rewriting an 800 MB search index at boot.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(email_accounts)')}
    for name in ('auth_error TEXT', 'auth_error_at INTEGER', 'auth_notified_at INTEGER',
                 'connected_at INTEGER', 'refresh_expires_at INTEGER'):
        if name.split()[0] not in cols:
            db.execute(f'ALTER TABLE email_accounts ADD COLUMN {name}')
    cols = {r[1] for r in db.execute('PRAGMA table_info(emails)')}
    for name, ddl in (
        ('importance', "TEXT CHECK(importance IN ('high','normal','low'))"),
        ('importance_reason',
         "TEXT CHECK(importance_reason IN ('job_next_step','personal','security','deadline'))"),
        ('summary', 'TEXT'),
        ('briefed_at', 'INTEGER'),
    ):
        if name not in cols:
            db.execute(f'ALTER TABLE emails ADD COLUMN {name} {ddl}')
    db.execute('CREATE INDEX IF NOT EXISTS idx_emails_importance'
               ' ON emails(received_at DESC) WHERE importance=\'high\'')
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'email_brief_since' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN email_brief_since INTEGER')
    db.execute('UPDATE settings SET email_brief_since=? WHERE email_brief_since IS NULL',
               (int(time.time()),))
    db.commit()


def _ensure_goal_horizons(db: sqlite3.Connection) -> None:
    """Goals grew horizons (overarching / year / quarter / month / week).

    A pre-horizon `goals` table had NOT NULL criteria/reward/target_days, which
    SQLite cannot relax in place, so it is rebuilt from the statement in
    schema.sql itself (one source of truth for the shape). foreign_keys is
    toggled outside the transaction, as in `_ensure_email_imap`, so the DROP
    does not cascade away `goal_days` — the verdicts behind every earned and
    redeemed reward. Each old streak goal is filed under the horizon its length
    fits, over the period its start date falls in.

    The old free-text `settings.briefing_goals` becomes the overarching goal,
    once: the column is cleared after copying, which is the latch.
    """

    from backend.goals.periods import goal_period, horizon_for_days

    cols = {r[1] for r in db.execute('PRAGMA table_info(goals)')}
    if 'horizon' not in cols:
        schema = (Path(__file__).parent / 'schema.sql').read_text()
        ddl = re.search(r'CREATE TABLE IF NOT EXISTS goals \(.*?\n\);', schema, re.S).group(0)
        db.commit()
        db.execute('PRAGMA foreign_keys=OFF')
        try:
            db.execute('BEGIN')
            db.execute(ddl.replace('IF NOT EXISTS goals (', 'goals_new (', 1))
            db.execute(
                'INSERT INTO goals_new (id,title,criteria,reward,start_date,target_days,exercise,'
                'minimum_reps,status,earned_at,redeemed_at,last_checked_at,created_at,updated_at) '
                'SELECT id,title,criteria,reward,start_date,target_days,exercise,minimum_reps,'
                'status,earned_at,redeemed_at,last_checked_at,created_at,updated_at FROM goals')
            for row in db.execute('SELECT id,start_date,target_days FROM goals_new').fetchall():
                horizon = horizon_for_days(row['target_days'])
                start, end = goal_period(horizon, row['start_date'], row['target_days'])
                db.execute('UPDATE goals_new SET horizon=?,period_start=?,period_end=? WHERE id=?',
                           (horizon, start, end, row['id']))
            db.execute('DROP TABLE goals')
            db.execute('ALTER TABLE goals_new RENAME TO goals')
            fk_problems = db.execute('PRAGMA foreign_key_check').fetchall()
            if fk_problems:
                raise RuntimeError(f'goals migration broke FK integrity: {fk_problems}')
            db.execute('COMMIT')
        except Exception:
            db.execute('ROLLBACK')
            raise
        finally:
            db.execute('PRAGMA foreign_keys=ON')
    # Here rather than in schema.sql: on an old database schema.sql runs before
    # the rebuild above, when `horizon` does not exist yet.
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_goals_one_overarching ON goals(horizon) "
               "WHERE horizon='overarching' AND ended_at IS NULL AND status != 'cancelled'")
    db.execute('CREATE INDEX IF NOT EXISTS idx_goals_period ON goals(horizon, period_end)')

    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_entries)')}
    if 'goal_id' not in cols:
        # The entry a goal change left behind. SET NULL, as for idea_id: the
        # journal is the record, and outlives the goal it describes.
        db.execute('ALTER TABLE journal_entries ADD COLUMN goal_id TEXT'
                   ' REFERENCES goals(id) ON DELETE SET NULL')
    db.execute('CREATE INDEX IF NOT EXISTS idx_journal_entries_goal ON journal_entries(goal_id)')

    settings_cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'briefing_goals' in settings_cols:
        row = db.execute('SELECT briefing_goals FROM settings WHERE id=1').fetchone()
        text = ((row['briefing_goals'] if row else None) or '').strip()
        if text:
            has_overarching = db.execute(
                "SELECT 1 FROM goals WHERE horizon='overarching' AND ended_at IS NULL "
                "AND status != 'cancelled'").fetchone()
            if not has_overarching:
                from ulid import ULID

                from backend.day_boundary import day_key_for
                now = int(time.time())
                db.execute(
                    "INSERT INTO goals (id,horizon,title,details,start_date,created_at,updated_at) "
                    "VALUES (?,'overarching',?,?,?,?,?)",
                    (str(ULID()), text.splitlines()[0][:200], text, day_key_for(now), now, now))
            db.execute('UPDATE settings SET briefing_goals=NULL WHERE id=1')
    db.commit()


def _ensure_push_device_columns(db: sqlite3.Connection) -> None:
    """Delivery state and the coach switch on a `push_devices` table that the
    Code tab created first. Existing rows keep `coach` at 0: opening the Code
    page never agreed to reminders."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(push_devices)')}
    for name, ddl in (('platform', "TEXT NOT NULL DEFAULT 'ios'"),
                      ('bundle_id', 'TEXT'),
                      ('app_version', 'TEXT'),
                      ('enabled', 'INTEGER NOT NULL DEFAULT 1'),
                      ('coach', 'INTEGER NOT NULL DEFAULT 0'),
                      ('email', 'INTEGER NOT NULL DEFAULT 0'),
                      ('last_error', 'TEXT'),
                      ('last_sent_at', 'INTEGER'),
                      ('updated_at', 'INTEGER NOT NULL DEFAULT 0')):
        if name not in cols:
            db.execute(f'ALTER TABLE push_devices ADD COLUMN {name} {ddl}')
    db.commit()


def _ensure_coach_columns(db: sqlite3.Connection) -> None:
    """The habit cue and the coach's settings (backend/coach/CLAUDE.md).

    The coach is off until switched on — the spoken task nudge it replaces was
    removed for nagging — so every switch defaults to 0. The tracked behaviours
    default to what the user asked to be reminded of: weight and calories.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(daily_tasks)')}
    if 'cue' not in cols:
        db.execute('ALTER TABLE daily_tasks ADD COLUMN cue TEXT')
    if 'gaming_required' not in cols:
        db.execute('ALTER TABLE daily_tasks ADD COLUMN gaming_required INTEGER NOT NULL DEFAULT 0')
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    for name, definition in (
        ('coach_checkin_enabled', 'INTEGER NOT NULL DEFAULT 0'),
        ('coach_checkin_hour', 'INTEGER NOT NULL DEFAULT 21'),
        ('coach_behaviors', """TEXT NOT NULL DEFAULT '{"weight": true, "calories": true, "habits": true}'"""),
        ('coach_enabled', 'INTEGER NOT NULL DEFAULT 0'),
        ('coach_quiet_start', 'INTEGER NOT NULL DEFAULT 22'),
        ('coach_quiet_end', 'INTEGER NOT NULL DEFAULT 8'),
        ('coach_daily_cap', 'INTEGER NOT NULL DEFAULT 3'),
        ('coach_no_send_rate', 'REAL NOT NULL DEFAULT 0.25'),
    ):
        if name not in cols:
            db.execute(f'ALTER TABLE settings ADD COLUMN {name} {definition}')
    db.commit()


def _ensure_gaming_lock_settings(db: sqlite3.Connection) -> None:
    """The gaming lock's switch, weekdays and process names
    (backend/gaming/lock.py). Off until switched on; NULL lists read as the
    shipped defaults, so a change to those defaults reaches a database that
    never customised them."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    for name, definition in (
        ('gaming_lock_enabled', 'INTEGER NOT NULL DEFAULT 0'),
        ('gaming_lock_days', 'TEXT'),
        ('gaming_lock_patterns', 'TEXT'),
        ('gaming_exercise_enabled', 'INTEGER NOT NULL DEFAULT 1'),
    ):
        if name not in cols:
            db.execute(f'ALTER TABLE settings ADD COLUMN {name} {definition}')
    db.commit()


def _ensure_away_profile_settings(db: sqlite3.Connection) -> None:
    """The away profile's switch and knobs (backend/away/). Off until switched
    on, because it closes windows. `away_model` is the chat alias to run while
    the phone is away from Home; empty leaves the model alone."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    for name, definition in (
        ('away_profile_enabled', 'INTEGER NOT NULL DEFAULT 0'),
        ('away_profile_mode', "TEXT NOT NULL DEFAULT 'auto'"),
        ('away_after_minutes', 'INTEGER NOT NULL DEFAULT 20'),
        ('away_model', "TEXT NOT NULL DEFAULT 'qwen4-away'"),
        ('away_close_apps', 'INTEGER NOT NULL DEFAULT 1'),
    ):
        if name not in cols:
            db.execute(f'ALTER TABLE settings ADD COLUMN {name} {definition}')
    db.commit()
    state = {r[1] for r in db.execute('PRAGMA table_info(away_profile_state)')}
    if state and 'applied_model' not in state:
        db.execute('ALTER TABLE away_profile_state ADD COLUMN applied_model TEXT')
        db.commit()
    if state and 'retry_after' not in state:
        db.execute('ALTER TABLE away_profile_state ADD COLUMN retry_after INTEGER')
        db.commit()


def _ensure_gaming_session(db: sqlite3.Connection) -> None:
    """The gaming session's columns on `gaming_unlocks`, and the `start`
    method beside `review` and `override`. Widening a CHECK means rebuilding
    the table, so that runs only while the stored DDL still lacks 'start'."""
    sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='gaming_unlocks'").fetchone()
    if sql is None:
        return
    if "'start'" not in sql[0]:
        schema = (Path(__file__).parent / 'schema.sql').read_text()
        ddl = re.search(r'CREATE TABLE IF NOT EXISTS gaming_unlocks \(.*?\n\);', schema, re.S).group(0)
        db.commit()
        try:
            db.execute('BEGIN')
            db.execute(ddl.replace('IF NOT EXISTS gaming_unlocks (', 'gaming_unlocks_new (', 1))
            db.execute('INSERT INTO gaming_unlocks_new (id,day,method,reason,rating_at_unlock,work_end,unlocked_at)'
                       ' SELECT id,day,method,reason,rating_at_unlock,work_end,unlocked_at FROM gaming_unlocks')
            db.execute('DROP TABLE gaming_unlocks')
            db.execute('ALTER TABLE gaming_unlocks_new RENAME TO gaming_unlocks')
            db.execute('COMMIT')
        except Exception:
            db.execute('ROLLBACK')
            raise
    cols = {r[1] for r in db.execute('PRAGMA table_info(gaming_unlocks)')}
    for name, definition in (
        ('stop_at', 'TEXT'),
        ('played_seconds', 'INTEGER NOT NULL DEFAULT 0'),
        ('last_played_at', 'INTEGER'),
        ('earned_by', 'TEXT'),
    ):
        if name not in cols:
            db.execute(f'ALTER TABLE gaming_unlocks ADD COLUMN {name} {definition}')
    db.commit()


def _ensure_todo_estimates(db: sqlite3.Connection) -> None:
    """Time estimates on to-dos, chat to-dos and habits, and importance on
    to-dos (backend/ai/todo_assessment.py); plus `habit` as a way to pay for
    game time, which widens gaming_extensions' CHECK and so rebuilds it."""
    columns = {
        'todos': (('est_minutes', 'INTEGER'), ('assessed_text', 'TEXT'), ('assessed_at', 'INTEGER'),
                  ('important', 'INTEGER'), ('assessment_source', 'TEXT')),
        'chat_todos': (('est_minutes', 'INTEGER'), ('assessed_text', 'TEXT'), ('assessed_at', 'INTEGER')),
        'daily_tasks': (('est_minutes', 'INTEGER'), ('assessed_text', 'TEXT'), ('assessed_at', 'INTEGER')),
    }
    for table, wanted in columns.items():
        cols = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
        for name, definition in wanted:
            if name not in cols:
                db.execute(f'ALTER TABLE {table} ADD COLUMN {name} {definition}')
    db.commit()
    sql = db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='gaming_extensions'").fetchone()
    if sql is None or "'habit'" in sql[0]:
        return
    schema = (Path(__file__).parent / 'schema.sql').read_text()
    ddl = re.search(r'CREATE TABLE IF NOT EXISTS gaming_extensions \(.*?\n\);', schema, re.S).group(0)
    try:
        db.execute('BEGIN')
        db.execute(ddl.replace('IF NOT EXISTS gaming_extensions (', 'gaming_extensions_new (', 1))
        db.execute('INSERT INTO gaming_extensions_new SELECT id, day, source_kind, source_id, title, created_at'
                   ' FROM gaming_extensions')
        db.execute('DROP TABLE gaming_extensions')
        db.execute('ALTER TABLE gaming_extensions_new RENAME TO gaming_extensions')
        db.execute('CREATE INDEX IF NOT EXISTS idx_gaming_extensions_day ON gaming_extensions(day)')
        db.execute('COMMIT')
    except Exception:
        db.execute('ROLLBACK')
        raise


def _ensure_gaming_doable(db: sqlite3.Connection) -> None:
    """Which to-dos and habits can't buy game time because they can't be
    finished on demand: `time_bound` as the assistant judged it, `no_gaming` as
    the user's own say over it."""
    for table in ('todos', 'chat_todos', 'daily_tasks'):
        cols = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
        for name in ('time_bound', 'no_gaming'):
            if name not in cols:
                db.execute(f'ALTER TABLE {table} ADD COLUMN {name} INTEGER')
    db.commit()


def _ensure_gaming_skip_steps(db: sqlite3.Connection) -> None:
    """One skip point per step of a day (backend/gaming/skips.py), so two
    accepts landing together cannot both be charged for the same unlock or
    hour. Here rather than in schema.sql because a database that already has
    the table may hold a duplicate, and the index would then fail to build:
    the newer duplicate goes first, which hands that point back."""
    db.execute('DELETE FROM gaming_skips WHERE rowid NOT IN '
               '(SELECT MIN(rowid) FROM gaming_skips GROUP BY day, step)')
    db.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_gaming_skips_step ON gaming_skips(day, step)')
    db.commit()


def _ensure_microsoft_oauth_settings(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'microsoft_oauth_client_id' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN microsoft_oauth_client_id TEXT')
    if 'microsoft_oauth_client_secret' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN microsoft_oauth_client_secret TEXT')
    db.commit()


def _ensure_llm_generation_settings(db: sqlite3.Connection) -> None:
    """Output ceiling for the default (conversational) model — the one the user
    chats with. Thinking lives in the boolean llm_thinking, owned by
    _ensure_llama_server_settings."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'llm_max_tokens' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN llm_max_tokens INTEGER DEFAULT 4096')
    if 'llm_num_ctx' not in cols:
        # Retired: the context window is fixed when llama-server loads the model
        # (ctx-size in llama/presets.ini) and cannot be set per request, so
        # nothing reads this column. It stays only so the migration remains an
        # append-only ALTER — see docs/learnings/local-model-context-budget.md.
        db.execute('ALTER TABLE settings ADD COLUMN llm_num_ctx INTEGER DEFAULT 8192')
    db.commit()


def _ensure_llama_chat_vision(db: sqlite3.Connection) -> None:
    """Whether the *chat* model can be sent an image directly.

    Separate from `llama_vision_model`, which names the model used for one-shot
    captioning — they can now be the same model, but they need not be. This is a
    property of the chat preset: Qwen3.6 35B A3B is a vision-language model (its
    GGUF carries mRoPE's four rope sections and the `image-text-to-text` tag),
    and `[qwen36]` now sets an `mmproj` with `mmproj-offload = false`, so the
    projector sits in RAM rather than in the ~878 MiB of VRAM headroom.

    Defaults to **0** because when the column was added no projector was
    configured and turning it on would have sent images to a model that could
    not decode them. It is safe to tick now; the default stays 0 so an upgrade
    changes no behaviour on its own.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'llama_chat_vision' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN llama_chat_vision INTEGER DEFAULT 0')
    db.commit()


def _ensure_llama_vision_model(db: sqlite3.Connection) -> None:
    """Router alias for image captioning (journal photo attachments). Added
    NULL, meaning captioning is off, because at the time `[qwen36]` carried no
    projector and the only alternative was a separate multi-gigabyte download —
    defaulting this to anything would just produce a button that always errors.
    `[qwen36]` ships an `mmproj` now, and `_repoint_vision_at_qwen36` moves a
    dead alias onto it. See backend/ai/images.py."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'llama_vision_model' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN llama_vision_model TEXT')
        db.commit()


def _ensure_llama_audio_model(db: sqlite3.Connection) -> None:
    """Router alias for non-speech audio description (journal audio/video
    attachments). Left NULL, same reasoning as llama_vision_model, and in
    practice it holds the same value: one any-to-any model covers images and
    audio both, so Settings writes the two columns together. They stay separate
    columns because they gate two independent features. Off by default until
    that preset is downloaded. See backend/ai/audio_description.py."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'llama_audio_model' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN llama_audio_model TEXT')
        db.commit()


# The aliases `llama/presets.ini` used to define and no longer does. Listed
# exactly, not matched as a `gemma4%` prefix: `gemma4-12b-omni` is also a gemma4
# alias and is the one that survives the swap, so a prefix would turn the
# multimodal settings off the first time they were set. Shared by the two
# migrations below so the two lists cannot drift apart.
_RETIRED_ALIASES = (
    'gemma4',
    'gemma4-medium',
    'gemma4-max',
    'gemma4-e4b-audio',
    'gemma4-vision',
)


def _migrate_gemma_aliases_to_qwen36(db: sqlite3.Connection) -> None:
    """Clear the retired `gemma4*` router aliases, exactly once.

    llama/presets.ini no longer defines `gemma4`, `gemma4-medium`, `gemma4-max`
    or `gemma4-e4b-audio` — the chat model is Qwen3.6 35B A3B and everything
    non-text is one CPU-resident `gemma4-12b-omni` preset. Nothing anywhere
    validates a stored alias against the router, so a settings row still naming
    a deleted section would 404 every call: the same failure `_ensure_llama_
    server_settings` refused to carry an Ollama tag into, for the same reason.

    So all four alias columns are nulled, and NULL is the right resting state
    for each:

    - `llama_model` — NULL means "whatever `DEFAULT_MODEL` says", which is now
      `qwen36`. Writing the new alias in instead would pin it, and a user who
      never chose a model should not end up with an explicit choice.
    - `briefing_model` — NULL means "same as the chat model".
    - `llama_vision_model` / `llama_audio_model` — NULL means the feature is
      off, which is correct: gemma-4-12b-it is a separate ~7.4 GB download that
      almost certainly is not on disk when this runs, and both
      `_ensure_llama_*_model` already argue that pointing these at an absent
      model "would just produce a button that always errors". One tick in
      Settings → llama.cpp turns them both back on.

    `llama_vision_model` also gets a *fix* out of this rather than only a
    reset: the value it held was `gemma4-vision`, a preset that never existed
    in presets.ini at all, so photo captioning has been failing at the router
    since the column was added.

    Latched on a marker column the way `_migrate_workout_intensity_to_stars`
    is — its existence is the marker, so this cannot undo a deliberate later
    choice, and a settings table with no row still latches.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'qwen36_aliases_migrated' in cols:
        return
    db.execute(
        'ALTER TABLE settings ADD COLUMN qwen36_aliases_migrated INTEGER NOT NULL DEFAULT 0'
    )
    placeholders = ','.join('?' * len(_RETIRED_ALIASES))
    for col in ('llama_model', 'briefing_model', 'llama_vision_model', 'llama_audio_model'):
        if col in cols:
            db.execute(
                f'UPDATE settings SET {col} = NULL WHERE {col} IN ({placeholders})',
                _RETIRED_ALIASES,
            )
    db.execute('UPDATE settings SET qwen36_aliases_migrated=1')
    db.commit()


def _repoint_vision_at_qwen36(db: sqlite3.Connection) -> None:
    """Move a dead vision alias onto `qwen36`, and clear a dead audio one.

    `_migrate_gemma_aliases_to_qwen36` above was supposed to have nulled these,
    and on this developer's DB it did not: the marker column it latches on is
    present while `llama_vision_model` still reads `gemma4-vision` and
    `llama_audio_model` still reads `gemma4-e4b-audio`. Whatever the sequence
    was — an earlier build of that migration running before
    `_ensure_llama_vision_model` had added the column, so `col in cols` was
    false and only the marker got written — the shape of the bug is the point:
    **a latched migration that did not do its job cannot notice.** So this is a
    second one with its own marker rather than an edit to the first.

    It also does more than reset. `[qwen36]` now carries
    `Qwen3.6-35B-A3B-mmproj-F16.gguf` with `mmproj-offload = false`, so the
    projector lives in RAM and costs the card nothing; `/v1/models` reports the
    alias as `input_modalities: ["text", "image"]`. The weights are already on
    disk and already loaded, which is exactly the condition the first migration
    said was missing when it argued NULL was the right resting state. Captioning
    that has never once worked is worth more turned on than left off.

    `llama_audio_model` gets no such treatment and is nulled: Gemma's projector
    is still the only one reporting `has_audio_encoder`, that model is a
    separate ~7.4 GB download, and pointing audio description at `qwen36` would
    hand it a model that cannot hear.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'vision_repointed_at_qwen36' in cols:
        return
    db.execute(
        'ALTER TABLE settings ADD COLUMN vision_repointed_at_qwen36'
        ' INTEGER NOT NULL DEFAULT 0'
    )
    placeholders = ','.join('?' * len(_RETIRED_ALIASES))
    if 'llama_vision_model' in cols:
        db.execute(
            'UPDATE settings SET llama_vision_model = ? WHERE llama_vision_model IN'
            f' ({placeholders})',
            ('qwen36', *_RETIRED_ALIASES),
        )
    if 'llama_audio_model' in cols:
        db.execute(
            f'UPDATE settings SET llama_audio_model = NULL WHERE llama_audio_model IN'
            f' ({placeholders})',
            _RETIRED_ALIASES,
        )
    db.execute('UPDATE settings SET vision_repointed_at_qwen36=1')
    db.commit()


def _ensure_attachment_description_columns(db: sqlite3.Connection) -> None:
    """Non-speech audio/video description, kept separate from `transcript` —
    see the column comment in schema.sql."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_attachments)')}
    if 'description' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN description TEXT')
    if 'description_status' not in cols:
        db.execute(
            "ALTER TABLE journal_attachments ADD COLUMN description_status"
            " TEXT NOT NULL DEFAULT 'idle'"
        )
    if 'description_error' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN description_error TEXT')
    db.commit()


def _ensure_journal_entry_location(db: sqlite3.Connection) -> None:
    """Where the entry was written — see the column comment in schema.sql.

    Separate from `journal_attachments.latitude`, which is EXIF read off one
    photo: this is the device fix the composer asked for, and it is what a
    text-only or dictated entry has instead.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_entries)')}
    if 'latitude' not in cols:
        db.execute('ALTER TABLE journal_entries ADD COLUMN latitude REAL')
    if 'longitude' not in cols:
        db.execute('ALTER TABLE journal_entries ADD COLUMN longitude REAL')
    # Where the coordinates came from: 'device' (a fix measured at capture) or
    # 'trail' (backend/journal/location.py: the phone's location trail at that
    # moment, for an entry that arrived without one -- the Watch, a standalone
    # recording, a fix gone stale). Rows located before this were all device
    # fixes, so they are labelled once.
    if 'location_source' not in cols:
        db.execute('ALTER TABLE journal_entries ADD COLUMN location_source TEXT')
        db.execute("UPDATE journal_entries SET location_source='device'"
                   ' WHERE latitude IS NOT NULL AND longitude IS NOT NULL')
    db.commit()


def _ensure_journal_attachment_location(db: sqlite3.Connection) -> None:
    """EXIF-derived capture location for image attachments — see the column
    comment in schema.sql."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_attachments)')}
    if 'latitude' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN latitude REAL')
    if 'longitude' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN longitude REAL')
    db.commit()


def _ensure_journal_attachment_exif(db: sqlite3.Connection) -> None:
    """The rest of a photo's EXIF — see the column comment in schema.sql.

    Nothing backfills it: the tags live in the uploaded file, which is still on
    disk, but re-reading every image on startup is minutes of work for metadata
    nobody has asked to see yet. Existing photos read as having none.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_attachments)')}
    if 'exif' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN exif TEXT')
    db.commit()


def _ensure_llama_server_settings(db: sqlite3.Connection) -> None:
    """Move the local-inference settings from Ollama to llama.cpp's llama-server.

    Two shape changes, not just a rename:

    - `ollama_url`/`ollama_model` become `llama_url`/`llama_model`. The port moves
      from 11434 to 8080 and the model name becomes a llama-server *router alias*
      (a section name in llama/presets.ini) rather than an Ollama tag, so the old
      value is deliberately NOT copied forward — 'qwen3.6:35b' is not a valid
      alias and silently keeping it would 404 every call. A NULL model means
      "whatever the router loads by default".
    - `llm_reasoning_effort`/`briefing_reasoning_effort` (Ollama's graded
      none/low/medium/high/max) collapse to booleans, because Gemma 4 has a single
      thinking channel toggled by a chat-template kwarg, with no levels.

      These two migrate *differently*, deliberately. The graded levels are not
      equivalent to Gemma 4's channel: a level bounded how much the old model
      thought, whereas Gemma 4's channel is unbounded, and measured here it costs
      **25s to first token instead of 1.3s** on a trivial prompt. So the
      interactive chat setting resets to off no matter what it was — a user who
      had 'high' did not ask for a 20x latency regression, and Settings makes it
      one click to opt back in. The briefing keeps its old intent, since it runs
      overnight where the tokens are free.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}

    if 'llama_url' not in cols:
        db.execute(
            "ALTER TABLE settings ADD COLUMN llama_url TEXT DEFAULT 'http://localhost:8080'"
        )
    if 'llama_model' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN llama_model TEXT')
    for dead in ('ollama_url', 'ollama_model'):
        if dead in cols:
            db.execute(f'ALTER TABLE settings DROP COLUMN {dead}')

    # briefing_model holds the same kind of value as the retired ollama_model — an
    # Ollama tag like 'qwen3.6:35b' — and survives in its own column, so it has to
    # be cleared on the same grounds: it is not a router alias, and leaving it
    # would 404 every overnight briefing while the interactive chat kept working,
    # which is a miserable thing to debug. NULL means "same as the chat model".
    # Keyed off the presence of the old columns so a user who later picks a real
    # alias keeps it.
    if 'ollama_model' in cols and 'briefing_model' in cols:
        db.execute("UPDATE settings SET briefing_model = NULL"
                   " WHERE briefing_model IS NOT NULL")

    # Graded effort -> boolean. `carry_over` says whether the old intent survives:
    # the briefing's does, the latency-sensitive chat path's does not (see above).
    for old, new, carry_over in (
        ('llm_reasoning_effort', 'llm_thinking', False),
        ('briefing_reasoning_effort', 'briefing_thinking', True),
    ):
        if new in cols:
            continue
        db.execute(f'ALTER TABLE settings ADD COLUMN {new} INTEGER DEFAULT 0')
        if old in cols:
            if carry_over:
                db.execute(
                    f"UPDATE settings SET {new} = CASE"
                    f" WHEN {old} IS NULL OR {old} = 'none' THEN 0 ELSE 1 END"
                )
            db.execute(f'ALTER TABLE settings DROP COLUMN {old}')
    db.commit()


def _ensure_journal_context_prompts(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_entries)')}
    if 'context_prompt_day' not in cols:
        db.execute('ALTER TABLE journal_entries ADD COLUMN context_prompt_day TEXT')
    if 'context_prompt_status' not in cols:
        db.execute("ALTER TABLE journal_entries ADD COLUMN context_prompt_status TEXT NOT NULL DEFAULT 'pending'")
    db.commit()


def _ensure_journal_raw_content(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_entries)')}
    if 'raw_content' not in cols:
        db.execute('ALTER TABLE journal_entries ADD COLUMN raw_content TEXT')
        db.commit()


def _ensure_journal_auto_file(db: sqlite3.Connection) -> None:
    """Whether the phone saved this entry with the Capture tab's Save button
    while it could also have been a meal or a purchase. Such an entry is read
    once its attachments settle and may be moved into the food log or the
    spending ledger (backend/journal/refile.py); 0 for everything else."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_entries)')}
    if 'auto_file' not in cols:
        db.execute('ALTER TABLE journal_entries ADD COLUMN auto_file INTEGER NOT NULL DEFAULT 0')
    db.commit()


def _ensure_journal_idea_id(db: sqlite3.Connection) -> None:
    """Which idea a journal entry was dictated for, if any.

    One tap of Record in the Ideas tab produces two rows — the idea, and a
    journal entry that holds the audio and gets the transcript — and this is the
    link between them. `ON DELETE SET NULL` rather than a cascade: deleting the
    idea must not take the journal entry (or the recording on it) with it, it
    just stops the entry pointing anywhere.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_entries)')}
    if 'idea_id' not in cols:
        db.execute(
            'ALTER TABLE journal_entries ADD COLUMN idea_id TEXT'
            ' REFERENCES ideas(id) ON DELETE SET NULL'
        )
    # Outside the guard: the index is what makes "the entry for this idea" — read
    # on every open of an idea — not a scan of the whole journal.
    db.execute(
        'CREATE INDEX IF NOT EXISTS idx_journal_entries_idea'
        ' ON journal_entries(idea_id)'
    )
    db.commit()


def _ensure_journal_todo_id(db: sqlite3.Connection) -> None:
    """The to-do a journal entry was dictated for, if any: the Watch's To-do
    button, whose one clip becomes both the entry and a to-do under this id
    (`backend/routes/tasks.py`'s `todo_from_entry`). No foreign key: the to-do
    is made only once the transcript lands, and deleting it later must leave
    the entry and its recording alone."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_entries)')}
    if 'todo_id' not in cols:
        db.execute('ALTER TABLE journal_entries ADD COLUMN todo_id TEXT')
    db.commit()


def _ensure_journal_attachment_youtube(db: sqlite3.Connection) -> None:
    """What a `kind='youtube'` attachment needs beyond the media columns.

    The bytes live on the archive drive (backend/journal/archive.py) and arrive
    minutes after the row does, so unlike every other attachment this one has a
    lifecycle of its own — hence `import_status` rather than reusing
    `transcript_status`, which means something else here and is what the
    metadata waiter reads.

    `path` stays NOT NULL and starts as '' — the row exists from the moment the
    link is pasted so the card can show itself downloading.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_attachments)')}
    if 'source_url' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN source_url TEXT')
    if 'duration_seconds' not in cols:
        db.execute(
            'ALTER TABLE journal_attachments ADD COLUMN duration_seconds INTEGER'
        )
    if 'thumb_path' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN thumb_path TEXT')
    if 'import_status' not in cols:
        # 'ready' as the default, so every attachment that predates this — and
        # every one that is not a download — reads as finished rather than as
        # permanently importing.
        db.execute(
            "ALTER TABLE journal_attachments ADD COLUMN import_status TEXT"
            " NOT NULL DEFAULT 'ready'"
        )
    if 'import_error' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN import_error TEXT')
    db.commit()


def _ensure_journal_attachment_capture(db: sqlite3.Connection) -> None:
    """The original capture time and a Live Photo's paired clip.

    `captured_at` is NULL for every row predating it — those were never sent a
    date, and guessing one from created_at would claim a precision they lack.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_attachments)')}
    if 'captured_at' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN captured_at INTEGER')
    if 'motion_path' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN motion_path TEXT')
    if 'motion_mime' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN motion_mime TEXT')
    if 'motion_size' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN motion_size INTEGER')
    db.commit()


def _ensure_journal_attachment_webpage(db: sqlite3.Connection) -> None:
    """The lease a browser holds on a `kind='webpage'` row while it prints it.

    The row is the queue (backend/journal/web_archive.py), so the claim has to
    live on it: a browser that closes mid-page leaves a lease that expires, and
    the next poll — from it or any other — takes the page again.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_attachments)')}
    if 'archive_client' not in cols:
        db.execute('ALTER TABLE journal_attachments ADD COLUMN archive_client TEXT')
    if 'archive_lease_until' not in cols:
        db.execute(
            'ALTER TABLE journal_attachments ADD COLUMN archive_lease_until INTEGER'
        )
    db.commit()


def _ensure_calendar_map_day(db: sqlite3.Connection) -> None:
    """Which day's map an event the location trail created came from. Events
    made before the column are filled from the attendance ledger."""
    if 'map_day' in {r[1] for r in db.execute('PRAGMA table_info(calendar_events)')}:
        return
    db.execute('ALTER TABLE calendar_events ADD COLUMN map_day TEXT')
    db.execute(
        'UPDATE calendar_events SET map_day=(SELECT day_key FROM work_attendance w'
        ' WHERE w.event_id=calendar_events.id AND w.created_event=1)'
    )
    db.commit()


def _ensure_journal_entry_digest(db: sqlite3.Connection) -> None:
    """The nightly per-entry description, and the flag that tells a screenshot
    from a photo.

    `digest` is written by backend/journal/digest.py: one model call per entry
    that reads the body and every attachment's caption/transcript together, so
    the briefing and the life wiki get one account of an entry instead of a
    title over an empty body. `digest_inputs_hash` is what those inputs hashed
    to when it was written; a mismatch is what makes the next pass redo it.

    `is_screenshot` is set by `POST /api/journal/screenshots` on the attachment
    rather than inferred from the entry, because a screenshot run can merge into
    a recording's entry and must still be captioned as a screenshot.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_entries)')}
    if 'digest' not in cols:
        db.execute('ALTER TABLE journal_entries ADD COLUMN digest TEXT')
    if 'digest_inputs_hash' not in cols:
        db.execute('ALTER TABLE journal_entries ADD COLUMN digest_inputs_hash TEXT')
    if 'digested_at' not in cols:
        db.execute('ALTER TABLE journal_entries ADD COLUMN digested_at INTEGER')
    cols = {r[1] for r in db.execute('PRAGMA table_info(journal_attachments)')}
    if 'is_screenshot' not in cols:
        db.execute(
            'ALTER TABLE journal_attachments ADD COLUMN is_screenshot INTEGER NOT NULL DEFAULT 0'
        )
    db.commit()


def _migrate_flashcards_to_learning(db: sqlite3.Connection) -> None:
    # One-time move of legacy SM-2 flashcards into learning_cards; scheduling
    # resets (all due now, fresh FSRS). Dropping the table makes reruns no-ops.
    exists = db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='flashcards'"
    ).fetchone()
    if not exists:
        return
    cols = {r[1] for r in db.execute('PRAGMA table_info(flashcards)')}
    tags_expr = 'tags' if 'tags' in cols else 'NULL'
    now = int(time.time())
    db.execute(
        f"""
        INSERT INTO learning_cards
            (id, question, answer, tags, source_type, source_id,
             state, fsrs_state, due, created_at, updated_at)
        SELECT id, front, back, {tags_expr},
               CASE WHEN source_id IS NOT NULL THEN 'journal' ELSE 'manual' END,
               source_id, 'active', NULL, ?, created_at, ?
        FROM flashcards
        """,
        (now, now),
    )
    db.execute('DROP TABLE flashcards')
    db.execute('DROP INDEX IF EXISTS idx_flashcard_next_review')
    db.commit()


def _ensure_piano_attempt_metrics(db: sqlite3.Connection) -> None:
    """Add Stage 2 performance metrics without replacing existing attempts."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(piano_exercise_attempts)')}
    for name in (
        'onset_accuracy', 'duration_accuracy', 'tempo_stability',
        'velocity_evenness', 'achieved_tempo',
    ):
        if name not in cols:
            db.execute(f'ALTER TABLE piano_exercise_attempts ADD COLUMN {name} REAL')
    db.commit()


def _ensure_practice_recall_columns(db: sqlite3.Connection) -> None:
    # Blind-drill counters on an existing practice_progress row. The two counts
    # default to 0 and the two "last recall" columns stay NULL, which is exactly
    # what modes.next_mode reads as "never asked for this one from memory" — so
    # a pre-existing row keeps its speed history and unlocks blind on the same
    # terms as a fresh one.
    cols = {r[1] for r in db.execute('PRAGMA table_info(practice_progress)')}
    if 'recall_attempts_count' not in cols:
        db.execute(
            'ALTER TABLE practice_progress ADD COLUMN recall_attempts_count INTEGER NOT NULL DEFAULT 0'
        )
    if 'recall_passes' not in cols:
        db.execute(
            'ALTER TABLE practice_progress ADD COLUMN recall_passes INTEGER NOT NULL DEFAULT 0'
        )
    if 'last_recall_passed' not in cols:
        db.execute('ALTER TABLE practice_progress ADD COLUMN last_recall_passed INTEGER')
    if 'last_recall_at' not in cols:
        db.execute('ALTER TABLE practice_progress ADD COLUMN last_recall_at INTEGER')
    db.commit()


def _ensure_writing_project_id(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(conversations)')}
    if 'writing_project_id' not in cols:
        db.execute('ALTER TABLE conversations ADD COLUMN writing_project_id TEXT REFERENCES writing_projects(id)')
        db.commit()


def _ensure_writing_note_pinned(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(writing_context_docs)')}
    if 'pinned' not in cols:
        db.execute('ALTER TABLE writing_context_docs ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0')
        db.commit()


def _ensure_writing_editor_columns(db: sqlite3.Connection) -> None:
    for table, column, definition in (
        ('writing_chapters', 'revision', 'INTEGER NOT NULL DEFAULT 0'),
        ('writing_context_docs', 'revision', 'INTEGER NOT NULL DEFAULT 0'),
        ('writing_projects', 'daily_word_goal', 'INTEGER'),
        # Plain TEXT: a deleted chapter must not block or cascade into its
        # discussions, and backend/writing/discuss.py joins through the chapter.
        ('conversations', 'writing_chapter_id', 'TEXT'),
        # The words highlighted when a discussion was opened from a selection;
        # backend/writing/discuss.py quotes them in the prompt.
        ('conversations', 'writing_passage', 'TEXT'),
    ):
        cols = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
        if column not in cols:
            db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
    db.commit()


def _ensure_writing_overhaul_columns(db: sqlite3.Connection) -> None:
    """The browser canon crawl's resumable state, and a book's Chaos Gacha /
    Celestial Grimoire settings (backend/writing/gacha.py, grimoire.py)."""
    for table, column, definition in (
        ('writing_canon_sources', 'method', "TEXT NOT NULL DEFAULT 'dump'"),
        ('writing_canon_sources', 'crawl_phase', 'TEXT'),
        ('writing_canon_sources', 'crawl_continue', 'TEXT'),
        ('writing_projects', 'gacha_enabled', 'INTEGER NOT NULL DEFAULT 0'),
        ('writing_projects', 'gacha_filters', 'TEXT'),
        ('writing_projects', 'grimoire_enabled', 'INTEGER NOT NULL DEFAULT 0'),
        ('writing_projects', 'grimoire_points_per_1000', 'INTEGER NOT NULL DEFAULT 100'),
        ('writing_projects', 'grimoire_bonus_points', 'INTEGER NOT NULL DEFAULT 0'),
    ):
        cols = {r[1] for r in db.execute(f'PRAGMA table_info({table})')}
        if column not in cols:
            db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
    db.commit()


def _ensure_writing_goal_columns(db: sqlite3.Connection) -> None:
    """The one writing goal (backend/writing/goal.py). The first time, the
    largest per-book word goal becomes it, so an existing goal isn't lost."""
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'writing_goal_unit' in cols:
        return
    db.execute('ALTER TABLE settings ADD COLUMN writing_goal_unit TEXT')
    db.execute('ALTER TABLE settings ADD COLUMN writing_goal_amount INTEGER')
    row = db.execute('SELECT MAX(daily_word_goal) AS goal FROM writing_projects').fetchone()
    if row['goal']:
        db.execute("UPDATE settings SET writing_goal_unit='words', writing_goal_amount=?", (row['goal'],))
    db.commit()


def _reset_stale_canon_imports(db: sqlite3.Connection) -> None:
    """A dump import runs on a daemon thread and dies with the process; a row
    left 'importing' would show a progress bar for work nobody is doing. A
    browser crawl is different: its position is on the row and its pages are
    in the staging file, so it simply resumes when the extension next polls."""
    db.execute(
        "UPDATE writing_canon_sources SET status='error',"
        " error='Import was interrupted by a restart; import the dump again'"
        " WHERE status='importing' AND method != 'browser'"
    )
    db.commit()


def _ensure_journal_screenshot_event_threshold(db: sqlite3.Connection) -> None:
    """Allow a screenshot session to exist before it has a calendar event.

    The first version of screenshot grouping created the event immediately and
    made `calendar_event_id` NOT NULL with a cascading delete. It existed on a
    feature branch long enough for development databases to initialize that
    shape, so changing schema.sql alone would leave those databases unable to
    save their first screenshot. Rebuild the small relationship table while
    preserving any runs already captured.
    """
    info = {
        row[1]: row for row in db.execute(
            'PRAGMA table_info(journal_screenshot_sessions)'
        )
    }
    if not info:
        return
    foreign_keys = db.execute(
        'PRAGMA foreign_key_list(journal_screenshot_sessions)'
    ).fetchall()
    event_fk = next((row for row in foreign_keys if row[3] == 'calendar_event_id'), None)
    if info['calendar_event_id'][3] == 0 and event_fk and event_fk[6] == 'SET NULL':
        return

    db.execute('DROP TRIGGER IF EXISTS close_screenshot_session_on_journal_insert')
    db.execute('DROP TABLE IF EXISTS journal_screenshot_sessions_new')
    db.execute(
        '''CREATE TABLE journal_screenshot_sessions_new (
               entry_id TEXT PRIMARY KEY REFERENCES journal_entries(id) ON DELETE CASCADE,
               calendar_event_id TEXT UNIQUE REFERENCES calendar_events(id) ON DELETE SET NULL,
               is_open INTEGER NOT NULL DEFAULT 1 CHECK(is_open IN (0, 1)),
               first_captured_at INTEGER NOT NULL,
               last_captured_at INTEGER NOT NULL,
               first_local_date TEXT NOT NULL,
               first_local_time TEXT NOT NULL,
               last_local_date TEXT NOT NULL,
               last_local_time TEXT NOT NULL,
               created_at INTEGER NOT NULL,
               updated_at INTEGER NOT NULL
           )'''
    )
    db.execute(
        '''INSERT INTO journal_screenshot_sessions_new(
               entry_id, calendar_event_id, is_open, first_captured_at,
               last_captured_at, first_local_date, first_local_time,
               last_local_date, last_local_time, created_at, updated_at)
           SELECT entry_id, calendar_event_id, is_open, first_captured_at,
               last_captured_at, first_local_date, first_local_time,
               last_local_date, last_local_time, created_at, updated_at
           FROM journal_screenshot_sessions'''
    )
    db.execute('DROP TABLE journal_screenshot_sessions')
    db.execute(
        'ALTER TABLE journal_screenshot_sessions_new RENAME TO journal_screenshot_sessions'
    )
    db.execute(
        'CREATE UNIQUE INDEX idx_one_open_journal_screenshot_session'
        ' ON journal_screenshot_sessions(is_open) WHERE is_open = 1'
    )
    db.execute(
        '''CREATE TRIGGER close_screenshot_session_on_journal_insert
           AFTER INSERT ON journal_entries
           BEGIN
               UPDATE journal_screenshot_sessions
               SET is_open = 0, updated_at = CAST(strftime('%s', 'now') AS INTEGER)
               WHERE is_open = 1 AND entry_id != NEW.id;
           END'''
    )
    db.commit()


def _ensure_conversation_day_key(db: sqlite3.Connection) -> None:
    # day_key groups a conversation to a 4am-anchored local day (YYYY-MM-DD).
    # Left NULL on pre-existing conversations so they stay out of the journal feed.
    cols = {r[1] for r in db.execute('PRAGMA table_info(conversations)')}
    if 'day_key' not in cols:
        db.execute('ALTER TABLE conversations ADD COLUMN day_key TEXT')
        db.commit()


def _ensure_conversation_mode(db: sqlite3.Connection) -> None:
    # 'chat' | 'websearch' — distinguishes the two Chat-tab sub-tabs sharing
    # the same day_key/writing_project_id-scoped conversations. Defaulting to
    # 'chat' backfills every pre-existing row correctly: they were all the
    # regular chat before this column existed.
    cols = {r[1] for r in db.execute('PRAGMA table_info(conversations)')}
    if 'mode' not in cols:
        db.execute("ALTER TABLE conversations ADD COLUMN mode TEXT NOT NULL DEFAULT 'chat'")
        db.commit()


def _ensure_chat_compactions(db: sqlite3.Connection) -> None:
    """Derived summaries for rolling context and New Chat handoffs."""
    db.executescript(
        '''CREATE TABLE IF NOT EXISTS chat_compactions (
               id TEXT PRIMARY KEY,
               conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
               kind TEXT NOT NULL CHECK(kind IN ('rolling','break')),
               source_message_ids TEXT NOT NULL,
               content TEXT,
               status TEXT NOT NULL DEFAULT 'pending'
                   CHECK(status IN ('pending','done','error')),
               carry_context INTEGER NOT NULL DEFAULT 1,
               break_message_id TEXT REFERENCES messages(id) ON DELETE SET NULL,
               error TEXT,
               created_at INTEGER NOT NULL,
               updated_at INTEGER NOT NULL
           );
           CREATE INDEX IF NOT EXISTS idx_chat_compactions_conversation
               ON chat_compactions(conversation_id, created_at DESC);'''
    )
    db.commit()


def _ensure_newspaper_downloads(db: sqlite3.Connection) -> None:
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'newspapers_auto_download' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN newspapers_auto_download INTEGER NOT NULL DEFAULT 0')
    db.execute("UPDATE newspaper_downloads SET status='queued', error='Interrupted; retrying after restart' WHERE status='downloading'")
    db.commit()


def _ensure_newspaper_last_read_at(db: sqlite3.Connection) -> None:
    """When the reader was last in an issue, as opposed to when it arrived.

    Deliberately not backfilled. An issue archived before this column has a
    `created_at` (the downloader's hour) and a markup blob, and the blob is one
    JSON document with no per-stroke time in it -- so there is genuinely no
    record of when it was written on, and inventing one from created_at would
    be the wrong answer stated confidently. NULL is the honest answer, and the
    Journal sorts those to the end of their day (backend/journal_moment.py),
    where the unread ones go too.
    """
    if not db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='newspaper_issues'").fetchone():
        return
    cols = {r[1] for r in db.execute('PRAGMA table_info(newspaper_issues)')}
    if 'last_read_at' not in cols:
        db.execute('ALTER TABLE newspaper_issues ADD COLUMN last_read_at INTEGER')
        db.commit()


def _ensure_torrent_settings(db: sqlite3.Connection) -> None:
    """How to reach the torrent client and the VPN container beside it.

    Both default to loopback, which is where torrent/docker-compose.yml
    publishes them — deliberately 127.0.0.1 and not 0.0.0.0, so the qBittorrent
    WebUI is not sitting unauthenticated on the LAN and on tailscale0 next to a
    Lunaschal that requires a password. Everything remote reaches it through
    Lunaschal's own auth.

    The credentials here are qBittorrent's WebUI login, not ProtonVPN's. The
    WireGuard key never enters this database — it lives in a gitignored
    torrent/.env beside the compose file that consumes it.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'torrent_client_url' not in cols:
        db.execute(
            "ALTER TABLE settings ADD COLUMN torrent_client_url TEXT DEFAULT 'http://127.0.0.1:8081'"
        )
    if 'torrent_username' not in cols:
        db.execute("ALTER TABLE settings ADD COLUMN torrent_username TEXT DEFAULT ''")
    if 'torrent_password' not in cols:
        db.execute("ALTER TABLE settings ADD COLUMN torrent_password TEXT DEFAULT ''")
    if 'torrent_vpn_url' not in cols:
        db.execute(
            "ALTER TABLE settings ADD COLUMN torrent_vpn_url TEXT DEFAULT 'http://127.0.0.1:8000'"
        )
    if 'torrent_require_vpn' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN torrent_require_vpn INTEGER DEFAULT 1')
    # 0 is "keep forever" — see the note on torrents.retention_days.
    if 'torrent_default_retention_days' not in cols:
        db.execute(
            'ALTER TABLE settings ADD COLUMN torrent_default_retention_days INTEGER DEFAULT 0'
        )
    if 'torrent_default_ratio_limit' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN torrent_default_ratio_limit REAL')
    if 'torrent_default_seeding_minutes' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN torrent_default_seeding_minutes INTEGER')

    # The column first shipped defaulting to :8080, which can never work here —
    # llama-server owns that port (backend/ai/provider.py defaults llama_url to
    # it), so Docker refuses to publish the WebUI there and the whole stack
    # fails to start. Repoint a row still carrying that exact value; anything
    # the user has since chosen deliberately is left alone, so this is a no-op
    # after it has run once.
    db.execute(
        "UPDATE settings SET torrent_client_url='http://127.0.0.1:8081'"
        " WHERE torrent_client_url='http://127.0.0.1:8080'"
    )
    db.commit()


def _ensure_websearch_settings(db: sqlite3.Connection) -> None:
    """The retired web-search tab's own search-provider columns.

    The tab is gone — searching is now something the chat delegate decides to
    do, through the same backend/research/web.py the Ideas agent uses, so there
    is one search provider for the whole app and one place in Settings to
    configure it. These columns are kept (dropping one in SQLite means
    rebuilding the table, and an unread column costs nothing) and their values
    are folded into the research ones once, below.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    if 'websearch_search_provider' not in cols:
        db.execute("ALTER TABLE settings ADD COLUMN websearch_search_provider TEXT DEFAULT ''")
    if 'websearch_search_key' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN websearch_search_key TEXT')
    if 'websearch_searxng_url' not in cols:
        db.execute('ALTER TABLE settings ADD COLUMN websearch_searxng_url TEXT')
    db.commit()


# '' | 'brave' | 'searxng'. Duplicated from backend/research/web.py rather than
# imported: connection.py is imported by everything, and reaching into the
# research package from a migration is a cycle waiting to happen. web.py's
# SEARCH_PROVIDERS is the one the app reads; keep the two in step.
_KNOWN_SEARCH_PROVIDERS = ('', 'brave', 'searxng')


def _clear_retired_search_provider(db: sqlite3.Connection) -> None:
    """Blank a provider name nothing implements any more.

    'tavily' was removed with no migration, so a row still naming it falls off
    `web.web_search`'s if-chain: `is_search_configured()` answers False and
    every web search in the app is dead, while Settings' <select> has no
    matching <option> and renders blank — which reads as "None", i.e. as a
    setting the user chose. Blanking it makes the panel tell the truth.

    **The key goes with it.** A key stored against a retired provider is a key
    for that provider — there is no path that makes it valid again, since the
    retired name is not an <option> and cannot be re-selected. Left behind, it
    keeps `hasResearchSearchKey` true, so picking Brave shows "•••••• (saved)"
    over a Tavily key and every search fails on a credential the panel claims
    is fine. That is the same silent disagreement between Settings and the app
    that this migration exists to end.

    Idempotent by construction: after the UPDATE nothing matches the WHERE, so
    no version flag is needed.
    """
    cols = {r[1] for r in db.execute('PRAGMA table_info(settings)')}
    placeholders = ','.join('?' * len(_KNOWN_SEARCH_PROVIDERS))
    changed = False
    for column, key_column in (
        ('research_search_provider', 'research_search_key'),
        ('websearch_search_provider', 'websearch_search_key'),
    ):
        if column not in cols:
            continue
        also_key = f', {key_column}=NULL' if key_column in cols else ''
        cur = db.execute(
            f"UPDATE settings SET {column}=''{also_key}"
            f" WHERE COALESCE({column},'') NOT IN ({placeholders})",
            _KNOWN_SEARCH_PROVIDERS,
        )
        changed = changed or bool(cur.rowcount)
    if changed:
        db.commit()


def _migrate_websearch_search_to_research(db: sqlite3.Connection) -> None:
    """Fold a web-search-tab provider config into the research one, once.

    Someone who only ever configured search under the old Web Search tab would
    otherwise find the delegate unable to search, with a working API key sitting
    in a column nothing reads any more.

    Only fills a *blank* research provider, so a user who configured both keeps
    the one they chose deliberately. Idempotent by construction: after the copy
    the research provider is non-empty, so the guard never fires again — no
    version flag needed.
    """
    row = db.execute(
        'SELECT research_search_provider, websearch_search_provider,'
        ' websearch_search_key, websearch_searxng_url FROM settings LIMIT 1'
    ).fetchone()
    if not row:
        return
    if (row['research_search_provider'] or '').strip():
        return
    provider = (row['websearch_search_provider'] or '').strip()
    if not provider:
        return
    db.execute(
        'UPDATE settings SET research_search_provider=?, research_search_key=?,'
        ' research_searxng_url=?',
        (provider, row['websearch_search_key'], row['websearch_searxng_url']),
    )
    db.commit()


def _fts_missing(db: sqlite3.Connection, table: str, triggers: tuple[str, ...]) -> bool:
    """True when the FTS table or any of its sync triggers does not exist yet.

    Call before the `CREATE ... IF NOT EXISTS` statements: whatever is missing
    now is about to be created, and that is the only time the index can be out
    of step with its content table. A brand-new index has to be backfilled, and
    a migration that rebuilt the content table (DROP + RENAME, as the wiki's
    rowid rebuilds do) took the triggers with it, so rows written since may be
    missing from the index. Otherwise the triggers have kept it current.

    The 'rebuild' used to run unconditionally on every boot. For journal or
    recipes that is free; for 2.6 GB of fic chapters and 800 MB of email it was
    ~75 s of every production start and ~750 MB of rewritten index pages in the
    WAL, which is what made the auto-deploy health check time out.
    """
    names = {r[0] for r in db.execute(
        "SELECT name FROM sqlite_master WHERE name IN (%s)" % ','.join('?' * (1 + len(triggers))),
        (table, *triggers),
    ).fetchall()}
    return len(names) < 1 + len(triggers)


def _init_fts(db: sqlite3.Connection) -> None:
    needs_rebuild = _fts_missing(db, 'journal_fts', ('journal_ai', 'journal_ad', 'journal_au'))
    db.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS journal_fts USING fts5(
            id UNINDEXED,
            title,
            content,
            tags,
            content='journal_entries',
            content_rowid='rowid'
        )
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS journal_ai AFTER INSERT ON journal_entries BEGIN
            INSERT INTO journal_fts(rowid, id, title, content, tags)
            VALUES (NEW.rowid, NEW.id, NEW.title, NEW.content, NEW.tags);
        END
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS journal_ad AFTER DELETE ON journal_entries BEGIN
            INSERT INTO journal_fts(journal_fts, rowid, id, title, content, tags)
            VALUES ('delete', OLD.rowid, OLD.id, OLD.title, OLD.content, OLD.tags);
        END
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS journal_au AFTER UPDATE ON journal_entries BEGIN
            INSERT INTO journal_fts(journal_fts, rowid, id, title, content, tags)
            VALUES ('delete', OLD.rowid, OLD.id, OLD.title, OLD.content, OLD.tags);
            INSERT INTO journal_fts(rowid, id, title, content, tags)
            VALUES (NEW.rowid, NEW.id, NEW.title, NEW.content, NEW.tags);
        END
    """)
    if needs_rebuild:
        db.execute("INSERT INTO journal_fts(journal_fts) VALUES('rebuild')")
    db.commit()


def _init_recipes_fts(db: sqlite3.Connection) -> None:
    needs_rebuild = _fts_missing(db, 'recipes_fts', ('recipes_ai', 'recipes_ad', 'recipes_au'))
    db.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS recipes_fts USING fts5(
            id UNINDEXED,
            title,
            content,
            tags,
            content='recipes',
            content_rowid='rowid'
        )
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS recipes_ai AFTER INSERT ON recipes BEGIN
            INSERT INTO recipes_fts(rowid, id, title, content, tags)
            VALUES (NEW.rowid, NEW.id, NEW.title, NEW.content, NEW.tags);
        END
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS recipes_ad AFTER DELETE ON recipes BEGIN
            INSERT INTO recipes_fts(recipes_fts, rowid, id, title, content, tags)
            VALUES ('delete', OLD.rowid, OLD.id, OLD.title, OLD.content, OLD.tags);
        END
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS recipes_au AFTER UPDATE ON recipes BEGIN
            INSERT INTO recipes_fts(recipes_fts, rowid, id, title, content, tags)
            VALUES ('delete', OLD.rowid, OLD.id, OLD.title, OLD.content, OLD.tags);
            INSERT INTO recipes_fts(rowid, id, title, content, tags)
            VALUES (NEW.rowid, NEW.id, NEW.title, NEW.content, NEW.tags);
        END
    """)
    if needs_rebuild:
        db.execute("INSERT INTO recipes_fts(recipes_fts) VALUES('rebuild')")
    db.commit()


def _init_wiki_fts(db: sqlite3.Connection) -> None:
    needs_rebuild = _fts_missing(db, 'wiki_fts', ('wiki_articles_ai', 'wiki_articles_ad', 'wiki_articles_au'))
    db.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS wiki_fts USING fts5(
            id UNINDEXED,
            title,
            summary,
            content,
            tags,
            content='wiki_articles',
            content_rowid='rowid'
        )
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS wiki_articles_ai AFTER INSERT ON wiki_articles BEGIN
            INSERT INTO wiki_fts(rowid, id, title, summary, content, tags)
            VALUES (NEW.rowid, NEW.id, NEW.title, NEW.summary, NEW.content, NEW.tags);
        END
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS wiki_articles_ad AFTER DELETE ON wiki_articles BEGIN
            INSERT INTO wiki_fts(wiki_fts, rowid, id, title, summary, content, tags)
            VALUES ('delete', OLD.rowid, OLD.id, OLD.title, OLD.summary, OLD.content, OLD.tags);
        END
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS wiki_articles_au AFTER UPDATE ON wiki_articles BEGIN
            INSERT INTO wiki_fts(wiki_fts, rowid, id, title, summary, content, tags)
            VALUES ('delete', OLD.rowid, OLD.id, OLD.title, OLD.summary, OLD.content, OLD.tags);
            INSERT INTO wiki_fts(rowid, id, title, summary, content, tags)
            VALUES (NEW.rowid, NEW.id, NEW.title, NEW.summary, NEW.content, NEW.tags);
        END
    """)
    if needs_rebuild:
        db.execute("INSERT INTO wiki_fts(wiki_fts) VALUES('rebuild')")
    db.commit()


def fts_match_query(query: str) -> str:
    """Turn a user's words into an FTS5 MATCH expression: prefix-OR over each.

    One implementation because there were four, and three of them split on
    whitespace rather than on word characters — so a query containing a double
    quote built a malformed MATCH expression and the search raised
    OperationalError instead of returning nothing. `\\w+` drops the quote along
    with the rest of the punctuation, which is the behaviour every caller
    already wanted.

    Returns '' when there is nothing searchable, which every caller reads as
    "no results" rather than running the query.
    """
    words = [w for w in re.findall(r'\w+', query or '') if w]
    if not words:
        return ''
    return ' OR '.join(f'"{w}"*' for w in words)


def search_wiki_fts(query: str, limit: int = 20) -> list[dict]:
    """Prefix-OR search over the wiki, title-weighted.

    bm25 column weights: id, title, summary, content, tags — a title match
    should outrank a passing mention in a body paragraph.
    """
    escaped = fts_match_query(query)
    if not escaped:
        return []
    rows = get_db().execute(
        'SELECT id, bm25(wiki_fts, 0.0, 8.0, 4.0, 1.0, 2.0) AS rank'
        ' FROM wiki_fts WHERE wiki_fts MATCH ? ORDER BY rank LIMIT ?',
        (escaped, limit),
    ).fetchall()
    return [{'id': r['id'], 'rank': r['rank']} for r in rows]


def _init_fanfic_fts(db: sqlite3.Connection) -> None:
    needs_rebuild = _fts_missing(db, 'fic_chapters_fts', ('fic_chapters_ai', 'fic_chapters_ad', 'fic_chapters_au'))
    db.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS fic_chapters_fts USING fts5(
            id UNINDEXED,
            title,
            content_text,
            content='fic_chapters',
            content_rowid='rowid'
        )
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS fic_chapters_ai AFTER INSERT ON fic_chapters BEGIN
            INSERT INTO fic_chapters_fts(rowid, id, title, content_text)
            VALUES (NEW.rowid, NEW.id, NEW.title, NEW.content_text);
        END
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS fic_chapters_ad AFTER DELETE ON fic_chapters BEGIN
            INSERT INTO fic_chapters_fts(fic_chapters_fts, rowid, id, title, content_text)
            VALUES ('delete', OLD.rowid, OLD.id, OLD.title, OLD.content_text);
        END
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS fic_chapters_au AFTER UPDATE ON fic_chapters BEGIN
            INSERT INTO fic_chapters_fts(fic_chapters_fts, rowid, id, title, content_text)
            VALUES ('delete', OLD.rowid, OLD.id, OLD.title, OLD.content_text);
            INSERT INTO fic_chapters_fts(rowid, id, title, content_text)
            VALUES (NEW.rowid, NEW.id, NEW.title, NEW.content_text);
        END
    """)
    if needs_rebuild:
        db.execute("INSERT INTO fic_chapters_fts(fic_chapters_fts) VALUES('rebuild')")
    db.commit()


def _init_emails_fts(db: sqlite3.Connection) -> None:
    needs_rebuild = _fts_missing(db, 'emails_fts', ('emails_ai', 'emails_ad', 'emails_au'))
    db.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS emails_fts USING fts5(
            id UNINDEXED,
            subject,
            body_text,
            sender,
            content='emails',
            content_rowid='rowid'
        )
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS emails_ai AFTER INSERT ON emails BEGIN
            INSERT INTO emails_fts(rowid, id, subject, body_text, sender)
            VALUES (NEW.rowid, NEW.id, NEW.subject, NEW.body_text, NEW.sender);
        END
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS emails_ad AFTER DELETE ON emails BEGIN
            INSERT INTO emails_fts(emails_fts, rowid, id, subject, body_text, sender)
            VALUES ('delete', OLD.rowid, OLD.id, OLD.subject, OLD.body_text, OLD.sender);
        END
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS emails_au AFTER UPDATE ON emails BEGIN
            INSERT INTO emails_fts(emails_fts, rowid, id, subject, body_text, sender)
            VALUES ('delete', OLD.rowid, OLD.id, OLD.subject, OLD.body_text, OLD.sender);
            INSERT INTO emails_fts(rowid, id, subject, body_text, sender)
            VALUES (NEW.rowid, NEW.id, NEW.subject, NEW.body_text, NEW.sender);
        END
    """)
    if needs_rebuild:
        db.execute("INSERT INTO emails_fts(emails_fts) VALUES('rebuild')")
    db.commit()


def _init_messages_fts(db: sqlite3.Connection) -> None:
    """Full-text index over chat transcripts.

    Every other substantial table in the app has had one of these for a while
    -- journal, recipes, wiki, fic chapters, emails -- and `messages` did not,
    which is why the chat agent could not reach a single thing said before the
    current segment. The client only ever sends the conversation since the last
    "New chat" (src/lib/chatSegments.ts), so without this index a question about
    last week had no path to an answer at all.

    Only `content` is indexed. The hit is joined back to `messages` for
    conversation_id/created_at/role anyway, so duplicating those here would buy
    nothing and cost a wider index.

    The 'rebuild' at the end is what backfills every conversation that already
    exists -- the triggers alone would only ever see new messages.
    """
    needs_rebuild = _fts_missing(db, 'messages_fts', ('messages_ai', 'messages_ad', 'messages_au'))
    db.execute("""
        CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
            id UNINDEXED,
            content,
            content='messages',
            content_rowid='rowid'
        )
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
            INSERT INTO messages_fts(rowid, id, content)
            VALUES (NEW.rowid, NEW.id, NEW.content);
        END
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
            INSERT INTO messages_fts(messages_fts, rowid, id, content)
            VALUES ('delete', OLD.rowid, OLD.id, OLD.content);
        END
    """)
    db.execute("""
        CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE ON messages BEGIN
            INSERT INTO messages_fts(messages_fts, rowid, id, content)
            VALUES ('delete', OLD.rowid, OLD.id, OLD.content);
            INSERT INTO messages_fts(rowid, id, content)
            VALUES (NEW.rowid, NEW.id, NEW.content);
        END
    """)
    if needs_rebuild:
        db.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")
    db.commit()


def _drop_vector_tables(db: sqlite3.Connection) -> None:
    """Tear down the retired RAG vector store.

    Journal/recipe semantic search is gone, so nothing reads these. The plain
    tables drop unconditionally; `vec_embeddings` is a vec0 virtual table, and
    SQLite refuses to drop one whose module isn't loaded — so it only goes when
    sqlite-vec is still installed (it isn't a dependency any more). Leaving the
    declaration alone in that case is deliberate: half-dropping a virtual table
    by deleting its shadow tables leaves a wreck nothing can clean up later.

    Idempotent — after the first run there is nothing left to find.

    Note that `learning_cards.answer_embedding` is unrelated and stays; that's
    the Learning duplicate-answer hint, which never used this store.
    """
    existing = {
        r[0] for r in db.execute(
            "SELECT name FROM sqlite_master"
            " WHERE name IN ('embedding_metadata', 'embeddings', 'vec_embeddings')"
        )
    }
    if not existing:
        return
    for table in ('embedding_metadata', 'embeddings'):
        if table in existing:
            db.execute(f'DROP TABLE IF EXISTS {table}')
    if 'vec_embeddings' in existing:
        try:
            import sqlite_vec
            db.enable_load_extension(True)
            sqlite_vec.load(db)
            db.enable_load_extension(False)
            db.execute('DROP TABLE IF EXISTS vec_embeddings')
        except Exception as e:
            print(
                'Left the retired vec_embeddings table in place '
                f'(sqlite-vec unavailable: {e}). '
                'pip install sqlite-vec and restart once to drop it.'
            )
    db.commit()


def search_journal_fts(query: str, limit: int = 50) -> list[dict]:
    db = get_db()
    escaped = fts_match_query(query)
    if not escaped:
        return []
    rows = db.execute(
        'SELECT id, rank FROM journal_fts WHERE journal_fts MATCH ? ORDER BY rank LIMIT ?',
        (escaped, limit),
    ).fetchall()
    return [{'id': r['id'], 'rank': r['rank']} for r in rows]


def search_recipes_fts(query: str, limit: int = 50) -> list[dict]:
    db = get_db()
    escaped = fts_match_query(query)
    if not escaped:
        return []
    rows = db.execute(
        'SELECT id, rank FROM recipes_fts WHERE recipes_fts MATCH ? ORDER BY rank LIMIT ?',
        (escaped, limit),
    ).fetchall()
    return [{'id': r['id'], 'rank': r['rank']} for r in rows]


def search_emails_fts(query: str, limit: int = 50) -> list[dict]:
    db = get_db()
    escaped = fts_match_query(query)
    if not escaped:
        return []
    rows = db.execute(
        'SELECT id, rank FROM emails_fts WHERE emails_fts MATCH ? ORDER BY rank LIMIT ?',
        (escaped, limit),
    ).fetchall()
    return [{'id': r['id'], 'rank': r['rank']} for r in rows]
