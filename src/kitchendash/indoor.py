"""Indoor air quality from an IKEA environment sensor (e.g. ALPSTUGA) through a DIRIGERA hub.

The hub's local API is undocumented; it is reached through the community `dirigera` library.
The hub presents a self-signed certificate, which that library does not verify, so the hub
must only be addressed on the home network. Only read requests are sent while polling.
"""

from __future__ import annotations

import secrets
import string
from collections.abc import Callable
from typing import Any

from .config import Config, ConfigError
from .state import ProviderError, atomic_write, valid_reading

# RFC 7636 code-verifier characters; generated with a CSPRNG (the library's helper is not).
VERIFIER_ALPHABET = string.ascii_letters + string.digits + "-._~"
VERIFIER_LENGTH = 128
PAIR_HINT = "run kitchendash dirigera-pair"


def read_token(config: Config) -> str:
    try:
        token = config.dirigera_token_path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        token = ""
    if not token:
        raise ProviderError(f"DIRIGERA pairing required: {PAIR_HINT}", auth=True)
    return token


def select_sensor(sensors: list[Any], name: str) -> Any:
    if name:
        wanted = name.strip().casefold()
        matches = [s for s in sensors if s.attributes.custom_name.strip().casefold() == wanted]
        if not matches:
            raise ProviderError("Indoor sensor not found: check indoor.sensor")
    else:
        # Default to the air-quality sensor reporting CO2 (ALPSTUGA), else the only sensor.
        matches = [s for s in sensors if s.attributes.current_c_o2 is not None] or sensors
        if not matches:
            raise ProviderError("No environment sensor on the DIRIGERA hub")
    if len(matches) > 1:
        raise ProviderError("Several environment sensors match: set indoor.sensor")
    return matches[0]


def reading(sensor: Any) -> dict[str, float | None]:
    attributes = sensor.attributes
    values = {
        "temperature": attributes.current_temperature,
        "humidity": attributes.current_r_h,
        "co2": attributes.current_c_o2,
        "pm25": attributes.current_p_m25,
    }
    result = {key: value if valid_reading(value, key) else None for key, value in values.items()}
    if all(value is None for value in result.values()):
        raise ProviderError("Indoor sensor has no readings")
    return result


class IndoorSource:
    """Polls one sensor, reusing the hub connection between polls."""

    def __init__(self, config: Config):
        self.config = config
        self._hub = None
        self._token = None

    def fetch(self) -> dict[str, float | None]:
        token = read_token(self.config)
        try:
            from dirigera import Hub
            from requests import HTTPError, RequestException
        except ImportError:
            raise ProviderError("dirigera library missing: reinstall requirements.lock") from None
        if self._hub is None or token != self._token:
            self._hub = Hub(token=token, ip_address=self.config.indoor.host)
            self._token = token
        try:
            sensors = self._hub.get_environment_sensors()
            sensor = select_sensor(sensors, self.config.indoor.sensor)
            if not sensor.is_reachable:
                # The hub keeps returning the last known values for an offline sensor.
                raise ProviderError("Indoor sensor offline")
            return reading(sensor)
        except HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else 0
            if status in (401, 403):
                raise ProviderError(
                    f"DIRIGERA rejected the token: {PAIR_HINT}", auth=True
                ) from None
            raise ProviderError(f"DIRIGERA request failed (HTTP {status})") from None
        except RequestException:
            raise ProviderError("DIRIGERA hub unreachable") from None
        except (AttributeError, KeyError, TypeError, ValueError):
            # Includes pydantic validation errors when an undocumented API changes.
            raise ProviderError("Unexpected DIRIGERA response") from None


def pair(config: Config, confirm: Callable[[], None]) -> None:
    """Obtain a hub token after the owner presses the hub's action button; never echo it."""
    host = config.indoor.host
    if not host:
        raise ConfigError("Set indoor.host to the DIRIGERA hub address before pairing")
    try:
        from dirigera.hub.auth import get_token, send_challenge
        from requests import RequestException
    except ImportError:
        raise ProviderError("dirigera library missing: reinstall requirements.lock") from None
    verifier = "".join(secrets.choice(VERIFIER_ALPHABET) for _ in range(VERIFIER_LENGTH))
    try:
        code = send_challenge(host, verifier)
        confirm()
        token = get_token(host, code, verifier)
    except RequestException:
        raise ProviderError(
            "DIRIGERA pairing failed: check indoor.host and press the hub's action button"
        ) from None
    except (KeyError, TypeError, ValueError):
        raise ProviderError("Unexpected DIRIGERA pairing response") from None
    if not isinstance(token, str) or not token.strip():
        raise ProviderError("Unexpected DIRIGERA pairing response")
    atomic_write(config.dirigera_token_path, token.strip().encode("utf-8"))
