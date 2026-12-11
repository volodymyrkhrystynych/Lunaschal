"""The away profile's state machine, with a fake desktop, a fake router and a
scripted phone — no hyprctl, no llama-server, no clock."""
import pytest

from backend.away import controller, profile
from backend.away.presence import Presence
from backend.db.connection import get_db

T0 = 1_800_000_000
MIN = 60


class FakeDesktop:
    """Windows keyed by app name; `close` removes them, `reopen` restores them."""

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
        self.switches = []
        self.seen = Presence('home', 'test')
        self.quiet = True
        profile.update_settings(self.db, {'enabled': True, 'awayModel': 'qwen4-away', 'afterMinutes': 20})

    def get_model(self):
        return self.model

    def switch(self, alias):
        previous, self.model = self.model, alias
        self.switches.append(alias)
        return previous

    def tick(self, now):
        return controller.tick(self.db, now, desktop=self.desktop, switch_model=self.switch,
                               get_model=self.get_model, read_presence=lambda db, n: self.seen,
                               is_quiet=lambda: self.quiet)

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
                       home_model='qwen4')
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


def test_a_stale_stored_home_model_is_replaced_by_the_one_actually_in_use(rig):
    profile.save_state(rig.db, home_model='qwen4')
    rig.model = 'qwen36'                       # the user picked this since
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    assert profile.state(rig.db)['home_model'] == 'qwen36'
    rig.home()
    rig.tick(T0 + 3600)
    assert rig.model == 'qwen36'


def test_a_failing_close_is_reported_but_the_model_still_swaps(rig):
    def boom(snapshot):
        raise OSError('hyprctl missing')
    rig.desktop.close = boom
    rig.away()
    rig.tick(T0)
    result = rig.tick(T0 + 20 * MIN)
    assert result['applied'] == 'away' and rig.model == 'qwen4-away'
    assert 'closing apps' in result['errors'][0]
    assert 'hyprctl missing' in profile.state(rig.db)['last_error']


def test_a_failing_model_switch_is_reported_but_the_apps_stay_closed(rig):
    def boom(alias):
        raise RuntimeError('router down')
    rig.switch = boom
    rig.away()
    rig.tick(T0)
    result = rig.tick(T0 + 20 * MIN)
    assert result['applied'] == 'away' and rig.desktop.open == {}
    assert 'switching the model' in result['errors'][0]


def test_close_apps_off_leaves_the_windows_alone(rig):
    profile.update_settings(rig.db, {'closeApps': False})
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    assert rig.desktop.closed_calls == [] and rig.desktop.open.keys() == {'discord', 'steam'}
    assert rig.model == 'qwen4-away'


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
    rig.tick(T0 + 20 * MIN)
    assert rig.switches == [] and profile.state(rig.db)['home_model'] is None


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


def test_a_busy_chat_defers_the_return_too(rig):
    rig.away()
    rig.tick(T0)
    rig.tick(T0 + 20 * MIN)
    rig.home()
    rig.quiet = False
    assert rig.tick(T0 + 3600)['action'] == 'deferred'
    assert rig.model == 'qwen4-away'
    rig.quiet = True
    assert rig.tick(T0 + 3660)['action'] == 'went_home'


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


def test_the_real_quiet_test_reads_the_model_service(monkeypatch):
    from backend.ai import service
    monkeypatch.setattr(service, 'interactive_active', lambda lane='gpu': False)
    monkeypatch.setattr(service, 'idle_seconds', lambda lane='gpu': controller.QUIET_SECONDS)
    assert controller.gpu_quiet() is True
    monkeypatch.setattr(service, 'idle_seconds', lambda lane='gpu': controller.QUIET_SECONDS - 1)
    assert controller.gpu_quiet() is False
    monkeypatch.setattr(service, 'idle_seconds', lambda lane='gpu': float('inf'))
    monkeypatch.setattr(service, 'interactive_active', lambda lane='gpu': True)
    assert controller.gpu_quiet() is False


def test_settings_can_be_written_before_the_row_exists():
    db = get_db()
    db.execute('DELETE FROM settings')
    db.commit()
    assert profile.update_settings(db, {'enabled': True})['enabled'] is True
