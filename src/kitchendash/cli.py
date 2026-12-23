from __future__ import annotations

import argparse
import json
import logging
from datetime import datetime
from pathlib import Path

from filelock import Timeout

from .config import ConfigError, load_config
from .graph import Graph
from .render import Renderer
from .state import ProviderError, State, atomic_write
from .weather import fetch_weather


def main(argv=None):
    parser = argparse.ArgumentParser(description="KitchenDash - Turing 5-inch family dashboard")
    parser.add_argument("--config", type=Path, default=Path("~/.config/kitchendash/config.yaml"))
    commands = parser.add_subparsers(dest="command", required=True)
    run_parser = commands.add_parser(
        "run", help="Run continuously (never starts interactive sign-in)"
    )
    run_parser.add_argument(
        "--output-only", action="store_true", help="Write frames without USB access"
    )
    commands.add_parser("validate", help="Validate the single configuration file")
    commands.add_parser("sign-in", help="One-time Microsoft device-code sign-in")
    commands.add_parser(
        "dirigera-pair", help="One-time pairing with the IKEA DIRIGERA hub (indoor sensor)"
    )
    commands.add_parser("status", help="Show provider/display status without private data")
    preview = commands.add_parser("render", help="Render a PNG from cached data (no USB access)")
    preview.add_argument("output", type=Path)
    preview.add_argument("--fetch-weather", action="store_true")
    preview.add_argument("--page", choices=("family", "weather_detail", "photos"), default="family")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    logging.getLogger("msal").setLevel(logging.WARNING)
    try:
        config = load_config(args.config)
        if args.command == "validate":
            print("Configuration valid")
        elif args.command == "sign-in":
            Graph(config).signin()
            print("Outlook sign-in completed. Restart the service to load the account immediately.")
        elif args.command == "dirigera-pair":
            from .indoor import pair

            pair(
                config,
                lambda: input("Press the action button on the DIRIGERA hub, then press Enter: "),
            )
            # The token itself is never printed; the service reads it on its next poll.
            print(f"DIRIGERA paired; token saved to {config.dirigera_token_path} (owner-only).")
            if not config.indoor.enabled:
                print("Set indoor.enabled: true in the configuration to show indoor readings.")
        elif args.command == "run":
            from .app import run

            while run(config, output_only=args.output_only):
                try:
                    config = load_config(args.config)
                except ConfigError as exc:
                    # The file changed again after validation; keep the running settings.
                    logging.error(
                        "Configuration change rejected; keeping current settings: %s", exc
                    )
        elif args.command == "status":
            state = State()
            state.load(config.state_dir)
            summary = {
                name: {"updated": s.updated.isoformat() if s.updated else None}
                for name, s in state.snapshot().items()
            }
            runtime = config.state_dir / "runtime-status.json"
            if runtime.exists():
                summary.update(json.loads(runtime.read_text()))
            display = config.state_dir / "display-status.json"
            if display.exists():
                summary["display"] = json.loads(display.read_text())
            print(json.dumps(summary, indent=2))
        else:
            state = State()
            state.load(config.state_dir)
            if args.fetch_weather:
                state.success("weather", fetch_weather(config), config.state_dir)
            if not config.outlook.client_id:
                state.failure("calendar", ProviderError("Outlook setup required", auth=True))
            now = datetime.now(config.timezone)
            image = Renderer(config).render(now, state.snapshot(), page=args.page)
            atomic_write(args.output, Renderer.png(image))
            print(f"Rendered 800x480 to {args.output}")
        return 0
    except (ConfigError, ProviderError, OSError, Timeout, ValueError, EOFError) as exc:
        # ProviderError messages are curated; OS errors must not expose private URLs/payloads.
        message = str(exc) if isinstance(exc, (ConfigError, ProviderError)) else type(exc).__name__
        logging.error("%s", message)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
