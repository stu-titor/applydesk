#!/bin/sh
# Sets up on first use, then starts Applydesk.
set -e
cd "$(dirname "$0")"
if ! .venv/bin/python -c "import applydesk, fastapi, playwright, sklearn, onnxruntime" 2>/dev/null; then
  echo "First-time setup…"
  python3 -m venv --clear .venv
  .venv/bin/pip install -q -e .
fi
exec .venv/bin/python -m applydesk "$@"
