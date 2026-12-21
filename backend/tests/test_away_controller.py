"""The away profile's state machine, with a fake desktop, a fake router and a
scripted phone — no hyprctl, no llama-server, no clock."""
from contextlib import contextmanager

import pytest

from backend.away import controller, profile
from backend.away.desktop import DesktopError
from backend.away.presence import Presence
from backend.db.connection import get_db

T0 = 1_800_000_000
MIN = 60


class FakeDesktop:
    """Windows keyed by app name; `close` removes them, `reopen` restores them."""

    available = True

    def __init__(self, open_apps=('discord', 'steam')):
        self.open = {name: {'name': name, 'workspace': i + 8, 'launch': [name]}
                     for i, name in enumerate(open_apps)}
        self.closed_calls, self.reopen_calls = [], []
        self.refuse: set[str] = set()      # apps that will not come back

    def snapshot(self):
        return [dict(w) for w in self.open.values()]

    def close(self, snapshot):
        self.closed_calls.append([e['name'] for e in snapshot])
        for e in snapshot:
            self.open.pop(e['name'], None)

    def reopen(self, snapshot):
        self.reopen_calls.append([e['name'] for e in snapshot])
        failed = []
        for e in snapshot:
            if e['name'] in self.open:
                continue                    # already running: success, no duplicate
            if e['name'] in self.refuse:
                failed.append(e)
            else:
                self.open[e['name']] = e
        return failed


class Rig:
    def __init__(self, model='qwen4'):
        self.db = get_db()
        self.desktop = FakeDesktop()
        self.model = model
        self.switches, self.loads = [], []
        self.listed = {'qwen36', 'qwen4', 'qwen4-away'}
        self.load_error = None
        self.seen = Presence('home', 'test')
        self.quiet = True
        self.idle = True
        self.holds, self.held = [], False
        self.hold_error = None
        profile.update_settings(self.db, {'enabled': True, 'awayModel': 'qwen4-away', 'afterMinutes': 20})

    def get_model(self):
        return self.model

    @contextmanager
    def hold(self, label):
        if self.hold_error:
            raise self.hold_error
        self.holds.append(label)
        self.held = True
        try:
            yield
        finally:
            self.held = False

    def switch(self, alias):
        assert self.held, 'the model is only ever swapped with the GPU lane held'
        previous, self.model = self.model, alias
        self.switches.append(alias)
        return previous

    def check(self, alias):
        if alias not in self.listed:
            raise RuntimeError(f'llama-server has no preset called {alias}')

    def load(self, alias):
        self.loads.append(alias)
        if self.load_error:
            raise RuntimeError(self.load_error)

    def tick(self, now):
        return controller.tick(self.db, now, desktop=self.desktop, switch_model=self.switch,
                               get_model=self.get_model, read_presence=lambda db, n: self.seen,
                               check_model=self.check, load_model=self.load, is_quiet=lambda: self.quiet, is_idle=lambda: self.idle,
                               hold_gpu=self.hold)

    def away(self, reason='left'):
        self.seen = Presence('away', reason)

    def home(self):
        self.seen = Presence('home', 'back')


@pytest.fixture
def rig():
    return Rig()


def test_switched_off_does_nothing_even_when_away(rig):
    profile.update_settings(rig.db, {'enabled': False})
    rig.away()
    assert rig.tick(T0 + 99 * MIN)['action'] == 'none'
    assert rig.desktop.closed_calls == [] and rig.switches == []


def test_away_for_less_than_the_delay_changes_nothing(rig):
    rig.away()
    assert rig.tick(T0)['action'] == 'none'
    assert rig.tick(T0 + 19 * MIN)['action'] == 'none'
    assert rig.desktop.open.keys() == {'discord', 'steam'} and rig.model == 'qwen4'


def test_away_long_enough_closes_the_apps_and_swaps_the_model(rig):
    rig.away()
    rig.tick(T0)
    result = rig.tick(T0 + 20 * MIN)
    assert result['action'] == 'went_away' and result['applied'] == 'away'
    assert rig.desktop.open == {}
    assert rig.model == 'qwen4-away'
    st = profile.state(rig.db)
    assert st['home_model'] == 'qwen4'
    assert {e['name'] for e in st['snapshot']} == {'discord', 'steam'}


def test_a_blip_home_restarts_the_wait(rig):
    """Standing at the edge of the radius must not accumulate minutes away."""
    rig.away()
    rig.tick(T0)
    rig.home()
    rig.tick(T0 + 15 * MIN)
    rig.away()
    assert rig.tick(T0 + 25 * MIN)['action'] == 'none'
    assert rig.tick(T0 + 44 * MIN)['action'] == 'none'
    assert rig.tick(T0 + 45 * MIN)['action'] == 'went_away'


def test_unknown_presence_holds_whatever_profile_it_is_in(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    rig.seen = Presence('unknown', 'no signal')
    assert rig.tick(T0 + 5 * 3600)['action'] == 'none'
    assert profile.state(rig.db)['applied'] == 'away'
    assert rig.desktop.reopen_calls == []


def test_unknown_while_home_never_starts_the_wait(rig):
    rig.seen = Presence('unknown', 'no signal')
    rig.tick(T0)
    rig.tick(T0 + 99 * MIN)
    assert profile.state(rig.db)['pending_since'] is None
    assert rig.desktop.closed_calls == []


def test_coming_home_restores_the_model_and_reopens_everything(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    rig.home()
    result = rig.tick(T0 + 3 * 3600)
    assert result['action'] == 'went_home' and result['errors'] == []
    assert rig.model == 'qwen4'
    assert rig.desktop.open.keys() == {'discord', 'steam'}
    st = profile.state(rig.db)
    assert st['applied'] == 'home' and st['snapshot'] == [] and st['home_model'] is None


def test_a_model_the_user_chose_while_away_is_left_alone(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    rig.model = 'qwen36'                       # picked in Settings meanwhile
    rig.home()
    rig.tick(T0 + 3600)
    assert rig.model == 'qwen36'


def test_an_app_the_user_reopened_is_not_launched_twice(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    rig.desktop.open['discord'] = {'name': 'discord', 'workspace': 1, 'launch': ['discord']}
    rig.home()
    rig.tick(T0 + 3600)
    assert rig.desktop.open['discord']['workspace'] == 1


def test_an_app_that_will_not_come_back_is_retried_then_given_up_on(rig):
    rig.desktop.refuse = {'steam'}
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    rig.home()
    rig.tick(T0 + 3600)
    assert [e['name'] for e in profile.state(rig.db)['snapshot']] == ['steam']
    assert rig.tick(T0 + 3660)['action'] == 'retried'
    last = rig.tick(T0 + 3720)
    assert last['action'] == 'retried'
    assert any('steam did not reopen' in e for e in last['errors'])
    assert profile.state(rig.db)['snapshot'] == []
    assert rig.tick(T0 + 3780)['action'] == 'none'          # stopped trying
    assert 'steam' in profile.state(rig.db)['last_error']


def test_a_crash_mid_departure_neither_reopens_early_nor_forgets(rig):
    """Closed and snapshotted, then the process died before `applied` moved.
    While the phone is still away the leftover snapshot must be left alone —
    reopening it would put Discord back on a card we are trying to free — and
    the next go-away must add to it, not replace it."""
    profile.save_state(rig.db, snapshot=[{'name': 'discord', 'workspace': 8, 'launch': ['discord']}],
                       home_model='qwen4', applied_model='qwen4-away')
    rig.desktop.open.pop('discord')            # it is already gone
    rig.model = 'qwen4-away'                   # and the model already swapped
    rig.away()
    assert rig.tick(T0)['action'] == 'none'
    assert 'discord' not in rig.desktop.open and rig.desktop.reopen_calls == []
    assert rig.tick(T0 + 20 * MIN)['action'] == 'went_away'
    st = profile.state(rig.db)
    assert {e['name'] for e in st['snapshot']} == {'discord', 'steam'}
    assert st['home_model'] == 'qwen4'
    rig.home()
    rig.tick(T0 + 3600)
    assert rig.model == 'qwen4' and rig.desktop.open.keys() == {'discord', 'steam'}


def test_a_crash_mid_departure_then_straight_home_reopens_what_was_closed(rig):
    profile.save_state(rig.db, snapshot=[{'name': 'discord', 'workspace': 8, 'launch': ['discord']}])
    rig.desktop.open.pop('discord')
    rig.home()
    assert rig.tick(T0)['action'] == 'retried'
    assert 'discord' in rig.desktop.open and profile.state(rig.db)['snapshot'] == []


def test_a_model_with_no_away_preset_is_left_alone(rig):
    """qwen4-away is qwen4 with a bigger batch. Somebody running qwen36 chose
    another model, and the router may not even be able to load this one."""
    rig.model = 'qwen36'
    rig.away()
    rig.tick(T0)
    result = rig.tick(T0 + 20 * MIN)
    assert result['action'] == 'away_failed' and result['applied'] == 'home'
    assert 'kept qwen36' in profile.state(rig.db)['last_error']
    assert rig.switches == [] and rig.model == 'qwen36'
    assert profile.state(rig.db)['home_model'] is None
    rig.home()
    rig.tick(T0 + 3600)
    assert rig.switches == []


def test_a_failing_close_keeps_the_model_that_fits(rig):
    """The bigger batch does not load beside the apps, and the phone would be
    the only client left to find that out."""
    def boom(snapshot):
        raise OSError('hyprctl missing')
    rig.desktop.close = boom
    rig.away()
    rig.tick(T0)
    result = rig.tick(T0 + 20 * MIN)
    assert result['applied'] == 'home' and result['action'] == 'away_failed' and rig.switches == []
    assert 'closing apps' in result['errors'][0]
    assert 'hyprctl missing' in profile.state(rig.db)['last_error']


def test_a_machine_whose_windows_cannot_be_seen_keeps_its_model(rig):
    rig.desktop.available = False
    rig.away()
    rig.tick(T0)
    result = rig.tick(T0 + 20 * MIN)
    assert rig.switches == [] and result['applied'] == 'home' and result['action'] == 'away_failed'
    assert 'apps were not closed' in result['errors'][0]


def test_an_alias_the_router_does_not_list_is_never_switched_to(rig):
    rig.listed.discard('qwen4-away')
    rig.away()
    rig.tick(T0)
    result = rig.tick(T0 + 20 * MIN)
    assert rig.switches == [] and 'no preset called qwen4-away' in result['errors'][0]
    assert result['applied'] == 'home'


def test_a_model_that_will_not_load_is_put_back(rig):
    rig.load_error = 'out of memory'
    rig.away()
    rig.tick(T0)
    result = rig.tick(T0 + 20 * MIN)
    assert rig.switches == ['qwen4-away', 'qwen4'] and rig.model == 'qwen4'
    assert 'out of memory' in result['errors'][0]
    assert profile.state(rig.db)['home_model'] is None and result['applied'] == 'home'


def test_editing_the_away_model_while_away_still_brings_the_old_one_back(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    profile.update_settings(rig.db, {'awayModel': ''})
    rig.home()
    rig.tick(T0 + 3600)
    assert rig.model == 'qwen4'


def test_a_restore_that_fails_is_tried_again(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    works = rig.switch

    def boom(alias):
        raise RuntimeError('database is locked')
    rig.switch = boom
    rig.home()
    assert 'restoring the model' in rig.tick(T0 + 3600)['errors'][0]
    assert profile.state(rig.db)['home_model'] == 'qwen4'
    rig.switch = works
    assert rig.tick(T0 + 3660)['action'] == 'retried'
    assert rig.model == 'qwen4' and rig.tick(T0 + 3720)['action'] == 'none'


def test_a_gpu_that_gets_busy_while_the_apps_close_waits_to_swap(rig):
    close = rig.desktop.close

    def close_then_busy(snapshot):
        close(snapshot)
        rig.quiet = False
    rig.desktop.close = close_then_busy
    rig.away()
    rig.tick(T0)
    assert rig.tick(T0 + 20 * MIN)['action'] == 'deferred'
    assert rig.switches == [] and profile.state(rig.db)['applied'] == 'home'
    rig.desktop.close, rig.quiet = close, True
    assert rig.tick(T0 + 22 * MIN)['action'] == 'went_away'
    assert rig.model == 'qwen4-away'
    assert {e['name'] for e in profile.state(rig.db)['snapshot']} == {'discord', 'steam'}


def test_the_wait_starts_over_after_a_manual_hold_or_a_gap(rig):
    for interrupt in ({'mode': 'home'}, {'enabled': False}, None):
        rig.away()
        rig.tick(T0)
        if interrupt:
            profile.update_settings(rig.db, interrupt)
        else:
            rig.seen = Presence('unknown', 'no signal')
        rig.tick(T0 + 5 * MIN)
        profile.update_settings(rig.db, {'mode': 'auto', 'enabled': True})
        rig.away()
        assert rig.tick(T0 + 600 * MIN)['action'] == 'none', interrupt
        profile.save_state(rig.db, pending_since=None)


def test_nothing_is_pending_once_away(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    rig.tick(T0 + 21 * MIN)
    assert profile.state(rig.db)['pending_since'] is None


@pytest.mark.parametrize('enabled', [False, True])
def test_an_idle_tick_leaves_no_transaction_open(rig, enabled):
    """One left open holds SQLite's write lock: phone edits write through a
    connection of their own and fail with "database is locked"."""
    profile.update_settings(rig.db, {'enabled': enabled})
    rig.tick(T0)
    assert not rig.db.in_transaction
    rig.db.execute('DELETE FROM away_profile_state')
    rig.db.commit()
    rig.tick(T0 + MIN)
    assert not rig.db.in_transaction


def test_a_failing_model_switch_is_reported_but_the_apps_stay_closed(rig):
    def boom(alias):
        raise RuntimeError('router down')
    rig.switch = boom
    rig.away()
    rig.tick(T0)
    result = rig.tick(T0 + 20 * MIN)
    assert result['applied'] == 'home' and rig.desktop.open == {}
    assert 'switching the model' in result['errors'][0]


def test_close_apps_off_leaves_the_windows_alone(rig):
    profile.update_settings(rig.db, {'closeApps': False})
    rig.away()
    rig.tick(T0)
    result = rig.tick(T0 + 20 * MIN)
    assert rig.desktop.closed_calls == [] and rig.desktop.open.keys() == {'discord', 'steam'}
    assert rig.model == 'qwen4'                # it would not load beside them
    # said so, and not filed as away: nothing was done
    assert result['applied'] == 'home' and 'apps were not closed' in profile.state(rig.db)['last_error']


def test_no_away_model_configured_leaves_the_model_alone(rig):
    profile.update_settings(rig.db, {'awayModel': ''})
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    assert rig.switches == [] and rig.desktop.open == {}
    rig.home()
    rig.tick(T0 + 3600)
    assert rig.switches == []


def test_already_on_the_away_model_does_not_switch_or_remember_it(rig):
    rig.model = 'qwen4-away'
    rig.away()
    rig.tick(T0)
    result = rig.tick(T0 + 20 * MIN)
    assert rig.switches == [] and profile.state(rig.db)['home_model'] is None
    assert result['applied'] == 'away'


def test_an_idle_tick_while_away_does_nothing_more(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    for n in range(5):
        assert rig.tick(T0 + (21 + n) * MIN)['action'] == 'none'
    assert len(rig.desktop.closed_calls) == 1 and rig.switches == ['qwen4-away']


def test_manual_away_acts_at_once_ignoring_the_phone(rig):
    profile.update_settings(rig.db, {'mode': 'away'})
    rig.home()
    assert rig.tick(T0)['action'] == 'went_away'
    assert rig.desktop.open == {} and rig.model == 'qwen4-away'


def test_manual_home_brings_everything_back_even_if_the_phone_is_away(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    profile.update_settings(rig.db, {'mode': 'home'})
    assert rig.tick(T0 + 21 * MIN)['action'] == 'went_home'
    assert rig.model == 'qwen4' and rig.desktop.open.keys() == {'discord', 'steam'}


def test_switching_the_feature_off_while_away_restores_the_machine(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    profile.update_settings(rig.db, {'enabled': False})
    assert rig.tick(T0 + 21 * MIN)['action'] == 'went_home'
    assert rig.model == 'qwen4' and rig.desktop.open.keys() == {'discord', 'steam'}


@pytest.mark.parametrize('bad', [
    {'enabled': 'yes'}, {'closeApps': 1}, {'mode': 'sideways'}, {'afterMinutes': 0},
    {'afterMinutes': 99999}, {'afterMinutes': True}, {'afterMinutes': '20'}, {'awayModel': 5},
    {'awayModel': 'x' * 101}, {'nope': 1},
])
def test_settings_reject_bad_values_and_write_nothing(rig, bad):
    before = profile.settings(rig.db)
    with pytest.raises(ValueError):
        profile.update_settings(rig.db, {**bad, 'afterMinutes': 45} if 'afterMinutes' not in bad else bad)
    assert profile.settings(rig.db) == before


def test_a_busy_chat_defers_the_departure_until_it_goes_quiet(rig):
    rig.away()
    rig.tick(T0)
    rig.quiet = False
    result = rig.tick(T0 + 20 * MIN)
    assert result['action'] == 'deferred' and 'quiet' in result['reason']
    assert rig.desktop.open.keys() == {'discord', 'steam'} and rig.model == 'qwen4'
    assert profile.state(rig.db)['applied'] == 'home'
    rig.quiet = True
    assert rig.tick(T0 + 22 * MIN)['action'] == 'went_away'


def test_a_busy_gpu_does_not_hold_up_the_return(rig):
    """Found in review: a steady stream of background jobs kept the return
    waiting indefinitely, with the apps closed and the roomy model on the card.
    The swap is safe without waiting (it holds the lane), so coming home doesn't."""
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    rig.home()
    rig.quiet = False
    assert rig.tick(T0 + 3600)['action'] == 'went_home'
    assert rig.model == 'qwen4' and rig.desktop.open.keys() == {'discord', 'steam'}


def test_every_swap_holds_the_gpu_lane(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    rig.home()
    rig.tick(T0 + 3600)
    assert rig.switches == ['qwen4-away', 'qwen4']
    assert rig.holds == ['away profile: switching to qwen4-away',
                         'away profile: switching back to qwen4']


def test_a_lane_that_stays_busy_leaves_the_model_and_retries_the_return(rig):
    from backend.ai.service import LaneBusy
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    rig.home()
    rig.hold_error = LaneBusy('gpu lane still busy after 120s: chat_stream')
    result = rig.tick(T0 + 3600)
    assert rig.model == 'qwen4-away' and 'still busy' in result['errors'][0]
    assert rig.desktop.open.keys() == {'discord', 'steam'}        # the apps come back regardless
    rig.hold_error = None
    rig.tick(T0 + 3660)
    assert rig.model == 'qwen4'


def test_a_busy_chat_does_not_stop_a_manual_override(rig):
    profile.update_settings(rig.db, {'mode': 'away'})
    rig.quiet = False
    assert rig.tick(T0)['action'] == 'went_away'


def test_a_busy_chat_does_not_block_switching_the_feature_off(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    profile.update_settings(rig.db, {'enabled': False})
    rig.quiet = False
    assert rig.tick(T0 + 21 * MIN)['action'] == 'went_home'


def test_a_busy_chat_defers_nothing_when_nothing_would_change(rig):
    rig.quiet = False
    assert rig.tick(T0)['action'] == 'none'


def test_quiet_counts_background_work_too(monkeypatch):
    from backend.ai import service
    service.reset()
    assert controller.gpu_quiet() is True      # nothing has ever run
    with service.background(), service.slot(lane='gpu', label='briefing'):
        assert controller.gpu_quiet() is False
    assert controller.gpu_quiet() is False     # the next pass starts in a moment
    monkeypatch.setattr(controller, 'QUIET_SECONDS', 0)
    assert controller.gpu_quiet() is True
    service.reset()


def test_settings_can_be_written_before_the_row_exists():
    db = get_db()
    db.execute('DELETE FROM settings')
    db.commit()
    assert profile.update_settings(db, {'enabled': True})['enabled'] is True


def test_a_failed_attempt_is_not_filed_as_done_and_is_retried_after_a_backoff(rig):
    rig.load_error = 'out of memory'
    rig.away()
    rig.tick(T0)
    assert rig.tick(T0 + 20 * MIN)['action'] == 'away_failed'
    assert profile.state(rig.db)['applied'] == 'home'
    assert rig.tick(T0 + 21 * MIN)['action'] == 'backoff'          # not loaded once a minute
    assert rig.loads == ['qwen4-away']
    rig.load_error = None
    result = rig.tick(T0 + 20 * MIN + controller.RETRY_BACKOFF_S)
    assert result['action'] == 'went_away' and result['applied'] == 'away'
    assert rig.model == 'qwen4-away' and profile.state(rig.db)['last_error'] is None


def test_apps_that_could_not_be_closed_are_retried_and_the_model_waits(rig):
    """Steam with a game running: nothing is switched until the apps are really off."""
    state = {'busy': True}
    close = rig.desktop.close

    def close_unless_busy(snapshot):
        names = [e['name'] for e in snapshot if not (state['busy'] and e['name'] == 'steam')]
        close([e for e in snapshot if e['name'] in names])
        if state['busy']:
            raise DesktopError('steam left open: a game is running')
    rig.desktop.close = close_unless_busy
    rig.away()
    rig.tick(T0)
    first = rig.tick(T0 + 20 * MIN)
    assert first['action'] == 'away_failed' and rig.switches == []
    state['busy'] = False
    done = rig.tick(T0 + 40 * MIN)
    assert done['action'] == 'went_away' and rig.model == 'qwen4-away' and rig.desktop.open == {}


def test_background_work_cannot_keep_the_courtesy_wait_going_forever(rig):
    rig.quiet = False                    # P2 calls keep the lane from ever being quiet
    rig.idle = True                      # but nobody is chatting
    rig.away()
    rig.tick(T0)
    assert rig.tick(T0 + 20 * MIN)['action'] == 'deferred'
    assert rig.tick(T0 + 20 * MIN + controller.COURTESY_CAP_S - MIN)['action'] == 'deferred'
    assert rig.tick(T0 + 20 * MIN + controller.COURTESY_CAP_S)['action'] == 'went_away'


def test_an_interactive_call_still_defers_after_the_courtesy_cap(rig):
    rig.quiet = False
    rig.idle = False
    rig.away()
    rig.tick(T0)
    assert rig.tick(T0 + 20 * MIN + controller.COURTESY_CAP_S + MIN)['action'] == 'deferred'
    assert rig.switches == []


def test_a_manual_away_hold_ignores_the_retry_backoff(rig):
    rig.load_error = 'out of memory'
    profile.update_settings(rig.db, {'mode': 'away'})
    assert rig.tick(T0)['action'] == 'away_failed'
    rig.load_error = None
    result = rig.tick(T0 + MIN)                        # well inside the 5 minutes
    assert result['action'] == 'went_away' and rig.model == 'qwen4-away'


def test_the_backoff_is_its_own_clock_not_every_save_and_works_under_five_minutes(rig):
    profile.update_settings(rig.db, {'afterMinutes': 1})
    rig.load_error = 'out of memory'
    rig.away()
    rig.tick(T0)
    assert rig.tick(T0 + MIN)['action'] == 'away_failed'
    profile.save_state(rig.db, applied_at=None, updated_at=T0 + 4 * MIN)   # an unrelated save
    assert rig.tick(T0 + 2 * MIN)['action'] == 'backoff'
    rig.load_error = None
    assert rig.tick(T0 + MIN + controller.RETRY_BACKOFF_S - 1)['action'] == 'backoff'
    assert rig.tick(T0 + MIN + controller.RETRY_BACKOFF_S)['action'] == 'went_away'
    assert profile.state(rig.db)['retry_after'] is None
