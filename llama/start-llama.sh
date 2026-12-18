#!/usr/bin/env bash
# Start llama-server in router mode with Lunaschal's presets.
#
# Runs independently of Flask on purpose: `npm run dev` reloads Flask on every
# save, and this model takes tens of seconds to load. Keeping it in its own
# process (ideally via the systemd unit next to this file) means a backend restart
# no longer costs a model reload.
set -euo pipefail

LLAMA_BIN="${LLAMA_BIN:-$HOME/.local/opt/llama.cpp/build/bin/llama-server}"
PRESETS="${LLAMA_PRESETS:-$(cd "$(dirname "$0")" && pwd)/presets.ini}"
# Optional per-machine settings, kept out of git beside this script (see
# llama/llama.env.example): where to listen and the key to demand.
ENV_FILE="$(cd "$(dirname "$0")" && pwd)/llama.env"
if [ -f "$ENV_FILE" ]; then
  set -a; . "$ENV_FILE"; set +a
fi

PORT="${LLAMA_PORT:-8080}"
# Loopback by default. Set LLAMA_HOST=0.0.0.0 (behind the firewall rule) once
# the Lunaschal server runs on another machine (docs/home-server/surface-setup.md).
# Not the LAN address alone: that stops answering on localhost, which is where
# this machine's own Lunaschal, start.sh and the dev server look for it.
HOST="${LLAMA_HOST:-127.0.0.1}"

KEY_ARGS=()
if [ -n "${LLAMA_API_KEY:-}" ]; then
  KEY_ARGS=(--api-key "$LLAMA_API_KEY")
fi
case "$HOST" in
  127.*|localhost|::1) ;;
  *)
    # Anything on the LAN could otherwise run the model, unload it, or read
    # every prompt in flight. The firewall rule is the other half.
    if [ -z "${LLAMA_API_KEY:-}" ]; then
      echo "Refusing to listen on $HOST without LLAMA_API_KEY (set it in $ENV_FILE)" >&2
      exit 1
    fi
    ;;
esac

if [ ! -x "$LLAMA_BIN" ]; then
  echo "llama-server not found at $LLAMA_BIN" >&2
  echo "Build it first — see docs/learnings/moe-expert-placement.md" >&2
  exit 1
fi

# --models-max 3: one chat model (qwen36 or qwen4 — whichever Settings →
# llama.cpp names; switching there unloads the other, since both are GPU
# presets and the card holds one), one omni model and embed, resident
# together. Three rather than two because
# evicting any of them is expensive on the interactive path: re-loading 22 GB of
# Qwen costs tens of seconds, and the embedder is called from the Learning flow
# while a card is on screen. If the omni model ever causes memory pressure
# (it is another ~7.4 GB of page cache), drop this to 2 and let it reload on
# demand — its two callers are opt-in background jobs with no one waiting.
exec "$LLAMA_BIN" \
  --models-preset "$PRESETS" \
  --models-max 3 \
  --host "$HOST" \
  --port "$PORT" \
  ${KEY_ARGS[@]+"${KEY_ARGS[@]}"} \
  "$@"
