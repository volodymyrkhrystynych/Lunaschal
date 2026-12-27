"""The exercise every step of game time costs (backend/gaming/exercise.py and
its use in lock.py, the enforcer and the chat cards)."""
import json

import pytest
from ulid import ULID

from backend.coach import tools
from backend.db.connection import get_db
from backend.gaming import enforcer, exercise, library, lock, session
from backend.tests.test_gaming_session import DAY, NOW, STOP, finish, todo


@pytest.fixture(autouse=True)
def on(monkeypatch):
    from backend.coach import deliver
    monkeypatch.setattr(deliver, 'push', lambda *a, **kw: {'pushed': 0, 'errors': []})
    lock.update_settings(get_db(), {'enabled': True, 'days': [0, 1, 2, 3, 4]})


def log(name, reps, at, *, location='lifting_home', weight=None, day=DAY, sets=1):
    """Log `sets` sets of `reps` at unix time `at`, the way a quick entry does."""
    db = get_db()
    sid, eid = str(ULID()), str(ULID())
    db.execute("INSERT INTO workout_sessions (id,date,location_type,parse_status,created_at,updated_at)"
               " VALUES (?,?,?,'done',?,?)", (sid, day, location, at, at))
    db.execute('INSERT INTO workout_exercises (id,session_id,name_raw,name_canonical,position,logged_at)'
               ' VALUES (?,?,?,?,0,?)', (eid, sid, name, name, at))
    for order in range(sets):
        db.execute('INSERT INTO workout_sets (id,exercise_id,weight,reps,set_order) VALUES (?,?,?,?,?)',
                   (str(ULID.from_timestamp(float(at))), eid, weight, reps, order))
    db.commit()


def do_plan(db, day=DAY, step=0, since=None, at=None):
    """Log exactly what a step's plan asks, at `at`."""
    state = exercise.progress(db, day, step, since if since is not None else NOW - 3600, NOW)
    for item in state['items']:
        log(item['name'], item['target'], at or NOW + 10)
    return state


def names(plan_row):
    return [i['name'] for i in json.loads(plan_row['items'])]


# --- the plan --------------------------------------------------------------------

def test_a_plan_is_three_different_exercises_and_stable_once_made():
    db = get_db()
    first = exercise.plan(db, DAY, 0, NOW)
    assert len(set(names(first))) == exercise.EXERCISES == 3
    assert exercise.plan(db, DAY, 0, NOW + 999) == first
    assert db.execute('SELECT COUNT(*) FROM gaming_exercise_plans').fetchone()[0] == 1


def test_consecutive_plans_never_share_an_exercise_even_across_days():
    db = get_db()
    seen = []
    for day, step in [('2026-11-09', 0), ('2026-11-09', 1), ('2026-11-09', 2), ('2026-11-10', 0),
                      ('2026-11-10', 1), ('2026-11-11', 0), ('2026-11-11', 1), ('2026-11-11', 2)]:
        seen.append(set(names(exercise.plan(db, day, step, NOW))))
    for before, after in zip(seen, seen[1:]):
        assert not before & after


def test_the_pool_is_the_library_and_history_only_sets_where_it_starts():
    log('wall sit', 40, NOW - 86400 * 2, sets=1)                 # not in the library: never asked for
    log('dumbbell bicep curl', 10, NOW - 86400 * 2, weight=20)   # weighted moves count: that is how they are logged
    log('bicep curl', 30, NOW - 86400 * 2, location='goodlife_alone')    # the gym is not "at home"
    found = exercise.pool(get_db(), DAY)
    assert set(found) == {e.name for e in library.ENTRIES}
    assert found['bicep curl'] == max(exercise.MIN_TARGET, round(10 * exercise.START_FRACTION))
    assert found['push up'] == library.find('push up').start       # no history: the library's own number


def test_history_sets_the_starting_target_from_the_usual_session():
    for reps in (30, 40, 50):
        log('squat', reps, NOW - 86400 * 3, day='2026-11-08')
    assert exercise.pool(get_db(), DAY)['goblet squat'] == round(40 * exercise.START_FRACTION)


def test_a_plan_takes_one_exercise_per_muscle_group_while_it_can():
    db = get_db()
    for step in range(6):
        groups = [library.find(n).group for n in names(exercise.plan(db, DAY, step, NOW))]
        assert len(set(groups)) == 3


def test_a_target_ticks_up_only_after_a_completed_plan():
    db = get_db()
    start = exercise.pool(db, '2026-11-10')['goblet squat']
    db.execute('INSERT INTO gaming_exercise_plans (id,day,step,items,created_at,completed_at) VALUES (?,?,?,?,?,?)',
               (str(ULID()), '2026-11-10', 0, json.dumps([{'name': 'squat', 'target': 20}]), NOW, None))
    db.commit()
    assert exercise._target(exercise._before(db, DAY, 0), 'squat', start) == 20          # missed: held
    db.execute('UPDATE gaming_exercise_plans SET completed_at=?', (NOW,))
    assert exercise._target(exercise._before(db, DAY, 0), 'squat', start) == 21          # done: +1 rep at least
    db.execute('UPDATE gaming_exercise_plans SET items=?', (json.dumps([{'name': 'squat', 'target': 100}]),))
    assert exercise._target(exercise._before(db, DAY, 0), 'squat', start) == 103


def test_a_completed_step_raises_the_target_for_the_next_step_of_the_same_day():
    db = get_db()
    db.execute('INSERT INTO gaming_exercise_plans (id,day,step,items,created_at,completed_at) VALUES (?,?,?,?,?,?)',
               (str(ULID()), DAY, 0, json.dumps([{'name': 'squat', 'target': 20}]), NOW, NOW))
    db.commit()
    # A completed earlier step raises it even on the same day; nothing is before step 0.
    assert exercise._target(exercise._before(db, DAY, 1), 'squat', 5) == 21
    assert exercise._target(exercise._before(db, DAY, 0), 'squat', 5) == 5


# --- counting --------------------------------------------------------------------

def test_reps_count_from_the_window_and_by_the_set_not_the_exercise_row():
    db = get_db()
    log('squat', 10, NOW - 600)                        # before the window
    assert exercise.reps_since(db, 'squat', NOW) == 0
    log('squat', 7, NOW + 5)
    assert exercise.reps_since(db, 'squat', NOW) == 7
    # An exercise row reused later in the same session remembers only its newest set.
    eid = db.execute("SELECT id FROM workout_exercises WHERE name_canonical='squat' ORDER BY logged_at LIMIT 1"
                     ).fetchone()['id']
    db.execute('UPDATE workout_exercises SET logged_at=? WHERE id=?', (NOW + 500, eid))
    db.commit()
    assert exercise.reps_since(db, 'squat', NOW) == 7


# --- the gate --------------------------------------------------------------------

def test_the_unlock_waits_for_the_exercise_then_goes_through():
    db = get_db()
    state = lock.status(db, NOW)['exercise']
    assert state['step'] == 0 and not state['met'] and len(state['items']) == 3
    with pytest.raises(ValueError, match='Do these exercises first'):
        lock.lift(db, 'review', stop_at=STOP, now=NOW)
    do_plan(db, since=NOW - 3600)
    assert lock.status(db, NOW + 20)['exercise']['met']
    lock.lift(db, 'review', stop_at=STOP, now=NOW + 20)
    assert db.execute('SELECT completed_at FROM gaming_exercise_plans WHERE step=0').fetchone()[0] is not None


def test_a_partial_set_does_not_count_and_the_refusal_says_what_is_left():
    db = get_db()
    first = exercise.progress(db, DAY, 0, NOW - 60, NOW)['items'][0]
    log(first['name'], exercise.needed(first['target']) - 1, NOW + 5)
    with pytest.raises(ValueError, match=f"{first['label']}: 1 more"):
        lock.lift(db, 'review', stop_at=STOP, now=NOW + 20)


# --- 80% counts, more is better ----------------------------------------------------

@pytest.mark.parametrize('target, need', [(10, 8), (12, 10), (5, 4), (1, 1), (20, 16), (13, 11)])
def test_eighty_percent_of_a_target_counts(target, need):
    assert exercise.needed(target) == need


def test_eighty_percent_of_every_item_unlocks():
    db = get_db()
    for item in exercise.progress(db, DAY, 0, NOW - 3600, NOW)['items']:
        log(item['name'], exercise.needed(item['target']), NOW + 5)
    state = lock.status(db, NOW + 20)['exercise']
    assert state['met'] and all(i['done'] < i['target'] or i['target'] <= 4 for i in state['items'])
    lock.lift(db, 'review', stop_at=STOP, now=NOW + 20)


def _complete_step_zero(db, reps_for):
    """Log reps_for(target) of every step-0 item, unlock, and return the plan's items."""
    for item in exercise.progress(db, DAY, 0, NOW - 3600, NOW)['items']:
        log(item['name'], reps_for(item['target']), NOW + 5)
    lock.lift(db, 'review', stop_at=STOP, now=NOW + 20)
    return json.loads(db.execute('SELECT items FROM gaming_exercise_plans WHERE step=0').fetchone()['items'])


def test_completion_records_what_was_done():
    items = _complete_step_zero(get_db(), lambda t: t + 3)
    assert all(i['done'] == i['target'] + 3 for i in items)


def test_a_plan_done_short_of_the_full_target_holds_it():
    db = get_db()
    items = _complete_step_zero(db, exercise.needed)
    plans = exercise._before(db, '2026-11-12', 0)
    for item in items:
        if exercise.needed(item['target']) < item['target']:
            assert exercise._target(plans, item['name'], None) == item['target']


def test_doing_more_starts_the_next_target_from_what_was_done_capped():
    db = get_db()
    items = _complete_step_zero(db, lambda t: t + 2)
    plans = exercise._before(db, '2026-11-12', 0)
    for item in items:
        base = item['target'] + 2
        assert exercise._target(plans, item['name'], None) == base + max(1, round(base * exercise.PROGRESSION))
    # A typo of 500 reps is held to OVERSHOOT_CAP times the target.
    plan = {'completed_at': NOW, 'items': json.dumps([{'name': 'push up', 'target': 10, 'done': 500}])}
    assert exercise._target([plan], 'push up', None) == 15 + max(1, round(15 * exercise.PROGRESSION))


# --- logging from the card ---------------------------------------------------------

def card_state(db, at=NOW + 5):
    return lock.status(db, at)['exercise']


def test_the_card_logs_a_real_workout_set_and_counts_it():
    db = get_db()
    item = card_state(db)['items'][0]
    state = lock.log_exercise(db, item['name'], item['target'], now=NOW + 5)
    after = next(i for i in state['items'] if i['name'] == item['name'])
    assert after['met'] and after['done'] == item['target'] and after['logged'] == item['target']
    row = db.execute('SELECT e.name_canonical, s.reps, w.location_type FROM workout_sets s'
                     ' JOIN workout_exercises e ON e.id = s.exercise_id'
                     ' JOIN workout_sessions w ON w.id = e.session_id').fetchone()
    assert (row['name_canonical'], row['reps'], row['location_type']) == (item['name'], item['target'], 'unassigned')


def test_typing_reps_replaces_what_the_card_logged_and_zero_takes_it_back():
    db = get_db()
    item = card_state(db)['items'][0]
    lock.log_exercise(db, item['name'], 3, now=NOW + 5)
    state = lock.log_exercise(db, item['name'], item['target'] + 4, now=NOW + 6)
    after = next(i for i in state['items'] if i['name'] == item['name'])
    assert after['done'] == item['target'] + 4
    assert db.execute('SELECT COUNT(*) FROM workout_sets').fetchone()[0] == 1
    state = lock.log_exercise(db, item['name'], 0, now=NOW + 7)
    after = next(i for i in state['items'] if i['name'] == item['name'])
    assert after['done'] == 0 and after['logged'] is None and not after['met']
    # The card's session went with its last set.
    assert db.execute('SELECT COUNT(*) FROM workout_sessions').fetchone()[0] == 0


def test_a_tick_on_top_of_the_workout_log_lands_on_the_target_and_does_not_inflate_it():
    """12 in the workout log, target 20: the clients tick by sending only the
    missing 8 (`tickReps` / `exerciseTickReps`), so done is 20, not 32, and
    the next target is the usual step up from 20."""
    db = get_db()
    items = card_state(db)['items']
    for item in items:
        from_log = exercise.needed(item['target']) - 1
        if from_log > 0:
            log(item['name'], from_log, NOW + 4)
        now = next(i for i in card_state(db)['items'] if i['name'] == item['name'])
        assert not now['met']
        # What both clients' box sends: logged + (target - done).
        tick = (now['logged'] or 0) + max(0, now['target'] - now['done'])
        state = lock.log_exercise(db, item['name'], tick, now=NOW + 5)
        after = next(i for i in state['items'] if i['name'] == item['name'])
        assert after['met'] and after['done'] == item['target']
    lock.lift(db, 'review', stop_at=STOP, now=NOW + 20)
    plan = json.loads(db.execute('SELECT items FROM gaming_exercise_plans WHERE step=0').fetchone()['items'])
    plans = exercise._before(db, '2026-11-12', 0)
    for item in plan:
        assert item['done'] == item['target']
        assert exercise._target(plans, item['name'], None) == \
            item['target'] + max(1, round(item['target'] * exercise.PROGRESSION))


def test_unticking_spares_sets_logged_in_the_workout_log():
    db = get_db()
    item = card_state(db)['items'][0]
    log(item['name'], 2, NOW + 4)
    lock.log_exercise(db, item['name'], item['target'], now=NOW + 5)
    state = lock.log_exercise(db, item['name'], 0, now=NOW + 6)
    after = next(i for i in state['items'] if i['name'] == item['name'])
    assert after['done'] == 2
    assert db.execute('SELECT COUNT(*) FROM workout_sets').fetchone()[0] == 1


def test_unticking_keeps_a_shared_session_and_drops_only_its_line():
    from backend.lifestyle import capture
    from backend.lifestyle.quick_entry import parse_entry
    db = get_db()
    capture.store_entry(db, parse_entry('lunges 10'), 'lunges 10', NOW + 1, NOW + 1)
    item = card_state(db)['items'][0]
    lock.log_exercise(db, item['name'], 7, now=NOW + 5)
    session_row = db.execute('SELECT raw_text FROM workout_sessions').fetchone()
    assert session_row['raw_text'].endswith(f"{item['label'].lower()} 7")
    lock.log_exercise(db, item['name'], 0, now=NOW + 6)
    assert db.execute('SELECT raw_text FROM workout_sessions').fetchone()['raw_text'] == 'lunges 10'


def test_the_card_can_only_log_the_next_steps_items():
    db = get_db()
    with pytest.raises(ValueError, match='not part of'):
        lock.log_exercise(db, 'not an exercise', 5, now=NOW + 5)
    item = card_state(db)['items'][0]
    with pytest.raises(ValueError, match='earlier step'):
        lock.log_exercise(db, item['name'], 5, step=3, now=NOW + 5)
    for bad in (-1, 1001, 2.5, True, '5', None):
        with pytest.raises(ValueError, match='reps'):
            lock.log_exercise(db, item['name'], bad, now=NOW + 5)


def test_the_route_logs_and_unticks(client, monkeypatch):
    monkeypatch.setattr(lock, '_now', lambda now=None: NOW + 5 if now is None else now)
    db = get_db()
    item = card_state(db)['items'][0]
    res = client.put('/api/gaming/exercise', json={'name': item['name'], 'reps': item['target'], 'step': 0})
    assert res.status_code == 200, res.get_json()
    assert next(i for i in res.get_json()['items'] if i['name'] == item['name'])['met']
    res = client.put('/api/gaming/exercise', json={'name': item['name'], 'reps': 0})
    assert not next(i for i in res.get_json()['items'] if i['name'] == item['name'])['met']
    assert client.put('/api/gaming/exercise', json={'reps': 3}).status_code == 400


def test_every_extra_hour_costs_a_fresh_exercise_that_differs_from_the_last():
    db = get_db()
    do_plan(db)
    lock.lift(db, 'review', stop_at=STOP, now=NOW + 20)
    chore = todo('Dishes')
    finish(chore, at=NOW + 60)
    with pytest.raises(ValueError, match='Do these exercises first'):
        lock.extend(db, {'kind': 'todo', 'id': chore, 'title': 'Dishes'}, NOW + 70)
    step_one = lock.status(db, NOW + 70)['exercise']
    assert step_one['step'] == 1
    assert not {i['name'] for i in step_one['items']} & {
        i['name'] for i in json.loads(db.execute('SELECT items FROM gaming_exercise_plans WHERE step=0'
                                                 ).fetchone()['items'])}
    # What was done for the unlock cannot be reused for the hour: only sets after it count.
    assert all(i['done'] == 0 for i in step_one['items'])
    for item in step_one['items']:
        log(item['name'], item['target'], NOW + 100)
    lock.extend(db, {'kind': 'todo', 'id': chore, 'title': 'Dishes'}, NOW + 120)
    assert len(session.extensions(db, DAY)) == 1
    assert lock.status(db, NOW + 130)['exercise']['step'] == 2


def test_an_hour_with_no_todo_open_still_needs_the_exercise():
    db = get_db()
    do_plan(db)
    lock.lift(db, 'review', stop_at=STOP, now=NOW + 20)
    assert lock.next_choices(db, DAY, lock.unlock_row(db, DAY)) == []
    with pytest.raises(ValueError, match='Do these exercises first'):
        lock.extend(db, {'waived': True}, NOW + 30)
    card = enforcer.extend_card(db, DAY, NOW + 30)
    assert card['data']['choices'] == [] and card['data']['exercise']['step'] == 1
    assert 'Do the exercise' in enforcer._cost_line(card)
    do_plan(db, step=1, since=NOW + 20, at=NOW + 40)
    assert enforcer.extend_card(db, DAY, NOW + 50) is None       # nothing left to ask: the hour is granted
    assert enforcer._offer_more(db, DAY, NOW + 50) == (None, True)


def test_switching_it_off_removes_the_requirement_everywhere():
    db = get_db()
    lock.update_settings(db, {'exercise': False})
    assert lock.status(db, NOW)['exercise'] is None
    lock.lift(db, 'review', stop_at=STOP, now=NOW)
    assert db.execute('SELECT COUNT(*) FROM gaming_exercise_plans').fetchone()[0] == 0
    assert lock.settings(db)['exercise'] is False


def test_the_override_goes_round_it():
    db = get_db()
    lock.lift(db, 'override', reason='something came up today', now=NOW)
    assert not lock.locked(db, NOW)
    assert lock.status(db, NOW)['exercise'] is None


def test_a_day_off_start_card_needs_it_too():
    db = get_db()
    saturday = '2026-11-14'
    from datetime import datetime
    at = int(datetime(2026, 11, 14, 18).timestamp())
    with pytest.raises(ValueError, match='Do these exercises first'):
        lock.lift(db, 'start', stop_at=STOP, now=at)
    for item in exercise.progress(db, saturday, 0, at - 3600, at)['items']:
        log(item['name'], item['target'], at + 5, day=saturday)
    lock.lift(db, 'start', stop_at=STOP, now=at + 10)
    assert not lock.locked(db, at + 10)


# --- the cards -------------------------------------------------------------------

def test_a_pending_card_is_redrawn_with_the_exercise_as_it_stands():
    db = get_db()
    messages = [{'metadata': json.dumps({'proposals': [
        {'kind': 'unlock_gaming', 'status': 'pending', 'data': {'day': DAY, 'choices': []}}]})}]
    card = json.loads(session.refresh_required(db, messages, DAY)[0]['metadata'])['proposals'][0]
    assert card['data']['exercise']['step'] == 0 and not card['data']['exercise']['met']
    lock.update_settings(db, {'exercise': False})
    card = json.loads(session.refresh_required(db, messages, DAY)[0]['metadata'])['proposals'][0]
    assert 'exercise' not in card['data']


def test_the_unlock_card_the_chat_stages_carries_the_exercise():
    result, event = tools.end_workday({}, now=NOW)
    card = event['proposal']
    assert card['kind'] == 'unlock_gaming'
    assert len(card['data']['exercise']['items']) == 3
    assert json.loads(result)['exercise']
    assert 'exercise' in tools.answer_note([{'kind': 'unlock_gaming', 'data': card['data']}])


def test_an_extend_card_with_no_todo_open_is_staged_for_the_exercise_not_granted():
    db = get_db()
    do_plan(db)
    lock.lift(db, 'review', stop_at=STOP, now=NOW + 20)
    result, event = tools.end_workday({}, now=NOW + 30)
    assert event['proposal']['kind'] == 'extend_gaming'
    assert event['proposal']['data']['choices'] == []
    assert len(session.extensions(db, DAY)) == 0


# --- only a step that can be bought has a plan --------------------------------------

def test_reading_a_card_when_nothing_more_can_be_bought_stores_no_plan():
    db = get_db()
    do_plan(db)
    lock.lift(db, 'review', stop_at=STOP, now=NOW + 20)
    lock.update_settings(db, {'enabled': False})
    messages = [{'metadata': json.dumps({'proposals': [
        {'kind': 'extend_gaming', 'status': 'pending', 'data': {'day': DAY, 'choices': []}}]})}]
    before = db.execute('SELECT COUNT(*) FROM gaming_exercise_plans').fetchone()[0]
    card = json.loads(session.refresh_required(db, messages, DAY)[0]['metadata'])['proposals'][0]
    assert 'exercise' not in card['data']
    assert db.execute('SELECT COUNT(*) FROM gaming_exercise_plans').fetchone()[0] == before


def test_every_item_carries_the_guide_for_its_diagram():
    state = exercise.progress(get_db(), DAY, 0, NOW - 60, NOW)
    for item in state['items']:
        assert item['guide']['label'] == item['label']
        assert len(item['guide']['frames']) == 2 and item['guide']['cues']


# --- what the log folded, and what the plan remembers ----------------------------------

def test_a_set_logged_under_a_name_the_log_folded_onto_a_gym_lift_still_ticks():
    db = get_db()
    log('back squat', 9, NOW + 5)                    # "squats 9" folded onto the gym name
    assert exercise.reps_since(db, 'goblet squat', NOW) == 9
    log('dumbbell hammer curl', 7, NOW + 6)
    assert exercise.reps_since(db, 'hammer curl', NOW) == 7
    assert exercise.reps_since(db, 'bicep curl', NOW) == 0       # not credited twice


def test_a_plan_made_before_the_library_still_rotates_and_raises_its_targets():
    db = get_db()
    old = json.dumps([{'name': 'squat', 'target': 20}, {'name': 'lunge', 'target': 16},
                      {'name': 'calf raise', 'target': 12}])
    db.execute('INSERT INTO gaming_exercise_plans (id,day,step,items,created_at,completed_at) VALUES (?,?,?,?,?,?)',
               (str(ULID()), '2026-11-10', 0, old, NOW, NOW))
    db.commit()
    items = {i['name']: i['target'] for i in json.loads(exercise.plan(db, DAY, 0, NOW)['items'])}
    assert not set(items) & {'goblet squat', 'reverse lunge', 'calf raise'}      # no repeat of the old set
    items = exercise._target(exercise._before(db, DAY, 0), 'goblet squat', 12)
    assert items == 21                                                           # 'squat' 20, done: +1


# --- related exercises move together ----------------------------------------------------

def test_an_exercise_never_logged_starts_where_its_family_says():
    for reps in (30, 30, 30):
        log('bicep curl', reps, NOW - 86400 * 3, day='2026-11-08')
    found = exercise.pool(get_db(), DAY)
    curls = round(30 * exercise.START_FRACTION)                     # 18, against the library's 12
    assert found['bicep curl'] == curls
    assert found['hammer curl'] == round(library.find('hammer curl').start * curls / library.find('bicep curl').start)
    assert found['hammer curl'] > library.find('hammer curl').start
    assert found['calf raise'] == library.find('calf raise').start            # no family: untouched


def test_a_sibling_with_its_own_history_keeps_it():
    log('bicep curl', 30, NOW - 86400 * 3, day='2026-11-08')
    log('hammer curl', 10, NOW - 86400 * 3, day='2026-11-08')
    assert exercise.pool(get_db(), DAY)['hammer curl'] == max(exercise.MIN_TARGET, round(10 * exercise.START_FRACTION))


def test_creeping_up_on_one_curl_pulls_the_other_up_by_the_same_percentage():
    db = get_db()
    base = exercise.pool(db, DAY)
    plans = [{'items': json.dumps([{'name': 'bicep curl', 'target': 100}]), 'completed_at': NOW}]
    # Bicep curl has gone from its start to (100 + 3) x; the hammer curl follows by that ratio.
    moved = exercise._target(plans, 'bicep curl', None) / base['bicep curl']
    entry = library.find('hammer curl')
    assert exercise._follow(entry, base, plans) == pytest.approx(min(moved, exercise.FAMILY_CAP))
    assert exercise._follow(library.find('calf raise'), base, plans) == 1.0       # no family
    assert exercise._follow(entry, base, []) == 1.0                                # nothing asked yet


def test_a_family_follows_a_small_climb_in_proportion_and_never_drops():
    db = get_db()
    base = exercise.pool(db, DAY)
    start = base['bicep curl']
    plans = [{'items': json.dumps([{'name': 'bicep curl', 'target': start}]), 'completed_at': NOW}]
    factor = exercise._follow(library.find('hammer curl'), base, plans)
    assert factor == pytest.approx((start + max(1, round(start * exercise.PROGRESSION))) / start)
    held = [{'items': json.dumps([{'name': 'bicep curl', 'target': start}]), 'completed_at': None}]
    assert exercise._follow(library.find('hammer curl'), base, held) == 1.0      # a missed plan raises nothing


def test_a_plan_asks_for_the_followed_target_not_the_bare_start():
    db = get_db()
    base = exercise.pool(db, DAY)
    db.execute('INSERT INTO gaming_exercise_plans (id,day,step,items,created_at,completed_at) VALUES (?,?,?,?,?,?)',
               (str(ULID()), '2026-11-10', 0,
                json.dumps([{'name': 'bicep curl', 'target': base['bicep curl'] * 2}]), NOW, NOW))
    db.commit()
    for step in range(1, 12):
        plan_items = {i['name']: i['target'] for i in json.loads(exercise.plan(db, '2026-11-12', step, NOW)['items'])}
        if 'hammer curl' in plan_items:
            assert plan_items['hammer curl'] > base['hammer curl']
            return
    pytest.fail('a hammer curl never came up in a dozen plans')


# --- the boundaries of "an hour can be bought" ----------------------------------------------

def test_with_the_stop_time_first_nothing_more_can_be_bought_and_no_plan_is_stored():
    from datetime import datetime
    db = get_db()
    do_plan(db)
    lock.lift(db, 'review', stop_at=STOP, now=NOW + 20)
    row = lock.unlock_row(db, DAY)
    assert lock.exercise_state(db, DAY, row, NOW + 30) is not None          # an hour is still buyable
    plans = db.execute('SELECT COUNT(*) FROM gaming_exercise_plans').fetchone()[0]
    past_stop = int(datetime(2026, 11, 12, 4, 30).timestamp())             # the 4am day has ended
    assert lock.exercise_state(db, DAY, row, past_stop) is None
    assert db.execute('SELECT COUNT(*) FROM gaming_exercise_plans').fetchone()[0] == plans
