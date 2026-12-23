from __future__ import annotations

import json
import logging
import math
import os
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, RLock
from typing import Any

logger = logging.getLogger(__name__)

# Plausible sensor limits; values outside them are treated as missing.
INDOOR_RANGES = {
    "temperature": (-40.0, 85.0),
    "humidity": (0.0, 100.0),
    "co2": (0.0, 10000.0),
    "pm25": (0.0, 1000.0),
}
# Never written to or restored from disk, so an old reading cannot reappear after a restart.
MEMORY_ONLY = frozenset({"indoor"})


def valid_reading(value: Any, key: str) -> bool:
    low, high = INDOOR_RANGES[key]
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def validate_data(name: str, data: dict) -> None:
    if not isinstance(data, dict):
        raise ValueError("Invalid provider data")
    if name == "calendar":
        if not isinstance(data.get("events"), list):
            raise ValueError("Invalid calendar data")
        for event in data["events"]:
            if not isinstance(event, dict) or not isinstance(event.get("title"), str):
                raise ValueError("Invalid event")
            if type(event.get("all_day")) is not bool:
                raise ValueError("Invalid all-day value")
            for key in ("start", "end"):
                if datetime.fromisoformat(event[key]).tzinfo is None:
                    raise ValueError("Missing event timezone")
    elif name == "weather":
        if not math.isfinite(data["temperature"]) or type(data["code"]) is not int:
            raise ValueError("Invalid weather value")
        apparent = data.get("apparent_temperature")
        if apparent is not None and not math.isfinite(apparent):
            raise ValueError("Invalid apparent temperature")
        # Older caches remain usable while the provider fetches the new hourly fields.
        if not isinstance(data.get("hourly", []), list):
            raise ValueError("Invalid hourly forecast")
        for hour in data.get("hourly", []):
            if datetime.fromisoformat(hour["time"]).tzinfo is None:
                raise ValueError("Missing forecast timezone")
            probability, amount = hour["probability"], hour["precipitation"]
            if probability is not None and (
                not math.isfinite(probability) or not 0 <= probability <= 100
            ):
                raise ValueError("Invalid precipitation probability")
            if amount is not None and (not math.isfinite(amount) or amount < 0):
                raise ValueError("Invalid precipitation amount")
        if not isinstance(data.get("radiation", []), list):
            raise ValueError("Invalid solar radiation forecast")
        for quarter in data.get("radiation", []):
            if datetime.fromisoformat(quarter["time"]).tzinfo is None:
                raise ValueError("Missing radiation timezone")
            if not math.isfinite(quarter["ghi"]) or quarter["ghi"] < 0:
                raise ValueError("Invalid solar radiation")
        if not isinstance(data["days"], dict):
            raise ValueError("Invalid weather days")
        for day, values in data["days"].items():
            datetime.fromisoformat(day)
            if not math.isfinite(values["min"]) or not math.isfinite(values["max"]):
                raise ValueError("Invalid temperature range")
            for key in ("sunrise", "sunset"):
                if values[key] is not None:
                    datetime.fromisoformat(values[key])
    elif name == "photos":
        if not isinstance(data.get("files"), list):
            raise ValueError("Invalid photo manifest")
        for filename in data["files"]:
            if not isinstance(filename, str) or Path(filename).name != filename:
                raise ValueError("Invalid photo filename")
    elif name == "indoor":
        if set(data) != set(INDOOR_RANGES):
            raise ValueError("Invalid indoor data")
        if all(value is None for value in data.values()):
            raise ValueError("No indoor readings")
        for key, value in data.items():
            if value is not None and not valid_reading(value, key):
                raise ValueError("Invalid indoor reading")


class ProviderError(RuntimeError):
    def __init__(self, message: str, *, auth: bool = False, retry_after: int = 0):
        super().__init__(message)
        self.auth = auth
        self.retry_after = retry_after


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


@dataclass
class ProviderState:
    data: dict[str, Any] | None = None
    updated: datetime | None = None
    error: str | None = None
    auth_required: bool = False
    # Consecutive failed fetches since the last success.
    failures: int = 0


@dataclass
class State:
    providers: dict[str, ProviderState] = field(
        default_factory=lambda: {
            name: ProviderState() for name in ("calendar", "weather", "photos", "indoor")
        }
    )
    lock: RLock = field(default_factory=RLock)
    changed: Event = field(default_factory=Event)

    def snapshot(self) -> dict[str, ProviderState]:
        with self.lock:
            return {name: ProviderState(**vars(state)) for name, state in self.providers.items()}

    def success(self, name: str, data: dict, directory: Path) -> None:
        validate_data(name, data)
        now = datetime.now(UTC)
        if name not in MEMORY_ONLY:
            encoded = json.dumps({"updated": now.isoformat(), "data": data}).encode("utf-8")
            atomic_write(directory / f"{name}.json", encoded)
        with self.lock:
            self.providers[name] = ProviderState(data=data, updated=now)
        self.changed.set()

    def failure(self, name: str, error: ProviderError) -> None:
        with self.lock:
            self.providers[name].error = str(error)
            self.providers[name].auth_required = error.auth
            self.providers[name].failures += 1
        self.changed.set()

    def load(self, directory: Path) -> None:
        for name in self.providers.keys() - MEMORY_ONLY:
            path = directory / f"{name}.json"
            if not path.exists():
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                updated = datetime.fromisoformat(payload["updated"])
                if updated.tzinfo is None or not isinstance(payload["data"], dict):
                    raise ValueError("Invalid cached state")
                validate_data(name, payload["data"])
                self.providers[name] = ProviderState(data=payload["data"], updated=updated)
            except (OSError, ValueError, KeyError, TypeError):
                logger.warning("Ignoring invalid %s cache; fresh data will be requested", name)


def stale(state: ProviderState, now: datetime, seconds: int) -> bool:
    return state.updated is None or (now - state.updated).total_seconds() > seconds
