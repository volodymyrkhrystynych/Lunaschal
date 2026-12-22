"""The loop that keeps games closed while the day is locked, and counts the
play time of an open session.

Every few seconds: if games are locked, close whatever matches the patterns.
The first time it closes something on a day it says why — a chat message and
a push, through the coach's `deliver` — so a launcher vanishing is never a
mystery, and the reply to that message is exactly where "I'm done for the
day" goes. Once a day only; a launcher retried ten times is not ten messages.

While a session is open it adds up the time a game is actually running
(`processes.playing`), warns at 45 and again at 15 minutes left, each once
per budget —
with a card offering an hour for a to-do, or the hour itself when no to-do
is open — and, when the session ends, closes games and says why once.

No model call anywhere: this has to work with the GPU paused, which is the
state a gaming evening is spent in.
"""
import json
import logging
import os
import threading
import time

from ulid import ULID

from backend.day_boundary import day_key_for
from backend.db.connection import get_db
from backend.gaming import lock, processes, session

logger = logging.getLogger(__name__)
INTERVAL_S = 5
_started = False

MESSAGE = ("I closed {what} — games stay locked until you've closed out work today. "
           "When you're done, tell me and I'll go over the day with you before unlocking.")
FREE_DAY_MESSAGE = ("I closed {what} — games stay locked until you start a session. "
                    "Tell me you want to play and pick when you'll stop.")


def _announced(db, day: str, kind: str = 'gaming_lock', key: str | None = None) -> bool:
    for row in db.execute("SELECT metadata FROM messages WHERE role='assistant' AND metadata LIKE ?"
                          ' ORDER BY created_at DESC LIMIT 40', (f'%"{kind}"%',)):
        try:
            coach = json.loads(row['metadata']).get('coach') or {}
        except (TypeError, ValueError, AttributeError):
            continue
        if coach.get('kind') == kind and coach.get('day') == day and coach.get('key') == key:
            return True
    return False


def _listed(what: list[str]) -> str:
    names = sorted(set(what))
    return names[0] if len(names) == 1 else ', '.join(names[:-1]) + ' and ' + names[-1]


def announce(what: list[str], now: int | None = None) -> str | None:
    from backend.coach.deliver import deliver
    now = int(now if now is not None else time.time())
    day = day_key_for(now)
    db = get_db()
    if _announced(db, day):
        return None
    listed = _listed(what)
    if lock.workday(db, day):
        content, body = MESSAGE.format(what=listed), f'Closed {listed}. Tell me when work is done.'
    else:
        content, body = FREE_DAY_MESSAGE.format(what=listed), f'Closed {listed}. Tell me when you want to play.'
    sent = deliver(content, {'coach': {'kind': 'gaming_lock', 'day': day}},
                   title='Games are locked', body=body,
                   category='COACH_CHECKIN', collapse_id=f'gaming-lock-{day}', now=now)
    return sent['messageId']


def extend_card(db, day: str, now: int) -> dict | None:
    """A pending extend card offering today's five to-dos (any already finished
    toward the next hour first) and the exercise the hour costs, or None when
    there is nothing to ask for: no to-do is open and the exercise is off or
    already done."""
    row = lock.unlock_row(db, day)
    offered = lock.card_choices(db, day, row)
    state = lock.exercise_state(db, day, row, now)
    if not offered and (state is None or state['met']):
        return None
    data = {'day': day, 'choices': offered, 'stagedAt': now}
    if state is not None:
        data['exercise'] = state
    return {'id': str(ULID()), 'kind': 'extend_gaming', 'status': 'pending', 'data': data}


def _cost_line(card: dict) -> str:
    """What the extend card's hour costs, said in the message above it."""
    choices = card['data']['choices']
    exercise = card['data'].get('exercise')
    owed = '' if not exercise or exercise['met'] else ' Exercise too: ' + ', '.join(
        f"{i['label']} {i['target']}" for i in exercise['items']) + '.'
    done = [c['title'] for c in choices if c.get('done')]
    if done and not owed:
        return f'{done[0]} is already done — tap Another hour for one more.'
    if not choices:
        return 'Do the exercise for another hour:' + owed.removeprefix(' Exercise too:')
    if done:
        return f'{done[0]} is already done.' + owed
    return 'Finish one of these for another hour: ' + ', '.join(session.label(c) for c in choices) + '.' + owed


def _offer_more(db, day: str, now: int) -> tuple[dict | None, bool]:
    """(an extend card, or None; whether an hour was granted outright because
    no to-do is open — the hour is free when there is nothing left to do)."""
    card = extend_card(db, day, now)
    if card is not None:
        return card, False
    lock.extend(db, {'waived': True}, now)
    return None, True


def _until(state: dict) -> str:
    return f" (stop time {state['stopAt']})" if state.get('stopAt') else ''


def warn_threshold(remaining: int) -> int | None:
    """The tightest of `session.WARN_AT` that `remaining` minutes is under, or
    None. Only that one is said: a session first seen at 12 minutes left gets
    the 15-minute prompt, not a 45-minute one as well."""
    crossed = [t for t in session.WARN_AT if remaining < t]
    return min(crossed) if crossed else None


def warn(db, day: str, state: dict, now: int, threshold: int | None = None) -> str | None:
    """Time nearly up (45, then 15 minutes left): say so once per threshold
    for this budget, and offer more time each time."""
    from backend.coach.deliver import deliver
    threshold = threshold or warn_threshold(state['remainingMinutes']) or min(session.WARN_AT)
    # Not keyed by `limitedBy`: the stop time runs on the clock while the
    # budget only runs during play, so which one is closer can flip mid-session,
    # and keying by it sent a second warning for the same point in the session.
    key = f"{state['budgetMinutes']}:{threshold}"
    if _announced(db, day, 'gaming_warning', key):
        return None
    meta = {'coach': {'kind': 'gaming_warning', 'day': day, 'key': key}}
    left = state['remainingMinutes']
    if state['canExtend']:
        card, granted = _offer_more(db, day, now)
        if granted:
            content = (f'{left} minutes of play left — no to-dos are open, so I added an hour. '
                       f'Enjoy it{_until(state)}.')
        else:
            meta['proposals'] = [card]
            content = f'{left} minutes of play left. {_cost_line(card)}'
    elif state['limitedBy'] == 'stop':
        content = f"{left} minutes until your stop time ({state['stopAt']})." + _save_point(threshold)
    else:
        content = (f"{left} minutes of play left, and that's the {state['capMinutes'] // 60} hours for today."
                   + _save_point(threshold))
    sent = deliver(content, meta, title='Game time almost up', body=content,
                   category='COACH_CHECKIN', collapse_id=f'gaming-warning-{day}', now=now)
    return sent['messageId']


def end_key(state: dict) -> str:
    """What one session end is announced under: the stop time once a day, but
    running out of budget once per budget. Keyed by reason alone, an hour bought
    after the first time-up ended silently — games closed with no message and no
    card to buy the next hour, which read as the lock simply stopping."""
    if state['overReason'] == 'stop':
        return 'stop'
    return f"time:{state['budgetMinutes']}"


def _save_point(threshold: int) -> str:
    return ' Time to find a save point.' if threshold == min(session.WARN_AT) else ''


def announce_end(db, day: str, state: dict, what: list[str], now: int) -> str | None:
    """The session is over and games were closed: say why, once per budget."""
    from backend.coach.deliver import deliver
    key = end_key(state)
    if _announced(db, day, 'gaming_session_end', key):
        return None
    meta = {'coach': {'kind': 'gaming_session_end', 'day': day, 'key': key}}
    listed = _listed(what)
    if state['overReason'] == 'stop':
        content = f"It's {state['stopAt']}, the time you said you'd stop — I closed {listed}."
    elif state['canExtend']:
        card, granted = _offer_more(db, day, now)
        content = f"Game time's up — I closed {listed}."
        if granted:
            content += f' No to-dos are open, so I added an hour — start it back up{_until(state)}.'
        else:
            meta['proposals'] = [card]
            content += ' ' + _cost_line(card)
    else:
        content = f"That's the {state['capMinutes'] // 60} hours for today — I closed {listed}."
    sent = deliver(content, meta, title="Game time's up", body=content,
                   category='COACH_CHECKIN', collapse_id=f'gaming-end-{day}', now=now)
    return sent['messageId']


def _session_tick(db, day: str, row: dict, patterns: list[str], now: int, proc) -> dict | None:
    """Count play and warn; returns the session as it now stands."""
    state = lock.session_state(db, row, now)
    if state is None or state['over']:
        return state
    if not processes.playing(patterns, proc=proc):
        return state
    lock.record_play(db, day, now, INTERVAL_S)
    state = lock.session_state(db, lock.unlock_row(db, day), now)
    threshold = None if state['over'] else warn_threshold(state['remainingMinutes'])
    if threshold is not None:
        try:
            warn(db, day, state, now, threshold)
        except Exception:
            logger.exception('Gaming lock could not warn')
        state = lock.session_state(db, lock.unlock_row(db, day), now)
    return state


def tick(now: int | None = None, *, proc=processes.PROC, close=processes.close) -> list[tuple[int, str]]:
    db = get_db()
    now = int(now if now is not None else time.time())
    day = day_key_for(now)
    if not lock.applies(db, day):
        return []
    patterns = lock.settings(db)['patterns']
    row = lock.unlock_row(db, day)
    state = _session_tick(db, day, row, patterns, now, proc) if row else None
    if row is not None and not (state and state['over']):
        return []
    found = processes.find(patterns, proc=proc)
    if not found:
        return []
    closed = set(close([pid for pid, _ in found]))
    hits = [(pid, name) for pid, name in found if pid in closed]
    if hits:
        logger.info('Gaming lock closed %s', ', '.join(f'{name} ({pid})' for pid, name in hits))
        what = [name for _, name in hits if name != 'wineserver'] or ['a game']
        try:
            if state is None:
                announce(what, now)
            else:
                announce_end(db, day, state, what, now)
        except Exception:
            logger.exception('Gaming lock could not announce itself')
    return hits


def _loop():
    wake = threading.Event()
    while True:
        try:
            tick()
        except Exception:
            logger.exception('Gaming lock tick failed')
        wake.wait(INTERVAL_S)


def start():
    global _started
    if _started or os.environ.get('LUNASCHAL_NO_SCHEDULERS') or not processes.PROC.is_dir():
        return
    if os.environ.get('WERKZEUG_RUN_MAIN') != 'true' and os.environ.get('FLASK_DEBUG'):
        return
    _started = True
    threading.Thread(target=_loop, daemon=True, name='gaming-lock').start()
