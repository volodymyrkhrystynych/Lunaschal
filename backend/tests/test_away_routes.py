"""The away profile's REST surface, the real model switch, and the loop's seams."""
import pytest

from backend.ai.provider import get_model
from backend.away import controller, profile, scheduler
from backend.away.desktop import NoDesktop
from backend.db.connection import get_db
from backend.tests.away_support import FAR, HOME, NOW, point, save_home


@pytest.fixture
def router(monkeypatch):
    calls = []

    def fake_post(path, body, timeout=10.0):
        calls.append((path, body))
        return True, None

    from backend.routes import settings as settings_routes
    monkeypatch.setattr(settings_routes, '_router_post', fake_post)
    return calls


# ------------------------------------------------------------ REST

def test_status_on_a_fresh_install_is_off_and_home(client):
    body = client.get('/api/away').get_json()
    assert body['settings'] == {'enabled': False, 'mode': 'auto', 'afterMinutes': 20,
                                'awayModel': 'qwen4-away', 'closeApps': True}
    assert body['state']['applied'] == 'home' and body['state']['closedApps'] == []
    assert body['presence']['state'] == 'unknown'
    assert body['desktopFeatures'] is True


def test_patching_settings_round_trips(client):
    r = client.patch('/api/away/settings', json={'enabled': True, 'afterMinutes': 45, 'awayModel': 'qwen4-away',
                                                  'closeApps': False, 'mode': 'auto'})
    assert r.status_code == 200
    assert r.get_json()['settings'] == {'enabled': True, 'mode': 'auto', 'afterMinutes': 45,
                                        'awayModel': 'qwen4-away', 'closeApps': False}
    assert client.get('/api/away').get_json()['settings']['afterMinutes'] == 45


@pytest.mark.parametrize('body', [{'enabled': 'yes'}, {'mode': 'sideways'}, {'afterMinutes': 0},
                                  {'bogus': 1}, ['not', 'an', 'object']])
def test_bad_settings_are_a_400_and_change_nothing(client, body):
    before = client.get('/api/away').get_json()['settings']
    assert client.patch('/api/away/settings', json=body).status_code == 400
    assert client.get('/api/away').get_json()['settings'] == before


def test_it_cannot_be_switched_on_where_the_server_is_not_the_desktop(client, monkeypatch):
    monkeypatch.setenv('LUNASCHAL_DESKTOP_FEATURES', '0')
    assert client.patch('/api/away/settings', json={'enabled': True}).status_code == 400
    assert client.patch('/api/away/settings', json={'mode': 'away'}).status_code == 400
    assert client.patch('/api/away/settings', json={'enabled': False}).status_code == 200
    assert client.get('/api/away').get_json()['desktopFeatures'] is False


def test_status_reports_the_live_reading_of_the_trail(client):
    import time
    save_home(get_db())
    point(get_db(), time.time() - 30, FAR)
    assert client.get('/api/away').get_json()['presence']['state'] == 'away'
    point(get_db(), time.time() - 5, HOME)
    assert client.get('/api/away').get_json()['presence']['state'] == 'home'


def test_a_broken_trail_does_not_500_the_status_page(client, monkeypatch):
    from backend.away import presence

    def boom(db, now):
        raise RuntimeError('corrupt')
    monkeypatch.setattr(presence, 'read', boom)
    body = client.get('/api/away').get_json()
    assert body['presence']['state'] == 'unknown' and 'corrupt' in body['presence']['reason']


# ------------------------------------------------------------ the real model switch

def test_switch_chat_model_writes_the_alias_and_unloads_the_old_one(client, router):
    get_db().execute("UPDATE settings SET llama_model='qwen4' WHERE id=1")
    get_db().commit()
    from backend.routes.settings import switch_chat_model
    assert switch_chat_model('qwen4-away') == 'qwen4'
    assert get_model() == 'qwen4-away'
    assert router == [('/models/unload', {'model': 'qwen4'})]


def test_switching_to_the_alias_already_in_use_touches_nothing(client, router):
    get_db().execute("UPDATE settings SET llama_model='qwen4' WHERE id=1")
    get_db().commit()
    from backend.routes.settings import switch_chat_model
    assert switch_chat_model('qwen4') == 'qwen4'
    assert router == []


def test_the_switch_also_works_before_a_settings_row_exists(router):
    get_db().execute('DELETE FROM settings')
    get_db().commit()
    from backend.routes.settings import switch_chat_model
    switch_chat_model('qwen4-away')
    assert get_model() == 'qwen4-away'


def _listing(monkeypatch, statuses):
    """The router's answers about qwen4-away, one per ask, the last repeated."""
    from backend.routes import settings as settings_routes
    left = list(statuses)
    monkeypatch.setattr(settings_routes, '_router_models',
                        lambda: {'qwen4-away': left.pop(0) if len(left) > 1 else left[0]})
    monkeypatch.setattr(settings_routes.time, 'sleep', lambda s: None)


def test_a_load_that_dies_says_so(client, router, monkeypatch):
    from backend.routes.settings import load_chat_model
    _listing(monkeypatch, [{'value': 'loading'}, {'value': 'unloaded', 'failed': True, 'exit_code': 1}])
    with pytest.raises(RuntimeError, match='did not load'):
        load_chat_model('qwen4-away')


def test_a_load_that_never_ends_is_given_up_on(client, router, monkeypatch):
    from backend.routes.settings import load_chat_model
    _listing(monkeypatch, [{'value': 'loading'}])
    with pytest.raises(RuntimeError, match='still not loaded'):
        load_chat_model('qwen4-away', timeout=0)


def test_a_preset_is_not_loaded_while_the_gpu_is_paused_or_if_unlisted(client, router, monkeypatch):
    from backend.ai import service
    from backend.routes.settings import check_chat_model
    _listing(monkeypatch, [{}])
    check_chat_model('qwen4-away')
    with pytest.raises(RuntimeError, match='no preset called'):
        check_chat_model('nonsense')
    monkeypatch.setattr(service, 'is_paused', lambda: True)
    with pytest.raises(RuntimeError, match='paused'):
        check_chat_model('qwen4-away')


def test_asking_for_the_status_leaves_no_transaction_open(client):
    client.get('/api/away')
    assert not get_db().in_transaction


# ------------------------------------------------------------ the loop's wiring

def test_run_once_drives_the_whole_machine_with_the_real_switch(client, router, monkeypatch):
    """Phone away 20 minutes -> the real alias moves, the router is told to unload."""
    get_db().execute("UPDATE settings SET llama_model='qwen4' WHERE id=1")
    get_db().commit()
    profile.update_settings(get_db(), {'enabled': True})
    save_home(get_db())
    point(get_db(), NOW - 60, FAR)
    monkeypatch.setattr(controller, 'gpu_quiet', lambda: True)
    monkeypatch.setattr(controller.presence_mod, 'read',
                        lambda db, now: controller.presence_mod.Presence('away', 'x'))
    _listing(monkeypatch, [{}, {'value': 'loading'}, {'value': 'loaded'}])
    desktop = NoDesktop()
    desktop.available = True
    assert scheduler.run_once(NOW, desktop=desktop)['action'] == 'none'
    assert scheduler.run_once(NOW + 20 * 60, desktop=desktop)['action'] == 'went_away'
    assert get_model() == 'qwen4-away'
    assert router == [('/models/unload', {'model': 'qwen4'}), ('/models/load', {'model': 'qwen4-away'})]


def test_no_hyprctl_means_a_desktop_that_does_nothing(monkeypatch):
    monkeypatch.setattr(scheduler.shutil, 'which', lambda name: None)
    assert isinstance(scheduler.make_desktop(), NoDesktop)


def test_the_loop_is_not_started_under_the_test_suite():
    scheduler._started = False
    scheduler.start()
    assert scheduler._started is False          # LUNASCHAL_NO_SCHEDULERS is set by conftest


def test_the_blueprint_is_mounted(client):
    assert client.get('/api/away').status_code == 200


def test_a_state_table_from_before_applied_model_gains_the_column():
    from backend.db.connection import _ensure_away_profile_settings
    db = get_db()
    db.execute('ALTER TABLE away_profile_state DROP COLUMN applied_model')
    _ensure_away_profile_settings(db)
    _ensure_away_profile_settings(db)
    assert profile.state(db)['applied_model'] is None
