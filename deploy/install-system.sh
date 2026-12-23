#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
if [ "$(id -u)" != 0 ]; then
    echo "Run as root: sudo sh deploy/install-system.sh" >&2
    exit 1
fi
if [ "$ROOT" != /opt/kitchendash ]; then
    echo "Place the application at /opt/kitchendash before installing the system service." >&2
    exit 1
fi
if ! id kitchendash >/dev/null 2>&1; then
    useradd --system --create-home --home-dir /var/lib/kitchendash --groups dialout kitchendash
fi
install -d -o kitchendash -g kitchendash -m 700 /var/lib/kitchendash/.config/kitchendash
CONFIG=/var/lib/kitchendash/.config/kitchendash/config.yaml
if [ ! -f "$CONFIG" ]; then
    install -o kitchendash -g kitchendash -m 600 "$ROOT/config.example.yaml" "$CONFIG"
fi
if [ ! -x "$ROOT/.venv/bin/python" ]; then
    python3 -m venv "$ROOT/.venv"
fi
"$ROOT/.venv/bin/python" -m pip install --quiet -r "$ROOT/requirements.lock" "$ROOT"
runuser -u kitchendash -- "$ROOT/.venv/bin/kitchendash" --config "$CONFIG" validate
install -m 644 "$ROOT/deploy/70-kitchendash.rules" /etc/udev/rules.d/70-kitchendash.rules
udevadm control --reload-rules
udevadm trigger --subsystem-match=tty
"$ROOT/.venv/bin/python" "$ROOT/deploy/power-policy.py" "$CONFIG"
install -m 644 "$ROOT/deploy/kitchendash.service" /etc/systemd/system/kitchendash.service
# Remove the former systemd configuration watcher; the app now detects changes itself.
systemctl disable --now kitchendash-config.path 2>/dev/null || true
rm -f /etc/systemd/system/kitchendash-config.path /etc/systemd/system/kitchendash-config-restart.service
systemctl daemon-reload
systemctl enable kitchendash.service
systemctl restart kitchendash.service
systemctl is-active kitchendash.service
echo "System service enabled for every boot. Configure Outlook and run sign-in as kitchendash."
echo "Valid configuration saves are applied automatically within 10 seconds."
echo "Do not also run a user service against the same screen. Power boot changes apply on reboot."
