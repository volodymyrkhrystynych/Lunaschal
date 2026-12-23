"""Chat tools for the day review: explain a day, read it, nudge its rating,
and give a habit its cue.

`day` is an enum — today or yesterday — resolved here to a 4am day key, so the
model never does date arithmetic across the 4am boundary.
"""
import json
import re

from backend.coach import review
from backend.day_boundary import day_key_for
from backend.db.connection import get_db


def _tool(name, description, properties, required=()):
    return {'type': 'function', 'function': {'name': name, 'description': description,
        'parameters': {'type': 'object', 'properties': properties,
                       'required': list(required), 'additionalProperties': False}}}


DAY = {'type': 'string', 'enum': ['today', 'yesterday']}

TOOLS = [
    _tool('record_excuse', 'Record why something the user tracks did not happen, when they tell you '
          '(e.g. "I was slammed at work yesterday, didn\'t weigh in"). kind: external = outside their '
          'control (illness, travel, a work crunch); one_off = an unusual day; internal = they chose not '
          'to or forgot. External and one-off reasons excuse the item: it leaves the day\'s rating and '
          'the habit\'s streak is kept. Internal reasons are kept as an obstacle to plan around, never '
          'judged. targetKind day excuses the whole day. Record only what they actually said.', {
        'day': DAY,
        'targetKind': {'type': 'string', 'enum': list(review.TARGET_KINDS)},
        'target': {'type': 'string', 'description': 'The habit, goal or to-do title; omit for day/weight/calories'},
        'reason': {'type': 'string', 'description': 'Their reason, close to their words'},
        'kind': {'type': 'string', 'enum': list(review.EXCUSE_KINDS)},
        'obstacle': {'type': 'string', 'description': 'A short name for what got in the way, e.g. "late meetings"'},
    }, ['day', 'targetKind', 'reason', 'kind']),
    _tool('get_day_review', 'Read the review of today (so far) or yesterday: what was done, missed '
          'and excused, and the rating. The rating is computed; never make one up.', {'day': DAY}, ['day']),
    _tool('adjust_day_rating', 'Move a day\'s computed rating by at most one star, only when the user '
          'gives context the records cannot show. Always give the reason.', {
        'day': DAY, 'rating': {'type': 'integer', 'minimum': 1, 'maximum': 5}, 'reason': {'type': 'string'},
    }, ['day', 'rating', 'reason']),
    _tool('set_habit_cue', 'Attach an if-then cue to a habit when the user agrees to one '
          '("after coffee" for "weigh in"). An empty cue clears it.', {
        'habit': {'type': 'string'}, 'cue': {'type': 'string'},
    }, ['habit', 'cue']),
    _tool('end_workday', 'Call when the user says they are done with work for the day ("done for the '
          'day", "finished work", "logging off"), asks to play or unlock games, asks for more game time, '
          'or answers a message about games being closed or time running out. Call it again on every such '
          'message, even when an earlier card is still showing: it re-reads the day, so habits and to-dos '
          'done since then count. Drafts today\'s review and returns the rating today will get if nothing '
          'else changes, with what is still open. It puts the right gaming card in front of them — Unlock '
          'gaming on a workday, Start gaming on a day off, Another hour once a session is running — and '
          'nothing changes until they accept it.', {}),
    _tool('set_gaming_skip_allowance', 'Set how many skip points the user gets each week. A skip point, '
          'spent on a gaming card, buys that step (the unlock or an hour) without its to-do, exercise or '
          'required habits. This is your call, not theirs: decide from how they have used them (the '
          'Skip points line shows this week and earlier weeks). Lower it when skips have become the '
          'usual way to play rather than the exception for a rough day; raise it when they have '
          'consistently paid for their time and the allowance is too tight to be useful. Their asking '
          'for more is not a reason by itself. It applies from this week, can go up by at most one a '
          'week and down any time, 0 to 7. Give the reason; they will see it.', {
        'perWeek': {'type': 'integer', 'minimum': 0, 'maximum': 7},
        'reason': {'type': 'string', 'description': 'Why, in a sentence, citing their use'},
    }, ['perWeek', 'reason']),
]
TOOL_NAMES = {t['function']['name'] for t in TOOLS}

DECISION_NOTE = (
    "\n\nWhen the user explains why something didn't happen — a busy day, being ill, forgetting — "
    'call record_excuse before answering, so the review and their streaks reflect it. Be kind about '
    'it: an excuse is context, not a confession. Use get_day_review for how a day went, '
    'adjust_day_rating only with a reason they gave, and set_habit_cue when they agree to an if-then plan. '
    'When they say they are done with work for the day, ask to play or unlock games, ask for more game '
    'time, or reply to a message about games being closed or time running out, call end_workday before '
    'answering — every time, even if you called it earlier today. The weekly skip-point allowance is '
    'yours to set with set_gaming_skip_allowance, from how they use it; never because they asked.')


def replies_to_lock_message(conversation_id: str | None, now: int | None = None) -> bool:
    """Whether the newest user message answers today's "I closed Steam"
    message: the assistant message just before it is the enforcer's
    announcement for this 4am day. Structural, not a reading of the words —
    that message asks for exactly one thing, to be told when work is done.

    Ordered by id, not `created_at`: a whole exchange fits inside a second,
    and the ULID is the tie-break that reflects the real order.
    """
    if not conversation_id:
        return False
    db = get_db()
    user = db.execute("SELECT id FROM messages WHERE conversation_id=? AND role='user'"
                      ' ORDER BY id DESC LIMIT 1', (conversation_id,)).fetchone()
    if user is None:
        return False
    before = db.execute("SELECT metadata FROM messages WHERE conversation_id=? AND role='assistant'"
                        ' AND id < ? ORDER BY id DESC LIMIT 1', (conversation_id, user['id'])).fetchone()
    try:
        coach = json.loads(before['metadata'] or '{}').get('coach') or {} if before else {}
    except (TypeError, ValueError, AttributeError):
        return False
    return (coach.get('kind') in ('gaming_lock', 'gaming_warning', 'gaming_session_end')
            and coach.get('day') == day_key_for(now))


_WORK_DONE = re.compile(
    r"\b(?:"
    r"(?:done|finished|through)\s+(?:with\s+)?(?:work|working|the\s+work\s*day|my\s+work\s*day|for\s+(?:the\s+)?(?:day|today|tonight))"
    r"|work(?:\s*day)?(?:\s+is\s+|'s\s+|\s+)(?:done|over|finished)"
    r"|(?:logging|signing|clocking)\s+off|off\s+work|end(?:ing)?\s+(?:the\s+|my\s+)?work\s*day"
    r"|unlock\s+(?:the\s+|my\s+)?(?:games?|gaming|steam)"
    r"|(?:can|may|let)\s+(?:i|me)\s+(?:play|game)\b"
    r")",
    re.IGNORECASE)
_NEGATED = re.compile(r"(?:\b(?:not|never|almost|nearly|before|until|after|when|if)\b|n't\b)[^.?!]{0,20}$",
                      re.IGNORECASE)


def asks_to_end_workday(text: str | None) -> bool:
    """Whether a message plainly says work is over or asks for games.

    A floor under the model, never a gate on it: the model may still call
    end_workday on any wording, and this only runs when it did not. Replayed
    against production, a history the model had already answered wrongly
    ("I've unlocked your games", "I cannot run tools") kept it from calling the
    tool on the fifth "i'm done with work" in a row. A false match costs a card
    nobody taps — end_workday stages one and unlocks nothing — so this leans
    toward matching, and only refuses when the phrase is negated or hedged just
    before it ("not done with work yet", "almost done for the day").
    """
    if not isinstance(text, str):
        return False
    for match in _WORK_DONE.finditer(text):
        if not _NEGATED.search(text[:match.start()]):
            return True
    return False


def should_stage_unlock(conversation_id: str | None, user_text: str | None,
                        now: int | None = None) -> bool:
    """Whether the server runs end_workday itself because the model didn't:
    the message answers today's lock announcement, or games are locked and
    the message asks for them in so many words."""
    if replies_to_lock_message(conversation_id, now):
        return True
    if not asks_to_end_workday(user_text):
        return False
    from backend.gaming import lock
    return bool(lock.status(get_db(), now)['locked'])


GAMING_CARDS = ('unlock_gaming', 'start_gaming', 'extend_gaming')
CARD_LABELS = {'unlock_gaming': 'Unlock gaming', 'start_gaming': 'Start gaming', 'extend_gaming': 'Another hour'}


def _waiting_unlock_card(db, conversation_id: str | None, day: str) -> str | None:
    """The label of a gaming card for `day` still pending in this chat."""
    if not conversation_id:
        return None
    for row in db.execute("SELECT metadata FROM messages WHERE conversation_id=? AND role='assistant'"
                          " AND metadata LIKE '%_gaming%'", (conversation_id,)):
        try:
            proposals = json.loads(row['metadata']).get('proposals') or []
        except (TypeError, ValueError, AttributeError):
            continue
        for p in proposals:
            if (isinstance(p, dict) and p.get('kind') in GAMING_CARDS and p.get('status') == 'pending'
                    and (p.get('data') or {}).get('day') == day):
                return CARD_LABELS[p['kind']]
    return None


def answer_note(proposals: list[dict], conversation_id: str | None = None,
                now: int | None = None) -> str:
    """What the reply has to say about the gaming lock this turn.

    Measured against the live model (scripts/chat_eval.py), two things went
    wrong. With a card staged, the reply reviewed the day and never said the
    card was there — the tool description's "point at the card" was the one
    instruction it reliably dropped. And on a follow-up ("did the habits, now
    unlock"), the decision turn sometimes skipped end_workday and the reply
    said "Games unlocked." with nothing unlocked. No prompt makes the tool call
    certain, so the reply turn — the one writing the text — is told the truth
    either way, from the lock's own state.
    """
    card = next((p for p in proposals if p.get('kind') in GAMING_CARDS), None)
    if card is None:
        from backend.gaming import lock
        db = get_db()
        state = lock.status(db, now)
        if not state['locked']:
            return ''
        note = ('\n\nGames are still locked: nothing unlocked them this turn, so never say or imply '
                'that games are unlocked or that time was added. ')
        waiting = _waiting_unlock_card(db, conversation_id, state['day'])
        if waiting:
            return note + (f'A {waiting} card from earlier in this chat is still waiting; if they '
                           f'want to play, tell them to tap {waiting} on it.')
        if state['session'] is not None:
            return note + "Today's game time is used up; if they ask for more, tell them to ask again."
        if state.get('requiredHabits'):
            note += ('These habits, which they marked as required before gaming, must be ticked first: '
                     + ', '.join(c['title'] for c in state['requiredHabits']) + '. ')
        if not state['workday']:
            return note + 'If they want to play, ask them to tell you so.'
        return note + 'If they want to play, ask them to tell you when work is done.'
    data = card.get('data') or {}
    label = CARD_LABELS[card['kind']]
    choices = data.get('choices') or []
    done = ', '.join(c.get('title', '') for c in choices if c.get('done'))
    from backend.gaming.session import label as said
    todos = ', '.join(said(c) for c in choices if not c.get('done'))
    required = ', '.join(c.get('title', '') for c in (data.get('required') or [])
                         if isinstance(c, dict) and not c.get('done')) if card['kind'] != 'extend_gaming' else ''
    if done and required:
        todo_line = (f' They already finished {done}, which pays the to-do part.')
    elif done:
        todo_line = (f' They already finished {done}, which pays for it: the card works as it is. Say so, '
                     'and do not ask them to finish anything else first.')
    elif todos:
        todo_line = (f' Before it works they have to finish one of these: {todos}. Name them with their '
                     'rough times, suggest the quickest, and say that ticking one off is what makes the card work.')
    else:
        todo_line = ''
    if required:
        # Their own rule, not a condition of the agent's: the card refuses until these are ticked.
        todo_line += (f' First, these habits they marked as required before gaming must be ticked: {required}. '
                      'Say that the card will not work until they are, and name them.')
    owed = data.get('exercise') if isinstance(data.get('exercise'), dict) else None
    if owed and not owed.get('met'):
        todo_line += (' They also have to do this exercise: ' + _exercise_say(owed)
                      + '. They tick each one on the card, or type the reps they did there (80% of the'
                      ' number counts, more is better). Say it, and that the card will not work until it is done.')
    paid = bool(done)
    stop_line = (' The card asks when they will stop playing; they pick that on the card.'
                 if card['kind'] != 'extend_gaming' else '')
    rules = (f'Games stay locked until they tap {label}, so do not call them unlocked or say time was '
             'added, and never say you cannot unlock games.')
    if card['kind'] == 'extend_gaming':
        when = 'now' if paid else 'once one is done'
        return (f'\n\nAn {label} card is showing under this reply: it buys one more hour of play.'
                f'{todo_line} Tell them to tap {label} {when}. {rules}')
    if card['kind'] == 'start_gaming':
        return (f'\n\nA {label} card is showing under this reply. It opens a session of two hours, '
                f'and more hours can be bought with to-dos later.{todo_line}{stop_line} Tell them to tap {label} '
                f'when ready. {rules}')
    rating = f"{data['rating']}/5" if data.get('rating') else 'no rating yet'
    still_open = ', '.join(data.get('open') or []) or 'nothing'
    return ('\n\nAn Unlock gaming card is showing under this reply. Today stands at '
            f'{rating}; still open: {still_open}. Say the rating and what is open in a sentence or '
            f'two, then tell them to tap Unlock gaming on the card when they are ready.{todo_line}{stop_line} '
            'It opens two hours of play. You may nudge toward an easy open item, but do not question them '
            f'about their day or add conditions of your own. {rules}')


def _day(value: str) -> str:
    if value == 'today':
        return day_key_for()
    if value == 'yesterday':
        return review.yesterday()
    raise ValueError('day must be today or yesterday')


def _compact(r: dict) -> dict:
    return {k: r[k] for k in ('day', 'status', 'rating', 'computedRating', 'overrideReason',
                              'done', 'missed', 'excused', 'summary')} | {
        'items': [{'kind': i['kind'], 'title': i['title'],
                   'status': 'excused' if i['excused'] else 'unknown' if i['done'] is None
                             else 'done' if i['done'] else 'missed',
                   'reason': i.get('excuse')} for i in r['items']]}


def run_tool(name, args):
    event = {'tool': name, 'arg': json.dumps(args), 'ok': True}
    try:
        if name == 'record_excuse':
            excuse, updated = review.record_excuse(
                _day(args.get('day')), args.get('targetKind'), args.get('target'),
                args.get('reason'), args.get('kind'), args.get('obstacle'))
            event['title'] = excuse['target_title']
            return json.dumps({'recorded': excuse['target_title'], 'excused': excuse['kind'] != 'internal',
                               'review': _compact(updated)}), event
        if name == 'get_day_review':
            day = _day(args.get('day'))
            result = review.get(day) if args.get('day') == 'yesterday' and review.get(day) else review.draft(day)
            return json.dumps(_compact(result)), event
        if name == 'adjust_day_rating':
            return json.dumps(_compact(review.override(_day(args.get('day')), args.get('rating'),
                                                       args.get('reason')))), event
        if name == 'end_workday':
            return end_workday(event)
        if name == 'set_gaming_skip_allowance':
            from backend.gaming import skips
            state = skips.set_allowance(get_db(), day_key_for(), args.get('perWeek'), args.get('reason'),
                                        int(__import__('time').time()))
            event['title'] = f"{state['allowance']} a week"
            return json.dumps({'perWeek': state['allowance'], 'usedThisWeek': state['used'],
                               'leftThisWeek': state['left']}), event
        if name == 'set_habit_cue':
            title = args.get('habit')
            task_id, title = review.resolve_target(get_db(), day_key_for(), 'habit', title)
            set_cue(task_id, args.get('cue'))
            event['title'] = title
            return json.dumps({'habit': title, 'cue': (args.get('cue') or '').strip() or None}), event
        raise ValueError('Unknown coach tool')
    except (ValueError, LookupError) as exc:
        event.update(ok=False, error=str(exc))
        return str(exc), event


def end_workday(event: dict, now: int | None = None):
    """Today's provisional review, and the gaming card that fits the day: the
    unlock (workday, review stamped on it), the start (any other day), or an
    hour more once a session is running. The card carries what it costs —
    the stop time to pick and the to-dos one of which must be finished — so
    what the user accepts is what they were told."""
    import time as _time
    from backend.gaming import lock
    db = get_db()
    now = int(now if now is not None else _time.time())
    day = day_key_for(now)
    today = review.draft(day, now)
    result = {'review': _compact(today),
              'openItems': [i['title'] for i in today['items'] if i['done'] is False and not i['excused']]}
    state = lock.status(db, now)
    result['workEnd'] = state['workEnd']
    if not state['applies']:
        result['gaming'] = 'The gaming lock is not on today; nothing to unlock.'
        return json.dumps(result), event
    current = state['session']
    if state['method'] == 'override':
        result['gaming'] = 'Games are already unlocked today, with no time limit.'
        return json.dumps(result), event
    if current is not None:
        result['session'] = current
        if not current['canExtend']:
            why = (f"the stop time {current['stopAt']} comes first" if current['limitedBy'] == 'stop'
                   else f"that is the {current['capMinutes'] // 60} hours for today")
            result['gaming'] = (f"{current['remainingMinutes']} minutes of play left and no more can be added: {why}."
                                if not current['over'] else f'Game time is over for today: {why}.')
            return json.dumps(result), event
        row = lock.unlock_row(db, day)
        choices = lock.card_choices(db, day, row)
        owed = state.get('exercise')
        if not choices and (owed is None or owed['met']):
            lock.extend(db, {'waived': True}, now)
            result['gaming'] = 'No to-dos are open, so an hour was added outright.'
            result['session'] = lock.session_state(db, lock.unlock_row(db, day), now)
            return json.dumps(result), event
        result['gaming'] = ('An Another hour card is now in front of the user. Nothing is added until they '
                            'finish one of the listed to-dos and accept it.')
        event['title'] = 'Another hour'
        data = {'day': day, 'choices': choices, 'stagedAt': now, 'skips': _skips_on_card(state)}
        _say_skips(result, state)
        if owed is not None:
            data['exercise'] = owed
            result['exercise'] = _exercise_say(owed)
        event['proposal'] = {'kind': 'extend_gaming', 'data': data}
        return json.dumps(result), event
    open_required = state.get('requiredHabits') or []
    if open_required:
        result['requiredHabits'] = [c['title'] for c in open_required]
    from backend.gaming import session as gaming_session
    required = gaming_session.required_list(db, day) if open_required else []
    owed = state.get('exercise')
    extra = {'exercise': owed} if owed is not None else {}
    extra['skips'] = _skips_on_card(state)
    _say_skips(result, state)
    if owed is not None:
        result['exercise'] = _exercise_say(owed)
    if state['workday']:
        result['gaming'] = 'An Unlock gaming card is now in front of the user. Nothing is unlocked until they accept it.'
        event['title'] = 'Unlock gaming'
        event['proposal'] = {'kind': 'unlock_gaming', 'data': {
            'day': day, 'rating': today['rating'], 'done': today['done'], 'missed': today['missed'],
            'open': result['openItems'][:10], 'workEnd': state['workEnd'], 'pauseInference': True,
            'choices': lock.card_choices(db, day), 'required': required, 'stagedAt': now, 'stopAt': None,
            **extra}}
        if open_required:
            result['gaming'] += _required_note(open_required)
        return json.dumps(result), event
    result['gaming'] = 'A Start gaming card is now in front of the user. Nothing is unlocked until they accept it.'
    if open_required:
        result['gaming'] += _required_note(open_required)
    event['title'] = 'Start gaming'
    event['proposal'] = {'kind': 'start_gaming', 'data': {
        'day': day, 'pauseInference': True, 'required': required, 'stagedAt': now, 'stopAt': None,
        **extra}}
    return json.dumps(result), event


def _skips_on_card(state: dict) -> dict | None:
    """What a gaming card shows of the week's skip points."""
    s = state.get('skips')
    return {'left': s['left'], 'allowance': s['allowance']} if s else None


def _say_skips(result: dict, state: dict) -> None:
    s = state.get('skips')
    if s:
        result['skipPoints'] = (f"{s['left']} of {s['allowance']} skip points left this week: the card has a "
                                'switch that spends one to skip what this step costs. Mention it only if '
                                'they ask how to get round the cost.')


def _exercise_say(state: dict) -> str:
    """The exercise a step costs, for the model to repeat: "Squat 20, Push up 10"."""
    return ', '.join(f"{i['label']} {i['target']}" + (' (done)' if i['met'] else '') for i in state['items'])


def _required_note(required: list[dict]) -> str:
    return (' The card will not unlock until these habits, which the user marked as required before gaming,'
            ' are ticked: ' + ', '.join(c['title'] for c in required) + '. Tell them which are left.')


def set_cue(task_id: str, cue: str | None) -> None:
    import time
    db = get_db()
    cue = (cue or '').strip()[:200] or None
    if not db.execute('UPDATE daily_tasks SET cue=?, updated_at=? WHERE id=?',
                      (cue, int(time.time()), task_id)).rowcount:
        raise LookupError('Habit not found')
    db.commit()
