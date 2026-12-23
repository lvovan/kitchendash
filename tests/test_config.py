from pathlib import Path

import pytest

from kitchendash.app import ConfigWatch
from kitchendash.config import Config, ConfigError, load_config


@pytest.mark.parametrize(
    "content",
    [
        "display: {refresh_seconds: 0}",
        "display: {refresh_seconds: true}",
        "display: {reverse: 'true'}",
        "polling: {calendar_seconds: 0}",
        "polling: {calendar_seconds: true}",
        "display: {width: 480}",
        "display: {night_start: '25:01'}",
        "display: {night_start: '22:30:45'}",
        "location: {latitude: .nan}",
        "location: {timezone: not/a/timezone}",
        "outlook: {authority: 'https://example.com'}",
        "outlook: {client_id: not-an-id}",
        "pages: [photos]\nphotos: {enabled: false}",
        "photos: {folder_path: ''}",
        "extra: false",
        "display: {refresh_second: 60}",
        "display: {adaptive_brightness: 'yes'}",
        "display: {min_brightness: 0}",
        "display: {adaptive_brightness: true, brightness: 40, min_brightness: 50}",
        "indoor: {enabled: true}",
        "indoor: {host: 'https://192.168.1.20'}",
        "indoor: {host: '192.168.1.20:8443'}",
        "polling: {indoor_seconds: 10}",
    ],
)
def test_invalid_config_is_explicit(tmp_path, content):
    path = tmp_path / "config.yaml"
    path.write_text(content)
    with pytest.raises(ConfigError):
        load_config(path)


def test_single_file_overrides(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text(
        "locale: fr\ndisplay: {refresh_seconds: 30}\n"
        "polling: {calendar_seconds: 137}\npages: [family, weather_detail]"
    )
    config = load_config(path)
    assert config.display.refresh_seconds == 30
    assert config.polling.calendar_seconds == 137
    assert config.locale == "fr"
    assert config.pages == ("family", "weather_detail")
    assert config.token_path == tmp_path / "msal-cache.bin"


def test_upside_down_mount_option_is_loaded_as_a_boolean(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("display: {reverse: true}")
    assert load_config(path).display.reverse is True


def test_commented_example_config_matches_defaults():
    example = load_config(Path(__file__).parents[1] / "config.example.yaml")
    assert example.display == Config().display
    assert example.display.adaptive_brightness is False
    assert example.indoor == Config().indoor
    assert example.polling == Config().polling


def test_config_watch_reports_only_valid_content_changes(tmp_path, caplog):
    path = tmp_path / "config.yaml"
    path.write_text("locale: en\n")
    watch = ConfigWatch(load_config(path))
    assert not watch.changed()
    path.write_text("locale: en\n")  # rewritten with identical content
    assert not watch.changed()
    path.write_text("locale: xx\n")
    assert not watch.changed()
    assert not watch.changed()
    assert caplog.text.count("Configuration change rejected") == 1
    path.unlink()
    assert not watch.changed()
    path.write_text("locale: en\n")  # restored to the active content
    assert not watch.changed()
    path.write_text("locale: fr\n")
    assert watch.changed()
