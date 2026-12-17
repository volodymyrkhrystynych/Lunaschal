"""Transcription on another machine: the Surface server sends audio to the desktop.

Once the Lunaschal server lives on the Surface (docs/home-server/README.md),
the Parakeet and Whisper models stay on the desktop, which has the RAM and the
cores for them. `backend/stt_host.py` runs there and does only the raw
recognition. Everything around it stays on the server: deciding which backends
to run, merging the two transcripts with the LLM (which goes through the model
service like any other call), and writing the result.

Configured from the environment, like the llama-server key, never the settings
table: `STT_REMOTE_URL` (e.g. `http://192.168.1.20:8766`) and
`STT_REMOTE_TOKEN`. Unset, nothing here is used and every backend loads in
process, as before. The cloud `openai` backend is never sent: the server can
call it itself.

**Unreachable means later, not failed.** The desktop may be asleep or
restarting. A connection that cannot be made, or a 503 while the service is
loading, raises `service.InferenceUnreachable`, which every transcription job
already treats as "leave it pending", and sets the thread's deferral mark for a
handler that swallows it. Like llama-server's record in `backend/ai/service.py`,
this one backs off: during the backoff a background job is refused without a
connection attempt, so a queue of twenty clips costs one attempt rather than
twenty connect timeouts. An interactive call always tries.

Kept apart from llama-server's record on purpose: they are two processes, and
one being down must not hold back work that only needs the other.
"""
from __future__ import annotations

import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

# The backends that load a local model, and so run on the desktop.
REMOTE_BACKENDS = ('parakeet', 'local')

CONNECT_TIMEOUT = 10.0
# A long clip on CPU: generous, since a read timeout is an error, not a retry.
READ_TIMEOUT = 1800.0

BACKOFF_FIRST = 30.0
BACKOFF_MAX = 300.0

_lock = threading.Lock()
_down: dict | None = None   # {'since', 'until', 'failures', 'detail'}


def url() -> str | None:
    value = (os.environ.get('STT_REMOTE_URL') or '').strip().rstrip('/')
    return value or None


def token() -> str | None:
    return os.environ.get('STT_REMOTE_TOKEN') or None


def handles(backend: str | None) -> bool:
    """Whether `backend` is transcribed remotely on this server."""
    return bool(url()) and backend in REMOTE_BACKENDS


# ----------------------------------------------------------- reachability

def is_unreachable() -> bool:
    with _lock:
        return _down is not None and time.monotonic() < _down['until']


def state() -> dict | None:
    with _lock:
        if _down is None:
            return None
        return {
            'since': _down['since'],
            'failures': _down['failures'],
            'detail': _down['detail'],
            'retryIn': max(0.0, round(_down['until'] - time.monotonic(), 1)),
        }


def _note_unreachable(detail: str) -> None:
    global _down
    with _lock:
        previous = _down
        failures = (previous['failures'] if previous else 0) + 1
        backoff = min(BACKOFF_FIRST * 2 ** (failures - 1), BACKOFF_MAX)
        _down = {
            'since': previous['since'] if previous else time.time(),
            'until': time.monotonic() + backoff,
            'failures': failures,
            'detail': detail[:200],
        }
    log = logger.warning if previous is None else logger.info
    log('Transcription service unreachable (%d failures, backing off %.0fs): %s',
        failures, backoff, detail)


def _note_reachable() -> None:
    global _down
    with _lock:
        was, _down = _down, None
    if was is not None:
        logger.info('Transcription service reachable again after %d failed attempt(s)',
                    was['failures'])


def reset() -> None:
    """Forget any backoff. For tests."""
    global _down
    with _lock:
        _down = None


def _refuse(detail: str):
    from backend.ai import service
    service.mark_deferred('unreachable')
    return service.InferenceUnreachable(f'transcription service unreachable: {detail}')


# ------------------------------------------------------------------ call

def transcribe(*, backend: str, model_name: str | None, device: str | None,
               content: bytes, filename: str, language: str | None) -> dict:
    """Recognize `content` with `backend` on the remote host.

    Returns {'text', 'language'}, the shape `_transcribe_with_handle` returns.
    Raises ValueError for audio the host judged too short or empty (as the
    local path does), `service.InferenceUnreachable` when the host is not
    there, and RuntimeError for anything else it reported.
    """
    import requests

    from backend.ai import service

    base = url()
    if not base:
        raise RuntimeError('STT_REMOTE_URL is not set')
    if service.current_priority() == service.Priority.BACKGROUND and is_unreachable():
        raise _refuse('backing off after a failed attempt')

    key = token()
    headers = {'Authorization': f'Bearer {key}'} if key else {}
    data = {'backend': backend}
    if model_name:
        data['model'] = model_name
    if device:
        data['device'] = device
    if language:
        data['language'] = language
    try:
        resp = requests.post(
            f'{base}/transcribe', headers=headers, data=data,
            files={'audio': (filename or 'audio.wav', content)},
            timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
        )
    except requests.ConnectionError as e:
        # Includes ConnectTimeout; a ReadTimeout is deliberately not one, so a
        # host that took the clip and hung stays an error, not an endless requeue.
        _note_unreachable(f'connect failed: {e}')
        raise _refuse(str(e)) from e

    if resp.status_code == 503:
        _note_unreachable('service unavailable (503)')
        raise _refuse('503')
    _note_reachable()
    try:
        body = resp.json()
    except ValueError:
        body = {}
    if resp.status_code == 422:
        raise ValueError(body.get('error') or 'Audio too short or empty')
    if resp.status_code != 200:
        raise RuntimeError(
            f"Transcription service answered {resp.status_code}: "
            f"{body.get('error') or resp.text[:200]}")
    return {'text': (body.get('text') or '').strip(),
            'language': body.get('language') or language or 'en'}
