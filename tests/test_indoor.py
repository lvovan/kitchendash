import os
import string
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, patch

import pytest
import requests

from kitchendash import cli, indoor
from kitchendash.config import Indoor
from kitchendash.indoor import IndoorSource, pair
from kitchendash.render import PALETTES, Renderer
from kitchendash.state import ProviderError, ProviderState, State

NOW = datetime(2026, 12, 22, 17, 19, tzinfo=UTC)


def device(name="Kitchen air", reachable=True, **attributes):
    values = {"currentTemperature": 21.4, "currentRH": 45, "currentPM25": 4, "currentCO2": 820}
    values.update(attributes)
    return {
        "id": name,
        "type": "sensor",
        "deviceType": "environmentSensor",
        "createdAt": "2026-12-01T10:00:00.000Z",
        "isReachable": reachable,
        "lastSeen": "2026-12-22T16:18:00.000Z",
        "attributes": {
            "customName": name,
            "model": "ALPSTUGA air quality monitor",
            "manufacturer": "IKEA of Sweden",
            "firmwareVersion": "1.0.0",
            "hardwareVersion": "1",
            **{key: value for key, value in values.items() if value is not None},
        },
        "capabilities": {"canSend": [], "canReceive": ["customName"]},
        "deviceSet": [],
        "remoteLinks": [],
    }


@pytest.fixture
def paired(config):
    config = replace(config, indoor=Indoor(enabled=True, host="192.168.1.20"))
    config.dirigera_token_path.parent.mkdir(parents=True, exist_ok=True)
    config.dirigera_token_path.write_text("secret-token\n")
    return config


def fetch(config, devices):
    # Exercises the real dirigera parsing of a hub /devices payload.
    with patch("dirigera.Hub.get", return_value=devices) as get:
        result = IndoorSource(config).fetch()
    get.assert_called_once_with("/devices")
    return result


def test_reads_alpstuga_values_through_the_dirigera_models(paired):
    other = {**device("Hall"), "deviceType": "light"}
    assert fetch(paired, [other, device()]) == {
        "temperature": 21.4,
        "humidity": 45,
        "co2": 820,
        "pm25": 4,
    }


def test_sensor_selection_by_name_or_single_co2_sensor(paired):
    vindstyrka = device("Bedroom", currentCO2=None, currentPM25=30)
    assert fetch(paired, [vindstyrka, device()])["co2"] == 820
    named = replace(paired, indoor=replace(paired.indoor, sensor=" bedroom "))
    assert fetch(named, [vindstyrka, device()])["pm25"] == 30
    with pytest.raises(ProviderError, match="indoor.sensor"):
        fetch(paired, [device("A"), device("B")])
    missing = replace(paired, indoor=replace(paired.indoor, sensor="Attic"))
    with pytest.raises(ProviderError, match="not found"):
        fetch(missing, [device()])


def test_offline_sensor_and_implausible_values_are_never_reported(paired):
    with pytest.raises(ProviderError, match="offline"):
        fetch(paired, [device(reachable=False)])
    assert fetch(paired, [device(currentCO2=65000, currentTemperature=None)]) == {
        "temperature": None,
        "humidity": 45,
        "co2": None,
        "pm25": 4,
    }
    with pytest.raises(ProviderError, match="no readings"):
        fetch(
            paired,
            [device(currentTemperature=None, currentRH=None, currentPM25=None, currentCO2=None)],
        )


def test_hub_errors_are_curated_and_auth_failures_ask_for_pairing(paired):
    response = Mock(status_code=401)
    cases = [
        (requests.HTTPError(response=response), "dirigera-pair", True),
        (requests.HTTPError(response=Mock(status_code=500)), "HTTP 500", False),
        (requests.ConnectionError("https://192.168.1.20 secret"), "unreachable", False),
        (ValueError("payload"), "Unexpected", False),
    ]
    for error, message, auth in cases:
        with patch("dirigera.Hub.get", side_effect=error):
            with pytest.raises(ProviderError, match=message) as raised:
                IndoorSource(paired).fetch()
        assert raised.value.auth is auth
        assert "secret" not in str(raised.value)
    # A schema change in the unofficial API surfaces as a failed poll, not a crash.
    with pytest.raises(ProviderError, match="Unexpected"):
        fetch(paired, [{**device(), "attributes": {"customName": "x"}}])


def test_missing_token_requires_pairing(paired):
    paired.dirigera_token_path.unlink()
    with pytest.raises(ProviderError, match="dirigera-pair") as raised:
        IndoorSource(paired).fetch()
    assert raised.value.auth


def test_indoor_readings_are_memory_only_and_count_consecutive_failures(tmp_path):
    reading = {"temperature": 21.0, "humidity": 45, "co2": 820, "pm25": 4}
    state = State()
    state.success("indoor", reading, tmp_path)
    assert not (tmp_path / "indoor.json").exists()
    (tmp_path / "indoor.json").write_text('{"updated": "2026-12-22T10:00:00+00:00", "data": {}}')
    restored = State()
    restored.load(tmp_path)
    assert restored.providers["indoor"].data is None
    state.failure("indoor", ProviderError("hub unreachable"))
    state.failure("indoor", ProviderError("hub unreachable"))
    assert state.providers["indoor"].failures == 2
    state.success("indoor", reading, tmp_path)
    assert state.providers["indoor"].failures == 0
    with pytest.raises(ValueError):
        state.success("indoor", {**reading, "co2": float("nan")}, tmp_path)


def indoor_texts(config, indoor_state, theme="dark"):
    config = replace(config, display=replace(config.display, theme=theme))
    states = State().snapshot()
    states["indoor"] = indoor_state
    with patch("kitchendash.render.text") as draw_text:
        Renderer(config).render(NOW, states)
    return {call.args[2]: call.args[4] for call in draw_text.call_args_list}


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_indoor_line_shows_fresh_values_with_air_quality_bands(config, theme):
    p = PALETTES[theme]
    fresh = ProviderState(
        data={"temperature": 21.4, "humidity": 45, "co2": 1250, "pm25": 40},
        updated=NOW - timedelta(seconds=100),
        failures=2,
    )
    texts = indoor_texts(config, fresh, theme)
    assert texts["Indoor"] == p["muted"]
    assert texts["21°"] == texts["45%"] == p["text"]
    assert texts["1250"] == p["warning"]
    assert texts["40"] == p["next"]
    good = replace(fresh, data={**fresh.data, "co2": 1000, "pm25": 15, "temperature": None})
    texts = indoor_texts(config, good, theme)
    assert texts["1000"] == texts["15"] == p["accent"]
    assert "21°" not in texts
    assert (
        indoor_texts(config, replace(fresh, data={**fresh.data, "co2": 1401}))["1401"]
        == (PALETTES["dark"]["next"])
    )


def test_indoor_line_is_hidden_rather_than_stale(config):
    data = {"temperature": 21.4, "humidity": 45, "co2": 820, "pm25": 4}
    interval = config.polling.indoor_seconds
    hidden = [
        ProviderState(),
        ProviderState(data=data, updated=NOW, error="hub unreachable", failures=3),
        ProviderState(data=data, updated=NOW, error="token rejected", auth_required=True),
        ProviderState(data=data, updated=NOW - timedelta(seconds=3 * interval + 1)),
    ]
    for indoor_state in hidden:
        texts = indoor_texts(config, indoor_state)
        assert "Indoor" not in texts
        assert not any("indoor" in str(value).lower() for value in texts)


def test_pairing_stores_token_privately_without_printing_it(paired, capsys):
    paired.dirigera_token_path.unlink()
    paired.source.write_text("indoor: {enabled: true, host: 192.168.1.20}\n")
    with (
        patch("dirigera.hub.auth.send_challenge", return_value="code") as challenge,
        patch("dirigera.hub.auth.get_token", return_value="new-token") as token,
        patch("builtins.input", return_value="") as prompt,
    ):
        assert cli.main(["--config", str(paired.source), "dirigera-pair"]) == 0
    verifier = challenge.call_args.args[1]
    assert len(verifier) == indoor.VERIFIER_LENGTH
    assert set(verifier) <= set(string.ascii_letters + string.digits + "-._~")
    token.assert_called_once_with("192.168.1.20", "code", verifier)
    prompt.assert_called_once()
    assert paired.dirigera_token_path.read_text() == "new-token"
    if os.name == "posix":
        assert paired.dirigera_token_path.stat().st_mode & 0o777 == 0o600
    assert "new-token" not in capsys.readouterr().out


def test_pairing_requires_a_hub_address_and_reports_failures(config):
    with pytest.raises(ValueError, match="indoor.host"):
        pair(config, lambda: None)
    config = replace(config, indoor=Indoor(host="192.168.1.20"))
    with patch("dirigera.hub.auth.send_challenge", side_effect=requests.ConnectionError()):
        with pytest.raises(ProviderError, match="pairing failed"):
            pair(config, lambda: None)
    assert not config.dirigera_token_path.exists()
