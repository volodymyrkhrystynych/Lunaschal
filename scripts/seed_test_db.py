"""Build/refresh the test-environment seed database.

Reads `DATABASE_URL` and the feature `*_ROOT`/`SHORTCUTS_PATH` env vars exactly
like the app does (backend/db/connection.py, backend/storage.py) — don't pass
paths as flags, so this script and the app it seeds for can never disagree
about where the data lives. Meant to be invoked via test-env.sh, which exports
all of them pointed at a scratch directory; run directly it refuses to start
unless they're all set, so a bare `python scripts/seed_test_db.py` can never
wipe the real ./data/lunaschal.db.

    DATABASE_URL=data/test-run/lunaschal-test.db \
    FANFIC_ROOT=data/test-run/fanfic ... \
    .venv/bin/python scripts/seed_test_db.py

Idempotent by deletion, not by upsert: always wipes the target DB + scratch
media dirs and rebuilds from scratch. Realistic-but-small — a handful of rows
per feature, enough to click through every view, not exhaustive coverage
(that's what backend/tests/ is for).
"""
import hashlib
import json
import os
import shutil
import sys
import time
import wave
from pathlib import Path

REQUIRED_ENV_VARS = [
    'DATABASE_URL', 'FANFIC_ROOT', 'MEETINGS_ROOT', 'JOURNAL_ROOT',
    'JOURNAL_DRAFTS_ROOT', 'LIFESTYLE_ROOT', 'FOOD_ROOT', 'CALENDAR_ROOT', 'SPENDING_ROOT', 'RECIPE_ROOT',
    'CHAT_ROOT', 'PAPER_ROOT', 'WRITING_ROOT', 'JOBS_ROOT', 'NEWSPAPERS_ROOT', 'NEWSPAPERS_ARCHIVE_ROOT',
    'NOTEBOOK_ROOT', 'EMAIL_MEDIA_ROOT', 'PIANO_ROOT', 'PIANO_ARCHIVE_ROOT',
    'FILES_ROOT', 'TORRENT_ROOT', 'STUDY_ROOT', 'STUDY_ARCHIVE_ROOT',
    'DOCPACKS_ROOT', 'SHORTCUTS_PATH',
]


def _check_env() -> None:
    missing = [v for v in REQUIRED_ENV_VARS if not os.environ.get(v)]
    if missing:
        sys.exit(
            'seed_test_db.py refuses to run with these unset: '
            f'{", ".join(missing)}\n'
            'Run it via ./test-env.sh, which exports all of them pointed at a '
            'scratch directory — running this script bare risks wiping the '
            'real ./data/lunaschal.db and production media.'
        )


_check_env()

# Repo root on sys.path so `backend.*` imports resolve when this is run
# directly (`python scripts/seed_test_db.py`), matching pytest.ini's
# `pythonpath = .` for the same reason.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from ulid import ULID  # noqa: E402  (after the env-var guard, on purpose)
from PIL import Image, ImageDraw  # noqa: E402

from backend.day_boundary import day_bounds, day_key_for  # noqa: E402
from backend.db import connection  # noqa: E402
from backend.storage import IdScopedStorage  # noqa: E402
from backend.tags import tags_json  # noqa: E402

DAY = 86400


def new_id() -> str:
    return str(ULID())


def today_key(days_ago: int = 0) -> str:
    """The app's notion of "today", not the wall clock's.

    Days roll over at 4am (backend/day_boundary.py), and the routes that read a
    `date`/`day_key` column for today go through day_key_for(). Seeding
    time.strftime('%Y-%m-%d') instead looks identical all afternoon and then
    silently seeds tomorrow's key between midnight and 4am — the demo comes up
    with an empty calorie log and an empty todo bar for anyone who runs it late
    at night.
    """
    return day_key_for(int(time.time()) - days_ago * DAY)


def ts(days_ago: int = 0, hours_ago: int = 0) -> int:
    return int(time.time()) - days_ago * DAY - hours_ago * 3600


def filed_day(days_ago: int = 2, worked_hour: int = 16) -> tuple[int, int]:
    """A (flagged_at, worked_on_at) pair inside one finished 4am day.

    For the two things that move into the Journal on the next 4am boundary: a
    paper and a study source. Both timestamps have to sit inside the same
    logical day and be older than the last 4am, or the item stays in its
    explorer and the demo Journal shows nothing. day_bounds, not a wall-clock
    date, for the reason today_key() gives above.
    """
    start, _ = day_bounds(today_key(days_ago))
    # Flagged on opening, mid-morning; worked on until `worked_hour` hours into
    # the day -- the gap the Journal timestamp exists to show
    # (backend/journal_moment.py). Callers stagger that hour so the demo feed
    # shows the two cards interleaved with the day's entries rather than
    # stacked at one instant.
    return start + 5 * 3600, start + worked_hour * 3600


def placeholder_image(path: Path, label: str, size=(640, 400), color=(90, 110, 140)) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new('RGB', size, color)
    draw = ImageDraw.Draw(img)
    draw.text((size[0] // 2, size[1] // 2), label, fill=(255, 255, 255), anchor='mm')
    img.save(path, 'JPEG', quality=80)


def placeholder_audio(path: Path, seconds: float = 0.5) -> None:
    """A real (silent) WAV, so anything that probes the file finds a valid one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), 'wb') as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b'\x00\x00' * int(16000 * seconds))


def placeholder_text(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding='utf-8')


def placeholder_pdf(path: Path, pages: list[str]) -> None:
    """A real multi-page PDF, because the Study tab renders it with pdf.js
    rather than handing it to the browser — a stub file would fail to parse and
    the viewer would show its error state instead of the feature."""
    path.parent.mkdir(parents=True, exist_ok=True)
    images = []
    for label in pages:
        img = Image.new('RGB', (1240, 1754), (250, 249, 246))  # A4 at 150dpi
        draw = ImageDraw.Draw(img)
        draw.text((620, 877), label, fill=(40, 40, 40), anchor='mm')
        images.append(img)
    images[0].save(path, 'PDF', save_all=True, append_images=images[1:])


# journal_voice_drafts is the one media feature whose storage module keeps its
# IdScopedStorage private (backend/journal/voice_drafts.py), so the same layout
# is rebuilt here from the same class rather than reaching for the underscore.
voice_draft_storage = IdScopedStorage('JOURNAL_DRAFTS_ROOT', './data/journal_drafts')


def wipe_scratch() -> None:
    db_path = Path(os.environ['DATABASE_URL'])
    for suffix in ('', '-wal', '-shm'):
        p = Path(str(db_path) + suffix)
        if p.exists():
            p.unlink()
    for var in REQUIRED_ENV_VARS:
        if var in ('DATABASE_URL', 'SHORTCUTS_PATH'):
            continue
        root = Path(os.environ[var])
        if root.exists():
            shutil.rmtree(root)
    shortcuts_path = Path(os.environ['SHORTCUTS_PATH'])
    if shortcuts_path.exists():
        shortcuts_path.unlink()


def entry_weather(when: int, lat: float, lon: float, *, temperature: float, code: int,
                  apparent: float, wind: float, gust: float) -> str:
    """The snapshot backend/weather/entry.py stores on an entry, as JSON."""
    from backend.weather.entry import is_windy
    hour = when - when % 3600
    return json.dumps({
        'hourTs': hour, 'weatherCode': code, 'temperatureC': temperature, 'apparentC': apparent,
        'humidityPct': 70.0, 'windKmh': wind, 'gustKmh': gust, 'windy': is_windy(wind, gust),
        'isDay': 7 <= time.localtime(hour).tm_hour < 19, 'latitude': lat, 'longitude': lon,
    })


def seed_journal(db):
    from backend.journal.storage import attachment_dir, attachment_path

    # The last two are located, the first is not: asking for a location is an
    # explicit press of the composer's button, so a feed where every entry has
    # a map pill would misrepresent what this looks like in use.
    entries = [
        (new_id(), 'Morning pages', 'Woke up early and got a good hour of writing in before the day got noisy. Feeling optimistic about the week.', ['journal', 'writing'], 6, None),
        (new_id(), 'Long walk', 'Took the long way home along the river. Cold enough to see my breath, which always makes a walk feel like an event rather than a chore.', ['journal', 'outside'], 3, (43.6512, -79.3670)),
        (new_id(), '', 'Quick note: need to call the dentist back about rescheduling. Also finally fixed the squeaky drawer in the kitchen.', ['journal'], 1, (43.6629, -79.3957)),
    ]
    # Every entry has weather: an unlocated one gets the weather card's location.
    # The walk is the windy, feels-colder-than-it-is one.
    weathers = [
        dict(temperature=11.0, code=1, apparent=9.5, wind=8.0, gust=15.0),
        dict(temperature=3.0, code=3, apparent=-2.5, wind=34.0, gust=58.0),
        dict(temperature=17.0, code=61, apparent=16.0, wind=12.0, gust=20.0),
    ]
    for (entry_id, title, content, tags, days_ago, coords), weather in zip(entries, weathers):
        latitude, longitude = coords if coords else (None, None)
        db.execute(
            'INSERT INTO journal_entries (id, content, raw_content, title, tags,'
            ' latitude, longitude, weather, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (entry_id, content, content, title, tags_json(tags), latitude, longitude,
             entry_weather(ts(days_ago), *(coords or (43.6532, -79.3832)), **weather),
             ts(days_ago), ts(days_ago)),
        )

    # One image attachment on the oldest entry.
    attachment_id = new_id()
    entry_id = entries[-1][0]
    d = attachment_dir(attachment_id)
    d.mkdir(parents=True, exist_ok=True)
    img_path = attachment_path(attachment_id, 'jpg')
    placeholder_image(img_path, 'kitchen drawer')
    # Located from the entry rather than from EXIF, which is what a photo taken
    # through the camera actually looks like — the placeholder has no GPS tags
    # and neither does an iPhone camera capture handed to the browser.
    #
    # The EXIF block is written by hand for the same reason: the placeholder is
    # generated by Pillow and carries no tags at all, so a seeded photo would
    # come back with null metadata and nothing to look at. This is the shape a
    # real phone capture produces (backend/food/exif.py's extract_exif_block),
    # minus the GPS map the camera path does not supply.
    db.execute(
        'INSERT INTO journal_attachments (id, entry_id, kind, name, path, mime, size, position,'
        ' latitude, longitude, exif, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (attachment_id, entry_id, 'image', 'fixed drawer', str(img_path), 'image/jpeg',
         img_path.stat().st_size, 0, entries[-1][5][0], entries[-1][5][1],
         json.dumps({
             'ImageWidth': 1280, 'ImageHeight': 960,
             'Make': 'Apple', 'Model': 'iPhone 15 Pro',
             'LensModel': 'iPhone 15 Pro back triple camera 6.765mm f/1.78',
             'Software': '17.4.1', 'Orientation': 1,
             'DateTimeOriginal': '2026:03:14 09:41:02',
             'ExposureTime': 0.0166, 'FNumber': 1.78,
             'ISOSpeedRatings': 125, 'FocalLength': 6.765, 'Flash': 16,
         }),
         ts(1)),
    )
    # Taken the day before it was attached, and a Live Photo: the clip beside
    # the still is placeholder bytes for the same reason the YouTube video below
    # is — nothing in the demo decodes it.
    motion = d / 'motion.mov'
    motion.write_bytes(b'\x00\x00\x00 ftypqt  ')
    db.execute(
        "UPDATE journal_attachments SET captured_at=?, motion_path=?,"
        " motion_mime='video/quicktime', motion_size=? WHERE id=?",
        (ts(2), str(motion), motion.stat().st_size, attachment_id),
    )

    # A clip from the phone's camera roll on the same entry, with the poster and
    # length the upload route reads off it with ffmpeg.
    clip_id = new_id()
    clip_path = attachment_path(clip_id, 'mov')
    clip_path.parent.mkdir(parents=True, exist_ok=True)
    clip_path.write_bytes(b'\x00\x00\x00 ftypqt  ')
    clip_thumb = clip_path.parent / 'thumb.jpg'
    placeholder_image(clip_thumb, 'drawer, open', size=(640, 360))
    db.execute(
        'INSERT INTO journal_attachments (id, entry_id, kind, name, path, mime, size,'
        ' position, duration_seconds, thumb_path, captured_at, created_at)'
        " VALUES (?, ?, 'video', 'drawer slides', ?, 'video/quicktime', ?, 1, 14, ?, ?, ?)",
        (clip_id, entry_id, str(clip_path), clip_path.stat().st_size,
         str(clip_thumb), ts(2), ts(1)),
    )

    # The screenshot shortcut's main shape: several captures collected into
    # one text-free journal entry, ordered and named by their local capture
    # time. Fixed offsets inside today's 4am-anchored day make this stable even
    # when the seed is rebuilt between midnight and 4am.
    screenshot_entry_id = new_id()
    day_start, _ = day_bounds(today_key())
    screenshot_captures = [
        (day_start + 12 * 3600 + 2 * 60 + 11, 'Entering the ruins', (73, 91, 126)),
        (day_start + 12 * 3600 + 47 * 60 + 28, 'Found the hidden chamber', (91, 73, 126)),
        (day_start + 14 * 3600 + 5 * 60 + 44, 'Boss fight', (126, 73, 82)),
        (day_start + 15 * 3600 + 12 * 60 + 9, 'Victory screen', (73, 126, 101)),
    ]
    db.execute(
        'INSERT INTO journal_entries (id, content, raw_content, title, tags,'
        ' created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (screenshot_entry_id, '', None, 'Screenshots', None,
         screenshot_captures[0][0], screenshot_captures[-1][0]),
    )
    for position, (captured_at, label, color) in enumerate(screenshot_captures):
        screenshot_id = new_id()
        screenshot_path = attachment_path(screenshot_id, 'jpg')
        captured_local = time.localtime(captured_at)
        placeholder_image(screenshot_path, label, size=(720, 405), color=color)
        db.execute(
            'INSERT INTO journal_attachments ('
            ' id, entry_id, kind, name, path, mime, size, position, created_at)'
            " VALUES (?, ?, 'image', ?, ?, 'image/jpeg', ?, ?, ?)",
            (screenshot_id, screenshot_entry_id,
             time.strftime('%Y-%m-%d %H:%M:%S', captured_local),
             str(screenshot_path), screenshot_path.stat().st_size, position,
             captured_at),
        )

    # Yesterday's bare screenshot exercises Chat's context suggestion modal.
    context_id, context_photo = new_id(), new_id()
    from datetime import date, timedelta
    yesterday = (date.fromisoformat(today_key()) - timedelta(days=1)).isoformat()
    context_at = day_bounds(yesterday)[0] + 12 * 3600
    context_path = attachment_path(context_photo, 'jpg')
    placeholder_image(context_path, 'A game worth remembering', size=(720, 405))
    db.execute(
        'INSERT INTO journal_entries (id, content, title, context_prompt_day, context_prompt_status, created_at, updated_at)'
        " VALUES (?, '', 'Game night', ?, 'pending', ?, ?)",
        (context_id, today_key(), context_at, context_at),
    )
    db.execute(
        'INSERT INTO journal_attachments (id, entry_id, kind, name, path, mime, created_at)'
        " VALUES (?, ?, 'image', 'Game night screenshot', ?, 'image/jpeg', ?)",
        (context_photo, context_id, str(context_path), context_at),
    )

    # A YouTube video watched and commented on: the entry is the commentary,
    # the attachment is what was watched. `import_status='ready'`, never
    # 'importing' — the startup orphan sweep rewrites that one
    # (connection.py's _reset_stale_journal_youtube_imports).
    from backend.journal import archive as journal_archive

    video_id = new_id()
    video_entry = entries[0][0]
    try:
        video_dir = journal_archive.video_dir(video_id, create=True)
    except Exception:
        # No archive root configured (./test-env.sh exports one). The rest of
        # the journal still seeds; only the video card is missing.
        video_dir = None
    if video_dir is not None:
        video_dir.mkdir(parents=True, exist_ok=True)
        video_path = video_dir / 'video.mp4'
        # Not a playable file — nothing in the demo decodes it, and shipping a
        # real video in a public repo is a different kind of problem.
        video_path.write_bytes(b'\x00\x00\x00 ftypmp42')
        thumb = attachment_path(video_id, 'jpg')
        thumb.parent.mkdir(parents=True, exist_ok=True)
        placeholder_image(thumb, 'neural networks', size=(640, 360))
        db.execute(
            'INSERT INTO journal_attachments (id, entry_id, kind, name, path, mime,'
            ' size, position, transcript, transcript_status, description,'
            ' description_status, source_url, duration_seconds, thumb_path,'
            ' import_status, created_at)'
            " VALUES (?,?,'youtube',?,?,'video/mp4',?,?,?,'done',?,'done',?,?,?,'ready',?)",
            (
                video_id, video_entry, 'But what is a neural network?',
                str(video_path), video_path.stat().st_size, 1,
                'a neural network is a function\nthat you train with gradient descent',
                'A walk through what a neural network is as a mathematical object, '
                'building up from single neurons to layers and ending on how '
                'gradient descent adjusts the weights.',
                'https://www.youtube.com/watch?v=aircAruvnKk', 1140,
                str(thumb), ts(6),
            ),
        )

    # Two shared web pages (backend/journal/web_archive.py): one the browser
    # printed, one it found behind a login. Never 'queued' — that is a page
    # still waiting for the extension, and the demo has no browser coming.
    from weasyprint import HTML

    page_id = new_id()
    page_pdf = attachment_path(page_id, 'pdf')
    page_pdf.parent.mkdir(parents=True, exist_ok=True)
    page_text = ('How bridges stand. An arch carries its load as compression, '
                 'pushing outward into its abutments rather than bending.')
    page_pdf.write_bytes(HTML(string=f'<h1>How bridges stand</h1><p>{page_text}</p>').write_pdf())
    page_thumb = attachment_path(page_id, 'jpg')
    placeholder_image(page_thumb, 'How bridges stand', size=(640, 360))
    db.execute(
        'INSERT INTO journal_attachments (id, entry_id, kind, name, path, mime,'
        ' size, position, transcript, transcript_status, source_url, thumb_path,'
        ' import_status, created_at)'
        " VALUES (?,?,'webpage',?,?,'application/pdf',?,2,?,'done',?,?,'ready',?)",
        (page_id, entries[0][0], 'How bridges stand', str(page_pdf),
         page_pdf.stat().st_size, page_text,
         'https://example.com/articles/how-bridges-stand', str(page_thumb), ts(6)),
    )
    db.execute(
        'INSERT INTO journal_attachments (id, entry_id, kind, name, path, position,'
        ' source_url, import_status, import_error, created_at)'
        " VALUES (?,?,'webpage',?,'',3,?,'login_required',?,?)",
        (new_id(), entries[0][0], 'https://example.com/members/annual-report',
         'https://example.com/members/annual-report',
         'This page needs a login, even in your browser — not archived.', ts(6)),
    )

    # Curated tags: user-defined in Settings → Tags, applied to entries by a
    # background classifier. Seed the tag plus one match so the Journal filter
    # pills have something to filter by without the scan ever running.
    tag_ids = []
    for name in ('gratitude', 'health'):
        tag_id = new_id()
        tag_ids.append(tag_id)
        db.execute(
            'INSERT INTO curated_tags (id, name, created_at) VALUES (?, ?, ?)',
            (tag_id, name, ts(25)),
        )
    db.execute(
        'INSERT INTO journal_entry_curated_tags (entry_id, tag_id) VALUES (?, ?)',
        (entries[0][0], tag_ids[0]),
    )
    db.execute(
        'INSERT INTO journal_entry_curated_tags (entry_id, tag_id) VALUES (?, ?)',
        (entries[-1][0], tag_ids[1]),
    )

    # Two voice drafts. 'processing' is deliberately avoided — the startup
    # sweep flips that to 'error' — and the 'done' one alone would leave the
    # drafts dropdown empty, since list_drafts() shows only status != 'done'
    # (a done draft is already a journal entry in the feed).
    drafts = [
        ('done', '["Took the long way home along the river."]', entries[1][0], None),
        ('error', None, None, 'Transcription failed: no speech detected.'),
    ]
    for status, candidates, entry_id_ref, error in drafts:
        draft_id = new_id()
        draft_path = voice_draft_storage.dir(draft_id) / 'draft.wav'
        placeholder_audio(draft_path)
        db.execute(
            'INSERT INTO journal_voice_drafts (id, path, mime, size, status, error, candidates, '
            'entry_id, created_at, completed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (draft_id, str(draft_path), 'audio/wav', draft_path.stat().st_size, status, error,
             candidates, entry_id_ref, ts(3), ts(3)),
        )
    return [e[0] for e in entries] + [screenshot_entry_id]


def seed_calendar(db, journal_ids):
    from backend import calendar_media

    today = time.strftime('%Y-%m-%d')
    yesterday = time.strftime('%Y-%m-%d', time.localtime(time.time() - DAY))
    next_week = time.strftime('%Y-%m-%d', time.localtime(time.time() + 7 * DAY))

    past_id = new_id()
    db.execute(
        'INSERT INTO calendar_events (id, title, description, date, time, end_time, all_day, tags, journal_id, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?, ?)',
        (past_id, 'Dentist checkup', 'Routine cleaning', yesterday, '10:00', '10:30', tags_json(['health']), journal_ids[-2], ts(1)),
    )
    db.execute(
        'INSERT INTO calendar_journal_links (id, calendar_event_id, journal_entry_id, created_at) VALUES (?, ?, ?, ?)',
        (new_id(), past_id, journal_ids[-2], ts(1)),
    )
    # The completed run behind the multi-image screenshot card seeded above.
    # It stays closed so a real shortcut press in the demo starts fresh rather
    # than appending to fixture data.
    capture_bounds = db.execute(
        'SELECT MIN(created_at), MAX(created_at) FROM journal_attachments'
        ' WHERE entry_id=?',
        (journal_ids[-1],),
    ).fetchone()
    captured_start, captured_end = capture_bounds[0], capture_bounds[1]
    start_local = time.localtime(captured_start)
    end_local = time.localtime(captured_end)
    screenshot_event_id = new_id()
    db.execute(
        'INSERT INTO calendar_events (id, title, date, time, end_time, journal_id, created_at)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?)',
        (screenshot_event_id, 'Screenshots',
         time.strftime('%Y-%m-%d', start_local), time.strftime('%H:%M', start_local),
         time.strftime('%H:%M', end_local), journal_ids[-1], captured_end),
    )
    db.execute(
        'INSERT INTO journal_screenshot_sessions('
        ' entry_id, calendar_event_id, is_open, first_captured_at, last_captured_at,'
        ' first_local_date, first_local_time, last_local_date, last_local_time,'
        ' created_at, updated_at) VALUES (?,?,0,?,?,?,?,?,?,?,?)',
        (journal_ids[-1], screenshot_event_id, captured_start, captured_end,
         time.strftime('%Y-%m-%d', start_local), time.strftime('%H:%M:%S', start_local),
         time.strftime('%Y-%m-%d', end_local), time.strftime('%H:%M:%S', end_local),
         captured_start, captured_end),
    )
    # An event made from an entry's photos (backend/journal/photo_events.py),
    # with the ledger row that says what the app wrote to it.
    photo = db.execute(
        "SELECT entry_id, captured_at FROM journal_attachments WHERE kind='image'"
        ' AND captured_at IS NOT NULL AND is_screenshot=0 ORDER BY created_at LIMIT 1'
    ).fetchone()
    photo_day = day_key_for(photo['captured_at'])
    start = time.localtime(photo['captured_at'])
    written = {
        'title': 'Fixing the drawer',
        'date': time.strftime('%Y-%m-%d', start),
        'time': time.strftime('%H:%M', start),
        'end_time': time.strftime('%H:%M', time.localtime(photo['captured_at'] + 45 * 60)),
    }
    photo_event_id = new_id()
    db.execute(
        'INSERT INTO calendar_events (id, title, date, time, end_time, journal_id, created_at)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?)',
        (photo_event_id, written['title'], written['date'], written['time'],
         written['end_time'], photo['entry_id'], photo['captured_at']),
    )
    db.execute(
        'INSERT INTO journal_photo_events (entry_id, day, calendar_event_id, written, updated_at)'
        ' VALUES (?, ?, ?, ?, ?)',
        (photo['entry_id'], photo_day, photo_event_id, json.dumps(written), photo['captured_at']),
    )
    # The run's images came through the shortcut, so they carry the flag that
    # gets them the transcribing caption prompt, and the entry has the nightly
    # description the briefing reads in place of its empty body.
    db.execute('UPDATE journal_attachments SET is_screenshot=1 WHERE entry_id=?',
               (journal_ids[-1],))
    db.execute(
        'UPDATE journal_entries SET digest=?, digest_inputs_hash=?, digested_at=? WHERE id=?',
        ('They took a run of screenshots while comparing two standing desks on a '
         'retailer\'s site — the "Uplift V2" at $799 and the "Flexispot E7" at $649 — '
         'including the E7\'s spec table (lift capacity 355 lb, height 22.8"–48.4") '
         'and a review that called its motor "quiet enough for calls".',
         'seed', captured_end, journal_ids[-1]),
    )
    db.execute(
        'INSERT INTO calendar_events (id, title, description, date, time, end_time, all_day, tags, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)',
        (new_id(), 'Team sync', 'Weekly check-in', today, '14:00', '14:30', tags_json(['work']), ts(0)),
    )
    db.execute(
        'INSERT INTO calendar_events (id, title, description, date, all_day, tags, created_at) '
        'VALUES (?, ?, ?, ?, 1, ?, ?)',
        (new_id(), "Friend's birthday", '', next_week, tags_json(['family']), ts(0)),
    )
    gym_id = new_id()
    db.execute(
        'INSERT INTO calendar_events '
        '(id, title, description, date, time, all_day, tags, created_at, repeat_freq, repeat_interval, repeat_byweekday) '
        'VALUES (?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)',
        (gym_id, 'Gym', 'Leg day', today, '07:00', tags_json(['exercise']), ts(0), 'weekly', 1, '1,3,5'),
    )
    # An event spoken into its form: the title came from the transcript.
    spoken_id = new_id()
    db.execute(
        'INSERT INTO calendar_events (id, title, description, date, time, end_time, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        (spoken_id, 'Walk along the lake', 'Walked along the lake with Sam after lunch.',
         yesterday, '13:00', '13:45', ts(1)),
    )
    clip_id = new_id()
    clip_path = calendar_media.recording_path(spoken_id, clip_id, 'wav')
    placeholder_audio(clip_path)
    db.execute(
        'INSERT INTO calendar_recordings (id, event_id, path, mime, transcript, transcript_status, created_at) '
        "VALUES (?, ?, ?, ?, ?, 'done', ?)",
        (clip_id, spoken_id, str(clip_path), 'audio/wav',
         'Walked along the lake with Sam after lunch.', ts(1)),
    )
    # Both exception kinds on the recurring event, so the "this occurrence
    # only" edit paths have something to render.
    skipped = time.strftime('%Y-%m-%d', time.localtime(time.time() + 7 * DAY))
    moved = time.strftime('%Y-%m-%d', time.localtime(time.time() + 14 * DAY))
    db.execute(
        'INSERT INTO calendar_event_exceptions (id, event_id, date, action, created_at) '
        'VALUES (?, ?, ?, ?, ?)',
        (new_id(), gym_id, skipped, 'skip', ts(0)),
    )
    db.execute(
        'INSERT INTO calendar_event_exceptions (id, event_id, date, action, new_date, new_time, new_end_time, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (new_id(), gym_id, moved, 'move', moved, '18:00', '19:00', ts(0)),
    )


def seed_learning(db):
    folder_id = new_id()
    db.execute(
        'INSERT INTO learning_folders (id, name, position, created_at, updated_at) VALUES (?, ?, 0, ?, ?)',
        (folder_id, 'Spanish vocab', ts(20), ts(20)),
    )
    cards = [
        ('What is "the bridge" in Spanish?', 'el puente', 'active', ts(2)),
        ('What is "to forget" in Spanish?', 'olvidar', 'active', ts(1)),
        ('What is "nevertheless" in Spanish?', 'sin embargo', 'pending', None),
    ]
    card_ids = []
    for question, answer, state, due in cards:
        card_id = new_id()
        card_ids.append(card_id)
        db.execute(
            'INSERT INTO learning_cards (id, folder_id, question, answer, state, due, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (card_id, folder_id, question, answer, state, due, ts(20), ts(2)),
        )
    db.execute(
        'INSERT INTO learning_reviews (id, card_id, rating, user_answer, created_at) VALUES (?, ?, ?, ?, ?)',
        (new_id(), card_ids[0], 3, 'el puente', ts(2)),
    )
    # One graded attempt (card_id is UNIQUE here — it's the in-progress answer
    # for a card, not a history) and one revision of a card the verification
    # pass corrected.
    db.execute(
        'INSERT INTO learning_attempts (id, card_id, mode, answer, answer_mode, grade_status, '
        'coverage, suggested_rating, normalized_answer, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (new_id(), card_ids[1], 'answered', 'olvidar', 'typed', 'done',
         '[{"claim": "olvidar", "covered": true}]', 3, 'olvidar', ts(1), ts(1)),
    )
    db.execute(
        'INSERT INTO learning_revisions (id, old_card_id, new_card_id, trigger_type, old_answer, '
        'new_answer, diff, is_semantic, sources, note, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (new_id(), card_ids[0], card_ids[0], 'manual_edit', 'el puento', 'el puente',
         '- el puento\n+ el puente', 0, None, 'Typo in the original answer.', ts(2)),
    )
    seed_review_card(db)
    seed_learning_lessons(db)


def seed_learning_lessons(db):
    """Two lessons from a coding agent's daily learnings file: one carded into
    a pending scenario card, one the judge found already covered."""
    from backend.learning.lessons import CARD_TAG, SOURCE_TYPE, lesson_hash

    carded_id, covered_id = new_id(), new_id()
    lessons = [
        (carded_id, 'Recursive functions need a depth limit',
         '- **Failure it prevents:** a cycle in the data recurses until the stack overflows.\n'
         '- **When it does not apply:** the input is a tree the code built itself.',
         'carded', None, None, 1),
        (covered_id, 'Retries need a cap and backoff',
         '- **Failure it prevents:** a dead dependency gets hammered forever.',
         'covered', None, 'An existing card already asks about unbounded retries.', 0),
    ]
    retry_card = new_id()
    db.execute(
        'INSERT INTO learning_cards (id, question, answer, state, due, created_at, updated_at)'
        " VALUES (?, ?, ?, 'active', ?, ?, ?)",
        (retry_card, 'A client retries a failed request in a loop. What two limits does it need?',
         'A maximum number of attempts and a growing delay between them.', ts(1), ts(5), ts(5)),
    )
    for lesson_id, title, body, status, _, reason, count in lessons:
        db.execute(
            'INSERT INTO learning_lessons (id, source, source_name, title, body, content_hash,'
            ' status, covered_by, reason, card_count, created_at, processed_at)'
            " VALUES (?, 'inbox', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (lesson_id, f'{today_key(1)}.md', title, body, lesson_hash(title, body), status,
             retry_card if status == 'covered' else None, reason, count, ts(1), ts(1)),
        )
    db.execute(
        'INSERT INTO learning_cards (id, question, answer, state, tags, source_type, source_id,'
        " created_at, updated_at) VALUES (?, ?, ?, 'pending', ?, ?, ?, ?, ?)",
        (new_id(),
         'A function follows user-defined links between documents to build a summary. What can go wrong?',
         'Two documents linking to each other recurse forever. Add a depth limit or a visited set.',
         tags_json([CARD_TAG]), SOURCE_TYPE, carded_id, ts(1), ts(1)),
    )


def seed_review_card(db):
    """A notebook saved For review on the iPad: a journal entry whose pages are
    two images, and the review card that shows them. Due now rather than at
    the next 4am a real one starts at, so the demo deck has one to read."""
    from backend.journal.storage import attachment_dir, attachment_path
    from backend.learning.review_cards import SOURCE_TYPE, ensure_review_folder

    entry_id = new_id()
    db.execute(
        'INSERT INTO journal_entries (id, content, raw_content, title, tags, created_at, updated_at)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?)',
        (entry_id, '', None, 'Fern life cycle', tags_json(['study']), ts(3), ts(3)),
    )
    for position, label in enumerate(['Notes p1: spores, prothallus', 'Notes p2: sporophyte']):
        attachment_id = new_id()
        attachment_dir(attachment_id).mkdir(parents=True, exist_ok=True)
        img_path = attachment_path(attachment_id, 'jpg')
        placeholder_image(img_path, label, size=(768, 1024), color=(80, 100, 90))
        db.execute(
            'INSERT INTO journal_attachments (id, entry_id, kind, name, path, mime, size, position, created_at)'
            " VALUES (?, ?, 'image', ?, ?, 'image/jpeg', ?, ?, ?)",
            (attachment_id, entry_id, f'Notes p{position + 1}.jpg', str(img_path),
             img_path.stat().st_size, position, ts(3)),
        )
    db.execute(
        'INSERT INTO learning_cards (id, folder_id, question, answer, state, kind, source_type,'
        ' source_id, due, created_at, updated_at)'
        " VALUES (?, ?, 'For review', '', 'active', 'review', ?, ?, ?, ?, ?)",
        (new_id(), ensure_review_folder(db), SOURCE_TYPE, entry_id, ts(1), ts(3), ts(3)),
    )


def seed_cookbook(db):
    from backend.cookbook.storage import media_path, recipe_dir

    recipe_id = new_id()
    db.execute(
        'INSERT INTO recipes (id, title, content, tags, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)',
        (recipe_id, 'Weeknight lentil soup',
         '## Ingredients\n- 1 cup red lentils\n- 1 onion\n- 2 carrots\n- 1 tsp cumin\n\n'
         '## Steps\n1. Saute onion and carrots.\n2. Add lentils, cumin, and 4 cups water.\n'
         '3. Simmer 25 minutes until lentils are soft.',
         tags_json(['soup', 'vegetarian', 'quick']), ts(10), ts(10)),
    )
    recipe_dir(recipe_id).mkdir(parents=True, exist_ok=True)
    media_id = new_id()
    img_path = media_path(recipe_id, media_id, 'jpg')
    placeholder_image(img_path, 'lentil soup')
    db.execute(
        'INSERT INTO recipe_media (id, recipe_id, kind, path, mime, position, created_at) '
        'VALUES (?, ?, ?, ?, ?, 0, ?)',
        (media_id, recipe_id, 'image', str(img_path), 'image/jpeg', ts(10)),
    )
    return recipe_id


def seed_food(db, recipe_id):
    from backend.food.storage import media_path

    entries = [
        (None, 'Lentil soup', 'Home', 5, ts(1)),
        (recipe_id, 'Lentil soup, leftovers', 'Home', 4, ts(0)),
        (None, 'Pad thai', 'Thai place downtown', 4, ts(3)),
    ]
    entry_ids = []
    for rid, dish, place, rating, when in entries:
        entry_id = new_id()
        entry_ids.append(entry_id)
        db.execute(
            'INSERT INTO food_entries (id, dish, place, rating, recipe_id, latitude, longitude, '
            'weather, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (entry_id, dish, place, rating, rid, 43.6532, -79.3832,
             entry_weather(when, 43.6532, -79.3832, temperature=14.0, code=2, apparent=13.0,
                           wind=10.0, gust=18.0),
             when, when),
        )

    media_id = new_id()
    img_path = media_path(entry_ids[-1], media_id, 'jpg')
    placeholder_image(img_path, 'pad thai')
    db.execute(
        'INSERT INTO food_media (id, entry_id, kind, path, mime, position, created_at) '
        'VALUES (?, ?, ?, ?, ?, 0, ?)',
        (media_id, entry_ids[-1], 'image', str(img_path), 'image/jpeg', ts(3)),
    )
    db.execute(
        "UPDATE food_media SET description=?, description_status='done' WHERE id=?",
        ('A plate of noodles with bean sprouts and lime, labelled Pad Thai.', media_id),
    )
    # One photo the app turned, so the undo control shows in the demo.
    db.execute('UPDATE food_media SET auto_rotation=1, image_version=1 WHERE id=?', (media_id,))
    db.execute(
        'UPDATE food_entries SET raw_content=?, notes=?, generated_notes=? WHERE id=?',
        ('Ordered the pad tie again.', 'Ordered the pad thai again.',
         'Ordered the pad thai again.', entry_ids[-1]),
    )
    # Saved with the Capture tab's Save button and auto-filed as a meal: the
    # journal row is gone, this is what still answers the phone's replays.
    db.execute(
        "INSERT INTO journal_refiles (entry_id, target_collection, refiled_at) VALUES (?, 'food_entries', ?)",
        (entry_ids[-1], ts(3)),
    )

    # A meal that was talked over as well as photographed. 'done', never
    # 'running': an in-flight state is rewritten by init_db()'s orphan reset on
    # the next start, so seeding one shows a status that cannot last.
    clip_id = new_id()
    clip_path = media_path(entry_ids[-1], clip_id, 'wav')
    placeholder_audio(clip_path)
    db.execute(
        'INSERT INTO food_media (id, entry_id, kind, path, mime, position, '
        'transcript, transcript_status, created_at) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)',
        (clip_id, entry_ids[-1], 'audio', str(clip_path), 'audio/wav',
         'Ordered the pad thai again. Still the best on the street.',
         'done', ts(3)),
    )

    today = today_key()
    for description, calories in [('Oatmeal and coffee', 420), ('Lentil soup', 380), ('Pad thai', 700)]:
        db.execute(
            'INSERT INTO calorie_logs (id, date, description, calories, created_at) VALUES (?, ?, ?, ?, ?)',
            (new_id(), today, description, calories, ts(0)),
        )
    for category, cents in [("McDonald's", 1500), ('Groceries', 3000)]:
        db.execute(
            'INSERT INTO spending_logs (id, date, category, amount_cents, created_at, updated_at)'
            ' VALUES (?, ?, ?, ?, ?, ?)',
            (new_id(), today, category, cents, ts(0), ts(0)),
        )
    seed_spending_receipts(db)


def seed_spending_receipts(db):
    """A purchase captured the meal way: a receipt photo, a clip over it, and
    what the structuring pass read out of both — settled, never mid-read."""
    from backend.spending.storage import media_path

    entry_id = new_id()
    db.execute(
        'INSERT INTO spending_logs (id, date, category, amount_cents, merchant, raw_content, notes,'
        ' generated_notes, latitude, longitude, created_at, updated_at)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (entry_id, today_key(1), 'Groceries', 4286, 'Loblaws',
         'picked up the week\'s groceries, the strawberries were on sale',
         "Picked up the week's groceries; the strawberries were on sale.",
         "Picked up the week's groceries; the strawberries were on sale.",
         43.6532, -79.3832, ts(1), ts(1)),
    )
    image_id, audio_id = new_id(), new_id()
    img_path = media_path(entry_id, image_id, 'jpg')
    placeholder_image(img_path, 'receipt', size=(480, 900), color=(235, 232, 220))
    db.execute(
        'INSERT INTO spending_media (id, entry_id, kind, path, mime, position, description,'
        " description_status, created_at) VALUES (?, ?, 'image', ?, 'image/jpeg', 0, ?, 'done', ?)",
        (image_id, entry_id, str(img_path),
         'LOBLAWS\nSTRAWBERRIES 1LB  4.99\nMILK 2L  5.49\nSUBTOTAL 40.12\nHST 2.74\nTOTAL 42.86',
         ts(1)),
    )
    wav_path = media_path(entry_id, audio_id, 'wav')
    placeholder_audio(wav_path)
    db.execute(
        'INSERT INTO spending_media (id, entry_id, kind, path, mime, position, transcript,'
        " transcript_status, created_at) VALUES (?, ?, 'audio', ?, 'audio/wav', 1, ?, 'done', ?)",
        (audio_id, entry_id, str(wav_path),
         "picked up the week's groceries, the strawberries were on sale", ts(1)),
    )


def seed_fanfic(db, journal_ids):
    db.execute("INSERT INTO fanfic_site_limits(domain,request_interval,retrieval_mode) VALUES ('fanfiction.net',600,'http')")
    browser_fic_id = new_id()
    db.execute(
        'INSERT INTO fics(id,title,source_type,site,thread_id,download_status,'
        'source_favorited_at,source_followed_at,created_at,updated_at) '
        'VALUES (?,?,?,?,?,?,?,?,?,?)',
        (browser_fic_id, 'An old favorite (demo)', 'fanfiction', 'fanfiction.net',
         'demo-story', 'complete', ts(365 * 7), ts(365 * 6), ts(15), ts(15)),
    )
    from backend.fanfic.storage import fic_dir

    fic_id = new_id()
    db.execute(
        'INSERT INTO fics (id, title, author, source_type, description, word_count, chapter_count, '
        'download_status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (fic_id, 'The Lighthouse Keeper of Ashworth Bay', 'a_quiet_author', 'epub',
         'A retired sea captain, Lyra Ashworth, discovers the lighthouse she keeps holds more than a light.',
         820, 2, 'complete', ts(15), ts(15)),
    )
    fic_dir(fic_id).mkdir(parents=True, exist_ok=True)
    db.execute('INSERT INTO fanfic_browser_requests(id,fic_id,url,status,html,final_url,created_at)'
               ' VALUES (?,?,?,?,?,?,?)',
               (new_id(), browser_fic_id, 'https://www.fanfiction.net/s/123/1/', 'ready',
                '<p>Demo rendered page</p>', 'https://www.fanfiction.net/s/123/1/', ts(15)))
    chapters = [
        (1, 'Chapter 1: The Storm', 'Lyra Ashworth had weathered forty winters at the lighthouse, but never one like this.'),
        (2, 'Chapter 2: What the Light Found', 'By morning, Lyra Ashworth understood the lighthouse had been keeping its own watch all along.'),
    ]
    for position, title, text in chapters:
        db.execute(
            'INSERT INTO fic_chapters (id, fic_id, position, title, content_html, content_text, word_count, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (new_id(), fic_id, position, title, f'<p>{text}</p>', text, len(text.split()), ts(15)),
        )

    folder_id = new_id()
    db.execute(
        'INSERT INTO fic_folders (id, name, position, origin, created_at, updated_at)'
        " VALUES (?, ?, 0, 'manual', ?, ?)",
        (folder_id, 'Currently reading', ts(15), ts(15)),
    )
    db.execute(
        'INSERT INTO fic_folder_items (folder_id, fic_id, origin, created_at)'
        " VALUES (?, ?, 'manual', ?)",
        (folder_id, fic_id, ts(15)),
    )
    # The other half of the folder bar: a folder the bookmark-label sync made
    # rather than the user, so the demo shows both origins side by side.
    imported_folder_id = new_id()
    db.execute(
        'INSERT INTO fic_folders (id, name, position, origin, created_at, updated_at)'
        " VALUES (?, ?, 1, 'import', ?, ?)",
        (imported_folder_id, 'slow burn', ts(4), ts(4)),
    )
    db.execute(
        'INSERT INTO fic_folder_items (folder_id, fic_id, origin, created_at)'
        " VALUES (?, ?, 'import', ?)",
        (imported_folder_id, fic_id, ts(4)),
    )
    first_chapter = db.execute(
        'SELECT id FROM fic_chapters WHERE fic_id = ? ORDER BY position LIMIT 1', (fic_id,)
    ).fetchone()
    db.execute(
        'INSERT INTO fic_bookmarks (id, fic_id, chapter_id, type, scroll_position, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (new_id(), fic_id, first_chapter['id'], 'continue', 0.4, ts(1)),
    )
    db.execute(
        'INSERT INTO fic_chapter_reads (chapter_id, fic_id, created_at) VALUES (?, ?, ?)',
        (first_chapter['id'], fic_id, ts(1)),
    )
    # An evening of scrolling in yesterday's 4am day, with no commentary, so the
    # demo briefing's day reconstruction has a reading block to propose.
    reading_start, _ = day_bounds(today_key(1))
    reading_start += 17 * 3600  # 21:00
    for offset, (chapter_id,) in enumerate(db.execute(
            'SELECT id FROM fic_chapters WHERE fic_id = ? ORDER BY position LIMIT 2', (fic_id,)).fetchall()):
        began = reading_start + offset * 1800
        db.execute(
            'INSERT INTO fic_reading_spans (id, fic_id, chapter_id, started_at, ended_at,'
            ' active_seconds, start_fraction, end_fraction) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (new_id(), fic_id, chapter_id, began, began + 1620, 1500, 0.0, 1.0),
        )
    for name in ('slow burn', 'found family', 'lighthouse'):
        db.execute(
            'INSERT INTO fic_site_tags (fic_id, name, created_at) VALUES (?, ?, ?)',
            (fic_id, name, ts(15)),
        )

    # Shelves: the never-opened favorite waits on to_read, and a forum quest
    # was dropped with a review -- the archive the library hides by default.
    db.execute("UPDATE fics SET shelf='to_read' WHERE id=?", (browser_fic_id,))
    db.execute("UPDATE fics SET rating=4, review=? WHERE id=?",
               ('Gentle and strange; the second chapter earns the title.', fic_id))
    dropped_id = new_id()
    db.execute(
        'INSERT INTO fics (id, title, author, source_type, source_url, site, thread_id, word_count,'
        ' chapter_count, download_status, rating, review, shelf, shelved_at, last_opened_at,'
        ' created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (dropped_id, 'Quest for the Ninth Archive (demo)', 'forum_author', 'xenforo',
         'https://forums.example.com/threads/ninth-archive.1001/', 'forums.example.com', '1001',
         2400, 3, 'complete', 2, 'Lost me once the council arc started. Dropped at 3.',
         'dropped', ts(2), ts(3), ts(40), ts(2)),
    )
    for position in (1, 2, 3):
        text = f'Part {position} of the archive quest.'
        db.execute(
            'INSERT INTO fic_chapters (id, fic_id, position, title, content_html, content_text,'
            ' source_url, source_post_id, word_count, posted_at, created_at)'
            ' VALUES (?,?,?,?,?,?,?,?,?,?,?)',
            (new_id(), dropped_id, position, f'Part {position}', f'<p>{text}</p>', text,
             f'https://forums.example.com/posts/{9000 + position}/', str(9000 + position),
             800, ts(40 - position), ts(40)),
        )
    parts = [r['id'] for r in db.execute(
        'SELECT id FROM fic_chapters WHERE fic_id=? ORDER BY position', (dropped_id,))]
    for chapter_id in parts[:2]:
        db.execute('INSERT INTO fic_chapter_reads (chapter_id, fic_id, created_at) VALUES (?,?,?)',
                   (chapter_id, dropped_id, ts(3)))
    # Part 1 liked, part 2 checked with no reaction, part 3 never checked.
    db.execute('INSERT INTO fic_chapter_reactions (chapter_id, fic_id, reaction, checked_at)'
               ' VALUES (?,?,?,?)', (parts[0], dropped_id, 'Like', ts(2)))
    db.execute('INSERT INTO fic_chapter_reactions (chapter_id, fic_id, reaction, checked_at)'
               ' VALUES (?,?,?,?)', (parts[1], dropped_id, None, ts(2)))

    # Which of the user's own lists on the source each fic is on. The FF.net
    # favorite is on one; a second FF.net story imported from a link is on
    # none, and since favorites has had a full pass, it is the Backlog.
    db.execute('INSERT INTO fic_source_lists (fic_id, list, seen_at) VALUES (?,?,?)',
               (browser_fic_id, 'favorites', ts(2)))
    db.execute('INSERT INTO fic_list_passes (site, list, completed_at) VALUES (?,?,?)',
               ('fanfiction.net', 'favorites', ts(2)))
    db.execute(
        'INSERT INTO fics(id,title,author,source_type,source_url,site,thread_id,download_status,'
        "chapter_count,shelf,created_at,updated_at) VALUES (?,?,?,?,?,?,?,'complete',0,'to_read',?,?)",
        (new_id(), 'Something to get around to (demo)', 'a_backlog_author', 'fanfiction',
         'https://www.fanfiction.net/s/456/1/', 'fanfiction.net', '456', ts(6), ts(6)))

    # Site bookkeeping. The cookie is obviously fake on purpose — this database
    # is built from a script that ships in a public repo.
    db.execute(
        'INSERT INTO site_cookies (domain, cookie, user_agent, updated_at) VALUES (?, ?, ?, ?)',
        ('forums.example.com', 'xf_session=fake-not-a-real-session-cookie',
         'Mozilla/5.0 (X11; Linux x86_64) Lunaschal/demo', ts(15)),
    )
    db.execute(
        'INSERT INTO fanfic_watched_scans (domain, next_page, found, imported, already_in_library, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        ('forums.example.com', 3, 12, 1, 11, ts(2)),
    )
    db.execute(
        'INSERT INTO fanfic_bookmark_scans (domain, next_page, found, imported, already_in_library, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        ('forums.example.com', 1, 8, 0, 8, ts(2)),
    )

    db.execute(
        'INSERT INTO fanfic_collection_scans (id,site,collection,username,status,found,imported,pages,updated_at)'
        " VALUES (?,?,?,?, 'complete',1,1,1,?)",
        (new_id(), 'archiveofourown.org', 'bookmarks', 'demo-reader', ts(2)),
    )

    # Reading commentary — this is what interleaves a fic into the Journal feed.
    db.execute(
        'INSERT INTO journal_entry_fic_refs (id, journal_entry_id, fic_id, chapter_id, created_at) '
        'VALUES (?, ?, ?, ?, ?)',
        (new_id(), journal_ids[1], fic_id, first_chapter['id'], ts(3)),
    )


def seed_newspapers(db):
    from backend.newspapers.storage import build_path
    from backend.newspapers.issues import issue_path, snapshot_path
    from pypdf import PdfWriter

    today = today_key()
    for paper in ('toronto-star', 'nyt'):
        path = build_path(paper, today, 'image/jpeg')
        placeholder_image(path, paper, size=(800, 1000))
        db.execute(
            'INSERT INTO newspaper_frontpages (id, paper, date, image_path, created_at) VALUES (?, ?, ?, ?, ?)',
            (new_id(), paper, today, str(path), ts(0)),
        )
    path = issue_path(today)
    path.parent.mkdir(parents=True, exist_ok=True)
    writer = PdfWriter()
    for _ in range(4):
        writer.add_blank_page(width=612, height=792)
    writer.write(str(path))
    db.execute(
        "INSERT INTO newspaper_downloads (id, date, status, created_at, updated_at) VALUES (?, ?, 'complete', ?, ?)",
        (new_id(), today, ts(0), ts(0)),
    )
    # Marked on two of its four pages: the Journal feed's card reads that stat
    # off the markup, so an unmarked issue would demo the empty half only.
    markup = json.dumps([
        {'page': 1, 'tool': 'highlight', 'points': [[0.12, 0.30], [0.78, 0.30]]},
        {'page': 3, 'tool': 'pen', 'points': [[0.20, 0.55], [0.35, 0.62], [0.48, 0.51]]},
    ], separators=(',', ':'))
    # Downloaded a few hours ago, read since: the gap the Journal card's
    # timestamp exists to show (backend/journal_moment.py). Without a
    # last_read_at the demo card would sit at the end of the day with the
    # never-opened ones, which is the half of the rule that needs no seeding.
    # Both are pulled forward to the 4am day start rather than fixed at an hour
    # of the morning, so a seed run at 5am does not stamp the demo's newspaper
    # into the future.
    day_start, _ = day_bounds(today)
    arrived = max(day_start, ts(hours_ago=6))
    db.execute(
        'INSERT INTO newspaper_issues (id, date, pdf_path, byte_size, page_count, markup, revision,'
        ' last_read_at, created_at)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (new_id(), today, str(path), path.stat().st_size, 4, markup, 1,
         max(arrived, ts(hours_ago=2)), arrived),
    )
    # The pictures the Journal card shows. Pages 1 and 3 exactly: that is the
    # set a markup save would keep (the marked pages, plus page 1 as the cover),
    # so the demo shows a state the app can actually reach. No new table forces
    # this — a card with an empty strip is just one more thing that renders
    # blank in ./test-env.sh and errors nowhere.
    for page in (1, 3):
        placeholder_image(snapshot_path(today, page), f'Star p{page}', size=(1000, 1294))


def seed_torrents(db):
    """A couple of finished downloads.

    Only what qBittorrent has no concept of is stored here — the note and the
    retention policy — so a seeded row on its own renders as an *untracked*
    torrent until a client is running. That is correct rather than a gap: the
    tab is a view of the client, and there is no client in a demo environment.
    The files on disk are what make the view show something either way.

    Both rows are finished on purpose. There is no in-flight torrent state in
    this schema to seed wrongly, but a half-downloaded demo file would still be
    a lie about a download nothing is progressing.
    """
    from backend.torrent.storage import torrent_root

    rows = [
        ('c9e15763f722f23e98a29decdfae341b98d53056', 'debian-13.1.0-amd64-netinst.iso',
         'magnet', 'Keep — reinstall media', None, 9, 8),
        ('5a8e0f2b1c4d3e6f7a8b9c0d1e2f3a4b5c6d7e8f', 'Blender Open Movie - Sprite Fright',
         'magnet', 'Watched, safe to clear', 30, 40, 38),
    ]
    for info_hash, name, source, note, retention_days, added_days, done_days in rows:
        # A real file so the per-torrent file list and the streaming route have
        # something to serve in the demo.
        path = torrent_root() / name / f'{name}.bin'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'lunaschal demo payload\n' * 64)
        db.execute(
            'INSERT INTO torrents (id, info_hash, name, source, magnet_uri, note,'
            ' retention_days, added_at, completed_at, created_at, updated_at)'
            ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (new_id(), info_hash, name, source, f'magnet:?xt=urn:btih:{info_hash}&dn={name}',
             note, retention_days, ts(added_days), ts(done_days), ts(added_days),
             ts(done_days)),
        )


def seed_youtube_history(db, journal_ids):
    """A few days of watch history, one already written about.

    Days are calendar dates, as the extension reads them off the history page's
    section headings. The journaled row points at a real seeded entry so the
    list's "journaled" state is reachable in the demo.
    """
    from datetime import date, timedelta

    today = date.fromisoformat(today_key())
    rows = [
        ('aircAruvnKk', 'But what is a neural network?', '3Blue1Brown', 1100, 100, 0, None),
        ('dQw4w9WgXcQ', 'A very long music video', 'Demo Channel', 213, 35, 0, None),
        ('jNQXAC9IVRw', 'Me at the zoo', 'jawed', 19, 100, 1, journal_ids[0] if journal_ids else None),
        ('9bZkp7q19f0', 'A long talk about databases', 'Conference Talks', 3300, 62, 3, None),
    ]
    for n, (video_id, title, channel, duration, progress, days_ago, entry_id) in enumerate(rows):
        db.execute(
            'INSERT INTO youtube_watch_history (id, video_id, watched_day, title, channel,'
            ' duration_s, progress, first_seen_at, last_seen_at, journal_entry_id)'
            ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (new_id(), video_id, (today - timedelta(days=days_ago)).isoformat(), title, channel,
             duration, progress, ts(days_ago), ts(days_ago), entry_id),
        )


def seed_feed_postings(db):
    """The phone's swipe deck: postings in each board's real raw shape.

    The card's body is rebuilt from `jobs.raw` (backend/jobs/posting_text.py),
    so each posting carries the payload its adapter would have stored —
    Greenhouse's entity-escaped `content`, Lever's `lists`, Ashby's
    `descriptionHtml`, Workday's `detail.jobPostingInfo` — and `description`
    is what `strip_html` made of it. Three are already judged (one per fit
    bucket, flags and keyword gaps included); two are left `pending` so a
    local model can triage them on demand (`POST /api/jobs/<id>/triage`).
    """
    import html as html_mod
    from backend.htmltext import strip_html

    greenhouse_html = (
        '<h3><strong>About the team</strong></h3>'
        '<p>Northwind builds the app field technicians use to <strong>close work orders offline</strong>, '
        'in basements and on rooftops where the network never reaches.</p>'
        '<h3><strong>What you will do</strong></h3>'
        '<ul><li>Own the sync engine: the SQLite schema, its migrations and the conflict rules</li>'
        '<li>Ship the SwiftUI screens technicians live in all day</li>'
        '<li>Pair with the backend team on the <em>replication protocol</em></li></ul>'
        '<h3><strong>What you bring</strong></h3>'
        '<ul><li>5+ years of iOS, most of it in Swift</li><li>Production experience with SQLite or Core Data</li>'
        '<li>Some Python is a plus: our sync server is Flask</li></ul>'
        '<p><strong>Compensation:</strong> $140,000–$170,000 CAD, plus equity. Hybrid, two days a week at '
        'our King West office. <a href="https://example.com/northwind/benefits">See our benefits</a>.</p>'
    )
    lever_raw = {
        'id': 'lv-fable-backend', 'text': 'Backend Developer (Python)',
        'descriptionPlain': 'Fable & Finch schedules home-care visits for 40,000 clients.',
        'description': '<div>Fable &amp; Finch schedules home-care visits for <b>40,000 clients</b>. '
                       'The scheduler is a Flask service over PostgreSQL, and it is yours.</div>',
        'lists': [
            {'text': 'What you will work on', 'content': '<li>The visit-optimizer API</li>'
                                                        '<li>Moving batch jobs onto a queue</li>'},
            {'text': 'Requirements', 'content': '<li>Python and Flask or Django</li><li>PostgreSQL</li>'
                                               '<li>Comfortable on call one week in six</li>'},
        ],
        'additional': '<div>Fully remote within Canada. <i>We do not sponsor visas.</i></div>',
        'categories': {'location': 'Remote - Canada', 'allLocations': ['Remote - Canada']},
    }
    ashby_raw = {
        'id': 'ab-meridian-principal', 'title': 'Principal Platform Architect',
        'descriptionHtml': '<p>Meridian Bank is rebuilding its core platform.</p>'
                           '<h2>Responsibilities</h2><ol><li>Set the architecture for 40 teams</li>'
                           '<li>Run the design review board</li></ol>'
                           '<h2>Requirements</h2><ul><li><strong>15+ years</strong> in platform engineering</li>'
                           '<li>Java, Kubernetes, Terraform</li><li>Reliability clearance</li></ul>',
        'descriptionPlain': 'Meridian Bank is rebuilding its core platform.',
    }
    workday_raw = {
        'listing': {'title': 'Full-Stack Engineer', 'locationsText': 'Mississauga, ON'},
        'detail': {'jobPostingInfo': {
            'title': 'Full-Stack Engineer', 'location': 'Mississauga, ON',
            'jobDescription': '<p><b>Harbourfront Health</b> is looking for a full-stack engineer for the '
                              'patient portal team.</p><p><b>You will:</b></p><ul><li>Work across a React front '
                              'end and Python services</li><li>Help us move to a modern CI setup</li></ul>'
                              '<p><b>Nice to have:</b></p><ul><li>TypeScript</li><li>HL7 / FHIR</li></ul>',
        }},
    }
    contract_raw = {
        'id': 'lv-lakeshore-contract', 'text': 'Mobile Developer, 6-month contract',
        'descriptionPlain': 'Lakeshore Studio is rebuilding a retail app in Flutter.',
        'description': '<div>Lakeshore Studio is rebuilding a retail app in <b>Flutter</b>.</div>',
        'lists': [{'text': 'You have', 'content': '<li>Flutter and Dart</li><li>Firebase</li>'}],
        'additional': '<div>Six months, on site in Hamilton.</div>',
    }

    postings = [
        # (source, source_id, url, company, title, location, remote, salary, raw, html for description,
        #  triage: (state, fit, summary, flags, work_location), match (matched, missing), distance, days_ago)
        ('greenhouse', 'gh-northwind-ios', 'https://example.com/jobs/northwind-ios', 'Northwind Labs',
         'Senior iOS Engineer', 'Toronto, ON', 0, (140000.0, 170000.0, 'CAD'),
         {'id': 9001, 'title': 'Senior iOS Engineer', 'content': html_mod.escape(greenhouse_html)},
         greenhouse_html,
         ('kept', 'strong', 'Own the offline sync layer of a field-service app. Small team, SwiftUI throughout.',
          [], 'hybrid'), (['swift', 'swiftui', 'sqlite', 'python'], ['kotlin']), (2.4, 'exact'), 1),
        ('lever', 'lv-fable-backend', 'https://example.com/jobs/fable-backend', 'Fable & Finch',
         'Backend Developer (Python)', 'Remote - Canada', 1, (110000.0, None, 'CAD'), lever_raw, None,
         ('kept', 'possible', 'Flask services behind a home-care scheduler. Fully remote within Canada.',
          [], 'remote'), (['python', 'flask', 'postgresql'], ['django']),
         (None, ''), 2),
        ('ashby', 'ab-meridian-principal', 'https://example.com/jobs/meridian', 'Meridian Bank',
         'Principal Platform Architect', 'Toronto, ON', 0, (210000.0, 250000.0, 'CAD'), ashby_raw, None,
         ('kept', 'stretch', 'Lead platform architecture for a retail bank. Fifteen years expected.',
          [{'kind': 'seniority_mismatch', 'detail': 'Asks for 15+ years'},
           {'kind': 'security_clearance', 'detail': 'Reliability clearance'}], 'onsite'),
         (['python'], ['java', 'kubernetes', 'terraform']), (0.8, 'district'), 5),
        ('manual', 'wd-harbourfront-fullstack', 'https://example.com/jobs/harbourfront', 'Harbourfront Health',
         'Full-Stack Engineer', 'Mississauga, ON', 0, (None, None, ''), workday_raw, None,
         ('pending', '', '', [], ''), (['react', 'python'], ['typescript']), (27.0, 'city'), 0),
        ('lever', 'lv-lakeshore-contract', 'https://example.com/jobs/lakeshore', 'Lakeshore Studio',
         'Mobile Developer, 6-month contract', 'Hamilton, ON', 0, (None, None, ''), contract_raw, None,
         ('pending', '', '', [], ''), (['swift'], ['flutter', 'dart', 'firebase']), (58.0, 'city'), 0),
    ]
    for (source, source_id, url, company, title, location, remote, (smin, smax, cur), raw, html,
         (state, fit, summary, flags, work_location), (matched, missing), (km, precision), days) in postings:
        if html is None:
            from backend.jobs.posting_text import source_html
            html = source_html(raw) or ''
        db.execute(
            'INSERT INTO jobs (id, source, source_id, url, company, title, location, remote, salary_min, '
            'salary_max, salary_currency, description, raw, match_score, match_reasons, triage_state, '
            'triage_fit, triage_summary, triage_flags, triage_at, work_location, distance_km, '
            'distance_precision, posted_at, fetched_at, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (new_id(), source, source_id, url, company, title, location, remote, smin, smax, cur,
             strip_html(html), json.dumps(raw), len(matched) / (len(matched) + len(missing)),
             json.dumps({'matched': matched, 'missing': missing}), state, fit, summary,
             json.dumps(flags) if flags else None, ts(days) if state == 'kept' else None, work_location,
             km, precision, ts(days + 1), ts(days), ts(days), ts(days)),
        )


def seed_jobs(db, email_ids):
    from backend.jobs.storage import fill_run_screenshot_path, resume_path

    # init_db()'s migrations already seed a default job_profile row (id=1,
    # same singleton idiom as `settings`) — fill it in rather than insert.
    db.execute(
        'UPDATE job_profile SET full_name = ?, email = ?, phone = ?, location = ?, '
        'street_address = ?, city = ?, region = ?, postal_code = ?, country = ?, links = ?, '
        'headline = ?, summary = ?, work_authorization = ?, salary_expectation = ?, '
        'notice_period = ?, availability_date = ?, relocation_willingness = ?, '
        'allowed_locations = ?, remote_only = ?, soft_salary_floor = ?, max_distance_km = ?, '
        'max_posting_age_days = ?, soft_preferences = ?, updated_at = ?, edited_at = ? WHERE id = 1',
        ('Jordan Rivera', 'jordan.rivera@example.com', '555-0100', 'Toronto, ON',
         '100 Example Street', 'Toronto', 'Ontario', 'M5V 0A1', 'Canada',
         '["https://example.com/jordan", "https://github.com/example"]',
         'Backend engineer', 'Backend engineer with 6 years building data-heavy web services.',
         'Canadian citizen', '$140,000 CAD', '2 weeks', 'Immediately', 'Not willing to relocate',
         'Toronto, ON\nRemote (Canada)', 0, 130000.0, 50.0, 60,
         'Prefers small teams and product work over pure platform.', ts(30),
         # Past the phone's 30-day mark, so the demo shows the stale-profile
         # banner and the reminder rather than a profile that is never due.
         ts(34)),
    )
    role_id = new_id()
    db.execute(
        'INSERT INTO profile_roles (id, company, title, location, start_label, end_label, ord, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, 0, ?, ?)',
        (role_id, 'Acme Corp', 'Senior Backend Engineer', 'Toronto, ON', '2021', 'Present', ts(30), ts(30)),
    )
    for i, text in enumerate([
        'Led migration of the billing service from a monolith to independent workers, cutting p95 latency by 40%.',
        'Designed the on-call rotation and incident-review process adopted across three teams.',
    ]):
        db.execute(
            'INSERT INTO profile_bullets (id, role_id, text, ord, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)',
            (new_id(), role_id, text, i, ts(30), ts(30)),
        )
    for i, (name, category) in enumerate([('Python', 'languages'), ('PostgreSQL', 'databases'), ('Docker', 'infra')]):
        db.execute(
            'INSERT INTO profile_skills (id, name, category, ord, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)',
            (new_id(), name, category, i, ts(30), ts(30)),
        )

    for i, (institution, credential, field, start, end) in enumerate([
        ('University of Toronto', 'BSc', 'Computer Science', '2014', '2018'),
    ]):
        db.execute(
            'INSERT INTO profile_education (id, institution, credential, field, start_label, '
            'end_label, notes, ord, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (new_id(), institution, credential, field, start, end, '', i, ts(30), ts(30)),
        )

    # The Answer Kit: reusable answers to the questions every application asks.
    for i, (slug, question, answer) in enumerate([
        ('why-us', 'Why do you want to work here?',
         'The payments problem is the part of the stack I have spent the last three years in, and this team owns it end to end.'),
        ('greatest-strength', 'What is your greatest strength?',
         'Turning an on-call pager into a list of fixable causes — I did exactly that for the billing service.'),
        ('notice', 'When can you start?', 'Two weeks from an offer.'),
    ]):
        db.execute(
            'INSERT INTO profile_answers (id, slug, question, answer, tags, ord, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (new_id(), slug, question, answer, tags_json(['general']), i, ts(30), ts(30)),
        )

    job_id = new_id()
    db.execute(
        'INSERT INTO jobs (id, source, source_id, url, company, title, location, remote, '
        'salary_min, salary_max, salary_currency, description, match_score, match_reasons, '
        'triage_state, triage_fit, triage_summary, triage_at, work_location, distance_km, '
        'distance_precision, posted_at, fetched_at, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (job_id, 'manual', job_id, 'https://example.com/jobs/1', 'Globex', 'Backend Engineer',
         'Remote', 130000.0, 160000.0, 'CAD', 'Own the payments API and its on-call.',
         0.82, '["Python", "on-call ownership", "salary above floor"]',
         'kept', 'strong', 'Payments-focused backend role, remote, salary above the stated floor.',
         ts(5), 'remote', 0.0, 'exact', ts(6), ts(5), ts(5), ts(5)),
    )
    seed_feed_postings(db)
    # A second posting still in the triage feed, so the phone's triage view has
    # something pending to swipe.
    pending_job_id = new_id()
    db.execute(
        'INSERT INTO jobs (id, source, source_id, url, company, title, location, remote, '
        'description, triage_state, posted_at, fetched_at, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?)',
        (pending_job_id, 'greenhouse', 'gh-4821', 'https://example.com/jobs/2', 'Initech',
         'Platform Engineer', 'Toronto, ON', 'Kubernetes, Terraform, and an internal PaaS.',
         'pending', ts(2), ts(1), ts(1), ts(1)),
    )
    # The Archive tab's three kinds (backend/jobs/archive.py): a posting that
    # sat a week untouched, one dismissed from the feed, and an application
    # that never got a reply.
    for title, company, dismissed, days_ago in [
        ('Data Engineer', 'Hooli', 0, 12), ('Frontend Developer', 'Vandelay', 1, 20),
    ]:
        archived_job_id = new_id()
        db.execute(
            'INSERT INTO jobs (id, source, source_id, url, company, title, location, remote, '
            'description, triage_state, dismissed, archived_at, posted_at, fetched_at, '
            'created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?)',
            (archived_job_id, 'lever', f'lv-{archived_job_id}', 'https://example.com/jobs/3',
             company, title, 'Toronto, ON', 'Batch pipelines and a warehouse migration.',
             'kept', dismissed, ts(days_ago - 7), ts(days_ago + 2), ts(days_ago),
             ts(days_ago), ts(days_ago)),
        )
    ghosted_job_id = new_id()
    db.execute(
        'INSERT INTO jobs (id, source, source_id, url, company, title, location, remote, '
        'description, triage_state, posted_at, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)',
        (ghosted_job_id, 'manual', ghosted_job_id, 'https://example.com/jobs/4', 'Umbrella',
         'Site Reliability Engineer', 'Toronto, ON', 'On-call for a large Kubernetes estate.',
         'kept', ts(80), ts(78), ts(78)),
    )
    ghosted_application_id = new_id()
    db.execute(
        'INSERT INTO applications (id, job_id, status, applied_at, closed_at, created_at, updated_at) '
        "VALUES (?, ?, 'ghosted', ?, ?, ?, ?)",
        (ghosted_application_id, ghosted_job_id, ts(75), ts(15), ts(77), ts(15)),
    )
    for status, source, days_ago in [('submitted', 'manual', 75), ('ghosted', 'automatic', 15)]:
        db.execute(
            'INSERT INTO application_status_events (id, application_id, status, source, source_id, occurred_at) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            (new_id(), ghosted_application_id, status, source, None, ts(days_ago)),
        )

    application_id = new_id()
    db.execute(
        'INSERT INTO applications (id, job_id, status, steer, cover_letter, cover_letter_required, '
        'notes, applied_email, applied_at, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)',
        (application_id, job_id, 'interview',
         'Emphasise the payments work and keep it to one page.',
         'I have spent three years on a payments API much like this one.',
         'Recruiter screen went well; technical round is next.',
         'jordan.rivera@example.com', ts(4), ts(5), ts(2)),
    )
    for status, source, days_ago in [
        ('submitted', 'manual', 4), ('acknowledged', 'email', 3), ('interview', 'email', 2),
    ]:
        db.execute(
            'INSERT INTO application_status_events (id, application_id, status, source, source_id, occurred_at) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            (new_id(), application_id, status, source, None, ts(days_ago)),
        )

    # The tailored resume, with its rendered files on disk.
    version_id = new_id()
    pdf_path = resume_path(application_id, version_id, 'pdf')
    docx_path = resume_path(application_id, version_id, 'docx')
    placeholder_text(pdf_path, '%PDF-1.4\n% placeholder resume for the demo database\n')
    placeholder_text(docx_path, 'placeholder resume for the demo database\n')
    db.execute(
        'INSERT INTO resume_versions (id, application_id, label, content, keywords, review, html, '
        'pdf_path, docx_path, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (version_id, application_id, 'Globex — Backend Engineer',
         '{"summary": "Backend engineer, payments and billing.", '
         '"roles": [{"company": "Acme Corp", "bullets": ["Cut billing p95 latency by 40%."]}]}',
         '["payments", "Python", "on-call"]',
         'Kept every bullet traceable to a profile bullet; nothing invented.',
         '<h1>Jordan Rivera</h1><p>Backend engineer, payments and billing.</p>',
         str(pdf_path), str(docx_path), ts(4)),
    )

    for i, (question, answer, source) in enumerate([
        ('Why are you interested in this role?',
         'The payments problem is the part of the stack I have spent three years in.', 'generated'),
        ('Do you require sponsorship?', 'No — Canadian citizen.', 'profile'),
    ]):
        db.execute(
            'INSERT INTO application_answers (id, application_id, question, answer, source, '
            'page_url, ord, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (new_id(), application_id, question, answer, source,
             'https://example.com/jobs/1/apply', i, ts(4), ts(4)),
        )

    db.execute(
        'INSERT INTO application_research (id, application_id, content, created_at) VALUES (?, ?, ?, ?)',
        (new_id(), application_id,
         '## Globex\n\nPrivately held, ~400 people. The payments team was spun out of the '
         'billing group last year; public engineering blog covers their ledger rewrite.', ts(3)),
    )
    db.execute(
        'INSERT INTO interview_prep_packs (id, application_id, content, created_at) VALUES (?, ?, ?, ?)',
        (new_id(), application_id,
         '## Likely questions\n\n- Walk through the billing migration.\n'
         '- How do you decide what pages on-call?\n\n## Ask them\n\n- What broke most recently?',
         ts(2)),
    )

    # What the browser extension recorded when it filled the real form.
    run_id = new_id()
    screenshot_path = fill_run_screenshot_path(application_id, run_id)
    placeholder_image(screenshot_path, 'fill run', size=(900, 600))
    db.execute(
        'INSERT INTO application_fill_runs (id, application_id, page_url, page_title, fields, '
        'screenshot_path, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (run_id, application_id, 'https://example.com/jobs/1/apply', 'Apply — Backend Engineer',
         '[{"label": "Full name", "value": "Jordan Rivera", "filled": true}, '
         '{"label": "Resume", "value": "jordan-rivera-globex.pdf", "filled": true}]',
         str(screenshot_path), ts(4)),
    )

    # Email linkage: the confirmation and the scan bookkeeping that found it.
    db.execute(
        'INSERT INTO job_email_links (id, application_id, email_id, link_kind, confidence, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (new_id(), application_id, email_ids['confirmation'], 'auto', 0.94, ts(3)),
    )
    for email_id in email_ids.values():
        db.execute(
            'INSERT INTO job_email_scans (email_id, scanned_at, matched) VALUES (?, ?, ?)',
            (email_id, ts(1), 1 if email_id == email_ids['confirmation'] else 0),
        )

    # Discovery: the board adapters the sync sweep walks.
    db.execute(
        'INSERT INTO job_searches (id, kind, label, params, enabled, interval_hours, last_run_at, '
        'last_count, created_at, updated_at) VALUES (?, ?, ?, ?, 1, 24, ?, ?, ?, ?)',
        (new_id(), 'greenhouse', 'Initech — Greenhouse', '{"board": "initech"}', ts(1), 14, ts(20), ts(1)),
    )
    db.execute(
        'INSERT INTO job_searches (id, kind, label, params, enabled, interval_hours, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, 0, 24, ?, ?)',
        (new_id(), 'adzuna', 'Backend, Toronto', '{"what": "backend engineer", "where": "Toronto"}',
         ts(20), ts(20)),
    )
    db.execute(
        'INSERT INTO career_page_watches (id, url, label, known_urls, enabled, interval_hours, '
        'last_run_at, last_count, created_at, updated_at) VALUES (?, ?, ?, ?, 1, 24, ?, ?, ?, ?)',
        (new_id(), 'https://example.com/careers', 'Globex careers',
         '["https://example.com/jobs/1"]', ts(1), 1, ts(20), ts(1)),
    )
    db.execute(
        'INSERT INTO workday_boards (id, url, label, params, enabled, interval_hours, last_run_at, '
        'last_count, created_at, updated_at) VALUES (?, ?, ?, ?, 1, 24, ?, ?, ?, ?)',
        (new_id(), 'https://example.wd3.myworkdayjobs.com/External', 'Example Corp — Workday',
         '{"searchText": "backend"}', ts(1), 0, ts(20), ts(1)),
    )


def seed_chat(db, email_ids):
    from backend.chat.storage import attachment_path

    conv_id = new_id()
    db.execute(
        'INSERT INTO conversations (id, title, mode, created_at, updated_at) VALUES (?, ?, ?, ?, ?)',
        (conv_id, 'Weekend trip ideas', 'chat', ts(2), ts(2)),
    )
    turns = [
        ('user', "What's a good weekend trip within a few hours of Toronto?"),
        ('assistant', "Prince Edward County is a popular pick — wineries, beaches, and about 2.5 hours away."),
    ]
    message_ids = []
    for role, content in turns:
        message_id = new_id()
        message_ids.append(message_id)
        db.execute(
            'INSERT INTO messages (id, conversation_id, role, content, status, created_at, finished_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            (message_id, conv_id, role, content, 'done', ts(2), ts(2)),
        )

    # New mail the agent thought worth raising (backend/email/brief.py).
    db.execute(
        'INSERT INTO messages (id, conversation_id, role, content, metadata, status, created_at, finished_at) '
        "VALUES (?, ?, 'assistant', ?, ?, 'done', ?, ?)",
        (new_id(), conv_id, 'Dana at Globex wants to set up a technical interview next week.',
         json.dumps({'email': {'kind': 'important', 'items': [
             {'id': email_ids['interview'], 'sender': 'Dana Okafor', 'subject': 'Globex — next steps',
              'summary': 'Dana asks whether Tuesday works for a technical interview.',
              'reason': 'job_next_step'}]}}), ts(2), ts(2)),
    )

    db.execute(
        'INSERT INTO chat_compactions (id, conversation_id, kind, source_message_ids, '
        'content, status, carry_context, created_at, updated_at) '
        "VALUES (?, ?, 'rolling', ?, ?, 'done', 1, ?, ?)",
        (new_id(), conv_id, json.dumps(message_ids), json.dumps({
            'summary': 'The user was considering a weekend trip from Toronto.',
            'facts': [], 'decisions': [], 'openThreads': ['Choose a destination.'],
            'sources': [],
        }), ts(2), ts(2)),
    )

    # A photo the user attached, already described. 'running' is avoided —
    # _reset_stale_chat_attachment_descriptions rewrites that to 'error'.
    attachment_id = new_id()
    img_path = attachment_path(conv_id, attachment_id, 'jpg')
    placeholder_image(img_path, 'trip map')
    db.execute(
        'INSERT INTO chat_attachments (id, conversation_id, message_id, path, mime, description, '
        'description_status, latitude, longitude, position, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)',
        (attachment_id, conv_id, message_ids[0], str(img_path), 'image/jpeg',
         'A road map with a route traced east from Toronto toward the lake.',
         'done', 43.6532, -79.3832, ts(2)),
    )

    # A message that was spoken rather than typed, with its clip kept beside it.
    # The audio is the durable half of a dictated message — the server makes the
    # message out of it, transcribes it and answers it — so a demo without one
    # shows a Chat tab where the microphone appears to do nothing.
    #
    # 'running' is avoided here for the usual reason (never seed an in-flight
    # state), and for a second one specific to this column: nothing resets it at
    # startup, because a real 'running' clip has an llm_jobs row coming back for
    # it and a seeded one would not.
    spoken_id = new_id()
    clip_id = new_id()
    spoken = 'Actually, can you check whether the ferry runs in November?'
    db.execute(
        'INSERT INTO messages (id, conversation_id, role, content, status, created_at, finished_at) '
        "VALUES (?, ?, 'user', ?, 'done', ?, NULL)",
        (spoken_id, conv_id, spoken, ts(2)),
    )
    clip_path = attachment_path(conv_id, clip_id, 'wav')
    placeholder_audio(clip_path)
    db.execute(
        'INSERT INTO chat_attachments (id, conversation_id, message_id, path, mime, kind, '
        'transcript, transcript_status, position, created_at) '
        "VALUES (?, ?, ?, ?, 'audio/wav', 'audio', ?, 'done', 0, ?)",
        (clip_id, conv_id, spoken_id, str(clip_path), spoken, ts(2)),
    )

    # The day-scoped todo list the chat delegate writes to, separate from the
    # Lifestyle todos.
    day_key = today_key()
    for title, done, reason in [('Book the ferry', 0, 'You wrote yesterday that you need to'),
                                ('Pack a cooler', 1, None)]:
        db.execute(
            'INSERT INTO chat_todos (id, day_key, title, notes, priority, done, completed_at, '
            'created_at, updated_at, source_type, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (new_id(), day_key, title, None, 3, done, ts(0) if done else None, ts(0), ts(0),
             'journal' if reason else None, reason),
        )

    # The assistant's own note queue — deliberately a separate store from the
    # user's memory document (backend/observations.py).
    for content in [
        'Prefers driving trips under three hours.',
        'Mentioned a shellfish allergy when talking about restaurants.',
    ]:
        db.execute(
            'INSERT INTO assistant_observations (id, content, source, created_at) VALUES (?, ?, ?, ?)',
            (new_id(), content, 'chat', ts(2)),
        )


def seed_writing(db):
    project_id = new_id()
    db.execute(
        'INSERT INTO writing_projects (id, title, description, daily_word_goal, created_at, updated_at) VALUES (?, ?, ?, 300, ?, ?)',
        (project_id, 'Notes on lighthouse keeping', 'A short piece inspired by research on 19th-century lighthouses.', ts(12), ts(12)),
    )
    chapter_id = new_id()
    db.execute(
        'INSERT INTO writing_chapters (id, project_id, title, content, position, revision, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, 0, 1, ?, ?)',
        (chapter_id, project_id, 'Opening', 'The keeper climbs the same stairs every night, and every night they are different.', ts(12), ts(12)),
    )
    # The chapter's first draft, for its history panel, and a day of writing
    # for the phone's word count.
    db.execute(
        'INSERT INTO writing_chapter_revisions (id, chapter_id, title, content, source, message_id, created_at) '
        "VALUES (?, ?, 'Opening', ?, 'edit', NULL, ?)",
        (new_id(), chapter_id, 'The keeper climbs the stairs.', ts(12)),
    )
    db.execute(
        'INSERT INTO writing_daily_words (project_id, day, words) VALUES (?, ?, ?)',
        (project_id, today_key(), 120),
    )
    # The writing goal, a stretch of time towards it, and a photo in a note.
    db.execute("UPDATE settings SET writing_goal_unit='words', writing_goal_amount=300")
    db.execute('INSERT INTO writing_sessions (id, day, seconds, updated_at) VALUES (?, ?, 900, ?)',
               (new_id(), today_key(), ts(0)))
    from PIL import Image
    from backend.writing.photos import photo_path
    photo_id = new_id()
    photo = photo_path(project_id, photo_id, 'jpg')
    photo.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', (640, 420), (70, 100, 140)).save(photo)
    db.execute('INSERT INTO writing_photos (id, project_id, path, created_at) VALUES (?, ?, ?, ?)',
               (photo_id, project_id, str(photo), ts(3)))
    db.execute('INSERT INTO writing_context_docs (id, project_id, title, content, doc_type, pinned, created_at, updated_at) '
               "VALUES (?, ?, 'The lighthouse', ?, 'worldbuilding', 0, ?, ?)",
               (new_id(), project_id, f'What it looks like:\n\n![](photo:{photo_id})', ts(3), ts(3)))
    # A discussion opened from a highlighted sentence of that chapter, the way
    # the phone's "Discuss rewrite" starts one.
    db.execute(
        'INSERT INTO conversations (id, title, writing_project_id, writing_chapter_id, writing_passage, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        (new_id(), 'Rewrite: The keeper climbs the same stairs…', project_id, chapter_id,
         'The keeper climbs the same stairs every night', ts(11), ts(11)),
    )
    # Context docs are what the scoped writing chat is allowed to see. The
    # character is pinned, so the discussion's prompt carries it on every turn.
    note_ids = {}
    for title, doc_type, content, pinned in [
        ('Lyra Ashworth', 'character',
         'Forty years a keeper. Speaks little, writes everything down in a ledger she never shows anyone.', 1),
        ('Outline', 'outline',
         '1. The storm.\n2. What the light found.\n3. The ledger is opened.', 0),
    ]:
        note_ids[title] = new_id()
        db.execute(
            'INSERT INTO writing_context_docs (id, project_id, title, content, doc_type, pinned, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (note_ids[title], project_id, title, content, doc_type, pinned, ts(12), ts(12)),
        )
    # The outline as it stood before an accepted discussion proposal added
    # its third beat — what the note's history panel offers to restore.
    db.execute(
        'INSERT INTO writing_context_doc_revisions (id, doc_id, title, content, source, message_id, created_at) '
        "VALUES (?, ?, 'Outline', ?, 'accept', NULL, ?)",
        (new_id(), note_ids['Outline'], '1. The storm.\n2. What the light found.', ts(12)),
    )
    # A canon source row with no file behind it: dumps are tens of MB and come
    # from Fandom, so the demo describes the link rather than shipping a wiki.
    # Its status is 'error' (never 'importing', an in-flight state), which is
    # also what keeps the discussion from offering canon tools it cannot run.
    source_id = new_id()
    db.execute(
        'INSERT INTO writing_canon_sources (id, name, wiki_host, source_url, filename, status, pages, chunks, '
        'error, licence, created_at, updated_at) '
        "VALUES (?, 'Lighthouse Wiki', 'lighthouses.fandom.com', NULL, NULL, 'error', 0, 0, "
        "'Demo row: import a Fandom XML dump to make canon searchable', 'CC BY-SA 3.0', ?, ?)",
        (source_id, ts(12), ts(12)),
    )
    db.execute(
        'INSERT INTO writing_project_canon (project_id, source_id, created_at) VALUES (?, ?, ?)',
        (project_id, source_id, ts(12)),
    )

    # Both roll systems switched on, so the book shows its Gacha and Grimoire
    # sections, each with one kept roll and one rerolled one in its history.
    db.execute(
        'UPDATE writing_projects SET gacha_enabled=1, gacha_filters=?, grimoire_enabled=1,'
        ' grimoire_points_per_1000=100, grimoire_bonus_points=50 WHERE id=?',
        ('{"noNsfw": true, "noTech": false, "noCharacterFamiliars": false}', project_id),
    )
    kept_gacha, rerolled_gacha = new_id(), new_id()
    for roll_id, name, rarity, replaced_by, rerolled_at in [
        (rerolled_gacha, 'Intermediate Cooking', 2.3, kept_gacha, ts(11)),
        (kept_gacha, 'Iaijutsu', 3.4, None, None),
    ]:
        db.execute(
            'INSERT INTO writing_rolls (id, project_id, system, category, requested_category, tier, name,'
            ' rarity, description, note, rerolled_at, replaced_by, created_at, updated_at)'
            " VALUES (?, ?, 'gacha', 'skill', 'skill', 'gold', ?, ?, ?, ?, ?, ?, ?, ?)",
            (roll_id, project_id, name, rarity, f'Demo roll: {name}.',
             'Lyra learns it from the old keeper.' if replaced_by is None else '',
             rerolled_at, replaced_by, ts(11), ts(11)),
        )
    entry_ids = []
    for position, (name, domain, cost) in enumerate([
        ('Tidecalling', 'Water', 50), ('Lantern Ward', 'Light', 100), ('Starsight', 'Cosmic', 600),
    ]):
        entry_ids.append(new_id())
        db.execute(
            'INSERT INTO writing_grimoire_entries (id, project_id, name, domain, cost, description,'
            ' position, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (entry_ids[-1], project_id, name, domain, cost, f'Demo grimoire entry: {name}.',
             position, ts(12), ts(12)),
        )
    kept_grimoire, rerolled_grimoire = new_id(), new_id()
    for roll_id, index, replaced_by, rerolled_at in [
        (rerolled_grimoire, 1, kept_grimoire, ts(10)),
        (kept_grimoire, 0, None, None),
    ]:
        name, domain, cost = [('Tidecalling', 'Water', 50), ('Lantern Ward', 'Light', 100)][index]
        db.execute(
            'INSERT INTO writing_rolls (id, project_id, system, category, name, cost, description,'
            ' entry_id, rerolled_at, replaced_by, created_at, updated_at)'
            " VALUES (?, ?, 'grimoire', ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (roll_id, project_id, domain, name, cost, f'Demo grimoire entry: {name}.',
             entry_ids[index], rerolled_at, replaced_by, ts(10), ts(10)),
        )

    return project_id


def seed_ideas(db, page_id):
    # A registered repository. clone_state is 'ready' but no checkout exists
    # under REPOS_ROOT — data/repos/ is one `git clone` away and deliberately
    # excluded from backups, so the demo describes the row rather than shipping
    # a checkout. Re-clone from the Ideas tab to make the code tools live.
    repo_id = new_id()
    db.execute(
        'INSERT INTO repos (id, slug, name, remote_url, branch, clone_state, head_sha, '
        'last_pulled_at, graph_built_at, graph_node_count, is_default, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)',
        (repo_id, 'demo-app', 'Demo App', 'https://github.com/example/demo-app.git', 'main',
         'ready', '0' * 40, ts(1), ts(1), 1840, ts(20), ts(1)),
    )
    snapshot_id = new_id()
    db.execute(
        'INSERT INTO repo_snapshots (id, repo_id, git_sha, git_branch, facts, digest, '
        'change_summary, route_count, table_count, component_count, generated_at, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (snapshot_id, repo_id, '0' * 40, 'main',
         '{"routes": ["/api/health"], "tables": ["notes"], "components": ["App"]}',
         'A small Flask + React app with one API blueprint and a SQLite store.',
         'No structural change since the previous snapshot.', 1, 1, 1, ts(1), ts(1)),
    )

    # Three wiki kinds, since they render differently: an unscoped research
    # note (repo_id NULL), a code note about one module of the repo, and a life
    # article the nightly synthesis pass would have written.
    article_id = new_id()
    db.execute(
        'INSERT INTO wiki_articles (id, repo_id, slug, title, summary, content, kind, revision, '
        'created_at, updated_at) VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)',
        (article_id, 'offline-first-sync', 'Offline-first sync patterns',
         'Notes on conflict-free replicated data types for a single-user app.',
         'CRDTs are likely overkill for a single-user app; a simple last-write-wins per row covers most of what this app needs.',
         'research', 2, ts(8), ts(8)),
    )
    db.execute(
        'INSERT INTO wiki_revisions (id, article_id, revision, title, content, diff, author, note, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (new_id(), article_id, 1, 'Offline-first sync patterns',
         'CRDTs are probably the answer here.',
         '- CRDTs are probably the answer here.\n+ CRDTs are likely overkill for a single-user app;…',
         'agent', 'Narrowed the claim after reading the single-writer constraint.', ts(9)),
    )
    code_article_id = new_id()
    db.execute(
        'INSERT INTO wiki_articles (id, repo_id, slug, title, summary, content, kind, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (code_article_id, repo_id, 'storage-layer', 'Storage layer',
         'How the demo app persists notes.',
         'A single SQLite file opened once per process, with schema applied at startup.',
         'code', ts(1), ts(1)),
    )

    # The life wiki: prose is rendered *from* facts and never revised into
    # itself, so every article has its citing rows beside it
    # (backend/lifewiki/CLAUDE.md).
    life_article_id = new_id()
    db.execute(
        'INSERT INTO wiki_articles (id, repo_id, slug, title, summary, content, kind, created_at, updated_at) '
        'VALUES (?, NULL, ?, ?, ?, ?, ?, ?, ?)',
        (life_article_id, 'routines', 'Routines',
         'Recurring shape of an ordinary week.',
         'Mornings start early, usually with writing before anything else. '
         'Gym three times a week, on a Monday/Wednesday/Friday rhythm.',
         'life', ts(4), ts(1)),
    )
    for statement, source_kind in [
        ('Writes in the morning before other work.', 'journal'),
        ('Goes to the gym on Mondays, Wednesdays and Fridays.', 'calendar'),
    ]:
        db.execute(
            'INSERT INTO life_facts (id, article_id, statement, source_kind, source_id, '
            'first_seen, last_seen, locked, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)',
            (new_id(), life_article_id, statement, source_kind, new_id(), ts(30), ts(1), ts(4)),
        )

    ideas = [
        ('Add a reading-streak counter to Fanfic', 'new'),
        ('Offline-first Journal entry drafts', 'researching'),
        ('Weekly digest email of the past week', 'parked'),
    ]
    researched_id = None
    for title, status in ideas:
        idea_id = new_id()
        db.execute(
            'INSERT INTO ideas (id, title, raw_content, content, status, repo_id, research_state, '
            'researched_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (idea_id, title, title, title, status, repo_id,
             'done' if status == 'researching' else 'idle',
             ts(2) if status == 'researching' else None, ts(8), ts(8)),
        )
        if status == 'researching':
            researched_id = idea_id
            db.execute(
                'INSERT INTO idea_wiki_links (idea_id, article_id, relevance, created_at) VALUES (?, ?, ?, ?)',
                (idea_id, article_id, 0.8, ts(8)),
            )

    # The evidence-backed assessment, the open questions it raised, and the
    # plan that came out of it — all hung off the one researched idea.
    assessment_id = new_id()
    db.execute(
        'INSERT INTO idea_assessments (id, idea_id, snapshot_id, verdict, confidence, rationale, '
        'evidence, on_roadmap, effort, model, assessed_at, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (assessment_id, researched_id, snapshot_id, 'partial', 0.62,
         'Drafts already survive a reload in local storage, but nothing reconciles them with the server copy.',
         '[{"file": "src/components/Journal.tsx", "line": 120, "quote": "localStorage.setItem(draftKey, text)"}]',
         'no', 'medium', 'qwen36', ts(2), ts(2)),
    )
    db.execute('UPDATE ideas SET assessment_id = ? WHERE id = ?', (assessment_id, researched_id))
    for question, key, status, answer in [
        ('Should a draft sync across devices, or stay on the one that wrote it?',
         'draft-sync-scope', 'answered', 'Stay local — this is a single-user app on one machine at a time.'),
        ('What wins when a synced draft and the server entry disagree?', 'draft-conflict', 'open', None),
    ]:
        db.execute(
            'INSERT INTO idea_questions (id, idea_id, question, question_key, why, options, answer, '
            'answered_at, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (new_id(), researched_id, question, key,
             'Changes whether this needs a server round-trip at all.',
             '["local only", "sync across devices"]', answer,
             ts(2) if answer else None, status, ts(2), ts(2)),
        )
    db.execute(
        'INSERT INTO idea_plans (id, idea_id, version, content, spec, model, snapshot_id, created_at, updated_at) '
        'VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?)',
        (new_id(), researched_id,
         '## Plan\n\n1. Keep the existing localStorage draft.\n'
         '2. On mount, offer to restore it when it is newer than the saved entry.\n'
         '3. Clear it once the entry saves.',
         '{"files": ["src/components/Journal.tsx"], "tests": ["src/lib/journalDraft.test.ts"]}',
         'qwen36', snapshot_id, ts(2), ts(2)),
    )

    # A sketch links a paper page to an idea.
    db.execute(
        'INSERT INTO idea_sketches (id, idea_id, page_id, caption, position, created_at) '
        'VALUES (?, ?, ?, ?, 0, ?)',
        (new_id(), researched_id, page_id, 'Draft-restore prompt, sketched out.', ts(2)),
    )


def seed_meetings(db):
    from backend.meetings.storage import mic_path, system_path

    meeting_id = new_id()
    db.execute(
        'INSERT INTO meetings (id, title, status, phase, source, transcript_text, segments, '
        'speaker_names, summary, notes, duration_seconds, started_at, ended_at, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (meeting_id, 'Planning sync', 'done', 'done', 'live',
         "Alex: Let's ship the export feature by Friday.\nSam: Agreed, I'll own the CSV format.",
         '[{"start": 0.0, "end": 4.2, "speaker": "SPEAKER_00", '
         '"text": "Let\'s ship the export feature by Friday."}, '
         '{"start": 4.2, "end": 8.1, "speaker": "SPEAKER_01", '
         '"text": "Agreed, I\'ll own the CSV format."}]',
         '{"SPEAKER_00": "Alex", "SPEAKER_01": "Sam"}',
         'Agreed to ship the export feature by Friday; Sam owns the CSV format.',
         'Follow up on who writes the migration.',
         620.0, ts(6), ts(6), ts(6), ts(6)),
    )
    # The meetings table has no path column — the two tracks are found by
    # convention on the meeting id (backend/meetings/storage.py).
    placeholder_audio(mic_path(meeting_id))
    placeholder_audio(system_path(meeting_id))


def seed_pomodoro(db):
    """A week of Watch timer runs for the Lifestyle focus card: morning work
    blocks with their breaks, a timeout, and one block cancelled partway.
    Days 1-6 only, so nothing seeded can be in the future of a 4am-early run."""
    def run(kind, start, minutes, planned, completed=True):
        db.execute(
            'INSERT INTO pomodoro_sessions (id, kind, date, started_at, ended_at,'
            ' planned_seconds, completed, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
            (new_id(), kind, day_key_for(start), start, start + minutes * 60,
             planned * 60, int(completed), start + minutes * 60),
        )

    for days_ago, blocks in [(1, 4), (2, 2), (3, 0), (4, 3), (5, 1), (6, 2)]:
        clock = day_bounds(today_key(days_ago))[0] + 5 * 3600  # 09:00
        for block in range(blocks):
            run('work', clock, 25, 25)
            clock += 25 * 60
            if block < blocks - 1:
                run('break', clock, 5, 5)
                clock += 5 * 60
        if days_ago in (2, 5):
            run('timeout', clock + 3600, 10, 10)
    run('work', day_bounds(today_key(3))[0] + 10 * 3600, 12, 25, completed=False)



def seed_activity_states(db):
    """Work / leisure / mix switches for the calendar's activity rail: a work
    morning, a mixed afternoon, a leisure evening, yesterday and today. The
    reading seeded in the evening overlaps the leisure, so it stays leisure;
    nothing today is later than now, which would be a switch from the future."""
    now = int(time.time())
    for days_ago in (1, 0):
        start = day_bounds(today_key(days_ago))[0]
        for hours, state, source in ((5, 'work', 'watch'), (9, 'mix', 'phone'),
                                     (14, 'leisure', 'watch')):
            at = start + hours * 3600
            if at <= now:
                db.execute(
                    'INSERT INTO activity_states (id, state, at, source, created_at)'
                    ' VALUES (?, ?, ?, ?, ?)', (new_id(), state, at, source, at))

def seed_lifestyle(db):
    today = today_key()
    # Days ago each habit was ticked, so the streaks and history grid have
    # something to show: an unbroken run, today still open after one, a gap.
    habits = [
        ('Read 20 minutes', [0, 1, 2, 3, 4, 5, 6, 8, 9, 10, 15]),
        ('Stretch', [1, 2, 3, 7, 8]),  # its excused days and cue: seed_coach
        ('Drink water', [0, 2, 4, 5, 6, 12, 13, 14, 15, 16, 17, 18]),
    ]
    for i, (title, days_ago) in enumerate(habits):
        task_id = new_id()
        db.execute(
            'INSERT INTO daily_tasks (id, title, position, created_at, updated_at) VALUES (?, ?, ?, ?, ?)',
            (task_id, title, i, ts(20), ts(20)),
        )
        for n in days_ago:
            db.execute(
                'INSERT INTO daily_task_completions (id, task_id, date, created_at) VALUES (?, ?, ?, ?)',
                (new_id(), task_id, today_key(n), ts(n)),
            )

    todo_ids = {}
    for title, done, lst in [
        ('Renew passport', 0, 'todo'),
        ('Book flight', 0, 'todo'),
        ('Return library books', 1, 'archive'),
    ]:
        todo_ids[title] = new_id()
        db.execute(
            'INSERT INTO todos (id, title, done, completed_at, list, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            (todo_ids[title], title, done, ts(1) if done else None, lst, ts(5), ts(1)),
        )
    # A spoken to-do that has already become one (only 'done' and 'error' are
    # settled states; a 'pending' row would wait on an llm_jobs row that isn't
    # seeded). Its clip is deleted once transcribed, hence no path.
    spoken_id = new_id()
    db.execute(
        'INSERT INTO todos (id, title, done, list, created_at, updated_at) VALUES (?, ?, 0, ?, ?, ?)',
        (spoken_id, 'Call the dentist', 'todo', ts(2), ts(2)),
    )
    db.execute(
        "INSERT INTO todo_recordings (id, path, mime, status, transcript, captured_at, created_at) "
        "VALUES (?, NULL, 'audio/mp4', 'done', ?, ?, ?)",
        (spoken_id, 'call the dentist about the cleaning', ts(2), ts(2)),
    )
    # The Watch's To-do button: one journal entry holding the words, and the
    # to-do made from them under the id the Watch minted.
    watch_todo_id = new_id()
    watch_said = 'pick up the dry cleaning on the way home, the ticket is in my wallet'
    db.execute(
        'INSERT INTO todos (id, title, notes, done, list, created_at, updated_at)'
        ' VALUES (?, ?, ?, 0, ?, ?, ?)',
        (watch_todo_id, 'Pick up the dry cleaning', 'On the way home; the ticket is in my wallet.',
         'todo', ts(1), ts(1)),
    )
    db.execute(
        'INSERT INTO journal_entries (id, content, raw_content, title, todo_id, created_at, updated_at)'
        ' VALUES (?, ?, ?, ?, ?, ?, ?)',
        (new_id(), watch_said, watch_said, 'Dry cleaning', watch_todo_id, ts(1), ts(1)),
    )

    # Today's chat bar restates one of those to-dos, linked to it so ticking
    # either ticks both (backend/day_plan.py) — and "Book flight" has been
    # skipped three mornings running, so it sits out of the plan.
    db.execute(
        'INSERT INTO chat_todos (id, day_key, title, priority, done, created_at, updated_at, '
        'source_type, source_id, reason) VALUES (?, ?, ?, 3, 0, ?, ?, ?, ?, ?)',
        (new_id(), today_key(), 'Renew passport', ts(0), ts(0), 'todo', todo_ids['Renew passport'],
         'Expires next month'),
    )
    db.execute(
        'INSERT INTO chat_todo_suggestions (item_key, title, last_judged_day, ignored_streak, '
        'total_ignored, snoozed_until, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (f"todo:{todo_ids['Book flight']}", 'Book flight', today_key(1), 3, 4, today_key(-3), ts(0)),
    )

    session_id = new_id()
    db.execute(
        'INSERT INTO workout_sessions (id, date, location_type, duration_minutes, intensity_rating, '
        'raw_text, parse_status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (session_id, today, 'building', 50, 4, 'Squats 185,5\nSquats 185,5\nSquats 185,5', 'done', ts(0), ts(0)),
    )
    db.execute("UPDATE workout_sessions SET capture_kind='strength', started_at=?, ended_at=? WHERE id=?",
               (ts(0) - 3000, ts(0), session_id))
    exercise_id = new_id()
    db.execute(
        'INSERT INTO workout_exercises (id, session_id, name_raw, name_canonical, position) VALUES (?, ?, ?, ?, 0)',
        (exercise_id, session_id, 'squats', 'squat'),
    )
    db.execute('UPDATE workout_exercises SET logged_at=?, logged_order=1 WHERE id=?', (ts(0), exercise_id))
    for i, (weight, reps) in enumerate([(185, 5), (185, 5), (185, 5)]):
        db.execute(
            'INSERT INTO workout_sets (id, exercise_id, weight, reps, set_order) VALUES (?, ?, ?, ?, ?)',
            (new_id(), exercise_id, weight, reps, i),
        )

    db.execute(
        'INSERT INTO body_weight_logs (id, date, weight, weight_unit, created_at, updated_at) VALUES (?, ?, ?, \'kg\', ?, ?)',
        (new_id(), today, 78.2, ts(0), ts(0)),
    )

    # Daily selfie, one per date (the column is UNIQUE).
    from backend.lifestyle.storage import selfie_path

    for days_ago in (0, 1):
        date = today_key(days_ago)
        selfie_id = new_id()
        path = selfie_path(selfie_id, 'jpg')
        placeholder_image(path, date, size=(480, 640), color=(120, 100, 130))
        db.execute(
            'INSERT INTO lifestyle_selfies (id, date, path, mime, created_at) VALUES (?, ?, ?, ?, ?)',
            (selfie_id, date, str(path), 'image/jpeg', ts(days_ago)),
        )

    for days_ago in range(3):
        date = today_key(days_ago)
        db.execute(
            'INSERT INTO sleep_logs (id, date, wake_at, sleep_at, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            (new_id(), date, ts(days_ago, 8), ts(days_ago + 1, -1), ts(days_ago), ts(days_ago)),
        )

    _seed_weather(db)


def seed_apple_health(db):
    """What the iPhone app uploads from HealthKit (backend/apple_health/).

    Leave one missing night so the weekly sleep graph demonstrates unknown
    readings. Calendar manual times still outrank these independent sensor
    metrics. Include both historical kg and mislabelled pound weigh-ins.
    """
    import uuid
    from datetime import datetime, timedelta

    def hk_id() -> str:
        return str(uuid.uuid4()).upper()

    received = ts(0)
    rows = []
    for days_ago in (0, 1, 3, 4, 5, 6):
        day = datetime.fromisoformat(today_key(days_ago))
        # Asleep from 23:40 the night before to 07:15, with a short wake.
        start = (day - timedelta(minutes=20)).timestamp()
        mid = (day + timedelta(hours=3)).timestamp()
        end = (day + timedelta(hours=7, minutes=15)).timestamp()
        rows += [
            (hk_id(), 'HKCategoryTypeIdentifierSleepAnalysis', 'category', start, mid, 3, None),
            (hk_id(), 'HKCategoryTypeIdentifierSleepAnalysis', 'category', mid, mid + 600, 2, None),
            (hk_id(), 'HKCategoryTypeIdentifierSleepAnalysis', 'category', mid + 600, end, 4, None),
        ]
    for hours_ago, bpm in ((1, 64), (3, 71), (6, 88), (10, 58)):
        moment = ts(0, hours_ago)
        rows.append((hk_id(), 'HKQuantityTypeIdentifierHeartRate', 'quantity', moment, moment, bpm, 'count/min'))
    for days_ago, value in ((1, 172.4), (2, 78.5)):
        moment = datetime.fromisoformat(today_key(days_ago)).replace(hour=9).timestamp()
        rows.append((hk_id(), 'HKQuantityTypeIdentifierBodyMass', 'quantity', moment, moment, value, 'kg'))
    db.executemany(
        'INSERT INTO health_samples (id, type, kind, start_ts, end_ts, value, unit, source_name,'
        ' source_bundle, device, metadata, received_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
        [(*r, 'Apple Watch', 'com.apple.health.demo', 'Watch7,9', None, received) for r in rows],
    )

    for days_ago, minutes, steps, kcal in [
        (0, 18, 4200, 210), (1, 46, 9800, 520), (2, 31, 7600, 380), (3, 5, 2100, 90),
        (4, 62, 12400, 640), (5, 24, 6900, 300), (6, 38, 8800, 450),
    ]:
        for type_, value, unit in (
            ('HKQuantityTypeIdentifierAppleExerciseTime', minutes, 'min'),
            ('HKQuantityTypeIdentifierStepCount', steps, 'count'),
            ('HKQuantityTypeIdentifierActiveEnergyBurned', kcal, 'kcal'),
        ):
            db.execute(
                'INSERT INTO health_daily (date, type, value, unit, updated_at) VALUES (?,?,?,?,?)',
                (today_key(days_ago), type_, value, unit, received),
            )

    for days_ago, activity, name, minutes, kcal, meters in [
        (1, 52, 'walking', 42, 190, 3400),
        (4, 37, 'running', 31, 340, 5200),
    ]:
        start = ts(days_ago, 5)
        db.execute(
            'INSERT INTO health_workouts (id, activity_type, activity_name, start_ts, end_ts, duration_s,'
            ' energy_kcal, distance_m, source_name, source_bundle, metadata, received_at)'
            ' VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
            (hk_id(), activity, name, start, start + minutes * 60, minutes * 60, kcal, meters,
             'Apple Watch', 'com.apple.health.demo', '{"HKIndoorWorkout":false}', received),
        )
        if name == 'running':
            # Heart rate through the run, so its stars come from heart rate
            # (~83% of the 186 peak: four) and the walk shows the energy fallback.
            for minute, bpm in ((2, 138), (8, 152), (14, 158), (20, 161), (26, 186), (30, 150)):
                moment = start + minute * 60
                db.execute(
                    'INSERT INTO health_samples (id, type, kind, start_ts, end_ts, value, unit, source_name,'
                    ' source_bundle, device, metadata, received_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                    (hk_id(), 'HKQuantityTypeIdentifierHeartRate', 'quantity', moment, moment, bpm,
                     'count/min', 'Apple Watch', 'com.apple.health.demo', 'Watch7,9', None, received),
                )

    from backend.apple_health.lifestyle import reconcile
    reconcile(db)


def seed_location(db):
    """The phone's location trail (backend/location/), so the Journal shows a
    map card for today and yesterday: a morning at home, a recorded walk
    downtown, an afternoon there, and coarse fixes on the way back -- the same
    mix of fine routes and sparse jumps the phone really uploads. The seeded
    journal entries sit near 43.6532,-79.3832, so they land on the map too."""
    import math

    received = ts(0)
    rows = []
    for days_ago in (0, 1):
        start, _ = day_bounds(today_key(days_ago))
        home, downtown = (43.6677, -79.3948), (43.6532, -79.3832)
        rows.append((f'visit-{start}-home', start + 3 * 3600, today_key(days_ago), *home, 25.0,
                     None, None, 'visit', start + 5 * 3600, received, None))
        walk_start = start + 5 * 3600 + 120
        for i in range(40):
            f = i / 39
            lat = home[0] + (downtown[0] - home[0]) * f
            lon = home[1] + (downtown[1] - home[1]) * f + 0.0012 * math.sin(f * math.pi * 3)
            rows.append((f'fix-{start}-{i:03d}', walk_start + i * 45, today_key(days_ago), lat, lon,
                         8.0, 90.0, 1.4, 'fine', None, received, 'walking'))
        arrive = walk_start + 40 * 45 + 60
        rows.append((f'visit-{start}-downtown', arrive, today_key(days_ago), *downtown, 30.0,
                     None, None, 'visit', arrive + 3 * 3600, received, None))
        for i, (lat, lon) in enumerate(((43.6600, -79.3790), (43.6650, -79.3900))):
            rows.append((f'sig-{start}-{i}', arrive + 3 * 3600 + (i + 1) * 900, today_key(days_ago),
                         lat, lon, 300.0, None, None, 'coarse', None, received, 'automotive'))
        # The ride home, recorded in transit mode: a solid line, not a jump.
        ride_start = arrive + 3 * 3600 + 2400
        for i in range(8):
            f = (i + 1) / 9
            rows.append((f'ride-{start}-{i}', ride_start + i * 90, today_key(days_ago),
                         43.6650 + (home[0] - 43.6650) * f, -79.3900 + (home[1] + 79.3900) * f,
                         45.0, None, 11.0, 'transit', None, received, 'automotive'))
        # Home again for the evening, so the day has a commute each way.
        rows.append((f'visit-{start}-evening', arrive + 4 * 3600, today_key(days_ago), *home, 25.0,
                     None, None, 'visit', None if days_ago == 0 else arrive + 9 * 3600, received, None))
    db.executemany(
        'INSERT INTO location_points (id, fix_ts, day_key, latitude, longitude, accuracy_m, altitude_m,'
        ' speed_mps, kind, departed_ts, received_at, activity) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
        rows,
    )
    # Yesterday's map has something drawn on it: a ring around downtown and a
    # highlighted stretch of the walk (backend/location/drawing.py).
    import json
    ring = [[round(43.6532 + 0.0018 * math.sin(a / 12 * 2 * math.pi), 6),
             round(-79.3832 + 0.0025 * math.cos(a / 12 * 2 * math.pi), 6), 0.6] for a in range(13)]
    strokes = [
        {'id': 'seed-stroke-ring', 'tool': 'pen', 'color': '#dc2626', 'width': 4, 'points': ring},
        {'id': 'seed-stroke-walk', 'tool': 'highlight', 'color': '#facc15', 'width': 18,
         'points': [[43.6640, -79.3925], [43.6600, -79.3880]]},
    ]
    db.execute('INSERT INTO location_drawings (day_key, strokes, revision, updated_at) VALUES (?,?,?,?)',
               (today_key(1), json.dumps(strokes), 1, received))


def seed_work_attendance(db):
    """Yesterday's seeded afternoon downtown, as the work calendar records it:
    a one-off "At Downtown office" event, since the demo has no recurring work
    event (backend/location/work_calendar.py), carrying the day whose map
    shows it. Runs after seed_memory, which
    makes the office a Work place."""
    from datetime import datetime

    start, _ = day_bounds(today_key(1))
    arrive = start + 5 * 3600 + 120 + 40 * 45 + 60
    leave = arrive + 3 * 3600
    clock = lambda t: datetime.fromtimestamp(t).strftime('%H:%M')  # noqa: E731
    event_id = new_id()
    db.execute(
        'INSERT INTO calendar_events (id, title, description, date, time, end_time, created_at,'
        ' category_tags, classified_at, map_day) VALUES (?,?,?,?,?,?,?,?,?,?)',
        (event_id, 'At Downtown office', 'Recorded from your location trail.',
         datetime.fromtimestamp(arrive).date().isoformat(), clock(arrive), clock(leave), ts(1),
         json.dumps(['work']), ts(1), today_key(1)))
    db.execute(
        'INSERT INTO work_attendance (day_key, event_id, occurrence_date, created_event, place_name,'
        ' written_time, written_end_time, released, updated_at) VALUES (?,?,NULL,1,?,?,?,0,?)',
        (today_key(1), event_id, 'Downtown office', clock(arrive), clock(leave), ts(1)))


def _seed_weather(db):
    """The Lifestyle weather strip: a day's sunrise/sunset, its resolved
    location, and the hourly series drawn across it."""
    lat, lon = 43.6532, -79.3832
    for days_ago in (0, 1):
        day_key = today_key(days_ago)
        midnight = int(time.mktime(time.strptime(day_key, '%Y-%m-%d')))
        db.execute(
            'INSERT INTO lifestyle_weather_days (id, day_key, sunrise_ts, sunset_ts, latitude, '
            'longitude, location_source, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (new_id(), day_key, midnight + 6 * 3600 + 40 * 60, midnight + 20 * 3600 + 15 * 60,
             lat, lon, 'settings', ts(days_ago), ts(days_ago)),
        )
        db.execute(
            'INSERT INTO lifestyle_weather_locations (id, day_key, latitude, longitude, source, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            (new_id(), day_key, lat, lon, 'settings', ts(days_ago)),
        )
        for hour in range(0, 24, 3):
            temperature = 12.0 + 6.0 * (1 - abs(hour - 14) / 14)
            db.execute(
                'INSERT INTO lifestyle_weather_hours (id, day_key, hour_ts, weather_code, '
                'temperature_c, wet_bulb_c, humidity_pct, apparent_c, wind_kmh, gust_kmh, is_day, '
                'is_actual, latitude, longitude, location_source, created_at, updated_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (new_id(), day_key, midnight + hour * 3600, 1 if hour < 15 else 3,
                 round(temperature, 1), round(temperature - 3.5, 1), 62.0,
                 # Windy through the afternoon, so the card shows what wind looks like.
                 round(temperature - (4.0 if 12 <= hour < 18 else 1.0), 1),
                 32.0 if 12 <= hour < 18 else 9.0, 55.0 if 12 <= hour < 18 else 16.0,
                 1 if 7 <= hour < 20 else 0,
                 1 if days_ago else 0, lat, lon, 'settings', ts(days_ago), ts(days_ago)),
            )


def seed_paper(db):
    from backend.paper.storage import page_image_path, pasted_image_path

    paper_id = new_id()
    db.execute(
        'INSERT INTO papers (id, title, created_at, updated_at, content_updated_at) '
        'VALUES (?, ?, ?, ?, ?)',
        (paper_id, 'Meeting notes', ts(3), ts(3), ts(3)),
    )
    page_id = new_id()
    snapshot_path = page_image_path(paper_id, page_id)
    placeholder_image(snapshot_path, 'page 1', size=(1000, 1400), color=(245, 245, 240))
    db.execute(
        'INSERT INTO paper_pages (id, paper_id, position, strokes, width, height, image_path, '
        'created_at, updated_at) VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?)',
        (page_id, paper_id, '[]', 1000, 1400, str(snapshot_path), ts(3), ts(3)),
    )

    # A second paper, already filed into the Journal: flagged mid-morning and
    # drawn on until the evening, so the demo feed shows a card sitting at the
    # time the drawing stopped rather than at the time it was filed. Nothing
    # seeded archive_requested_at before, so the Journal's paper card had never
    # appeared in ./test-env.sh at all.
    filed_at, drawn_until = filed_day(2)
    filed_id = new_id()
    db.execute(
        'INSERT INTO papers (id, title, archive_requested_at, created_at, updated_at, '
        'content_updated_at) VALUES (?, ?, ?, ?, ?, ?)',
        (filed_id, 'Reading notes', filed_at, filed_at, drawn_until, drawn_until),
    )
    filed_page_id = new_id()
    filed_snapshot = page_image_path(filed_id, filed_page_id)
    placeholder_image(filed_snapshot, 'filed page', size=(1000, 1400), color=(245, 245, 240))
    db.execute(
        'INSERT INTO paper_pages (id, paper_id, position, strokes, width, height, image_path, '
        'created_at, updated_at) VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?)',
        (filed_page_id, filed_id, '[]', 1000, 1400, str(filed_snapshot), filed_at, drawn_until),
    )

    # A picture pasted onto the page — it keeps its own box, which is what the
    # x/y/width/height columns are (backend/paper/CLAUDE.md).
    image_id = new_id()
    pasted_path = pasted_image_path(paper_id, image_id, 'jpg')
    placeholder_image(pasted_path, 'pasted', size=(320, 240))
    db.execute(
        'INSERT INTO paper_page_images (id, page_id, file_path, x, y, width, height, rotation, '
        'flipped, locked, position, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, ?, ?)',
        (image_id, page_id, str(pasted_path), 120.0, 200.0, 320.0, 240.0, ts(3), ts(3)),
    )
    # Native ink is opaque to Linux. Seed an explicitly unavailable original,
    # not invented bytes that would masquerade as a valid PencilKit file.
    native_id, native_page = new_id(), new_id()
    native_preview = page_image_path(native_id, native_page)
    placeholder_image(native_preview, 'Native drawing preview', size=(1240, 1754))
    db.execute('INSERT INTO papers(id,title,created_at,updated_at) VALUES (?,?,?,?)',
               (native_id, 'Apple drawing (preview demo)', ts(1), ts(1)))
    db.execute('INSERT INTO paper_pages(id,paper_id,width,height,image_path,created_at,updated_at) VALUES (?,?,2100,2970,?,?,?)',
               (native_page, native_id, str(native_preview), ts(1), ts(1)))
    db.execute('INSERT INTO paper_native_ink(id,format,file_path,sha256,preview_sha256,created_at,updated_at) VALUES (?,?,?,?,?,?,?)',
               (native_page, 'pencilkit-v1', str(native_preview.with_suffix('.drawing')),
                '0' * 64, hashlib.sha256(native_preview.read_bytes()).hexdigest(), ts(1), ts(1)))
    return page_id


def seed_email(db):
    """Two accounts and the mail the Jobs linkage sweep reads.

    Returns the ids seed_jobs needs, keyed by role rather than position — it
    links one specific message to an application, and an index would quietly
    point at a different one the moment this list grows.
    """
    from backend.email import media

    gmail_id = new_id()
    db.execute(
        'INSERT INTO email_accounts (id, provider, email_address, access_token, refresh_token, '
        'token_expires_at, scope, sync_enabled, last_synced_at, created_at, updated_at, '
        'connected_at, refresh_expires_at, auth_error, auth_error_at, auth_notified_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)',
        # Disconnected, so the reconnect banner has something to show.
        (gmail_id, 'gmail', 'jordan.rivera@example.com', 'fake-not-a-real-access-token',
         'fake-not-a-real-refresh-token', ts(-1), 'https://www.googleapis.com/auth/gmail.readonly',
         ts(0), ts(30), ts(0), ts(7), ts(0), '400 invalid_grant: Token has been expired or revoked.',
         ts(0), ts(0)),
    )
    imap_id = new_id()
    db.execute(
        'INSERT INTO email_accounts (id, provider, email_address, imap_host, imap_port, '
        'imap_username, imap_password, uid_validity, uid_next, sync_enabled, last_synced_at, '
        'created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)',
        (imap_id, 'imap', 'jordan@example.net', 'imap.example.net', 993, 'jordan@example.net',
         'fake-not-a-real-password', 1, 4210, ts(0), ts(30), ts(0)),
    )

    messages = [
        ('confirmation', 'Thanks for applying to Globex', 'Globex Careers',
         'careers@globex.example.com',
         'We have received your application for Backend Engineer.',
         'job_application', 'sent', 4),
        ('rejection', 'Update on your Initech application', 'Initech Recruiting',
         'no-reply@initech.example.com',
         'After careful consideration we have decided to move forward with other candidates.',
         'job_application', 'rejection', 2),
        ('interview', 'Globex — next steps', 'Dana Okafor', 'dana.okafor@globex.example.com',
         'We would like to set up a technical interview next week. Are you free Tuesday?',
         'job_application', 'interview_next_step', 2),
        ('newsletter', 'This week in backend engineering', 'The Backend Weekly',
         'hello@backendweekly.example.com',
         'Five things worth reading about databases this week.',
         'newsletter', None, 1),
    ]
    email_ids = {}
    for role, subject, sender, sender_email, body, category, job_status, days_ago in messages:
        email_id = new_id()
        email_ids[role] = email_id
        db.execute(
            'INSERT INTO emails (id, account_id, provider_message_id, thread_id, subject, sender, '
            'sender_email, snippet, body_text, body_html, label_ids, received_at, category, '
            'job_status, classified_at, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (email_id, gmail_id, f'msg-{role}', f'thread-{role}', subject, sender, sender_email,
             body[:80], body, f'<p>{body}</p>', '["INBOX"]', ts(days_ago), category, job_status,
             ts(days_ago), ts(days_ago)),
        )
        high = role == 'interview'
        db.execute('UPDATE emails SET importance=?, importance_reason=?, summary=?, briefed_at=? WHERE id=?',
                   ('high' if high else 'low', 'job_next_step' if high else None, body[:120], ts(days_ago), email_id))

    # One remote image the fetcher stored, one it skipped — the two states the
    # Email view actually renders differently.
    logo = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64
    digest = media.content_hash(logo)
    path = media.path_for(digest, 'png')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(logo)
    db.execute(
        'INSERT INTO email_images (url_hash, url, content_hash, extension, content_type, '
        'byte_size, status, attempt_count, created_at, fetched_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?)',
        (media.url_hash('https://backendweekly.example.com/logo.png'),
         'https://backendweekly.example.com/logo.png', digest, 'png', 'image/png',
         len(logo), 'stored', ts(1), ts(1)),
    )
    db.execute(
        'INSERT INTO email_images (url_hash, url, status, attempt_count, error, created_at) '
        'VALUES (?, ?, ?, 1, ?, ?)',
        (media.url_hash('https://tracker.example.com/pixel.gif'),
         'https://tracker.example.com/pixel.gif', 'skipped', 'Tracking pixel.', ts(1)),
    )
    return email_ids


def seed_piano(db):
    from backend.piano.storage import piano_dir

    piece_id = new_id()
    score_path = piano_dir(piece_id) / 'score.musicxml'
    placeholder_text(score_path, '<?xml version="1.0"?>\n<score-partwise version="4.0"/>\n')
    db.execute(
        'INSERT INTO piano_pieces (id, title, composer, source_filename, score_path, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?)',
        (piece_id, 'Prelude in C', 'J. S. Bach', 'prelude-in-c.musicxml', str(score_path), ts(14), ts(14)),
    )
    db.execute(
        'INSERT OR REPLACE INTO piano_practice_preferences (id, session_minutes, skill_level, '
        'jazz_percent, updated_at) VALUES (1, ?, ?, ?, ?)',
        (25, 'intermediate', 40, ts(14)),
    )

    day_key = today_key()
    exercises = [
        ('scales-major', 0, 'C', 96, 5, None, None, None),
        ('ii-v-i-voicings', 1, 'F', 84, 8, None, None, None),
        ('repertoire', 2, None, None, 12, piece_id, 1, 16),
    ]
    exercise_ids = []
    for key, position, key_name, tempo, minutes, piece, m_start, m_end in exercises:
        exercise_id = new_id()
        exercise_ids.append(exercise_id)
        db.execute(
            'INSERT INTO piano_daily_exercises (id, day_key, exercise_key, position, key_name, '
            'target_tempo, minutes, piano_piece_id, measure_start, measure_end, completed_at, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (exercise_id, day_key, key, position, key_name, tempo, minutes, piece, m_start, m_end,
             ts(0) if position == 0 else None, ts(0)),
        )
    db.execute(
        'INSERT INTO piano_exercise_attempts (id, daily_exercise_id, started_at, completed_at, '
        'tempo, correct_notes, wrong_notes, onset_accuracy, duration_accuracy, tempo_stability, '
        'velocity_evenness, achieved_tempo, self_rating, notes, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (new_id(), exercise_ids[0], ts(0, 2), ts(0, 1), 96, 188, 12, 0.94, 0.88, 0.91, 0.83, 92.4,
         4, 'Left hand lagged in the descending run.', ts(0)),
    )

    # The media archive lives on the backup drive in real use; here it's a
    # scratch root (PIANO_ARCHIVE_ROOT), so the file resolve_path() looks for
    # actually exists.
    archive_root = Path(os.environ['PIANO_ARCHIVE_ROOT'])
    relative_path = 'sheet-music/prelude-in-c.pdf'
    archive_file = archive_root / relative_path
    placeholder_text(archive_file, '%PDF-1.4\n% placeholder score for the demo database\n')
    db.execute(
        'INSERT INTO media_archive_items (id, collection, title, creator, media_type, '
        'source_filename, relative_path, source_url, content_type, size_bytes, sha256, '
        'practice_compatible, favorite, piano_piece_id, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?, ?)',
        (new_id(), 'piano', 'Prelude in C — score', 'J. S. Bach', 'file',
         'prelude-in-c.pdf', relative_path, None, 'application/pdf',
         archive_file.stat().st_size, None, piece_id, ts(14), ts(14)),
    )


def seed_practice(db):
    """Drill progress. `snippet_id` is not a foreign key — the snippet bank is a
    git-versioned list in backend/practice/snippets.py — so the ids are taken
    from it rather than invented, or the Practice tab shows progress for
    snippets that don't exist."""
    from backend.practice.snippets import SNIPPETS

    snippet_ids = [s['id'] for s in SNIPPETS[:3]]
    for i, snippet_id in enumerate(snippet_ids):
        db.execute(
            'INSERT INTO practice_progress (snippet_id, attempts_count, last_wpm, last_accuracy, '
            'best_wpm, best_accuracy, last_practiced_at, recall_attempts_count, recall_passes, '
            'last_recall_passed, last_recall_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (snippet_id, 3 + i, 48.0 + i, 0.96, 54.0 + i, 0.99, ts(i), 2, 1,
             1 if i == 0 else 0, ts(i), ts(i)),
        )
        db.execute(
            'INSERT INTO practice_attempts (id, snippet_id, wpm, accuracy, error_count, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            (new_id(), snippet_id, 48.0 + i, 0.96, 2, ts(i)),
        )
    db.execute(
        'INSERT INTO practice_recall_attempts (id, snippet_id, submitted, verdict, passed, '
        'feedback, graded_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (new_id(), snippet_ids[0], "const [count, setCount] = useState(0);", 'pass', 1,
         'Correct, though the import line was missing.', 'model', ts(0)),
    )


def seed_notes(db):
    """Notes to self — a short spaced-repetition queue over the user's own
    reminders, with the revision history a note edit leaves behind."""
    # The first is due now, so /api/notes/due actually surfaces something; a
    # queue where everything is scheduled for later renders as an empty view.
    notes = [
        ('The squeaky drawer needs a shim, not oil.', 3, -1),
        ('Passport expires in November — renew before booking anything.', 7, 4),
    ]
    for content, interval_days, due_in in notes:
        note_id = new_id()
        db.execute(
            'INSERT INTO notes_to_self (id, content, interval_days, due, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            (note_id, content, interval_days, ts(-due_in), ts(10), ts(2)),
        )
        db.execute(
            'INSERT INTO note_to_self_revisions (id, note_id, content, created_at) VALUES (?, ?, ?, ?)',
            (new_id(), note_id, content.replace('.', '', 1), ts(10)),
        )


def seed_notebook(db, journal_ids):
    """Markdown files under NOTEBOOK_ROOT plus their review state. The path
    column is relative to the root (backend/routes/notebook.py), so the files
    have to exist for the rows to resolve."""
    root = Path(os.environ['NOTEBOOK_ROOT'])
    pages = [
        ('diary/2024-05-01.md', '# May 1\n\nRained all day. Read on the porch anyway.\n', 1),
        ('reference/knots.md', '# Knots\n\n- Bowline: a loop that will not slip.\n- Clove hitch.\n', 1),
        ('scratch/ideas.md', '# Scratch\n\nHalf-formed things that are not ideas yet.\n', 0),
    ]
    for rel, body, enabled in pages:
        placeholder_text(root / rel, body)
        db.execute(
            'INSERT INTO notebook_review_state (path, enabled, fsrs_state, due, created_at, updated_at) '
            'VALUES (?, ?, ?, ?, ?, ?)',
            (rel, enabled,
             '{"stability": 4.2, "difficulty": 5.1, "reps": 3}' if enabled else None,
             ts(-2) if enabled else None, ts(12), ts(2)),
        )
    db.execute(
        'INSERT INTO notebook_diary_promotions (date, journal_entry_id, promoted_at) VALUES (?, ?, ?)',
        ('2024-05-01', journal_ids[0], ts(6)),
    )


def seed_study(db):
    """Study sources plus the notebook notes they are bound to.

    Three rows on purpose: they cover all three `kind`s and both terminal
    `import_status` values, so the library, the desk and the failure state are
    all reachable in the demo. The two `ready` rows get real files, because the
    left pane parses what it is given — pdf.js for the PDF, a sandboxed iframe
    for the article.

    The YouTube row is deliberately `error`, not `ready`: seeding a playable
    video would mean shipping one (or depending on ffmpeg being installed), and
    a `ready` row pointing at bytes that do not exist demos worse than the
    failure UI does. `importing` is not an option — it is an in-flight state and
    `_reset_stale_study_imports` would rewrite it on the next start.

    Its title and duration are still filled in, which is the honest shape of
    that failure: yt-dlp's metadata pass succeeded and the download did not.

    That choice has since acquired a second justification. Videos live on the
    external archive drive and nowhere else, so a `ready` video row would mean
    a seed run writing to `STUDY_ARCHIVE_ROOT` — and a seeder that touches the
    archive is a seeder that can touch the real one when an env var is missed.

    The article row is left in `note_mode='paper'` so the demo opens on the
    handwriting half rather than only ever on the Notebook one. Its paper is an
    ordinary `papers` row, which is the whole point of borrowing rather than
    modelling: it is also listed in the Paper tab.
    """
    from backend.paper.storage import page_image_path
    from backend.study.storage import source_file_path

    notebook_root = Path(os.environ['NOTEBOOK_ROOT'])

    pdf_id, web_id, video_id = str(ULID()), str(ULID()), str(ULID())

    pdf_note = 'study/attention-is-all-you-need.md'
    placeholder_text(
        notebook_root / pdf_note,
        '# Attention Is All You Need\n\n'
        '- Self-attention replaces recurrence entirely.\n'
        '- Positional encoding is what puts order back in.\n'
        '- See also [[reference/knots]] for how a link renders.\n',
    )
    pdf_path = source_file_path(pdf_id, 'book', 'pdf', 'pdf')
    placeholder_pdf(pdf_path, ['Attention Is All You Need', '2. Background', '3. Model Architecture'])

    web_note = 'study/wal-mode.md'
    placeholder_text(
        notebook_root / web_note,
        '# WAL mode\n\n- Readers do not block the writer.\n- One writer at a time.\n',
    )
    web_path = source_file_path(web_id, 'article', 'html', 'web')
    placeholder_text(
        web_path,
        '<h1>Write-Ahead Logging</h1>\n'
        '<p>WAL mode permits many simultaneous readers and one writer.</p>\n'
        '<p>The rollback journal is replaced by an append-only log.</p>\n',
    )

    # `position` means whatever the row's `kind` says it means: page 2 of the
    # PDF, seconds into the video. The web row leaves it null, which is the
    # permanent state for an article — a sandboxed iframe's scroll is
    # unreadable from outside it.
    # A handwriting paper for the article row, created the way the desk creates
    # one: an ordinary paper with a single blank page. The snapshot matters —
    # it is the whole of what the Paper explorer grid shows.
    study_paper_id = new_id()
    db.execute(
        'INSERT INTO papers (id, title, created_at, updated_at, content_updated_at) '
        'VALUES (?, ?, ?, ?, ?)',
        (study_paper_id, 'Write-Ahead Logging — worked through', ts(3), ts(3), ts(3)),
    )
    study_page_id = new_id()
    study_snapshot = page_image_path(study_paper_id, study_page_id)
    placeholder_image(study_snapshot, 'WAL, by hand', size=(1000, 1400),
                      color=(245, 245, 240))
    db.execute(
        'INSERT INTO paper_pages (id, paper_id, position, strokes, width, height, image_path, '
        'created_at, updated_at) VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?)',
        (study_page_id, study_paper_id, '[]', 1000, 1400, str(study_snapshot),
         ts(3), ts(3)),
    )

    # A fourth source, already filed into the Journal. It carries both halves
    # the card is meant to show together — a paper with pages and a Notebook
    # note — so ./test-env.sh demonstrates the whole card rather than a header.
    # A separate row from the three above on purpose: filing one takes it out
    # of the library, and the article row is what makes the desk open on the
    # handwriting half.
    filed_at, worked_until = filed_day(2, worked_hour=10)
    filed_source_id = str(ULID())
    filed_note = 'study/transformers-lecture.md'
    placeholder_text(
        notebook_root / filed_note,
        '# Transformers, lecture 3\n\n'
        '- Q, K, V are three projections of the same input.\n'
        '- Multi-head attention is the same operation run in parallel subspaces.\n'
        '- Residual stream is the thing every block reads from and writes back to.\n',
    )
    os.utime(notebook_root / filed_note, (worked_until, worked_until))
    filed_paper_id = new_id()
    db.execute(
        'INSERT INTO papers (id, title, created_at, updated_at, content_updated_at) '
        'VALUES (?, ?, ?, ?, ?)',
        (filed_paper_id, 'Transformers — worked through', filed_at, worked_until,
         worked_until),
    )
    for position, label in enumerate(('attention, by hand', 'the residual stream')):
        filed_page_id = new_id()
        filed_snapshot = page_image_path(filed_paper_id, filed_page_id)
        placeholder_image(filed_snapshot, label, size=(1000, 1400),
                          color=(245, 245, 240))
        db.execute(
            'INSERT INTO paper_pages (id, paper_id, position, strokes, width, height, '
            'image_path, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (filed_page_id, filed_paper_id, position, '[]', 1000, 1400,
             str(filed_snapshot), filed_at, worked_until),
        )
    db.execute(
        'INSERT INTO study_sources (id, title, kind, source_url, file_path, content_type, '
        'size_bytes, duration_seconds, note_path, paper_id, note_mode, import_status, '
        'import_error, last_opened_at, position, archive_requested_at, created_at, '
        'updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (filed_source_id, 'Transformers, lecture 3', 'youtube',
         'https://www.youtube.com/watch?v=zxQyTK8quyY', None, None, 0, 1680,
         filed_note, filed_paper_id, 'paper', 'ready', None, filed_at, 1680,
         filed_at, filed_at, worked_until),
    )

    rows = [
        # id, title, kind, source_url, file_path, content_type, size_bytes,
        # duration, note_path, paper_id, note_mode, status, error,
        # last_opened_at, position
        (pdf_id, 'Attention Is All You Need', 'pdf', None, str(pdf_path),
         'application/pdf', pdf_path.stat().st_size, None, pdf_note, None, 'note',
         'ready', None, ts(1), 2),
        (web_id, 'Write-Ahead Logging', 'web', 'https://www.sqlite.org/wal.html',
         str(web_path), 'text/html', web_path.stat().st_size, None, web_note,
         study_paper_id, 'paper', 'ready', None, ts(3), None),
        (video_id, 'Backpropagation, step by step', 'youtube',
         'https://www.youtube.com/watch?v=Ilg3gGewQ5U', None, None, 0, 501,
         None, None, 'note', 'error',
         'ERROR: Requested format is not available', None, None),
    ]
    for row in rows:
        db.execute(
            'INSERT INTO study_sources (id, title, kind, source_url, file_path, content_type, '
            'size_bytes, duration_seconds, note_path, paper_id, note_mode, import_status, '
            'import_error, last_opened_at, position, archive_requested_at, created_at, '
            'updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (*row, None, ts(20), ts(1)),
        )


def seed_files():
    """The Files/Editor tab is pure filesystem — it has no table of its own, so
    an otherwise fully-seeded demo still opens it on an empty tree. Writes a
    small tree under FILES_ROOT instead (backend/files_config.py)."""
    root = Path(os.environ['FILES_ROOT'])
    files = {
        'README.md': (
            '# Notes\n\nThis is the Files tab, pointed at a scratch directory by '
            'test-env.sh.\nEdit anything here — it is throwaway demo content.\n'
        ),
        'projects/lighthouse.md': (
            '# Lighthouse piece\n\n- [ ] Finish the storm chapter\n'
            '- [x] Research 19th-century keeper logs\n'
        ),
        'projects/todo.md': '# Todo\n\n- Renew passport\n- Book flight\n',
        'snippets/sqlite.md': (
            '# SQLite\n\n```sql\nPRAGMA journal_mode=WAL;\n```\n\n'
            'WAL lets one writer and many readers coexist.\n'
        ),
        'snippets/hello.py': 'def main():\n    print("hello")\n\n\nif __name__ == "__main__":\n    main()\n',
    }
    for rel, body in files.items():
        placeholder_text(root / rel, body)


def seed_memory(db):
    """The one standing document about the user, plus the revisions every write
    snapshots (backend/memory.py). Nothing but Settings → Memory writes it."""
    # Home and the office sit on the seeded trail's two visits (seed_location),
    # so the Journal's map card shows time at each. The old flat is a former
    # Home, which is what gives Settings → Saved Places a history to show.
    old_flat, home, office = new_id(), new_id(), new_id()
    for place_id, name, notes, lat, lon in (
        (old_flat, 'Old flat', 'Fictional demo location', 43.6487, -79.4202),
        (home, 'Home', 'Fictional demo location', 43.6677, -79.3948),
        (office, 'Downtown office', 'Fictional demo workplace', 43.6532, -79.3832),
    ):
        db.execute(
            'INSERT INTO saved_places(id,name,notes,latitude,longitude,radius_m,created_at,updated_at)'
            ' VALUES (?,?,?,?,?,?,?,?)',
            (place_id, name, notes, lat, lon, 150, ts(400), ts(400)),
        )
    for role, place_id, started, ended in (
        ('home', old_flat, today_key(400), today_key(120)),
        ('home', home, today_key(120), None),
        ('work', office, today_key(300), None),
    ):
        db.execute(
            'INSERT INTO place_roles(id,role,place_id,started_on,ended_on,created_at,updated_at)'
            ' VALUES (?,?,?,?,?,?,?)', (new_id(), role, place_id, started, ended, ts(120), ts(120)))
    content = (
        "Lives in Toronto. Writes in the mornings.\n\n"
        "Names that dictation tends to mangle: Lyra Ashworth (a character), "
        "Ashworth Bay (the setting), Initech and Globex (companies applied to).\n\n"
        "Prefers short, direct answers."
    )
    db.execute(
        'INSERT OR REPLACE INTO user_memory (id, content, updated_at) VALUES (1, ?, ?)',
        (content, ts(2)),
    )
    for revision_content, source, days_ago in [
        ('Lives in Toronto. Writes in the mornings.', 'user', 20),
        (content, 'user', 2),
    ]:
        db.execute(
            'INSERT INTO user_memory_revisions (id, content, source, note, created_at) '
            'VALUES (?, ?, ?, ?, ?)',
            (new_id(), revision_content, source, None, ts(days_ago)),
        )


def seed_knowledge(db):
    """One offline-library archive row, and the download that produced it.

    `settings.knowledge_root` is deliberately left unset. Every other seeder
    can manufacture its own media, but a ZIM cannot be faked — the smallest
    real one Kiwix publishes is still hundreds of kilobytes of indexed binary,
    and this script ships in a public repo. So the demo's Knowledge tab shows
    its genuine unconfigured state, and this row exists to document the shape
    of a scanned archive (and to satisfy the every-table-is-seeded check).

    `health='no_fulltext'` on purpose: it is the state the whole DevDocs
    collection is in, and the one most likely to be mistaken for an error.
    """
    now = ts(0)
    db.execute(
        'INSERT INTO knowledge_archives (id, zim_uuid, path, filename, title, '
        'language, zim_date, flavour, size, article_count, kind, kind_source, '
        'match_terms, enabled, has_fulltext_index, has_title_index, health, '
        'scanned_at, created_at, updated_at) '
        'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        ('0000000000000000demo', '00000000-0000-4000-8000-000000000000',
         '/media/archive/kiwix/devdocs_en_lit_2026-07.zim',
         'devdocs_en_lit_2026-07.zim', 'Lit', 'eng', '2026-07', '', 739061, 412,
         'docs', 'derived', 'devdocs lit', 1, 0, 1, 'no_fulltext',
         now, now, now),
    )
    # The download that put it there. `status='done'` on purpose: every
    # in-flight status is rewritten by _reset_stale_knowledge_downloads on the
    # next start, so seeding one would seed a row that changes under the demo.
    db.execute(
        'INSERT INTO knowledge_downloads (id, zim_name, filename, title, '
        'catalog_uuid, meta4_url, source_url, total_bytes, downloaded_bytes, '
        'sha256, md5, piece_length, pieces_sha1, dest_path, status, '
        'created_at, updated_at, finished_at) '
        'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (new_id(), 'devdocs_en_lit', 'devdocs_en_lit_2026-07.zim', 'Lit Docs',
         '00000000-0000-4000-8000-000000000001',
         'https://download.kiwix.org/zim/devdocs/devdocs_en_lit_2026-07.zim.meta4',
         'https://mirror.download.kiwix.org/zim/devdocs/devdocs_en_lit_2026-07.zim',
         739061, 739061,
         '0000000000000000000000000000000000000000000000000000000000000000',
         '00000000000000000000000000000000', 4194304, '[]',
         '/media/archive/kiwix/devdocs_en_lit_2026-07.zim', 'done',
         ts(3), ts(3), ts(3)),
    )



def seed_docpacks(db):
    """One installed library-docs package, as a real file under DOCPACKS_ROOT.

    Unlike a ZIM, a docs package *can* be manufactured here: it is a plain
    SQLite file in neuledge/context's format, so the demo's Knowledge search
    and the chat's `local_knowledge_search` both have docs to find. Written
    through `docpacks.import_file`, the same validation an upload goes through.
    """
    import io
    import sqlite3
    import tempfile

    from backend.offline_knowledge import docpacks

    chunks = [
        ('docs/blueprints.md', 'Modular Applications with Blueprints', 'Why Blueprints?',
         'A blueprint records operations to run when it is registered on an application. '
         'Factor a large application into a set of blueprints.'),
        ('docs/blueprints.md', 'Modular Applications with Blueprints', 'Registering Blueprints',
         'Register a blueprint with `app.register_blueprint(bp, url_prefix="/pages")`.'),
        ('docs/config.md', 'Configuration Handling', 'Configuration Basics',
         'The config is a subclass of a dictionary: `app.config["TESTING"] = True`.'),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'flask.db'
        conn = sqlite3.connect(path)
        conn.executescript(
            'CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);'
            'CREATE TABLE chunks (id INTEGER PRIMARY KEY, doc_path TEXT NOT NULL,'
            ' doc_title TEXT NOT NULL, section_title TEXT NOT NULL, content TEXT NOT NULL,'
            ' tokens INTEGER NOT NULL, has_code INTEGER DEFAULT 0);'
            "CREATE VIRTUAL TABLE chunks_fts USING fts5(doc_title, section_title, content,"
            " content='chunks', content_rowid='id', tokenize='porter unicode61');"
        )
        conn.executemany('INSERT INTO meta VALUES (?, ?)', [
            ('name', 'flask'), ('version', '3.1.3'),
            ('description', 'Lightweight WSGI web application framework for Python'),
            ('source_url', 'https://github.com/pallets/flask'),
        ])
        conn.executemany(
            'INSERT INTO chunks (doc_path, doc_title, section_title, content, tokens, has_code)'
            ' VALUES (?, ?, ?, ?, ?, 1)', [(*c, len(c[3]) // 4) for c in chunks])
        conn.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')")
        conn.commit()
        conn.close()
        docpacks.import_file(io.BytesIO(path.read_bytes()))

def seed_code_agent(db):
    """The Code tab: one task in each state a person looks at.

    Rows only. A task's clone and out.git live under AGENT_ROOT and are one
    `git clone` away, so nothing is written there — the review screen's diff
    answers 410 for these, exactly as it does for a task whose workspace was
    cleaned up after a push. No in-flight state (planning/running/testing),
    which init_db() would rewrite to interrupted on the next start.
    """
    repo = db.execute("SELECT id FROM repos WHERE slug='demo-app'").fetchone()
    repo_id = repo[0]
    plan = ('## Plan\n1. Add `parse_duration` to `backend/util/time.py`.\n'
            '2. Cover it in `backend/tests/test_time.py`, including the empty string.\n'
            '3. Run `pytest backend/tests/test_time.py`.')

    def task(status, title, prompt, *, days, phase='plan', **extra):
        task_id = new_id()
        cols = {
            'id': task_id, 'repo_id': repo_id, 'title': title, 'prompt': prompt,
            'harness': 'pi', 'status': status, 'phase': phase, 'base_branch': 'main',
            'created_at': ts(days, 3), 'updated_at': ts(days), **extra,
        }
        db.execute(f"INSERT INTO agent_tasks ({', '.join(cols)}) "
                   f"VALUES ({', '.join('?' * len(cols))})", tuple(cols.values()))
        return task_id

    def events(task_id, *items):
        for seq, (kind, payload) in enumerate(items, 1):
            db.execute('INSERT INTO agent_task_events (id, task_id, seq, kind, payload, created_at) '
                       'VALUES (?,?,?,?,?,?)',
                       (new_id(), task_id, seq, kind, json.dumps(payload), ts(0, 2)))

    waiting = task('awaiting_plan', 'Parse "1h30m" durations',
                   'Add a helper that parses durations like "1h30m" into seconds, with tests.',
                   days=0, plan=plan, base_sha='1' * 40, session_id='demo-session',
                   started_at=ts(0, 3))
    events(waiting,
           ('user', {'text': 'Add a helper that parses durations like "1h30m" into seconds.'}),
           ('status', {'status': 'planning'}),
           ('tool_call', {'id': 't1', 'title': 'rg "def parse" backend/util', 'kind': 'search',
                          'status': 'completed'}),
           ('proxy', {'action': 'call', 'waited': 0.4, 'ran': 38.2, 'cancels': 0,
                      'usage': {'prompt_tokens': 14210, 'completion_tokens': 812}}),
           ('proxy', {'action': 'promoted', 'reason': '1 call(s) recovered from reasoning',
                      'tools': ['read']}),
           ('message', {'text': plan}),
           ('status', {'status': 'awaiting_plan'}))
    db.execute("INSERT INTO agent_approvals (id, task_id, kind, request, created_at) "
               "VALUES (?,?,'plan',?,?)", (new_id(), waiting, json.dumps({'plan': plan}), ts(0, 2)))

    asking = task('needs_input', 'Rename the settings toggle',
                  'Rename "Prevent sleep" to "Keep awake" everywhere it is shown.',
                  days=1, phase='build', plan='1. Rename the label in Settings and the iOS app.',
                  base_sha='2' * 40, head_sha='3' * 40, started_at=ts(1, 2),
                  diff_stat=json.dumps([{'path': 'src/components/Settings.tsx',
                                         'added': 1, 'removed': 1}]),
                  summary='Renamed the web label.\nQUESTION: Should the iOS label change too?')
    events(asking, ('user', {'text': 'Rename "Prevent sleep" to "Keep awake".'}),
           ('status', {'status': 'needs_input'}))
    db.execute("INSERT INTO agent_approvals (id, task_id, kind, request, created_at) "
               "VALUES (?,?,'question',?,?)",
               (new_id(), asking, json.dumps({'question': 'Should the iOS label change too?'}),
                ts(1)))

    done = task('done', 'Fix the off-by-one in the streak counter',
                'The lifestyle streak counts today twice when the day rolls over at 4am.',
                days=2, phase='build', plan='1. Use day_key_for in streak().', base_sha='4' * 40,
                head_sha='5' * 40, started_at=ts(2, 2), finished_at=ts(2),
                summary='streak() now keys days with day_key_for; added a regression test.',
                diff_stat=json.dumps([
                    {'path': 'backend/lifestyle/activity.py', 'added': 3, 'removed': 2},
                    {'path': 'backend/tests/test_lifestyle_streak.py', 'added': 24, 'removed': 0}]),
                test_exit=0, test_output='1803 passed in 412.11s')
    events(done, ('user', {'text': 'Fix the off-by-one in the streak counter.'}),
           ('test', {'exit': 0, 'tail': '1803 passed in 412.11s'}),
           ('status', {'status': 'done'}))
    db.execute("INSERT INTO agent_approvals (id, task_id, kind, request, status, response, "
               "created_at, answered_at) VALUES (?,?,'plan',?,'approved','',?,?)",
               (new_id(), done, json.dumps({'plan': '1. Use day_key_for in streak().'}),
                ts(2, 2), ts(2, 2)))

    answer = ('Notifications go out from `backend/push/notify.py`: `task_changed` is registered '
              'as a listener in `backend/codeagent/tasks.py`, and `set_status` calls it whenever a '
              'task enters one of `NOTIFY_STATES`.')
    answered = task('answered', 'Where do Code-tab notifications come from?',
                    'Where do Code-tab notifications come from?', days=0, phase='ask',
                    base_sha='8' * 40, session_id='demo-question', started_at=ts(0, 1),
                    summary=answer)
    events(answered, ('user', {'text': 'Where do Code-tab notifications come from?'}),
           ('status', {'status': 'answering'}),
           ('tool_call', {'id': 't1', 'title': 'rg "def task_changed" backend', 'kind': 'search',
                          'status': 'completed'}),
           ('message', {'text': answer}),
           ('user', {'text': 'File an issue to add a push when the agent files one.',
                     'action': 'message'}),
           ('proxy', {'action': 'lookup', 'tool': 'github_issue_create',
                      'arg': 'Push a notification when the code agent files an issue',
                      'ok': True, 'seconds': 1.2,
                      'issue': {'number': 31, 'title': 'Push a notification when the code '
                                'agent files an issue',
                                'url': 'https://github.com/example/demo-app/issues/31'}}),
           ('status', {'status': 'answered'}))
    db.execute('INSERT INTO agent_task_issues (id, task_id, number, url, title, created_at) '
               'VALUES (?,?,?,?,?,?)',
               (new_id(), answered, 31, 'https://github.com/example/demo-app/issues/31',
                'Push a notification when the code agent files an issue', ts(0, 1)))

    task('pushed', 'Add a docstring to the backup status classifier',
         'Document the four backup states.', days=5, phase='build', base_sha='6' * 40,
         head_sha='7' * 40, finished_at=ts(5), test_exit=0,
         pr_url='https://github.com/example/demo-app/pull/12')

    # A question whose follow-up failed, closed with Finish: the earlier answer
    # stays readable, and nothing more can be said to it.
    finished = task('finished', 'Which tables does the briefing read?',
                    'Which tables does the briefing read?', days=3, phase='ask',
                    started_at=ts(3, 2), finished_at=ts(3),
                    summary='`journal_entries`, `calendar_events`, `server_oddities` and '
                            '`wiki_articles` — see `backend/briefing.py`.')
    events(finished, ('user', {'text': 'Which tables does the briefing read?'}),
           ('status', {'status': 'answered'}),
           ('user', {'text': 'And in what order?', 'action': 'message'}),
           ('status', {'status': 'error', 'error': 'the model went away'}),
           ('user', {'text': 'Finish.', 'action': 'finish'}),
           ('status', {'status': 'finished'}))



def seed_infra(db):
    """Settings, MCP servers, the transcription log and the task-event feed.

    Every credential column stays empty or obviously fake: this script ships in
    a public repo, and a demo database is exactly the sort of file someone
    copies without reading.
    """
    # init_db seeds the sync epoch. Feature seed inserts fire the capture
    # triggers, so this also exercises the device feed on a realistic demo.
    assert db.execute('SELECT COUNT(*) FROM mobile_sync_state').fetchone()[0] == 1
    assert db.execute('SELECT COUNT(*) FROM mobile_sync_changes').fetchone()[0] > 0
    db.execute(
        'INSERT INTO mobile_sync_operations(id,request_hash,response,status,created_at) VALUES (?,?,?,?,?)',
        (new_id(), 'demo-operation-not-a-credential', '{"demo":true}', 200, ts(1)),
    )
    db.execute(
        'UPDATE settings SET ai_provider = ?, llama_url = ?, llama_model = ?, '
        'stt_backend = ?, tts_backend = ?, whisper_model = ?, stt_device = ?, '
        'voice_pipeline_enabled = 0, briefing_enabled = 0, '
        "stt_screenshot_key = '', "
        'email_sync_enabled = 0, research_enabled = 0, jobs_paused = 1, '
        # Never seed a paused demo: the switch lives at the top of Settings and
        # an instance that boots with inference off looks broken, not idle.
        'inference_paused = 0, '
        'weather_default_lat = ?, weather_default_lon = ?, weather_default_label = ?, '
        'backup_retention_days = 14, llm_thinking = 0, updated_at = ? WHERE id = 1',
        ('llama', 'http://localhost:8080', 'qwen36', 'faster-whisper', 'kokoro', 'base', 'cpu',
         43.6532, -79.3832, 'Toronto, ON', ts(0)),
    )
    # files_root is deliberately left empty so backend/routes/files.py falls
    # through to the FILES_ROOT env var test-env.sh exports — otherwise the
    # demo database would pin one machine's absolute path.

    # The durable queue for background model work. A `done` row and an `error`
    # row, never a `running` one — that is an in-flight state init_db()'s orphan
    # reset rewrites on the next start (see the seeding rules in CLAUDE.md). A
    # `pending` row is safe and worth having: it is what the Settings panel's
    # "waiting" count is drawn from.
    db.execute(
        'INSERT INTO llm_jobs (id, kind, target_id, payload, status, attempts, '
        'created_at, started_at, finished_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (new_id(), 'journal.polish', new_id(), '{"raw_content": "a dictated note"}',
         'done', 1, ts(2), ts(2), ts(2)),
    )
    db.execute(
        'INSERT INTO llm_jobs (id, kind, target_id, payload, status, attempts, '
        'error, created_at, started_at, finished_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        (new_id(), 'food.structure', new_id(), '{"text": "two eggs and toast"}',
         'error', 1, 'model returned an empty response', ts(1), ts(1), ts(1)),
    )
    db.execute(
        'INSERT INTO llm_jobs (id, kind, target_id, payload, status, created_at) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (new_id(), 'calendar.classify', new_id(), '{}', 'pending', ts(0)),
    )

    # Server oddities: one recurring problem with a note, one new traceback
    # still waiting for its note, and one that has gone quiet — the three
    # shapes the briefing's section renders differently. The scan row is
    # recent, so a briefing run from the demo reports them rather than saying
    # the check didn't run.
    fp_audio, fp_tb, fp_old = '0a1b2c3d4e5f6a7b', '1b2c3d4e5f6a7b8c', '2c3d4e5f6a7b8c9d'
    for fp, kind, template, sample, frame, status, count, note, first, last in [
        (fp_audio, 'error',
         'cpu call describe_audio failed after Ns: InternalServerError: proxy error: '
         'Could not establish connection',
         'cpu call describe_audio failed after 0.4s: InternalServerError: proxy error: '
         'Could not establish connection',
         None, 'recurring', 15,
         'The CPU omni model looks unreachable behind the router, so audio '
         'descriptions are being skipped; worth checking the llama service.',
         ts(3), ts(0, 2)),
        (fp_tb, 'traceback',
         'sqlite3.InterfaceError in backend/fanfic/pacing.py:state: bad parameter or other API misuse',
         '[demo] ERROR in app: Exception on /api/fanfic/browser/poll [POST]\n'
         'Traceback (most recent call last):\n'
         'sqlite3.InterfaceError: bad parameter or other API misuse',
         '{"file": "backend/fanfic/pacing.py", "line": 23, "function": "state"}',
         'new', 1, None, ts(0, 5), ts(0, 5)),
        (fp_old, 'warning',
         'UserWarning: resource_tracker: There appear to be N leaked semaphore objects',
         'UserWarning: resource_tracker: There appear to be 1 leaked semaphore objects',
         None, 'quiet', 0, None, ts(20), ts(12)),
    ]:
        db.execute(
            'INSERT INTO server_oddities (fingerprint, unit, kind, template, sample, frame, '
            'status, total_count, last_scan_count, note, note_written_at, first_seen, last_seen) '
            'VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)',
            (fp, 'lunaschal', kind, template, sample, frame, status, max(count, 3), count,
             note, ts(1) if note else None, first, last),
        )
    for fp, days_ago, count in [(fp_audio, 2, 6), (fp_audio, 0, 15), (fp_tb, 0, 1), (fp_old, 12, 1)]:
        db.execute(
            'INSERT INTO server_oddity_days (fingerprint, day_key, count) VALUES (?,?,?)',
            (fp, today_key(days_ago), count),
        )
    db.execute(
        'INSERT INTO server_oddity_scans (id, since_ts, until_ts, journal_available, '
        'event_count, created_at) VALUES (?,?,?,?,?,?)',
        (new_id(), ts(1), ts(0), 1, 16, ts(0)),
    )

    db.execute(
        'INSERT INTO mcp_servers (id, name, transport, command, args, env, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (new_id(), 'filesystem', 'stdio', 'npx',
         '["-y", "@modelcontextprotocol/server-filesystem", "/tmp"]', '{}', ts(20), ts(20)),
    )
    db.execute(
        'INSERT INTO mcp_servers (id, name, transport, url, created_at, updated_at) '
        'VALUES (?, ?, ?, ?, ?, ?)',
        (new_id(), 'search', 'http', 'http://localhost:8931/mcp', ts(20), ts(20)),
    )

    for text, source, app, days_ago in [
        ('Note to self, the drawer needs a shim not oil.', 'journal', 'lunaschal', 1),
        ('what is a good weekend trip within a few hours of toronto', 'voice', 'lunaschal', 2),
        ('squats three by five at one eighty five, bench three by eight at one thirty five',
         'paste', 'firefox', 0),
    ]:
        db.execute(
            'INSERT INTO transcriptions (id, text, source, app, detail, created_at) VALUES (?, ?, ?, ?, ?, ?)',
            (new_id(), text, source, app, None, ts(days_ago)),
        )

    for kind, title, task_list, days_ago in [
        ('completed', 'Return library books', 'todo', 1),
        ('created', 'Book flight', 'todo', 5),
        ('completed', 'Read 20 minutes', 'daily', 0),
    ]:
        db.execute(
            'INSERT INTO task_events (id, kind, title, ref_id, task_list, detail, created_at) '
            'VALUES (?, ?, ?, ?, ?, ?, ?)',
            (new_id(), kind, title, None, task_list, None, ts(days_ago)),
        )


def seed_goals(db):
    """One overarching goal, goals for this week/month/quarter/year (one with a
    daily rule and reward), a graded goal from last week, and the journal entry
    each one left behind — the entry is a goal's only history."""
    from backend.goals.periods import label, period_bounds

    now = ts(0)
    today = today_key()

    def entry(goal_id, text, created_at):
        db.execute('INSERT INTO journal_entries (id,content,raw_content,goal_id,created_at,updated_at) '
                   'VALUES (?,?,?,?,?,?)', (new_id(), text, text, goal_id, created_at, created_at))

    overarching = ('Get strong and steady again: sleep before midnight, lift three times a week, '
                   'and finish the projects I keep restarting.')
    goal_id = new_id()
    db.execute("INSERT INTO goals (id,horizon,title,details,start_date,created_at,updated_at) "
               "VALUES (?,'overarching',?,?,?,?,?)",
               (goal_id, overarching.split(':')[0], overarching, today_key(30), ts(30), ts(30)))
    entry(goal_id, f'New overarching goal:\n\n{overarching}', ts(30))

    week_start, week_end = period_bounds('week', today)
    goal_id = new_id()
    db.execute('INSERT INTO goals (id,horizon,title,criteria,reward,start_date,target_days,'
               'period_start,period_end,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
               (goal_id, 'week', 'A week of reading', 'Read for at least 20 minutes today.',
                'A trip to the theater', today, 7, week_start, max(week_end, today_key(-6)), now, now))
    db.execute('INSERT INTO goal_days (id,goal_id,date,fingerprint,verdict,evidence,checked_at) '
               'VALUES (?,?,?,?,?,?,?)',
               (new_id(), goal_id, today, 'demo', 'not_met', '[]', now))
    entry(goal_id, f"New goal for the {label('week', week_start).lower()}: A week of reading\n\n"
                   'Daily rule: Read for at least 20 minutes today. (7 days in a row) — reward: '
                   'A trip to the theater.', now)

    for horizon, title, details in (
        ('month', 'Cook at home four nights a week', None),
        ('quarter', 'Ship the agent coach', 'Goals, the daily review, then reminders that learn.'),
        ('year', 'Run a 10k', 'Under an hour, by the autumn race.'),
    ):
        start, end = period_bounds(horizon, today)
        goal_id = new_id()
        db.execute('INSERT INTO goals (id,horizon,title,details,start_date,period_start,period_end,'
                   'created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)',
                   (goal_id, horizon, title, details, start, start, end, ts(3), ts(3)))
        entry(goal_id, f"New goal for {label(horizon, start)}: {title}" + (f'\n\n{details}' if details else ''), ts(3))

    last_start, last_end = period_bounds('week', today_key(7))
    goal_id = new_id()
    db.execute("INSERT INTO goals (id,horizon,title,start_date,period_start,period_end,status,rating,"
               "review,ended_at,created_at,updated_at) VALUES (?,'week',?,?,?,?,'ended',4,?,?,?,?)",
               (goal_id, 'Clear the inbox', last_start, last_start, last_end,
                'Down to six emails by Friday; the last few needed replies that took real thought.',
                ts(6), ts(10), ts(6)))
    entry(goal_id, f"New goal for the {label('week', last_start).lower()}: Clear the inbox", ts(10))


def seed_merged_prs(db):
    """One merged PR and the journal entry it was filed as, already summarised
    — written by the module's own renderer so the demo reads like the real thing."""
    import json
    from backend.github_prs.sync import TAGS, entry_text, entry_title

    pr = {'number': 239, 'title': 'Merged PRs become journal entries',
          'url': 'https://github.com/example/lunaschal/pull/239', 'merged_at': ts(1)}
    days = [{'day': today_key(4), 'count': 3}, {'day': today_key(2), 'count': 7},
            {'day': today_key(1), 'count': 1}]
    summary = ('Merged pull requests on the app\'s repository are now filed into the Journal on '
               'the day they merged, with a count of commits per day.')
    entry_id = new_id()
    db.execute('INSERT INTO journal_entries (id, content, title, tags, created_at, updated_at) '
               'VALUES (?, ?, ?, ?, ?, ?)',
               (entry_id, entry_text(pr, days, summary), entry_title(pr), json.dumps(TAGS),
                pr['merged_at'], pr['merged_at']))
    db.execute('INSERT INTO merged_prs (repo, number, title, url, body, merged_at, commit_days, '
               'entry_id, summarized_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
               ('example/lunaschal', pr['number'], pr['title'], pr['url'],
                '## Task\nFile merged PRs into the journal.', pr['merged_at'], json.dumps(days),
                entry_id, pr['merged_at'], pr['merged_at']))


def seed_authorship(db):
    """Text in the states the clients colour: typed, speech-to-text, AI, and AI
    text the user then edited — written through backend/authorship.py exactly
    as dictation, the polish pass and an edit would, so the demo shows real spans."""
    from backend import authorship

    walk = db.execute("SELECT id FROM journal_entries WHERE title='Long walk'").fetchone()['id']
    raw = ('took the long way home along the river cold enough to see my breath '
           'which always makes a walk feel like an event')
    polished = ('Took the long way home along the river. Cold enough to see my breath, '
                'which always makes a walk feel like an event rather than a chore.')
    edited = polished.replace('along the river', 'along the Don river')
    db.execute('UPDATE journal_entries SET raw_content=?, content=? WHERE id=?', (raw, polished, walk))
    # Dictated, so the raw text is speech-to-text: teal, and what a better
    # speech model would redo.
    authorship.mark(db, 'journal_entries', walk, 'raw_content', raw, authorship.SPEECH)
    authorship.mark_ai(db, 'journal_entries', walk, 'content', polished)
    authorship.mark_ai(db, 'journal_entries', walk, 'title', 'Long walk')
    authorship.record_edit(db, 'journal_entries', walk, 'content', edited)
    db.execute('UPDATE journal_entries SET content=? WHERE id=?', (edited, walk))

    # The pad thai: structured by the model, then one word corrected by hand.
    meal = db.execute("SELECT id, notes FROM food_entries WHERE notes='Ordered the pad thai again.'").fetchone()
    if meal:
        authorship.mark_ai(db, 'food_entries', meal['id'], 'notes', meal['notes'])
        fixed = 'Ordered the pad thai again, extra lime.'
        authorship.record_edit(db, 'food_entries', meal['id'], 'notes', fixed)
        db.execute('UPDATE food_entries SET notes=?, generated_notes=NULL WHERE id=?', (fixed, meal['id']))

    idea = db.execute("SELECT id, content FROM ideas WHERE content != '' AND raw_content != content"
                      ' ORDER BY created_at LIMIT 1').fetchone()
    if idea:
        authorship.mark_ai(db, 'ideas', idea['id'], 'content', idea['content'])


def seed_away(db):
    """The away profile (backend/away/): configured but switched OFF. Enabled, a
    demo machine would close its owner's Discord, Steam and app window as soon as
    the seeded trail read as away. The state row stays at 'home' — an 'away' row
    would claim windows were closed that never were."""
    db.execute("UPDATE settings SET away_profile_enabled=0, away_profile_mode='auto', away_after_minutes=20,"
               " away_model='qwen4-away', away_close_apps=1 WHERE id=1")
    db.execute("INSERT OR REPLACE INTO away_profile_state (id, applied, pending_since, applied_at, home_model,"
               " snapshot, last_error, updated_at, retry_after) VALUES (1,'home',NULL,?,NULL,NULL,NULL,?,NULL)", (ts(1), ts(0)))
    db.commit()


def seed_coach(db):
    """Yesterday's final review and today's draft, a habit cue, and three
    excuses naming the same obstacle — so the review shows an excused item
    and the recurring-obstacle path has something to find."""
    from backend.coach import review

    stretch = db.execute("SELECT id FROM daily_tasks WHERE title='Stretch'").fetchone()['id']
    db.execute("UPDATE daily_tasks SET cue='after brushing my teeth' WHERE id=?", (stretch,))
    # Stretch has to be ticked before games unlock (backend/gaming/lock.py).
    db.execute('UPDATE daily_tasks SET gaming_required=1 WHERE id=?', (stretch,))
    for days_ago, reason in ((5, 'Late meeting ran over'), (4, 'Ran late, skipped it'),
                             (0, 'Late meetings again')):
        db.execute('INSERT INTO day_excuses (id,day,target_kind,target_id,target_title,reason,kind,obstacle,'
                   'created_at) VALUES (?,?,?,?,?,?,?,?,?)',
                   (new_id(), today_key(days_ago), 'habit', stretch, 'Stretch', reason,
                    'internal' if days_ago == 4 else 'external', 'late meetings', ts(days_ago)))
    db.execute('INSERT INTO day_excuses (id,day,target_kind,target_id,target_title,reason,kind,created_at) '
               'VALUES (?,?,?,?,?,?,?,?)',
               (new_id(), today_key(1), 'weight', None, 'Weigh-in', 'Travelling, no scale', 'external', ts(1)))
    db.commit()
    review.draft(today_key(1))
    db.execute("UPDATE day_reviews SET status='final', finalized_at=?, summary=? WHERE day=?",
               (ts(0), 'A good day: reading and water both done, and the weigh-in was fairly skipped '
                'while travelling. Try stretching right after brushing your teeth tonight.', today_key(1)))
    review.draft(today_key())
    # The gaming lock, switched on with weekday workdays, and yesterday lifted
    # through the end-of-work review: a to-do finished to unlock, a stop time,
    # and one hour bought on top of the free two, nearly all of it played.
    db.execute("UPDATE settings SET gaming_lock_enabled=1, gaming_lock_days='[0,1,2,3,4]' WHERE id=1")
    db.execute("INSERT INTO gaming_unlocks (id,day,method,reason,rating_at_unlock,work_end,unlocked_at,"
               "stop_at,played_seconds,last_played_at,earned_by) "
               "VALUES (?,?,'review',NULL,4,'17:00',?,'23:00',?,?,?)",
               (new_id(), today_key(1), ts(1), 170 * 60, ts(1),
                json.dumps({'kind': 'todo', 'id': new_id(), 'title': 'Take out the recycling'})))
    db.execute("INSERT INTO gaming_extensions (id,day,source_kind,source_id,title,created_at) "
               "VALUES (?,?,'todo',?,'Reply to the landlord',?)", (new_id(), today_key(1), new_id(), ts(1)))
    # The exercise each of yesterday's two steps cost (backend/gaming/exercise.py),
    # both done, so today's plan rotates away from the second and ticks up.
    for step, items in enumerate((
            [('goblet squat', 12), ('push up', 6), ('sit up', 9)],
            [('reverse lunge', 10), ('glute bridge', 9), ('calf raise', 12)])):
        db.execute("INSERT INTO gaming_exercise_plans (id,day,step,items,created_at,completed_at) "
                   "VALUES (?,?,?,?,?,?)",
                   (new_id(), today_key(1), step,
                    json.dumps([{'name': n, 'target': t, 'done': t + (2 if n == 'push up' else 0)}
                                for n, t in items]), ts(1), ts(1)))
    # Yesterday's push ups were logged from the card's reps field (8, two over the
    # target): a real workout set, listed in gaming_exercise_sets so unticking
    # the card would take back exactly that set.
    card_session, card_exercise, card_set = new_id(), new_id(), new_id()
    db.execute("INSERT INTO workout_sessions (id,date,location_type,raw_text,parse_status,created_at,updated_at,"
               "capture_kind,started_at,ended_at) VALUES (?,?,'unassigned','push up 8','done',?,?,'strength',?,?)",
               (card_session, today_key(1), ts(1), ts(1), ts(1), ts(1)))
    db.execute('INSERT INTO workout_exercises (id,session_id,name_raw,name_canonical,position,logged_at)'
               " VALUES (?,?,'push up','push up',0,?)", (card_exercise, card_session, ts(1)))
    db.execute("INSERT INTO workout_sets (id,exercise_id,weight,reps,set_order) VALUES (?,?,NULL,8,0)",
               (card_set, card_exercise))
    db.execute("INSERT INTO gaming_exercise_sets (set_id,day,step,name,reps,created_at) VALUES (?,?,0,'push up',8,?)",
               (card_set, today_key(1), ts(1)))
    # A skip point spent on an hour two days ago (backend/gaming/skips.py), and the
    # agent's one change to the allowance, with the reason Settings shows.
    from backend.gaming.skips import week_of
    db.execute('INSERT INTO gaming_skips (id,day,week,step,created_at) VALUES (?,?,?,1,?)',
               (new_id(), today_key(2), week_of(today_key(2)), ts(2)))
    db.execute('INSERT INTO gaming_skip_allowances (id,week,allowance,reason,set_at) VALUES (?,?,2,?,?)',
               (new_id(), week_of(today_key(3)), 'Three skips used two weeks running; trying two.', ts(3)))
    # Sized-up to-dos and habits (backend/ai/todo_assessment.py), so the gaming
    # card has minutes to show and the Todos list has its estimates: one judged
    # unimportant, never offered, and one sized by hand.
    for title, minutes, important, source in [
        ('Renew passport', 30, 1, 'ai'), ('Book flight', 15, 1, 'ai'),
        ('Call the dentist', 10, 1, 'user'), ('Pick up the dry cleaning', 15, 0, 'ai'),
    ]:
        db.execute('UPDATE todos SET est_minutes=?, important=?, assessment_source=?, assessed_at=?,'
                   " time_bound=0, assessed_text=title || COALESCE(char(10) || notes, '') WHERE title=?",
                   (minutes, important, source, ts(1), title))
    db.execute("UPDATE daily_tasks SET est_minutes=10, time_bound=0, assessed_at=?,"
               " assessed_text=title || COALESCE(char(10) || cue, '')", (ts(1),))
    db.execute("UPDATE daily_tasks SET time_bound=1 WHERE title='Read 20 minutes'")
    db.execute("UPDATE daily_tasks SET no_gaming=1 WHERE title='Drink water'")
    db.execute("UPDATE chat_todos SET est_minutes=15, time_bound=0, assessed_at=?, assessed_text=title"
               " || COALESCE(char(10) || notes, '')", (ts(1),))
    db.commit()
    # Three weeks of reminder decisions — sent in each framing, held back as
    # the control, skipped once logged — so Settings → Coach has stats to show.
    import random
    from datetime import date, timedelta
    from backend.coach.policy import slot_time
    rng = random.Random(42)
    arms = ['plain', 'goal', 'identity', 'streak', 'tiny']
    for days_ago in range(1, 22):
        day = today_key(days_ago)
        status = 'held' if days_ago % 4 == 0 else 'skipped_logged' if days_ago % 7 == 3 else 'sent'
        arm = None if status != 'sent' else arms[days_ago % len(arms)]
        reward = None if status.startswith('skipped') else float(rng.random() < (0.75 if arm == 'identity' else 0.45))
        planned = slot_time(day, '09:00')
        db.execute('INSERT INTO coach_decisions (id,behavior,day,slot,planned_for,status,arm,mode,context,title,body,'
                   'decided_at,reward,resolved_at,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                   (new_id(), 'weight', day, '09:00', planned, status,
                    arm if status == 'sent' else ('none' if status == 'held' else None),
                    'policy' if status == 'sent' else ('control' if status == 'held' else None),
                    '{"hour": 9, "weekend": false, "place": "home"}',
                    'Weigh-in' if status == 'sent' else None,
                    'Log your weight?' if status == 'sent' else None,
                    planned, reward, planned + 7200 if reward is not None else None, planned - 3600))
    planned = slot_time(today_key(), '19:30')
    db.execute("INSERT INTO coach_decisions (id,behavior,day,slot,planned_for,created_at) "
               "VALUES (?,'calories',?,'19:30',?,?)", (new_id(), today_key(), planned, ts(0)))
    # A registered phone, disabled and with an obviously fake token: the demo
    # must never push anywhere, and this script ships in a public repo.
    db.execute('INSERT INTO push_devices (id,token,environment,app_version,enabled,coach,last_error,last_seen_at,'
               "created_at,updated_at) VALUES (?,?,'sandbox','demo',0,1,'Demo device — never contacted',?,?,?)",
               (new_id(), '00' * 32, ts(0), ts(0), ts(0)))


def main() -> None:
    print('Wiping scratch DB and media directories...')
    wipe_scratch()

    print(f'Initializing schema at {os.environ["DATABASE_URL"]}...')
    connection.init_db()
    db = connection.get_db()

    # Order is a dependency order, not a preference: fanfic references journal
    # entries, jobs reference emails, and ideas hang a sketch off a paper page.
    print('Seeding data...')
    journal_ids = seed_journal(db)
    seed_calendar(db, journal_ids)
    seed_learning(db)
    recipe_id = seed_cookbook(db)
    seed_food(db, recipe_id)
    seed_fanfic(db, journal_ids)
    seed_newspapers(db)
    seed_torrents(db)
    seed_youtube_history(db, journal_ids)
    email_ids = seed_email(db)
    seed_jobs(db, email_ids)
    seed_chat(db, email_ids)
    seed_writing(db)
    page_id = seed_paper(db)
    seed_ideas(db, page_id)
    # After seed_ideas: a task belongs to the demo repo that registers.
    seed_code_agent(db)
    seed_meetings(db)
    seed_lifestyle(db)
    seed_pomodoro(db)
    seed_activity_states(db)
    seed_apple_health(db)
    seed_location(db)
    seed_piano(db)
    seed_practice(db)
    seed_notes(db)
    seed_goals(db)
    seed_merged_prs(db)
    seed_authorship(db)
    seed_coach(db)
    seed_away(db)
    seed_notebook(db, journal_ids)
    # After seed_notebook: a study source is bound to a note under the same
    # NOTEBOOK_ROOT, so it writes into the tree that one has just created.
    seed_study(db)
    seed_files()
    seed_memory(db)
    seed_work_attendance(db)
    seed_knowledge(db)
    seed_docpacks(db)
    seed_infra(db)

    db.commit()

    empty = _unseeded_tables(db)
    if empty:
        print(
            f'WARNING: {len(empty)} table(s) have no seeded row — '
            'backend/tests/test_seed_test_db.py will fail:\n  ' + '\n  '.join(empty)
        )

    db.close()
    connection._conn = None
    print('Done.')


def _unseeded_tables(db) -> list[str]:
    """Every table that came out of this run empty.

    The demo's whole promise is that no view renders blank, and a table added
    to schema.sql later would break that silently — so the check is derived
    from sqlite_master rather than from a list kept by hand here. The six
    external-content FTS5 tables and their shadows are excluded: they are
    trigger-maintained, and writing to them directly is a corruption bug.
    """
    rows = db.execute(
        "SELECT name FROM sqlite_master WHERE type='table' "
        "AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '%\\_fts%' ESCAPE '\\' "
        'ORDER BY name'
    ).fetchall()
    return [
        r['name'] for r in rows
        if db.execute(f'SELECT COUNT(*) c FROM "{r["name"]}"').fetchone()['c'] == 0
    ]


if __name__ == '__main__':
    main()
