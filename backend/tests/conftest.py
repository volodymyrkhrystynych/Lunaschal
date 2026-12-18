"""Shared pytest fixtures for the backend suite.

The app uses a single module-global SQLite connection (`backend.db.connection`).
The `client` fixture points that connection at a throwaway per-test database so
route handlers can be exercised end-to-end against a real (empty) schema without
touching the developer's `./data/lunaschal.db`.
"""
import os
import shutil

import pytest

from backend.db import connection

# `create_app()` starts the chat-title and briefing sweeps as daemon threads that
# never stop. One app per test means two more threads per test, which exhausts the
# process partway through the suite ("Fatal Python error: Aborted"). No test needs
# them — the sweep bodies are called directly where they're under test.
os.environ.setdefault('LUNASCHAL_NO_SCHEDULERS', '1')


@pytest.fixture(scope='session')
def _schema_template(tmp_path_factory):
    """One initialized database, built once, copied per test.

    `init_db()` is the full schema plus every `_ensure_*` migration — about 150 ms,
    which is fine once and far too much 1,500 times.
    """
    path = tmp_path_factory.mktemp('schema') / 'template.db'
    prev_path, prev_conn = connection._DB_PATH, connection._conn
    connection._DB_PATH, connection._conn = str(path), None
    try:
        connection.init_db()
    finally:
        if connection._conn is not None:
            # Closing checkpoints the WAL back into the file, so the copy below
            # is the whole database rather than an empty shell beside a -wal.
            connection._conn.close()
        connection._DB_PATH, connection._conn = prev_path, prev_conn
    return path


@pytest.fixture(autouse=True)
def no_open_meteo():
    """Weather is fetched from Open-Meteo, and now also as a background job
    after every journal or food save. Under `run_jobs_sync` that job runs
    inline, so without this a food test would quietly make a real network call
    (and wait out its timeout offline). Tests that want weather patch the fetch
    themselves; their patch is applied after this one and wins."""
    def offline(*args, **kwargs):
        raise RuntimeError('Open-Meteo is not reachable from tests')

    # The HTTP call rather than fetch_hourly, so the parsing tests that mock
    # requests.get still exercise the real parser.
    #
    # Its own MonkeyPatch, not the `monkeypatch` fixture: an autouse fixture
    # that requests `monkeypatch` sets it up before `client`, so it would be
    # undone only *after* client's teardown — leaving a test's patched clock or
    # sleep in place while that teardown waits for background work to drain.
    patch = pytest.MonkeyPatch()
    patch.setattr('backend.weather.fetch.requests.get', offline)
    yield
    patch.undo()


@pytest.fixture(autouse=True)
def no_llama_server():
    """No test reaches a real llama-server, even on a machine running one.

    A test that stubs one model call and not another used to send the other to
    whatever was listening on :8080 — nothing on CI, so the call failed and the
    test passed, but the developer's own model on a workstation, so the result
    depended on what it happened to write. That is how the tailoring tests went
    flaky: they stub `tailor.chat_json`, and the reviewer pass in
    `draft_review` made a real call whose output replaced the stubbed draft
    about half the time. Now every machine behaves like CI: the client points
    at a port nothing listens on and does not retry, so an unstubbed call
    fails at once with a connection error.

    Patched in each module that imports the factory by name, since patching
    `provider` alone would not reach those copies. A test that stubs the client
    itself still wins: its patch is applied after this autouse one.

    That connection error is now classified as an unreachable server, which
    leaves two marks behind: the thread's deferral reason and the service's
    backoff. Both are cleared on either side of every test, or one test's
    unstubbed call makes a later test's job look deferred (the metadata handler
    then skips queueing to-do extraction) and refuses its background calls.
    """
    import openai
    from backend.ai import service

    def offline_client(config=None):
        return openai.OpenAI(base_url='http://127.0.0.1:9/v1', api_key='llama', max_retries=0)

    def forget_unreachable():
        service.clear_deferral()
        with service._unreachable_lock:
            service._unreachable = None

    patch = pytest.MonkeyPatch()
    for module in ('backend.ai.provider', 'backend.ai.llm',
                   'backend.ai.embeddings', 'backend.ai.audio_description'):
        patch.setattr(f'{module}.get_llama_client', offline_client)
    forget_unreachable()
    yield
    patch.undo()
    forget_unreachable()


@pytest.fixture(autouse=True)
def isolated_db(tmp_path, _schema_template):
    """No test touches ./data/lunaschal.db, whether it asks for a DB or not.

    `get_db()` opens the configured path lazily and never runs the schema, so a
    test that only calls a helper — no `client` fixture in sight — used to open
    the developer's real database and quietly depend on whatever happened to be
    in it. That worked for as long as every table a helper touched already
    existed there; it stopped working the moment one didn't, and it was always
    one stray write away from being worse than a broken test.

    `client` reuses this same database rather than building its own; the point
    here is that the ambient default is already safe.
    """
    path = tmp_path / 'ambient.db'
    shutil.copyfile(_schema_template, path)
    prev_path, prev_conn = connection._DB_PATH, connection._conn
    connection._DB_PATH, connection._conn = str(path), None
    try:
        yield
    finally:
        if connection._conn is not None:
            try:
                connection._conn.close()
            except Exception:
                pass
        connection._DB_PATH, connection._conn = prev_path, prev_conn


@pytest.fixture
def run_jobs_sync(monkeypatch):
    """Run queued background model work inline instead of on the worker.

    Replaces the old per-module `monkeypatch.setattr(mod, 'run_bg', ...)`. The
    row is still written, so a test may assert the job was queued *and* see its
    effect — which the run_bg patches could not do, since that queue kept no
    record of anything.
    """
    from backend.ai import jobs
    from backend.ai import job_handlers  # noqa: F401  (registers the handlers)

    real = jobs.enqueue

    def immediate(kind, target_id=None, payload=None, *, commit=True):
        job_id = real(kind, target_id, payload, commit=commit)
        if job_id is not None:
            jobs.process_one(job_id)
        return job_id

    monkeypatch.setattr(jobs, 'enqueue', immediate)
    return jobs


@pytest.fixture
def queued_jobs(monkeypatch):
    """Record what would be queued, without running any of it."""
    from backend.ai import jobs

    recorded = []

    def record(kind, target_id=None, payload=None, *, commit=True):
        recorded.append({'kind': kind, 'target_id': target_id,
                         'payload': payload or {}})
        return None

    monkeypatch.setattr(jobs, 'enqueue', record)
    return recorded


@pytest.fixture
def client(isolated_db):
    """Reuses `isolated_db`'s already-copied schema DB rather than pointing at
    a second fresh path — this used to write a full extra ~1MB copy of the
    template per test (`init_db()` in `create_app()` doesn't know one already
    exists here), and across ~2,000 tests that alone was enough to fill a
    tmpfs-backed /tmp."""
    if connection._conn is not None:
        try:
            connection._conn.close()
        except Exception:
            pass
        connection._conn = None

    from backend.app import create_app
    app = create_app()
    app.config.update(TESTING=True)
    try:
        with app.test_client() as c:
            yield c
    finally:
        # Four things run jobs on background threads against this same
        # module-global connection — the research worker, the llm_jobs worker
        # (journal polish, metadata, transcription, workout parsing…), a chat
        # reply generating via backend/delegate/runs.py, and the voice-draft
        # pipeline's own executor (backend/journal/voice_drafts.py). A test
        # that triggers any of them can outlive its own teardown, and closing
        # the connection underneath a thread mid-query segfaults the
        # interpreter rather than raising. Stop the work before taking its
        # database away.
        from backend.ai import jobs as llm_jobs
        from backend.delegate import runs
        from backend.research import worker
        from backend.journal import voice_drafts
        from backend.jobs import queue as job_queue, triager as job_triager
        from backend.routes import journal as journal_routes
        worker.cancel()
        worker.wait_idle(timeout=15.0)
        # Not an executor: the journal's title-metadata wait is a bare daemon
        # thread (it cannot share the job worker with the captioning jobs it
        # waits on without deadlocking), so it needs draining by name. It polls
        # the connection closed below — this is the one that actually
        # segfaulted a run.
        journal_routes.cancel_metadata_waits()
        journal_routes.wait_metadata_idle(timeout=15.0)
        llm_jobs.reset()
        runs.wait_idle(timeout=15.0)
        voice_drafts.wait_idle(timeout=15.0)
        job_queue.wait_idle(timeout=15.0)
        job_triager.wait_idle(timeout=15.0)
        if connection._conn is not None:
            connection._conn.close()
            connection._conn = None
