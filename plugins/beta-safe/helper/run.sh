#!/bin/sh
# Started by systemd (beta-safe.service). Keeps the venv in sync with
# requirements.txt, then runs the helper from the plugin folder.
set -e
HERE=$(cd "$(dirname "$0")" && pwd)
DATA=${BETA_SAFE_DATA:-/var/lib/beta-safe}
VENV="$DATA/venv"
REQ="$HERE/requirements.txt"
SUM=$(sha256sum "$REQ" | cut -d' ' -f1)
if [ "$(cat "$VENV/.req-sha" 2>/dev/null)" != "$SUM" ]; then
    echo "beta-safe: installing Python packages into $VENV"
    "$VENV/bin/python" -m pip install --disable-pip-version-check -q -r "$REQ"
    echo "$SUM" > "$VENV/.req-sha"
fi
export PYTHONPATH="$HERE${PYTHONPATH:+:$PYTHONPATH}"
exec "$VENV/bin/python" -m beta_safe_helper "$@"
