"""Which requests count as coming from this machine, and so skip the
network-mode login.

The rule is the socket peer, never the Host header: the client writes that
header, so trusting it let anyone skip the login by sending ``Host: localhost``.
A request relayed by a proxy on this machine also needs the client the proxy
names to be this machine. The desktop window, which loads over the Tailscale
hostname, is recognised by this machine's own Tailscale IP.
"""
import pytest
from flask import Flask

from backend import app as app_module
from backend import auth

OWN_TAILSCALE = '100.95.99.65'
PHONE = '100.105.26.15'


@pytest.fixture(autouse=True)
def _own_ips(monkeypatch):
    monkeypatch.setattr(auth, '_SELF_TAILSCALE_IPS', {OWN_TAILSCALE})
    monkeypatch.delenv('LUNASCHAL_LOCAL_BYPASS', raising=False)


def _local(peer, host='localhost:5000', headers=None):
    app = Flask(__name__)
    with app.test_request_context(
        '/', base_url=f'http://{host}', headers=headers or {},
        environ_base={'REMOTE_ADDR': peer},
    ) as ctx:
        return auth.is_localhost(ctx.request)


def test_loopback_is_local():
    assert _local('127.0.0.1')
    assert _local('::1')
    assert _local('::ffff:127.0.0.1')


def test_own_tailscale_ip_is_local():
    assert _local(OWN_TAILSCALE, host='kozak.tail20a78b.ts.net:5000')


def test_another_device_is_not_local():
    assert not _local(PHONE, host='kozak.tail20a78b.ts.net:5000')


def test_a_host_header_naming_localhost_proves_nothing():
    assert not _local(PHONE, host='localhost:5000')
    assert not _local('203.0.113.9', host='127.0.0.1')


def test_a_local_proxy_relaying_another_device_is_not_local():
    # What the Vite dev proxy sends for a phone, with xfwd on.
    assert not _local('127.0.0.1', host='localhost:5001',
                      headers={'X-Forwarded-For': PHONE})


def test_a_local_proxy_relaying_this_machine_is_local():
    assert _local('127.0.0.1', headers={'X-Forwarded-For': '127.0.0.1'})
    assert _local('127.0.0.1', headers={'X-Forwarded-For': OWN_TAILSCALE})


def test_only_the_entry_the_proxy_added_counts():
    # The client wrote the left entry; the proxy appended the right one.
    assert not _local('127.0.0.1', headers={'X-Forwarded-For': f'127.0.0.1, {PHONE}'})
    assert _local('127.0.0.1', headers={'X-Forwarded-For': f'{PHONE}, 127.0.0.1'})


def test_forwarding_headers_we_cannot_read_are_not_local():
    assert not _local('127.0.0.1', headers={'Forwarded': 'for=127.0.0.1'})
    assert not _local('127.0.0.1', headers={'X-Real-IP': '127.0.0.1'})


def test_the_bypass_can_be_switched_off(monkeypatch):
    monkeypatch.setenv('LUNASCHAL_LOCAL_BYPASS', '0')
    assert not _local('127.0.0.1')
    assert not _local(OWN_TAILSCALE)


@pytest.fixture
def network_app(client, monkeypatch):
    # create_app reads NETWORK_MODE when it is called, so patch it and build one.
    # The auth routes bound their own copy at import.
    from backend.routes import auth as auth_routes
    monkeypatch.setattr(auth, 'NETWORK_MODE', True)
    monkeypatch.setattr(auth_routes, 'NETWORK_MODE', True)
    monkeypatch.setenv('LUNASCHAL_PASSWORD', 'secret')
    return app_module.create_app().test_client()


def test_network_mode_asks_another_device_to_log_in_whatever_its_host(network_app):
    phone = {'REMOTE_ADDR': PHONE}
    for host in ('localhost', '127.0.0.1:5000', 'kozak.tail20a78b.ts.net'):
        resp = network_app.get('/api/tasks', headers={'Host': host}, environ_base=phone)
        assert resp.status_code == 401, host
    status = network_app.get('/api/auth/status', headers={'Host': 'localhost'},
                             environ_base=phone).get_json()
    assert status == {'authenticated': False, 'networkMode': True}
    # Login is not waved through either: it checks the password and code.
    resp = network_app.post('/api/auth/login', json={'password': 'x', 'code': 'y'},
                            headers={'Host': 'localhost'}, environ_base=phone)
    assert resp.status_code == 401


def test_network_mode_lets_this_machine_through(network_app):
    assert network_app.get('/api/tasks', environ_base={'REMOTE_ADDR': '127.0.0.1'}).status_code == 200
    assert network_app.get('/api/tasks', environ_base={'REMOTE_ADDR': OWN_TAILSCALE}).status_code == 200


def test_network_mode_asks_a_proxied_device_to_log_in(network_app):
    resp = network_app.get('/api/tasks', headers={'X-Forwarded-For': PHONE},
                           environ_base={'REMOTE_ADDR': '127.0.0.1'})
    assert resp.status_code == 401


def test_the_password_header_still_works_from_another_device(network_app):
    resp = network_app.get('/api/tasks', headers={'X-Lunaschal-Password': 'secret'},
                           environ_base={'REMOTE_ADDR': PHONE})
    assert resp.status_code == 200
