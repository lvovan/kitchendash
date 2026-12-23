from __future__ import annotations

import json
import logging
import signal
import time
from datetime import datetime
from threading import Event, Thread

from filelock import FileLock

from .config import Config, ConfigError, config_digest, load_config
from .display import Display
from .graph import Graph, fetch_calendar, fetch_photos
from .render import Renderer
from .state import ProviderError, State, atomic_write
from .weather import automatic_theme, fetch_weather

logger = logging.getLogger(__name__)

# Hashing the small, page-cached config file is negligible work, even on a Pi 3.
CONFIG_CHECK_SECONDS = 10
RELOAD_JOIN_SECONDS = 20
# Survives in-process reloads so a stop request during a reload is not forgotten.
terminated = Event()


def brightness_at(config: Config, now: datetime) -> int:
    start = datetime.strptime(config.display.night_start, "%H:%M").time()
    end = datetime.strptime(config.display.night_end, "%H:%M").time()
    current = now.time().replace(tzinfo=None)
    night = start <= current < end if start < end else current >= start or current < end
    return config.display.night_brightness if night else config.display.brightness


def next_refresh(timestamp: float, interval: int) -> float:
    return (timestamp // interval + 1) * interval


class ConfigWatch:
    """Reports a saved configuration whose content hash differs and which validates."""

    def __init__(self, config: Config):
        self.path = config.source
        self.active = self.seen = config.digest

    def changed(self) -> bool:
        try:
            digest = config_digest(self.path.read_bytes())
        except OSError:
            digest = None
        if digest == self.seen:
            return False
        # Remember rejected content so it is validated and logged only once.
        self.seen = digest
        if digest is None:
            logger.error("Configuration file unreadable; keeping current settings")
            return False
        if digest == self.active:
            return False
        try:
            load_config(self.path)
        except ConfigError as exc:
            logger.error("Configuration change rejected; keeping current settings: %s", exc)
            return False
        return True


def worker(name, callback, interval, state, directory, stop):
    failures = 0
    previous_error = None
    while not stop.is_set():
        try:
            data = callback()
            if stop.is_set():
                # A reload may already be running new workers; never overwrite their caches.
                return
            state.success(name, data, directory)
            if previous_error:
                logger.info("%s provider recovered", name)
            previous_error = None
            failures = 0
            delay = interval
        except ProviderError as exc:
            if stop.is_set():
                return
            state.failure(name, exc)
            if str(exc) != previous_error:
                logger.warning("%s: %s", name, exc)
            previous_error = str(exc)
            failures += 1
            delay = max(min(30 * 2 ** min(failures - 1, 6), interval), exc.retry_after)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            # Do not log exception text: provider payloads can contain private subjects/URLs.
            error = ProviderError(f"{name} provider failed ({type(exc).__name__})")
            state.failure(name, error)
            logger.error("%s", error)
            delay = min(interval, 300)
        if stop.wait(delay):
            return


def run(config: Config, *, output_only=False) -> bool:
    """Run until stopped; return True when a valid configuration change requires a restart."""
    config.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    with FileLock(str(config.state_dir / "service.lock"), timeout=0, mode=0o600):
        return _run(config, output_only=output_only)


def _run(config: Config, *, output_only=False) -> bool:
    stop = Event()
    state = State()
    watch = ConfigWatch(config) if config.digest else None
    reload = False
    threads = []

    def shutdown(*_):
        terminated.set()
        stop.set()
        state.changed.set()

    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, shutdown)
    if terminated.is_set():
        # A stop request arrived while the previous run was reloading.
        return False
    state.load(config.state_dir)
    if not config.outlook.client_id:
        error = ProviderError("Outlook setup required", auth=True)
        state.failure("calendar", error)
        state.failure("photos", error)
        logger.warning("Outlook setup required: set outlook.client_id and run sign-in")
    renderer = Renderer(config)
    display = None if output_only else Display(config)
    tasks = [("weather", lambda: fetch_weather(config), config.polling.weather_seconds)]
    if config.outlook.client_id:
        calendar_graph = Graph(config)
        tasks.append(
            (
                "calendar",
                lambda: fetch_calendar(config, calendar_graph),
                config.polling.calendar_seconds,
            )
        )
        if config.photos.enabled:
            photo_graph = Graph(config)
            tasks.append(
                (
                    "photos",
                    lambda: fetch_photos(config, photo_graph, stop),
                    config.polling.photos_seconds,
                )
            )
    for name, callback, interval in tasks:
        thread = Thread(
            target=worker,
            args=(
                name,
                callback,
                interval,
                state,
                config.state_dir,
                stop,
            ),
            name=name,
            daemon=True,
        )
        thread.start()
        threads.append(thread)
    logger.info(
        "KitchenDash started; refresh=%ss, calendar=%ss, pages=%s",
        config.display.refresh_seconds,
        config.polling.calendar_seconds,
        ",".join(config.pages),
    )
    refresh = 0.0
    retry = 0.0
    started = time.monotonic()
    config_check = started + CONFIG_CHECK_SECONDS
    previous = None
    frame = None
    usb_error = False
    try:
        while not stop.is_set():
            now = datetime.now(config.timezone)
            mono = time.monotonic()
            timestamp = now.timestamp()
            if watch is not None and mono >= config_check:
                config_check = mono + CONFIG_CHECK_SECONDS
                if watch.changed():
                    logger.info("Configuration changed; restarting with the new settings")
                    reload = True
                    break
            state.changed.clear()
            states = state.snapshot()
            cycle = int((mono - started) // config.display.cycle_seconds)
            page = config.pages[cycle % len(config.pages)]
            photo = cycle // len(config.pages)
            theme = automatic_theme(config, states["weather"].data, now)
            brightness = brightness_at(config, now)
            # Provider changes prompt a redraw without increasing their polling frequency.
            version = tuple((s.updated, s.error, s.auth_required) for s in states.values())
            identity = (page, photo if page == "photos" else 0, theme, brightness, version)
            changed = timestamp >= refresh or identity != previous
            if changed:
                frame = renderer.render(now, states, page=page, photo=photo)
                if output_only:
                    # Only USB-less sessions need the PNG; skipping it spares the SD card.
                    atomic_write(config.state_dir / "last-frame.png", renderer.png(frame))
                refresh = next_refresh(timestamp, config.display.refresh_seconds)
                previous = identity
                atomic_write(
                    config.state_dir / "runtime-status.json",
                    json.dumps(
                        {
                            name: {
                                "updated": s.updated.isoformat() if s.updated else None,
                                "error": s.error,
                                "auth_required": s.auth_required,
                            }
                            for name, s in states.items()
                        }
                    ).encode(),
                )
            if (
                display is not None
                and frame is not None
                and (changed or usb_error)
                and mono >= retry
            ):
                try:
                    display.show(frame, brightness)
                    if usb_error:
                        logger.info("USB display reconnected")
                    usb_error = False
                    atomic_write(
                        config.state_dir / "display-status.json",
                        json.dumps(
                            {
                                "last_success": now.isoformat(),
                                "connected": True,
                            }
                        ).encode(),
                    )
                except OSError:
                    if not usb_error:
                        logger.error("USB display unavailable; retrying every 5 seconds")
                    usb_error = True
                    retry = time.monotonic() + 5
                    atomic_write(
                        config.state_dir / "display-status.json",
                        json.dumps(
                            {
                                "connected": False,
                                "last_failure": now.isoformat(),
                            }
                        ).encode(),
                    )
            if display is not None and not usb_error:
                try:
                    display.keepalive()
                except OSError:
                    logger.error("USB display unavailable; retrying every 5 seconds")
                    usb_error = True
                    retry = time.monotonic()
            current = time.time()
            # Wake only at a deadline or a provider notification, not on a polling loop.
            wait = min(max(refresh - current, 0.1), 60 - current % 60)
            if len(config.pages) > 1:
                wait = min(
                    wait,
                    config.display.cycle_seconds
                    - ((time.monotonic() - started) % config.display.cycle_seconds),
                )
            if usb_error:
                wait = min(wait, max(retry - time.monotonic(), 0.1))
            elif display is not None and (keepalive := display.keepalive_in()) is not None:
                wait = min(wait, keepalive)
            if watch is not None:
                wait = min(wait, config_check - time.monotonic())
            if not stop.is_set():
                state.changed.wait(max(wait, 0.1))
    finally:
        stop.set()
        if display:
            display.close()
        if reload:
            # Let in-flight fetches stop cleanly before new workers reuse the caches.
            deadline = time.monotonic() + RELOAD_JOIN_SECONDS
            for thread in threads:
                while thread.is_alive() and time.monotonic() < deadline and not terminated.is_set():
                    thread.join(0.5)
        logger.info("KitchenDash stopped")
    return reload and not terminated.is_set()
