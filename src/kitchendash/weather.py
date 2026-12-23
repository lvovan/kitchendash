from __future__ import annotations

from datetime import datetime

import requests

from .config import Config
from .state import ProviderError, validate_data

API = "https://api.open-meteo.com/v1/forecast"


def fetch_weather(config: Config) -> dict:
    try:
        response = requests.get(
            API,
            params={
                "latitude": config.location.latitude,
                "longitude": config.location.longitude,
                "timezone": config.location.timezone,
                "timeformat": "unixtime",
                "temperature_unit": "celsius",
                "precipitation_unit": "mm",
                "current": "temperature_2m,apparent_temperature,weather_code",
                "daily": "temperature_2m_min,temperature_2m_max,sunrise,sunset",
                "hourly": "precipitation_probability,precipitation",
                # Sunlight (W/m², clouds included) for adaptive brightness.
                "minutely_15": "shortwave_radiation",
                "forecast_days": 2,
            },
            timeout=(5, 20),
        )
        response.raise_for_status()
        result = response.json()

        def local_time(timestamp):
            return datetime.fromtimestamp(timestamp, config.timezone).isoformat()

        daily = result["daily"]
        days = {}
        for i, day in enumerate(daily["time"]):
            days[local_time(day)[:10]] = {
                "sunrise": local_time(daily["sunrise"][i]) if daily["sunrise"][i] else None,
                "sunset": local_time(daily["sunset"][i]) if daily["sunset"][i] else None,
                "min": float(daily["temperature_2m_min"][i]),
                "max": float(daily["temperature_2m_max"][i]),
            }
        hourly = result["hourly"]
        hours = [
            {
                "time": local_time(timestamp),
                "probability": hourly["precipitation_probability"][i],
                "precipitation": hourly["precipitation"][i],
            }
            for i, timestamp in enumerate(hourly["time"])
        ]
        quarters = result.get("minutely_15") or {"time": [], "shortwave_radiation": []}
        radiation = [
            {"time": local_time(timestamp), "ghi": quarters["shortwave_radiation"][i]}
            for i, timestamp in enumerate(quarters["time"])
            if quarters["shortwave_radiation"][i] is not None
        ]
        data = {
            "temperature": float(result["current"]["temperature_2m"]),
            "apparent_temperature": result["current"]["apparent_temperature"],
            "code": int(result["current"]["weather_code"]),
            "days": days,
            "hourly": hours,
            "radiation": radiation,
        }
        validate_data("weather", data)
        return data
    except requests.RequestException as exc:
        raise ProviderError("Weather API unavailable") from exc
    except (KeyError, TypeError, ValueError, IndexError, OverflowError, OSError) as exc:
        raise ProviderError("Weather API returned invalid data") from exc


def hourly_forecast(data: dict, now: datetime) -> list[dict]:
    return sorted(
        (
            hour
            for hour in data.get("hourly", [])
            if datetime.fromisoformat(hour["time"]).timestamp() >= now.timestamp()
        ),
        key=lambda hour: datetime.fromisoformat(hour["time"]).timestamp(),
    )[:6]


def automatic_theme(config: Config, weather: dict | None, now: datetime) -> tuple[str, bool]:
    if config.display.theme != "auto":
        return config.display.theme, True
    day = (weather or {}).get("days", {}).get(now.date().isoformat())
    if day:
        try:
            sunrise = datetime.fromisoformat(day["sunrise"])
            sunset = datetime.fromisoformat(day["sunset"])
            sunrise = sunrise.replace(tzinfo=config.timezone) if sunrise.tzinfo is None else sunrise
            sunset = sunset.replace(tzinfo=config.timezone) if sunset.tzinfo is None else sunset
            if sunrise.date() == now.date() == sunset.date():
                return ("light" if sunrise <= now < sunset else "dark"), True
        except (ValueError, KeyError, TypeError):
            pass
    # A visible warning accompanies this safe startup theme; no fabricated solar times.
    return "dark", False


def weather_kind(code: int) -> str:
    if code == 0:
        return "clear"
    if code in (1, 2):
        return "partly"
    if code == 3:
        return "cloudy"
    if code in (45, 48):
        return "fog"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code in (95, 96, 99):
        return "storm"
    if code in (51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82):
        return "rain"
    return "unknown"
