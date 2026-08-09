#!/bin/bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
UNIT_NAME="sip2go.service"
UNIT_SRC="$ROOT/$UNIT_NAME"
UNIT_DST="/etc/systemd/system/$UNIT_NAME"
OLD_UNIT="/etc/systemd/system/siptg.service"

if [[ $EUID -ne 0 ]]; then
    echo "Run as root: sudo $0" >&2
    exit 1
fi

if [[ ! -x "$ROOT/start.sh" ]]; then
    chmod +x "$ROOT/start.sh"
fi

if [[ ! -x "$ROOT/venv/bin/python" ]]; then
    echo "Virtualenv missing. Run: cd $ROOT && python3 -m venv venv && ./venv/bin/pip install -r requirements.txt" >&2
    exit 1
fi

mkdir -p "$ROOT/data"

sed "s|@INSTALL_ROOT@|$ROOT|g" "$UNIT_SRC" > "$UNIT_DST"
systemctl daemon-reload

if systemctl is-enabled siptg.service &>/dev/null; then
    systemctl disable siptg.service || true
    systemctl stop siptg.service || true
    rm -f "$OLD_UNIT"
    systemctl daemon-reload
fi

systemctl enable "$UNIT_NAME"
systemctl restart "$UNIT_NAME"
systemctl --no-pager status "$UNIT_NAME"

echo
echo "Gateway runs as systemd service: $UNIT_NAME"
echo "  logs:    journalctl -u $UNIT_NAME -f"
echo "  restart: systemctl restart $UNIT_NAME"
echo "  stop:    systemctl stop $UNIT_NAME"
