"""Apply explicit single-file power settings; invoked only by the root installer."""

import os
import subprocess
import sys
from pathlib import Path

from kitchendash.config import load_config


def command(*args):
    subprocess.run(args, check=True)


def main():
    if os.geteuid() != 0:
        raise SystemExit("Power policy requires root")
    config = load_config(Path(sys.argv[1]))
    if config.power.prevent_sleep:
        command(
            "systemctl",
            "mask",
            "sleep.target",
            "suspend.target",
            "hibernate.target",
            "hybrid-sleep.target",
            "suspend-then-hibernate.target",
        )
        directory = Path("/etc/systemd/logind.conf.d")
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "90-kitchendash.conf").write_text("[Login]\nIdleAction=ignore\n")
    if config.power.headless:
        command("systemctl", "set-default", "multi-user.target")
    if config.power.disable_unused_bluetooth:
        command("systemctl", "disable", "bluetooth.service")
    if config.power.disable_unused_hdmi:
        cmdline = Path("/boot/firmware/cmdline.txt")
        if not cmdline.is_file():
            raise SystemExit(
                "HDMI policy requires /boot/firmware/cmdline.txt; no changes made there"
            )
        original = cmdline.read_text()
        backup = cmdline.with_suffix(".txt.kitchendash-backup")
        if not backup.exists():
            backup.write_text(original)
        parts = original.split()
        for output in ("HDMI-A-1", "HDMI-A-2"):
            parts = [p for p in parts if not p.startswith(f"video={output}:")]
            parts.append(f"video={output}:d")
        cmdline.write_text(" ".join(parts) + "\n")
    print(
        "Power policy applied; no CPU overclocking or Wi-Fi changes made. Reboot for boot settings."
    )


if __name__ == "__main__":
    main()
