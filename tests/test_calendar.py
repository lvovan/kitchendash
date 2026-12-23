from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

import pytest

from kitchendash.graph import calendar_window, fetch_calendar, graph_datetime, upcoming_events

TZ = ZoneInfo("Europe/Paris")


def event(title, start, end, all_day=False):
    return {"title": title, "start": start, "end": end, "all_day": all_day}


def test_window_uses_local_midnights_across_dst():
    start, end = calendar_window(datetime(2026, 3, 28, 17, tzinfo=TZ))
    assert start.isoformat() == "2026-03-27T23:00:00+00:00"
    assert end.isoformat() == "2026-03-31T22:00:00+00:00"
    assert (end - start).total_seconds() == 95 * 3600


def test_calendar_fetch_includes_j_plus_three_in_one_request(config):
    now = datetime(2026, 12, 22, 17, 19, tzinfo=config.timezone)
    graph = Mock()
    graph.items.return_value = []
    with patch("kitchendash.graph.datetime", wraps=datetime) as clock:
        clock.now.return_value = now
        assert fetch_calendar(config, graph) == {"events": []}
    graph.items.assert_called_once()
    params = graph.items.call_args.kwargs["params"]
    assert params["startDateTime"] == "2026-12-21T23:00:00+00:00"
    assert params["endDateTime"] == "2026-12-25T23:00:00+00:00"


def test_filter_sort_three_events_and_local_day():
    now = datetime(2026, 12, 22, 17, 19, tzinfo=TZ)
    events = [
        event("Later", "2026-12-24T08:00:00+01:00", "2026-12-24T09:00:00+01:00"),
        event("Ended", "2026-12-22T10:00:00+01:00", "2026-12-22T17:19:00+01:00"),
        event("Dinner", "2026-12-22T18:30:00+01:00", "2026-12-22T19:30:00+01:00"),
        event("Piano", "2026-12-23T18:00:00+01:00", "2026-12-23T19:00:00+01:00"),
        event("Holiday", "2026-12-22T00:00:00+01:00", "2026-12-23T00:00:00+01:00", True),
        event("School", "2026-12-23T07:00:00Z", "2026-12-23T08:00:00Z"),
    ]
    result = upcoming_events({"events": events}, now)
    assert [e["title"] for e in result] == ["Holiday", "Dinner", "School"]
    assert [e["today"] for e in result] == [True, True, False]
    assert result[2]["local_start"].hour == 8


def test_graph_fractional_seconds_are_utc():
    parsed = graph_datetime({"dateTime": "2026-12-23T07:00:00.0000000", "timeZone": "UTC"})
    assert parsed.astimezone(TZ).hour == 8


@pytest.mark.parametrize("zone", ["America/New_York", "Europe/Paris", "Asia/Tokyo"])
def test_all_day_events_keep_their_calendar_date_in_every_timezone(config, zone):
    config = replace(config, location=replace(config.location, timezone=zone))
    graph = Mock()
    graph.items.return_value = [
        {
            "subject": "Christmas Eve",
            "isAllDay": True,
            "start": {"dateTime": "2026-12-24T00:00:00.0000000", "timeZone": "UTC"},
            "end": {"dateTime": "2026-12-25T00:00:00.0000000", "timeZone": "UTC"},
        }
    ]
    data = fetch_calendar(config, graph)
    tz = ZoneInfo(zone)
    assert upcoming_events(data, datetime(2026, 12, 23, 20, tzinfo=tz))[0]["today"] is False
    assert upcoming_events(data, datetime(2026, 12, 24, 23, 59, tzinfo=tz))[0]["today"] is True
    assert upcoming_events(data, datetime(2026, 12, 25, 0, 30, tzinfo=tz)) == []


def test_local_midnight_reclassifies_tomorrow_as_today():
    data = {
        "events": [
            event(
                "Breakfast",
                "2026-12-23T08:00:00+01:00",
                "2026-12-23T09:00:00+01:00",
            )
        ]
    }
    assert not upcoming_events(data, datetime(2026, 12, 22, 23, 59, tzinfo=TZ))[0]["today"]
    assert upcoming_events(data, datetime(2026, 12, 23, 0, 0, tzinfo=TZ))[0]["today"]


def test_agenda_fills_spare_slots_with_most_recent_completed_today():
    now = datetime(2026, 12, 22, 17, 19, tzinfo=TZ)
    events = [
        event("Yesterday", "2026-12-21T20:00:00+01:00", "2026-12-22T00:00:00+01:00"),
        event("Morning", "2026-12-22T09:00:00+01:00", "2026-12-22T10:00:00+01:00"),
        event("Afternoon", "2026-12-22T15:00:00+01:00", "2026-12-22T16:00:00+01:00"),
        event("Dinner", "2026-12-22T18:30:00+01:00", "2026-12-22T19:15:00+01:00"),
        event("School", "2026-12-23T08:00:00+01:00", "2026-12-23T08:30:00+01:00"),
    ]
    selected = upcoming_events({"events": events}, now, include_past=True)
    assert [e["title"] for e in selected] == ["Afternoon", "Dinner", "School"]
    assert [e["past"] for e in selected] == [True, False, False]
    assert [e["next"] for e in selected] == [False, True, False]
    assert selected[1]["local_end"].strftime("%H:%M") == "19:15"
    later = upcoming_events({"events": events[:3]}, now, include_past=True)
    assert [e["title"] for e in later] == ["Morning", "Afternoon"]
    assert not any(e["next"] for e in later)


def test_ongoing_timed_event_is_highlighted_not_all_day_and_past_never_displaces_future():
    now = datetime(2026, 12, 22, 17, 19, tzinfo=TZ)
    events = [
        event("Holiday", "2026-12-22T00:00:00+01:00", "2026-12-23T00:00:00+01:00", True),
        event("Ended", "2026-12-22T10:00:00+01:00", "2026-12-22T17:19:00+01:00"),
        event("Ongoing", "2026-12-22T17:00:00+01:00", "2026-12-22T18:00:00+01:00"),
        event("Dinner", "2026-12-22T18:30:00+01:00", "2026-12-22T19:15:00+01:00"),
    ]
    selected = upcoming_events({"events": events}, now, include_past=True)
    assert [e["title"] for e in selected] == ["Holiday", "Ongoing", "Dinner"]
    assert [e["next"] for e in selected] == [False, True, False]
    assert selected[1]["ongoing"]


def test_repeated_autumn_hour_is_not_mistaken_for_a_completed_appointment():
    now = datetime(2026, 10, 25, 2, 50, tzinfo=TZ, fold=0)
    events = [event("Second 02:00", "2026-10-25T02:00:00+01:00", "2026-10-25T02:30:00+01:00")]
    selected = upcoming_events({"events": events}, now, include_past=True)
    assert not selected[0]["past"]
    assert not selected[0]["ongoing"]
    assert selected[0]["next"]


def sample_event(title, day, hour):
    return event(
        title, f"2026-12-{day}T{hour:02d}:00:00+01:00", f"2026-12-{day}T{hour + 1:02d}:00:00+01:00"
    )


@pytest.mark.parametrize("count", [3, 4, 6])
def test_three_or_more_near_events_exclude_past_and_signal_only_hidden_near_events(count):
    now = datetime(2026, 12, 22, 17, 19, tzinfo=TZ)
    events = [sample_event("Past", 22, 15), sample_event("Outside", 24, 10)]
    events += [sample_event(f"Next {i}", 23, 8 + i) for i in range(count)]
    selected = upcoming_events({"events": list(reversed(events))}, now, include_past=True)
    assert [e["title"] for e in selected] == ["Next 0", "Next 1", "Next 2"]
    assert [e["more_after"] for e in selected] == [False, False, count > 3]
    assert not any(e["past"] for e in selected)


@pytest.mark.parametrize("with_past", [True, False])
def test_two_near_events_do_not_extend_the_window_and_include_at_most_last_past(with_past):
    now = datetime(2026, 12, 22, 17, 19, tzinfo=TZ)
    events = [
        sample_event("First", 22, 18),
        sample_event("Second", 23, 8),
        sample_event("Later", 24, 8),
    ]
    if with_past:
        events += [sample_event("Old past", 22, 10), sample_event("Last past", 22, 15)]
    selected = upcoming_events({"events": events}, now, include_past=True)
    expected = (["Last past"] if with_past else []) + ["First", "Second"]
    assert [e["title"] for e in selected] == expected
    assert not any(e["more_after"] for e in selected)


@pytest.mark.parametrize("later_day", [24, 25, 26, None])
@pytest.mark.parametrize("with_past", [True, False])
def test_one_near_event_extends_only_for_one_following_event_through_j_plus_three(
    later_day, with_past
):
    now = datetime(2026, 12, 22, 17, 19, tzinfo=TZ)
    events = [sample_event("Next", 23, 8)]
    if with_past:
        events += [sample_event("Old past", 22, 10), sample_event("Last past", 22, 15)]
    if later_day:
        events += [sample_event("Following", later_day, 8), sample_event("Another", later_day, 10)]
    selected = upcoming_events({"events": list(reversed(events))}, now, include_past=True)
    expected = (["Last past"] if with_past else []) + ["Next"]
    if later_day and later_day <= 25:
        expected += ["Following"]
    assert [e["title"] for e in selected] == expected
    assert sum(e["next"] for e in selected) == 1
    assert not any(e["more_after"] for e in selected)


def test_midnight_recomputes_today_tomorrow_count_instead_of_reusing_previous_selection():
    data = {
        "events": [
            sample_event("First", 23, 8),
            sample_event("Second", 24, 8),
            sample_event("Third", 24, 9),
        ]
    }
    before = upcoming_events(data, datetime(2026, 12, 22, 23, 59, tzinfo=TZ), include_past=True)
    after = upcoming_events(data, datetime(2026, 12, 23, 0, 0, tzinfo=TZ), include_past=True)
    assert [e["title"] for e in before] == ["First", "Second"]
    assert [e["title"] for e in after] == ["First", "Second", "Third"]
