"""The desktop's transcription service, for a Lunaschal server on another machine.

Run on the desktop with `python -m backend.stt_host` (or `stt/stt-host.sh`, or
the `lunaschal-stt-host` unit beside it). The server on the Surface sends each
clip here through `backend/stt_remote.py` and gets the text back. This process
does only speech recognition: it reads no database and no settings table, takes
the backend, model and device in each request, and loads each model once and
keeps it, as the server's own draft path does.

It reuses `backend/routes/stt.py`'s `_build_stt_backend` and
`_transcribe_with_handle` rather than a copy of them, so a clip is recognized
here exactly as it was in process.

Environment (also read from `stt/stt-host.env`, gitignored, by the launcher):

- `STT_HOST_ADDR`, `STT_HOST_PORT`: where to listen (default 127.0.0.1:8766).
  Anything but loopback requires `STT_HOST_TOKEN`.
- `STT_HOST_TOKEN`: the bearer token the server sends as `STT_REMOTE_TOKEN`.
- `PARAKEET_MODEL`, `WHISPER_MODEL`: defaults for a request that names none,
  as in `backend/routes/stt.py`.
- `STT_HOST_DEVICE`: the device Whisper runs on here, `cpu` unless set. The
  device a request names (the server's Settings) is ignored: this is the
  desktop whose card llama-server fills, and a CUDA Whisper beside it is an
  OOM for whichever loads second — which the inference pause, acting on the
  model server only, would not release either.

A configuration error exits with status 2, which the unit does not restart
(`RestartPreventExitStatus=2`): retrying a missing token every five seconds
only fills the journal.

Recognition is serial. The models are not thread-safe, the clips are queued on
the server anyway, and two at once would only share the same CPU cores.
"""
from __future__ import annotations

import hmac
import logging
import os
import sys
import threading

from flask import Flask, jsonify, request

logger = logging.getLogger(__name__)

DEFAULT_ADDR = '127.0.0.1'
DEFAULT_PORT = 8766
BACKENDS = ('parakeet', 'local')

_handles: dict[tuple, dict] = {}
_lock = threading.Lock()


EXIT_CONFIG = 2


def host_device() -> str:
    """Where Whisper runs on this host; see the module docstring."""
    return (os.environ.get('STT_HOST_DEVICE') or 'cpu').strip() or 'cpu'


def _handle(backend: str, model: str | None, device: str | None) -> dict:
    from backend.routes import stt

    if backend == 'parakeet':
        key = ('parakeet', stt.PARAKEET_MODEL, 'cpu')
    else:
        key = ('local', model or stt.MODEL_NAME, host_device())
    handle = _handles.get(key)
    if handle is None:
        handle = stt._build_stt_backend(key[0], key[1], key[2])
        # One handle per backend: a different Whisper model replaces the old.
        for stale in [k for k in _handles if k[0] == key[0]]:
            del _handles[stale]
        _handles[key] = handle
    return handle


def create_app(token: str | None) -> Flask:
    app = Flask(__name__)
    app.config['MAX_CONTENT_LENGTH'] = 1024 * 1024 * 1024  # a long meeting clip

    @app.before_request
    def _auth():
        if request.path == '/health':
            return None
        if token is None:
            return None
        sent = request.headers.get('Authorization', '')
        if not hmac.compare_digest(sent.encode(), f'Bearer {token}'.encode()):
            return jsonify({'error': 'Unauthorized'}), 401
        return None

    @app.get('/health')
    def health():
        return jsonify({'ok': True, 'loaded': [list(k) for k in _handles]})

    @app.post('/transcribe')
    def transcribe():
        from backend.routes import stt

        audio = request.files.get('audio')
        if audio is None:
            return jsonify({'error': 'Missing audio file'}), 400
        backend = (request.form.get('backend') or 'parakeet').lower()
        if backend not in BACKENDS:
            return jsonify({'error': f'Unknown backend {backend!r}'}), 400
        content = audio.read()
        language = request.form.get('language') or None
        with _lock:
            try:
                handle = _handle(backend, request.form.get('model') or None,
                                 request.form.get('device') or None)
                result = stt._transcribe_with_handle(handle, content,
                                                     audio.filename or '', language)
            except ValueError as e:
                # Too short or empty: about the audio, so the model stays.
                return jsonify({'error': str(e)}), 422
            except Exception as e:
                logger.exception('Transcription failed (%s)', backend)
                # A model left in a bad state is rebuilt on the next clip.
                for stale in [k for k in _handles if k[0] == backend]:
                    del _handles[stale]
                return jsonify({'error': str(e) or 'Transcription failed'}), 500
        return jsonify(result)

    return app


def _is_loopback(addr: str) -> bool:
    return addr.startswith('127.') or addr in ('localhost', '::1')


def main() -> int:
    logging.basicConfig(level=logging.INFO,
                        format='%(asctime)s [%(levelname)s] %(message)s')
    if os.environ.get('STT_REMOTE_URL'):
        # This process would forward every clip to another host instead of
        # recognizing it — to itself, if the URL points here.
        print('STT_REMOTE_URL is set: unset it for the transcription host', file=sys.stderr)
        return EXIT_CONFIG
    addr = os.environ.get('STT_HOST_ADDR') or DEFAULT_ADDR
    port = int(os.environ.get('STT_HOST_PORT') or DEFAULT_PORT)
    token = os.environ.get('STT_HOST_TOKEN') or None
    if not _is_loopback(addr) and not token:
        print(f'Refusing to listen on {addr} without STT_HOST_TOKEN', file=sys.stderr)
        return EXIT_CONFIG
    app = create_app(token)
    logger.info('Transcription host on %s:%d', addr, port)
    app.run(host=addr, port=port, threaded=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
