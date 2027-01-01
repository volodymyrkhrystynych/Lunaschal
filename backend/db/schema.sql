-- Device sync revisions are monotonic sequence positions, not entity IDs.
-- Source entities keep their ULIDs. NULL payloads are deletion tombstones.
CREATE TABLE IF NOT EXISTS mobile_sync_state (
    id TEXT PRIMARY KEY,
    schema_hash TEXT NOT NULL,
    history_floor INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS mobile_sync_changes (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    collection TEXT NOT NULL,
    record_id TEXT NOT NULL,
    payload TEXT,
    created_at INTEGER NOT NULL DEFAULT (unixepoch())
);
CREATE INDEX IF NOT EXISTS idx_mobile_sync_record
    ON mobile_sync_changes(collection, record_id, sequence);
-- A device's scopes are read by collection and sequence: a delta page, and the
-- status check that asks whether a scope has anything past its cursor.
CREATE INDEX IF NOT EXISTS idx_mobile_sync_collection
    ON mobile_sync_changes(collection, sequence);
-- Operation identity and acknowledgement are committed with the domain write.
CREATE TABLE IF NOT EXISTS mobile_sync_operations (
    id TEXT PRIMARY KEY,
    request_hash TEXT NOT NULL,
    response TEXT NOT NULL,
    status INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

-- One overarching goal plus any number per week/month/quarter/year
-- (backend/goals/CLAUDE.md). A daily criterion + reward is optional; where
-- present its rule is immutable and corrections come from the source records.
-- A goal's history is the journal entries that point at it (journal_entries.goal_id).
-- _ensure_goal_horizons rebuilds pre-horizon tables from this statement.
CREATE TABLE IF NOT EXISTS goals (
    id TEXT PRIMARY KEY,
    horizon TEXT NOT NULL DEFAULT 'week' CHECK(horizon IN ('overarching','year','quarter','month','week')),
    title TEXT NOT NULL,
    details TEXT,
    criteria TEXT,
    reward TEXT,
    start_date TEXT NOT NULL,
    target_days INTEGER CHECK(target_days IS NULL OR target_days BETWEEN 1 AND 366),
    period_start TEXT,
    period_end TEXT,
    exercise TEXT,
    minimum_reps INTEGER,
    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','earned','redeemed','cancelled','needs_review','ended')),
    rating INTEGER CHECK(rating IS NULL OR rating BETWEEN 1 AND 5),
    review TEXT,
    ended_at INTEGER,
    earned_at INTEGER,
    redeemed_at INTEGER,
    last_checked_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS goal_days (
    id TEXT PRIMARY KEY,
    goal_id TEXT NOT NULL REFERENCES goals(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    verdict TEXT NOT NULL CHECK(verdict IN ('met','not_met','uncertain')),
    evidence TEXT NOT NULL DEFAULT '[]',
    error TEXT,
    checked_at INTEGER NOT NULL,
    UNIQUE(goal_id,date)
);

CREATE TABLE IF NOT EXISTS journal_entries (
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    raw_content TEXT,
    context_prompt_day TEXT,
    context_prompt_status TEXT NOT NULL DEFAULT 'pending',
    title TEXT,
    tags TEXT,
    -- Where the entry was written, asked for explicitly by the composer's
    -- location button rather than inferred. This is the *only* location a
    -- camera-captured photo ever has: iOS hands a picture taken through the
    -- browser's camera input over with its GPS EXIF stripped, so an entry
    -- photographed on the spot is unlocated unless the device is asked here.
    -- A photo picked from the library keeps its own EXIF and still wins over
    -- this (backend/routes/journal.py's _entry_coords fallback).
    latitude REAL,
    longitude REAL,
    -- 'device' (that fix) or 'trail': an entry that arrived with no fix of its
    -- own -- from the Watch, a standalone recording, a fix gone stale -- is
    -- placed where the phone's location trail was at that moment
    -- (backend/journal/location.py). The phone, Watch and iPad travel together.
    location_source TEXT,
    -- The weather where and when the entry was written, as JSON
    -- (backend/weather/entry.py). Filled in by a sweep after the entry lands,
    -- so an offline capture uploaded hours later still gets the weather of its
    -- own capture hour. NULL until then, or if it never could be;
    -- weather_checked_at is the last attempt, so a failure retries later.
    weather TEXT,
    weather_checked_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- Audio and photo attachments on a journal entry. The files themselves live
-- under ./data/journal/<attachment_id>/ (backend/journal/storage.py), never as
-- blobs, matching the fanfic/meetings/lifestyle media roots.
CREATE TABLE IF NOT EXISTS journal_attachments (
    id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,          -- 'audio' | 'video' | 'image' | 'file' | 'youtube' | 'webpage'
    -- What the attachment is about, named by the user. Defaults to the uploaded
    -- filename so a list of attachments is never a list of blank rows.
    name TEXT NOT NULL,
    path TEXT NOT NULL,
    mime TEXT,
    size INTEGER,
    position INTEGER NOT NULL DEFAULT 0,
    -- AI-derived text, and never generated on upload: transcription/captioning
    -- is opt-in per attachment. Holds the transcript for audio and the caption
    -- for an image — one column, so the status/polling path is shared.
    transcript TEXT,
    -- 'idle' | 'running' | 'done' | 'error'. Reset to 'idle' at startup for any
    -- row left 'running' by a crash (backend/db/connection.py).
    transcript_status TEXT NOT NULL DEFAULT 'idle',
    transcript_error TEXT,
    -- Non-speech audio/video description ("a dog barking, a door slamming"),
    -- via a separate audio-capable model (backend/ai/audio_description.py) —
    -- kept apart from `transcript` because a spoken recording wants both the
    -- words said AND the ambient sound, not one or the other.
    description TEXT,
    description_status TEXT NOT NULL DEFAULT 'idle',
    description_error TEXT,
    -- EXIF-derived capture location for image attachments (backend/food/exif.py's
    -- extract_photo_meta, same helper the food log uses). NULL when the photo
    -- carries no GPS EXIF, or for non-image attachments.
    latitude REAL,
    longitude REAL,
    -- Everything else the camera wrote, as a JSON object keyed by standard EXIF
    -- tag name (backend/food/exif.py's extract_exif_block) — body, lens,
    -- exposure, orientation, dimensions, and a nested GPS map. NULL for a
    -- non-image attachment, for a photo whose EXIF was stripped, and for every
    -- row predating the column. Deliberately a blob rather than columns: the
    -- set of tags is open-ended and per-vendor, and the app reads it for
    -- display rather than querying it.
    exif TEXT,
    -- The five below are for kind='youtube' only: a video watched and commented
    -- on, downloaded at 720p and kept on the archive drive rather than under
    -- ./data/journal/ (backend/journal/archive.py). Its poster stays on the SSD
    -- at thumb_path, so the card still draws with the drive unplugged.
    source_url TEXT,
    duration_seconds INTEGER,
    thumb_path TEXT,
    -- 'importing' | 'ready' | 'error'. A download arrives minutes after the row
    -- does, which is why this is separate from transcript_status — that one
    -- means "is a model reading this", and the metadata waiter reads it.
    -- Defaults to 'ready' so every attachment that is not a download, and every
    -- row predating this, reads as finished rather than as stuck importing.
    import_status TEXT NOT NULL DEFAULT 'ready',
    import_error TEXT,
    -- When the photo or video was *taken*, as distinct from created_at (when it
    -- was attached). The phone sends it (EXIF DateTimeOriginal with its offset,
    -- or a movie's QuickTime creation date); failing that the server reads it
    -- from the file. NULL means unknown — read it as created_at.
    captured_at INTEGER,
    -- A Live Photo is one image attachment plus the short clip that plays when
    -- it is pressed. The still is `path` (and is what gets captioned); the clip
    -- sits beside it at motion_path. NULL for everything that is not one.
    motion_path TEXT,
    motion_mime TEXT,
    motion_size INTEGER,
    -- kind='webpage' (any other link) reuses source_url/thumb_path/import_* and
    -- is printed to a PDF by the user's own browser, through the extension
    -- (backend/journal/web_archive.py). Its import_status is
    -- 'queued' | 'ready' | 'login_required' | 'error' — 'queued', not
    -- 'importing', because it waits durably for a browser to come by and must
    -- survive the startup reset that fails an interrupted YouTube download.
    -- The row is its own queue: these two are the lease a browser holds while
    -- it prints the page, so a closed tab lets another claim it.
    archive_client TEXT,
    archive_lease_until INTEGER,
    -- Rewrites of the file (cache busting), and the quarter turns the app
    -- applied itself: NULL until judged. backend/photo_orientation.py.
    image_version INTEGER NOT NULL DEFAULT 0,
    auto_rotation INTEGER,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_journal_attachments_entry
    ON journal_attachments(entry_id, position);

-- A voice clip recorded via the STT listener's Journal hotkey, before it
-- becomes an entry. The files live under ./data/journal_drafts/<draft_id>/
-- (backend/journal/voice_drafts.py) — a separate root from journal_attachments
-- above, since a draft has no entry_id yet. Several local STT backends
-- transcribe the same clip in the background; their outputs are cross-checked
-- and polished into one entry by backend/ai/journal.py's merge_voice_draft.
CREATE TABLE IF NOT EXISTS journal_voice_drafts (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL,
    mime TEXT,
    size INTEGER,
    -- 'processing' | 'done' | 'error'. Reset to 'error' at startup for any row
    -- left 'processing' by a crash (backend/db/connection.py) — unlike an idle
    -- attachment transcript, there is no button to re-arm; the user retries
    -- explicitly from the drafts dropdown.
    status TEXT NOT NULL DEFAULT 'processing',
    error TEXT,
    -- JSON array of {backend, text} | {backend, error} — one entry per STT
    -- backend that ran, kept for the drafts dropdown even after promotion to
    -- an entry. Not surfaced as journal_entries.raw_content, which stays a
    -- single plain transcript so the existing manual Polish button keeps
    -- working unmodified.
    candidates TEXT,
    entry_id TEXT REFERENCES journal_entries(id),
    created_at INTEGER NOT NULL,
    completed_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_journal_voice_drafts_status
    ON journal_voice_drafts(status, created_at);

-- User-owned place names. Coordinates are optional; notes can describe an
-- address or aliases even before a GPS fix is available.
CREATE TABLE IF NOT EXISTS saved_places (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    notes TEXT NOT NULL DEFAULT '',
    latitude REAL,
    longitude REAL,
    radius_m INTEGER NOT NULL DEFAULT 150,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- Home and Work as dated roles over saved places (backend/place_roles.py).
-- Half-open 4am-day ranges [started_on, ended_on); ended_on NULL is current.
-- A move is a new place and a new period, so the old one keeps its history;
-- RESTRICT so deleting a place cannot silently erase where the user lived.
CREATE TABLE IF NOT EXISTS place_roles (
    id TEXT PRIMARY KEY,
    role TEXT NOT NULL CHECK (role IN ('home', 'work')),
    place_id TEXT NOT NULL REFERENCES saved_places(id) ON DELETE RESTRICT,
    started_on TEXT NOT NULL,
    ended_on TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_place_roles_role ON place_roles(role, started_on);

CREATE TABLE IF NOT EXISTS calendar_events (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT,
    date TEXT NOT NULL,
    time TEXT,
    end_time TEXT,
    -- Explicitly all-day, as opposed to merely untimed. Both render without a
    -- clock, but only this one says the user meant the whole day — legacy rows
    -- with a NULL time predate the flag and are left as untimed.
    all_day INTEGER NOT NULL DEFAULT 0,
    tags TEXT,
    journal_id TEXT REFERENCES journal_entries(id),
    created_at INTEGER NOT NULL,
    -- Recurrence rule. NULL repeat_freq = a one-off event; `date` is the anchor.
    repeat_freq TEXT,          -- 'daily' | 'weekly' | 'monthly' | 'yearly'
    repeat_interval INTEGER,   -- every N units (default 1)
    repeat_byweekday TEXT,     -- CSV of 0-6, Sunday=0 (matches JS getDay and the UI grid)
    repeat_until TEXT,         -- 'YYYY-MM-DD' inclusive; NULL = forever
    -- Set when a series was split by a "this and future" edit: this row starts
    -- where the referenced one was capped. A breadcrumb only, like
    -- learning_cards.revised_from.
    split_from TEXT REFERENCES calendar_events(id) ON DELETE SET NULL,
    -- AI-assigned category tags (leisure/work/exercise/family/outside/indoors,
    -- backend/ai/calendar.py), JSON array, separate from the free-text `tags`
    -- column above so a user-typed pill can never collide with a classifier
    -- result. classified_at IS NULL = still pending, same idiom as
    -- emails.classified_at.
    category_tags TEXT,
    classified_at INTEGER,
    classification_error TEXT,
    -- Set on an event the location trail created: the 4am day whose map shows
    -- the stay it came from (backend/location/work_calendar.py).
    map_day TEXT
);

-- A clip spoken into an event's description. Transcribed in the background after
-- the upload, then appended to calendar_events.description; a blank title is
-- filled from that text afterwards. The clip stays, as a meal's does.
CREATE TABLE IF NOT EXISTS calendar_recordings (
    id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES calendar_events(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    mime TEXT,
    transcript TEXT,
    transcript_status TEXT NOT NULL DEFAULT 'idle',   -- idle|running|done|error
    transcript_error TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_calendar_recordings_event ON calendar_recordings(event_id);

-- Per-occurrence edits to a recurring series: a template row plus dated
-- exception rows joined at read time (same shape as daily_task_completions).
CREATE TABLE IF NOT EXISTS calendar_event_exceptions (
    id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES calendar_events(id) ON DELETE CASCADE,
    date TEXT NOT NULL,        -- the occurrence date being modified
    action TEXT NOT NULL CHECK(action IN ('skip','move')),
    new_date TEXT,
    new_time TEXT,
    new_end_time TEXT,
    created_at INTEGER NOT NULL,
    UNIQUE(event_id, date)
);

-- The events made from an entry's photos, one per 4am day they were taken on
-- (backend/journal/photo_events.py). `written` is what was last put on the
-- event, so a hand edit is never overwritten; with `calendar_event_id` NULL it
-- marks an event the user deleted, which is not recreated.
CREATE TABLE IF NOT EXISTS journal_photo_events (
    entry_id TEXT NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    calendar_event_id TEXT REFERENCES calendar_events(id) ON DELETE SET NULL,
    written TEXT,
    words_hash TEXT,
    -- Start and end the words state, in minutes past the day's 4am.
    said_start INTEGER,
    said_end INTEGER,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (entry_id, day)
);

CREATE TABLE IF NOT EXISTS calendar_journal_links (
    id TEXT PRIMARY KEY,
    calendar_event_id TEXT NOT NULL REFERENCES calendar_events(id) ON DELETE CASCADE,
    journal_entry_id TEXT NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
    created_at INTEGER NOT NULL
);

-- One run of consecutive global screenshot captures. The row remains after a
-- run closes so an upload retry can converge on the entry and event it already
-- created. A normal journal insert closes the current run; screenshot uploads
-- reuse its entry instead of inserting another one.
CREATE TABLE IF NOT EXISTS journal_screenshot_sessions (
    entry_id TEXT PRIMARY KEY REFERENCES journal_entries(id) ON DELETE CASCADE,
    -- NULL for a one-screenshot run. The event is created only when a second
    -- capture gives it an actual span.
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
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_one_open_journal_screenshot_session
    ON journal_screenshot_sessions(is_open) WHERE is_open = 1;

CREATE TRIGGER IF NOT EXISTS close_screenshot_session_on_journal_insert
AFTER INSERT ON journal_entries
BEGIN
    UPDATE journal_screenshot_sessions
    SET is_open = 0, updated_at = CAST(strftime('%s', 'now') AS INTEGER)
    WHERE is_open = 1 AND entry_id != NEW.id;
END;

-- Manually-set wake/sleep times for a day. A row exists ONLY for a day the user
-- corrected by hand: the times are otherwise derived on read from when they were
-- active (backend/sleep.py), so there is nothing to keep in sync. The two
-- columns are independently nullable, so one end can be manual while the other
-- stays derived. `date` is the 4am-anchored day key (backend/day_boundary.py),
-- not a calendar date -- a 01:30 bedtime belongs to the day that started the
-- previous morning.
CREATE TABLE IF NOT EXISTS sleep_logs (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL UNIQUE,
    wake_at INTEGER,
    sleep_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- Apple Health, copied up by the iPhone app (backend/apple_health/). HealthKit is the
-- source of truth and these are a mirror of it: every row is keyed by the
-- HealthKit object's own UUID, so re-sending a batch is an upsert and a deletion
-- in Health arrives as a deleted UUID. Times are unix seconds as REAL --
-- heart-rate samples are sub-second, and unlike the rest of the schema these
-- are read raw for analysis rather than through row_to_dict's ISO conversion,
-- which is why the columns are *_ts and not *_at.
--
-- `type` is the HealthKit identifier verbatim (HKQuantityTypeIdentifierStepCount,
-- HKCategoryTypeIdentifierSleepAnalysis, ...). A quantity's `value` is in `unit`;
-- a category's `value` is HealthKit's raw enum (sleep: 0 in bed, 1 asleep, 2
-- awake, 3 core, 4 deep, 5 REM) and `unit` is NULL.
CREATE TABLE IF NOT EXISTS health_samples (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('quantity', 'category')),
    start_ts REAL NOT NULL,
    end_ts REAL NOT NULL,
    value REAL,
    unit TEXT,
    source_name TEXT,
    source_bundle TEXT,
    device TEXT,
    metadata TEXT,
    received_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_health_samples_type_start ON health_samples(type, start_ts);

-- Workouts recorded on the Watch (or anything else that writes HKWorkout).
-- Raw Health workouts; backend/apple_health/lifestyle.py projects each into
-- workout_sessions once, linked by health_workout_links. The source stays intact.
CREATE TABLE IF NOT EXISTS health_workouts (
    id TEXT PRIMARY KEY,
    activity_type INTEGER NOT NULL,
    activity_name TEXT NOT NULL,
    start_ts REAL NOT NULL,
    end_ts REAL NOT NULL,
    duration_s REAL NOT NULL,
    energy_kcal REAL,
    distance_m REAL,
    source_name TEXT,
    source_bundle TEXT,
    metadata TEXT,
    received_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_health_workouts_start ON health_workouts(start_ts);

-- Per-day totals of cumulative quantities (steps, exercise minutes, active
-- energy...), computed *on the phone* by HealthKit's statistics query. Summing
-- health_samples instead double-counts: the iPhone and the Watch both record
-- the same walk, and only HealthKit knows how to merge them. `date` is the 4am
-- day key (backend/day_boundary.py), the same day the rest of the app uses.
CREATE TABLE IF NOT EXISTS health_daily (
    date TEXT NOT NULL,
    type TEXT NOT NULL,
    value REAL NOT NULL,
    unit TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (date, type)
);

-- The iPhone's background location trail (backend/location/), uploaded in
-- batches like Health. Keyed by an id the phone minted, so a batch replayed
-- after a lost reply changes nothing -- and a visit, which iOS reports once on
-- arrival and again on departure, is the same row both times. Times are REAL
-- unix seconds read raw (`*_ts`), as in health_samples. `day_key` is the 4am
-- day of the fix, stored because grouping millions of fixes by a computed day
-- is the Journal card's whole query.
CREATE TABLE IF NOT EXISTS location_points (
    id TEXT PRIMARY KEY,
    fix_ts REAL NOT NULL,
    day_key TEXT NOT NULL,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    accuracy_m REAL,
    altitude_m REAL,
    speed_mps REAL,
    kind TEXT NOT NULL,                   -- 'fine' | 'transit' | 'coarse' | 'visit' | 'region'
    departed_ts REAL,                     -- a visit's departure; NULL while still there
    received_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_location_points_day ON location_points(day_key, fix_ts);
-- "Where was the phone at this moment" (weather and meals without their own
-- coordinates, backend/location/lookup.py) searches by time alone.
CREATE INDEX IF NOT EXISTS idx_location_points_ts ON location_points(fix_ts);

-- What the user drew on a day's map (backend/location/drawing.py): a JSON
-- array of strokes whose points are [lat, lon(, pressure)], so the drawing
-- stays on the places it was drawn around however the map is framed.
-- `revision` is the compare-and-set token, as newspaper_issues.revision.
CREATE TABLE IF NOT EXISTS location_drawings (
    day_key TEXT PRIMARY KEY,
    strokes TEXT NOT NULL DEFAULT '[]',
    revision INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL
);

-- What backend/location/work_calendar.py wrote to the calendar for one 4am day
-- of being at work: the occurrence of the recurring work event it moved to the
-- real arrival/departure, or the one-off event it created when none was
-- scheduled. `written_*` is what it last wrote, so a later edit by the user
-- (the stored times no longer match) is noticed and the day is `released`:
-- never touched again.
CREATE TABLE IF NOT EXISTS work_attendance (
    day_key TEXT PRIMARY KEY,
    event_id TEXT REFERENCES calendar_events(id) ON DELETE SET NULL,
    occurrence_date TEXT,           -- set when a recurring occurrence was moved
    created_event INTEGER NOT NULL DEFAULT 0,
    place_name TEXT NOT NULL,
    written_time TEXT,
    written_end_time TEXT,
    released INTEGER NOT NULL DEFAULT 0,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS mcp_servers (
    id TEXT PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    transport TEXT NOT NULL DEFAULT 'stdio' CHECK(transport IN ('stdio','http')),
    command TEXT,
    args TEXT,
    env TEXT,
    url TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS learning_folders (
    id TEXT PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    evidence_provider_id TEXT REFERENCES mcp_servers(id) ON DELETE SET NULL,
    -- Set on a folder the app owns ('review' = For review): it is created at
    -- startup and cannot be renamed or deleted. NULL for the user's own.
    -- Unique through idx_learning_folders_system, which connection.py makes
    -- (ALTER TABLE ADD COLUMN cannot carry UNIQUE for an older database).
    system_key TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS learning_cards (
    id TEXT PRIMARY KEY,
    folder_id TEXT REFERENCES learning_folders(id) ON DELETE SET NULL,
    question TEXT NOT NULL,
    answer TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending' CHECK(state IN ('pending','active','retired')),
    tags TEXT,
    claims TEXT,
    answer_embedding BLOB,
    source_type TEXT,
    source_id TEXT,
    derived_from TEXT REFERENCES learning_cards(id) ON DELETE SET NULL,
    revised_from TEXT REFERENCES learning_cards(id) ON DELETE SET NULL,
    generation_context TEXT,
    fsrs_state TEXT,
    due INTEGER,
    -- 'review' is a card with no back side: the pages of a journal entry the
    -- user wrote (source_type 'journal_review', source_id = the entry), read
    -- and self-rated. backend/learning/review_cards.py.
    kind TEXT NOT NULL DEFAULT 'qa' CHECK(kind IN ('qa','review')),
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_learning_cards_due ON learning_cards(state, due);
CREATE INDEX IF NOT EXISTS idx_learning_cards_folder ON learning_cards(folder_id, state);
-- One review card per entry, so a replayed create cannot make a second.
CREATE UNIQUE INDEX IF NOT EXISTS idx_learning_cards_journal_review
    ON learning_cards(source_id) WHERE source_type = 'journal_review';

-- A review card is the entry's pages; with the entry gone it has nothing to
-- show. A trigger rather than a line in each of journal.py's delete paths.
CREATE TRIGGER IF NOT EXISTS delete_review_card_with_journal_entry
AFTER DELETE ON journal_entries
BEGIN
    DELETE FROM learning_cards
    WHERE source_type = 'journal_review' AND source_id = OLD.id;
END;

CREATE TABLE IF NOT EXISTS learning_reviews (
    id TEXT PRIMARY KEY,
    card_id TEXT NOT NULL REFERENCES learning_cards(id) ON DELETE CASCADE,
    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 4),
    suggested_rating INTEGER,
    user_answer TEXT,
    coverage TEXT,
    answer_mode TEXT CHECK(answer_mode IN ('typed','voice','self')),
    review_log TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_learning_reviews_card ON learning_reviews(card_id, created_at);

-- Answered-but-not-yet-rated cards: the live state of a review session, so
-- leaving the view (or reloading) doesn't make you answer the same cards again.
-- A row is deleted the moment its rating is committed to learning_reviews, so
-- this table only ever holds open attempts — never review history.
CREATE TABLE IF NOT EXISTS learning_attempts (
    id TEXT PRIMARY KEY,
    card_id TEXT NOT NULL UNIQUE REFERENCES learning_cards(id) ON DELETE CASCADE,
    mode TEXT NOT NULL CHECK(mode IN ('answered','skipped')),
    answer TEXT,
    answer_mode TEXT CHECK(answer_mode IN ('typed','voice','self')),
    grade_status TEXT NOT NULL DEFAULT 'pending'
        CHECK(grade_status IN ('pending','done','error','skipped')),
    coverage TEXT,
    suggested_rating INTEGER,
    normalized_answer TEXT,
    -- Speech mode's live toggle state at submit time, not at grade time — a
    -- card answered before the toggle was on never gets a spoken blurb, even
    -- if grading finishes after it's switched on. Re-answering re-stamps it.
    speech_requested INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS learning_revisions (
    id TEXT PRIMARY KEY,
    old_card_id TEXT REFERENCES learning_cards(id) ON DELETE SET NULL,
    new_card_id TEXT NOT NULL REFERENCES learning_cards(id) ON DELETE CASCADE,
    trigger_type TEXT NOT NULL CHECK(trigger_type IN ('manual_edit','web_verification')),
    old_answer TEXT NOT NULL,
    new_answer TEXT NOT NULL,
    diff TEXT,
    is_semantic INTEGER NOT NULL,
    sources TEXT,
    note TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_learning_revisions_new ON learning_revisions(new_card_id);

-- One lesson a coding agent wrote into a daily learnings file (or one pasted
-- by hand), on its way to becoming cards. backend/learning/lessons.py.
--
-- Deduplicated on the lesson's own text, not the file: a daily file is
-- appended to all day, so re-importing it must add only the new sections.
-- A lesson never becomes a card directly — the model first asks whether an
-- existing card already covers it ('covered', with the card and the reason),
-- and only otherwise generates pending cards into the approval queue.
CREATE TABLE IF NOT EXISTS learning_lessons (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL CHECK(source IN ('upload','inbox')),
    source_name TEXT,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    content_hash TEXT NOT NULL UNIQUE,
    folder_id TEXT REFERENCES learning_folders(id) ON DELETE SET NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending','carded','covered','error')),
    covered_by TEXT REFERENCES learning_cards(id) ON DELETE SET NULL,
    reason TEXT,
    card_count INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at INTEGER NOT NULL,
    processed_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_learning_lessons_created ON learning_lessons(created_at);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    title TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL,
    metadata TEXT,
    -- 'streaming' while a background run (backend/delegate/runs.py) is still
    -- generating this reply, so a dropped client connection doesn't lose it.
    status TEXT NOT NULL DEFAULT 'done' CHECK(status IN ('streaming','done','error')),
    error TEXT,
    -- What was actually dictated, before the transcript-correction pass and
    -- before the user edited it in the composer. NULL when the message was
    -- typed. Never overwritten -- the journal_entries raw_content contract.
    raw_content TEXT,
    created_at INTEGER NOT NULL,
    -- When generation actually stopped. `created_at` is stamped when the run
    -- *starts*, which for a local model is minutes before the reply exists --
    -- so a question and its answer both read "7:56 PM" and the label says
    -- nothing. NULL on user messages and on rows predating the column, which
    -- is why the UI falls back to created_at rather than showing a blank.
    finished_at INTEGER
);

-- Derived context summaries. The messages remain the source of truth; these
-- rows only make an older span cheap enough to keep using in a long chat.
CREATE TABLE IF NOT EXISTS chat_compactions (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('rolling','break')),
    source_message_ids TEXT NOT NULL,
    content TEXT,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','done','error')),
    carry_context INTEGER NOT NULL DEFAULT 1,
    break_message_id TEXT REFERENCES messages(id) ON DELETE SET NULL,
    error TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chat_compactions_conversation
    ON chat_compactions(conversation_id, created_at DESC);

-- Photos and voice clips attached to a chat message. The chat model is
-- text-only by default (llama/presets.ini sets mmproj-auto = false on
-- [qwen36]), so `description` -- written by the CPU-only omni model in
-- backend/ai/images.py -- is how a picture actually reaches the conversation.
--
-- A voice clip (`kind='audio'`) reaches it a different way: it is transcribed
-- and the text is appended to the message's own `content`, because the clip
-- *is* the message rather than something attached to one. That is why the
-- transcript gets its own columns instead of reusing `description` -- a
-- transcript pushed through `descriptions_for()` would be handed to the model
-- as though something had looked at a picture.
CREATE TABLE IF NOT EXISTS chat_attachments (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    -- NULL until the message is sent. The photo is uploaded (and reading it
    -- starts) while the user is still dictating, before any message row exists.
    message_id TEXT REFERENCES messages(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    mime TEXT,
    -- 'image' or 'audio'. Defaulted rather than nullable so every row written
    -- before voice clips existed reads as what it is: a photo.
    kind TEXT NOT NULL DEFAULT 'image',
    description TEXT,
    description_status TEXT,
    description_error TEXT,
    -- Audio only. No stale-reset runs over `transcript_status` at startup, and
    -- that is deliberate: this work is an `llm_jobs` row, and
    -- _reset_stale_llm_jobs puts a job that died mid-flight back in the queue --
    -- so 'running' across a restart is the truth. Resetting it to 'idle' (what
    -- food_media does, whose clips share the queue but whose UI has a re-run
    -- button) would claim nothing was coming when something is.
    transcript TEXT,
    transcript_status TEXT,
    transcript_error TEXT,
    -- Where the device was when the photo was attached. A *fallback* for the
    -- photo's own EXIF GPS, which iOS strips whenever an image goes through the
    -- clipboard or a share sheet rather than being handed over as the original
    -- file — exactly the paths this composer supports.
    latitude REAL,
    longitude REAL,
    position INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_chat_attachments_message ON chat_attachments(message_id);
CREATE INDEX IF NOT EXISTS idx_chat_attachments_conversation ON chat_attachments(conversation_id);

-- One free-text document the assistant keeps up to date about the user: proper
-- names speech-to-text keeps mangling, standing preferences, things worth
-- carrying between conversations. Read into every chat system prompt.
CREATE TABLE IF NOT EXISTS user_memory (
    id INTEGER PRIMARY KEY CHECK(id = 1),
    content TEXT NOT NULL DEFAULT '',
    updated_at INTEGER NOT NULL
);

-- Copy-on-write, the wiki_revisions/learning_revisions pattern. `content` is the
-- document as it stood BEFORE the change, which is what Restore puts back. Built
-- when the assistant still wrote here without asking; kept after that was taken
-- away, because an undo history for a document steering every reply is worth
-- having regardless — and because the rows those writes left behind (`source`
-- 'remember'/'revise') still have to render.
CREATE TABLE IF NOT EXISTS user_memory_revisions (
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    source TEXT NOT NULL,
    note TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_user_memory_revisions_created ON user_memory_revisions(created_at DESC);

-- Short standing facts the assistant noticed mid-conversation, via the chat
-- delegate's `remember` tool. Deliberately NOT the user_memory document: that
-- one is the user's own, and an assistant writing into it unasked is the thing
-- that got the original `remember`/`revise_memory` pair removed. This is a
-- staging queue instead — the same shape as chat_todos, small enough to ride in
-- the system prompt while pending, and visible/deletable in Settings, which is
-- what makes an instant write with no confirmation card a fair trade.
--
-- `folded_at`/`article_id` are written by the nightly synthesis pass when an
-- observation has been folded into the life wiki. They stay NULL until that
-- pass exists; a NULL folded_at is simply "still pending".
CREATE TABLE IF NOT EXISTS assistant_observations (
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    -- Where it came from: 'chat' today, room for the voice listener later.
    source TEXT NOT NULL DEFAULT 'chat',
    created_at INTEGER NOT NULL,
    folded_at INTEGER,
    article_id TEXT
);

CREATE INDEX IF NOT EXISTS idx_assistant_observations_pending
    ON assistant_observations(folded_at, created_at);

CREATE TABLE IF NOT EXISTS settings (
    newspapers_auto_download INTEGER NOT NULL DEFAULT 0,
    id INTEGER PRIMARY KEY DEFAULT 1,
    ai_provider TEXT DEFAULT 'openai',
    ai_model TEXT,
    openai_api_key TEXT,
    google_api_key TEXT,
    llama_url TEXT DEFAULT 'http://localhost:8080',
    llama_model TEXT,
    network_code TEXT,
    stt_screenshot_key TEXT,
    stt_backend TEXT,
    tts_backend TEXT,
    whisper_model TEXT,
    stt_device TEXT,
    voice_pipeline_enabled INTEGER DEFAULT 1,
    knowledge_root TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_journal_created ON journal_entries(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_calendar_date ON calendar_events(date);
CREATE INDEX IF NOT EXISTS idx_calendar_exc_event ON calendar_event_exceptions(event_id);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, created_at);
-- backend/sleep.py scans messages by time across every conversation, which the
-- composite index above can't serve (its leading column is the conversation).
CREATE INDEX IF NOT EXISTS idx_messages_created ON messages(created_at);

CREATE TABLE IF NOT EXISTS writing_projects (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    description TEXT,
    -- Words a day the author is aiming for; NULL means no goal.
    daily_word_goal INTEGER,
    -- Chaos Gacha (backend/writing/gacha.py): on/off and the content filters
    -- as a JSON object ({"noNsfw": true, ...}).
    gacha_enabled INTEGER NOT NULL DEFAULT 0,
    gacha_filters TEXT,
    -- Celestial Grimoire (backend/writing/grimoire.py): points earned per
    -- 1000 words of the story as it stands, plus a hand adjustment.
    grimoire_enabled INTEGER NOT NULL DEFAULT 0,
    grimoire_points_per_1000 INTEGER NOT NULL DEFAULT 100,
    grimoire_bonus_points INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS writing_chapters (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES writing_projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0,
    -- Moves with every text or title write; see backend/writing/revisioned.py.
    revision INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS writing_context_docs (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES writing_projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    doc_type TEXT NOT NULL DEFAULT 'note',
    -- Read into every turn of the project's discussions (backend/writing/discuss.py).
    -- Replaced a checkbox set the browser held, which a second client could not see.
    pinned INTEGER NOT NULL DEFAULT 0,
    -- Moves with every text or title write; see backend/writing/revisioned.py.
    revision INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_writing_chapters_project ON writing_chapters(project_id, position);
CREATE INDEX IF NOT EXISTS idx_writing_context_docs_project ON writing_context_docs(project_id);

-- Copy-on-write history for a writing note, the user_memory_revisions pattern:
-- `content`/`title` are the note as it stood BEFORE the change, which is what
-- Restore puts back. `source` is 'edit' (the editor, coalesced per minute),
-- 'accept' (a discussion's proposed update the author confirmed, with the
-- message it came from) or 'restore'.
CREATE TABLE IF NOT EXISTS writing_context_doc_revisions (
    id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL REFERENCES writing_context_docs(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    source TEXT NOT NULL,
    message_id TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_writing_doc_revisions_doc ON writing_context_doc_revisions(doc_id, created_at DESC);

-- The same history for a chapter (backend/writing/chapters.py). 'edit' coalesces
-- over five minutes rather than one, since a chapter is the long document.
CREATE TABLE IF NOT EXISTS writing_chapter_revisions (
    id TEXT PRIMARY KEY,
    chapter_id TEXT NOT NULL REFERENCES writing_chapters(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    source TEXT NOT NULL,
    message_id TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_writing_chapter_revisions_chapter ON writing_chapter_revisions(chapter_id, created_at DESC);

-- Time spent in a chapter or note editor, one row per stretch of writing. The
-- client mints the id and resends the running total (backend/writing/goal.py).
CREATE TABLE IF NOT EXISTS writing_sessions (
    id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    seconds INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_writing_sessions_day ON writing_sessions(day);

-- A photo inside a chapter or note; the text holds `![](photo:<id>)`.
CREATE TABLE IF NOT EXISTS writing_photos (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES writing_projects(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

-- Net words added to a project's chapters per 4am day, across every device.
-- Kept rather than derived because no record of old text survives a save, and
-- signed because a day of cutting really does end below where it started.
CREATE TABLE IF NOT EXISTS writing_daily_words (
    project_id TEXT NOT NULL REFERENCES writing_projects(id) ON DELETE CASCADE,
    day TEXT NOT NULL,
    words INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (project_id, day)
);

-- A canon source: one Fandom (MediaWiki) wiki imported from its XML dump into a
-- docpack-format SQLite file under CANON_ROOT (backend/writing/canon_import.py).
-- Deliberately not a knowledge_docpacks row — those are searched by every chat,
-- and a fandom wiki belongs only to the projects it is linked to.
CREATE TABLE IF NOT EXISTS writing_canon_sources (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    wiki_host TEXT,
    source_url TEXT,
    filename TEXT,
    status TEXT NOT NULL DEFAULT 'importing' CHECK(status IN ('importing', 'ready', 'error')),
    pages INTEGER NOT NULL DEFAULT 0,
    chunks INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    licence TEXT NOT NULL DEFAULT 'CC BY-SA 3.0',
    -- 'dump' (an XML dump, parsed on a thread) or 'browser' (crawled through
    -- the MediaWiki API by the extension, backend/writing/canon_browser.py).
    -- A browser crawl resumes from crawl_phase/crawl_continue after a restart.
    method TEXT NOT NULL DEFAULT 'dump',
    crawl_phase TEXT,
    crawl_continue TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS writing_project_canon (
    project_id TEXT NOT NULL REFERENCES writing_projects(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL REFERENCES writing_canon_sources(id) ON DELETE CASCADE,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (project_id, source_id)
);

-- A book's Celestial Grimoire: the author's own list of what can be rolled,
-- each with a point cost (backend/writing/grimoire.py).
CREATE TABLE IF NOT EXISTS writing_grimoire_entries (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES writing_projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    domain TEXT NOT NULL DEFAULT '',
    cost INTEGER NOT NULL DEFAULT 0,
    description TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_writing_grimoire_entries_project ON writing_grimoire_entries(project_id, position);

-- Everything rolled on a book's Chaos Gacha or Celestial Grimoire. A reroll
-- stamps rerolled_at and points replaced_by at the roll that took its place:
-- the row leaves the kept list (and a grimoire roll's cost stops counting)
-- but stays as history. Name/description/cost are copied, not joined, so an
-- edited or deleted grimoire entry never rewrites what was rolled.
CREATE TABLE IF NOT EXISTS writing_rolls (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES writing_projects(id) ON DELETE CASCADE,
    system TEXT NOT NULL CHECK(system IN ('gacha', 'grimoire')),
    -- gacha: ability|item|familiar|trait|skill; grimoire: the entry's domain
    category TEXT NOT NULL DEFAULT '',
    -- gacha: the ticket the roll was made with ('random' category is recorded
    -- as the category it landed in, with requested_category kept for rerolls)
    tier TEXT,
    requested_category TEXT,
    name TEXT NOT NULL,
    rarity REAL,
    cost INTEGER,
    description TEXT NOT NULL DEFAULT '',
    entry_id TEXT,
    note TEXT NOT NULL DEFAULT '',
    rerolled_at INTEGER,
    replaced_by TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_writing_rolls_project ON writing_rolls(project_id, system, created_at);

CREATE TABLE IF NOT EXISTS daily_tasks (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 1,
    -- The if-then half of a habit: "after coffee" for "weigh in". Optional.
    cue TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    -- How long it takes, in minutes, as the todo.assess job judged it
    -- (backend/ai/todo_assessment.py), and the words it judged.
    est_minutes INTEGER,
    assessed_text TEXT,
    assessed_at INTEGER,
    -- Ticked before games can be unlocked on any day (backend/gaming/lock.py):
    -- an unlock or start card is refused while one of these is open and not
    -- excused. The override still goes round it, at its usual cost.
    gaming_required INTEGER NOT NULL DEFAULT 0,
    -- Can't buy game time because it can't be finished on demand
    -- (backend/gaming/session.py): as todo.assess judged it, and the user's own
    -- say over that, which wins.
    time_bound INTEGER,
    no_gaming INTEGER
);

-- The review of one 4am day (backend/coach/CLAUDE.md). The rating is computed
-- from `items`, never by the model; the model writes only `summary`. A draft is
-- recomputed freely; `final` is set by the morning briefing (or the coach loop
-- when the briefing didn't run) and only an excuse or a bounded override moves
-- it after that.
CREATE TABLE IF NOT EXISTS day_reviews (
    id TEXT PRIMARY KEY,
    day TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','final')),
    score REAL,
    rating INTEGER CHECK(rating IS NULL OR rating BETWEEN 1 AND 5),
    rating_override INTEGER CHECK(rating_override IS NULL OR rating_override BETWEEN 1 AND 5),
    override_reason TEXT,
    items TEXT NOT NULL DEFAULT '[]',
    summary TEXT,
    replan TEXT NOT NULL DEFAULT '[]',
    degraded INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    finalized_at INTEGER
);

-- Why something didn't happen on a day, as the user told the agent. External
-- and one-off reasons excuse the target (it leaves the day's score and freezes
-- a habit's streak); an internal one is kept as an obstacle to plan around.
CREATE TABLE IF NOT EXISTS day_excuses (
    id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    target_kind TEXT NOT NULL CHECK(target_kind IN ('day','habit','weight','calories','goal','todo')),
    target_id TEXT,
    target_title TEXT,
    reason TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('external','one_off','internal')),
    obstacle TEXT,
    message_id TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_day_excuses_day ON day_excuses(day);

-- The day the gaming lock was lifted, and how (backend/gaming/lock.py). One
-- row per 4am day at most; no row on a lock weekday means games are closed.
-- `review` is the end-of-work chat card, stamped with the day's provisional
-- rating; `override` skipped the review, needs a reason, and counts as a
-- missed item in that day's review. `work_end` is when the calendar said work
-- ended ("HH:MM"), kept beside `unlocked_at` so the morning review can show
-- an unlock at two against a workday that ran to five.
-- `start` is a day off's card: no review, just a stop time. `review` and
-- `start` open a session (backend/gaming/session.py) that ends at `stop_at`
-- ("HH:MM" inside the 4am day) or when `played_seconds` — time the enforcer
-- saw a game running — reaches the budget, whichever comes first.
-- `earned_by` is the to-do finished to unlock ({kind,id,title} JSON, or
-- {"waived": true} when none was open).
CREATE TABLE IF NOT EXISTS gaming_unlocks (
    id TEXT PRIMARY KEY,
    day TEXT NOT NULL UNIQUE,
    method TEXT NOT NULL CHECK(method IN ('review','override','start')),
    reason TEXT,
    rating_at_unlock INTEGER,
    work_end TEXT,
    unlocked_at INTEGER NOT NULL,
    stop_at TEXT,
    played_seconds INTEGER NOT NULL DEFAULT 0,
    last_played_at INTEGER,
    earned_by TEXT
);

-- An hour of play bought on a 4am day by finishing a to-do from the list the
-- warning offered (backend/gaming/session.py). `waived` when no to-do was
-- open. One to-do buys one hour: the UNIQUE is what stops a double tap.
CREATE TABLE IF NOT EXISTS gaming_extensions (
    id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    source_kind TEXT NOT NULL CHECK(source_kind IN ('todo','chat_todo','habit','waived')),
    source_id TEXT NOT NULL,
    title TEXT,
    created_at INTEGER NOT NULL,
    UNIQUE(day, source_kind, source_id)
);
CREATE INDEX IF NOT EXISTS idx_gaming_extensions_day ON gaming_extensions(day);

-- The exercise asked for before each step of game time (backend/gaming/
-- exercise.py): step 0 is the unlock, step N the Nth hour bought. `items` is
-- [{name, target}] — three exercises, `name` canonical, `target` total reps.
-- Kept so the next plan can avoid repeating this one and tick the targets up
-- (only from a plan that was `completed_at`). UNIQUE(day, step) is what makes
-- a plan stable once it has been shown.
CREATE TABLE IF NOT EXISTS gaming_exercise_plans (
    id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    step INTEGER NOT NULL,
    items TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    completed_at INTEGER,
    UNIQUE(day, step)
);

-- Sets a gaming card logged for an exercise (backend/gaming/exercise.py
-- set_reps): real rows in workout_sets, listed here so unticking the card
-- removes exactly what it added and never a set logged in the workout log.
CREATE TABLE IF NOT EXISTS gaming_exercise_sets (
    set_id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    step INTEGER NOT NULL,
    name TEXT NOT NULL,
    reps INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gaming_exercise_sets_step ON gaming_exercise_sets(day, step, name);

-- Skip points (backend/gaming/skips.py): one row per step of game time bought
-- without its to-do, exercise or required habits. `week` is the Monday of the
-- 4am day, so a week's use is one indexed count.
CREATE TABLE IF NOT EXISTS gaming_skips (
    id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    week TEXT NOT NULL,
    step INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gaming_skips_day ON gaming_skips(day);

-- Every change the agent made to the weekly skip allowance, with its reason.
-- The allowance of a week is the newest row from that week or before; none
-- means skips.DEFAULT_ALLOWANCE. Never updated, only added to.
CREATE TABLE IF NOT EXISTS gaming_skip_allowances (
    id TEXT PRIMARY KEY,
    week TEXT NOT NULL,
    allowance INTEGER NOT NULL,
    reason TEXT NOT NULL,
    set_at INTEGER NOT NULL
);

-- One row per moment the coach considered a reminder (backend/coach/engine.py):
-- planned for a slot, then sent, held back (the randomized no-send control, or
-- the policy judging a send not worth it) or skipped (already logged, quiet
-- hours, the daily cap, a habit that no longer needs prompting). After its
-- window closes, `reward` is 1 if the thing got done and 0 if not. What the
-- coach has learned is recomputed from these rows every time — nothing else
-- is stored.
CREATE TABLE IF NOT EXISTS coach_decisions (
    id TEXT PRIMARY KEY,
    behavior TEXT NOT NULL,
    day TEXT NOT NULL,
    slot TEXT NOT NULL,
    planned_for INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK(status IN ('planned','sent','held','skipped_logged','skipped_quiet','skipped_cap','skipped_faded')),
    arm TEXT,
    mode TEXT CHECK(mode IS NULL OR mode IN ('control','policy','snooze')),
    context TEXT NOT NULL DEFAULT '{}',
    title TEXT,
    body TEXT,
    message_id TEXT,
    pushed INTEGER NOT NULL DEFAULT 0,
    decided_at INTEGER,
    response TEXT,
    responded_at INTEGER,
    reward REAL,
    excused INTEGER NOT NULL DEFAULT 0,
    resolved_at INTEGER,
    created_at INTEGER NOT NULL,
    UNIQUE(behavior, day, slot)
);
CREATE INDEX IF NOT EXISTS idx_coach_decisions_due ON coach_decisions(status, planned_for);

CREATE TABLE IF NOT EXISTS daily_task_completions (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES daily_tasks(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    UNIQUE(task_id, date)
);

CREATE TABLE IF NOT EXISTS todos (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0,
    completed_at INTEGER,
    list TEXT NOT NULL DEFAULT 'todo',
    notes TEXT,
    due INTEGER,
    repeat_interval INTEGER,
    repeat_unit TEXT,
    priority INTEGER NOT NULL DEFAULT 3,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    -- How long it takes, in minutes, as the todo.assess job judged it
    -- (backend/ai/todo_assessment.py), and the words it judged.
    est_minutes INTEGER,
    assessed_text TEXT,
    assessed_at INTEGER,
    -- Whether it matters at all: 1/0, NULL until judged. Only important
    -- to-dos are offered for game time (backend/gaming/session.py).
    important INTEGER,
    -- 'ai', or 'user' once set by hand, which is never re-estimated.
    assessment_source TEXT,
    -- Can't buy game time because it can't be finished on demand
    -- (backend/gaming/session.py): as todo.assess judged it, and the user's own
    -- say over that, which wins.
    time_bound INTEGER,
    no_gaming INTEGER
);

-- A to-do that was spoken (POST /api/tasks/todos/recordings). `id` is the
-- phone's, and it is also the id of the to-do the clip becomes, so a replayed
-- upload and a replayed job both land on one row. The clip is held under
-- TODOS_ROOT until the `todo.transcribe_recording` job has made the to-do, then
-- deleted (`path` NULL). 'pending' needs no startup reset: the llm_jobs row
-- that will finish it survives a restart. 'error' keeps the clip so nothing
-- that was said is lost, and is shown on the phone until dismissed.
CREATE TABLE IF NOT EXISTS todo_recordings (
    id TEXT PRIMARY KEY,
    path TEXT,
    mime TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    error TEXT,
    transcript TEXT,
    captured_at INTEGER,
    created_at INTEGER NOT NULL
);

-- Append-only log of task lifecycle events (completions, deletions) surfaced as
-- small notifications in the Journal feed. `title` is a snapshot so a deleted
-- task's event survives; `ref_id` links back to the todo/daily-task so an
-- un-complete can retract its matching completion event.
CREATE TABLE IF NOT EXISTS task_events (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    ref_id TEXT,
    task_list TEXT,
    detail TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_task_events_created ON task_events(created_at);

-- Day-scoped, ephemeral to-dos shown in the Chat tab's bar above the input
-- box. Both the nightly briefing (backend/briefing_job.py) and the chat
-- delegate's `add_todos` tool write here directly and instantly, with no
-- accept step. `day_key` scopes "today" the same way backend/day_boundary.py's
-- day_key_for() scopes the daily chat conversation — a new day is just a
-- fresh query, nothing here is purged. "Send to permanent" moves a row into
-- `todos` (backend/routes/tasks.py's promote_chat_todo) and deletes it here.
CREATE TABLE IF NOT EXISTS chat_todos (
    id TEXT PRIMARY KEY,
    day_key TEXT NOT NULL,
    title TEXT NOT NULL,
    notes TEXT,
    due INTEGER,
    priority INTEGER NOT NULL DEFAULT 3,
    done INTEGER NOT NULL DEFAULT 0,
    completed_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    -- What this bar row stands for, so ticking one ticks the other
    -- (backend/day_plan.py): 'todo' / 'daily' name the row it restates,
    -- 'goal' the goal it moves forward, 'journal' the entry it was heard in.
    -- NULL for an item that exists only in the bar.
    source_type TEXT,
    source_id TEXT,
    -- One line on why it was suggested, shown under the title.
    reason TEXT,
    -- A linked repeating to-do's due date before this row's tick moved it on,
    -- so unticking can put that occurrence back.
    source_prev_due INTEGER,
    -- How long it takes, in minutes, as the todo.assess job judged it
    -- (backend/ai/todo_assessment.py), and the words it judged.
    est_minutes INTEGER,
    assessed_text TEXT,
    assessed_at INTEGER,
    -- Can't buy game time because it can't be finished on demand
    -- (backend/gaming/session.py): as todo.assess judged it, and the user's own
    -- say over that, which wins.
    time_bound INTEGER,
    no_gaming INTEGER
);

CREATE INDEX IF NOT EXISTS idx_chat_todos_day_key ON chat_todos(day_key);

-- What became of each thing the day plan suggested, keyed by what it is
-- rather than by bar row (backend/day_plan.py's suggestion_key), so an item the
-- user keeps leaving undone cools off instead of returning every morning.
-- `last_judged_day` makes the nightly tally idempotent.
CREATE TABLE IF NOT EXISTS chat_todo_suggestions (
    item_key TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    last_judged_day TEXT,
    ignored_streak INTEGER NOT NULL DEFAULT 0,
    total_ignored INTEGER NOT NULL DEFAULT 0,
    -- Day key before which it is not suggested again.
    snoozed_until TEXT,
    dismissed_at INTEGER,
    -- When the "keep it or let it go" card was last staged for it; cleared
    -- when the streak resets, so a later run of skips can ask again.
    asked_at INTEGER,
    -- Set when the user let it go: never suggested again.
    dropped_at INTEGER,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS curated_tags (
    id TEXT PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS journal_entry_curated_tags (
    entry_id TEXT NOT NULL,
    tag_id TEXT NOT NULL,
    PRIMARY KEY(entry_id, tag_id),
    FOREIGN KEY(entry_id) REFERENCES journal_entries(id) ON DELETE CASCADE,
    FOREIGN KEY(tag_id) REFERENCES curated_tags(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_ject_tag ON journal_entry_curated_tags(tag_id);

CREATE TABLE IF NOT EXISTS recipes (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    tags TEXT,
    source_url TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_recipes_created ON recipes(created_at DESC);

CREATE TABLE IF NOT EXISTS recipe_media (
    id TEXT PRIMARY KEY,
    recipe_id TEXT NOT NULL REFERENCES recipes(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,                   -- 'image' | 'video'
    path TEXT NOT NULL,
    mime TEXT,
    position INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_recipe_media_recipe ON recipe_media(recipe_id);

-- A journal entry moved into the food log or the spending ledger by
-- auto-filing (backend/journal/refile.py), under the same id. The journal row
-- is gone; this is what lets a replayed upload from the phone, still addressed
-- to the journal entry, be answered rather than recreate it.
CREATE TABLE IF NOT EXISTS journal_refiles (
    entry_id TEXT PRIMARY KEY,
    target_collection TEXT NOT NULL CHECK (target_collection IN ('food_entries', 'spending_logs')),
    refiled_at INTEGER NOT NULL
);

-- Food log: what was eaten, where, whether it was good, plus photos/videos.
-- Shown in both the Food tab and the Journal feed; stored once here.
CREATE TABLE IF NOT EXISTS food_entries (
    id TEXT PRIMARY KEY,
    raw_content TEXT,                     -- exactly as typed/spoken
    dish TEXT,                            -- AI-extracted or manual
    place TEXT,
    notes TEXT,                           -- cleaned commentary
    generated_notes TEXT,                 -- last AI version; manual edits win
    rating INTEGER,                       -- 1..5, nullable
    tags TEXT,                            -- JSON array (see backend/tags.py)
    recipe_id TEXT REFERENCES recipes(id) ON DELETE SET NULL,
    latitude REAL,                        -- device GPS captured at log time
    longitude REAL,
    weather TEXT,                         -- JSON snapshot, as journal_entries.weather
    weather_checked_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_food_entries_created ON food_entries(created_at DESC);

CREATE TABLE IF NOT EXISTS food_media (
    id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL REFERENCES food_entries(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,                   -- 'image' | 'video' | 'audio'
    path TEXT NOT NULL,
    mime TEXT,
    position INTEGER NOT NULL DEFAULT 0,
    -- Audio only: what was said over the plate. Transcribed in the background
    -- after the upload, then appended to food_entries.raw_content so the
    -- existing structuring pass reads it like anything typed. The clip stays —
    -- it is media of the meal, the same as the photograph.
    transcript TEXT,
    transcript_status TEXT NOT NULL DEFAULT 'idle',   -- idle|running|done|error
    transcript_error TEXT,
    description TEXT,
    description_status TEXT NOT NULL DEFAULT 'idle',
    description_error TEXT,
    -- Rewrites of the file (cache busting), and the quarter turns the app
    -- applied itself: NULL until judged. backend/photo_orientation.py.
    image_version INTEGER NOT NULL DEFAULT 0,
    auto_rotation INTEGER,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_food_media_entry ON food_media(entry_id);

CREATE TABLE IF NOT EXISTS transcriptions (
    id TEXT PRIMARY KEY,
    text TEXT NOT NULL,
    source TEXT NOT NULL,
    app TEXT,
    detail TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_transcriptions_created ON transcriptions(created_at DESC);

CREATE TABLE IF NOT EXISTS fics (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    author TEXT,
    source_type TEXT NOT NULL CHECK(source_type IN ('xenforo','epub','docx','pdf','fanfiction','ao3','patreon')),
    source_favorited_at INTEGER,
    source_followed_at INTEGER,
    -- When the source site last said this story no longer exists (FF.net's
    -- "Story Not Found"). A collection rescan does not requeue it; a manual
    -- Update still can, and a successful download clears it.
    source_missing_at INTEGER,
    source_url TEXT,
    site TEXT,
    thread_id TEXT,
    description TEXT,
    cover_path TEXT,
    word_count INTEGER NOT NULL DEFAULT 0,
    chapter_count INTEGER NOT NULL DEFAULT 0,
    download_status TEXT NOT NULL DEFAULT 'complete'
        CHECK(download_status IN ('downloading','complete','error')),
    download_error TEXT,
    update_pending INTEGER NOT NULL DEFAULT 0,
    deep_pending INTEGER NOT NULL DEFAULT 0,
    last_read_chapter_id TEXT,
    last_checked_at INTEGER,
    rating INTEGER CHECK(rating BETWEEN 1 AND 5),
    review TEXT,
    -- Where the user has put this fic: dropped/finished are the archive and
    -- leave the default library list. shelved_at is when it last moved.
    shelf TEXT NOT NULL DEFAULT 'reading'
        CHECK(shelf IN ('to_read','reading','paused','finished','dropped')),
    shelved_at INTEGER,
    last_opened_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_fics_site_thread ON fics(site, thread_id)
    WHERE thread_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_fics_created ON fics(created_at DESC);

CREATE TABLE IF NOT EXISTS fic_chapters (
    id TEXT PRIMARY KEY,
    fic_id TEXT NOT NULL REFERENCES fics(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    title TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'threadmarks',
    content_html TEXT NOT NULL,
    content_text TEXT NOT NULL,
    -- The forum post as served (images already rewritten), before
    -- normalizing and sanitizing; NULL for uploads. Lets a sanitizer change
    -- reach stored chapters without a re-download (fanfic.restyle).
    source_html TEXT,
    source_url TEXT,
    source_post_id TEXT,
    word_count INTEGER NOT NULL DEFAULT 0,
    posted_at INTEGER,
    edited_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL DEFAULT (unixepoch()),
    UNIQUE(fic_id, source_post_id)
);

CREATE INDEX IF NOT EXISTS idx_fic_chapters_fic ON fic_chapters(fic_id, category, position);

CREATE TABLE IF NOT EXISTS journal_entry_fic_refs (
    id TEXT PRIMARY KEY,
    journal_entry_id TEXT NOT NULL REFERENCES journal_entries(id) ON DELETE CASCADE,
    fic_id TEXT NOT NULL REFERENCES fics(id) ON DELETE CASCADE,
    chapter_id TEXT REFERENCES fic_chapters(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL,
    UNIQUE(journal_entry_id, fic_id, chapter_id)
);

CREATE INDEX IF NOT EXISTS idx_jefr_fic ON journal_entry_fic_refs(fic_id);

CREATE TABLE IF NOT EXISTS site_cookies (
    domain TEXT PRIMARY KEY,
    cookie TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS fanfic_watched_scans (
    domain TEXT PRIMARY KEY,
    next_page INTEGER NOT NULL DEFAULT 1,
    found INTEGER NOT NULL DEFAULT 0,
    imported INTEGER NOT NULL DEFAULT 0,
    already_in_library INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    pass_started_at INTEGER,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS fanfic_bookmark_scans (
    domain TEXT PRIMARY KEY,
    next_page INTEGER NOT NULL DEFAULT 1,
    found INTEGER NOT NULL DEFAULT 0,
    imported INTEGER NOT NULL DEFAULT 0,
    already_in_library INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    pass_started_at INTEGER,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS fanfic_site_limits (
    domain TEXT PRIMARY KEY,
    request_interval INTEGER NOT NULL DEFAULT 600,
    retrieval_mode TEXT NOT NULL DEFAULT 'http' CHECK(retrieval_mode IN ('http','browser')),
    browser_client TEXT,
    browser_seen REAL NOT NULL DEFAULT 0,
    next_request REAL NOT NULL DEFAULT 0,
    cooldown_until REAL NOT NULL DEFAULT 0,
    strikes INTEGER NOT NULL DEFAULT 0,
    paused INTEGER NOT NULL DEFAULT 0,
    reason TEXT
);

CREATE TABLE IF NOT EXISTS fanfic_collection_scans (
    id TEXT PRIMARY KEY,
    site TEXT NOT NULL,
    collection TEXT NOT NULL,
    username TEXT NOT NULL DEFAULT '',
    remaining_urls TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','complete','error')),
    found INTEGER NOT NULL DEFAULT 0,
    imported INTEGER NOT NULL DEFAULT 0,
    skipped INTEGER NOT NULL DEFAULT 0,
    pages INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    retry_after INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    pass_started_at INTEGER,
    updated_at INTEGER NOT NULL,
    UNIQUE(site, collection, username)
);

-- Rendered pages awaiting the existing import worker. Kept until its owner
-- checkpoints/completes, so restarts never depend on an in-memory browser reply.
CREATE TABLE IF NOT EXISTS fanfic_browser_requests (
    id TEXT PRIMARY KEY,
    fic_id TEXT REFERENCES fics(id) ON DELETE CASCADE,
    scan_id TEXT REFERENCES fanfic_collection_scans(id) ON DELETE CASCADE,
    url TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','leased','blocked','ready')),
    attempt_id TEXT,
    client_id TEXT,
    lease_until REAL NOT NULL DEFAULT 0,
    html TEXT,
    final_url TEXT,
    error TEXT,
    created_at INTEGER NOT NULL,
    CHECK ((fic_id IS NOT NULL) != (scan_id IS NOT NULL)),
    UNIQUE(fic_id, url),
    UNIQUE(scan_id, url)
);

CREATE TABLE IF NOT EXISTS fic_folders (
    id TEXT PRIMARY KEY,
    name TEXT UNIQUE NOT NULL,
    position INTEGER NOT NULL DEFAULT 0,
    origin TEXT NOT NULL DEFAULT 'manual' CHECK(origin IN ('manual','import')),
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- origin records who filed this fic here: 'manual' is the user, 'import' is
-- the personal-tag sync. Manual always wins -- the sync may only delete rows
-- it owns, so a hand-filed fic survives a label disappearing on the site.
CREATE TABLE IF NOT EXISTS fic_folder_items (
    folder_id TEXT NOT NULL REFERENCES fic_folders(id) ON DELETE CASCADE,
    fic_id TEXT NOT NULL REFERENCES fics(id) ON DELETE CASCADE,
    origin TEXT NOT NULL DEFAULT 'manual' CHECK(origin IN ('manual','import')),
    created_at INTEGER NOT NULL,
    PRIMARY KEY (folder_id, fic_id)
);

CREATE INDEX IF NOT EXISTS idx_ffi_fic ON fic_folder_items(fic_id);

CREATE TABLE IF NOT EXISTS fic_site_tags (
    fic_id TEXT NOT NULL REFERENCES fics(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (fic_id, name)
);

CREATE INDEX IF NOT EXISTS idx_fst_name ON fic_site_tags(name);

CREATE TABLE IF NOT EXISTS fic_chapter_reads (
    chapter_id TEXT PRIMARY KEY REFERENCES fic_chapters(id) ON DELETE CASCADE,
    fic_id TEXT NOT NULL REFERENCES fics(id) ON DELETE CASCADE,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_fcr_fic ON fic_chapter_reads(fic_id);

-- What the forum showed as the user's own reaction on a chapter's post, seen
-- on a reader page fetched while logged in: the proof a chapter was read.
-- reaction NULL with a checked_at is "checked, not reacted"; no row is
-- unknown. A logged-out fetch writes nothing, so a lost session cannot erase
-- proof. Its own table so a refresh never re-sends a chapter's HTML.
CREATE TABLE IF NOT EXISTS fic_chapter_reactions (
    chapter_id TEXT PRIMARY KEY REFERENCES fic_chapters(id) ON DELETE CASCADE,
    fic_id TEXT NOT NULL REFERENCES fics(id) ON DELETE CASCADE,
    reaction TEXT,
    checked_at INTEGER NOT NULL,
    -- Where `reaction` came from: 'site' (read off a logged-in page), 'app'
    -- (asked for from the Library, pushed to the forum by likes.py) or
    -- 'assumed' (the chapter was opened on the site, where the user presses
    -- Like themselves). The next look at the page overwrites the last two.
    source TEXT NOT NULL DEFAULT 'site' CHECK(source IN ('site','app','assumed')),
    -- A like/unlike the server still has to make on the forum. While set, a
    -- walk's reading of the page does not overwrite the row.
    pending TEXT CHECK(pending IN ('like','unlike')),
    push_error TEXT,
    push_attempts INTEGER NOT NULL DEFAULT 0,
    push_after INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_fcrx_fic ON fic_chapter_reactions(fic_id);

-- Which of the user's own lists on the source a fic was last seen on:
-- XenForo 'watched'/'bookmarks', or a collection scan's collection name
-- (FF.net favorites/follows, AO3 bookmarks/subscriptions, ...). A fic on
-- none of them, from a site whose lists have been walked, is the Backlog.
CREATE TABLE IF NOT EXISTS fic_source_lists (
    fic_id TEXT NOT NULL REFERENCES fics(id) ON DELETE CASCADE,
    list TEXT NOT NULL,
    seen_at INTEGER NOT NULL,
    PRIMARY KEY(fic_id, list)
);

-- The last time each (site, list) was walked from its first page to its last
-- without an error: the only moment it is safe to drop a fic from the list,
-- and what lets a fic count as Backlog at all.
CREATE TABLE IF NOT EXISTS fic_list_passes (
    site TEXT NOT NULL,
    list TEXT NOT NULL,
    completed_at INTEGER NOT NULL,
    PRIMARY KEY(site, list)
);

CREATE TABLE IF NOT EXISTS fic_bookmarks (
    id TEXT PRIMARY KEY,
    fic_id TEXT NOT NULL REFERENCES fics(id) ON DELETE CASCADE,
    chapter_id TEXT NOT NULL REFERENCES fic_chapters(id) ON DELETE CASCADE,
    type TEXT NOT NULL CHECK(type IN ('favorite', 'continue')),
    scroll_position REAL NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_fic_bookmarks_fic ON fic_bookmarks(fic_id, created_at);
-- At most one continue bookmark per fic; creating a new one replaces the old.
CREATE UNIQUE INDEX IF NOT EXISTS idx_fic_bookmarks_continue
    ON fic_bookmarks(fic_id) WHERE type = 'continue';

-- One continuous stretch of scrolling in one chapter: the reader's evidence
-- that the user was reading, and when. Client-minted ids, upserted forward by
-- heartbeats, so an offline replay or an out-of-order flush only ever extends a
-- span. Read by the briefing's day reconstruction (backend/briefing_events.py).
CREATE TABLE IF NOT EXISTS fic_reading_spans (
    id TEXT PRIMARY KEY,
    fic_id TEXT NOT NULL REFERENCES fics(id) ON DELETE CASCADE,
    chapter_id TEXT NOT NULL REFERENCES fic_chapters(id) ON DELETE CASCADE,
    started_at INTEGER NOT NULL,
    ended_at INTEGER NOT NULL,
    active_seconds INTEGER NOT NULL DEFAULT 0,
    start_fraction REAL NOT NULL DEFAULT 0,
    end_fraction REAL NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_fic_reading_spans_started ON fic_reading_spans(started_at);

CREATE TABLE IF NOT EXISTS newspaper_downloads (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL DEFAULT 'queued' CHECK(status IN ('queued', 'downloading', 'complete', 'failed', 'sign-in-required')),
    attempts INTEGER NOT NULL DEFAULT 0,
    next_attempt_at INTEGER NOT NULL DEFAULT 0,
    error TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS newspaper_issues (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL UNIQUE,
    pdf_path TEXT NOT NULL,
    byte_size INTEGER NOT NULL,
    page_count INTEGER NOT NULL,
    markup TEXT NOT NULL DEFAULT '[]',
    revision INTEGER NOT NULL DEFAULT 0,
    -- When the reader was last in this issue: bumped both by opening it and by
    -- saving markup, because the Journal card is timestamped with the last time
    -- the issue was read rather than with created_at, which is whenever the
    -- overnight downloader happened to run (backend/journal_moment.py). One
    -- column rather than an opened/marked-up pair: both only ever move forward
    -- to now, so the newer of the two *is* this column, and the feed wants
    -- nothing finer. NULL means nobody has opened it since the column existed.
    last_read_at INTEGER,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS newspaper_frontpages (
    id TEXT PRIMARY KEY,
    paper TEXT NOT NULL CHECK(paper IN ('toronto-star','nyt')),
    date TEXT NOT NULL,
    image_path TEXT NOT NULL,
    source_url TEXT,
    created_at INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_newspaper_frontpages_paper_date ON newspaper_frontpages(paper, date);
CREATE INDEX IF NOT EXISTS idx_newspaper_frontpages_date ON newspaper_frontpages(date DESC);

CREATE TABLE IF NOT EXISTS meetings (
    id TEXT PRIMARY KEY,
    title TEXT,
    status TEXT NOT NULL DEFAULT 'recording'
        CHECK(status IN ('recording','transcribing','done','error')),
    phase TEXT NOT NULL DEFAULT 'recording',
    source TEXT NOT NULL DEFAULT 'live' CHECK(source IN ('live','upload')),
    error TEXT,
    segments TEXT,
    transcript_text TEXT,
    speaker_names TEXT,
    summary TEXT,
    notes TEXT NOT NULL DEFAULT '',
    duration_seconds REAL,
    whisper_model TEXT NOT NULL DEFAULT 'large-v3',
    whisper_device TEXT NOT NULL DEFAULT 'cpu',
    pause_requested INTEGER NOT NULL DEFAULT 0,
    mic_offset_seconds REAL NOT NULL DEFAULT 0,
    mic_segments_partial TEXT,
    system_offset_seconds REAL NOT NULL DEFAULT 0,
    system_segments_partial TEXT,
    started_at INTEGER NOT NULL,
    ended_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_meetings_created ON meetings(created_at DESC);

-- Review-scheduling state for Notebook files. Notebook content itself lives
-- on disk (see backend/routes/notebook.py); this table only holds the FSRS
-- state for files the user has opted into spaced-repetition review, keyed by
-- their path relative to the notebook root. Kept in sync with renames/deletes
-- by backend/routes/notebook.py's on_rename/on_delete hooks into files.py.
CREATE TABLE IF NOT EXISTS notebook_review_state (
    path TEXT PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    fsrs_state TEXT,
    due INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_notebook_review_due ON notebook_review_state(enabled, due);

-- Tracks which diary/YYYY-MM-DD.md notes have already been promoted into a
-- Journal entry (backend/notebook_diary_scheduler.py), so a catch-up scan
-- after the app was closed overnight never double-promotes one.
CREATE TABLE IF NOT EXISTS notebook_diary_promotions (
    date TEXT PRIMARY KEY,
    journal_entry_id TEXT NOT NULL,
    promoted_at INTEGER NOT NULL
);

-- Notes to self: freeform notes jotted from chat, resurfaced on a fixed
-- 1/2/4/7/14-day ladder (backend/notes.py) rather than FSRS — there's no
-- correctness signal to grade, just seen-or-not, so nothing for a
-- memory-decay model to fit, and 14 days is a deliberate ceiling FSRS has no
-- native knob for.
CREATE TABLE IF NOT EXISTS notes_to_self (
    id TEXT PRIMARY KEY,
    content TEXT NOT NULL,
    interval_days INTEGER NOT NULL DEFAULT 1,
    due INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_notes_to_self_due ON notes_to_self(due);

-- Copy-on-write edit history, the user_memory_revisions shape: `content` is
-- what the note said *before* the edit that produced this row.
CREATE TABLE IF NOT EXISTS note_to_self_revisions (
    id TEXT PRIMARY KEY,
    note_id TEXT NOT NULL REFERENCES notes_to_self(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_note_to_self_revisions_note ON note_to_self_revisions(note_id, created_at DESC);

-- Paper: freeform handwriting/drawing documents (Apple Pencil on iPad). A
-- "paper" is a document; its ordered "pages" each hold vector strokes (JSON,
-- the source of truth for editing) plus a rendered PNG snapshot on disk (used
-- for the grid thumbnail / quick view). See backend/paper/storage.py.
CREATE TABLE IF NOT EXISTS papers (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    -- When set, the user has flagged this paper to move out of the Paper
    -- explorer and into the Journal. The move happens lazily once the next 4am
    -- boundary passes (see backend/routes/paper.py); until then it stays in the
    -- explorer, marked pending, and the flag can be toggled back off.
    archive_requested_at INTEGER,
    -- The last time the paper's *content* changed: a stroke saved, a page
    -- added or removed, a picture pasted or moved. Deliberately not
    -- `updated_at`, which update_paper bumps for a rename and for the archive
    -- flag itself -- so right after flagging it equals archive_requested_at
    -- and says nothing about when the drawing stopped. This is what the
    -- Journal card is timestamped with (backend/journal_moment.py).
    content_updated_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS paper_pages (
    id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    position INTEGER NOT NULL DEFAULT 0,
    strokes TEXT NOT NULL DEFAULT '[]',
    width INTEGER,
    height INTEGER,
    image_path TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_paper_pages_paper ON paper_pages(paper_id, position);

-- Opaque PencilKit originals are separate from web strokes. Native pages are
-- preview-only in the web editor; neither representation overwrites the other.
CREATE TABLE IF NOT EXISTS paper_native_ink (
    id TEXT PRIMARY KEY REFERENCES paper_pages(id) ON DELETE CASCADE,
    format TEXT NOT NULL CHECK (format = 'pencilkit-v1'),
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    preview_sha256 TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- A picture pasted onto a page. The file lives on disk beside the page's
-- snapshot (never as a blob); this row is only its placement. Geometry is in
-- the page's A4 coordinate space, the same one strokes use — see src/lib/paper.ts.
CREATE TABLE IF NOT EXISTS paper_page_images (
    id TEXT PRIMARY KEY,
    page_id TEXT NOT NULL REFERENCES paper_pages(id) ON DELETE CASCADE,
    file_path TEXT NOT NULL,
    -- Top-left corner and size of the unrotated box; the image rotates and
    -- flips about its own centre.
    x REAL NOT NULL,
    y REAL NOT NULL,
    width REAL NOT NULL,
    height REAL NOT NULL,
    -- Degrees clockwise. The client snaps to quarter turns, but the column is free-form
    -- so an existing angle survives a future finer-grained editor.
    rotation REAL NOT NULL DEFAULT 0,
    -- Mirrored left-to-right about its own centre. Combined with rotation this
    -- reaches every orientation, so there is deliberately no vertical flip.
    flipped INTEGER NOT NULL DEFAULT 0,
    -- A locked image is still drawn, but can't be selected, moved, resized or
    -- rotated — so writing over a photo can't nudge it out from under the pen.
    locked INTEGER NOT NULL DEFAULT 0,
    -- Draw order within the page, low to high.
    position INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_paper_page_images_page
    ON paper_page_images(page_id, position);

-- --- Lifestyle tab: workouts, body weight, selfies, calories -----------------
-- See docs/lifestyle-tab.md. Tasks are deliberately absent: the tab renders
-- daily_tasks and todos directly rather than forking a second copy of either.
-- (The `chores` list those todos used to be split across is retired — the rows
-- were folded into 'todo' by _merge_chores_into_todos in backend/db/connection.py.)

-- One logged training session. `raw_text` is the freeform text exactly as typed
-- and is never overwritten — the AI-parsed exercises/sets below hang off it, so
-- a bad parse can be re-run (POST .../reparse) without losing what was written.
-- `date` is the user's local 'YYYY-MM-DD' day (what the heatmap grids on), not a
-- timestamp, so it stays out of TIMESTAMP_COLS.
CREATE TABLE IF NOT EXISTS workout_sessions (
    id TEXT PRIMARY KEY,
    capture_kind TEXT,
    started_at INTEGER,
    ended_at INTEGER,
    date TEXT NOT NULL,
    location_type TEXT NOT NULL,          -- see backend/lifestyle/activity.py
    duration_minutes INTEGER,
    intensity_rating INTEGER,             -- self-rated 1-5 stars, each with a
                                          -- written meaning (1 "not intense
                                          -- whatsoever" … 5 "I am going ham").
                                          -- Was a 1-10 RPE; old rows were folded
                                          -- once by _migrate_workout_intensity_to_stars.
    intensity_source TEXT,                -- 'health': derived from heart rate or
                                          -- energy, re-derived while samples arrive;
                                          -- 'user': set by hand, never overwritten.
                                          -- NULL: unrated, or rated before this column.
    raw_text TEXT,
    notes TEXT,
    parse_status TEXT NOT NULL DEFAULT 'pending',  -- pending|done|error|skipped
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_workout_sessions_date ON workout_sessions(date DESC);

-- NULL session_id remembers a user-deleted import across sync replay/restart.
CREATE TABLE IF NOT EXISTS health_workout_links (
    health_id TEXT PRIMARY KEY,
    session_id TEXT REFERENCES workout_sessions(id) ON DELETE SET NULL
);

-- `name_raw` is what the user wrote ("curls"); `name_canonical` is what it was
-- folded onto ("bicep curl") so the progression chart can group across spellings.
CREATE TABLE IF NOT EXISTS workout_exercises (
    id TEXT PRIMARY KEY,
    logged_at INTEGER,
    logged_order INTEGER,
    session_id TEXT NOT NULL REFERENCES workout_sessions(id) ON DELETE CASCADE,
    name_raw TEXT NOT NULL,
    name_canonical TEXT NOT NULL,
    position INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_workout_exercises_session ON workout_exercises(session_id, position);
CREATE INDEX IF NOT EXISTS idx_workout_exercises_canonical ON workout_exercises(name_canonical);

CREATE TABLE IF NOT EXISTS workout_sets (
    id TEXT PRIMARY KEY,
    exercise_id TEXT NOT NULL REFERENCES workout_exercises(id) ON DELETE CASCADE,
    weight REAL,
    reps INTEGER,
    set_order INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_workout_sets_exercise ON workout_sets(exercise_id, set_order);

-- Kilograms, at most one per 4am day. Manual corrections clear health_sample_id.
-- NULL weight_unit identifies old mixed-unit rows awaiting the cutoff migration.
CREATE TABLE IF NOT EXISTS body_weight_logs (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL UNIQUE,
    weight REAL NOT NULL,
    weight_unit TEXT,
    health_sample_id TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- One selfie per day; the image itself lives under ./data/lifestyle/<id>/.
CREATE TABLE IF NOT EXISTS lifestyle_selfies (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL UNIQUE,
    path TEXT NOT NULL,
    mime TEXT,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS calorie_logs (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL,
    description TEXT NOT NULL,
    calories INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_calorie_logs_date ON calorie_logs(date);

-- Voluntary purchases. Amounts are CAD cents, never floating point; the client
-- ID makes offline uploads replay-safe. Two ways in, one ledger: a line typed
-- in Capture > Daily (category + amount, nothing else), and a capture shaped
-- like a meal — a receipt photo and/or a clip spoken over it — which arrives
-- with neither, so both are nullable until the structuring pass reads them out
-- of the receipt and the transcript. A hand edit always wins over that pass,
-- and a NULL amount is left out of every total rather than counted as zero.
-- Widened from the typed-only shape by _migrate_spending_entries.
CREATE TABLE IF NOT EXISTS spending_logs (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL,                   -- 4am day of created_at, fixed at capture
    category TEXT,
    amount_cents INTEGER CHECK(amount_cents IS NULL OR (amount_cents > 0 AND amount_cents <= 100000000)),
    merchant TEXT,
    raw_content TEXT,                     -- exactly as typed/spoken
    notes TEXT,
    generated_notes TEXT,                 -- last AI version; manual edits win
    latitude REAL,
    longitude REAL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_spending_logs_date ON spending_logs(date);

-- A receipt photo or a clip about a purchase; food_media's shape and rules.
-- The receipt's reading (description) is what the structuring pass takes the
-- merchant and the total from.
CREATE TABLE IF NOT EXISTS spending_media (
    id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL REFERENCES spending_logs(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,                   -- 'image' | 'audio'
    path TEXT NOT NULL,
    mime TEXT,
    position INTEGER NOT NULL DEFAULT 0,
    transcript TEXT,
    transcript_status TEXT NOT NULL DEFAULT 'idle',   -- idle|running|done|error
    transcript_error TEXT,
    description TEXT,
    description_status TEXT NOT NULL DEFAULT 'idle',
    description_error TEXT,
    -- Rewrites of the file (cache busting), and the quarter turns the app
    -- applied itself: NULL until judged. backend/photo_orientation.py.
    image_version INTEGER NOT NULL DEFAULT 0,
    auto_rotation INTEGER,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_spending_media_entry ON spending_media(entry_id);

-- Pomodoro runs from the Watch: a 25-minute work block, the 5-minute break
-- after one, or a 10-minute timeout. One row per run, under the id the Watch
-- minted, so a replayed upload is a no-op. date is the 4am day of started_at.
-- completed = 0 is a run cancelled before its time was up; ended_at is then
-- when it was cancelled. Not on the heatmap — see backend/lifestyle/CLAUDE.md.
CREATE TABLE IF NOT EXISTS pomodoro_sessions (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('work', 'break', 'timeout')),
    date TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    ended_at INTEGER NOT NULL,
    planned_seconds INTEGER NOT NULL,
    completed INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pomodoro_sessions_date ON pomodoro_sessions(date);

-- Work / leisure / mix, switched from the Watch or the phone's Capture tab.
-- One row per switch under the id the device minted, so a replay is a no-op;
-- a state lasts until the next switch. Spans are derived on read
-- (backend/activity_state.py), never stored: work that overlaps fic reading
-- is drawn and counted as mix.
CREATE TABLE IF NOT EXISTS activity_states (
    id TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('work', 'leisure', 'mix')),
    at INTEGER NOT NULL,
    source TEXT NOT NULL CHECK (source IN ('watch', 'phone')),
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_activity_states_at ON activity_states(at);

-- Hourly weather, one row per (day_key, hour_ts). day_key is the 4am-anchored
-- day from backend/day_boundary.py, not the raw calendar date Open-Meteo
-- returns — see backend/weather/sync.py. Rows are upserted in place as the day
-- progresses: is_actual flips from 0 to 1 once hour_ts has passed, and every
-- resync (a fresh geolocation fix, or the day's first tab visit) overwrites
-- forecast values with fresher ones for the location known at sync time.
CREATE TABLE IF NOT EXISTS lifestyle_weather_hours (
    id TEXT PRIMARY KEY,
    day_key TEXT NOT NULL,
    hour_ts INTEGER NOT NULL,
    weather_code INTEGER NOT NULL,
    temperature_c REAL NOT NULL,
    wet_bulb_c REAL,
    humidity_pct REAL,
    apparent_c REAL,                      -- Open-Meteo's feels-like: wind chill / humidity
    wind_kmh REAL,
    gust_kmh REAL,
    is_day INTEGER,                       -- 1 while the sun is up
    is_actual INTEGER NOT NULL DEFAULT 0,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    location_source TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(day_key, hour_ts)
);

CREATE INDEX IF NOT EXISTS idx_weather_hours_day ON lifestyle_weather_hours(day_key);

-- Append-only log of the location used at each weather sync — kept separate
-- from lifestyle_weather_hours because a resync overwrites that table's rows
-- for the whole day (there's no continuous GPS trail to preserve per-hour
-- location history), so this is the only record of "where the app thought
-- the user was" at a given moment.
CREATE TABLE IF NOT EXISTS lifestyle_weather_locations (
    id TEXT PRIMARY KEY,
    day_key TEXT NOT NULL,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    source TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_weather_locations_day ON lifestyle_weather_locations(day_key, created_at);

-- One row per day: sunrise/sunset for the day's weather card. Separate from
-- lifestyle_weather_hours (once-per-day data, not once-per-hour) but upserted
-- the same overwrite-on-resync way — see backend/weather/sync.py.
CREATE TABLE IF NOT EXISTS lifestyle_weather_days (
    id TEXT PRIMARY KEY,
    day_key TEXT UNIQUE NOT NULL,
    sunrise_ts INTEGER NOT NULL,
    sunset_ts INTEGER NOT NULL,
    latitude REAL NOT NULL,
    longitude REAL NOT NULL,
    location_source TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- Repositories the Ideas agent can read. Registered by git URL and cloned by
-- Luna into ./data/repos/<slug>/ (REPOS_ROOT); nothing here points at a
-- directory the user maintains, so a repo is always a checkout we own and can
-- reset --hard without destroying anyone's work.
--
-- graph_built_at/graph_node_count track the graphify graph inside the clone.
-- Both are nullable: a repo with no graph simply never offers the code_map
-- tool, the same degrade-by-absence the web search provider uses.
CREATE TABLE IF NOT EXISTS repos (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    remote_url TEXT NOT NULL,
    -- '' means the remote's default branch, resolved at clone time.
    branch TEXT NOT NULL DEFAULT '',
    clone_state TEXT NOT NULL DEFAULT 'pending'
        CHECK(clone_state IN ('pending','cloning','ready','error')),
    clone_error TEXT,
    head_sha TEXT,
    last_pulled_at INTEGER,
    graph_built_at INTEGER,
    graph_node_count INTEGER,
    is_default INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_repos_updated ON repos(updated_at DESC);

-- Ideas: the app's own feature backlog, developed with the research agent.
-- raw_content is what was spoken/typed and is never overwritten; content is the
-- AI-cleaned prose, following the journal_entries split.
CREATE TABLE IF NOT EXISTS ideas (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    raw_content TEXT NOT NULL DEFAULT '',
    -- The transcript half of raw_content, as last delivered. An idea can be
    -- typed and spoken in the same capture, and each new clip arrives as a
    -- longer version of the whole spoken passage rather than as its own line —
    -- so this records where the typed text ends, letting the spoken half be
    -- replaced without touching what the user wrote. See
    -- apply_recording_transcript in backend/routes/ideas.py.
    recording_text TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'new'
        CHECK(status IN ('new','researching','ready','planned','building','shipped','parked')),
    tags TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_ideas_updated ON ideas(updated_at DESC);

-- A sketch is a Paper *page*, not a whole paper: one page is one diagram. The
-- caption is not decoration — vision is off by default in this project (both
-- presets set mmproj-auto = false, see backend/ai/images.py), so the caption is
-- what the research agent actually reads. The image is for the human.
CREATE TABLE IF NOT EXISTS idea_sketches (
    id TEXT PRIMARY KEY,
    idea_id TEXT NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
    page_id TEXT NOT NULL REFERENCES paper_pages(id) ON DELETE CASCADE,
    caption TEXT NOT NULL DEFAULT '',
    position INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_idea_sketches_idea ON idea_sketches(idea_id, position);

-- A nightly, machine-generated picture of what the app currently is. `facts`
-- is deterministic extraction (backend/research/repo_facts.py); only
-- `change_summary` comes from the model, and it is nullable on purpose — a
-- failed summary must never cost us the facts, which are the actual product.
CREATE TABLE IF NOT EXISTS repo_snapshots (
    id TEXT PRIMARY KEY,
    -- Which registered repository this describes; NULL is the checkout the app
    -- itself is running from.
    repo_id TEXT REFERENCES repos(id),
    git_sha TEXT,
    git_branch TEXT,
    facts TEXT NOT NULL DEFAULT '{}',
    digest TEXT NOT NULL DEFAULT '',
    change_summary TEXT,
    route_count INTEGER NOT NULL DEFAULT 0,
    table_count INTEGER NOT NULL DEFAULT 0,
    component_count INTEGER NOT NULL DEFAULT 0,
    warnings TEXT,
    prev_snapshot_id TEXT REFERENCES repo_snapshots(id) ON DELETE SET NULL,
    generated_at INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_repo_snapshots_generated ON repo_snapshots(generated_at DESC);

-- The LLM wiki: agent-written, agent-updated articles about the problem spaces
-- the ideas live in. Revisions are append-only copy-on-write, following
-- learning_revisions — the agent must never be able to silently rewrite
-- something the user relied on.
CREATE TABLE IF NOT EXISTS wiki_articles (
    id TEXT PRIMARY KEY,
    -- NULL means a research note about a problem space, belonging to no
    -- codebase — the only kind that existed before repositories did, and still
    -- the right shape for "how do other people solve this".
    repo_id TEXT REFERENCES repos(id) ON DELETE CASCADE,
    slug TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '',
    sources TEXT,
    tags TEXT,
    -- 'research': a problem space, from the web, belonging to no repo.
    -- 'code': one module of one repository, from reading it.
    -- 'life': the user themselves, from their own record (backend/lifewiki/).
    kind TEXT NOT NULL DEFAULT 'research' CHECK(kind IN ('research','code','life')),
    revision INTEGER NOT NULL DEFAULT 1,
    -- A locked article is the user's; the agent proposes changes instead.
    locked INTEGER NOT NULL DEFAULT 0,
    last_researched_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    -- Per repo, not global: two codebases will both have something worth
    -- calling `scheduling`, and one silently overwriting the other is the bug
    -- this shape prevents. NULLs are distinct to UNIQUE, which is what keeps
    -- the unscoped research notes out of every repo's way.
    -- backend/db/wiki_repo_migration.py rebuilds pre-existing tables to match.
    UNIQUE(repo_id, slug)
);

CREATE INDEX IF NOT EXISTS idx_wiki_articles_updated ON wiki_articles(updated_at DESC);
-- idx_wiki_articles_repo is created in backend/db/wiki_repo_migration.py, not
-- here: this file runs before any migration, and on a database predating the
-- repo_id column the CREATE TABLE above is skipped while an index naming that
-- column would fail outright.

CREATE TABLE IF NOT EXISTS wiki_revisions (
    id TEXT PRIMARY KEY,
    article_id TEXT NOT NULL REFERENCES wiki_articles(id) ON DELETE CASCADE,
    revision INTEGER NOT NULL,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    diff TEXT,
    author TEXT NOT NULL DEFAULT 'agent' CHECK(author IN ('agent','user')),
    note TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_wiki_revisions_article ON wiki_revisions(article_id, revision DESC);

-- The facts a `kind='life'` article is rendered from.
--
-- The article's prose is derived and disposable; these are the memory. That
-- inversion is the whole design, and it exists because of a specific documented
-- failure: an LLM asked to revise its own prose night after night accumulates
-- distortions it cannot detect, and each rewrite compounds the last one's loss.
-- Rendering from the fact list instead means the Nth render reads N facts, not
-- N-1 renders, so there is no chain to compound along.
--
-- `source_kind`/`source_id` name the row this came from -- a journal entry, a
-- message, a meal. That citation is what makes a wrong fact findable by a human
-- instead of merely plausible, and it is what `rebuild_article` re-derives from.
--
-- Nothing here is ever edited or deleted by the pass. A fact that stops being
-- true gets `superseded_by` pointed at the one that replaced it, so a wrong
-- supersession is visible and reversible rather than a silent overwrite.
CREATE TABLE IF NOT EXISTS life_facts (
    id TEXT PRIMARY KEY,
    article_id TEXT NOT NULL REFERENCES wiki_articles(id) ON DELETE CASCADE,
    statement TEXT NOT NULL,
    -- 'journal' | 'message' | 'food' | 'workout' | 'calendar' | 'observation'
    source_kind TEXT NOT NULL,
    -- The ULID of the row itself. NULL only for a fact carried over from a
    -- rebuild that could no longer find its source.
    source_id TEXT,
    -- When the pass first wrote it, and when it last saw evidence for it.
    first_seen INTEGER NOT NULL,
    last_seen INTEGER NOT NULL,
    -- A fact the user corrected by hand. Never superseded by the pass -- the
    -- "frozen components" half of the drift mitigations.
    locked INTEGER NOT NULL DEFAULT 0,
    superseded_by TEXT REFERENCES life_facts(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL
);

-- The query every render and every prompt makes: the live facts of one article.
CREATE INDEX IF NOT EXISTS idx_life_facts_article
    ON life_facts(article_id, superseded_by, last_seen DESC);

CREATE TABLE IF NOT EXISTS idea_wiki_links (
    idea_id TEXT NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
    article_id TEXT NOT NULL REFERENCES wiki_articles(id) ON DELETE CASCADE,
    relevance REAL NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (idea_id, article_id)
);

-- The agent's judgement about an idea, kept append-only and tied to the repo
-- snapshot it was made against — that pairing is what lets the UI say an
-- assessment has gone stale rather than presenting an old verdict as current.
CREATE TABLE IF NOT EXISTS idea_assessments (
    id TEXT PRIMARY KEY,
    idea_id TEXT NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
    snapshot_id TEXT REFERENCES repo_snapshots(id) ON DELETE SET NULL,
    verdict TEXT NOT NULL DEFAULT 'no' CHECK(verdict IN ('no','partial','yes')),
    confidence REAL NOT NULL DEFAULT 0,
    rationale TEXT NOT NULL DEFAULT '',
    -- JSON [{kind, ref, file, line}] — chosen by index from a list we built,
    -- so the model cannot cite a file that does not exist.
    evidence TEXT NOT NULL DEFAULT '[]',
    on_roadmap TEXT,
    effort TEXT,
    model TEXT,
    assessed_at INTEGER NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_idea_assessments_idea ON idea_assessments(idea_id, assessed_at DESC);

-- Decisions the idea still needs from the user. Upserted by question_key so a
-- re-run never resurrects something already answered.
CREATE TABLE IF NOT EXISTS idea_questions (
    id TEXT PRIMARY KEY,
    idea_id TEXT NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
    question TEXT NOT NULL,
    question_key TEXT NOT NULL,
    why TEXT,
    options TEXT,
    answer TEXT,
    answered_at INTEGER,
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','answered','dismissed')),
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_idea_questions_key ON idea_questions(idea_id, question_key);

-- Versioned plan documents. Append-only: regenerating never destroys the
-- version you may already have handed to a coding agent.
CREATE TABLE IF NOT EXISTS idea_plans (
    id TEXT PRIMARY KEY,
    idea_id TEXT NOT NULL REFERENCES ideas(id) ON DELETE CASCADE,
    version INTEGER NOT NULL DEFAULT 1,
    content TEXT NOT NULL,
    spec TEXT NOT NULL DEFAULT '{}',
    model TEXT,
    snapshot_id TEXT REFERENCES repo_snapshots(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_idea_plans_idea ON idea_plans(idea_id, version DESC);

-- Practice tab: per-snippet drill progress. snippet_id is a stable slug from
-- the static bank in backend/practice/snippets.py, not a generated row id.
CREATE TABLE IF NOT EXISTS practice_progress (
    snippet_id TEXT PRIMARY KEY,
    attempts_count INTEGER NOT NULL DEFAULT 0,
    last_wpm REAL,
    last_accuracy REAL,
    best_wpm REAL,
    best_accuracy REAL,
    last_practiced_at INTEGER,
    -- Blind (from-memory) drill counters. Kept on the same row because
    -- backend/practice/modes.py decides the next drill from the *mix* of the
    -- two, so a mode decision must never need a second lookup.
    recall_attempts_count INTEGER NOT NULL DEFAULT 0,
    recall_passes INTEGER NOT NULL DEFAULT 0,
    last_recall_passed INTEGER,
    last_recall_at INTEGER,
    updated_at INTEGER NOT NULL
);

-- Append-only history of every speed drill attempt, for stats trends.
CREATE TABLE IF NOT EXISTS practice_attempts (
    id TEXT PRIMARY KEY,
    snippet_id TEXT NOT NULL,
    wpm REAL NOT NULL,
    accuracy REAL NOT NULL,
    error_count INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_practice_attempts_snippet ON practice_attempts(snippet_id, created_at DESC);

-- Append-only history of blind drill attempts. A separate table from
-- practice_attempts because it records something else entirely: a pass/fail
-- judgement with prose feedback over the text that was written, with no wpm and
-- no per-character accuracy to speak of. Splitting them also keeps every query
-- over practice_attempts meaning "typing speed" without a mode filter.
CREATE TABLE IF NOT EXISTS practice_recall_attempts (
    id TEXT PRIMARY KEY,
    snippet_id TEXT NOT NULL,
    submitted TEXT NOT NULL,
    verdict TEXT NOT NULL,
    passed INTEGER NOT NULL DEFAULT 0,
    feedback TEXT,
    -- 'model' when the grader read it, 'fallback' when llama-server was down
    -- and it fell back to a text comparison. Stored so a run of harsh verdicts
    -- can be traced to an offline grader rather than to the answers.
    graded_by TEXT NOT NULL DEFAULT 'model',
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_practice_recall_attempts_snippet ON practice_recall_attempts(snippet_id, created_at DESC);

CREATE TABLE IF NOT EXISTS email_accounts (
    id TEXT PRIMARY KEY,
    provider TEXT NOT NULL DEFAULT 'gmail' CHECK(provider IN ('gmail','outlook','imap')),
    email_address TEXT NOT NULL,
    access_token TEXT,
    refresh_token TEXT,
    token_expires_at INTEGER,
    scope TEXT,
    history_id TEXT,
    -- IMAP-only (provider IN ('outlook','imap')): outlook's host/port are
    -- fixed constants (backend/email/outlook_client.py) but still stored so
    -- the row is self-describing; imap's are user-supplied. imap_password is
    -- plaintext, matching access_token/refresh_token above — this is a
    -- single-user local app with no at-rest secret encryption anywhere else.
    imap_host TEXT,
    imap_port INTEGER,
    imap_username TEXT,
    imap_password TEXT,
    -- IMAP sync cursor (INBOX only in v1 — see backend/email/imap_client.py).
    -- Gmail uses history_id above instead; these stay NULL for gmail rows.
    uid_validity INTEGER,
    uid_next INTEGER,
    last_synced_at INTEGER,
    last_sync_error TEXT,
    sync_enabled INTEGER NOT NULL DEFAULT 1,
    -- The provider refused the stored credential (a Google test app's refresh
    -- token dies after 7 days): only the user signing in again fixes it, so
    -- the scheduler stops retrying. notified_at is claimed once per outage.
    auth_error TEXT,
    auth_error_at INTEGER,
    auth_notified_at INTEGER,
    connected_at INTEGER,
    -- Only when the provider said so (refresh_token_expires_in), never guessed.
    refresh_expires_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(provider, email_address)
);

-- category/job_status/classified_at stay NULL until the background classifier
-- runs; classified_at IS NULL is itself the "pending" state (see ai/email.py).
CREATE TABLE IF NOT EXISTS emails (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL REFERENCES email_accounts(id) ON DELETE CASCADE,
    -- The provider's own native message id: Gmail's message id, Outlook's
    -- IMAP UID, or a generic IMAP account's UID.
    provider_message_id TEXT NOT NULL,
    thread_id TEXT,
    subject TEXT,
    sender TEXT,
    sender_email TEXT,
    snippet TEXT,
    body_text TEXT NOT NULL DEFAULT '',
    -- Sanitized at import (backend/email/sanitize.py), rendered as trusted
    -- markup — the fanfic chapter contract. Empty for plain-text-only mail,
    -- which is why body_text stays the thing the classifier reads.
    body_html TEXT NOT NULL DEFAULT '',
    label_ids TEXT,
    received_at INTEGER NOT NULL,
    category TEXT CHECK(category IN ('job_application','newsletter','notification','personal','other')),
    job_status TEXT CHECK(job_status IN ('sent','rejection','interview_next_step','other_update')),
    classified_at INTEGER,
    classification_error TEXT,
    importance TEXT CHECK(importance IN ('high','normal','low')),
    importance_reason TEXT CHECK(importance_reason IN ('job_next_step','personal','security','deadline')),
    -- One line by the classifier, from the email's own words.
    summary TEXT,
    -- When the agent was shown this email (backend/email/brief.py).
    briefed_at INTEGER,
    created_at INTEGER NOT NULL,
    UNIQUE(account_id, provider_message_id)
);

CREATE INDEX IF NOT EXISTS idx_emails_received ON emails(received_at DESC);
CREATE INDEX IF NOT EXISTS idx_emails_category ON emails(category);
CREATE INDEX IF NOT EXISTS idx_emails_job_status ON emails(job_status) WHERE job_status IS NOT NULL;

-- One row per distinct image source seen in email HTML. Remote images are
-- keyed by a hash of their URL; inline MIME images use a hash of message id +
-- Content-ID. Both forms give sanitize.py a stable local route.
--
-- The bytes live on disk under content_hash (backend/email/media.py), never
-- here: identical logos across thousands of messages converge on one file,
-- and a mail archive's images are what the external drive is for.
-- content_hash is NULL until fetched, and many rows share one — it is
-- deliberately not unique.
CREATE TABLE IF NOT EXISTS email_images (
    url_hash TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    content_hash TEXT,
    extension TEXT,
    content_type TEXT,
    byte_size INTEGER,
    -- pending -> stored | failed | skipped. 'skipped' is terminal and means
    -- the URL was refused (not public, wrong content type, too big); 'failed'
    -- is retryable and carries attempt_count so a dead CDN stops being asked.
    status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','stored','failed','skipped')),
    attempt_count INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at INTEGER NOT NULL,
    fetched_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_email_images_status ON email_images(status, attempt_count);
CREATE INDEX IF NOT EXISTS idx_email_images_content ON email_images(content_hash) WHERE content_hash IS NOT NULL;

-- ---------------------------------------------------------------------------
-- Job applications
--
-- The profile is stored relationally rather than as one JSON document because
-- resume tailoring hands the model a *numbered list of real bullets* and a
-- JSON schema whose indexes are bounded to that list (backend/jobs/tailor.py,
-- the backend/ai/idea_assessment.py trick). llama-server compiles the bound
-- into a GBNF grammar, so a bullet that does not exist cannot be emitted
-- during decoding. That guarantee needs bullets to be addressable rows; a
-- prose blob would put fabrication back on the honour system.
-- ---------------------------------------------------------------------------

-- Singleton, same shape as `settings`: the contact block at the top of a resume.
CREATE TABLE IF NOT EXISTS job_profile (
    id INTEGER PRIMARY KEY DEFAULT 1,
    full_name TEXT NOT NULL DEFAULT '',
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    -- The postal address, for the forms that ask for it in parts. `location`
    -- stays the one-line "Toronto, ON" the feed's distance reads.
    street_address TEXT NOT NULL DEFAULT '',
    city TEXT NOT NULL DEFAULT '',
    region TEXT NOT NULL DEFAULT '',
    postal_code TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    -- JSON array of {label, url}: GitHub, LinkedIn, portfolio.
    links TEXT,
    headline TEXT NOT NULL DEFAULT '',
    -- The default professional summary. Tailoring rewrites it per application
    -- and stores the rewrite on resume_versions; this row is never overwritten.
    summary TEXT NOT NULL DEFAULT '',
    work_authorization TEXT NOT NULL DEFAULT '',
    salary_expectation TEXT NOT NULL DEFAULT '',
    notice_period TEXT NOT NULL DEFAULT '',
    availability_date TEXT NOT NULL DEFAULT '',
    relocation_willingness TEXT NOT NULL DEFAULT '',
    security_clearance TEXT NOT NULL DEFAULT '',
    eeo_answers TEXT NOT NULL DEFAULT '',
    allowed_locations TEXT NOT NULL DEFAULT '',
    remote_only INTEGER NOT NULL DEFAULT 0,
    avoid_clearance_roles INTEGER NOT NULL DEFAULT 0,
    soft_salary_floor REAL,
    -- Commute radius in kilometres from the anchor in `backend/jobs/distance.py`.
    -- Nullable like soft_salary_floor: NULL is "no restriction", which is a
    -- different thing from a radius of 0.
    max_distance_km REAL,
    -- How old a posting may be, in days. Nullable for the same reason as the
    -- radius: NULL is "no limit", which is not the same as 0 days.
    max_posting_age_days INTEGER,
    -- When the resume half of the profile (contact, standard answers, roles,
    -- bullets, skills, education, saved answers) last changed — what the
    -- phone's monthly reminder counts from. Not `updated_at`, which a
    -- feed-preference edit moves and a bullet edit does not. NULL = never.
    edited_at INTEGER,
    soft_preferences TEXT NOT NULL DEFAULT '',
    company_blacklist TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS profile_roles (
    id TEXT PRIMARY KEY,
    company TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    -- Free text ("2021", "Mar 2021") rather than a date: resumes say "2021 —
    -- Present" and forcing a real date would invent a precision the user does
    -- not have. Ordering is `ord`, never these.
    start_label TEXT NOT NULL DEFAULT '',
    end_label TEXT NOT NULL DEFAULT '',
    ord INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_profile_roles_ord ON profile_roles(ord);

-- The atomic evidence units. One accomplishment each; tailoring selects and
-- rephrases them but may never add one.
CREATE TABLE IF NOT EXISTS profile_bullets (
    id TEXT PRIMARY KEY,
    role_id TEXT NOT NULL REFERENCES profile_roles(id) ON DELETE CASCADE,
    text TEXT NOT NULL DEFAULT '',
    ord INTEGER NOT NULL DEFAULT 0,
    tags TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_profile_bullets_role ON profile_bullets(role_id, ord);

CREATE TABLE IF NOT EXISTS profile_skills (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT '',
    years REAL,
    ord INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_profile_skills_ord ON profile_skills(ord);

CREATE TABLE IF NOT EXISTS profile_education (
    id TEXT PRIMARY KEY,
    institution TEXT NOT NULL DEFAULT '',
    credential TEXT NOT NULL DEFAULT '',
    field TEXT NOT NULL DEFAULT '',
    start_label TEXT NOT NULL DEFAULT '',
    end_label TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    ord INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_profile_education_ord ON profile_education(ord);

-- The reusable answer bank. `slug` names the standard questions every portal
-- asks (work authorization, notice period, salary) so autofill can answer them
-- verbatim with no model call at all; a NULL slug is a free-form saved answer.
CREATE TABLE IF NOT EXISTS profile_answers (
    id TEXT PRIMARY KEY,
    slug TEXT,
    question TEXT NOT NULL DEFAULT '',
    answer TEXT NOT NULL DEFAULT '',
    tags TEXT,
    ord INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_profile_answers_slug
    ON profile_answers(slug) WHERE slug IS NOT NULL;

-- A posting. `source_id` is the id within that source; for a hand-added job it
-- is the row's own ULID, which keeps the uniqueness constraint total instead of
-- carving out a nullable exception.
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'manual'
        CHECK(source IN ('manual','adzuna','greenhouse','lever','ashby')),
    source_id TEXT NOT NULL,
    url TEXT NOT NULL DEFAULT '',
    company TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    location TEXT NOT NULL DEFAULT '',
    remote INTEGER NOT NULL DEFAULT 0,
    salary_min REAL,
    salary_max REAL,
    salary_currency TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    -- Whatever the source adapter received, verbatim, so a parsing bug can be
    -- fixed and replayed without re-fetching.
    raw TEXT,
    -- Set by the phase-2 matcher; NULL means "not scored yet", which is not the
    -- same as a score of zero.
    match_score REAL,
    match_reasons TEXT,
    dismissed INTEGER NOT NULL DEFAULT 0,
    posted_at INTEGER,
    fetched_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(source, source_id)
);

CREATE INDEX IF NOT EXISTS idx_jobs_created ON jobs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_score ON jobs(match_score DESC) WHERE dismissed = 0;

-- `closed_at` is stamped when the application reaches a terminal state, and is
-- what the rejection-triggered purge measures its grace period from. updated_at
-- cannot serve: editing a note months later would restart the clock.
CREATE TABLE IF NOT EXISTS applications (
    id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK(status IN ('draft','ready','submitted','acknowledged','interview',
                         'offer','rejected','withdrawn','ghosted')),
    -- The dictated instructions ("emphasise the payments work, keep it short").
    -- Persisted so the second tap can fill again without re-recording.
    steer TEXT NOT NULL DEFAULT '',
    cover_letter TEXT NOT NULL DEFAULT '',
    cover_letter_required INTEGER NOT NULL DEFAULT 0,
    notes TEXT NOT NULL DEFAULT '',
    -- Which address you applied from; the strongest linkage signal there is,
    -- because replies come back to it.
    applied_email TEXT NOT NULL DEFAULT '',
    applied_at INTEGER,
    closed_at INTEGER,
    purge_after INTEGER,
    purged_at INTEGER,
    -- Stamped when the posting is queued from the feed, which is a different
    -- thing from `status`: a queued application is still a 'draft' until the
    -- worker has actually produced a resume for it. It is a column rather than
    -- a tenth status because `status`'s CHECK cannot be ALTERed in SQLite, and
    -- rebuilding the table to add one word is a bad trade.
    queued_at INTEGER,
    -- Why the queue worker gave up on this one. Without it a failed tailoring
    -- leaves an application sitting in 'draft' forever with no explanation.
    queue_error TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- One application per posting. create_application already returns the existing
-- row rather than making a second, and list_jobs LEFT JOINs on this — a
-- duplicate would silently show the posting twice. Reapplying later is a new
-- posting, which is also the honest model of it.
CREATE UNIQUE INDEX IF NOT EXISTS idx_applications_job_unique ON applications(job_id);
CREATE INDEX IF NOT EXISTS idx_applications_status ON applications(status);
CREATE INDEX IF NOT EXISTS idx_applications_purge
    ON applications(purge_after) WHERE purged_at IS NULL;

CREATE TABLE IF NOT EXISTS application_status_events (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual',
    source_id TEXT,
    occurred_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_application_status_events_app
    ON application_status_events(application_id, occurred_at);
CREATE INDEX IF NOT EXISTS idx_application_status_events_stage
    ON application_status_events(status, occurred_at);

CREATE TABLE IF NOT EXISTS interview_prep_packs (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_interview_prep_application
    ON interview_prep_packs(application_id, created_at DESC);

CREATE TABLE IF NOT EXISTS application_research (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    content TEXT NOT NULL,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_application_research_app
    ON application_research(application_id, created_at DESC);

CREATE TABLE IF NOT EXISTS application_fill_runs (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    page_url TEXT NOT NULL DEFAULT '',
    page_title TEXT NOT NULL DEFAULT '',
    fields TEXT NOT NULL DEFAULT '[]',
    screenshot_path TEXT,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_application_fill_runs_app
    ON application_fill_runs(application_id, created_at DESC);

-- `content` is the structured tailoring result and is kept forever — it is a
-- few kilobytes and it is the answer to "what exactly did I send them?". Only
-- the rendered binaries are purged, so history survives retention.
CREATE TABLE IF NOT EXISTS resume_versions (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    label TEXT NOT NULL DEFAULT '',
    content TEXT NOT NULL DEFAULT '{}',
    keywords TEXT,
    review TEXT,
    html TEXT NOT NULL DEFAULT '',
    pdf_path TEXT,
    docx_path TEXT,
    purged_at INTEGER,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_resume_versions_app
    ON resume_versions(application_id, created_at DESC);

-- What was actually typed into one employer's form.
--
-- Distinct from `profile_answers`, which is the reusable bank the Answer Kit
-- draws on: this is the per-application record, and the two must not be merged
-- because a bank entry is a template while a row here is testimony. Kept
-- forever for `resume_versions.content`'s reason — "what did I tell these
-- people?" is the question that gets asked a year later, right before an
-- interview — so the retention sweep deletes rendered files and leaves this
-- table alone.
--
-- `source` mirrors backend/jobs/answers.py's resolution order, plus 'edited'
-- for an answer the user changed by hand before it was recorded.
CREATE TABLE IF NOT EXISTS application_answers (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    question TEXT NOT NULL DEFAULT '',
    answer TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'generated',
    -- Which portal page asked it. Multi-step forms (Workday) spread one
    -- application over several URLs, and knowing which is which is the
    -- difference between a readable record and a pile of strings.
    page_url TEXT NOT NULL DEFAULT '',
    ord INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_application_answers_app
    ON application_answers(application_id, ord, created_at);

CREATE TABLE IF NOT EXISTS job_email_links (
    id TEXT PRIMARY KEY,
    application_id TEXT NOT NULL REFERENCES applications(id) ON DELETE CASCADE,
    email_id TEXT NOT NULL REFERENCES emails(id) ON DELETE CASCADE,
    link_kind TEXT NOT NULL DEFAULT 'auto' CHECK(link_kind IN ('auto','manual')),
    confidence REAL NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    UNIQUE(application_id, email_id)
);

CREATE INDEX IF NOT EXISTS idx_job_email_links_email ON job_email_links(email_id);

-- Linkage bookkeeping lives here rather than as a column on `emails` so this
-- module owns all of its own state and the email feature stays untouched.
-- A row means "considered"; `matched` records whether it found anything.
CREATE TABLE IF NOT EXISTS job_email_scans (
    email_id TEXT PRIMARY KEY REFERENCES emails(id) ON DELETE CASCADE,
    scanned_at INTEGER NOT NULL,
    matched INTEGER NOT NULL DEFAULT 0
);

-- One saved query per row, whatever the source. `params` is per-kind rather
-- than a wide table of mostly-NULL columns: an Adzuna search is a query plus a
-- radius, a company board is a slug, and they have nothing else in common.
--
-- `last_error` is stored rather than only logged because a search that has
-- been quietly failing for a week looks exactly like a search with no new
-- postings, and the feed gives no hint which it is.
CREATE TABLE IF NOT EXISTS job_searches (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK(kind IN ('adzuna','greenhouse','lever','ashby')),
    label TEXT NOT NULL DEFAULT '',
    -- adzuna: {what, where, distanceKm, maxDaysOld, remoteOnly}
    -- greenhouse/lever/ashby: {slug}
    params TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    interval_hours INTEGER NOT NULL DEFAULT 24,
    last_run_at INTEGER,
    last_count INTEGER,
    last_error TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_job_searches_due
    ON job_searches(last_run_at) WHERE enabled = 1;

CREATE TABLE IF NOT EXISTS career_page_watches (
    id TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    label TEXT NOT NULL DEFAULT '',
    known_urls TEXT NOT NULL DEFAULT '[]',
    enabled INTEGER NOT NULL DEFAULT 1,
    interval_hours INTEGER NOT NULL DEFAULT 24,
    last_run_at INTEGER,
    last_count INTEGER,
    last_error TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS workday_boards (
    id TEXT PRIMARY KEY, url TEXT NOT NULL, label TEXT NOT NULL DEFAULT '',
    params TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
    interval_hours INTEGER NOT NULL DEFAULT 24, last_run_at INTEGER,
    last_count INTEGER, last_error TEXT, created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- Imported symbolic scores for the server-desktop Piano practice view. Files
-- are normalized to plain MusicXML at upload time, including compressed .mxl,
-- so the browser never needs to unpack an archive or guess its root score.
CREATE TABLE IF NOT EXISTS piano_pieces (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    composer TEXT,
    source_filename TEXT NOT NULL,
    score_path TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_piano_pieces_updated
    ON piano_pieces(updated_at DESC);

-- Deterministic daily piano practice. Exercise definitions live in code; these
-- rows preserve the concrete key/tempo/order a user was assigned on a day.
CREATE TABLE IF NOT EXISTS piano_practice_preferences (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    session_minutes INTEGER NOT NULL DEFAULT 25,
    skill_level TEXT NOT NULL DEFAULT 'intermediate',
    jazz_percent INTEGER NOT NULL DEFAULT 50,
    updated_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS piano_daily_exercises (
    id TEXT PRIMARY KEY,
    day_key TEXT NOT NULL,
    exercise_key TEXT NOT NULL,
    position INTEGER NOT NULL,
    key_name TEXT,
    target_tempo INTEGER,
    minutes INTEGER NOT NULL,
    piano_piece_id TEXT REFERENCES piano_pieces(id) ON DELETE SET NULL,
    measure_start INTEGER,
    measure_end INTEGER,
    completed_at INTEGER,
    created_at INTEGER NOT NULL,
    UNIQUE(day_key, exercise_key)
);

CREATE INDEX IF NOT EXISTS idx_piano_daily_day
    ON piano_daily_exercises(day_key, position);

CREATE TABLE IF NOT EXISTS piano_exercise_attempts (
    id TEXT PRIMARY KEY,
    daily_exercise_id TEXT NOT NULL REFERENCES piano_daily_exercises(id) ON DELETE CASCADE,
    started_at INTEGER,
    completed_at INTEGER NOT NULL,
    tempo INTEGER,
    correct_notes INTEGER,
    wrong_notes INTEGER,
    onset_accuracy REAL,
    duration_accuracy REAL,
    tempo_stability REAL,
    velocity_evenness REAL,
    achieved_tempo REAL,
    self_rating INTEGER CHECK (self_rating BETWEEN 1 AND 5),
    notes TEXT,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_piano_attempts_daily
    ON piano_exercise_attempts(daily_exercise_id, completed_at DESC);

-- Large files are kept on the external backup drive, not in SQLite. This
-- catalog deliberately stores paths relative to that drive's Piano archive so
-- moving the configured backup destination does not invalidate every row.
-- A compatible favorite gets a small normalized copy in piano_pieces, which
-- keeps practice available while the archive drive is unplugged.
CREATE TABLE IF NOT EXISTS media_archive_items (
    id TEXT PRIMARY KEY,
    collection TEXT NOT NULL DEFAULT 'piano',
    title TEXT NOT NULL,
    creator TEXT,
    media_type TEXT NOT NULL DEFAULT 'file',
    source_filename TEXT NOT NULL,
    relative_path TEXT NOT NULL,
    source_url TEXT,
    content_type TEXT,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT,
    practice_compatible INTEGER NOT NULL DEFAULT 0,
    favorite INTEGER NOT NULL DEFAULT 0,
    piano_piece_id TEXT REFERENCES piano_pieces(id) ON DELETE SET NULL,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    UNIQUE(collection, relative_path)
);

CREATE INDEX IF NOT EXISTS idx_media_archive_collection_updated
    ON media_archive_items(collection, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_media_archive_collection_favorite
    ON media_archive_items(collection, favorite, title COLLATE NOCASE);

-- Torrents Lunaschal added, and only what qBittorrent has no concept of.
--
-- qBittorrent is the source of truth for every fact about a torrent — progress,
-- speeds, category, share limits, where the files are — and it survives a
-- Lunaschal restart on its own. So this table deliberately mirrors none of
-- that: it holds the note you wrote and how long to keep the download, and
-- everything else is read live from the client (see backend/torrent/merge.py).
-- Nothing is duplicated, so nothing can drift.
--
-- That is also why there is no in-flight status column here and no
-- _reset_stale_torrents() in connection.py. The other long-running features
-- track work *this process* is doing, which a restart orphans; this work
-- happens in a container that outlives Flask, so there is nothing of ours to
-- strand. `name` is a snapshot kept only so a row still reads sensibly in the
-- moment between the torrent leaving the client and the reconcile pass
-- noticing.
CREATE TABLE IF NOT EXISTS torrents (
    id TEXT PRIMARY KEY,
    info_hash TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    source TEXT NOT NULL CHECK(source IN ('magnet','file')),
    magnet_uri TEXT,
    note TEXT,
    -- NULL or 0 means keep forever, which is the default. Retention is opt-in
    -- per torrent: an aged-out download is gone from disk and usually out of
    -- reach of the swarm, so it cannot be undone by re-running anything.
    retention_days INTEGER,
    added_at INTEGER NOT NULL,
    -- Copied from the client the first time we see it finished, rather than
    -- read live: retention is measured from it, and qBittorrent loses
    -- completion_on whenever its config is rebuilt.
    completed_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- Study sources: the thing on the left half of the Study desk. A book (PDF), a
-- web page archived as sanitized HTML, or a YouTube video pulled down by
-- yt-dlp. The bytes live under <STUDY_ROOT>/<id>/ and only the path is stored,
-- the same layout fanfic/meetings/paper use.
--
-- `note_path` binds the source to a note in the Notebook's own file tree
-- rather than duplicating an editor and a store: the right half of the desk is
-- NotebookEditorPane over this path.
CREATE TABLE IF NOT EXISTS study_sources (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL CHECK(kind IN ('pdf','web','youtube')),
    source_url TEXT,
    file_path TEXT,
    content_type TEXT,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    duration_seconds INTEGER,
    note_path TEXT,
    -- Mirrors fics.download_status/download_error: an import that dies with the
    -- process leaves a row here, and _reset_stale_study_imports is what makes
    -- it retryable rather than permanently 'importing'.
    import_status TEXT NOT NULL DEFAULT 'ready'
        CHECK(import_status IN ('importing','ready','error')),
    import_error TEXT,
    last_opened_at INTEGER,
    -- Where you left off. What the number *means* is decided by `kind`, which
    -- already answers it: a page number for 'pdf', seconds for 'youtube',
    -- unused for 'web' (an archived page renders inside sandbox="", so its
    -- scroll position is unreadable by design).
    position REAL,
    -- The right half of the desk has two note modes, and a source remembers
    -- which one it was last studied with. 'note' is the Notebook file above;
    -- 'paper' is a handwriting paper borrowed whole rather than modelled
    -- again -- `paper_id` is an ordinary papers(id), so the same document is
    -- reachable from the Paper tab and page creation comes with it. Nullable
    -- and created lazily on the first switch, exactly as `note_path` is: a
    -- source you only skimmed leaves no empty paper behind. ON DELETE SET NULL
    -- because deleting the paper from the Paper tab must not take the source
    -- with it, only the binding.
    paper_id TEXT REFERENCES papers(id) ON DELETE SET NULL,
    note_mode TEXT NOT NULL DEFAULT 'note' CHECK(note_mode IN ('note','paper')),
    -- The same flag papers carry, with the same lazy 4am move: when set, the
    -- user has filed this source into the Journal, and once a 4am boundary
    -- passes it leaves the library for the feed (backend/routes/study.py).
    -- The card it becomes carries the source, its bound paper's pages and its
    -- Notebook note together -- which is why a bound paper gets no card of its
    -- own; see journal_papers() in backend/routes/paper.py.
    archive_requested_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_torrents_added ON torrents(added_at DESC);
CREATE INDEX IF NOT EXISTS idx_torrents_completed ON torrents(completed_at);
CREATE INDEX IF NOT EXISTS idx_study_sources_created ON study_sources(created_at DESC);

-- The durable queue for background model work (backend/ai/jobs.py).
--
-- Replaces an in-memory ThreadPoolExecutor whose queue died with the process.
-- That was tolerable while every job ran within seconds of being submitted; it
-- stopped being tolerable once inference could be *paused* for an evening, at
-- which point "queued" has to mean something that survives a restart.
--
-- A job is data, not a captured closure: `kind` names a handler registered in
-- backend/ai/job_handlers.py and `payload` carries its arguments as JSON. That
-- is the whole reason a job can outlive the process that created it.
CREATE TABLE IF NOT EXISTS llm_jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    -- The row being enriched. Nullable because a few jobs act on nothing in
    -- particular, but where it exists it is what makes a duplicate detectable.
    target_id TEXT,
    payload TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending','running','done','error')),
    -- Times this job was preempted mid-generation for an interactive call.
    -- Past a threshold the worker runs it non-preemptibly, so a busy day
    -- cannot starve it forever -- see backend/ai/jobs.py.
    cancels INTEGER NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at INTEGER NOT NULL,
    started_at INTEGER,
    finished_at INTEGER
);

-- Drains oldest-first, and only ever looks at pending rows.
CREATE INDEX IF NOT EXISTS idx_llm_jobs_pending
    ON llm_jobs(status, created_at);
-- One pending job per (kind, target). A double-tapped save, or a retry button
-- pressed twice, must not queue the same polish twice; a *finished* job of the
-- same shape is fine, which is why this is partial rather than a plain UNIQUE.
CREATE UNIQUE INDEX IF NOT EXISTS idx_llm_jobs_unique_pending
    ON llm_jobs(kind, target_id) WHERE status = 'pending';

-- Server oddities: the recurring errors the nightly pass finds in the server's
-- own journal and in failed llm_jobs rows (backend/oddities_job.py), reported
-- at the end of the morning briefing. One row per *kind* of problem, keyed by
-- the fingerprint backend/ops/oddities.py derives from it, so "the same error
-- as yesterday" is a primary-key lookup rather than a model's judgement.
--
-- `status` moves on its own (new -> recurring -> quiet -> regressed); there is
-- no UI to dismiss one. `note` is the model's one-line reading, written once
-- and cleared only when the problem regresses -- a note revised nightly would
-- drift, the same reason the life wiki renders from facts.
CREATE TABLE IF NOT EXISTS server_oddities (
    fingerprint TEXT PRIMARY KEY,
    unit TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('traceback','error','warning')),
    template TEXT NOT NULL,
    sample TEXT NOT NULL,
    -- JSON {file, line, function} of the last frame in our own code, or NULL.
    frame TEXT,
    status TEXT NOT NULL DEFAULT 'new'
        CHECK(status IN ('new','recurring','quiet','regressed')),
    total_count INTEGER NOT NULL DEFAULT 0,
    -- How many times the most recent scan saw it; 0 when that scan did not.
    last_scan_count INTEGER NOT NULL DEFAULT 0,
    note TEXT,
    note_written_at INTEGER,
    first_seen INTEGER NOT NULL,
    last_seen INTEGER NOT NULL
);

-- Per-day counts, for "seen on 3 of the last 7 days". Pruned after 30 days.
CREATE TABLE IF NOT EXISTS server_oddity_days (
    fingerprint TEXT NOT NULL REFERENCES server_oddities(fingerprint) ON DELETE CASCADE,
    day_key TEXT NOT NULL,
    count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (fingerprint, day_key)
);

-- One row per scan. The next scan starts where this one ended, and the
-- briefing reads the newest row to say whether the check ran at all and
-- whether the journal could be read -- a scan that silently read nothing must
-- not look like a clean day.
CREATE TABLE IF NOT EXISTS server_oddity_scans (
    id TEXT PRIMARY KEY,
    since_ts INTEGER NOT NULL,
    until_ts INTEGER NOT NULL,
    journal_available INTEGER NOT NULL DEFAULT 0,
    event_count INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_server_oddity_scans_until
    ON server_oddity_scans(until_ts DESC);

-- What the offline knowledge library contains (backend/offline_knowledge/).
--
-- The ZIM files themselves stay the source of truth and are never written to;
-- this table is a cache of what a scan found, plus the two things a scan
-- cannot know: whether the user wants an archive searched, and whether it is
-- healthy. It exists because the alternative is an rglob-and-open across
-- hundreds of files on every search -- and `_resolve()` used to do exactly
-- that on every *article read* as well.
--
-- `id` is archive_id(path), the same sha prefix that is already baked into
-- every content URL and into the `evidence.archiveId` of every past chat
-- message, so adopting this table invalidates nothing. `zim_uuid` is the
-- archive's own identity: a file moved or renamed inside the root re-adopts
-- its row through it rather than silently reappearing as a new, default-on
-- archive with its health forgotten.
CREATE TABLE IF NOT EXISTS knowledge_archives (
    id TEXT PRIMARY KEY,
    zim_uuid TEXT,
    path TEXT NOT NULL,
    filename TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    language TEXT NOT NULL DEFAULT '',
    zim_date TEXT NOT NULL DEFAULT '',
    flavour TEXT NOT NULL DEFAULT '',
    size INTEGER NOT NULL DEFAULT 0,
    article_count INTEGER,
    -- Quotas are applied per kind, so one 107 GB Q&A dump cannot spend every
    -- result slot before an encyclopedia is queried. See offline_knowledge/kinds.py.
    kind TEXT NOT NULL DEFAULT 'other'
        CHECK(kind IN ('encyclopedia','qa','docs','other')),
    -- A rescan re-derives `kind`; it must not overwrite a correction the user
    -- made by hand, which is the only thing this column is for.
    kind_source TEXT NOT NULL DEFAULT 'derived'
        CHECK(kind_source IN ('derived','user')),
    -- Subject tokens ('devdocs lit'). A narrow archive is opened only when the
    -- query mentions one of them -- the difference between consulting 8 of the
    -- DevDocs collection and mmapping all ~600.
    match_terms TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    has_fulltext_index INTEGER NOT NULL DEFAULT 1,
    has_title_index INTEGER NOT NULL DEFAULT 1,
    -- 'no_fulltext' is a state, not a failure: every DevDocs archive Kiwix
    -- publishes is `_ftindex:no`, and they are still searchable by title.
    -- 'truncated' and `expected_size` are written by the downloader.
    health TEXT NOT NULL DEFAULT 'ok'
        CHECK(health IN ('ok','no_fulltext','unreadable','truncated','missing')),
    health_error TEXT,
    expected_size INTEGER,
    scanned_at INTEGER,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

-- Every search starts by asking for the enabled archives of a given kind.
CREATE INDEX IF NOT EXISTS idx_knowledge_archives_kind
    ON knowledge_archives(enabled, kind);
CREATE INDEX IF NOT EXISTS idx_knowledge_archives_uuid
    ON knowledge_archives(zim_uuid);

-- Archives being fetched from the Kiwix catalogue.
--
-- The transfer is resumable, which is the whole reason this is a table and not
-- an in-memory job: Stack Overflow is 107 GB, and a download that cannot
-- survive a restart cannot be completed on a machine anybody actually uses.
-- The row is the durable half; `backend/offline_knowledge/download.py` holds
-- the live rate and ETA in memory, the way the fanfic queue does.
CREATE TABLE IF NOT EXISTS knowledge_downloads (
    id TEXT PRIMARY KEY,
    -- The catalogue's undated slug (`devdocs_en_sinon`). Stable across builds,
    -- where `filename` carries the date (`devdocs_en_sinon_2026-08.zim`) --
    -- which is what a future "a newer build exists" check would compare.
    zim_name TEXT NOT NULL,
    filename TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    catalog_uuid TEXT NOT NULL DEFAULT '',
    meta4_url TEXT NOT NULL DEFAULT '',
    -- The mirror currently in use, out of the priority-ordered list the
    -- Metalink gave. Recorded so a failure names the host that failed.
    source_url TEXT NOT NULL DEFAULT '',
    total_bytes INTEGER,
    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT,
    md5 TEXT,
    -- sha-1 over fixed-length pieces, from the Metalink. This is what lets a
    -- resumed transfer be checked *before* its last byte: without it, a `.part`
    -- left over from a build the mirror has since rotated is only caught by the
    -- whole-file hash, after all 107 GB have been fetched again.
    piece_length INTEGER,
    pieces_sha1 TEXT,
    dest_path TEXT NOT NULL,
    -- 'verifying' is a status of its own because a transfer assembled across
    -- two sessions cannot carry an incremental hash -- the file has to be read
    -- back once it is whole.
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued','downloading','verifying','paused','done','error')),
    error TEXT,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    finished_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_knowledge_downloads_status
    ON knowledge_downloads(status, created_at DESC);

-- Library documentation packages (backend/offline_knowledge/docpacks.py): one
-- neuledge/context-format SQLite file per library version, under
-- DOCPACKS_ROOT. The file carries its own FTS5 index; this row is only what
-- the file cannot say -- where it came from and whether to search it.
-- `registry` is the package manager it was installed from ('npm', 'pip', ...)
-- or 'local' for an uploaded file.
CREATE TABLE IF NOT EXISTS knowledge_docpacks (
    id TEXT PRIMARY KEY,
    registry TEXT NOT NULL,
    name TEXT NOT NULL,
    version TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    source_url TEXT NOT NULL DEFAULT '',
    filename TEXT NOT NULL,
    size INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_knowledge_docpacks_spec
    ON knowledge_docpacks(registry, name, version);

-- The Code tab: coding tasks handed to an off-the-shelf agent (pi / omp /
-- Qwen Code) running in a sealed container on its own clone of a registered
-- repo. Lunaschal is the agent's ACP client and its model proxy, not an agent
-- itself. Design record: docs/code-agent.md; invariants: backend/codeagent/CLAUDE.md.
--
-- Files live under AGENT_ROOT (./data/agent/), outside the backup: a task's
-- clone is one `git clone` away and its result, once it matters, is a branch
-- on GitHub.
CREATE TABLE IF NOT EXISTS agent_tasks (
    id TEXT PRIMARY KEY,
    repo_id TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    prompt TEXT NOT NULL,
    -- Which agent ran it: 'pi' | 'omp' | 'qwen'. Recorded per task so the
    -- head-to-head numbers stay attributable after the default changes.
    harness TEXT NOT NULL,
    -- answering/planning/running/testing are in flight and become
    -- 'interrupted' at startup (_reset_stale_agent_tasks). answered,
    -- awaiting_plan and needs_input are waiting on the user, which survives a
    -- restart as-is. 'finished' is closed by the user rather than pushed or
    -- thrown away: its transcript stays, its container and clone do not.
    -- Widening this list means a table rebuild — see _ensure_agent_task_checks.
    status TEXT NOT NULL DEFAULT 'queued'
        CHECK(status IN ('queued','answering','answered','planning','awaiting_plan',
                         'running','needs_input','testing','done','interrupted',
                         'error','cancelled','pushed','discarded','finished')),
    -- Which half runs next when the worker picks the task up. Each phase is
    -- its own worker run, so a plan waiting hours for approval holds neither
    -- the worker nor an agent process. 'ask' is a question rather than a
    -- change: read-only like 'plan', answered rather than approved, and it can
    -- become a 'plan' once the answer shows what to change. 'finish' is a
    -- failed build being wrapped up without the agent — its work exported and
    -- tested — and is only ever queued: the run sets it back to 'build'.
    phase TEXT NOT NULL DEFAULT 'plan' CHECK(phase IN ('ask','plan','build','finish')),
    -- The agent's ACP session, resumed with session/load when it supports it.
    session_id TEXT,
    -- A revision, answer or follow-up waiting for the next run.
    pending_input TEXT,
    base_branch TEXT NOT NULL DEFAULT '',
    base_sha TEXT,
    -- The imported head in the host-owned out.git, not the agent's clone.
    head_sha TEXT,
    plan TEXT,
    summary TEXT,
    -- JSON: [{path, added, removed}] from out.git's numstat.
    diff_stat TEXT,
    -- Our own test run after the agent finished — not the agent's claim.
    test_exit INTEGER,
    test_output TEXT,
    pr_url TEXT,
    error TEXT,
    created_at INTEGER NOT NULL,
    started_at INTEGER,
    finished_at INTEGER,
    updated_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_agent_tasks_status ON agent_tasks(status, created_at);
CREATE INDEX IF NOT EXISTS idx_agent_tasks_updated ON agent_tasks(updated_at DESC);

-- Everything the agent and the proxy did, in order. The phone polls with
-- ?after=<seq>, so seq is per task and dense.
CREATE TABLE IF NOT EXISTS agent_task_events (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    -- message | thought | tool_call | tool_result | plan | status | user |
    -- proxy | permission | test. Open-ended on purpose: a new ACP update kind
    -- should be recorded, not rejected.
    kind TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at INTEGER NOT NULL,
    UNIQUE(task_id, seq)
);

-- What is waiting on the user. Separate from the event log so "anything for
-- me?" is one indexed query rather than a scan of every task's events.
CREATE TABLE IF NOT EXISTS agent_approvals (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('plan','question')),
    request TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending','approved','rejected','answered','expired')),
    response TEXT,
    created_at INTEGER NOT NULL,
    answered_at INTEGER
);

CREATE INDEX IF NOT EXISTS idx_agent_approvals_pending
    ON agent_approvals(status, created_at);

-- GitHub issues the agent filed through its `github_issue_create` lookup
-- (backend/codeagent/lookups.py). A row, not only an event, because the
-- per-task cap is counted from here: a resumed session or a restarted server
-- must not get a fresh allowance. The row is written BEFORE the request is
-- sent, with `number` and `url` (GitHub's) still NULL: if the answer is lost,
-- the issue may exist, so the row stays, counts toward the cap, and is settled
-- by looking for its id in the repository's issues. A definite refusal deletes
-- it. Clients only ever see confirmed rows.
CREATE TABLE IF NOT EXISTS agent_task_issues (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES agent_tasks(id) ON DELETE CASCADE,
    number INTEGER,
    url TEXT,
    title TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_agent_task_issues_task
    ON agent_task_issues(task_id, created_at);

-- Devices that get APNs pushes (backend/push/). One row per device token, which
-- belongs to one APNs environment: sandbox for Xcode builds, production for
-- TestFlight. Apple calling a token dead disables the row; the phone registering
-- again re-enables it. `coach` is the phone's reminders switch: the Code tab
-- notifies every enabled device, the coach only those that turned it on.
CREATE TABLE IF NOT EXISTS push_devices (
    id TEXT PRIMARY KEY,
    token TEXT NOT NULL UNIQUE,
    environment TEXT NOT NULL DEFAULT 'production'
        CHECK(environment IN ('sandbox','production')),
    platform TEXT NOT NULL DEFAULT 'ios',
    bundle_id TEXT,
    app_version TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    coach INTEGER NOT NULL DEFAULT 0,
    email INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    last_sent_at INTEGER,
    created_at INTEGER NOT NULL,
    last_seen_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL DEFAULT 0
);

-- Merged pull requests filed into the Journal (backend/github_prs/). The
-- ledger, not a mirror: a PR with a row is never journaled again, so an entry
-- the user deletes stays deleted -- which is also why entry_id has no foreign
-- key. commit_days is JSON [{day, count}] over 4am days, kept so the summary
-- job can rebuild the entry text without asking GitHub again.
CREATE TABLE IF NOT EXISTS merged_prs (
    repo TEXT NOT NULL,
    number INTEGER NOT NULL,
    title TEXT NOT NULL,
    url TEXT NOT NULL,
    body TEXT NOT NULL DEFAULT '',
    merged_at INTEGER NOT NULL,
    commit_days TEXT NOT NULL DEFAULT '[]',
    entry_id TEXT,
    summarized_at INTEGER,
    created_at INTEGER NOT NULL,
    PRIMARY KEY (repo, number)
);

-- Who produced which part of a text field -- typed by the user ('u'),
-- speech-to-text ('s', optionally naming the recording), or AI ('a') -- as JSON
-- run-lengths in Unicode code points, e.g. [["s",40,"<attachment id>"],["u",3]].
-- It is what says which text a better model could regenerate; clients also
-- colour by it. A row is trusted only while
-- `text` (what the spans were computed for) still equals the field -- a length
-- check is not enough, two edits of one length are common -- so a write that skipped
-- backend/authorship.py falls back to the field's default rule rather than
-- mis-colouring; rows that never had one use that rule too. See
-- backend/authorship.py.
CREATE TABLE IF NOT EXISTS text_authorship (
    target TEXT NOT NULL,
    row_id TEXT NOT NULL,
    field TEXT NOT NULL,
    spans TEXT NOT NULL,
    text TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (target, row_id, field)
);

CREATE TRIGGER IF NOT EXISTS text_authorship_journal_entries_delete
AFTER DELETE ON journal_entries BEGIN
    DELETE FROM text_authorship WHERE target='journal_entries' AND row_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS text_authorship_food_entries_delete
AFTER DELETE ON food_entries BEGIN
    DELETE FROM text_authorship WHERE target='food_entries' AND row_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS text_authorship_spending_logs_delete
AFTER DELETE ON spending_logs BEGIN
    DELETE FROM text_authorship WHERE target='spending_logs' AND row_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS text_authorship_ideas_delete
AFTER DELETE ON ideas BEGIN
    DELETE FROM text_authorship WHERE target='ideas' AND row_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS text_authorship_messages_delete
AFTER DELETE ON messages BEGIN
    DELETE FROM text_authorship WHERE target='messages' AND row_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS text_authorship_todos_delete
AFTER DELETE ON todos BEGIN
    DELETE FROM text_authorship WHERE target='todos' AND row_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS text_authorship_chat_todos_delete
AFTER DELETE ON chat_todos BEGIN
    DELETE FROM text_authorship WHERE target='chat_todos' AND row_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS text_authorship_writing_chapters_delete
AFTER DELETE ON writing_chapters BEGIN
    DELETE FROM text_authorship WHERE target='writing_chapters' AND row_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS text_authorship_writing_context_docs_delete
AFTER DELETE ON writing_context_docs BEGIN
    DELETE FROM text_authorship WHERE target='writing_context_docs' AND row_id=OLD.id;
END;
-- What the away profile has done to the desktop (backend/away/): one row.
-- `applied` is the profile the machine is in NOW, not the one wanted — it only
-- moves after the apps were closed and the model swapped, so a crash half way
-- leaves 'home' with the snapshot still there to finish from. `snapshot` is the
-- JSON list of windows closed on the way out, kept until every one is back, so
-- a restart while away still knows what to reopen. `home_model` is the chat
-- alias to return to, `applied_model` the one it was replaced with: the model is
-- restored only while that is still the one in use, whatever the setting says by
-- then. `pending_since` is when the phone was first seen away,
-- cleared the moment it is seen home — the delay before acting is counted from it.
CREATE TABLE IF NOT EXISTS away_profile_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    applied TEXT NOT NULL DEFAULT 'home' CHECK (applied IN ('home','away')),
    pending_since INTEGER,
    applied_at INTEGER,
    home_model TEXT,
    applied_model TEXT,
    snapshot TEXT,
    last_error TEXT,
    updated_at INTEGER,
    retry_after INTEGER
);

CREATE TRIGGER IF NOT EXISTS text_authorship_calendar_events_delete
AFTER DELETE ON calendar_events BEGIN
    DELETE FROM text_authorship WHERE target='calendar_events' AND row_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS text_authorship_notes_to_self_delete
AFTER DELETE ON notes_to_self BEGIN
    DELETE FROM text_authorship WHERE target='notes_to_self' AND row_id=OLD.id;
END;
CREATE TRIGGER IF NOT EXISTS text_authorship_learning_cards_delete
AFTER DELETE ON learning_cards BEGIN
    DELETE FROM text_authorship WHERE target='learning_cards' AND row_id=OLD.id;
END;

-- YouTube watch history, read off youtube.com/feed/history by the browser
-- extension's control tab (extension/youtube.html) — the browser is the one
-- signed in, and that page is account-wide, so a video watched on the phone or
-- the TV is in it too. One row per video per day it was watched: the page
-- lists a rewatch on a later day as its own line, and a rewatch the same day
-- is the same row. `watched_day` is the calendar date YouTube's section
-- heading named (it publishes no clock times); the rowid, which the ingest
-- assigns oldest-first, is what orders a day.
--
-- `journal_entry_id` is set by journal attach_link when a video is attached to
-- an entry, wherever the link came from — so "journaled" is a fact about the
-- video rather than about which button was pressed. The download itself is the
-- existing journal YouTube import; nothing here fetches video.
CREATE TABLE IF NOT EXISTS youtube_watch_history (
    id TEXT PRIMARY KEY,
    video_id TEXT NOT NULL,
    watched_day TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    channel TEXT,
    duration_s INTEGER,
    progress INTEGER,
    first_seen_at INTEGER NOT NULL,
    last_seen_at INTEGER NOT NULL,
    journal_entry_id TEXT REFERENCES journal_entries(id) ON DELETE SET NULL,
    dismissed_at INTEGER,
    UNIQUE (video_id, watched_day)
);
CREATE INDEX IF NOT EXISTS idx_youtube_watch_history_day
    ON youtube_watch_history(watched_day DESC);
CREATE INDEX IF NOT EXISTS idx_youtube_watch_history_video
    ON youtube_watch_history(video_id);
