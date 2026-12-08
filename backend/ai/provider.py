"""Resolves the local inference endpoint: llama.cpp's `llama-server`.

`llama-server` speaks the OpenAI API, so everything in `backend/ai/` goes through
the `openai` SDK pointed at it — there is no second, native code path the way
there was for Ollama.

Model names here are **router aliases**, not file names or Ollama tags: they are
the section names in `llama/presets.ini`, which llama-server matches against the
`model` field of each request and loads on demand.
"""
import os

import httpx
import openai

# How long to wait for llama-server to accept a connection, separate from how
# long a generation may take. A single total timeout covered both, so a call to
# a machine that is asleep could hang for the full generation budget — up to
# half an hour — before anything noticed it was not there.
CONNECT_TIMEOUT = 10.0


def request_timeout(seconds: float) -> httpx.Timeout:
    """A per-request timeout: `seconds` to read, `CONNECT_TIMEOUT` to connect."""
    return httpx.Timeout(seconds, connect=CONNECT_TIMEOUT)

# Router aliases from llama/presets.ini. `DEFAULT_MODEL` is the conversational
# model; `EMBED_MODEL` is a separate small entry the router keeps resident
# alongside it (embeddings would otherwise evict the 22 GB chat model per call).
DEFAULT_MODEL = 'qwen36'
EMBED_MODEL = 'embed'


def get_settings() -> dict | None:
    from backend.db.connection import get_db
    row = get_db().execute('SELECT * FROM settings LIMIT 1').fetchone()
    return dict(row) if row else None


def get_provider_config() -> dict:
    s = get_settings()
    return {
        'llama_url': (s.get('llama_url') if s else None) or 'http://localhost:8080',
        'llama_model': s.get('llama_model') if s else None,
        # Separate alias because the chat model takes text only: images and
        # audio go to the CPU-resident [gemma4-12b-omni] preset instead — see
        # backend/ai/images.py. NULL/empty means image captioning is off, which
        # is the default until that model has been downloaded.
        'llama_vision_model': s.get('llama_vision_model') if s else None,
        # One any-to-any model serves both, so in practice this holds the same
        # alias as llama_vision_model — Settings writes them together. They stay
        # two columns because they gate two independent features, and one can
        # legitimately fail (heic, say) while the other works. See
        # backend/ai/audio_description.py. NULL/empty means it's off.
        'llama_audio_model': s.get('llama_audio_model') if s else None,
        # Whether the *chat* model itself can be handed an image, rather than
        # being read a description of one. See chat_vision_enabled below.
        'llama_chat_vision': bool(s.get('llama_chat_vision')) if s else False,
        'openai_api_key': (s.get('openai_api_key') if s else None) or os.environ.get('OPENAI_API_KEY'),
        'google_api_key': (s.get('google_api_key') if s else None) or os.environ.get('GOOGLE_API_KEY'),
    }


def llama_api_key() -> str | None:
    """The key llama-server was started with (`--api-key`), or None.

    Read from the environment, never the settings table: the table is copied
    into backups and parts of it reach the phone, and a key that opens the
    model server to the whole LAN belongs with the other secrets in `.env`.
    It only matters once llama-server listens beyond loopback — when the
    server runs on the Surface and the model on the desktop (see
    docs/home-server/surface-setup.md). Unset, nothing is sent, which is
    exactly what a loopback llama-server without a key expects.

    Falls back to `llama/llama.env`, the file `start-llama.sh` starts the
    server with, so the desktop's own Lunaschal — on the same checkout as the
    model server — sends the key without a second copy of it in `.env`. Two
    copies drift, and a key llama-server demands but this server lacks is a
    401 on every call, recorded as a failed job rather than retried.
    """
    return os.environ.get('LLAMA_API_KEY') or _llama_env_file_key()


LLAMA_ENV_FILE = os.path.join(os.path.dirname(__file__), '..', '..', 'llama', 'llama.env')


def _llama_env_file_key(path: str | None = None) -> str | None:
    try:
        with open(path or LLAMA_ENV_FILE, encoding='utf-8') as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    for line in lines:
        name, sep, value = line.strip().partition('=')
        if sep and name.strip() == 'LLAMA_API_KEY':
            return value.strip().strip('"\'') or None
    return None


def llama_headers() -> dict:
    """Auth headers for a direct HTTP call to llama-server (not via the SDK)."""
    key = llama_api_key()
    return {'Authorization': f'Bearer {key}'} if key else {}


def get_llama_client(config: dict | None = None) -> openai.OpenAI:
    """OpenAI client bound to llama-server. The SDK requires some `api_key`; a
    llama-server started without `--api-key` ignores it.

    `max_retries=0`: the SDK's own retries (two by default, on connection errors
    and 503s) would multiply `CONNECT_TIMEOUT` — a desktop asleep behind
    Tailscale hangs rather than refuses, so a chat message waited 30 s and more
    before saying the server was gone. `backend/ai/service.py` already owns
    retrying an absent server, with a backoff, so the SDK's is only delay."""
    c = config or get_provider_config()
    return openai.OpenAI(base_url=f"{c['llama_url'].rstrip('/')}/v1",
                         api_key=llama_api_key() or 'llama', max_retries=0)


def get_model(config: dict | None = None) -> str:
    """The configured chat alias, or the default one."""
    c = config or get_provider_config()
    return c['llama_model'] or DEFAULT_MODEL


def chat_vision_enabled(config: dict | None = None) -> bool:
    """Whether a chat turn may carry an image rather than a description of one.

    Off by default, and it has to stay a setting rather than something inferred:
    nothing in the OpenAI API says whether the loaded preset has a projector, and
    guessing wrong means sending image parts to a model that answers about an
    image it never decoded — a failure that reads as the model hallucinating
    rather than as a misconfiguration.
    """
    c = config or get_provider_config()
    return bool(c.get('llama_chat_vision'))


def is_ai_configured() -> bool:
    try:
        return bool(get_provider_config()['llama_url'])
    except Exception:
        return False
