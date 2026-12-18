#!/bin/sh
set -eu
cd "$(dirname "$0")"
if [ -x ".venv/bin/python" ]; then
  exec ".venv/bin/python" -X utf8 start.py "$@"
fi
if command -v python3.12 >/dev/null 2>&1; then
  exec python3.12 -X utf8 start.py "$@"
fi
exec python3 -X utf8 start.py "$@"
