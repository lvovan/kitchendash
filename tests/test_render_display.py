import threading
import time
from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock, patch

import pytest
from PIL import Image, ImageChops

from kitchendash import app
from kitchendash import display as display_module
from kitchendash.app import _run, brightness_at, next_refresh
from kitchendash.config import Display as DisplayConfig
from kitchendash.config import Outlook, Polling, load_config
from kitchendash.display import BoundedRevC, Display, Orientation
from kitchendash.render import PALETTES, Renderer, temperature_color
from kitchendash.state import ProviderError, ProviderState, State


def data(config):
    now = datetime(2026, 12, 22, 17, 19, tzinfo=config.timezone)
    state = State()
    state.providers["calendar"] = ProviderState(
        data={
            "events": [
                {
                    "title": "Family dinner",
                    "start": "2026-12-22T18:30:00+01:00",
                    "end": "2026-12-22T19:30:00+01:00",
                    "all_day": False,
                },
                {
                    "title": "School drop-off",
                    "start": "2026-12-23T08:00:00+01:00",
                    "end": "2026-12-23T09:00:00+01:00",
                    "all_day": False,
                },
            ]
        },
        updated=now,
    )
    return now, state


@pytest.mark.parametrize("locale", ["en", "fr"])
def test_today_bold_tomorrow_normal_and_long_titles_fit(config, locale):
    config = replace(config, locale=locale)
    now, state = data(config)
    renderer = Renderer(config)
    with patch("kitchendash.render.text") as draw_text:
        renderer.render(now, state.snapshot())
    calls = {call.args[2]: call.kwargs for call in draw_text.call_args_list}
    assert calls["Family dinner"]["bold"] is True
    assert calls["School drop-off"]["bold"] is False
    assert calls["School drop-off"]["width"] == 216


def test_no_auth_is_not_presented_as_empty_calendar(config):
    now, state = data(config)
    state.providers["calendar"] = ProviderState()
    state.failure("calendar", ProviderError("setup required", auth=True))
    with patch("kitchendash.render.text") as draw_text:
        Renderer(config).render(now, state.snapshot())
    values = [call.args[2] for call in draw_text.call_args_list]
    assert "Set outlook.client_id, then run sign-in" in values
    assert "No more events today or tomorrow" not in values


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_enriched_agenda_status_colors_and_start_end_ranges(config, theme):
    config = replace(config, display=DisplayConfig(theme=theme), locale="fr")
    now, state = data(config)
    state.providers["calendar"].data["events"].insert(
        0,
        {
            "title": "Finished",
            "start": "2026-12-22T15:00:00+01:00",
            "end": "2026-12-22T16:00:00+01:00",
            "all_day": False,
        },
    )
    with patch("kitchendash.render.text") as draw_text:
        Renderer(config).render(now, state.snapshot())
    calls = {call.args[2]: call for call in draw_text.call_args_list}
    assert calls["Finished"].args[4] == PALETTES[theme]["past"]
    assert calls["Family dinner"].args[4] == PALETTES[theme]["next"]
    assert not calls["Finished"].kwargs["bold"]
    assert "Aujourd'hui · Terminé" in calls
    assert "Aujourd'hui · Prochain" in calls
    assert "15:00 – 16:00" in calls
    assert "18:30 – 19:30" in calls
    assert "08:00 – 09:00" in calls


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("count", [3, 4])
def test_more_indicator_is_drawn_only_when_near_events_are_hidden(config, theme, count):
    config = replace(config, display=DisplayConfig(theme=theme))
    now, state = data(config)
    state.providers["calendar"].data["events"] = [
        {
            "title": f"Event {i}",
            "start": f"2026-12-23T{8 + i:02d}:00:00+01:00",
            "end": f"2026-12-23T{9 + i:02d}:00:00+01:00",
            "all_day": False,
        }
        for i in range(count)
    ]
    with patch("kitchendash.render.text") as draw_text:
        Renderer(config).render(now, state.snapshot())
    values = [call.args[2] for call in draw_text.call_args_list]
    assert values.count("+") == (1 if count > 3 else 0)
    assert "Event 3" not in values


@pytest.mark.parametrize(
    "locale,day,expected",
    [
        ("fr", 24, "Après-demain"),
        ("fr", 25, "Vendredi 25/12"),
        ("en", 24, "Day after tomorrow"),
        ("en", 25, "Friday 12/25"),
    ],
)
def test_extended_agenda_event_is_never_mislabeled_as_tomorrow(config, locale, day, expected):
    config = replace(config, locale=locale)
    now, state = data(config)
    state.providers["calendar"].data["events"] = [
        state.providers["calendar"].data["events"][0],
        {
            "title": "Following",
            "start": f"2026-12-{day}T08:00:00+01:00",
            "end": f"2026-12-{day}T09:00:00+01:00",
            "all_day": False,
        },
    ]
    with patch("kitchendash.render.text") as draw_text:
        Renderer(config).render(now, state.snapshot())
    values = [call.args[2] for call in draw_text.call_args_list]
    assert expected in values
    assert "Following" in values
    assert "Demain" not in values
    assert "Tomorrow" not in values


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_hourly_plot_and_apparent_temperature_render_nulls_without_inventing_zero(config, theme):
    config = replace(config, display=DisplayConfig(theme=theme), locale="fr")
    now, state = data(config)
    state.providers["weather"] = ProviderState(
        data={
            "temperature": 7,
            "apparent_temperature": 4,
            "code": 2,
            "days": {},
            "hourly": [
                {"time": "2026-12-22T18:00:00+01:00", "probability": 65, "precipitation": 0.8},
                {"time": "2026-12-22T19:00:00+01:00", "probability": None, "precipitation": None},
            ],
        },
        updated=now,
    )
    with patch("kitchendash.render.text") as draw_text:
        Renderer(config).render(now, state.snapshot())
    values = [call.args[2] for call in draw_text.call_args_list]
    assert "Ressenti 4°" in values
    assert "65%" in values
    assert "0,8" in values
    assert values.count("--") == 2
    assert "0,0" not in values
    assert "18h" in values


@pytest.mark.parametrize("light", [False, True])
def test_temperature_palette_interpolates_and_clamps(light):
    cold = temperature_color(-10, light)
    hot = temperature_color(40, light)
    assert cold[2] > cold[0]
    assert hot[0] > hot[2]
    assert temperature_color(-100, light) == cold
    assert temperature_color(100, light) == hot
    assert temperature_color(0, light) != cold
    assert temperature_color(0, light) != hot


def test_calendar_worker_uses_configured_interval_independently_of_screen_refresh(config):
    config = replace(
        config,
        polling=Polling(calendar_seconds=137),
        outlook=Outlook(client_id="11111111-1111-1111-1111-111111111111"),
    )
    stop = Mock()
    stop.is_set.return_value = True
    with (
        patch("kitchendash.app.Event", return_value=stop),
        patch("kitchendash.app.signal.signal"),
        patch("kitchendash.app.Graph"),
        patch("kitchendash.app.Thread") as thread,
    ):
        _run(config, output_only=True)
    intervals = {call.kwargs["args"][0]: call.kwargs["args"][2] for call in thread.call_args_list}
    assert intervals["calendar"] == 137
    assert intervals["weather"] == 1800
    assert config.display.refresh_seconds == 60


def test_config_change_is_detected_without_waiting_for_display_refresh(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("display: {refresh_seconds: 3600}\nstorage: {state_dir: state}\n")
    config = load_config(path)
    edit = threading.Timer(
        0.5,
        path.write_text,
        ("display: {refresh_seconds: 60}\nstorage: {state_dir: state}\n",),
    )
    edit.start()
    started = time.monotonic()
    with (
        patch("kitchendash.app.CONFIG_CHECK_SECONDS", 0.2),
        patch("kitchendash.app.signal.signal"),
        patch("kitchendash.app.Thread", return_value=Mock(is_alive=Mock(return_value=False))),
        patch("kitchendash.app.Renderer"),
        patch("kitchendash.app.atomic_write"),
    ):
        assert _run(config, output_only=True) is True
    assert time.monotonic() - started < 5


def test_stop_request_during_reload_is_not_forgotten(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("display: {refresh_seconds: 3600}\nstorage: {state_dir: state}\n")
    config = load_config(path)

    def edit_then_stop():
        path.write_text("display: {refresh_seconds: 60}\nstorage: {state_dir: state}\n")
        app.terminated.set()

    threading.Timer(0.3, edit_then_stop).start()
    try:
        with (
            patch("kitchendash.app.CONFIG_CHECK_SECONDS", 0.2),
            patch("kitchendash.app.signal.signal"),
            patch("kitchendash.app.Thread", return_value=Mock(is_alive=Mock(return_value=False))),
            patch("kitchendash.app.Renderer"),
            patch("kitchendash.app.atomic_write"),
        ):
            assert _run(config, output_only=True) is False
            assert _run(config, output_only=True) is False
    finally:
        app.terminated.clear()


@pytest.mark.parametrize("sunrise", ["2026-12-22T08:12:00+01:00", "2026-12-22T08:12"])
def test_weather_detail_formats_solar_clock_time_not_timezone_suffix(config, sunrise):
    now, state = data(config)
    state.providers["weather"] = ProviderState(
        data={
            "temperature": 7,
            "code": 2,
            "days": {
                now.date().isoformat(): {"min": 4, "max": 9, "sunrise": sunrise, "sunset": None}
            },
        },
        updated=now,
    )
    with patch("kitchendash.render.text") as draw_text:
        Renderer(config).render(now, state.snapshot(), page="weather_detail")
    values = [call.args[2] for call in draw_text.call_args_list]
    assert "08:12" in values
    assert "--:--" in values
    assert "01:00" not in values


def test_minute_refresh_and_configured_interval():
    assert next_refresh(119.8, 60) == 120
    assert next_refresh(120, 60) == 180
    assert next_refresh(121, 30) == 150


def test_night_brightness_wraps_midnight(config):
    assert brightness_at(config, datetime(2026, 12, 22, 22, 0)) == 25
    assert brightness_at(config, datetime(2026, 12, 23, 6, 59)) == 25
    assert brightness_at(config, datetime(2026, 12, 23, 7, 0)) == 80


def radiation(config, values):
    first = datetime(2026, 12, 22, 12, 0, tzinfo=config.timezone).timestamp()
    return {
        "radiation": [
            {
                "time": datetime.fromtimestamp(first + i * 900, config.timezone).isoformat(),
                "ghi": value,
            }
            for i, value in enumerate(values)
        ]
    }


def test_adaptive_brightness_follows_daylight_between_floor_and_maximum(config):
    config = replace(config, display=DisplayConfig(adaptive_brightness=True, min_brightness=45))
    at = datetime(2026, 12, 22, 12, 0, tzinfo=config.timezone)
    assert brightness_at(config, at, radiation(config, [0, 0])) == 45
    assert brightness_at(config, at, radiation(config, [800, 900])) == 80
    # 12:00 lies halfway between interval centres 11:52:30 (100) and 12:07:30 (200): 150 W/m².
    assert brightness_at(config, at, radiation(config, [100, 200])) == 75
    assert brightness_at(config, at, radiation(config, [20, 20])) == 60


def test_adaptive_brightness_keeps_quiet_hours_and_falls_back_without_data(config):
    adaptive = replace(config, display=DisplayConfig(adaptive_brightness=True))
    noon = datetime(2026, 12, 22, 12, 0, tzinfo=config.timezone)
    night = datetime(2026, 12, 22, 23, 0, tzinfo=config.timezone)
    bright = radiation(config, [800] * 96)
    assert brightness_at(adaptive, night, bright) == 25
    assert brightness_at(config, noon, radiation(config, [0, 0])) == 80
    assert brightness_at(adaptive, noon, None) == 80
    assert brightness_at(adaptive, noon, {"days": {}}) == 80
    # A forecast that does not cover now, or has a gap, is not extrapolated.
    later = datetime(2026, 12, 22, 18, 0, tzinfo=config.timezone)
    assert brightness_at(adaptive, later, radiation(config, [0, 0])) == 80
    gap = radiation(config, [0, 0, 0, 0])
    del gap["radiation"][1:3]
    assert brightness_at(adaptive, noon.replace(minute=20), gap) == 80


def test_usb_failure_reinitializes_before_next_frame(config):
    device = Mock()
    device.DisplayPILImage.side_effect = [OSError("unplugged"), None]
    with patch("kitchendash.display.BoundedRevC", return_value=device) as driver:
        display = Display(config)
        with pytest.raises(OSError):
            display.show(Mock(), 80)
        assert display.device is None
        display.show(Mock(), 80)
    assert driver.call_count == 2
    assert device.SetOrientation.call_count == 2
    assert device.SetBrightness.call_count == 2


@pytest.mark.parametrize("reverse", [False, True])
def test_upside_down_config_selects_correct_usb_orientation(config, reverse):
    config = replace(config, display=DisplayConfig(reverse=reverse))
    device = Mock()
    image = Image.new("RGB", (800, 480))
    with patch("kitchendash.display.BoundedRevC", return_value=device):
        display = Display(config)
        display.show(image, 80)
    expected = Orientation.REVERSE_LANDSCAPE if reverse else Orientation.LANDSCAPE
    device.SetOrientation.assert_called_once_with(expected)
    device.DisplayPILImage.assert_called_once_with(image)


def test_rev_c_reversed_payload_is_exactly_180_degree_rotation():
    from library.lcd.lcd_comm_rev_c import SubRevision

    device = object.__new__(BoundedRevC)
    device.lcd_serial = None
    device.sub_revision = SubRevision.REV_5INCH
    image = Image.new("RGB", (800, 480), "black")
    image.putpixel((0, 0), (255, 0, 0))
    image.putpixel((799, 479), (0, 0, 255))
    device.orientation = Orientation.LANDSCAPE
    expected = device._generate_full_image(image.transpose(Image.Transpose.ROTATE_180))
    normal = device._generate_full_image(image)
    device.orientation = Orientation.REVERSE_LANDSCAPE
    assert device._generate_full_image(image) == expected
    assert expected != normal


def test_display_sends_only_changed_region(config):
    device = Mock()
    first = Image.new("RGB", (800, 480), "white")
    tick = first.copy()
    tick.paste("black", (402, 75, 505, 214))
    page = Image.new("RGB", (800, 480), "black")
    clock = [0.0]
    with (
        patch("kitchendash.display.BoundedRevC", return_value=device),
        patch("kitchendash.display.time.monotonic", lambda: clock[0]),
    ):
        display = Display(config)
        display.show(first, 80)
        device.DisplayPILImage.assert_called_once_with(first)
        display.show(first.copy(), 80)
        assert device.DisplayPILImage.call_count == 1
        display.show(tick, 80)
        crop, x, y = device.DisplayPILImage.call_args.args
        assert (x, y, crop.size) == (402, 75, (103, 139))
        display.show(page, 80)
        device.DisplayPILImage.assert_called_with(page)
        clock[0] = display_module.FULL_FRAME_SECONDS
        display.show(first, 80)
        device.DisplayPILImage.assert_called_with(first)
    assert device.DisplayPILImage.call_count == 4


def test_display_forces_full_frame_even_when_pixels_are_unchanged(config):
    device = Mock()
    image = Image.new("RGB", (800, 480), "white")
    with patch("kitchendash.display.BoundedRevC", return_value=device):
        display = Display(config)
        display.show(image, 80)
        display.show(image.copy(), 80, force_full=True)
    assert device.DisplayPILImage.call_count == 2
    device.DisplayPILImage.assert_called_with(image)


def _panel(device, previous, image, x=0, y=0):
    """Decode the rev C byte stream into a row-major 800x480 panel framebuffer."""

    def unchunk(data):
        return b"".join(data[i : i + 249] for i in range(0, len(data), 250))

    if previous is None:
        data = unchunk(device._generate_full_image(image))
        return bytearray(b"".join(data[i : i + 3] for i in range(0, len(data), 4)))
    raw, _ = device._generate_update_image(image, x, y, 0)
    raw = bytes(raw[:-2])
    raw = unchunk(raw) if len(raw) > 250 else raw
    size = 4 if device.rom_version > 88 else 3
    while raw:
        address = int.from_bytes(raw[:3], "big")
        width = int.from_bytes(raw[3:5], "big")
        line, raw = raw[5 : 5 + width * size], raw[5 + width * size :]
        pixels = b"".join(line[i : i + 3] for i in range(0, len(line), size))
        previous[address * 3 : (address + width) * 3] = pixels
    return previous


@pytest.mark.parametrize("orientation", [Orientation.LANDSCAPE, Orientation.REVERSE_LANDSCAPE])
@pytest.mark.parametrize("rom", [87, 89])
def test_rev_c_partial_update_matches_full_frame(orientation, rom):
    from library.lcd.lcd_comm_rev_c import SubRevision

    device = BoundedRevC.__new__(BoundedRevC)
    device.lcd_serial = None
    device.display_width, device.display_height = 480, 800
    device.sub_revision = SubRevision.REV_5INCH
    device.rom_version = rom
    device.orientation = orientation
    old = Image.effect_noise((800, 480), 64).convert("RGB")
    new = old.copy()
    new.paste(Image.effect_noise((103, 139), 90).convert("RGB"), (402, 75))
    box = ImageChops.difference(old, new).getbbox()
    panel = _panel(device, _panel(device, None, old), new.crop(box), box[0], box[1])
    assert panel == _panel(device, None, new)
    assert panel != _panel(device, None, old)


@pytest.mark.parametrize("page", ["family", "weather_detail", "photos"])
def test_pages_render_without_network_or_auth(config, page):
    now, state = data(config)
    image = Renderer(config).render(now, state.snapshot(), page=page)
    assert image.size == (800, 480)
    assert image.mode == "RGB"


@pytest.mark.parametrize("interval", [30, 60])
def test_service_sleeps_until_configured_refresh_instead_of_polling(config, interval):
    config = replace(config, display=DisplayConfig(refresh_seconds=interval))
    clock = [datetime(2026, 12, 22, 12, 0, tzinfo=config.timezone).timestamp()]

    class ClockDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(clock[0], tz)

    from threading import Event

    stop = Event()
    state = State()
    delays = []

    def wait(seconds):
        delays.append(seconds)
        clock[0] += seconds
        if len(delays) == 2:
            stop.set()

    state.changed = Mock()
    state.changed.wait.side_effect = wait
    with (
        patch("kitchendash.app.Event", return_value=stop),
        patch("kitchendash.app.State", return_value=state),
        patch("kitchendash.app.datetime", ClockDateTime),
        patch("kitchendash.app.time.time", side_effect=lambda: clock[0]),
        patch("kitchendash.app.time.monotonic", side_effect=lambda: clock[0]),
        patch("kitchendash.app.signal.signal"),
        patch("kitchendash.app.Thread"),
        patch("kitchendash.app.atomic_write"),
        patch("kitchendash.app.Renderer") as renderer,
        patch("kitchendash.app.Display") as display,
    ):
        display.return_value.keepalive_in.return_value = None
        _run(config)
    assert delays == [interval, interval]
    assert renderer.return_value.render.call_count == 2
    assert display.return_value.show.call_count == 2
    assert [call.kwargs["force_full"] for call in display.return_value.show.call_args_list] == [
        True,
        interval == 60,
    ]


def test_clock_refreshes_each_minute_even_with_longer_display_interval(config):
    config = replace(config, display=DisplayConfig(refresh_seconds=3600))
    clock = [datetime(2026, 12, 22, 12, 0, 10, tzinfo=config.timezone).timestamp()]

    class ClockDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(clock[0], tz)

    stop = threading.Event()
    state = State()
    waits = []

    def wait(seconds):
        waits.append(seconds)
        clock[0] += seconds
        if len(waits) == 3:
            stop.set()

    state.changed = Mock()
    state.changed.wait.side_effect = wait
    with (
        patch("kitchendash.app.Event", return_value=stop),
        patch("kitchendash.app.State", return_value=state),
        patch("kitchendash.app.datetime", ClockDateTime),
        patch("kitchendash.app.time.time", side_effect=lambda: clock[0]),
        patch("kitchendash.app.time.monotonic", side_effect=lambda: clock[0]),
        patch("kitchendash.app.signal.signal"),
        patch("kitchendash.app.Thread") as thread,
        patch("kitchendash.app.atomic_write"),
        patch("kitchendash.app.Renderer") as renderer,
        patch("kitchendash.app.Display") as display,
    ):
        display.return_value.keepalive_in.return_value = None
        _run(config)
    rendered = [
        call.args[0].strftime("%H:%M") for call in renderer.return_value.render.call_args_list
    ]
    assert rendered == ["12:00", "12:01", "12:02"]
    assert waits == [50, 60, 60]
    assert all(call.kwargs["force_full"] for call in display.return_value.show.call_args_list)
    assert [call.kwargs["args"][2] for call in thread.call_args_list] == [1800]


def test_service_redraws_immediately_after_clock_moves_backward(config):
    clock = [datetime(2026, 12, 23, 9, 46, 10, tzinfo=config.timezone).timestamp()]

    class ClockDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(clock[0], tz)

    stop = threading.Event()
    state = State()
    waits = []

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 1:
            clock[0] -= 180
        else:
            stop.set()

    state.changed = Mock()
    state.changed.wait.side_effect = wait
    with (
        patch("kitchendash.app.Event", return_value=stop),
        patch("kitchendash.app.State", return_value=state),
        patch("kitchendash.app.datetime", ClockDateTime),
        patch("kitchendash.app.time.time", side_effect=lambda: clock[0]),
        patch("kitchendash.app.time.monotonic", return_value=100),
        patch("kitchendash.app.signal.signal"),
        patch("kitchendash.app.Thread"),
        patch("kitchendash.app.atomic_write"),
        patch("kitchendash.app.Renderer") as renderer,
        patch("kitchendash.app.Display") as display,
    ):
        display.return_value.keepalive_in.return_value = None
        _run(config)
    rendered = [
        call.args[0].strftime("%H:%M") for call in renderer.return_value.render.call_args_list
    ]
    assert rendered == ["09:46", "09:43"]
    assert waits == [50, 50]
    assert display.return_value.show.call_count == 2


def test_service_keeps_idle_screen_alive_and_reconnects_on_failure(config):
    clock = [datetime(2026, 12, 22, 12, 0, 1, tzinfo=config.timezone).timestamp()]

    class ClockDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(clock[0], tz)

    stop = threading.Event()
    state = State()
    delays = []

    def wait(seconds):
        delays.append(seconds)
        clock[0] += seconds
        if len(delays) == 4:
            stop.set()

    state.changed = Mock()
    state.changed.wait.side_effect = wait
    with (
        patch("kitchendash.app.Event", return_value=stop),
        patch("kitchendash.app.State", return_value=state),
        patch("kitchendash.app.datetime", ClockDateTime),
        patch("kitchendash.app.time.time", side_effect=lambda: clock[0]),
        patch("kitchendash.app.time.monotonic", side_effect=lambda: clock[0]),
        patch("kitchendash.app.signal.signal"),
        patch("kitchendash.app.Thread"),
        patch("kitchendash.app.atomic_write"),
        patch("kitchendash.app.Renderer") as renderer,
        patch("kitchendash.app.Display") as display,
    ):
        screen = display.return_value
        screen.keepalive_in.return_value = 4.0
        screen.keepalive.side_effect = [None, OSError("reset"), None, None]
        _run(config)
    # Keepalive wake-ups neither redraw nor resend; a failed keepalive reconnects at once.
    assert delays == [4.0, 0.1, 4.0, 4.0]
    assert renderer.return_value.render.call_count == 1
    assert screen.show.call_count == 2
    assert screen.keepalive.call_count == 4


def test_display_keepalive_only_after_silence(config):
    from library.lcd.lcd_comm_rev_c import Command

    device = Mock()
    clock = [100.0]
    with (
        patch("kitchendash.display.BoundedRevC", return_value=device),
        patch("kitchendash.display.time.monotonic", lambda: clock[0]),
    ):
        display = Display(config)
        assert display.keepalive_in() is None
        display.show(Image.new("RGB", (800, 480)), 80)
        clock[0] += display_module.KEEPALIVE_SECONDS - 1
        display.keepalive()
        device._send_command.assert_not_called()
        assert display.keepalive_in() == 1
        clock[0] += 1
        display.keepalive()
        device._send_command.assert_called_once_with(Command.QUERY_STATUS, readsize=1024)
        device._send_command.side_effect = OSError("reset")
        clock[0] += display_module.KEEPALIVE_SECONDS
        with pytest.raises(OSError):
            display.keepalive()
    assert display.device is None and display.shown is None
