from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import Mock, patch

import pytest
import requests

from kitchendash.config import Display
from kitchendash.state import ProviderError, validate_data
from kitchendash.weather import automatic_theme, fetch_weather, hourly_forecast


@pytest.mark.parametrize(
    ("hour", "minute", "expected"),
    [
        (7, 59, "dark"),
        (8, 0, "light"),
        (16, 59, "light"),
        (17, 0, "dark"),
    ],
)
def test_solar_boundaries(config, hour, minute, expected):
    data = {
        "days": {
            "2026-12-22": {
                "sunrise": "2026-12-22T08:00",
                "sunset": "2026-12-22T17:00",
            }
        }
    }
    assert automatic_theme(
        config,
        data,
        datetime(
            2026,
            12,
            22,
            hour,
            minute,
            tzinfo=config.timezone,
        ),
    ) == (expected, True)


def test_old_dates_are_not_reused_for_sunrise(config):
    data = {"days": {"2026-12-21": {"sunrise": "2026-12-21T08:00"}}}
    assert automatic_theme(
        config,
        data,
        datetime(
            2026,
            12,
            22,
            12,
            tzinfo=config.timezone,
        ),
    ) == ("dark", False)


def test_explicit_theme_override(config):
    config = replace(config, display=Display(theme="light"))
    assert automatic_theme(config, None, datetime.now(config.timezone)) == ("light", True)


def weather_response(config):
    def timestamp(value):
        return int(datetime.fromisoformat(value).replace(tzinfo=config.timezone).timestamp())

    return {
        "current": {"temperature_2m": 7.0, "apparent_temperature": 4, "weather_code": 3},
        "daily": {
            "time": [timestamp("2026-12-22T00:00")],
            "sunrise": [timestamp("2026-12-22T08:00")],
            "sunset": [timestamp("2026-12-22T17:00")],
            "temperature_2m_min": [4],
            "temperature_2m_max": [9],
        },
        "hourly": {
            "time": [timestamp("2026-12-22T18:00"), timestamp("2026-12-22T19:00")],
            "precipitation_probability": [65, None],
            "precipitation": [0.8, None],
        },
        "minutely_15": {
            "time": [timestamp("2026-12-22T12:00"), timestamp("2026-12-22T12:15")],
            "shortwave_radiation": [210.5, None],
        },
    }


def test_weather_request_includes_solar_apparent_and_hourly_fields(config):
    response = Mock()
    response.json.return_value = weather_response(config)
    with patch("kitchendash.weather.requests.get", return_value=response) as get:
        data = fetch_weather(config)
    params = get.call_args.kwargs["params"]
    assert "sunrise,sunset" in params["daily"]
    assert params["timezone"] == "Europe/Paris"
    assert params["forecast_days"] == 2
    assert params["hourly"] == "precipitation_probability,precipitation"
    assert "apparent_temperature" in params["current"]
    assert params["timeformat"] == "unixtime"
    assert params["temperature_unit"] == "celsius"
    assert params["precipitation_unit"] == "mm"
    assert data["days"]["2026-12-22"]["sunset"] == "2026-12-22T17:00:00+01:00"
    assert data["apparent_temperature"] == 4
    assert data["hourly"][0] == {
        "time": "2026-12-22T18:00:00+01:00",
        "probability": 65,
        "precipitation": 0.8,
    }
    assert data["hourly"][1]["precipitation"] is None
    assert params["minutely_15"] == "shortwave_radiation"
    assert data["radiation"] == [{"time": "2026-12-22T12:00:00+01:00", "ghi": 210.5}]


@pytest.mark.parametrize("value", [-1, float("nan")])
def test_invalid_solar_radiation_surfaces_provider_errors(config, value):
    response = Mock()
    response.json.return_value = weather_response(config)
    response.json.return_value["minutely_15"]["shortwave_radiation"][0] = value
    with patch("kitchendash.weather.requests.get", return_value=response):
        with pytest.raises(ProviderError, match="invalid data"):
            fetch_weather(config)


@pytest.mark.parametrize("value", [-1, 101, float("nan")])
def test_invalid_hourly_measurements_surface_provider_errors(config, value):
    response = Mock()
    response.json.return_value = weather_response(config)
    response.json.return_value["hourly"]["precipitation_probability"][0] = value
    with patch("kitchendash.weather.requests.get", return_value=response):
        with pytest.raises(ProviderError, match="invalid data"):
            fetch_weather(config)


def test_hourly_forecast_uses_six_future_hours_across_midnight_and_dst(config):
    now = datetime.fromisoformat("2026-10-25T01:30:00+02:00")
    # Absolute timestamps retain both occurrences of 02:00 at the autumn clock change.
    first = datetime.fromisoformat("2026-10-25T00:00:00+02:00")
    hours = [
        {
            "time": datetime.fromtimestamp(
                first.timestamp() + i * 3600, config.timezone
            ).isoformat(),
            "probability": None,
            "precipitation": None,
        }
        for i in range(10)
    ]
    selected = hourly_forecast({"hourly": list(reversed(hours))}, now)
    assert len(selected) == 6
    assert [h["time"] for h in selected[:2]] == [
        "2026-10-25T02:00:00+02:00",
        "2026-10-25T02:00:00+01:00",
    ]
    midnight = datetime.fromisoformat("2026-12-22T23:19:00+01:00")
    next_hour = {"time": (midnight.replace(minute=0) + timedelta(hours=1)).isoformat()}
    assert hourly_forecast({"hourly": [next_hour]}, midnight) == [next_hour]
    assert hourly_forecast({}, midnight) == []


def test_cached_hourly_measurements_are_validated(config):
    base = {
        "temperature": 7,
        "code": 3,
        "days": {},
        "hourly": [{"time": "2026-12-22T18:00:00+01:00", "probability": 50, "precipitation": -1}],
    }
    with pytest.raises(ValueError, match="precipitation amount"):
        validate_data("weather", base)


def test_weather_errors_do_not_expose_urls(config):
    with patch("kitchendash.weather.requests.get", side_effect=requests.Timeout("secret URL")):
        with pytest.raises(ProviderError, match="Weather API unavailable") as error:
            fetch_weather(config)
    assert "secret" not in str(error.value)
