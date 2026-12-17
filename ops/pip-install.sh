#!/usr/bin/env bash
# Install the Python requirements this machine runs.
#
# A server whose transcription runs on another machine (STT_REMOTE_URL in
# .env, docs/home-server/surface-setup.md) leaves out the local speech models
# and the desktop window: openai-whisper alone pulls in PyTorch, gigabytes the
# Surface has neither the disk nor the RAM to spare for, and nothing there
# imports them (backend/routes/stt.py loads them lazily, only for a local
# backend). Everywhere else this is `pip install -r requirements.txt`.
#
# An optional argument names a different requirements file (deploy-check.sh
# passes the candidate checkout's) while .env and .venv still come from this
# checkout, so the filter below applies to the smoke boot's install too.
set -euo pipefail
REQS=$(realpath "${1:-$(dirname "$0")/../requirements.txt}")
cd "$(dirname "$0")/.."

REMOTE_STT=$(
  set +u -a
  [ -f .env ] && . ./.env
  echo "${STT_REMOTE_URL:-}"
)

if [ -z "$REMOTE_STT" ]; then
  exec .venv/bin/pip install -r "$REQS"
fi

FILTERED=$(mktemp)
trap 'rm -f "$FILTERED"' EXIT
grep -viE '^(pywebview|qtpy|PyQt6|openai-whisper|onnx-asr)([<>=~![ ]|$)' "$REQS" > "$FILTERED"
echo "Remote transcription: skipping the local speech models and the desktop window"
.venv/bin/pip install -r "$FILTERED"
