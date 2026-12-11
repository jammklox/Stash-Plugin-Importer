#!/bin/bash
# Beta Safe helper - one-time setup (run as root):
#
#   sudo bash <stash config dir>/plugins/beta-safe/setup.sh
#
# Installs python3-venv if needed, creates the venv + data folder in
# /var/lib/beta-safe, downloads the NudeNet model and installs the systemd
# unit beta-safe.service, which starts and stops together with Stash.
#
# Options:
#   --port N               helper port (default 9998)
#   --user NAME            user the helper runs as (default: owner of the plugin folder)
#   --stash-service NAME   systemd unit of Stash (default: auto-detect stash.service)
#   --stash-config PATH    Stash config.yml (default: <plugin folder>/../../config.yml)
#   --uninstall            stop and remove the service (keeps /var/lib/beta-safe)
#   --purge                like --uninstall and also delete /var/lib/beta-safe
set -euo pipefail

PLUGIN_DIR=$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}")")" && pwd)
DATA=/var/lib/beta-safe
UNIT=/etc/systemd/system/beta-safe.service
PORT=9998
SERVICE_USER=""
STASH_SERVICE=""
STASH_CONFIG=""
MODE=install

while [ $# -gt 0 ]; do
    case "$1" in
        --port) PORT="$2"; shift 2 ;;
        --user) SERVICE_USER="$2"; shift 2 ;;
        --stash-service) STASH_SERVICE="$2"; shift 2 ;;
        --stash-config) STASH_CONFIG="$2"; shift 2 ;;
        --uninstall) MODE=uninstall; shift ;;
        --purge) MODE=purge; shift ;;
        -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
        *) echo "unknown option: $1" >&2; exit 2 ;;
    esac
done

say() { printf '\033[1;35m[beta-safe]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[beta-safe] %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "please run with sudo: sudo bash $0"
command -v systemctl >/dev/null || die "systemd is required"

if [ "$MODE" != install ]; then
    systemctl disable --now beta-safe.service 2>/dev/null || true
    rm -f "$UNIT"
    systemctl daemon-reload
    [ "$MODE" = purge ] && rm -rf "$DATA" && say "deleted $DATA"
    say "helper removed"
    exit 0
fi

# ---------------------------------------------------------------- detect
[ -n "$SERVICE_USER" ] || SERVICE_USER=$(stat -c %U "$PLUGIN_DIR")
[ "$SERVICE_USER" != root ] || die "the plugin folder belongs to root - pass --user <stash user>"
id "$SERVICE_USER" >/dev/null 2>&1 || die "user $SERVICE_USER does not exist"
SERVICE_GROUP=$(id -gn "$SERVICE_USER")

if [ -z "$STASH_CONFIG" ]; then
    for c in "$PLUGIN_DIR/../../config.yml" "$(getent passwd "$SERVICE_USER" | cut -d: -f6)/.stash/config.yml"; do
        if [ -f "$c" ]; then STASH_CONFIG=$(readlink -f "$c"); break; fi
    done
fi
[ -n "$STASH_CONFIG" ] && [ -f "$STASH_CONFIG" ] || die "Stash config.yml not found - pass --stash-config PATH"

if [ -z "$STASH_SERVICE" ]; then
    for s in stash.service stashapp.service; do
        if systemctl list-unit-files "$s" --no-legend 2>/dev/null | grep -q "^$s"; then STASH_SERVICE=$s; break; fi
    done
fi

say "plugin folder : $PLUGIN_DIR"
say "runs as       : $SERVICE_USER"
say "stash config  : $STASH_CONFIG"
say "stash service : ${STASH_SERVICE:-(none found - helper starts at boot instead)}"
say "port          : $PORT"

# ---------------------------------------------------------------- python
command -v python3 >/dev/null || { say "installing python3"; apt-get update -q && apt-get install -y -q python3; }
if ! python3 -c "import ensurepip, venv" 2>/dev/null; then
    say "installing python3-venv"
    apt-get update -q
    apt-get install -y -q python3-venv
fi

install -d -o "$SERVICE_USER" -g "$SERVICE_GROUP" -m 0750 "$DATA"
if [ ! -x "$DATA/venv/bin/python" ]; then
    say "creating venv in $DATA/venv"
    runuser -u "$SERVICE_USER" -- python3 -m venv "$DATA/venv"
fi
say "installing Python packages (onnxruntime, numpy, Pillow, aiohttp) - this can take a few minutes"
runuser -u "$SERVICE_USER" -- "$DATA/venv/bin/python" -m pip install --disable-pip-version-check -q --upgrade pip
rm -f "$DATA/venv/.req-sha"
say "downloading the NudeNet model"
runuser -u "$SERVICE_USER" -- env BETA_SAFE_DATA="$DATA" BETA_SAFE_STASH_CONFIG="$STASH_CONFIG" \
    sh "$PLUGIN_DIR/helper/run.sh" --prepare

# --------------------------------------------------------------- systemd
if [ -n "$STASH_SERVICE" ]; then
    UNIT_DEPS="After=network.target $STASH_SERVICE
PartOf=$STASH_SERVICE"
    WANTED_BY=$STASH_SERVICE
else
    UNIT_DEPS="After=network.target"
    WANTED_BY=multi-user.target
fi

cat > "$UNIT" <<EOF
[Unit]
Description=Beta Safe helper for Stash (censoring proxy on port $PORT)
$UNIT_DEPS

[Service]
Type=simple
User=$SERVICE_USER
Group=$SERVICE_GROUP
Environment=BETA_SAFE_DATA=$DATA
Environment=BETA_SAFE_PORT=$PORT
Environment=BETA_SAFE_STASH_CONFIG=$STASH_CONFIG
ExecStart=/bin/sh "$PLUGIN_DIR/helper/run.sh"
Restart=always
RestartSec=5
Nice=5

[Install]
WantedBy=$WANTED_BY
EOF

systemctl daemon-reload
systemctl enable beta-safe.service >/dev/null
systemctl restart beta-safe.service
sleep 3
if systemctl is-active --quiet beta-safe.service; then
    IP=$(hostname -I 2>/dev/null | awk '{print $1}')
    say "done. Open Stash via  http://${IP:-<server>}:$PORT  and switch on Beta Safe in the navbar."
    grep -q '^api_key:' "$STASH_CONFIG" || \
        say "note: if Stash has a login, create an API key (Settings > Security) - the helper picks it up automatically."
else
    systemctl status beta-safe.service --no-pager || true
    die "the helper did not start - see: journalctl -u beta-safe -n 50"
fi
