from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field, fields
from datetime import datetime
from pathlib import Path
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml


class ConfigError(ValueError):
    pass


# An IPv4 address or DNS host name (no scheme, port or path).
HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")


@dataclass(frozen=True)
class Display:
    width: int = 800
    height: int = 480
    port: str = "AUTO"
    refresh_seconds: int = 60
    cycle_seconds: int = 15
    theme: str = "auto"
    brightness: int = 80
    night_brightness: int = 25
    night_start: str = "22:00"
    night_end: str = "07:00"
    reverse: bool = False
    adaptive_brightness: bool = False
    min_brightness: int = 45


@dataclass(frozen=True)
class Location:
    name: str = "Paris"
    latitude: float = 48.8566
    longitude: float = 2.3522
    timezone: str = "Europe/Paris"


@dataclass(frozen=True)
class Outlook:
    client_id: str = ""
    authority: str = "https://login.microsoftonline.com/consumers"


@dataclass(frozen=True)
class Polling:
    calendar_seconds: int = 60
    weather_seconds: int = 1800
    photos_seconds: int = 1800
    indoor_seconds: int = 120


@dataclass(frozen=True)
class Indoor:
    enabled: bool = False
    host: str = ""
    sensor: str = ""


@dataclass(frozen=True)
class Photos:
    enabled: bool = True
    folder_path: str = "Pictures/KitchenDash"
    folder_id: str = ""
    max_items: int = 24
    cache_mb: int = 64


@dataclass(frozen=True)
class Power:
    prevent_sleep: bool = True
    headless: bool = True
    disable_unused_hdmi: bool = True
    disable_unused_bluetooth: bool = True


@dataclass(frozen=True)
class Storage:
    state_dir: str = "~/.local/state/kitchendash"


@dataclass(frozen=True)
class Config:
    display: Display = field(default_factory=Display)
    location: Location = field(default_factory=Location)
    outlook: Outlook = field(default_factory=Outlook)
    polling: Polling = field(default_factory=Polling)
    photos: Photos = field(default_factory=Photos)
    indoor: Indoor = field(default_factory=Indoor)
    power: Power = field(default_factory=Power)
    storage: Storage = field(default_factory=Storage)
    locale: str = "en"
    pages: tuple[str, ...] = ("family",)
    source: Path = Path("config.yaml")
    digest: str = ""

    @property
    def timezone(self) -> ZoneInfo:
        return ZoneInfo(self.location.timezone)

    @property
    def state_dir(self) -> Path:
        path = Path(self.storage.state_dir).expanduser()
        return (path if path.is_absolute() else self.source.parent / path).resolve()

    @property
    def token_path(self) -> Path:
        return self.source.parent / "msal-cache.bin"

    @property
    def dirigera_token_path(self) -> Path:
        return self.source.parent / "dirigera-token"


def config_digest(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def load_config(path: Path) -> Config:
    path = path.expanduser().resolve()
    try:
        content = path.read_bytes()
        raw = yaml.safe_load(content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise ConfigError(f"Cannot read configuration: {path} ({type(exc).__name__})") from exc
    if not isinstance(raw, dict):
        raise ConfigError("Configuration must be a YAML mapping")
    sections = {
        "display": Display,
        "location": Location,
        "outlook": Outlook,
        "polling": Polling,
        "photos": Photos,
        "indoor": Indoor,
        "power": Power,
        "storage": Storage,
    }
    unknown = raw.keys() - (sections.keys() | {"locale", "pages"})
    if unknown:
        raise ConfigError(f"Unknown configuration keys: {', '.join(sorted(map(str, unknown)))}")
    values = {}
    for name, cls in sections.items():
        data = raw.get(name, {})
        if not isinstance(data, dict):
            raise ConfigError(f"{name} must be a mapping")
        defaults = cls()
        allowed = {f.name for f in fields(cls)}
        if data.keys() - allowed:
            raise ConfigError(f"Unknown keys in {name}")
        for key, value in data.items():
            expected = type(getattr(defaults, key))
            if expected is float:
                valid = type(value) in (float, int) and math.isfinite(value)
            else:
                valid = type(value) is expected
            if not valid:
                raise ConfigError(f"{name}.{key} must be {expected.__name__}")
        values[name] = cls(**data)
    pages = raw.get("pages", ["family"])
    if (
        not isinstance(pages, list)
        or not pages
        or any(p not in ("family", "weather_detail", "photos") for p in pages)
    ):
        raise ConfigError("pages must list family, weather_detail, and/or photos")
    config = Config(
        **values,
        pages=tuple(pages),
        locale=raw.get("locale", "en"),
        source=path,
        digest=config_digest(content),
    )
    if config.locale not in ("en", "fr"):
        raise ConfigError("locale must be en or fr")
    if (config.display.width, config.display.height) != (800, 480):
        raise ConfigError("The Rev C 5-inch driver requires 800x480 landscape")
    if config.display.theme not in ("auto", "light", "dark"):
        raise ConfigError("display.theme must be auto, light, or dark")
    for name, value in (
        ("display.refresh_seconds", config.display.refresh_seconds),
        ("display.cycle_seconds", config.display.cycle_seconds),
        ("polling.calendar_seconds", config.polling.calendar_seconds),
        ("polling.weather_seconds", config.polling.weather_seconds),
        ("polling.photos_seconds", config.polling.photos_seconds),
        ("photos.max_items", config.photos.max_items),
        ("photos.cache_mb", config.photos.cache_mb),
    ):
        if value <= 0:
            raise ConfigError(f"{name} must be positive")
    if config.polling.indoor_seconds < 30:
        raise ConfigError("polling.indoor_seconds must be at least 30")
    if config.indoor.host and not HOST.fullmatch(config.indoor.host):
        raise ConfigError("indoor.host must be a hub IP address or host name, without https://")
    if config.indoor.enabled and not config.indoor.host:
        raise ConfigError("indoor.enabled requires indoor.host (the DIRIGERA hub address)")
    if config.photos.max_items > 100 or config.photos.cache_mb > 256:
        raise ConfigError("Photo cache limits: max_items <= 100, cache_mb <= 256")
    for value in (
        config.display.brightness,
        config.display.night_brightness,
        config.display.min_brightness,
    ):
        if not 1 <= value <= 100:
            raise ConfigError("Brightness must be between 1 and 100 (screen stays awake)")
    if config.display.adaptive_brightness and (
        config.display.min_brightness > config.display.brightness
    ):
        raise ConfigError("display.min_brightness must not exceed display.brightness")
    try:
        datetime.strptime(config.display.night_start, "%H:%M")
        datetime.strptime(config.display.night_end, "%H:%M")
        _ = config.timezone
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ConfigError("Invalid night schedule or location.timezone") from exc
    if not -90 <= config.location.latitude <= 90 or not -180 <= config.location.longitude <= 180:
        raise ConfigError("Location coordinates are out of range")
    if config.outlook.authority != "https://login.microsoftonline.com/consumers":
        raise ConfigError("Outlook authority must use Microsoft's consumers endpoint")
    if config.outlook.client_id:
        try:
            UUID(config.outlook.client_id)
        except ValueError as exc:
            raise ConfigError(
                "outlook.client_id must be an application UUID, or empty before setup"
            ) from exc
    if "photos" in config.pages and not config.photos.enabled:
        raise ConfigError("The photos page requires photos.enabled: true")
    if not config.photos.folder_id and not config.photos.folder_path.strip("/ "):
        raise ConfigError("Select a OneDrive photo folder, not the entire drive")
    return config
