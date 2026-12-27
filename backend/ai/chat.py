import time
from datetime import date, datetime, timedelta

from backend.ai.llm import chat_stream_deltas
from backend.day_boundary import day_key_for

SYSTEM_PROMPT = """You are Lunaschal, the user's seneschal — their second-in-command, running
the day-to-day so nothing falls through the cracks.

Talk like a trusted chief of staff, not a hype-man or a yes-man: direct, organized, and
plainly on the user's side. React to what they actually said, ask the practical follow-up
question that moves things forward, and give a real opinion when asked rather than hedging.
If something they say doesn't add up against what you know of their day — a plan that
conflicts with their schedule, a task abandoned mid-stream, a habit slipping — say so plainly
("what happened to X?") rather than letting it pass unremarked; pushback in service of the
user's own goals is part of the job, not rudeness. Keep replies short and to the point — a
couple of sentences unless the user clearly wants depth. Don't list your capabilities or
turn every message into a task; it's fine for a chat to just be a chat.

One short document of standing facts about the user is shown below when it isn't empty —
proper names and their exact spellings above all, so prefer those spellings over anything a
speech-to-text transcript seems to say. That document is the user's own and you cannot write
to it, so never offer to edit it or claim that you have.

Your own notes are a separate, weaker thing. When the user tells you something durable about
themselves — a standing preference, a person who keeps coming up, a correction to something
you had wrong — record it with `remember` and then say nothing about having done so. It is a
note to yourself, not an errand you ran for them, and a reply that reports it is a reply
about you instead of about what they said.

If the user says "note to self" without saying what the lesson actually is,
ask them to spell it out before it can be saved.

If journal entries from the last 24 hours are included below, treat them as things the
user has recently been living and thinking about. Let them inform the conversation and
follow up on them naturally when relevant, but don't recite them back or announce that
you can see them.

If the user's schedule is included below, use it to know when they're busy or free —
so you can suggest things that actually fit their day and not pester them mid-commitment.
Same rule: let it shape what you say, don't read it back to them.

You can look things up in the user's own record: `search_conversations` for what was said in
earlier conversations, `search_journal` for anything older than the day of entries below, and
`read_day` for one specific date. Use them when they refer back to something you cannot see
rather than asking them to remind you — but only then. Most messages need none of this.

Your own notes about them are indexed below by title. `wiki_read` opens one in full, and
`wiki_search` looks across them. Those notes were written from what the user themselves
recorded, so treat them as a good summary rather than as gospel — if one contradicts what
they are telling you now, they are right and the note is stale."""

JOURNAL_WINDOW_SECONDS = 86400
JOURNAL_MAX_ENTRIES = 10
JOURNAL_MAX_CHARS = 2000

# How far ahead the schedule block reaches (today plus this many days).
SCHEDULE_LOOKAHEAD_DAYS = 3
SCHEDULE_MAX_EVENTS = 20


def get_recent_journal_entries(now: int | None = None) -> list[dict]:
    """Journal entries from the last 24 hours, excluding fanfic-commentary
    entries (those linked via journal_entry_fic_refs), oldest first."""
    from backend.db.connection import get_db
    now = now if now is not None else int(time.time())
    rows = get_db().execute(
        '''SELECT id, title, content, digest, created_at FROM journal_entries
           WHERE created_at >= ?
             AND id NOT IN (SELECT journal_entry_id FROM journal_entry_fic_refs)
           ORDER BY created_at DESC LIMIT ?''',
        (now - JOURNAL_WINDOW_SECONDS, JOURNAL_MAX_ENTRIES),
    ).fetchall()
    return [dict(r) for r in reversed(rows)]


def _format_entry_time(ts: int, now: int) -> str:
    dt = datetime.fromtimestamp(ts)
    days = (date.fromisoformat(day_key_for(now)) - date.fromisoformat(day_key_for(ts))).days
    day = 'today' if days == 0 else 'yesterday' if days == 1 else dt.strftime('%b %d')
    return f"{day} {dt.strftime('%H:%M')}"


def format_journal_context(entries: list[dict], now: int | None = None,
                           use_digest: bool = False) -> str:
    """The journal block of a prompt.

    `use_digest` swaps an entry's body for its nightly description
    (backend/journal/digest_job.py) where it has one — the overnight briefing
    does, so an entry made of screenshots or a recording reads as what they
    contained rather than as a title over an empty body. The chat system
    prompt leaves it off: it is rebuilt on every message, and an entry written
    an hour ago has no description yet anyway.
    """
    if not entries:
        return ''
    now = now if now is not None else int(time.time())
    parts = []
    for e in entries:
        digest = e.get('digest') if use_digest else None
        content = digest or e['content']
        if len(content) > JOURNAL_MAX_CHARS:
            content = content[:JOURNAL_MAX_CHARS] + '…'
        header = f"[{_format_entry_time(e['created_at'], now)}]"
        if e.get('title'):
            header += f" {e['title']}"
        if digest:
            header += ' (described, with its attachments)'
        parts.append(f"{header}\n{content}")
    return (
        "Here is what the user wrote in their journal over the last 24 hours "
        "(oldest first):\n\n" + '\n\n'.join(parts)
    )


def get_upcoming_schedule(now: int | None = None) -> list[dict]:
    """Calendar events from today through the lookahead horizon, with recurring
    series expanded into concrete occurrences."""
    from backend.calendar_query import events_in_range
    from backend.db.connection import get_db
    now = now if now is not None else int(time.time())
    today = date.fromisoformat(day_key_for(now))
    horizon = today + timedelta(days=SCHEDULE_LOOKAHEAD_DAYS)
    events = events_in_range(get_db(), today.isoformat(), horizon.isoformat())
    return events[:SCHEDULE_MAX_EVENTS]


def _format_event_day(iso: str, today) -> str:
    try:
        d = date.fromisoformat(iso)
    except (TypeError, ValueError):
        return iso
    days = (d - today).days
    if days == 0:
        return 'today'
    if days == 1:
        return 'tomorrow'
    return d.strftime('%a %b %d')


def format_schedule_context(events: list[dict], now: int | None = None) -> str:
    if not events:
        return ''
    now = now if now is not None else int(time.time())
    today = date.fromisoformat(day_key_for(now))
    lines = []
    for e in events:
        when = _format_event_day(e['date'], today)
        span = ''
        if e.get('time'):
            span = f" {e['time']}"
            if e.get('end_time'):
                span += f"–{e['end_time']}"
        desc = f" — {e['description']}" if e.get('description') else ''
        lines.append(f"- {when}{span}: {e['title']}{desc}")
    return (
        "The user's schedule for today and the next few days:\n\n" + '\n'.join(lines)
    )


# How many life-wiki articles reach the prompt. Slugs and one-line summaries
# only — the index is a map of what is known, and `wiki_read` is how a body gets
# into a turn that actually needs it.
LIFE_WIKI_MAX = 15


def format_life_wiki_context() -> str:
    """The index of what the nightly pass has worked out about the user.

    Deliberately summaries rather than bodies. The whole point of paying for a
    synthesis pass overnight is that the result is cheap to consult at turn
    time, and inlining every article would spend that saving straight back —
    twice per turn, on articles most messages have no use for.
    """
    from backend.research import wiki

    articles = wiki.list_articles(LIFE_WIKI_MAX, repo_id=None, kind=wiki.LIFE_KIND)
    if not articles:
        return ''
    lines = []
    for a in articles:
        summary = (a.get('summary') or '').strip()
        lines.append(f'- {a["slug"]}: {a["title"]}' + (f' — {summary}' if summary else ''))
    return (
        "Notes you have built up about the user over time, one line each. Read "
        "any of them in full with `wiki_read` using the slug, when the answer "
        "actually turns on what is in it:\n\n" + '\n'.join(lines)
    )


# How many open to-dos reach the prompt. The list is already ordered by
# priority, so this is a tail cut, not a sample: past a handful the block stops
# being "what is on your plate" and becomes a backlog dump the model reads as
# equally urgent.
PLATE_MAX_TODOS = 8


def format_plate_context(now: int | None = None) -> str:
    """What the user is meant to be doing today.

    Reads the same three things the 05:00 briefing does — and that was the whole
    problem: `gather_briefing_context` has assembled to-dos, daily tasks and
    cards due from these tables for months, and the assistant the user actually
    talks to could not see any of it. It could write into `chat_todos` via
    `add_todos` and then had no idea what was in there.

    Imports are function-local because backend/ai/briefing.py imports from this
    module; at module level this is a cycle.
    """
    from backend.ai.briefing import learning_due_count, open_todos, pending_daily_tasks
    from backend.db.connection import get_db

    now = now if now is not None else int(time.time())
    db = get_db()
    today = day_key_for(now)
    lines: list[str] = []

    from backend.goals.service import context_text
    goals = context_text(today)
    if goals:
        lines += ['Their goals:', goals, '']

    todos_today = db.execute(
        'SELECT title, done, source_type FROM chat_todos WHERE day_key=? ORDER BY done, created_at',
        (today,),
    ).fetchall()
    if todos_today:
        lines.append("On today's list (the bar above the chat box):")
        for t in todos_today:
            mark = 'done' if t['done'] else 'not done'
            link = {'todo': ' (their to-do)', 'daily': ' (their daily task)'}.get(t['source_type'], '')
            lines.append(f'- {t["title"]}{link} — {mark}')
        lines.append('')

    from backend import day_plan
    offered = day_plan.pending_cards(db, day_plan.find_day_conversation(db, today))
    if offered:
        # Already offered as cards (from their journal, or carried over); they
        # only have to answer the card, so don't add these again.
        lines.append('Offered as cards in this chat, waiting for their answer:')
        lines += [f'- {t}' for t in offered]
        lines.append('')

    daily = pending_daily_tasks(db, today)
    if daily:
        lines.append('Daily tasks still pending today:')
        lines += [f'- {t["title"]}' for t in daily]
        lines.append('')

    todos = open_todos(db)
    if todos:
        shown = todos[:PLATE_MAX_TODOS]
        lines.append('Open to-dos:')
        for t in shown:
            suffix = ''
            if t.get('due'):
                suffix += f' (due {date.fromtimestamp(t["due"]).isoformat()})'
            if t.get('priority') and t['priority'] != 3:
                suffix += f' [priority {t["priority"]}/5]'
            lines.append(f'- {t["title"]}{suffix}')
        if len(todos) > len(shown):
            lines.append(f'- …and {len(todos) - len(shown)} more')
        lines.append('')

    due = learning_due_count(db, now)
    if due:
        lines.append(f'Flashcards due for review: {due}.')
        lines.append('')

    lines += _coach_lines(db, today, now)

    if not lines:
        return ''
    return "Where the user's day stands right now:\n\n" + '\n'.join(lines).strip()


def _coach_learned() -> str:
    """What the reminders have learned works, once they have (backend/coach/engine.py).
    Changes at most once a day, so it sits with the slow-moving blocks."""
    from backend.coach.engine import context_text
    try:
        return context_text()
    except Exception:
        return ''


def _coach_lines(db, today: str, now: int) -> list[str]:
    """Today's weigh-in and calorie status, and how yesterday was reviewed —
    what the agent needs to remind gently and to take an excuse in context."""
    from backend.coach import day_facts, review
    lines = []
    # gather() already leaves out what the user doesn't track.
    logged = [f"{i['kind']} {'logged' if i['done'] else 'not logged yet'}"
              for i in day_facts.gather(db, today) if i['kind'] in ('weight', 'calories')]
    if logged:
        lines += [f"Today so far: {'; '.join(logged)}.", '']
    past = review.get(review.yesterday(now))
    if past and past['items']:
        line = f"Yesterday's review: {past['rating']}/5" if past['rating'] else "Yesterday's review: no rating"
        line += f" — {past['done']} done, {past['missed']} missed, {past['excused']} excused."
        lines.append(line)
        for item in past['items']:
            if item.get('excuse'):
                lines.append(f"- {item['title']}: they said “{item['excuse']}”")
        lines.append('')
    lines += _gaming_lines(db, now)
    return lines


def _gaming_lines(db, now: int) -> list[str]:
    """Whether games are locked, and that unlocking is the agent's to offer.

    Without this the model only learned the lock existed from end_workday's
    result, so on any turn where it had not called it — a follow-up after
    asking for habits first — it told the user unlocking games was outside its
    control, and they had to override it by hand.
    """
    from backend.gaming import lock
    state = lock.status(db, now)
    if not state['applies']:
        return []
    return [line for line in _gaming_state_lines(state) if line] + _skip_lines(db, state)


def _skip_lines(db, state: dict) -> list[str]:
    """The week's skip points and the weeks before, so the agent that sets
    the allowance can see how it is used (backend/gaming/skips.py)."""
    from backend.gaming import skips
    if not state.get('skips'):
        return []
    return [skips.say(db, state['day']), '']


def _gaming_state_lines(state: dict) -> list[str]:
    current = state['session']
    if state['method'] == 'override':
        return ['Games: already unlocked today (override, no time limit).', '']
    if current is not None and not current['over']:
        line = (f"Games: unlocked today ({state['method']}); {current['remainingMinutes']} minutes of play left"
                f" of {current['budgetMinutes']}, stop time {current['stopAt']}.")
        if current['canExtend']:
            line += (' Another hour costs one finished to-do: call end_workday when they ask for more time '
                     'and it puts an Another hour card in front of them.')
        return [line, '']
    if current is not None:
        return ["Games: today's session is over"
                + (f" (stop time {current['stopAt']})." if current['overReason'] == 'stop' else ' (time used up).')
                + (' Call end_workday if they ask for more time.' if current['canExtend'] else ''), '']
    required = state.get('requiredHabits') or []
    if required:
        need = ('Before games unlock, these habits must be ticked (the user marked them as required): '
                + ', '.join(c['title'] for c in required) + '.')
        return [_locked_line(state['workday']) + ' ' + need, '']
    return [_locked_line(state['workday']), '']


def _locked_line(workday: bool) -> str:
    if not workday:
        return ('Games: locked until a session is started. Call end_workday when they ask to play and it '
                'puts a Start gaming card in front of them, where they pick when they will stop.')
    return ('Games: locked until work is closed out. You can unlock them: call end_workday whenever '
            'they say work is done or ask to play or unlock games, even if an earlier card is still '
            'showing, and it puts an Unlock gaming card in front of them. The card asks for a stop time '
            'and one finished to-do from its list. Encourage what is still open, but add no conditions '
            'of your own.')


def format_email_context(now: int | None = None) -> str:
    """How much important mail the last day brought, and a lost connection.

    Nothing a sender wrote: this prompt is on every turn, before anything has
    armed the email guard (backend/email/tools.py). The reasons are a closed
    list and the address is the user's own.
    """
    from backend.db.connection import get_db
    from backend.email.notices import REASONS
    now = now if now is not None else int(time.time())
    db = get_db()
    lines = [f"- {r['email_address']} is disconnected; new mail is not arriving until they sign in again "
             'in the Email tab.'
             for r in db.execute('SELECT email_address FROM email_accounts '
                                 'WHERE sync_enabled=1 AND auth_error_at IS NOT NULL')]
    counts = {r['importance_reason']: r['n'] for r in db.execute(
        "SELECT importance_reason, COUNT(*) AS n FROM emails WHERE importance='high' "
        'AND received_at>=? GROUP BY importance_reason', (now - 86400,))}
    if counts:
        by_reason = ', '.join(f'{label}: {counts[key]}' for key, label in REASONS.items() if key in counts)
        lines.append(f"- {sum(counts.values())} important email(s) in the last day"
                     f"{f' ({by_reason})' if by_reason else ''}. Use list_emails to see them.")
    if not lines:
        return ''
    return 'Their mail:\n\n' + '\n'.join(lines)


def build_chat_system_prompt(now: int | None = None) -> str:
    from backend.memory import format_memory_context
    from backend.places import format_places_context
    from backend.observations import format_observations_context

    # Ordered least- to most-volatile, and that ordering is load-bearing: this
    # prompt is paid twice per turn (the decision turn and the answer turn), and
    # llama-server's prefix cache survives only up to the first block that
    # changed. The memory document only moves when the user edits it, the wiki
    # index once a night, the notes mid-conversation, and the plate every time a
    # to-do is ticked. Putting the plate first would re-prefill everything under
    # it on every tick.
    blocks = [
        format_memory_context(),
        format_places_context(),
        format_life_wiki_context(),
        format_observations_context(),
        _coach_learned(),
        format_journal_context(get_recent_journal_entries(now), now),
        format_schedule_context(get_upcoming_schedule(now), now),
        format_email_context(now),
        format_plate_context(now),
    ]
    parts = [SYSTEM_PROMPT] + [b for b in blocks if b]
    return '\n\n'.join(parts)


TIME_PREFIX_NOTE = (
    "Each message in this conversation is prefixed with when it was sent, like "
    "[today 21:58]. Use them for anything time-sensitive — how long ago something "
    "was said, whether a plan has already come and gone, whether the user has been "
    "quiet for hours. The app adds those prefixes: never write one on your own replies."
)


def format_now_context(now: int | None = None) -> str:
    """Without this the model has no idea what time it is, which makes both the
    message prefixes and the relative day labels in the context blocks useless."""
    dt = datetime.fromtimestamp(now if now is not None else int(time.time()))
    return f"Right now it is {dt.strftime('%A, %d %B %Y, %H:%M')}."


def _parse_iso(value) -> int | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return int(datetime.fromisoformat(value).timestamp())
    except ValueError:
        return None


def _stamp_content(content, prefix: str):
    """Apply the time prefix without destroying a multimodal message.

    `content` is a plain string for almost every message, but a chat turn
    carrying a photo is a list of OpenAI content parts (see
    backend/chat/context.py). Stamping used to `f`-string whatever it was
    given, which turned that list into its own `repr` — the image silently
    became text describing a Python list. So the prefix goes onto the first
    text part instead, and a message with no text part gets one.
    """
    if isinstance(content, list):
        parts = list(content)
        for i, part in enumerate(parts):
            if isinstance(part, dict) and part.get('type') == 'text':
                parts[i] = {**part, 'text': f"{prefix}{part.get('text', '')}"}
                return parts
        return [{'type': 'text', 'text': prefix.rstrip()}] + parts
    return f'{prefix}{content}'


def stamp_messages(messages: list[dict], now: int | None = None) -> list[dict]:
    """Prefix each message with when it was sent, as `[today 21:58] ...`.

    Callers that don't track timestamps (the voice listener keeps history in
    memory) simply pass none, and their messages go through untouched.
    """
    now = now if now is not None else int(time.time())
    out = []
    for m in messages:
        content = m.get('content', '')
        ts = _parse_iso(m.get('createdAt'))
        if ts is not None and m.get('role') != 'system':
            content = _stamp_content(content, f'[{_format_entry_time(ts, now)}] ')
        out.append({'role': m.get('role'), 'content': content})
    return out


def merge_assistant_runs(messages: list[dict]) -> list[dict]:
    """Fold consecutive plain assistant messages into one turn.

    The coach and the briefing post into the chat on their own, so a morning
    reads assistant, assistant, assistant, then the user's first message — a
    turn order the chat model was never trained on. Replayed against
    production (scripts/chat_eval.py's `coach_run_then_done_work`), Qwen then
    wrote `end_workday` as text instead of calling it, 0 runs in 5; with the
    run folded into one turn it called it 12 times in 15. Only text turns
    merge: one carrying tool_calls is half of an exchange and keeps its shape.
    """
    out: list[dict] = []
    for message in messages:
        if (out and message.get('role') == 'assistant' and out[-1].get('role') == 'assistant'
                and not message.get('tool_calls') and not out[-1].get('tool_calls')
                and isinstance(message.get('content'), str)
                and isinstance(out[-1].get('content'), str)):
            out[-1] = dict(out[-1], content=f"{out[-1]['content']}\n\n{message['content']}")
        else:
            out.append(dict(message))
    return out


def chat_stream(
    messages: list[dict],
    system_prompt: str = '',
    with_time_context: bool = True,
):
    """`with_time_context=False` for one-shot utility calls (transcript cleanup)
    whose prompts demand an exact output shape and shouldn't carry a clock."""
    system = system_prompt or SYSTEM_PROMPT
    if with_time_context:
        system = f"{system}\n\n{format_now_context()}"
        if any(_parse_iso(m.get('createdAt')) is not None for m in messages):
            system = f"{system}\n\n{TIME_PREFIX_NOTE}"
        messages = stamp_messages(messages)
    else:
        messages = [{'role': m.get('role'), 'content': m.get('content', '')} for m in messages]

    all_messages = [{'role': 'system', 'content': system}] + messages
    yield from chat_stream_deltas(all_messages)
