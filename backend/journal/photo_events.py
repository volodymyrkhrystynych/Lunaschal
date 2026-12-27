"""Calendar events made from the photos on a journal entry.

The screenshot shortcut's idea applied to pictures: the photos on an entry,
grouped by the 4am day they were taken on, become one event per day with two or
more of them, spanning first to last. The entry's own words (typed or spoken)
then name it, and may widen it: photos show when the camera came out, not when
the afternoon began.

`sync_entry` is one idempotent job (`journal.photo_events`) in two halves. The
times come first and need no model, so they are right even while inference is
paused. The words are read second, once per version of them.

`words_hash` is a hash of what the naming read: the words and the photos'
captions, so a caption landing on a day already named names it again.

`journal_photo_events` is the ledger. It keeps what was last written to each
event, so a field changed by hand is never written over, and a deleted event
(`calendar_event_id` NULL, `written` set) is never recreated.
"""
import hashlib
import json
import re
import threading
import time
from datetime import date, datetime, timedelta

from ulid import ULID

from backend import authorship
from backend.ai import jobs
from backend.ai.llm import chat_json
from backend.ai.provider import is_ai_configured
from backend.day_boundary import DAY_ROLLOVER_HOUR, day_key_for
from backend.db.connection import build_update, get_db
from backend.tags import tags_json

DEFAULT_TITLE = 'Photos'
MIN_PHOTOS = 2
# An end at or before the start reads as "ran past midnight", so two photos in
# the same minute must not produce a day-long block.
MIN_MINUTES = 5
MAX_WORDS_CHARS = 4000
MAX_CAPTIONS = 8
MAX_CAPTION_CHARS = 200

CATEGORIES = ('leisure', 'work', 'exercise', 'family', 'outside', 'indoors')

_SYSTEM = (
    "You fill in a personal calendar event for an activity the user took "
    "photos of, using what the user wrote or said about it.\n"
    "Return ONLY valid JSON with these fields:\n"
    '- "title": 2-6 words naming the activity, in the language of the user\'s '
    "words, with no quotes, date or time.\n"
    '- "description": 1-3 plain sentences about what happened, in the same '
    "language, using only what the user said or the photos clearly show.\n"
    '- "tags": up to 5 short lowercase free-text tags.\n'
    f'- "categories": 1-3 values from: {", ".join(CATEGORIES)}.\n'
    '- "startTime" and "endTime": 24-hour HH:MM, ONLY if the user\'s words say '
    "when THIS activity, on THIS date, began or ended (including by duration, "
    'such as "we were there three hours"). Otherwise an empty string. Never '
    "copy the photo times and never guess."
)
_SCHEMA = {
    'type': 'object',
    'properties': {
        'title': {'type': 'string'},
        'description': {'type': 'string'},
        'tags': {'type': 'array', 'items': {'type': 'string'}, 'maxItems': 5},
        'categories': {'type': 'array', 'items': {'type': 'string', 'enum': list(CATEGORIES)},
                       'maxItems': 3},
        'startTime': {'type': 'string'},
        'endTime': {'type': 'string'},
    },
    'required': ['title', 'description', 'tags', 'categories', 'startTime', 'endTime'],
}

# The times are written on request threads and by the job worker.
_lock = threading.RLock()

_TIME_FIELDS = ('date', 'time', 'end_time')
_CATEGORY_FIELDS = ('category_tags', 'classified_at')

# A lone photo becomes an event only when the words state a span, and asking
# the model whether they do costs a GPU call on nearly every photo entry with
# a caption. Words that match none of this cannot state a time, so the call is
# skipped. Deliberately wide: any digit, units, parts of the day, spelled
# numbers, in English, Ukrainian and Russian (stems, so every case ending
# matches). "3pm" has its digit; "am" alone is left out, being a word. A false
# match only costs the call the gate exists to save; a miss, in a language
# not listed, loses a lone photo's event, never a named one.
_TIMEISH = re.compile(
    r"\d"
    r"|\b(?:hours?|hrs?|minutes?|mins?|o'?clock|noon|midday|midnight|morning|"
    r"afternoon|evening|night|tonight|overnight|dawn|dusk|sunrise|sunset|"
    r"breakfast|brunch|lunch|dinner|supper|half|quarter|until|till|til|since|"
    r"all\s+day|whole\s+day|one|two|three|four|five|six|seven|"
    r"eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|sixty|couple)\b"
    r"|годин|хвилин|минут|час|ранк|ранок|утр|вечор|вечер|ніч|ноч|"
    r"обід|обед|полудн|опівн|полноч|світан|рассвет|захід|закат|"
    r"один|одна|одну|дв[аіе]|три|чотир|четыр|п'ят|п’ят|пят|шіст|шест|сім|сем|"
    r"вісім|восем|дев'ят|дев’ят|девят|десят|дванадц|двенадц|одинадц|одиннадц",
    re.IGNORECASE,
)


def may_state_time(words: str) -> bool:
    """False only when `words` cannot be saying when something began or ended."""
    return bool(_TIMEISH.search(words or ''))


def enqueue(entry_id: str) -> None:
    """Put the photos' times on the calendar now, and queue the naming. Does
    nothing for an entry with no dated photos and no event made from them.

    The times are written here, not left to the job, so they keep up with new
    photos while inference is paused and the job is waiting."""
    db = get_db()
    if not db.execute(
        "SELECT 1 FROM journal_attachments WHERE entry_id=? AND kind='image'"
        ' AND captured_at IS NOT NULL AND is_screenshot=0'
        ' UNION ALL SELECT 1 FROM journal_photo_events WHERE entry_id=?',
        (entry_id, entry_id),
    ).fetchone():
        return
    _update_times(db, entry_id)
    jobs.enqueue('journal.photo_events', entry_id)


def _update_times(db, entry_id: str):
    """The model-free half. Returns (entry, photos by day), or None when this
    entry gets no events of its own."""
    with _lock:
        entry = db.execute('SELECT * FROM journal_entries WHERE id=?', (entry_id,)).fetchone()
        if entry is None or _still_being_filed(db, entry):
            return None
        # A screenshot run has its own event.
        if db.execute('SELECT 1 FROM journal_screenshot_sessions WHERE entry_id=?',
                      (entry_id,)).fetchone():
            return None
        days = _photo_days(db, entry_id)
        _sync_times(db, entry_id, days)
        db.commit()
        return entry, days


def _still_being_filed(db, entry) -> bool:
    """A Capture-tab save may yet move to Food or Spending, and an event must
    not exist for an entry that leaves. The autofile job queues us again."""
    if not entry['auto_file']:
        return False
    return db.execute(
        'SELECT 1 FROM llm_jobs WHERE target_id=? AND ('
        " (kind='journal.autofile' AND status IN ('running', 'done', 'error'))"
        " OR kind='journal.metadata')",
        (entry['id'],),
    ).fetchone() is None


def _offset(ts: int, day: str) -> int:
    """Minutes past `day`'s 4am, by the wall clock."""
    when = datetime.fromtimestamp(ts)
    start = datetime.fromisoformat(day).replace(hour=DAY_ROLLOVER_HOUR)
    return int((when - start).total_seconds() // 60)


def _wall(day: str, offset: int) -> tuple[str, str]:
    """(calendar date, HH:MM) for a minute of `day`'s timeline."""
    total = offset + DAY_ROLLOVER_HOUR * 60
    when = date.fromisoformat(day) + timedelta(days=total // 1440)
    return when.isoformat(), f'{total % 1440 // 60:02d}:{total % 60:02d}'


def _parse_offset(value) -> int | None:
    match = re.fullmatch(r'([01]?\d|2[0-3]):([0-5]\d)', str(value or '').strip())
    if not match:
        return None
    return (int(match[1]) * 60 + int(match[2]) - DAY_ROLLOVER_HOUR * 60) % 1440


def span(photo_start: int, photo_end: int,
         said_start: int | None, said_end: int | None) -> tuple[int, int]:
    """The photos' span, widened by the times the words state. Never narrowed."""
    if said_end == 0:
        said_end = 1440
    if said_start is not None and said_end is not None and said_end <= said_start:
        said_start = said_end = None
    start, end = photo_start, photo_end
    if said_start is not None and said_start < photo_end + MIN_MINUTES:
        start = min(start, said_start)
    if said_end is not None and said_end > photo_start:
        end = max(end, said_end)
    return start, end


def _times(day: str, start: int, end: int) -> dict:
    if end - start < MIN_MINUTES:
        end = start + MIN_MINUTES
    event_date, start_time = _wall(day, start)
    return {'date': event_date, 'time': start_time, 'end_time': _wall(day, end)[1]}


def _photo_days(db, entry_id: str) -> dict[str, list]:
    rows = db.execute(
        'SELECT captured_at, transcript, transcript_status FROM journal_attachments'
        " WHERE entry_id=? AND kind='image' AND is_screenshot=0"
        ' AND captured_at IS NOT NULL ORDER BY captured_at, id',
        (entry_id,),
    ).fetchall()
    days: dict[str, list] = {}
    for row in rows:
        days.setdefault(day_key_for(row['captured_at']), []).append(row)
    return days


def _words(db, entry) -> str:
    """What the user typed or said: the body, plus any clip not merged into it."""
    body = (entry['raw_content'] or entry['content'] or '').strip()
    parts = [body]
    for row in db.execute(
        'SELECT transcript FROM journal_attachments WHERE entry_id=?'
        " AND kind IN ('audio', 'video') AND transcript_status='done'"
        ' ORDER BY position, created_at, id',
        (entry['id'],),
    ).fetchall():
        said = (row['transcript'] or '').strip()
        if said and said not in body:
            parts.append(said)
    return '\n\n'.join(p for p in parts if p)[:MAX_WORDS_CHARS]


def _untouched(event, written: dict, fields) -> bool:
    return all(event[f] == written.get(f) for f in fields)


def _apply(db, event, written: dict, values: dict) -> None:
    """Write `values` wherever the event still holds what we last wrote."""
    updates: dict = {}
    groups = [_TIME_FIELDS, _CATEGORY_FIELDS, ('title',), ('description',), ('tags',)]
    for group in groups:
        if group[0] in values and _untouched(event, written, group):
            updates.update({f: values[f] for f in group})
    updates = {f: v for f, v in updates.items() if v != event[f]}
    if not updates:
        return
    build_update(db, 'calendar_events', updates, 'id=?', (event['id'],))
    for field in ('title', 'description'):
        if updates.get(field):
            authorship.mark_ai(db, 'calendar_events', event['id'], field, updates[field])
    written.update(updates)


def _event(db, event_id):
    if not event_id:
        return None
    return db.execute('SELECT * FROM calendar_events WHERE id=?', (event_id,)).fetchone()


def _ledger(db, entry_id: str) -> dict:
    return {r['day']: dict(r) for r in db.execute(
        'SELECT * FROM journal_photo_events WHERE entry_id=?', (entry_id,)).fetchall()}


def _save_row(db, row: dict) -> None:
    db.execute(
        'INSERT OR REPLACE INTO journal_photo_events(entry_id, day, calendar_event_id,'
        ' written, words_hash, said_start, said_end, updated_at) VALUES (?,?,?,?,?,?,?,?)',
        (row['entry_id'], row['day'], row.get('calendar_event_id'), row.get('written'),
         row.get('words_hash'), row.get('said_start'), row.get('said_end'), int(time.time())),
    )


def _create(db, row: dict, times: dict) -> None:
    event_id = str(ULID())
    db.execute(
        'INSERT INTO calendar_events(id, title, date, time, end_time, journal_id,'
        ' created_at) VALUES (?,?,?,?,?,?,?)',
        (event_id, DEFAULT_TITLE, times['date'], times['time'], times['end_time'],
         row['entry_id'], int(time.time())),
    )
    authorship.mark_ai(db, 'calendar_events', event_id, 'title', DEFAULT_TITLE)
    row['calendar_event_id'] = event_id
    row['written'] = json.dumps({'title': DEFAULT_TITLE, **times})


def _deleted_by_hand(db, row: dict) -> bool:
    return bool(row.get('written')) and _event(db, row.get('calendar_event_id')) is None


def _sync_times(db, entry_id: str, days: dict) -> None:
    ledger = _ledger(db, entry_id)
    for day, row in ledger.items():
        photos = days.get(day, [])
        said = row['said_start'] is not None or row['said_end'] is not None
        # A row with nothing written only remembers that the words were read.
        if row['written'] is None or len(photos) >= MIN_PHOTOS or (photos and said):
            continue
        event = _event(db, row['calendar_event_id'])
        if _deleted_by_hand(db, row):
            continue
        if event is not None and _untouched(
                event, json.loads(row['written']),
                (*_TIME_FIELDS, *_CATEGORY_FIELDS, 'title', 'description', 'tags')):
            db.execute('DELETE FROM calendar_events WHERE id=?', (event['id'],))
        db.execute('DELETE FROM journal_photo_events WHERE entry_id=? AND day=?',
                   (entry_id, day))

    ledger = _ledger(db, entry_id)
    for day, photos in days.items():
        row = ledger.get(day) or {'entry_id': entry_id, 'day': day}
        if _deleted_by_hand(db, row):
            continue
        start, end = span(_offset(photos[0]['captured_at'], day),
                          _offset(photos[-1]['captured_at'], day),
                          row.get('said_start'), row.get('said_end'))
        event = _event(db, row.get('calendar_event_id'))
        if event is not None:
            if event['repeat_freq']:
                continue
            written = json.loads(row['written'])
            _apply(db, event, written, _times(day, start, end))
            row['written'] = json.dumps(written)
        elif len(photos) >= MIN_PHOTOS:
            _create(db, row, _times(day, start, end))
            # Words read while there was no event to name are read again.
            row['words_hash'] = None
        else:
            continue
        _save_row(db, row)


def _prompt(day: str, photos: list, words: str) -> str:
    times = ', '.join(_wall(day, _offset(p['captured_at'], day))[1] for p in photos)
    lines = [f'Date: {date.fromisoformat(day):%A} {day}',
             f'Photos taken at: {times}']
    lines += [f'Photo: {c}' for c in _captions(photos)[:MAX_CAPTIONS]]
    lines.append(f"\nThe user's words:\n{words}")
    return '\n'.join(lines)


def _clean(data: dict) -> dict:
    """The model's answer as event columns; empty answers are left out."""
    from backend.ai.calendar import _clean_title

    values: dict = {}
    title = _clean_title(data.get('title'))
    if title:
        values['title'] = title
    description = data.get('description')
    if isinstance(description, str) and description.strip():
        values['description'] = description.strip()
    tags = data.get('tags')
    if isinstance(tags, list) and tags_json(tags):
        values['tags'] = tags_json(tags)
    categories = list(dict.fromkeys(
        c for c in data.get('categories') or [] if c in CATEGORIES))[:3]
    if categories:
        values['category_tags'] = json.dumps(categories)
        values['classified_at'] = int(time.time())
    return values


def _captions(photos: list) -> list[str]:
    return [p['transcript'].strip()[:MAX_CAPTION_CHARS] for p in photos
            if p['transcript_status'] == 'done' and (p['transcript'] or '').strip()]


def _read_hash(words: str, photos: list) -> str:
    """What the naming reads, minus the photo times (which need no model)."""
    return hashlib.sha256(json.dumps([words, _captions(photos)[:MAX_CAPTIONS]]).encode()).hexdigest()


def _name_day(db, entry_id: str, day: str, photos: list, words: str) -> None:
    words_hash = _read_hash(words, photos)
    row = _ledger(db, entry_id).get(day) or {'entry_id': entry_id, 'day': day}
    if row.get('words_hash') == words_hash or _deleted_by_hand(db, row):
        return
    # One photo and no event yet: the call can only make one by finding a
    # stated span, and these words state none.
    if (len(photos) < MIN_PHOTOS and _event(db, row.get('calendar_event_id')) is None
            and not may_state_time(words)):
        return

    # Slow. Everything read before it is read again after it.
    data = chat_json(_prompt(day, photos, words), system=_SYSTEM, schema=_SCHEMA)

    with _lock:
        _write_name(db, entry_id, day, words_hash, data)


def _write_name(db, entry_id: str, day: str, words_hash: str, data: dict) -> None:
    entry = db.execute('SELECT id FROM journal_entries WHERE id=?', (entry_id,)).fetchone()
    photos = _photo_days(db, entry_id).get(day)
    row = _ledger(db, entry_id).get(day) or {'entry_id': entry_id, 'day': day}
    if entry is None or not photos or _deleted_by_hand(db, row):
        return
    row.update(words_hash=words_hash,
               said_start=_parse_offset(data.get('startTime')),
               said_end=_parse_offset(data.get('endTime')))
    start, end = span(_offset(photos[0]['captured_at'], day),
                      _offset(photos[-1]['captured_at'], day),
                      row['said_start'], row['said_end'])
    event = _event(db, row.get('calendar_event_id'))
    if event is None:
        said = row['said_start'] is not None or row['said_end'] is not None
        # One photo is an event only when the words give it a length.
        if len(photos) < MIN_PHOTOS and not (said and end - start >= MIN_MINUTES):
            row.update(said_start=None, said_end=None)
            _save_row(db, row)
            return
        _create(db, row, _times(day, start, end))
        event = _event(db, row['calendar_event_id'])
    if not event['repeat_freq']:
        written = json.loads(row['written'])
        _apply(db, event, written, {**_times(day, start, end), **_clean(data)})
        row['written'] = json.dumps(written)
    _save_row(db, row)


def sync_entry(entry_id: str) -> None:
    """Bring one entry's photo events up to date. Safe to run any number of
    times. A paused or preempted model leaves the times done and raises, so the
    job is run again for the naming."""
    db = get_db()
    synced = _update_times(db, entry_id)
    if synced is None:
        return
    entry, days = synced
    words = _words(db, entry)
    # Captions still being read: their landing queues this again.
    if not words or not is_ai_configured() or any(
            p['transcript_status'] == 'running' for photos in days.values() for p in photos):
        return
    for day, photos in days.items():
        _name_day(db, entry_id, day, photos, words)
        db.commit()


def forget_entry(db, entry_id: str) -> None:
    """Before an entry is deleted: remove the events made from its photos,
    keeping any the user has since made their own. Caller owns the transaction."""
    for row in _ledger(db, entry_id).values():
        event = _event(db, row['calendar_event_id'])
        if event is None:
            continue
        if _untouched(event, json.loads(row['written']),
                      (*_TIME_FIELDS, *_CATEGORY_FIELDS, 'title', 'description', 'tags')):
            db.execute('DELETE FROM calendar_events WHERE id=?', (event['id'],))
        else:
            db.execute('UPDATE calendar_events SET journal_id=NULL WHERE id=?', (event['id'],))
