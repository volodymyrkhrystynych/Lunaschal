"""A model server that cannot be reached means "run this later", not "failed".

Once Luna runs on the Surface and llama-server on a desktop that sleeps, a
refused connection is the normal state for hours at a time. Before this, it was
an ordinary exception: every background job attempted that night was recorded
as a permanent error, and a handler that swallowed it was marked `done` with
the work never done. See docs/home-server/README.md.
"""
import httpx
import openai
import pytest
import requests

from backend.ai import jobs, service
from backend.db.connection import get_db

REQ = httpx.Request('POST', 'http://desktop:8080/v1/chat/completions')


@pytest.fixture(autouse=True)
def clean(client):
    service.reset()
    yield
    service.reset()


def connect_refused():
    try:
        raise httpx.ConnectError('[Errno 111] Connection refused', request=REQ)
    except httpx.ConnectError as e:
        raise openai.APIConnectionError(request=REQ) from e


def read_timeout():
    try:
        raise httpx.ReadTimeout('timed out', request=REQ)
    except httpx.ReadTimeout as e:
        raise openai.APITimeoutError(request=REQ) from e


def loading_503():
    resp = httpx.Response(503, request=REQ, json={'error': 'Loading model'})
    raise openai.InternalServerError('Loading model', response=resp, body=None)


def call(raiser, *, priority=service.Priority.INTERACTIVE, lane=service.GPU):
    with service.slot(lane=lane, label='test', priority=priority):
        raiser()


# ------------------------------------------------------------ what counts

@pytest.mark.parametrize('raiser', [
    connect_refused,
    loading_503,
    lambda: (_ for _ in ()).throw(requests.ConnectionError('refused')),
], ids=['connect-refused', 'loading-503', 'requests-connect'])
def test_an_absent_server_becomes_unreachable_which_is_also_a_pause(raiser):
    with pytest.raises(service.InferenceUnreachable) as caught:
        call(raiser)
    # The subclass is the point: every site that already defers on a pause
    # defers on this too, without being edited.
    assert isinstance(caught.value, service.InferencePaused)
    assert service.deferred_reason() == 'unreachable'
    assert service.is_unreachable()


@pytest.fixture
def fake_httpx2(monkeypatch):
    """openai 3.x raises errors from `httpx2`, a fork that shares no class with
    httpx. Not installed here (requirements pin openai below 3), so a stand-in
    with the same names is put where `import httpx2` finds it."""
    import sys
    import types
    mod = types.ModuleType('httpx2')
    mod.ConnectError = type('ConnectError', (Exception,), {})
    mod.ConnectTimeout = type('ConnectTimeout', (Exception,), {})
    mod.ReadError = type('ReadError', (Exception,), {})
    monkeypatch.setitem(sys.modules, 'httpx2', mod)
    return mod


def _wrapped(cause):
    def raiser():
        try:
            raise cause
        except Exception as e:
            raise openai.APIConnectionError(request=REQ) from e
    return raiser


@pytest.mark.parametrize('name', ['ConnectError', 'ConnectTimeout'])
def test_openai_3s_httpx2_connect_failure_is_unreachable(fake_httpx2, name):
    cause = getattr(fake_httpx2, name)('[Errno 111] Connection refused')
    with pytest.raises(service.InferenceUnreachable):
        call(_wrapped(cause), priority=service.Priority.BACKGROUND)
    assert service.deferred_reason() == 'unreachable'


def test_openai_3s_httpx2_drop_mid_reply_stays_an_error(fake_httpx2):
    with pytest.raises(openai.APIConnectionError):
        call(_wrapped(fake_httpx2.ReadError('reset')),
             priority=service.Priority.BACKGROUND)
    assert not service.is_unreachable()


def test_requirements_keep_openai_below_3():
    """The pin is what keeps a fresh install on the httpx the rest of the
    backend imports; the httpx2 branch above is only the fallback."""
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    for name in ('requirements.txt', 'requirements-agent.txt'):
        specs = [l.split('#', 1)[0].strip()
                 for l in (root / name).read_text().splitlines()]
        specs = [s for s in specs if re.match(r'openai\s*[<>=~!]', s)]
        assert len(specs) == 1, f'{name}: expected one openai line, got {specs}'
        assert re.search(r'<\s*3(\.0)*(,|$)', specs[0]), f'{name}: {specs[0]}'


def _dropped_mid_reply():
    try:
        raise httpx.RemoteProtocolError('peer closed connection without sending'
                                        ' complete message body', request=REQ)
    except httpx.RemoteProtocolError as e:
        raise openai.APIConnectionError(request=REQ) from e


def _requests_aborted():
    from urllib3.exceptions import ProtocolError
    raise requests.ConnectionError(ProtocolError('Connection aborted.',
                                                 ConnectionResetError(104, 'reset')))


def _requests_stream_stalled():
    """What `requests`' `iter_content` raises when a streamed body times out:
    urllib3's ReadTimeoutError re-wrapped as a ConnectionError (the Code-agent
    proxy reads llama-server this way)."""
    from urllib3.exceptions import ReadTimeoutError
    raise requests.ConnectionError(ReadTimeoutError(None, None, 'Read timed out.'))


@pytest.mark.parametrize('raiser', [
    _dropped_mid_reply,
    lambda: (_ for _ in ()).throw(httpx.ReadError('connection reset', request=REQ)),
    _requests_aborted,
    _requests_stream_stalled,
], ids=['httpx-remote-protocol', 'httpx-read-error', 'requests-aborted',
        'requests-stream-read-timeout'])
def test_a_connection_dropped_after_it_was_accepted_stays_an_error(raiser):
    """Most often llama-server crashing on this input: requeued as "later", the
    job would crash the server again on every retry, forever."""
    with pytest.raises(Exception) as caught:
        call(raiser, priority=service.Priority.BACKGROUND)
    assert not isinstance(caught.value, service.InferencePaused)
    assert not service.is_unreachable()
    assert service.deferred_reason() is None


def test_a_read_timeout_stays_an_error():
    """A connected model that hangs must not turn into an endless requeue."""
    with pytest.raises(openai.APITimeoutError):
        call(read_timeout)
    assert not service.is_unreachable()
    assert service.deferred_reason() is None


def test_an_ordinary_failure_stays_an_error():
    with pytest.raises(ValueError):
        call(lambda: (_ for _ in ()).throw(ValueError('bad json')))
    assert not service.is_unreachable()


def test_a_proxy_upstream_503_counts():
    from backend.codeagent.proxy import UpstreamError

    def upstream():
        err = UpstreamError('llama-server answered 503: Loading model')
        err.status_code = 503
        raise err

    with pytest.raises(service.InferenceUnreachable):
        call(upstream)


# ----------------------------------------------------------- the backoff

def test_the_backoff_doubles_and_caps():
    waits = []
    for _ in range(6):
        with pytest.raises(service.InferenceUnreachable):
            call(connect_refused)
        waits.append(service.unreachable_state()['retryIn'])
    assert waits[0] == pytest.approx(30, abs=1)
    assert waits[1] == pytest.approx(60, abs=1)
    assert waits[2] == pytest.approx(120, abs=1)
    assert waits[-1] == pytest.approx(service.UNREACHABLE_BACKOFF_MAX, abs=1)
    assert service.unreachable_state()['failures'] == 6


def test_background_calls_are_refused_without_trying_while_backing_off():
    with pytest.raises(service.InferenceUnreachable):
        call(connect_refused)

    attempts = []
    service.clear_deferral()
    with pytest.raises(service.InferenceUnreachable):
        call(lambda: attempts.append('tried'), priority=service.Priority.BACKGROUND)
    assert attempts == []
    assert service.deferred_reason() == 'unreachable'


def test_an_interactive_call_always_tries_and_its_success_clears_the_state():
    with pytest.raises(service.InferenceUnreachable):
        call(connect_refused)

    attempts = []
    call(lambda: attempts.append('tried'))
    assert attempts == ['tried']
    assert not service.is_unreachable()
    assert service.unreachable_state() is None


def test_the_state_is_in_the_activity_log_and_status():
    with pytest.raises(service.InferenceUnreachable):
        call(connect_refused)
    kinds = [e['kind'] for e in service.recent_events()]
    assert 'unreachable' in kinds
    assert service.status()['unreachable']['failures'] == 1
    assert service.counters()['unreachable'] == 1

    call(lambda: None)
    assert 'reachable' in [e['kind'] for e in service.recent_events()]


# ------------------------------------------------------------- the queue

def _job(job_id):
    return get_db().execute('SELECT * FROM llm_jobs WHERE id=?', (job_id,)).fetchone()


def test_a_job_that_cannot_reach_the_server_stays_pending():
    @jobs.handler('test.unreachable_raises')
    def _raises(target_id, payload):
        call(connect_refused, priority=None)

    job_id = jobs.enqueue('test.unreachable_raises', 'e1')
    assert jobs.process_one(job_id) == {'ok': False, 'error': 'unreachable'}
    row = _job(job_id)
    assert row['status'] == 'pending'
    assert row['error'] is None
    assert row['cancels'] == 0


def test_a_handler_that_swallows_it_is_requeued_not_marked_done():
    @jobs.handler('test.unreachable_swallowed')
    def _swallows(target_id, payload):
        try:
            call(connect_refused, priority=None)
        except Exception:                           # noqa: BLE001 — the point
            pass

    job_id = jobs.enqueue('test.unreachable_swallowed', 'e2')
    jobs.process_one(job_id)
    assert _job(job_id)['status'] == 'pending'


def test_a_follow_up_that_cannot_reach_the_server_does_not_requeue_its_parent():
    """A job run inside another (an inline enqueue) keeps its refusal to itself.

    Found by the journal's metadata job, which queues to-do extraction: run
    inline, the extraction's refusal was left on the thread, and the finished
    metadata job read it as its own and requeued."""
    @jobs.handler('test.child_unreachable')
    def _child(target_id, payload):
        try:
            call(connect_refused, priority=None)
        except Exception:                           # noqa: BLE001
            pass

    child = {}

    @jobs.handler('test.parent_finishes')
    def _parent(target_id, payload):
        child['id'] = jobs.enqueue('test.child_unreachable', target_id)
        jobs.process_one(child['id'])

    parent_id = jobs.enqueue('test.parent_finishes', 'p1')
    assert jobs.process_one(parent_id) == {'ok': True}
    assert _job(parent_id)['status'] == 'done'
    assert _job(child['id'])['status'] == 'pending'


def test_cpu_work_behind_it_still_runs_and_the_job_runs_once_reachable(monkeypatch):
    reachable = {'yes': False}
    ran = []

    @jobs.handler('test.needs_the_server')
    def _gpu(target_id, payload):
        def go():
            if not reachable['yes']:
                connect_refused()
            ran.append(target_id)
        call(go, priority=None)

    @jobs.handler('test.cpu_after')
    def _cpu(target_id, payload):
        with service.slot(lane=service.CPU, label='cpu'):
            ran.append(target_id)

    gpu_id = jobs.enqueue('test.needs_the_server', 'g')
    jobs.enqueue('test.cpu_after', 'c')

    deferred: set[str] = set()
    jobs.drain_once(deferred)       # unreachable: set aside
    # The CPU job is refused too while backing off, since it is the same
    # server; once the backoff runs out it gets its turn.
    monkeypatch.setattr(service, 'is_unreachable', lambda: False)
    jobs.drain_once(deferred)
    assert ran == ['c']
    assert gpu_id in deferred

    reachable['yes'] = True
    deferred.clear()                # what the worker loop does when it lifts
    jobs.drain_once(deferred)
    assert ran == ['c', 'g']
    assert _job(gpu_id)['status'] == 'done'


# ------------------------------------------------------ what a person sees

def test_an_interactive_route_answers_503_with_its_own_flag(client, monkeypatch):
    from backend.routes import journal as journal_routes

    def unreachable(*a, **k):
        call(connect_refused)

    entry_id = client.post('/api/journal', json={'content': 'Raw words.'}).get_json()['id']
    get_db().execute("UPDATE journal_entries SET raw_content='Raw words.' WHERE id=?",
                     (entry_id,))
    get_db().commit()
    monkeypatch.setattr(journal_routes, 'polish_journal_entry', unreachable)

    r = client.post(f'/api/journal/{entry_id}/polish')

    assert r.status_code == 503
    body = r.get_json()
    assert body['inferenceUnreachable'] is True
    assert 'inferencePaused' not in body, 'nothing in Settings fixes this'
    assert body['error'] == service.UNREACHABLE_MESSAGE


def test_a_polish_that_could_not_reach_the_server_says_so(client, monkeypatch):
    """The polish route reports through `PolishUnavailable`, not the handler."""
    from backend.ai import journal as journal_ai

    entry_id = client.post('/api/journal', json={'content': 'Raw words.'}).get_json()['id']
    get_db().execute("UPDATE journal_entries SET raw_content='Raw words.' WHERE id=?",
                     (entry_id,))
    get_db().commit()
    monkeypatch.setattr(journal_ai, 'chat_json',
                        lambda *a, **k: call(connect_refused), raising=False)
    monkeypatch.setattr(journal_ai, 'chat_text',
                        lambda *a, **k: call(connect_refused), raising=False)

    r = client.post(f'/api/journal/{entry_id}/polish')

    assert r.status_code == 503
    assert r.get_json().get('inferenceUnreachable') is True


def test_the_sdk_does_not_retry_on_its_own():
    """Its retries multiplied the connect timeout before the service's backoff
    ever saw the failure."""
    from backend.ai.provider import get_llama_client
    client = get_llama_client({'llama_url': 'http://192.0.2.1:8080'})
    assert client.max_retries == 0
