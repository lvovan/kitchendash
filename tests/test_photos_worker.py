import io
from datetime import datetime
from threading import Event
from unittest.mock import Mock

import pytest
from PIL import Image

from kitchendash.app import worker
from kitchendash.graph import fetch_photos
from kitchendash.state import ProviderError, State


def test_photos_are_downscaled_cached_and_removed_when_unselected(config):
    content = io.BytesIO()
    Image.new("RGB", (1200, 900), "blue").save(content, format="PNG")
    graph = Mock()
    graph.items.return_value = [
        {
            "id": "photo1",
            "file": {"mimeType": "image/png"},
            "lastModifiedDateTime": "2026-12-22T12:00:00Z",
        }
    ]
    response = Mock()
    response.iter_content.return_value = [content.getvalue()]
    graph.get.return_value.__enter__ = Mock(return_value=response)
    graph.get.return_value.__exit__ = Mock(return_value=False)
    result = fetch_photos(config, graph)
    assert result == {"files": ["photo1.jpg"]}
    with Image.open(config.state_dir / "photos" / "photo1.jpg") as photo:
        assert photo.size == (800, 480)
    graph.get.reset_mock()
    fetch_photos(config, graph)
    graph.get.assert_not_called()
    graph.items.return_value = []
    assert fetch_photos(config, graph) == {"files": []}
    assert not (config.state_dir / "photos" / "photo1.jpg").exists()


def test_cancelled_photo_sync_keeps_cache_and_skips_state_write(config):
    directory = config.state_dir / "photos"
    directory.mkdir(parents=True)
    (directory / "kept.jpg").write_bytes(b"jpeg")
    graph = Mock()
    graph.items.return_value = []
    stop = Event()
    stop.set()
    with pytest.raises(ProviderError):
        fetch_photos(config, graph, stop)
    assert (directory / "kept.jpg").exists()
    state = State()
    worker(
        "photos",
        Mock(return_value={"files": []}),
        60,
        state,
        config.state_dir,
        Mock(is_set=Mock(side_effect=[False, True])),
    )
    assert not (config.state_dir / "photos.json").exists()


def test_provider_failure_preserves_cache_and_respects_server_backoff(tmp_path):
    state = State()
    state.success("calendar", {"events": []}, tmp_path)
    updated = state.snapshot()["calendar"].updated
    stop = Mock()
    stop.is_set.return_value = False
    stop.wait.return_value = True
    callback = Mock(side_effect=ProviderError("Throttled", retry_after=120))
    worker("calendar", callback, 300, state, tmp_path, stop)
    stop.wait.assert_called_once_with(120)
    assert state.snapshot()["calendar"].updated == updated
    assert state.snapshot()["calendar"].data == {"events": []}


def test_calendar_cache_still_filters_expired_events_after_failed_poll(config, tmp_path):
    from kitchendash.graph import upcoming_events

    state = State()
    state.success(
        "calendar",
        {
            "events": [
                {
                    "title": "Finished",
                    "start": "2026-12-22T11:00:00+01:00",
                    "end": "2026-12-22T12:00:00+01:00",
                    "all_day": False,
                }
            ]
        },
        tmp_path,
    )
    state.failure("calendar", ProviderError("Offline"))
    assert (
        upcoming_events(
            state.snapshot()["calendar"].data, datetime(2026, 12, 22, 12, 1, tzinfo=config.timezone)
        )
        == []
    )
