#!/usr/bin/env bash
# The desktop's transcription service for a Lunaschal server on another machine
# (backend/stt_host.py). Install as a unit: see lunaschal-stt-host.service.
set -euo pipefail

cd "$(dirname "$0")/.."

ENV_FILE="stt/stt-host.env"
if [ -f "$ENV_FILE" ]; then
  set -a; . "$ENV_FILE"; set +a
fi

exec .venv/bin/python -m backend.stt_host
