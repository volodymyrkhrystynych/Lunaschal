"""Skip points (backend/gaming/skips.py): a weekly allowance, set by the agent,
for buying a step of game time without its to-do, exercise or required habits."""
import json

import pytest
from ulid import ULID

from backend.coach import tools
from backend.db.connection import get_db
from backend.gaming import exercise, lock, session, skips
from backend.tests.test_gaming_session import DAY, NOW, STOP, finish, todo


@pytest.fixture(autouse=True)
def on(monkeypatch):
    from backend.coach import deliver
    monkeypatch.setattr(deliver, 'push', lambda *a, **kw: {'pushed': 0, 'errors': []})
    # The exercise stays on: a skip has to get round it too.
    lock.update_settings(get_db(), {'enabled': True, 'days': [0, 1, 2, 3, 4]})


def required_habit(title='Meditate'):
    hid = str(ULID())
    get_db().execute('INSERT INTO daily_tasks (id,title,position,created_at,updated_at,gaming_required) VALUES (?,?,0,?,?,1)',
                     (hid, title, NOW - 1000, NOW - 1000))
    get_db().commit()
    return hid


def unlock_card(db, now=NOW, **extra):
    return {'day': DAY, 'stopAt': STOP, 'stagedAt': now, 'choices': lock.status(db, now)['choices'], **extra}


# --- the week ------------------------------------------------------------------

def test_weeks_run_monday_to_sunday():
    assert skips.week_of('2026-11-11') == '2026-11-09'      # a Wednesday
    assert skips.week_of('2026-11-09') == '2026-11-09'
    assert skips.week_of('2026-11-15') == '2026-11-09'      # Sunday
    assert skips.week_of('2026-11-16') == '2026-11-16'


def test_the_allowance_starts_at_the_default():
    state = skips.state(get_db(), DAY)
    assert (state['allowance'], state['used'], state['left']) == (skips.DEFAULT_ALLOWANCE, 0, 3)
    assert lock.status(get_db(), NOW)['skips']['left'] == 3


# --- spending one ------------------------------------------------------------------

def test_a_skip_unlocks_without_the_todo_the_exercise_or_the_required_habits():
    db = get_db()
    todo('Dishes')
    required_habit()
    card = unlock_card(db)
    with pytest.raises(ValueError, match='habits before gaming'):
        lock.accept_card(db, 'unlock_gaming', card, now=NOW + 60)
    state = lock.accept_card(db, 'unlock_gaming', {**card, 'skip': True}, now=NOW + 60)
    assert state['locked'] is False and state['earnedBy'] == {'skipped': True}
    # Still an ordinary session: the stop time and the two-hour budget.
    assert state['session']['stopAt'] == STOP and state['session']['budgetMinutes'] == 120
    assert state['skips']['used'] == 1 and state['skips']['left'] == 2
    # The skipped step's exercise was not done, so its plan is not completed and its targets hold.
    assert db.execute('SELECT completed_at FROM gaming_exercise_plans WHERE step=0').fetchone()[0] is None


def test_a_skip_buys_an_hour_without_a_todo_or_the_exercise():
    db = get_db()
    lock.accept_card(db, 'unlock_gaming', {**unlock_card(db), 'skip': True}, now=NOW + 60)
    todo('Dishes')
    card = {'day': DAY, 'stagedAt': NOW + 70, 'choices': lock.status(db, NOW + 70)['choices']}
    with pytest.raises(ValueError):
        lock.accept_card(db, 'extend_gaming', card, now=NOW + 80)
    state = lock.accept_card(db, 'extend_gaming', {**card, 'skip': True}, now=NOW + 80)
    assert state['session']['budgetMinutes'] == 180
    assert state['skips']['used'] == 2
    row = db.execute('SELECT * FROM gaming_skips ORDER BY created_at DESC').fetchone()
    assert (row['step'], row['week']) == (1, '2026-11-09')
    ext = session.extensions(db, DAY)[0]
    assert (ext['source_kind'], ext['source_id'], ext['title']) == ('waived', row['id'], 'Skip point')
    # The next hour asks for a fresh exercise, as after any other hour.
    assert lock.status(db, NOW + 90)['exercise']['step'] == 2


def test_a_day_off_start_card_can_be_skipped_too():
    db = get_db()
    lock.update_settings(db, {'days': []})
    required_habit()
    state = lock.accept_card(db, 'start_gaming', {'day': DAY, 'stopAt': STOP, 'skip': True}, now=NOW + 60)
    assert state['method'] == 'start' and state['skips']['used'] == 1


def test_the_extend_route_can_spend_one(client, monkeypatch):
    monkeypatch.setattr(lock, '_now', lambda now=None: NOW + 80 if now is None else now)
    db = get_db()
    lock.accept_card(db, 'unlock_gaming', {**unlock_card(db), 'skip': True}, now=NOW + 60)
    res = client.post('/api/gaming/extend', json={'skip': True})
    assert res.status_code == 200, res.get_json()
    assert res.get_json()['session']['budgetMinutes'] == 180


def test_with_none_left_a_skip_is_refused_and_nothing_changes():
    db = get_db()
    for n in range(3):
        skips.spend(db, '2026-11-10', n, NOW - 86400)
    db.commit()
    with pytest.raises(ValueError, match='No skip points left this week'):
        lock.accept_card(db, 'unlock_gaming', {**unlock_card(db), 'skip': True}, now=NOW + 60)
    assert lock.locked(db, NOW + 60)
    assert db.execute('SELECT COUNT(*) FROM gaming_skips').fetchone()[0] == 3


def test_last_weeks_skips_do_not_count_against_this_week():
    db = get_db()
    for n in range(3):
        skips.spend(db, '2026-11-08', n, NOW - 3 * 86400)    # the Sunday before
    db.commit()
    assert skips.left(db, DAY) == 3
    assert [w['used'] for w in skips.history(db, DAY)[:2]] == [0, 3]


def test_a_skip_on_a_day_already_unlocked_spends_nothing():
    db = get_db()
    lock.accept_card(db, 'unlock_gaming', {**unlock_card(db), 'skip': True}, now=NOW + 60)
    lock.lift(db, 'review', stop_at=STOP, skip=True, now=NOW + 70)
    assert skips.state(db, DAY)['used'] == 1


# --- the agent sets the allowance -------------------------------------------------------

def test_the_agent_can_lower_it_any_time_and_raise_it_by_one_a_week():
    db = get_db()
    state = skips.set_allowance(db, DAY, 1, 'Skipped every day this week; cutting back.', NOW)
    assert (state['allowance'], state['reason']) == (1, 'Skipped every day this week; cutting back.')
    # This week started at 3, so 4 is the most it can go back up to, in any number of steps.
    skips.set_allowance(db, DAY, 4, 'They paid for every hour after all; one more.', NOW + 1)
    with pytest.raises(ValueError, match='at most 1 a week'):
        skips.set_allowance(db, DAY, 5, 'Please, they asked very nicely for one more.', NOW + 2)
    # Next week starts from 4, so 5 is allowed then.
    assert skips.set_allowance(db, '2026-11-16', 5, 'A month of paying for every hour.', NOW + 7 * 86400)['allowance'] == 5
    assert skips.allowance(db, DAY) == 4


@pytest.mark.parametrize('value, reason, error', [
    (-1, 'a long enough reason', 'from 0 to 7'),
    (8, 'a long enough reason', 'from 0 to 7'),
    (True, 'a long enough reason', 'from 0 to 7'),
    ('2', 'a long enough reason', 'from 0 to 7'),
    (2, '', 'reason'),
    (2, 'because', 'reason'),
])
def test_the_allowance_is_bounded_and_needs_a_reason(value, reason, error):
    with pytest.raises(ValueError, match=error):
        skips.set_allowance(get_db(), DAY, value, reason, NOW)


def test_a_lowered_allowance_below_what_was_used_leaves_none():
    db = get_db()
    skips.spend(db, DAY, 0, NOW)
    skips.spend(db, DAY, 1, NOW)
    db.commit()
    state = skips.set_allowance(db, DAY, 1, 'Two in one day is the pattern to stop.', NOW)
    assert (state['used'], state['left']) == (2, 0)


def test_the_chat_tool_sets_it_and_reports_refusals():
    out, event = tools.run_tool('set_gaming_skip_allowance',
                                {'perWeek': 2, 'reason': 'Three weeks of using every skip by Wednesday.'})
    assert event['ok'] and json.loads(out)['perWeek'] == 2
    out, event = tools.run_tool('set_gaming_skip_allowance', {'perWeek': 7, 'reason': 'They asked for more.'})
    assert not event['ok'] and 'at most 1' in out
    assert 'set_gaming_skip_allowance' in tools.TOOL_NAMES


def test_the_agent_sees_this_week_and_the_weeks_before():
    from backend.ai.chat import _gaming_lines
    db = get_db()
    skips.spend(db, '2026-11-03', 0, NOW - 8 * 86400)
    skips.spend(db, DAY, 0, NOW)
    db.commit()
    skips.set_allowance(db, DAY, 2, 'Fewer skips while the habit settles.', NOW)
    line = next(line for line in _gaming_lines(db, NOW) if line.startswith('Skip points'))
    assert '1 of 2 used this week, 1 left' in line
    assert 'Earlier weeks, newest first: 1/3, 0/3, 0/3, 0/3.' in line
    assert 'Fewer skips while the habit settles.' in line


def test_cards_carry_the_points_left():
    db = get_db()
    out, event = tools.end_workday({'tool': 'end_workday', 'ok': True}, NOW)
    assert event['proposal']['data']['skips'] == {'left': 3, 'allowance': 3}
    assert '3 of 3 skip points left' in json.loads(out)['skipPoints']
    skips.spend(db, DAY, 0, NOW)
    db.commit()
    message = {'metadata': json.dumps({'proposals': [{'kind': 'unlock_gaming', 'status': 'pending',
                                                      'data': event['proposal']['data']}]})}
    redrawn = session.refresh_required(db, [message], DAY)[0]
    assert json.loads(redrawn['metadata'])['proposals'][0]['data']['skips'] == {'left': 2, 'allowance': 3}


# --- one charge per step ------------------------------------------------------------

def test_two_skipped_unlocks_in_the_same_second_cost_one_point():
    # Phone and web accepting together: both see the one unlock row UNIQUE(day)
    # kept, and UNIQUE(day, step) keeps the charge to one.
    db = get_db()
    card = {**unlock_card(db), 'skip': True}
    lock.accept_card(db, 'unlock_gaming', card, now=NOW + 60)
    lock.lift(db, 'review', stop_at=STOP, skip=True, now=NOW + 60)
    skips.spend(db, DAY, 0, NOW + 60)
    db.commit()
    assert skips.state(db, DAY)['used'] == 1


def test_a_step_already_charged_is_not_charged_again():
    db = get_db()
    first, charged = skips.spend(db, DAY, 3, NOW)
    assert charged
    assert skips.spend(db, DAY, 3, NOW + 1) == (first, False)
    db.commit()
    assert skips.state(db, DAY)['used'] == 1


def test_an_hour_bought_twice_at_once_is_refused_the_second_time(monkeypatch):
    db = get_db()
    lock.accept_card(db, 'unlock_gaming', {**unlock_card(db), 'skip': True}, now=NOW + 60)
    # The other accept's charge for hour 1 landed first.
    skips.spend(db, DAY, 1, NOW + 70)
    db.commit()
    with pytest.raises(ValueError, match='just bought'):
        lock.extend(db, None, NOW + 80, skip=True)
    assert session.extensions(db, DAY) == []
    assert skips.state(db, DAY)['used'] == 2


def test_the_index_survives_a_database_that_already_holds_a_duplicate():
    from backend.db.connection import _ensure_gaming_skip_steps
    db = get_db()
    db.execute('DROP INDEX idx_gaming_skips_step')
    for n in range(2):
        db.execute("INSERT INTO gaming_skips (id,day,week,step,created_at) VALUES (?,?,?,0,?)",
                   (str(ULID()), DAY, skips.week_of(DAY), NOW + n))
    db.commit()
    _ensure_gaming_skip_steps(db)
    assert skips.state(db, DAY)['used'] == 1
    with pytest.raises(Exception):
        db.execute("INSERT INTO gaming_skips (id,day,week,step,created_at) VALUES (?,?,?,0,?)",
                   (str(ULID()), DAY, skips.week_of(DAY), NOW))
    db.rollback()


# --- a skip that would buy nothing ------------------------------------------------------

def test_a_skipped_unlock_card_on_a_day_already_unlocked_is_a_no_op_even_with_none_left():
    db = get_db()
    card = {**unlock_card(db), 'skip': True}
    lock.accept_card(db, 'unlock_gaming', card, now=NOW + 60)
    skips.set_allowance(db, DAY, 0, 'No more skips this week after today.', NOW + 61)
    state = lock.accept_card(db, 'unlock_gaming', card, now=NOW + 70)
    assert state['locked'] is False and state['earnedBy'] == {'skipped': True}
    assert skips.state(db, DAY)['used'] == 1


# --- a step paid for as it stands ---------------------------------------------------------

def _do_the_exercise(db, now):
    state = lock.status(db, now)['exercise']
    for item in state['items']:
        lock.log_exercise(db, item['name'], item['target'], step=state['step'], now=now)
    assert lock.status(db, now)['exercise']['met']


def test_reps_logged_on_the_card_then_a_skip_pays_the_ordinary_way():
    db = get_db()
    tid = todo('Dishes')
    card = {**unlock_card(db, NOW + 10), 'skip': True}
    finish(tid, at=NOW + 30)
    _do_the_exercise(db, NOW + 40)
    state = lock.accept_card(db, 'unlock_gaming', card, now=NOW + 60)
    # No point spent, the to-do is what bought it, and the reps completed the plan.
    assert state['skips']['used'] == 0
    assert state['earnedBy']['id'] == tid
    assert db.execute('SELECT completed_at FROM gaming_exercise_plans WHERE step=0').fetchone()[0] is not None


def test_an_hour_already_paid_for_spends_no_point():
    db = get_db()
    lock.accept_card(db, 'unlock_gaming', {**unlock_card(db), 'skip': True}, now=NOW + 60)
    tid = todo('Dishes')
    card = {'day': DAY, 'stagedAt': NOW + 70, 'choices': lock.status(db, NOW + 70)['choices']}
    finish(tid, at=NOW + 75)
    _do_the_exercise(db, NOW + 78)
    state = lock.accept_card(db, 'extend_gaming', {**card, 'skip': True}, now=NOW + 80)
    assert state['skips']['used'] == 1      # only the unlock's
    ext = session.extensions(db, DAY)[0]
    assert (ext['source_kind'], ext['source_id']) == ('todo', tid)


def test_reps_short_of_the_target_still_need_the_point():
    db = get_db()
    state = lock.status(db, NOW)['exercise']
    item = state['items'][0]
    lock.log_exercise(db, item['name'], 1, step=0, now=NOW + 30)
    state = lock.accept_card(db, 'unlock_gaming', {**unlock_card(db, NOW + 40), 'skip': True}, now=NOW + 60)
    assert state['skips']['used'] == 1
    # The set the card logged is a real workout set and stays in the log.
    assert db.execute('SELECT COUNT(*) FROM gaming_exercise_sets').fetchone()[0] == 1
