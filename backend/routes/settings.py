import json
import os
import random
import signal
import subprocess
import time
import urllib.request
from flask import Blueprint, jsonify, request
from backend.auth import NETWORK_MODE
from backend.db.connection import build_update, get_db
from backend.geo import parse_coord
from backend.github_prs.sync import parse_repos, stored_repos
from backend.research.web import SEARCH_PROVIDERS

_sleep_inhibitor: subprocess.Popen | None = None
_INHIBIT_WHO = 'Lunaschal'


def _kill_orphaned_inhibitors() -> None:
    """Kill any systemd-inhibit processes tagged with our --who marker.

    The Werkzeug --debug reloader (and crashes) can kill this process
    without running atexit handlers, orphaning the systemd-inhibit child
    (reparented to init) and leaking a permanent sleep-block lock that a
    later process's in-memory _sleep_inhibitor handle can't see or clear.
    Sweeping by command line instead of relying on that handle lets us
    clean up locks left behind by prior process instances too.
    """
    try:
        out = subprocess.run(
            ['pgrep', '-f', f'systemd-inhibit --what=sleep:idle --who={_INHIBIT_WHO}'],
            capture_output=True, text=True,
        )
    except FileNotFoundError:
        return
    for pid in out.stdout.split():
        try:
            os.kill(int(pid), signal.SIGTERM)
        except (ValueError, ProcessLookupError):
            pass


def _set_sleep_inhibitor(enabled: bool) -> None:
    global _sleep_inhibitor
    _kill_orphaned_inhibitors()
    if enabled:
        _sleep_inhibitor = subprocess.Popen(
            ['systemd-inhibit', '--what=sleep:idle', f'--who={_INHIBIT_WHO}',
             '--why=Server mode active', '--mode=block', 'sleep', 'infinity'],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    else:
        _sleep_inhibitor = None

bp = Blueprint('settings', __name__, url_prefix='/api/settings')


def _get_settings():
    row = get_db().execute('SELECT * FROM settings LIMIT 1').fetchone()
    return dict(row) if row else None


@bp.get('')
def get_settings():
    s = _get_settings()
    if not s:
        return jsonify(None)
    return jsonify({
        'llamaUrl': s.get('llama_url'),
        'llamaModel': s.get('llama_model'),
        # Empty means journal photo captioning stays off — see backend/ai/images.py.
        'llamaVisionModel': s.get('llama_vision_model') or '',
        # Empty means audio description stays off — see backend/ai/audio_description.py.
        'llamaAudioModel': s.get('llama_audio_model') or '',
        # Whether the chat model itself reads photos attached to a message.
        # Needs an mmproj on the chat preset — see backend/ai/provider.py.
        'llamaChatVision': bool(s.get('llama_chat_vision', 0)),
        'llmThinking': bool(s.get('llm_thinking', 0)),
        'autoRotatePhotos': bool(s.get('auto_rotate_photos', 1)),
        'llmMaxTokens': s.get('llm_max_tokens') or 4096,
        # No llmNumCtx: the context window is fixed when llama-server loads the
        # model (ctx-size in llama/presets.ini), not settable per request.
        'hasHfToken': bool(s.get('hf_token')),
        'networkMode': NETWORK_MODE,
        'networkCode': s.get('network_code') if NETWORK_MODE else None,
        'sttPasteKey': s.get('stt_paste_key'),
        'sttVoiceKey': s.get('stt_voice_key'),
        'sttJournalKey': s.get('stt_journal_key'),
        'sttScreenshotKey': s.get('stt_screenshot_key'),
        'sttBackend': s.get('stt_backend'),
        'ttsBackend': s.get('tts_backend'),
        'whisperModel': s.get('whisper_model'),
        'sttDevice': s.get('stt_device'),
        'voicePipelineEnabled': bool(s.get('voice_pipeline_enabled', 1)),
        'transcribePolishEnabled': bool(s.get('transcribe_polish_enabled', 1)),
        'preventSleep': bool(s.get('prevent_sleep', 0)),
        # Read-only here: the switch has a side effect on the router, so it
        # is written through /inference/pause rather than PATCH /ai.
        'inferencePaused': bool(s.get('inference_paused', 0)),
        'inferencePausedAt': s.get('inference_paused_at'),
        'meetingEchoCancel': bool(s.get('meeting_echo_cancel', 0)),
        'briefingEnabled': bool(s.get('briefing_enabled', 1)),
        'briefingHour': s.get('briefing_hour') if s.get('briefing_hour') is not None else 5,
        'briefingModel': s.get('briefing_model'),
        'briefingThinking': bool(s.get('briefing_thinking', 0)),
        'briefingMaxTokens': s.get('briefing_max_tokens') or 16384,
        'briefingThinkingBudget': s.get('briefing_thinking_budget') or 49152,
        'websearchSearchProvider': s.get('websearch_search_provider') or '',
        # Never echo the key itself back to the client.
        'hasWebsearchSearchKey': bool(s.get('websearch_search_key')),
        'websearchSearxngUrl': s.get('websearch_searxng_url') or '',
        'repoContextEnabled': bool(s.get('repo_context_enabled', 1)),
        'repoContextHour': (
            s.get('repo_context_hour') if s.get('repo_context_hour') is not None else 3
        ),
        'codeWikiArticles': (
            s.get('code_wiki_articles') if s.get('code_wiki_articles') is not None else 6
        ),
        'researchEnabled': bool(s.get('research_enabled', 0)),
        'researchSearchProvider': s.get('research_search_provider') or '',
        # Never the key itself, following hasHfToken.
        'hasResearchSearchKey': bool(s.get('research_search_key')),
        'researchSearxngUrl': s.get('research_searxng_url') or '',
        # The Code tab agent's web research, through Tavily on its own key
        # (backend/codeagent/lookups.py). The key never comes back out.
        'codeAgentWeb': bool(s.get('code_agent_web', 1)),
        'hasCodeAgentTavilyKey': bool(s.get('code_agent_tavily_key')),
        # Wall-clock budgets. Defaults live in backend/delegate/limits.py and
        # are repeated here the way briefingMaxTokens' is — the route answers
        # for a settings row that predates the columns.
        'chatTimeoutEnabled': bool(s.get('chat_timeout_enabled', 1)),
        'chatTimeoutSeconds': s.get('chat_timeout_seconds') or 900,
        'researchTimeoutEnabled': bool(s.get('research_timeout_enabled', 1)),
        'researchSearchTimeoutSeconds': s.get('research_search_timeout_seconds') or 120,
        'researchDeepTimeoutSeconds': s.get('research_deep_timeout_seconds') or 600,
        'hasGoogleOauthClient': bool(s.get('google_oauth_client_id')) and bool(s.get('google_oauth_client_secret')),
        'hasMicrosoftOauthClient': bool(s.get('microsoft_oauth_client_id')) and bool(s.get('microsoft_oauth_client_secret')),
        'emailSyncEnabled': bool(s.get('email_sync_enabled', 1)),
        'emailSyncIntervalMinutes': s.get('email_sync_interval_minutes') or 15,
        'weatherDefaultLat': s.get('weather_default_lat'),
        'weatherDefaultLon': s.get('weather_default_lon'),
        'weatherDefaultLabel': s.get('weather_default_label') or '',
        # Tailored-resume retention. Defaults repeated from
        # backend/jobs/retention.py for a settings row predating the columns.
        'jobTriageEnabled': bool(s.get('job_triage_enabled', 1)),
        'jobRetentionDays': s.get('job_retention_days') or 180,
        'jobPurgeOnRejection': bool(s.get('job_purge_on_rejection', 1)),
        'jobRejectionGraceDays': (
            s.get('job_rejection_grace_days')
            if s.get('job_rejection_grace_days') is not None else 30
        ),
        # The key itself never leaves the server, same as the Google secret
        # above — the UI only needs to know whether Adzuna is configured.
        'hasAdzunaCredentials': bool(s.get('adzuna_app_id')) and bool(s.get('adzuna_app_key')),
        # Torrent stack. Defaults repeated for a settings row predating the
        # columns, same as the job ones above. The qBittorrent WebUI
        # password never comes back out — only whether one is set. The
        # ProtonVPN key is not here at all: it lives in torrent/.env.
        'torrentClientUrl': s.get('torrent_client_url') or 'http://127.0.0.1:8081',
        'torrentUsername': s.get('torrent_username') or '',
        'hasTorrentPassword': bool(s.get('torrent_password')),
        'torrentVpnUrl': s.get('torrent_vpn_url') or 'http://127.0.0.1:8000',
        'torrentRequireVpn': bool(s.get('torrent_require_vpn', 1)),
        'torrentDefaultRetentionDays': s.get('torrent_default_retention_days') or 0,
        'torrentDefaultRatioLimit': s.get('torrent_default_ratio_limit'),
        'torrentDefaultSeedingMinutes': s.get('torrent_default_seeding_minutes'),
        'knowledgeRoot': s.get('knowledge_root') or '',
        # Merged PRs filed into the Journal (backend/github_prs/). Read
        # through github_agent_token, so a private one needs that token.
        'prJournalRepos': stored_repos(s.get('pr_journal_repos')),
        'hasGithubToken': bool((s.get('github_agent_token') or '').strip()),
    })


@bp.patch('/ai')
def update_ai():
    body = request.json or {}
    field_map = {
        'llamaUrl': 'llama_url', 'llamaModel': 'llama_model',
        'llamaVisionModel': 'llama_vision_model',
        'llamaAudioModel': 'llama_audio_model',
        'llamaChatVision': 'llama_chat_vision',
        'llmThinking': 'llm_thinking',
        'autoRotatePhotos': 'auto_rotate_photos',
        'llmMaxTokens': 'llm_max_tokens',
        'sttPasteKey': 'stt_paste_key', 'sttVoiceKey': 'stt_voice_key', 'sttJournalKey': 'stt_journal_key',
        'sttScreenshotKey': 'stt_screenshot_key',
        'sttBackend': 'stt_backend', 'ttsBackend': 'tts_backend',
        'whisperModel': 'whisper_model', 'sttDevice': 'stt_device',
        'hfToken': 'hf_token',
        'voicePipelineEnabled': 'voice_pipeline_enabled',
        'transcribePolishEnabled': 'transcribe_polish_enabled',
        'preventSleep': 'prevent_sleep',
        'meetingEchoCancel': 'meeting_echo_cancel',
        'briefingEnabled': 'briefing_enabled',
        'briefingHour': 'briefing_hour',
        'briefingModel': 'briefing_model',
        'briefingThinking': 'briefing_thinking',
        'briefingMaxTokens': 'briefing_max_tokens',
        'briefingThinkingBudget': 'briefing_thinking_budget',
        'repoContextEnabled': 'repo_context_enabled',
        'repoContextHour': 'repo_context_hour',
        'codeWikiArticles': 'code_wiki_articles',
        'researchEnabled': 'research_enabled',
        'researchSearchProvider': 'research_search_provider',
        'researchSearchKey': 'research_search_key',
        'researchSearxngUrl': 'research_searxng_url',
        'codeAgentWeb': 'code_agent_web',
        'codeAgentTavilyKey': 'code_agent_tavily_key',
        'chatTimeoutEnabled': 'chat_timeout_enabled',
        'chatTimeoutSeconds': 'chat_timeout_seconds',
        'researchTimeoutEnabled': 'research_timeout_enabled',
        'researchSearchTimeoutSeconds': 'research_search_timeout_seconds',
        'researchDeepTimeoutSeconds': 'research_deep_timeout_seconds',
        # No context-window field at all: llama-server allocates the KV cache when
        # it loads the model, so the window is a serving-config concern
        # (llama/presets.ini), not a per-request one.
        'websearchSearchProvider': 'websearch_search_provider',
        'websearchSearchKey': 'websearch_search_key',
        'websearchSearxngUrl': 'websearch_searxng_url',
        'googleOauthClientId': 'google_oauth_client_id',
        'googleOauthClientSecret': 'google_oauth_client_secret',
        'microsoftOauthClientId': 'microsoft_oauth_client_id',
        'microsoftOauthClientSecret': 'microsoft_oauth_client_secret',
        'emailSyncEnabled': 'email_sync_enabled',
        'emailSyncIntervalMinutes': 'email_sync_interval_minutes',
        'weatherDefaultLat': 'weather_default_lat',
        'weatherDefaultLon': 'weather_default_lon',
        'weatherDefaultLabel': 'weather_default_label',
        'jobTriageEnabled': 'job_triage_enabled',
        'jobRetentionDays': 'job_retention_days',
        'jobPurgeOnRejection': 'job_purge_on_rejection',
        'jobRejectionGraceDays': 'job_rejection_grace_days',
        'adzunaAppId': 'adzuna_app_id',
        'adzunaAppKey': 'adzuna_app_key',
        # No torrentClientUrl / torrentVpnUrl here on purpose. Those are not
        # settings — they are where torrent/docker-compose.yml publishes, and a
        # writable field for them is a false affordance: it looks like the fix
        # for a port conflict while being unable to move what Docker binds.
        # The GET still reports them so the panel can show where Lunaschal
        # looks; the column stays the source of truth for a non-default setup.
        'torrentUsername': 'torrent_username',
        'torrentPassword': 'torrent_password',
        'torrentRequireVpn': 'torrent_require_vpn',
        'torrentDefaultRetentionDays': 'torrent_default_retention_days',
        'torrentDefaultRatioLimit': 'torrent_default_ratio_limit',
        'torrentDefaultSeedingMinutes': 'torrent_default_seeding_minutes',
        'prJournalRepos': 'pr_journal_repos',
    }
    updates: dict = {'updated_at': int(time.time())}
    for camel, snake in field_map.items():
        if camel in body:
            value = body[camel]
            if camel in ('briefingThinking', 'llmThinking', 'repoContextEnabled',
                         'researchEnabled', 'llamaChatVision', 'chatTimeoutEnabled',
                         'researchTimeoutEnabled', 'torrentRequireVpn', 'codeAgentWeb'):
                # Stored as 0/1 — Gemma 4's thinking channel is on or off, with no
                # graded levels to validate against.
                value = 1 if value else 0
            elif camel in ('briefingMaxTokens', 'llmMaxTokens'):
                # Clamp to a sane range; guards against a fat-fingered 0 that
                # would truncate every reply, or an absurd value.
                try:
                    value = max(256, min(65536, int(value)))
                except (TypeError, ValueError):
                    continue
            elif camel == 'briefingThinkingBudget':
                # A budget under a few hundred tokens cuts most thinks off
                # mid-thought, which measurably hurts the answer. The ceiling
                # is the output length Qwen's model card gives for its
                # hardest problems.
                try:
                    value = max(256, min(81920, int(value)))
                except (TypeError, ValueError):
                    continue
            elif camel in ('chatTimeoutSeconds', 'researchSearchTimeoutSeconds',
                           'researchDeepTimeoutSeconds'):
                # Floor of 30s: anything less times out before a local model
                # has finished loading the prompt, which would read as the
                # feature being broken. Ceiling of two hours — past that the
                # timeout is not doing anything the enable flag doesn't.
                try:
                    value = max(30, min(7200, int(value)))
                except (TypeError, ValueError):
                    continue
            elif camel in ('researchSearchProvider', 'websearchSearchProvider'):
                # 400 rather than the `continue` the numeric fields use: a
                # provider silently not stored is how the app spent months
                # unable to search while Settings showed the value as "None".
                # `str(...)` before `.strip()`: a non-string body value (a
                # number, a list, an object) has no `.strip`, and the
                # AttributeError became a 500 where this branch's whole point
                # is to answer 400 with the reason.
                value = '' if value is None else str(value).strip().lower()
                if value not in SEARCH_PROVIDERS:
                    return jsonify({'error': f'Unknown search provider: {value!r}'}), 400
            elif camel == 'prJournalRepos':
                try:
                    value = json.dumps(parse_repos(value))
                except ValueError as e:
                    return jsonify({'error': str(e)}), 400
            elif camel in ('weatherDefaultLat', 'weatherDefaultLon'):
                value = parse_coord(value)
                if value is None:
                    continue
            updates[snake] = value
    from backend.ai.provider import get_model
    previous_model = get_model()
    db = get_db()
    s = _get_settings()
    now = int(time.time())
    if s:
        build_update(db, 'settings', updates, 'id=1')
    else:
        updates['created_at'] = now
        updates['id'] = 1
        cols = ', '.join(updates)
        ph = ', '.join('?' * len(updates))
        db.execute(f'INSERT INTO settings({cols}) VALUES ({ph})', list(updates.values()))
    db.commit()
    if 'preventSleep' in body:
        _set_sleep_inhibitor(bool(body['preventSleep']))
    if get_model() != previous_model:
        # Every chat preset is a GPU preset ([qwen36], [qwen4]) and the card
        # holds one. The router evicts by count, not by VRAM, so the old alias
        # would otherwise stay resident and the new one fail to load beside it.
        # Best effort, like the pause's unload: a router that is down has
        # nothing loaded to free.
        _router_post('/models/unload', {'model': previous_model})
    return jsonify({'success': True})


@bp.post('/regenerate-code')
def regenerate_code():
    code = str(random.randint(100000, 999999))
    db = get_db()
    db.execute('UPDATE settings SET network_code=?, updated_at=? WHERE id=1', (code, int(time.time())))
    db.commit()
    return jsonify({'networkCode': code})


@bp.get('/llama-models')
def llama_models():
    """The router's known presets (llama/presets.ini) and whether each is loaded.

    Deliberately no VRAM estimate per model: with expert tensors split between
    GPU and system RAM, a model's GPU footprint is set by `n-cpu-moe`, the KV
    cache and the batch size — not by its file size. The old
    file-size-times-1.2 heuristic would be off by more than 10 GB here, so the
    VRAM panel reads the GPU live instead (see `/gpu-vram`).
    """
    s = _get_settings()
    llama_url = (s.get('llama_url') if s else None) or 'http://localhost:8080'
    try:
        from backend.ai.provider import llama_headers
        req = urllib.request.Request(f'{llama_url}/models',
                                     headers={'Accept': 'application/json', **llama_headers()})
        with urllib.request.urlopen(req, timeout=3) as r:
            data = json.loads(r.read())
        models = []
        for m in data.get('data', []):
            status = m.get('status') or {}
            arch = m.get('architecture') or {}
            models.append({
                'name': m.get('id'),
                'status': status.get('value') or 'unknown',
                'inputModalities': arch.get('input_modalities') or ['text'],
                # Present only once a model is loaded and its child process has
                # reported back; None otherwise.
                'contextLength': m.get('n_ctx'),
            })
        return jsonify(models)
    except Exception:
        return jsonify([])


def _router_post(path: str, body: dict, timeout: float = 10.0) -> tuple[bool, str | None]:
    """POST to llama-server's router. Returns (ok, error) — never raises.

    A router that is down, or that has already unloaded the model, is not a
    failure of the thing the caller is doing: the pause flag is the state that
    matters, and the unload is an optimisation on top of it.
    """
    s = _get_settings()
    llama_url = (s.get('llama_url') if s else None) or 'http://localhost:8080'
    from backend.ai.provider import llama_headers
    try:
        req = urllib.request.Request(
            f'{llama_url}{path}', data=json.dumps(body).encode(),
            headers={'Content-Type': 'application/json', **llama_headers()}, method='POST')
        with urllib.request.urlopen(req, timeout=timeout):
            return True, None
    except Exception as e:
        return False, str(e) or 'Request failed'


def switch_chat_model(alias: str) -> str:
    """Point the chat alias at `alias` and free the old one from the router.
    Returns the alias it replaced.

    The same two steps `update_ai` takes when the Settings dropdown changes,
    for a caller that is not a request (the away profile). Writing the alias
    first is what matters — the next call names the new one — and the unload
    is best effort, as there: both chat presets are GPU presets, the router
    evicts by count rather than VRAM, and the old one left resident would make
    the new one fail to load beside it. Nothing here pauses inference or loads
    the new model; the next request does that, lazily.
    """
    from backend.ai.provider import get_model
    previous = get_model()
    if alias == previous:
        return previous
    db = get_db()
    db.execute('INSERT OR IGNORE INTO settings(id, created_at, updated_at) VALUES (1, ?, ?)',
               (int(time.time()),) * 2)
    db.execute('UPDATE settings SET llama_model=? WHERE id=1', (alias,))
    db.commit()
    _router_post('/models/unload', {'model': previous})
    return previous


def _router_models() -> dict[str, dict]:
    """The router's presets by alias, each with its `status` (`value` is
    unloaded / loading / loaded, plus `failed` after a load that died)."""
    s = _get_settings()
    llama_url = (s.get('llama_url') if s else None) or 'http://localhost:8080'
    from backend.ai.provider import llama_headers
    req = urllib.request.Request(f'{llama_url}/models', headers=llama_headers())
    with urllib.request.urlopen(req, timeout=5) as r:
        data = json.loads(r.read()).get('data') or []
    return {m['id']: m.get('status') or {} for m in data if isinstance(m, dict) and m.get('id')}


def check_chat_model(alias: str) -> None:
    """Raise unless `alias` could be switched to and loaded right now."""
    from backend.ai import service
    if service.is_paused():
        # Loading it would take the card back from whoever paused it.
        raise RuntimeError('GPU inference is paused')
    if alias not in _router_models():
        raise RuntimeError(f'llama-server has no preset called {alias}')


def load_chat_model(alias: str, timeout: float = 240.0, poll: float = 2.0) -> None:
    """Load `alias` now rather than on the next request, and wait for it.

    For the caller that has to know whether it loads at all. Raises with the
    reason when it does not, or when it is still loading at the deadline.
    """
    from backend.ai import service
    service.invalidate_pause_cache()
    if service.is_paused():
        raise RuntimeError('GPU inference is paused')
    _router_post('/models/load', {'model': alias})  # "already loading" is a refusal too
    deadline = time.monotonic() + timeout
    while True:
        time.sleep(poll)
        status = _router_models().get(alias, {})
        if status.get('value') == 'loaded':
            service.invalidate_pause_cache()
            if service.is_paused():
                # Paused while it loaded: the pause's unload ran before this
                # load finished and freed nothing. Free it now.
                _router_post('/models/unload', {'model': alias})
                raise RuntimeError('GPU inference was paused while the model loaded')
            return
        if status.get('failed'):
            raise RuntimeError(f"{alias} did not load (exit code {status.get('exit_code')})")
        if time.monotonic() >= deadline:
            raise RuntimeError(f'{alias} was still not loaded after {timeout:.0f} seconds')


def _inference_state() -> dict:
    from backend.ai import jobs, service
    from backend.ai.provider import get_model

    alias = get_model()
    model_status = None
    for m in llama_models().get_json() or []:
        if m.get('name') == alias:
            model_status = m.get('status')
    s = _get_settings() or {}
    return {
        'paused': bool(s.get('inference_paused')),
        'pausedSince': s.get('inference_paused_at'),
        'model': alias,
        'modelStatus': model_status,
        'queueDepth': jobs.pending_count(),
        'lanes': service.status(),
    }


@bp.get('/inference')
def get_inference():
    return jsonify(_inference_state())


@bp.post('/inference/pause')
def pause_inference():
    return jsonify(pause_inference_now())


def pause_inference_now() -> dict:
    """Free the card: stop admitting GPU work, then unload the chat model.
    Also called when the gaming lock is lifted (backend/routes/chat.py), so
    unlocking and freeing the GPU are one tap.

    The flag goes down **first**, and the order is the whole trick. The router
    loads on demand, so between an unload and the gate taking effect any queued
    call naming the alias would pull 22 GB straight back onto the card — and the
    unload would look like it silently failed.
    """
    from backend.ai import service

    db = get_db()
    db.execute('UPDATE settings SET inference_paused=1, inference_paused_at=?,'
               ' updated_at=? WHERE id=1', (int(time.time()), int(time.time())))
    db.commit()
    service.invalidate_pause_cache()

    from backend.ai.provider import get_model
    alias = get_model()
    ok, error = _router_post('/models/unload', {'model': alias})
    # Recorded after the unload so the one line carries the whole outcome. A
    # pause is the most useful thing to see above a run of refusals: without it
    # the log reads as the app inexplicably declining to work.
    service.note('pause', f'{alias} unloaded' if ok
                 else f'{alias} not unloaded: {error}')
    return {**_inference_state(), 'unloaded': ok, 'unloadError': error}


@bp.post('/inference/resume')
def resume_inference():
    """Switch the lane back on and wake the queue (backend/ai/pause.py)."""
    from backend.ai.pause import resume_inference as resume

    resume()
    return jsonify(_inference_state())


@bp.get('/inference/activity')
def inference_activity():
    """Everything the model service has done lately, for Settings -> Logs.

    Two halves, answering two different questions. The **events** are the
    broker's own ring buffer (backend/ai/service.py): what ran, what waited and
    for how long, what was preempted for what, what was refused while paused.
    That is the only record of a call which never touched the database, and it
    is the half a dev run can show at all — there is no `systemd --user` journal
    outside production.

    The **jobs** are `llm_jobs` rows, which outlive a restart. They are what you
    want when the question is not "what is happening now" but "why is
    yesterday's entry still unpolished" — a row sitting in `error` with its
    message is the answer, and no amount of scrolling a ring buffer would find
    it a day later.
    """
    from backend.ai import jobs, service
    from backend.db.connection import row_to_dict

    try:
        limit = int(request.args.get('limit', 100))
    except (TypeError, ValueError):
        limit = 100
    limit = max(1, min(limit, service.EVENT_LIMIT))

    db = get_db()
    rows = db.execute(
        'SELECT id, kind, target_id, status, attempts, cancels, error,'
        ' created_at, started_at, finished_at FROM llm_jobs'
        ' ORDER BY created_at DESC LIMIT ?', (limit,)).fetchall()
    counts = {r['status']: r['n'] for r in db.execute(
        'SELECT status, COUNT(*) AS n FROM llm_jobs GROUP BY status').fetchall()}

    return jsonify({
        'events': service.recent_events(limit),
        'counters': service.counters(),
        'lanes': service.status(),
        'jobs': [row_to_dict(r) for r in rows],
        'jobCounts': counts,
        # The registry, so a job stuck on a `kind` nothing handles is visible as
        # exactly that rather than as a mysteriously failing row.
        'handlers': sorted(jobs.known_kinds()),
    })


_gpu_base_vram_mb: int | None = None
_gpu_total_vram_mb: int | None = None


def _llm_server_vram_mb() -> int:
    """VRAM currently held by inference servers, read live.

    Needed because llama-server holds its allocation for as long as it runs and
    is started independently of Flask (see llama/lunaschal-llama.service), so it
    may well already be resident when this process starts. Without singling it
    out it would be counted as somebody else's "base" usage, and the budget panel
    would blame the browser for 6 GB of model weights.

    Matches Ollama's runner too, which is also called llama-server — during the
    migration both may be alive, and either way it's the LLM's cost.
    """
    try:
        out = subprocess.run(
            ['nvidia-smi', '--query-compute-apps=process_name,used_memory',
             '--format=csv,noheader,nounits'],
            capture_output=True, text=True, timeout=3, check=True,
        ).stdout
    except Exception:
        return 0
    total = 0
    for line in out.splitlines():
        name, _, mem = line.partition(',')
        if 'llama-server' in name:
            try:
                total += int(mem.strip())
            except ValueError:
                pass
    return total


def _gpu_used_total_mb() -> tuple[int, int] | None:
    try:
        out = subprocess.run(
            ['nvidia-smi', '--query-gpu=memory.used,memory.total', '--format=csv,noheader,nounits'],
            capture_output=True, text=True, timeout=3, check=True,
        ).stdout.strip()
        used_mb, total_mb = (int(x.strip()) for x in out.split(','))
        return used_mb, total_mb
    except Exception:
        return None


def measure_base_gpu_vram() -> None:
    """Capture whatever's already using GPU VRAM (browser, compositor, other
    apps) once at process startup, before Lunaschal's own models are loaded —
    that's the "base" cost the VRAM budget in Settings needs to subtract from
    the card's total. Any inference server already running is excluded, since
    that's the LLM's cost and is reported separately and live. Best-effort;
    leaves both values unset if nvidia-smi isn't available (e.g. no NVIDIA GPU).
    Only measures once per process — safe to call repeatedly (e.g. once per
    test's create_app())."""
    global _gpu_base_vram_mb, _gpu_total_vram_mb
    if _gpu_base_vram_mb is not None:
        return
    reading = _gpu_used_total_mb()
    if reading is None:
        _gpu_base_vram_mb = None
        _gpu_total_vram_mb = None
        return
    used_mb, total_mb = reading
    _gpu_base_vram_mb = max(0, used_mb - _llm_server_vram_mb())
    _gpu_total_vram_mb = total_mb


@bp.get('/gpu-vram')
def gpu_vram():
    if _gpu_base_vram_mb is None:
        return jsonify({'available': False})
    reading = _gpu_used_total_mb()
    return jsonify({
        'available': True,
        'baseMb': _gpu_base_vram_mb,
        'totalMb': _gpu_total_vram_mb,
        # Live, unlike baseMb: the model's GPU share depends on n-cpu-moe, the KV
        # cache and batch size, so it's measured rather than derived from the
        # file size the way the Ollama-era panel did it.
        'usedMb': reading[0] if reading else None,
        'llmMb': _llm_server_vram_mb(),
    })
