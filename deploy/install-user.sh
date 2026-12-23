#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
CONFIG="$HOME/.config/kitchendash/config.yaml"
case "$*" in
    ""|--units-only) ;;
    *) echo "Usage: sh deploy/install-user.sh [--units-only]" >&2; exit 2 ;;
esac
if [ "$(id -u)" = 0 ]; then
    echo "Run install-user.sh as the intended unprivileged user, not root." >&2
    exit 1
fi
umask 077
mkdir -p "$HOME/.config/kitchendash" "$HOME/.config/systemd/user"
if [ ! -f "$CONFIG" ]; then
    cp "$ROOT/config.example.yaml" "$CONFIG"
fi
chmod 700 "$HOME/.config/kitchendash"
chmod 600 "$CONFIG"
if [ "${1:-}" != --units-only ]; then
    if [ ! -x "$ROOT/.venv/bin/python" ]; then
        python3 -m venv "$ROOT/.venv"
    fi
    "$ROOT/.venv/bin/python" -m pip install --quiet -r "$ROOT/requirements.lock" "$ROOT"
fi
"$ROOT/.venv/bin/kitchendash" --config "$CONFIG" validate
loginctl enable-linger "$(id -un)"
if [ "$(loginctl show-user "$(id -un)" -p Linger --value)" != yes ]; then
    echo "Boot startup requires an administrator to enable user lingering." >&2
    exit 1
fi
cat > "$HOME/.config/systemd/user/kitchendash.service" <<EOF
[Unit]
Description=KitchenDash family USB display
StartLimitIntervalSec=0

[Service]
Type=simple
WorkingDirectory=$ROOT
ExecStart="$ROOT/.venv/bin/kitchendash" --config "$CONFIG" run
Restart=on-failure
RestartSec=10
TimeoutStopSec=30
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
MemoryMax=220M
CPUWeight=20
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=default.target
EOF
# Remove the former systemd configuration watcher; the app now detects changes itself.
systemctl --user disable --now kitchendash-config.path 2>/dev/null || true
rm -f "$HOME/.config/systemd/user/kitchendash-config.path" \
    "$HOME/.config/systemd/user/kitchendash-config-restart.service"
systemctl --user daemon-reload
systemctl --user enable kitchendash.service
systemctl --user restart kitchendash.service
systemctl --user is-active kitchendash.service
echo "Boot-persistent user service installed. No login is needed (Linger=yes)."
echo "Valid configuration saves are applied automatically within 10 seconds."
echo "System-wide sleep/HDMI/Bluetooth policies require the administrator installer."
