"""The server on the Surface, with the model and transcription on the desktop.

Three pieces (docs/home-server/surface-setup.md): llama-server reached over
the LAN with a key, speech recognition sent to the desktop's
`backend/stt_host.py` through `backend/stt_remote.py`, and the features that
act on the server's own machine switched off by `LUNASCHAL_DESKTOP_FEATURES=0`.
"""
import io
import json

import pytest
import requests

from backend import stt_host, stt_remote
from backend.ai import job_handlers  # noqa: F401  (registers handlers)
from backend.ai import jobs as llm_jobs
from backend.ai import provider, service
from backend.db.connection import get_db
from backend.routes import stt as stt_routes

AUDIO = b'\x00' * 4000   # past the 1000-byte "too short" check
REMOTE = 'http://desktop.test:8766'
# Taken at import: conftest's autouse `no_llama_server` swaps it for an offline
# stub during each test.
_real_llama_client = provider.get_llama_client


@pytest.fixture(autouse=True)
def _clean():
    stt_remote.reset()
    service.clear_deferral()
    yield
    stt_remote.reset()
    service.clear_deferral()
    stt_routes._reset_stt_model()
    stt_routes.reset_draft_handles()


@pytest.fixture
def remote(monkeypatch):
    monkeypatch.setenv('STT_REMOTE_URL', REMOTE + '/')
    monkeypatch.setenv('STT_REMOTE_TOKEN', 'stt-secret')


class _Resp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body
        self.text = json.dumps(body)

    def json(self):
        return self._body


@pytest.fixture
def desktop(monkeypatch):
    """The desktop's answers, and a record of what was asked."""
    state = {'calls': [], 'answer': (200, {'text': ' heard it ', 'language': 'en'}),
             'refuse': False}

    def post(url, **kw):
        state['calls'].append({'url': url, **kw})
        if state['refuse']:
            raise requests.ConnectionError('[Errno 111] Connection refused')
        return _Resp(*state['answer'])

    monkeypatch.setattr(requests, 'post', post)
    return state


def _polish(on: bool):
    get_db().execute('UPDATE settings SET transcribe_polish_enabled=?', (1 if on else 0,))
    get_db().commit()


# ------------------------------------------------------------ llama key

@pytest.fixture(autouse=True)
def _no_llama_env_file(monkeypatch, tmp_path):
    """A developer's real llama/llama.env must not leak a key into these."""
    monkeypatch.setattr(provider, 'LLAMA_ENV_FILE', str(tmp_path / 'absent.env'))


def test_no_key_sends_nothing(monkeypatch):
    monkeypatch.delenv('LLAMA_API_KEY', raising=False)
    assert provider.llama_headers() == {}
    assert _real_llama_client({'llama_url': 'http://x:8080'}).api_key == 'llama'


def test_the_key_goes_to_the_sdk_and_to_direct_calls(monkeypatch):
    monkeypatch.setenv('LLAMA_API_KEY', 'k3y')
    assert _real_llama_client({'llama_url': 'http://x:8080'}).api_key == 'k3y'
    assert provider.llama_headers() == {'Authorization': 'Bearer k3y'}


def test_the_desktop_reads_the_key_llama_server_was_started_with(monkeypatch, tmp_path):
    """The desktop's own server shares a checkout with llama-server: once
    llama.env sets a key, it must send it without a second copy in .env, or
    every call is a 401 recorded as a failed job."""
    env = tmp_path / 'llama.env'
    env.write_text('# comment\nLLAMA_HOST=0.0.0.0\nLLAMA_API_KEY="f1le-k3y"\n')
    monkeypatch.setattr(provider, 'LLAMA_ENV_FILE', str(env))
    monkeypatch.delenv('LLAMA_API_KEY', raising=False)
    assert provider.llama_api_key() == 'f1le-k3y'
    assert provider.llama_headers() == {'Authorization': 'Bearer f1le-k3y'}
    # The environment still wins: that is the Surface's .env.
    monkeypatch.setenv('LLAMA_API_KEY', 'env-k3y')
    assert provider.llama_api_key() == 'env-k3y'


def test_an_empty_key_in_the_file_is_no_key(monkeypatch, tmp_path):
    env = tmp_path / 'llama.env'
    env.write_text('LLAMA_HOST=127.0.0.1\nLLAMA_API_KEY=\n')
    monkeypatch.setattr(provider, 'LLAMA_ENV_FILE', str(env))
    monkeypatch.delenv('LLAMA_API_KEY', raising=False)
    assert provider.llama_api_key() is None


def test_the_router_unload_carries_the_key(client, monkeypatch):
    from backend.routes import settings as settings_routes
    monkeypatch.setenv('LLAMA_API_KEY', 'k3y')
    seen = {}

    class _Ok:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout=None):
        seen['auth'] = req.get_header('Authorization')
        return _Ok()

    monkeypatch.setattr(settings_routes.urllib.request, 'urlopen', urlopen)
    assert settings_routes._router_post('/models/unload', {'model': 'qwen36'}) == (True, None)
    assert seen['auth'] == 'Bearer k3y'


# ---------------------------------------------------- remote transcription

def test_without_a_url_nothing_is_remote(monkeypatch):
    monkeypatch.delenv('STT_REMOTE_URL', raising=False)
    assert not stt_remote.handles('parakeet')


def test_only_the_local_model_backends_are_sent(remote):
    assert stt_remote.handles('parakeet')
    assert stt_remote.handles('local')
    assert not stt_remote.handles('openai')


def test_a_remote_handle_loads_nothing(remote, monkeypatch):
    import builtins
    real_import = builtins.__import__

    def guard(name, *a, **k):
        assert name not in ('onnx_asr', 'whisper'), f'{name} imported on the server'
        return real_import(name, *a, **k)

    monkeypatch.setattr(builtins, '__import__', guard)
    handle = stt_routes._build_stt_backend('parakeet', 'turbo', 'cpu')
    assert handle['model'] is None and handle['remote']
    whisper = stt_routes._build_stt_backend('local', 'small', 'cpu')
    assert (whisper['backend'], whisper['model_name'], whisper['device']) == ('local', 'small', 'cpu')


def test_a_clip_is_sent_with_its_backend_and_the_token(client, remote, desktop):
    _polish(False)
    get_db().execute("UPDATE settings SET stt_backend='parakeet'")
    get_db().commit()
    resp = client.post('/api/transcribe', data={
        'audio': (io.BytesIO(AUDIO), 'clip.webm'),
    }, content_type='multipart/form-data')
    assert resp.status_code == 200
    assert resp.get_json()['text'] == 'heard it'
    [call] = desktop['calls']
    assert call['url'] == REMOTE + '/transcribe'
    assert call['headers'] == {'Authorization': 'Bearer stt-secret'}
    assert call['data']['backend'] == 'parakeet'
    assert call['files']['audio'][1] == AUDIO


def test_both_backends_go_to_the_desktop_and_merge_here(client, remote, desktop, monkeypatch):
    _polish(True)
    merged = {}
    from backend.ai import transcribe_polish
    monkeypatch.setattr(transcribe_polish, 'merge_transcripts',
                        lambda texts: merged.setdefault('texts', texts) and 'merged')
    resp = client.post('/api/transcribe', data={
        'audio': (io.BytesIO(AUDIO), 'clip.webm'),
    }, content_type='multipart/form-data')
    assert resp.status_code == 200
    assert resp.get_json()['text'] == 'merged'
    assert [c['data']['backend'] for c in desktop['calls']] == ['parakeet', 'local']


def test_an_absent_desktop_is_a_503_not_a_500(client, remote, desktop):
    desktop['refuse'] = True
    for polish in (True, False):
        _polish(polish)
        stt_remote.reset()
        resp = client.post('/api/transcribe', data={
            'audio': (io.BytesIO(AUDIO), 'clip.webm'),
        }, content_type='multipart/form-data')
        assert resp.status_code == 503
        body = resp.get_json()
        assert body['inferenceUnreachable'] is True
        assert 'transcription service' in body['error']


def test_an_absent_desktop_stops_after_the_first_backend(remote, desktop):
    desktop['refuse'] = True
    with pytest.raises(service.InferenceUnreachable):
        stt_routes.run_multi_backend_transcribe(AUDIO, 'a.webm', None, ['parakeet', 'local'])
    assert len(desktop['calls']) == 1


def test_background_calls_wait_out_the_backoff_without_connecting(remote, desktop):
    desktop['refuse'] = True
    with pytest.raises(service.InferenceUnreachable):
        stt_remote.transcribe(backend='parakeet', model_name=None, device=None,
                              content=AUDIO, filename='a.webm', language=None)
    assert stt_remote.is_unreachable()
    assert service.deferred_reason() == 'unreachable'

    with service.background():
        with pytest.raises(service.InferenceUnreachable):
            stt_remote.transcribe(backend='parakeet', model_name=None, device=None,
                                  content=AUDIO, filename='a.webm', language=None)
    assert len(desktop['calls']) == 1   # refused without another attempt

    # Someone waiting always tries, and a success clears the backoff.
    desktop['refuse'] = False
    assert stt_remote.transcribe(backend='parakeet', model_name=None, device=None,
                                 content=AUDIO, filename='a.webm', language=None)['text'] == 'heard it'
    assert not stt_remote.is_unreachable()


def test_a_loading_desktop_is_unreachable_and_bad_audio_is_a_value_error(remote, desktop):
    desktop['answer'] = (503, {'error': 'loading'})
    with pytest.raises(service.InferenceUnreachable):
        stt_remote.transcribe(backend='parakeet', model_name=None, device=None,
                              content=AUDIO, filename='a.webm', language=None)
    stt_remote.reset()
    desktop['answer'] = (422, {'error': 'Audio too short or empty'})
    with pytest.raises(ValueError):
        stt_remote.transcribe(backend='parakeet', model_name=None, device=None,
                              content=AUDIO, filename='a.webm', language=None)
    assert not stt_remote.is_unreachable()


def test_a_wrong_token_is_an_error_not_a_wait(remote, desktop):
    desktop['answer'] = (401, {'error': 'Unauthorized'})
    with pytest.raises(RuntimeError, match='401'):
        stt_remote.transcribe(backend='parakeet', model_name=None, device=None,
                              content=AUDIO, filename='a.webm', language=None)


def test_a_clip_recorded_while_the_desktop_sleeps_waits_for_it(
        client, remote, desktop, tmp_path, monkeypatch):
    """The whole point: the job stays pending and the clip is not marked failed,
    then lands once the desktop answers."""
    monkeypatch.setenv('CALENDAR_ROOT', str(tmp_path / 'calendar-media'))
    from backend.ai import calendar as calendar_ai

    def no_model(*a, **k):
        raise RuntimeError('no model in this test')
    monkeypatch.setattr(calendar_ai, 'chat_json', no_model)
    _polish(False)
    event, clip = '01J00000000000000000000EVT', '01J00000000000000000000CLP'
    assert client.post('/api/calendar', json={
        'id': event, 'date': '2026-11-04', 'title': '', 'pendingClips': 1,
    }).status_code == 201
    assert client.post('/api/calendar/recordings', data={
        'id': event, 'mediaId': clip,
        'audio': (io.BytesIO(AUDIO), 'recording.m4a', 'audio/mp4'),
    }, content_type='multipart/form-data').status_code in (200, 201)

    def job():
        return get_db().execute(
            "SELECT id, status FROM llm_jobs WHERE kind='calendar.transcribe_recording'"
        ).fetchone()

    desktop['refuse'] = True
    llm_jobs.process_one(job()['id'])
    assert job()['status'] == 'pending'
    rec = get_db().execute('SELECT transcript_status FROM calendar_recordings WHERE id=?',
                           (clip,)).fetchone()
    assert rec['transcript_status'] != 'error'

    desktop['refuse'] = False
    stt_remote.reset()
    llm_jobs.process_one(job()['id'])
    assert job()['status'] == 'done'
    desc = get_db().execute('SELECT description FROM calendar_events WHERE id=?',
                            (event,)).fetchone()['description']
    assert 'heard it' in desc


def test_health_reports_the_desktop(client, remote, desktop):
    get_db().execute("UPDATE settings SET stt_backend='parakeet'")
    get_db().commit()
    body = client.get('/api/stt/health').get_json()
    assert body['stt_remote'] is True and body['stt_ready'] is True
    desktop['refuse'] = True
    with pytest.raises(service.InferenceUnreachable):
        stt_remote.transcribe(backend='parakeet', model_name=None, device=None,
                              content=AUDIO, filename='a.webm', language=None)
    body = client.get('/api/stt/health').get_json()
    assert body['stt_ready'] is False and body['stt_remote_down']['failures'] == 1


# ------------------------------------------------------- the desktop host

@pytest.fixture
def host(monkeypatch):
    built = []

    def build(backend, model, device):
        built.append((backend, model, device))
        return {'backend': backend, 'model': object(), 'vad': None,
                'model_name': model, 'device': device}

    said = {'raise': None}

    def recognize(handle, content, filename, language):
        if said['raise']:
            raise said['raise']
        return {'text': f"{handle['backend']}:{len(content)}", 'language': language or 'en'}

    monkeypatch.delenv('STT_REMOTE_URL', raising=False)
    monkeypatch.setattr(stt_routes, '_build_stt_backend', build)
    monkeypatch.setattr(stt_routes, '_transcribe_with_handle', recognize)
    stt_host._handles.clear()
    yield stt_host.create_app('stt-secret').test_client(), built, said
    stt_host._handles.clear()


def _send(c, token='stt-secret', **form):
    return c.post('/transcribe', data={
        'audio': (io.BytesIO(AUDIO), 'clip.webm'), **form,
    }, headers={'Authorization': f'Bearer {token}'} if token else {},
        content_type='multipart/form-data')


def test_the_host_wants_its_token(host):
    c, _, _ = host
    assert _send(c, token=None).status_code == 401
    assert _send(c, token='wrong').status_code == 401
    assert c.get('/health').status_code == 200


def test_the_host_recognizes_and_keeps_its_models(host):
    c, built, _ = host
    assert _send(c, backend='parakeet').get_json()['text'] == f'parakeet:{len(AUDIO)}'
    assert _send(c, backend='parakeet').status_code == 200
    assert _send(c, backend='local', model='small', device='cpu').get_json()['text'].startswith('local')
    assert [b[0] for b in built] == ['parakeet', 'local']   # each loaded once


def test_the_host_reports_bad_audio_as_422_and_drops_a_broken_model(host):
    c, built, said = host
    said['raise'] = ValueError('Audio too short or empty')
    assert _send(c).status_code == 422
    said['raise'] = RuntimeError('model fell over')
    assert _send(c).status_code == 500
    said['raise'] = None
    assert _send(c).status_code == 200
    assert len(built) == 2   # rebuilt after the failure, not after the bad audio


def test_the_host_runs_whisper_on_its_own_device_not_the_servers(host, monkeypatch):
    """The Surface's Settings may say cuda; on the desktop the card is
    llama-server's, so the host decides."""
    c, built, _ = host
    monkeypatch.delenv('STT_HOST_DEVICE', raising=False)
    _send(c, backend='local', model='small', device='cuda')
    assert built[-1] == ('local', 'small', 'cpu')
    stt_host._handles.clear()
    monkeypatch.setenv('STT_HOST_DEVICE', 'cuda')
    _send(c, backend='local', model='small', device='cpu')
    assert built[-1] == ('local', 'small', 'cuda')


def test_the_host_refuses_an_unknown_backend(host):
    c, _, _ = host
    assert _send(c, backend='openai').status_code == 400


def test_the_host_will_not_listen_on_the_lan_without_a_token(monkeypatch):
    monkeypatch.delenv('STT_REMOTE_URL', raising=False)
    monkeypatch.setenv('STT_HOST_ADDR', '192.168.1.20')
    monkeypatch.delenv('STT_HOST_TOKEN', raising=False)
    assert stt_host.main() == stt_host.EXIT_CONFIG


def test_the_host_will_not_forward_to_another_host(monkeypatch):
    monkeypatch.setenv('STT_REMOTE_URL', REMOTE)
    assert stt_host.main() == stt_host.EXIT_CONFIG


# -------------------------------------------------- desktop-only features

def test_desktop_features_are_on_by_default(monkeypatch):
    from backend.host import desktop_features
    monkeypatch.delenv('LUNASCHAL_DESKTOP_FEATURES', raising=False)
    assert desktop_features()
    monkeypatch.setenv('LUNASCHAL_DESKTOP_FEATURES', '0')
    assert not desktop_features()


@pytest.mark.parametrize('path', [
    '/api/meetings/start',
    '/api/meetings/01J00000000000000000000MTG/start-transcription',
    '/api/code/tasks',
])
def test_desktop_only_routes_answer_409_on_the_surface(client, monkeypatch, path):
    monkeypatch.setenv('LUNASCHAL_DESKTOP_FEATURES', '0')
    resp = client.post(path, json={})
    assert resp.status_code == 409
    assert resp.get_json()['desktopOnly'] is True


# ----------------------------------------------------- trial beside the desktop

def _started(monkeypatch, **env):
    from backend import app as app_module
    from backend.ai import jobs
    started = []
    monkeypatch.setattr(jobs, 'start_job_worker', lambda: started.append('jobs'))
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    app_module.create_app()
    return started


def test_a_trial_server_drains_its_own_queue_and_nothing_else(monkeypatch):
    # NO_SCHEDULERS is already set for the suite; only the worker starts.
    assert _started(monkeypatch, LUNASCHAL_JOB_WORKER='1') == ['jobs']


def test_without_the_switch_no_schedulers_still_means_none(monkeypatch):
    monkeypatch.delenv('LUNASCHAL_JOB_WORKER', raising=False)
    assert _started(monkeypatch) == []
