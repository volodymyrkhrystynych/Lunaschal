import atexit
import logging
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, jsonify, request, send_from_directory

_listener_log = logging.getLogger('stt.listener')

# Suppress Werkzeug access-log spam from high-frequency polling endpoints
_SILENT_PATHS = {'/api/stt/listener-state', '/api/stt/health', '/api/meetings/active'}

class _SilentPollingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        return not any(p in msg for p in _SILENT_PATHS)

logging.getLogger('werkzeug').addFilter(_SilentPollingFilter())


def _start_listener():
    if not os.environ.get('STT_LISTENER'):
        return
    # Werkzeug debug reloader forks two processes; only start in the child (the real app).
    if os.environ.get('WERKZEUG_RUN_MAIN') != 'true' and os.environ.get('FLASK_DEBUG'):
        return
    stt_dir = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', 'stt'))
    python  = os.path.join(stt_dir, '.venv', 'bin', 'python')
    script  = os.path.join(stt_dir, 'listener.py')
    if not os.path.exists(python) or not os.path.exists(script):
        _listener_log.warning("STT_LISTENER=1 but stt/.venv not found — run: bash stt/setup.sh")
        return
    env = os.environ.copy()
    # Flask serves HTTPS-only in network mode (start-server.sh wires in a
    # Tailscale cert so iOS Safari can access the mic) — without this the
    # listener's defaults (http://127.0.0.1:5000 for both STT_URL, used by
    # /api/transcribe + /api/tts, and LUNASCHAL_URL, used by everything else)
    # get a connection reset and every voice shortcut silently stops working.
    tailscale_hostname = env.get('TAILSCALE_HOSTNAME')
    if tailscale_hostname:
        https_url = f'https://{tailscale_hostname}:5000'
        env.setdefault('STT_URL', https_url)
        env.setdefault('LUNASCHAL_URL', https_url)
    proc = subprocess.Popen([python, script], env=env)
    _listener_log.info("Voice listener started (pid=%d)", proc.pid)
    atexit.register(proc.terminate)

DIST_DIR = os.path.normpath(os.path.join(os.path.dirname(__file__), '..', 'dist'))

_EXEMPT_PATHS = {'/api/health', '/api/auth/status', '/api/auth/login', '/api/auth/logout',
                 # The OAuth provider redirects a browser here that may hold no session
                 # (the phone's sign-in sheet). Its single-use state is the guard.
                 '/api/email/oauth/callback',
                 # A machine reporting a power problem; HOST_ALERT_TOKEN is its
                 # guard, checked in the route (backend/push/host_alerts.py).
                 '/api/push/host-alert',
                 # The wall dashboard's read-only payload; WALL_TOKEN is its guard,
                 # checked in the route (backend/routes/wall.py).
                 '/api/wall'}


def create_app():
    app = Flask(__name__)

    # Werkzeug 3.1 buffers non-file multipart fields in memory and rejects the
    # request with 413 once they exceed max_form_memory_size (500kB by default).
    # Handwritten Paper pages post a large strokes payload; it now travels as a
    # file part (see backend/routes/paper.py), but this headroom keeps any other
    # oversized text field from failing the same way. MAX_CONTENT_LENGTH is left
    # unset on purpose — meeting audio and book uploads are legitimately large.
    app.config['MAX_FORM_MEMORY_SIZE'] = 16 * 1024 * 1024

    from backend.db.connection import init_db
    init_db()

    from backend.ai.service import InferencePaused, refusal

    @app.errorhandler(InferencePaused)
    def _inference_paused(e):
        """One place, rather than a try/except in forty routes.

        503 and not 500: the model is deliberately switched off, which is a
        temporary condition the caller can fix, and the machine-readable flag is
        what lets the UI offer Resume instead of showing a stack trace. Nothing
        the user typed is lost on this path — the entry, transcript, idea or
        message is written before the model is ever consulted.

        `InferenceUnreachable` (llama-server asleep, restarting or loading) is
        a subclass and lands here too, with its own wording and flag: nothing
        in Settings fixes it, so it must not offer Resume.
        """
        message, flags = refusal(e)
        return jsonify({'error': message, **flags}), 503

    from backend.auth import NETWORK_MODE, COOKIE_NAME, is_localhost, decode_token
    from backend.routes import journal, calendar, learning, settings, chat, files, writing, stt, tasks, curated_tags, shortcuts, transcriptions, cookbook, food, spending, fanfic, newspapers, meetings, notebook, paper, lifestyle, ideas, practice, memory, email, notes, weather, jobs, backup, logs, repos, life_wiki, piano, torrent, knowledge, study, apple_health, location, youtube_history
    from backend.routes.settings import _get_settings, _set_sleep_inhibitor, measure_base_gpu_vram
    s = _get_settings()
    if s and s.get('prevent_sleep'):
        _set_sleep_inhibitor(True)
    # Snapshot GPU VRAM already in use (browser, compositor, etc.) before
    # Lunaschal's own models load, so the Settings VRAM budget can account
    # for it instead of assuming the whole card is free.
    measure_base_gpu_vram()
    from backend.routes import auth as auth_routes
    from backend.routes import mobile_sync
    app.register_blueprint(mobile_sync.bp)
    from backend.routes import goals
    app.register_blueprint(goals.bp)
    from backend.routes import code_agent, push
    app.register_blueprint(code_agent.bp)
    app.register_blueprint(push.bp)
    # Every Code-tab state change a person is waiting on becomes a push. A
    # listener rather than a call in the driver, so no path into one of those
    # states can forget it; a no-op until APNS_* is configured.
    from backend.codeagent import tasks as code_tasks
    from backend.push import notify as push_notify
    code_tasks.add_listener(push_notify.task_changed)
    from backend.routes import away, coach, gaming
    app.register_blueprint(coach.bp)
    from backend.routes import activity_state as activity_state_routes
    app.register_blueprint(activity_state_routes.bp)
    app.register_blueprint(gaming.bp)
    app.register_blueprint(away.bp)
    from backend.routes import wall as wall_routes
    app.register_blueprint(wall_routes.bp)
    for bp in (auth_routes.bp, journal.bp, calendar.bp, learning.bp, settings.bp, chat.bp, files.bp, writing.bp, stt.bp, tasks.bp, curated_tags.bp, shortcuts.bp, transcriptions.bp, cookbook.bp, food.bp, spending.bp, fanfic.bp, newspapers.bp, meetings.bp, notebook.files_bp, notebook.bp, paper.bp, lifestyle.bp, ideas.bp, practice.bp, memory.bp, email.bp, notes.bp, weather.bp, jobs.bp, backup.bp, logs.bp, repos.bp, life_wiki.bp, piano.bp, torrent.bp, knowledge.bp, study.bp, apple_health.bp, location.bp, youtube_history.bp):
        app.register_blueprint(bp)

    # Unlike scheduler loops, this is crash recovery for durable rows. It is a
    # no-op on the usual path and safe in tests, where no pending rows exist.
    from backend.chat.compaction import recover_pending
    recover_pending()

    @app.before_request
    def check_auth():
        if not NETWORK_MODE or is_localhost(request):
            return None
        if request.path in _EXEMPT_PATHS or not request.path.startswith('/api/'):
            return None
        server_password = os.environ.get('LUNASCHAL_PASSWORD', '')
        if server_password and request.headers.get('X-Lunaschal-Password') == server_password:
            return None
        token = request.cookies.get(COOKIE_NAME)
        if not token or not decode_token(token):
            return jsonify({'error': 'Unauthorized', 'auth_required': True}), 401

    @app.get('/api/health')
    def health():
        return jsonify({'status': 'ok', 'timestamp': datetime.now(timezone.utc).isoformat()})

    @app.route('/', defaults={'path': ''})
    @app.route('/<path:path>')
    def serve_static(path):
        full = os.path.join(DIST_DIR, path)
        if path and os.path.isfile(full):
            return send_from_directory(DIST_DIR, path)
        return send_from_directory(DIST_DIR, 'index.html')

    _start_listener()
    # The sweeps are daemon loops with no stop signal, so every app that starts
    # them keeps its threads for the life of the process. A process that builds
    # many apps — the test suite builds one per test — piles up two threads per
    # app until thread creation fails and Python aborts, so the suite opts out.
    # Registers every llm_jobs handler. Imported unconditionally, outside the
    # scheduler guard: the test suite skips the daemon loops but still enqueues
    # jobs, and a kind with no handler is recorded as a permanent error rather
    # than retried — so an unregistered registry fails quietly and for good.
    from backend.ai import job_handlers  # noqa: F401

    if os.environ.get('LUNASCHAL_NO_SCHEDULERS') and os.environ.get('LUNASCHAL_JOB_WORKER'):
        # A second server trialled beside the real one (docs/home-server/
        # surface-setup.md): the queue its own captures add to must drain, but
        # nothing nightly, no email, no forum fetches and no reminders, which
        # the first server already does against the same accounts.
        from backend.ai.jobs import start_job_worker
        start_job_worker()
    if not os.environ.get('LUNASCHAL_NO_SCHEDULERS'):
        from backend.fanfic.collections import start_scans
        from backend.fanfic.pacing import start_scheduler
        start_scheduler()
        start_scans()
        from backend.fanfic.alert_scheduler import start_scheduler as start_alert_scheduler
        start_alert_scheduler()
        from backend.ai.jobs import start_job_worker
        start_job_worker()
        from backend.ai.todo_assessment import enqueue_unjudged
        enqueue_unjudged()
        from backend.newspapers.scheduler import start_newspaper_scheduler
        start_newspaper_scheduler()
        from backend.chat_title_scheduler import start_title_scheduler
        start_title_scheduler()
        from backend.notebook_diary_scheduler import start_notebook_diary_scheduler
        start_notebook_diary_scheduler()
        from backend.briefing_scheduler import start_briefing_scheduler
        start_briefing_scheduler()
        from backend.research.repo_scheduler import start_repo_context_scheduler
        start_repo_context_scheduler()
        from backend.research.research_scheduler import start_research_scheduler
        start_research_scheduler()
        from backend.email_scheduler import start_email_scheduler
        start_email_scheduler()
        # Lowest-priority loop in the app: nothing waits on an email image,
        # so it gets its own slow thread rather than a share of anything.
        from backend.email.images import start_image_fetcher
        start_image_fetcher()
        # Needs no llama slot at all — the linkage sweep is string matching —
        # so it polls on its own short cadence and only its daily file purge
        # keeps to a window (07:00–08:00, after the other four).
        from backend.jobs.scheduler import start_jobs_scheduler
        start_jobs_scheduler()
        # Needs no llama slot either — it only reconciles our torrent rows
        # against the client and runs a daily retention sweep (08:00–09:00,
        # after the jobs purge). Skips its whole tick when the container
        # stack isn't running, which is a normal state.
        from backend.torrent.scheduler import start_torrent_scheduler
        start_torrent_scheduler()
        # Last month's movement as a video, 09:00–10:00 (after the torrent
        # purge). Pillow + ffmpeg, no model (backend/location/timelapse.py).
        from backend.location.timelapse_scheduler import start_timelapse_scheduler
        start_timelapse_scheduler()
        # Weather onto new journal and food entries: a network call per entry,
        # no model, woken by each save (backend/weather/entry.py).
        from backend.weather.entry import start_entry_weather_scheduler
        start_entry_weather_scheduler()
        from backend.goals.scheduler import start_scheduler as start_goal_scheduler
        start_goal_scheduler()
        # Merged PRs into the Journal: one GitHub poll every 15 minutes, no
        # model (the summary is an llm_jobs row) — backend/github_prs/.
        from backend.github_prs.scheduler import start_pr_journal_scheduler
        start_pr_journal_scheduler()
        # The Code tab's agent runs one task phase at a time in a container.
        # Idle (one indexed SELECT every 30s) until a task is queued, so it
        # costs nothing on a machine without Docker until someone uses it.
        # Both act on the machine this process runs on, so neither starts on a
        # server that is not the desktop (backend/host.py).
        from backend.host import desktop_features
        if desktop_features():
            from backend.codeagent.worker import start as start_code_agent
            start_code_agent(Path(__file__).resolve().parent.parent)
        from backend.coach.scheduler import start_scheduler as start_coach_scheduler
        start_coach_scheduler()
        # Closes game launchers while today is locked; one /proc scan every
        # few seconds, and a no-op until the lock is switched on.
        if desktop_features():
            from backend.gaming.enforcer import start as start_gaming_lock
            start_gaming_lock()
            # Closes GPU-holding apps and swaps to the roomier preset while the
            # phone is away from Home; idle until switched on (backend/away/).
            from backend.away.scheduler import start as start_away_profile
            start_away_profile()
    return app
