"""Telegram alerts: selection (switches, quiet hours, dedupe, rate limit, age), formatting and sending.

Nothing here touches the network: sending goes through a fake session. Tokens and chat ids are obviously fake.
Number and date formatting has its own tests in test_fmt.py.
"""
from __future__ import annotations

import copy
import functools
import inspect
import json
import logging
import re
from datetime import datetime, timedelta, timezone, tzinfo
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import pytest
import requests

from trader import config, notify
from trader.notify import Telegram, format_daily_summary, format_event
from trader.notify import select_alerts as real_select_alerts

# Most tests pin one rule at a time with events stamped at fixed times while `now` moves around, so they run with both
# age limits off. The age-limit tests and the end-to-end flow call `real_select_alerts`, with its real defaults.
select_alerts = functools.partial(real_select_alerts, max_age_min=None, max_age_urgent_min=None)

UTC = timezone.utc
BUCHAREST = ZoneInfo("Europe/Bucharest")
TOKEN = "123456:FAKE-token_for-tests"                   # real ones have hyphens and underscores in the tail, too
CHAT = "424242"
BASE = "https://trader-test.pages.dev"
ALL_TYPES = ["entry", "stop", "target", "move", "news", "event", "trend"]
NOON = datetime(2026, 12, 8, 10, 0, tzinfo=UTC)          # 12:00 in Bucharest (winter time, UTC+2)


# ------------------------------------------------------------------------------------------ helpers

def at_local(hour: int, minute: int = 0, day: tuple[int, int, int] = (2026, 12, 8)) -> datetime:
    """The UTC instant at which a Bucharest wall clock shows hour:minute on `day`."""
    return datetime(*day, hour, minute, tzinfo=BUCHAREST).astimezone(UTC)


def prefs(**over) -> dict:
    p = {"telegram": True, "quiet_from": "00:00", "quiet_to": "07:00", "types": list(ALL_TYPES)}
    p.update(over)
    return p


def ev(eid: str = "NVDA:entry:2026-12-08", etype: str | None = "entry", severity: str = "important", **over) -> dict:
    e = {"id": eid, "t": "2026-12-08T09:50:00Z", "symbol": "NVDA", "name": "Nvidia", "type": etype,
         "severity": severity, "title_ro": "NVDA a atins prețul de intrare (138,40)",
         "text_ro": "Conform planului, poți cumpăra acum. Stop 129,90, țintă 156,80.",
         "short_term": False, "link": "#/i/NVDA"}
    e.update(over)
    return e


def batch(n: int) -> list[dict]:
    """n distinct important events, the first one the oldest."""
    return [ev(f"E{i}:entry:d", t=f"2026-12-08T09:{i:02d}:00Z") for i in range(n)]


def entries(n: int, minutes_ago: float, prefix: str = "old", now: datetime = NOON) -> list[str]:
    """n sent-log entries ('id|iso') stamped `minutes_ago` before `now`."""
    stamp = (now - timedelta(minutes=minutes_ago)).isoformat()
    return [f"{prefix}{i}:entry:d|{stamp}" for i in range(n)]


class _Checker(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[str] = []
        self.tags: set[str] = set()
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.tags.add(tag)
        self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack and self.stack.pop() == tag, f"unbalanced </{tag}>"

    def handle_data(self, data):
        self.text.append(data)


def plain_text(msg: str) -> str:
    """Assert `msg` is well-formed Telegram HTML (only <b> and <a href>, balanced, everything else escaped) and
    return the text a reader would see."""
    p = _Checker()
    p.feed(msg)
    p.close()
    assert not p.stack, f"unclosed tags: {p.stack}"
    assert p.tags <= {"b", "a"}, f"unsupported tags: {p.tags}"
    bare = re.sub(r'</?(?:b|a)(?: href="[^"]*")?>', "", msg)
    assert "<" not in bare and ">" not in bare, "unescaped angle bracket"
    assert not re.search(r"&(?!(?:amp|lt|gt|quot);)", msg), "unescaped ampersand"
    return "".join(p.text)


class FakeResponse:
    def __init__(self, status_code: int = 200, body=None, text: str = ""):
        self.status_code, self._body, self.text = status_code, body, text

    def json(self):
        if self._body is None:
            raise ValueError("response is not JSON")
        return self._body


class FakeSession:
    """Stands in for requests.Session: records the call, then returns a canned response or raises."""

    def __init__(self, response: FakeResponse | None = None, exc: Exception | None = None):
        self.response = response or FakeResponse(200, {"ok": True, "result": {}})
        self.exc = exc
        self.calls: list[dict] = []

    def post(self, url, *, json, timeout):
        self.calls.append({"url": url, "json": json, "timeout": timeout})
        if self.exc is not None:
            raise self.exc
        return self.response


# ------------------------------------------------------------------------------------------ select_alerts: filters

def test_master_switch_off_sends_nothing():
    assert select_alerts([ev()], prefs(telegram=False), [], NOON) == []
    # not even a held stop in the middle of the night
    assert select_alerts([ev("u", "stop", "urgent", held=True)], prefs(telegram=False), [], at_local(3)) == []


def test_missing_prefs_mean_defaults_on():
    # an owner who never saved settings still gets alerts, and the default quiet hours still apply
    assert select_alerts([ev()], {}, [], NOON) == [ev()]
    assert select_alerts([ev()], None, [], NOON) == [ev()]
    assert select_alerts([ev()], {}, [], at_local(3)) == []


def test_only_important_and_urgent_events_pass():
    events = [ev("a", severity="info"), ev("b", severity="important"), ev("c", severity="urgent"),
              ev("d", severity="loud"), ev("e", severity=None)]
    assert {e["id"] for e in select_alerts(events, prefs(), [], NOON)} == {"b", "c"}


GROUPS = [("entry", "entry"), ("stop", "stop"), ("target", "target"), ("news", "news"),
          ("trend", "trend"), ("orb", "trend"), ("vwap", "trend"),
          ("move", "move"), ("volume", "move"), ("mood", "move"),
          ("event_soon", "event"), ("event_reaction", "event"), ("prov", "stop")]


@pytest.mark.parametrize("etype,group", GROUPS)
def test_event_types_follow_the_owners_switches(etype, group):
    e = ev(f"X:{etype}:d", etype)
    assert select_alerts([e], prefs(types=[group]), [], NOON) == [e]
    assert select_alerts([e], prefs(types=[g for g in ALL_TYPES if g != group]), [], NOON) == []


def test_group_table_covers_every_radar_event_type():
    assert dict(GROUPS) == notify.PREF_GROUP
    assert set(notify.PREF_GROUP.values()) == set(notify.ALERT_TYPES) == set(ALL_TYPES)


def test_prefs_list_groups_not_raw_event_types():
    # an opening-range breakout is switched by "trend"; a raw "orb" entry in the list means nothing
    assert select_alerts([ev("X:orb:d", "orb")], prefs(types=["orb"]), [], NOON) == []


def test_unknown_event_type_is_never_sent():
    assert select_alerts([ev("X:foo:d", "foo"), ev("X:none:d", None)], prefs(), [], NOON) == []


def test_empty_type_list_silences_everything():
    assert select_alerts([ev(), ev("u", "stop", "urgent", held=True)], prefs(types=[]), [], NOON) == []


def test_missing_type_list_means_all_types():
    p = prefs()
    del p["types"]
    assert len(select_alerts([ev("a", "entry"), ev("b", "news"), ev("c", "event_soon")], p, [], NOON)) == 3


def test_missing_inputs_are_tolerated():
    assert select_alerts(None, prefs(), [], NOON) == []
    assert select_alerts([], prefs(), [], NOON) == []
    assert select_alerts([ev()], prefs(), None, NOON) == [ev()]
    assert select_alerts([None, "junk", 5, ev()], prefs(), [], NOON) == [ev()]       # not dicts: ignored, no crash


@pytest.mark.parametrize("bad", [["x"], {"a": 1}, 5, 1.5, None, True, ("a", "b"), b"entry", {1, 2}])
@pytest.mark.parametrize("field", ["id", "type", "severity"])
def test_an_event_with_an_unusable_field_is_skipped_not_raised(field, bad):
    good = ev("good:entry:d")
    broken = ev("broken:entry:d")
    broken[field] = bad
    assert select_alerts([broken, good], prefs(), [], NOON) == [good]
    assert real_select_alerts([good, broken], prefs(), [], NOON) == [good]
    assert real_select_alerts([broken], prefs(), [], at_local(3)) == []


def test_an_unusable_held_or_time_field_does_not_raise_either():
    for bad in (["x"], {"a": 1}, object(), float("nan")):
        assert real_select_alerts([ev(t=bad)], prefs(), [], NOON) == []                 # no readable time: dropped
        assert real_select_alerts([ev(t=bad)], prefs(), [], NOON, max_age_min=None) != []
        e = live_stop(held=bad)
        assert real_select_alerts([e], prefs(), [], at_local(3, 15)) == [e]             # not an explicit False: held


def test_a_nested_or_odd_types_list_does_not_raise():
    e = ev()
    assert select_alerts([e], prefs(types=[["entry"], "entry"]), [], NOON) == [e]      # the nested list is ignored
    assert select_alerts([e], prefs(types=[["entry"]]), [], NOON) == []
    assert select_alerts([e], prefs(types=[{"a": 1}, None, 5, ("entry",)]), [], NOON) == []
    news = ev("N:news:d", "news")                                  # told apart from the entry by the switches alone
    for types in (("entry",), {"entry"}, frozenset({"entry"}), ["entry", ["nested"], 5, None]):
        assert select_alerts([e, news], prefs(types=types), [], NOON) == [e], types       # a tuple or set is as good as a list
    for types in ("entry", {"entry": True}, None, 7):
        assert select_alerts([e, news], prefs(types=types), [], NOON) == [e, news], types   # not a list: the default, all types


@pytest.mark.parametrize("junk", ["junk prefs", ["junk"], 5, True, ("a",)])
def test_prefs_that_are_not_a_dict_mean_the_defaults(junk):
    assert select_alerts([ev()], junk, [], NOON) == [ev()]
    assert select_alerts([ev()], junk, [], at_local(3)) == []                          # the default quiet hours


def test_events_without_an_id_are_skipped():
    # they could never be deduplicated, so they would be re-sent every 15 minutes
    assert select_alerts([ev(""), ev(None), {"type": "entry", "severity": "urgent"}], prefs(), [], NOON) == []


# ------------------------------------------------------------------------------------------ select_alerts: quiet hours

@pytest.mark.parametrize("h,m,quiet", [(0, 0, True), (3, 0, True), (6, 59, True), (7, 0, False),
                                       (12, 0, False), (23, 59, False)])
def test_default_quiet_hours_are_midnight_to_seven(h, m, quiet):
    assert (select_alerts([ev()], prefs(), [], at_local(h, m)) == []) is quiet


@pytest.mark.parametrize("h,m,quiet", [(21, 59, False), (22, 0, True), (23, 30, True), (0, 0, True), (2, 0, True),
                                       (6, 59, True), (7, 0, False), (12, 0, False)])
def test_quiet_window_may_cross_midnight(h, m, quiet):
    p = prefs(quiet_from="22:00", quiet_to="07:00")
    assert (select_alerts([ev()], p, [], at_local(h, m)) == []) is quiet


@pytest.mark.parametrize("h,m,quiet", [(12, 59, False), (13, 0, True), (14, 30, True), (14, 59, True), (15, 0, False)])
def test_quiet_window_inside_one_day(h, m, quiet):
    p = prefs(quiet_from="13:00", quiet_to="15:00")
    assert (select_alerts([ev()], p, [], at_local(h, m)) == []) is quiet


@pytest.mark.parametrize("h,m,quiet", [(22, 29, False), (22, 30, True), (23, 59, True), (0, 0, True), (6, 44, True),
                                       (6, 45, False), (12, 0, False)])
def test_quiet_bounds_are_read_to_the_minute(h, m, quiet):
    p = prefs(quiet_from="22:30", quiet_to="06:45")
    assert (select_alerts([ev()], p, [], at_local(h, m)) == []) is quiet


def test_equal_quiet_bounds_mean_no_quiet_hours():
    for bounds in (("00:00", "00:00"), ("08:00", "08:00")):
        p = prefs(quiet_from=bounds[0], quiet_to=bounds[1])
        for h in (0, 3, 8, 12, 23):
            assert select_alerts([ev()], p, [], at_local(h)) == [ev()], (bounds, h)


@pytest.mark.parametrize("bad", ["", "7", "24:00", "25:00", "07:60", "seven", None, 7])
def test_unreadable_quiet_hours_fall_back_to_the_default_window(bad):
    p = prefs(quiet_from=bad, quiet_to=bad)
    assert select_alerts([ev()], p, [], at_local(3)) == []           # the default 00:00-07:00 applies
    assert select_alerts([ev()], p, [], at_local(12)) == [ev()]


@pytest.mark.parametrize("override", [{}, {"quiet_from": None}, {"quiet_to": "nope"}])
def test_default_quiet_window_is_exactly_midnight_to_seven(override):
    p = prefs(**override)
    if override == {}:
        del p["quiet_from"], p["quiet_to"]
    assert select_alerts([ev()], p, [], at_local(0, 0)) == []
    assert select_alerts([ev()], p, [], at_local(6, 59)) == []
    assert select_alerts([ev()], p, [], at_local(7, 0)) == [ev()]
    assert select_alerts([ev()], p, [], at_local(23, 59)) == [ev()]


def test_one_unreadable_bound_does_not_spoil_the_other():
    p = prefs(quiet_from="22:00", quiet_to="garbage")                 # "to" falls back to 07:00
    assert select_alerts([ev()], p, [], at_local(23)) == []
    assert select_alerts([ev()], p, [], at_local(6, 59)) == []
    assert select_alerts([ev()], p, [], at_local(7)) == [ev()]
    assert select_alerts([ev()], prefs(quiet_from=" 7:30 ", quiet_to="09:00"), [], at_local(8)) == []   # padding is fine


def test_quiet_hours_follow_the_bucharest_clock_including_dst():
    p = prefs()
    assert select_alerts([ev()], p, [], datetime(2026, 12, 8, 4, 30, tzinfo=UTC)) == []        # 06:30 local (UTC+2)
    assert select_alerts([ev()], p, [], datetime(2026, 7, 8, 4, 30, tzinfo=UTC)) == [ev()]     # 07:30 local (UTC+3)
    assert select_alerts([ev()], p, [], datetime(2026, 12, 8, 21, 30, tzinfo=UTC)) == [ev()]   # 23:30 local
    assert select_alerts([ev()], p, [], datetime(2026, 7, 8, 21, 30, tzinfo=UTC)) == []        # 00:30 local


def test_other_time_zones_are_converted():
    # 05:30 in New York is 12:30 in Bucharest: awake
    ny = datetime(2026, 12, 8, 5, 30, tzinfo=ZoneInfo("America/New_York"))
    assert select_alerts([ev()], prefs(), [], ny) == [ev()]


class NoOffset(tzinfo):
    """A time zone that cannot tell its offset: Python then calls the datetime naive, whatever its tzinfo says."""

    def utcoffset(self, dt):
        return None

    def dst(self, dt):
        return None

    def tzname(self, dt):
        return None


def test_a_naive_now_is_refused():
    # a naive clock reading could be UTC or Bucharest time, and a wrong guess would wake the owner or mute a stop alert
    naive = datetime(2026, 12, 8, 4, 30)
    unsure = datetime(2026, 12, 8, 4, 30, tzinfo=NoOffset())                    # a tzinfo, but no offset: naive as well
    calls = [lambda: select_alerts([ev()], prefs(), [], naive),
             lambda: real_select_alerts([ev()], prefs(), [], naive),
             lambda: real_select_alerts([], prefs(), [], naive),
             lambda: real_select_alerts([ev()], prefs(telegram=False), [], naive),          # even with alerts switched off
             lambda: notify.quiet_now(prefs(), naive),
             lambda: notify.quiet_now({}, naive),
             lambda: real_select_alerts([ev()], prefs(), [], unsure),
             lambda: notify.quiet_now(prefs(), unsure)]
    for call in calls:
        with pytest.raises(ValueError, match="timezone-aware"):
            call()
    with pytest.raises(ValueError, match="timezone-aware"):                      # a naive pandas Timestamp too
        real_select_alerts([ev()], prefs(), [], pd.Timestamp("2026-12-08 04:30"))


@pytest.mark.parametrize("now", [None, "2026-12-08T10:00:00Z", 1796342400, 12.5, [NOON]])
def test_now_must_be_a_datetime(now):
    with pytest.raises(TypeError):
        real_select_alerts([ev()], prefs(), [], now)
    with pytest.raises(TypeError):
        notify.quiet_now(prefs(), now)


def test_any_aware_now_is_accepted():
    assert select_alerts([ev()], prefs(), [], pd.Timestamp("2026-12-08 10:00", tz="UTC")) == [ev()]
    assert select_alerts([ev()], prefs(), [], pd.Timestamp("2026-12-08 04:30", tz="UTC")) == []        # 06:30 in Bucharest
    assert select_alerts([ev()], prefs(), [], NOON.astimezone(timezone(timedelta(hours=-5)))) == [ev()]
    assert select_alerts([ev()], prefs(), [], NOON.astimezone(BUCHAREST)) == [ev()]


def test_held_urgent_stop_is_the_only_thing_that_breaks_quiet_hours():
    night = at_local(3)
    held_stop = ev("p:stop:d", "stop", "urgent", held=True)
    assert select_alerts([held_stop], prefs(), [], night) == [held_stop]
    for e in (ev("b", "stop", "urgent", held=False),           # an explicit "not held"
              ev("c", "stop", "important", held=True),         # not urgent
              ev("d", "target", "urgent", held=True),          # not a stop
              ev("e", "entry", "urgent", held=True),
              ev("f", "news", "urgent", held=True)):
        assert select_alerts([e], prefs(), [], night) == [], e["id"]
        assert select_alerts([e], prefs(), [], at_local(12)) == [e], e["id"]               # by day each of them is fine


def test_night_batch_keeps_only_the_held_stop():
    stop = ev("p:stop:d", "stop", "urgent", held=True)
    events = [ev("a", "entry"), stop, ev("b", "target", "urgent")]
    assert select_alerts(events, prefs(), [], at_local(3)) == [stop]
    # the same batch by day: everything is sent
    assert len(select_alerts(events, prefs(), [], at_local(12))) == 3


def test_held_stop_exception_does_not_override_the_owners_other_choices():
    night = at_local(3)
    stop = ev("p:stop:d", "stop", "urgent", held=True)
    assert select_alerts([stop], prefs(types=["entry", "news"]), [], night) == []     # stop alerts switched off
    assert select_alerts([stop], prefs(telegram=False), [], night) == []
    assert select_alerts([stop], prefs(), ["p:stop:d|2026-12-08T00:10:00Z"], night) == []   # already sent


# ------------------------------------------------------------------------------------------ select_alerts: the held flag

def live_stop(**over) -> dict:
    """An urgent stop exactly as the live-bundle schema lists it: there is no `held` key."""
    e = {"id": "ASML.AS:stop:2026-12-08", "t": at_local(3, 0).isoformat(), "symbol": "ASML.AS", "name": "ASML",
         "type": "stop", "severity": "urgent", "title_ro": "ASML.AS a atins stop-ul", "text_ro": "Iese din poziție.",
         "short_term": False, "link": "#/i/ASML.AS"}
    e.update(over)
    return e


def test_an_urgent_stop_without_a_held_flag_counts_as_held():
    # the radar may not know whether the position is held, and a lost stop alert costs far more than one extra message
    e = live_stop()
    assert "held" not in e
    assert real_select_alerts([e], prefs(), [], at_local(3, 15)) == [e]                   # it breaks quiet hours
    assert real_select_alerts([e], prefs(), [], at_local(7, 30)) == [e]                   # 4.5 hours late: the long limit
    assert real_select_alerts([e], prefs(), [], at_local(3, 0) + timedelta(hours=25)) == []   # a day on, it is old news
    assert real_select_alerts([e], prefs(), entries(6, 5, now=at_local(3, 15)), at_local(3, 15)) == [e]  # and no cap


def test_a_stop_from_the_live_bundle_is_delivered_by_a_run_that_starts_late():
    # every 15-minute run from the moment of the hit: the first one delivers, whatever the hour
    for hit in (at_local(3, 0), at_local(12, 0), at_local(23, 50)):
        e = live_stop(t=hit.isoformat())
        assert real_select_alerts([e], prefs(), [], hit + timedelta(minutes=15)) == [e]
        assert real_select_alerts([e], prefs(), [], hit + timedelta(hours=6)) == [e]


@pytest.mark.parametrize("held", [None, 0, 1, "yes", "true", "false", "", [], {"a": 1}, float("nan")])
def test_anything_but_an_explicit_false_counts_as_held(held):
    # a missed alert for the stop of a real position costs far more than one extra message: only False opts out
    e = live_stop(held=held)
    assert real_select_alerts([e], prefs(), [], at_local(3, 15)) == [e]                   # it breaks quiet hours
    assert real_select_alerts([e], prefs(), [], at_local(7, 30)) == [e]                   # 4.5 hours late: the long limit
    assert real_select_alerts([e], prefs(), entries(6, 5, now=at_local(3, 15)), at_local(3, 15)) == [e]   # and no cap
    assert real_select_alerts([e], prefs(), [], at_local(3, 0) + timedelta(hours=25)) == []   # a day on, it is old news


def test_held_none_and_held_zero_at_night():
    # the two cases a radar could plausibly write when it does not know: null, or a falsy number
    for held in (None, 0):
        e = live_stop(held=held)
        assert real_select_alerts([e], prefs(), [], at_local(3, 15)) == [e], held
        assert real_select_alerts([e], prefs(), [], at_local(4, 45)) == [e], held         # and still, hours into the night


def test_an_explicit_false_means_the_position_is_not_held():
    # the owner does not hold it, so this is an ordinary urgent alert: quiet hours, 90 minutes, the hourly cap
    e = live_stop(held=False)
    assert real_select_alerts([e], prefs(), [], at_local(3, 15)) == []                    # silent at night
    assert real_select_alerts([e], prefs(), [], at_local(7, 30)) == []                    # and only 90 minutes by day
    assert real_select_alerts([e], prefs(), [], at_local(7, 30), max_age_urgent_min=None) == []
    fresh = live_stop(held=False, t=at_local(12, 0).isoformat())
    now = at_local(12, 15)
    assert real_select_alerts([fresh], prefs(), [], now) == [fresh]                       # by day, fresh, room in the hour
    assert real_select_alerts([fresh], prefs(), entries(6, 5, now=now), now) == []         # but the hourly cap applies
    assert real_select_alerts([fresh], prefs(), [], at_local(12, 0) + timedelta(minutes=91)) == []   # and 90 minutes


@pytest.mark.parametrize("flag", [{}, {"held": None}, {"held": 0}, {"held": "yes"}, {"held": True}])
def test_the_flag_changes_nothing_for_events_that_are_not_urgent_stops(flag):
    night = at_local(3, 15)
    for e in (live_stop(severity="important", **flag), live_stop(type="target", **flag), live_stop(type="entry", **flag),
              live_stop(type="news", **flag), live_stop(type="move", **flag)):
        assert real_select_alerts([e], prefs(), [], night) == [], e["type"] + e["severity"]
        assert real_select_alerts([e], prefs(), [], at_local(7, 30)) == []                # past the 90 minutes


# ------------------------------------------------------------------------------------------ quiet_now

def test_the_public_names():
    assert set(notify.__all__) == {"Telegram", "select_alerts", "quiet_now", "format_event", "format_daily_summary"}
    assert all(callable(getattr(notify, name)) for name in notify.__all__)


@pytest.mark.parametrize("h,m,quiet", [(0, 0, True), (3, 0, True), (6, 59, True), (7, 0, False), (12, 0, False),
                                       (23, 59, False)])
def test_quiet_now_follows_the_default_window(h, m, quiet):
    assert notify.quiet_now(prefs(), at_local(h, m)) is quiet
    assert notify.quiet_now({}, at_local(h, m)) is quiet                                  # missing bounds: the defaults
    assert notify.quiet_now(None, at_local(h, m)) is quiet


@pytest.mark.parametrize("h,m,quiet", [(21, 59, False), (22, 0, True), (23, 30, True), (0, 0, True), (6, 59, True),
                                       (7, 0, False), (12, 0, False)])
def test_quiet_now_window_may_cross_midnight(h, m, quiet):
    assert notify.quiet_now(prefs(quiet_from="22:00", quiet_to="07:00"), at_local(h, m)) is quiet


@pytest.mark.parametrize("h,m,quiet", [(22, 29, False), (22, 30, True), (6, 44, True), (6, 45, False)])
def test_quiet_now_reads_the_bounds_to_the_minute(h, m, quiet):
    assert notify.quiet_now(prefs(quiet_from="22:30", quiet_to="06:45"), at_local(h, m)) is quiet


def test_quiet_now_equal_bounds_mean_no_quiet_hours_and_bad_bounds_mean_the_defaults():
    for h in (0, 3, 12, 23):
        assert notify.quiet_now(prefs(quiet_from="08:00", quiet_to="08:00"), at_local(h)) is False
    assert notify.quiet_now(prefs(quiet_from="nope", quiet_to=None), at_local(3)) is True
    assert notify.quiet_now(prefs(quiet_from="nope", quiet_to=None), at_local(12)) is False
    assert notify.quiet_now("junk", at_local(3)) is True and notify.quiet_now(["junk"], at_local(12)) is False


def test_quiet_now_uses_the_bucharest_clock_including_dst():
    p = prefs()
    assert notify.quiet_now(p, datetime(2026, 12, 8, 4, 30, tzinfo=UTC)) is True          # 06:30 local (UTC+2)
    assert notify.quiet_now(p, datetime(2026, 7, 8, 4, 30, tzinfo=UTC)) is False          # 07:30 local (UTC+3)
    assert notify.quiet_now(p, datetime(2026, 12, 8, 21, 30, tzinfo=UTC)) is False        # 23:30 local
    assert notify.quiet_now(p, datetime(2026, 7, 8, 21, 30, tzinfo=UTC)) is True          # 00:30 local
    assert notify.quiet_now(p, pd.Timestamp("2026-12-08 04:30", tz="UTC")) is True        # a pandas Timestamp is a datetime
    assert notify.quiet_now(p, NOON.astimezone(timezone(timedelta(hours=-8)))) is False


def test_quiet_now_ignores_the_master_switch():
    # it answers "is it night?", nothing more: whether to send at all is the caller's decision
    assert notify.quiet_now(prefs(telegram=False), at_local(3)) is True
    assert notify.quiet_now(prefs(telegram=False), at_local(12)) is False
    assert notify.quiet_now(prefs(types=[]), at_local(3)) is True


@pytest.mark.parametrize("window", [("00:00", "07:00"), ("22:00", "07:00"), ("08:00", "08:00"), ("03:30", "04:30"),
                                    ("23:00", "03:30"), ("04:00", "03:00")])
@pytest.mark.parametrize("day", [(2026, 3, 29), (2026, 10, 25), (2026, 7, 8), (2026, 12, 8)])
def test_quiet_now_agrees_with_select_alerts_every_15_minutes_around_the_clock(window, day):
    p = prefs(quiet_from=window[0], quiet_to=window[1])
    start = datetime(*day, tzinfo=UTC) - timedelta(hours=4)
    for k in range(0, 32 * 4):
        now = start + timedelta(minutes=15 * k)
        silent = real_select_alerts([ev(t=now.isoformat())], p, [], now) == []
        assert notify.quiet_now(p, now) is silent, now.isoformat()


# ------------------------------------------------------------------------------------------ select_alerts: dedupe

def test_events_already_in_the_sent_log_are_skipped():
    a, b = ev("NVDA:entry:2026-12-08"), ev("AAPL:entry:2026-12-08")
    log = ["NVDA:entry:2026-12-08|2026-12-08T08:00:00+00:00"]
    assert select_alerts([a, b], prefs(), log, NOON) == [b]


def test_dedupe_compares_whole_ids_not_prefixes():
    e = ev("NVDA:target:2026-12-08:150", "target")
    stamp = "2026-12-08T08:00:00Z"
    log = [f"NVDA:target:2026-12-08:15|{stamp}", f"NVDA:target:2026-12-08|{stamp}", f"NVDA:target:2026-12-08:1500|{stamp}"]
    assert select_alerts([e], prefs(), log, NOON) == [e]
    assert select_alerts([e], prefs(), log + [f"NVDA:target:2026-12-08:150|{stamp}"], NOON) == []


def test_dedupe_ignores_how_old_the_log_entry_is():
    # an id carries its own date/level, so a three-day-old entry still blocks an identical id
    assert select_alerts([ev()], prefs(), ["NVDA:entry:2026-12-08|2026-12-05T08:00:00Z"], NOON) == []


def test_the_same_id_twice_in_one_batch_is_sent_once():
    first, again = ev("X:entry:d"), ev("X:entry:d", title_ro="same event again")
    assert select_alerts([first, again], prefs(), [], NOON) == [first]


def test_of_two_copies_of_one_id_the_more_urgent_wins_whatever_the_input_order():
    mild = ev("X:entry:d", severity="important", t="2026-12-08T09:00:00Z", title_ro="mild")
    sharp = ev("X:entry:d", severity="urgent", t="2026-12-08T09:30:00Z", title_ro="sharp")
    assert select_alerts([mild, sharp], prefs(), [], NOON) == [sharp]
    assert select_alerts([sharp, mild], prefs(), [], NOON) == [sharp]


def test_of_two_equally_urgent_copies_the_older_one_wins():
    older = ev("X:entry:d", t="2026-12-08T08:00:00Z", title_ro="older")
    newer = ev("X:entry:d", t="2026-12-08T09:00:00Z", title_ro="newer")
    assert select_alerts([newer, older], prefs(), [], NOON) == [older]
    assert select_alerts([older, newer], prefs(), [], NOON) == [older]


def test_a_held_stop_beats_a_plain_copy_of_its_id_even_when_the_copy_comes_first():
    plain = ev("S:stop:d", "stop", "important", t="2026-12-08T09:00:00Z", title_ro="plain")
    stop = ev("S:stop:d", "stop", "urgent", held=True, t="2026-12-08T09:40:00Z", title_ro="held stop")
    assert select_alerts([plain, stop], prefs(), [], NOON) == [stop]
    assert select_alerts([plain, stop], prefs(), [], at_local(3)) == [stop]            # at night only the stop survives


def test_a_copy_that_is_filtered_out_never_hides_one_that_passes():
    stale = ev("X:entry:d", t="2026-12-08T01:00:00Z", title_ro="stale")
    fresh = ev("X:entry:d", t="2026-12-08T09:50:00Z", title_ro="fresh")
    assert real_select_alerts([stale, fresh], prefs(), [], NOON) == [fresh]
    assert real_select_alerts([fresh, stale], prefs(), [], NOON) == [fresh]
    off = ev("Y:x:d", "entry", title_ro="switched off")                                # the owner has "entry" off
    on = ev("Y:x:d", "news", title_ro="switched on")
    assert select_alerts([off, on], prefs(types=["news"]), [], NOON) == [on]
    assert select_alerts([on, off], prefs(types=["news"]), [], NOON) == [on]


def test_duplicates_do_not_take_a_slot_from_other_events():
    # the older copy of E3 sorts first; if the cap were applied before the duplicates were dropped, E5 would lose its slot
    older_e3 = ev("E3:entry:d", t="2026-12-08T08:00:00Z")
    got = select_alerts(batch(6) + [older_e3], prefs(), [], NOON)                      # six ids, E3 twice, room for six
    assert sorted(e["id"] for e in got) == [f"E{i}:entry:d" for i in range(6)]
    assert [e for e in got if e["id"] == "E3:entry:d"] == [older_e3]                   # and the older copy is the one kept


# ------------------------------------------------------------------------------------------ select_alerts: rate limit

def test_rate_limit_counts_the_last_hour_only():
    events = batch(5)
    assert select_alerts(events, prefs(), entries(6, 10), NOON) == []                 # the hour is full
    assert len(select_alerts(events, prefs(), entries(4, 10), NOON)) == 2             # room for two more
    assert len(select_alerts(events, prefs(), entries(6, 90), NOON)) == 5             # older entries do not count
    mixed = entries(3, 90, prefix="a") + entries(3, 20, prefix="b")
    assert len(select_alerts(events, prefs(), mixed, NOON)) == 3                      # only the three recent ones


def test_rate_limit_window_edges():
    events = batch(3)
    assert select_alerts(events, prefs(), entries(6, 59.98), NOON) == []              # 59 min 59 s ago: still counts
    assert len(select_alerts(events, prefs(), entries(6, 60), NOON)) == 3             # exactly an hour ago: out
    assert select_alerts(events, prefs(), entries(6, -5), NOON) == []                 # stamped in the future: counts


def test_max_per_hour_parameter():
    assert len(select_alerts(batch(5), prefs(), [], NOON)) == 5
    assert len(select_alerts(batch(8), prefs(), [], NOON)) == 6                       # the default cap is 6
    assert len(select_alerts(batch(8), prefs(), [], NOON, max_per_hour=2)) == 2
    assert len(select_alerts(batch(8), prefs(), entries(1, 5), NOON, max_per_hour=2)) == 1
    assert select_alerts(batch(8), prefs(), [], NOON, max_per_hour=0) == []


def test_a_held_stop_is_never_blocked_by_the_hourly_cap():
    stop = ev("S:stop:d", "stop", "urgent", held=True)
    assert select_alerts([stop], prefs(), entries(6, 5), NOON) == [stop]              # six alerts went out in the hour
    assert select_alerts([stop], prefs(), entries(20, 5), NOON) == [stop]
    assert select_alerts([stop], prefs(), entries(2, 5), NOON, max_per_hour=2) == [stop]
    assert select_alerts([stop], prefs(), [], NOON, max_per_hour=0) == [stop]
    assert select_alerts([stop], prefs(), entries(6, 5, now=at_local(3)), at_local(3)) == [stop]   # also at night
    entry = ev("E:entry:d")
    assert select_alerts([entry], prefs(), entries(6, 5), NOON) == []                  # the same full hour stops others
    assert select_alerts([entry, stop], prefs(), entries(6, 5), NOON) == [stop]


def test_held_stops_use_up_the_rooms_of_the_hour_first():
    stops = [ev(f"S{i}:stop:d", "stop", "urgent", held=True, t=f"2026-12-08T09:{10 + i}:00Z") for i in range(2)]
    others = batch(8)
    got = select_alerts(others + stops, prefs(), [], NOON)                             # room for six
    assert [e["id"] for e in got] == ["S0:stop:d", "S1:stop:d", "E0:entry:d", "E1:entry:d", "E2:entry:d", "E3:entry:d"]
    nearly_full = select_alerts(others + stops, prefs(), entries(5, 5), NOON)          # room for one: the stops take it
    assert [e["id"] for e in nearly_full] == ["S0:stop:d", "S1:stop:d"]
    assert [e["id"] for e in select_alerts(others + stops, prefs(), [], NOON, max_per_hour=1)] == ["S0:stop:d", "S1:stop:d"]


def test_more_held_stops_than_the_cap_are_all_delivered():
    stops = [ev(f"S{i}:stop:d", "stop", "urgent", held=True, t=f"2026-12-08T09:{10 + i}:00Z") for i in range(8)]
    got = select_alerts(stops + batch(3), prefs(), [], NOON)
    assert [e["id"] for e in got] == [f"S{i}:stop:d" for i in range(8)]                # eight messages, no entries


def test_the_cap_exemption_is_for_held_stops_only():
    not_held = ev("S:stop:d", "stop", "urgent", held=False)
    urgent_target = ev("T:target:d", "target", "urgent", held=True)
    important_stop = ev("I:stop:d", "stop", "important", held=True)
    for e in (not_held, urgent_target, important_stop):
        assert select_alerts([e], prefs(), [], NOON) == [e], e["id"]                       # all fine while there is room
        assert select_alerts([e], prefs(), entries(6, 5), NOON) == [], e["id"]             # and all stopped by a full hour


def test_the_cap_exemption_does_not_lift_the_switches_or_dedupe():
    stop = ev("S:stop:d", "stop", "urgent", held=True)
    assert select_alerts([stop], prefs(telegram=False), entries(6, 5), NOON) == []
    assert select_alerts([stop], prefs(types=["entry"]), entries(6, 5), NOON) == []
    assert select_alerts([stop], prefs(), entries(6, 5) + [f"S:stop:d|{NOON.isoformat()}"], NOON) == []


def test_sent_log_timestamp_formats_are_all_understood():
    stamp = NOON - timedelta(minutes=5)
    log = [f"a|{stamp.strftime('%Y-%m-%dT%H:%M:%SZ')}",              # Z suffix
           f"b|{stamp.isoformat()}",                                  # +00:00 offset
           f"c|{stamp.replace(tzinfo=None).isoformat()}",             # naive means UTC
           f"d|{stamp.astimezone(BUCHAREST).isoformat()}",            # another offset, same instant
           "garbage", "", "e|not-a-date", None]
    # the first four count (6 - 4 = 2 left); the unreadable ones neither count nor crash
    assert len(select_alerts(batch(5), prefs(), log, NOON)) == 2


def test_log_entry_with_unreadable_time_still_dedupes():
    assert select_alerts([ev("X:entry:d")], prefs(), ["X:entry:d|oops", "Y:entry:d"], NOON) == []
    assert len(select_alerts([ev("Y:entry:d")], prefs(), ["Y:entry:d"], NOON)) == 0   # an id with no time at all


# ------------------------------------------------------------------------------------------ select_alerts: order

def test_urgent_first_then_oldest_first():
    e_a = ev("a", severity="important", t="2026-12-08T08:00:00Z")
    e_b = ev("b", severity="urgent", t="2026-12-08T09:00:00Z")
    e_c = ev("c", severity="important", t="2026-12-08T07:00:00Z")
    e_d = ev("d", severity="urgent", t="2026-12-08T08:30:00Z")
    got = select_alerts([e_a, e_b, e_c, e_d], prefs(), [], NOON)
    assert [e["id"] for e in got] == ["d", "b", "c", "a"]


def test_the_cap_cuts_the_least_urgent_and_the_newest():
    e_a = ev("a", severity="important", t="2026-12-08T08:00:00Z")
    e_b = ev("b", severity="urgent", t="2026-12-08T09:00:00Z")
    e_c = ev("c", severity="important", t="2026-12-08T07:00:00Z")
    e_d = ev("d", severity="urgent", t="2026-12-08T08:30:00Z")
    assert [e["id"] for e in select_alerts([e_a, e_b, e_c, e_d], prefs(), [], NOON, max_per_hour=3)] == ["d", "b", "c"]
    assert [e["id"] for e in select_alerts([e_a, e_b, e_c, e_d], prefs(), entries(5, 10), NOON)] == ["d"]


def test_oldest_first_compares_instants_not_strings():
    older = ev("older", t="2026-12-08T09:00:00+02:00")          # 07:00 UTC
    newer = ev("newer", t="2026-12-08T08:00:00Z")               # 08:00 UTC, but "08:00" sorts before "09:00" as text
    assert [e["id"] for e in select_alerts([newer, older], prefs(), [], NOON)] == ["older", "newer"]


def test_events_without_a_readable_time_go_last_in_input_order():
    first, second = ev("x1", t=None), ev("x2", t="soon")
    dated = ev("dated", t="2026-12-08T08:00:00Z")
    assert [e["id"] for e in select_alerts([first, second, dated], prefs(), [], NOON)] == ["dated", "x1", "x2"]


def test_a_held_stop_takes_its_place_in_the_order_like_any_other_urgent_event():
    # the whole result is "urgent first, then oldest first"; being a held stop does not move an event to the front
    news = ev("N:news:d", "news", "urgent", t="2026-12-08T08:00:00Z")                  # urgent, but not a held stop
    stop = ev("S:stop:d", "stop", "urgent", held=True, t="2026-12-08T09:00:00Z")
    entry = ev("E:entry:d", t="2026-12-08T07:00:00Z")
    assert [e["id"] for e in select_alerts([entry, stop, news], prefs(), [], NOON)] == ["N:news:d", "S:stop:d", "E:entry:d"]
    twin = ev("T:news:d", "news", "urgent", t="2026-12-08T09:00:00Z")                  # the very same instant as the stop
    assert [e["id"] for e in select_alerts([twin, stop], prefs(), [], NOON)] == ["T:news:d", "S:stop:d"]   # input order
    assert [e["id"] for e in select_alerts([stop, twin], prefs(), [], NOON)] == ["S:stop:d", "T:news:d"]


def test_select_alerts_is_pure_and_returns_the_original_event_objects():
    events = [ev("a"), ev("b", "stop", "urgent", held=True)]
    log, p = ["x|2026-12-08T09:00:00Z"], prefs()
    snapshot = copy.deepcopy((events, log, p))
    got = select_alerts(events, p, log, NOON)
    assert (events, log, p) == snapshot
    assert got[0] is events[1] and got[1] is events[0]
    real_select_alerts(events, p, log, NOON)
    assert (events, log, p) == snapshot


# ------------------------------------------------------------------------------------------ select_alerts: age

def aged(minutes: float, eid: str = "A:entry:d", **over) -> dict:
    """An important entry event whose `t` is `minutes` before NOON (negative: after it)."""
    return ev(eid, t=(NOON - timedelta(minutes=minutes)).isoformat(), **over)


def test_the_default_age_limit_is_ninety_minutes():
    assert inspect.signature(real_select_alerts).parameters["max_age_min"].default == 90
    fresh, edge, stale = aged(5, "fresh"), aged(90, "edge"), aged(90.5, "stale")
    got = real_select_alerts([fresh, edge, stale], prefs(), [], NOON)           # the real default: nothing passed
    assert [e["id"] for e in got] == ["edge", "fresh"]                            # oldest first; 90 minutes is still inside


@pytest.mark.parametrize("limit,minutes,kept", [
    (60, 0, True), (60, 30, True), (60, 59.9, True), (60, 60, True), (60, 60.1, False), (60, 600, False),
    (1, 0.9, True), (1, 1.1, False), (0, 0, True), (0, 0.5, False), (1440, 1439, True), (1440, 1441, False),
    (None, 60, True), (None, 600, True), (None, 60 * 24 * 30, True),
])
def test_age_is_measured_from_t_to_now_in_minutes_and_the_limit_is_inclusive(limit, minutes, kept):
    e = aged(minutes)
    assert (real_select_alerts([e], prefs(), [], NOON, max_age_min=limit) == [e]) is kept


def test_events_dated_after_now_are_fresh():
    ahead = aged(-5)
    assert real_select_alerts([ahead], prefs(), [], NOON, max_age_min=60) == [ahead]
    assert real_select_alerts([aged(-600)], prefs(), [], NOON, max_age_min=0) != []


@pytest.mark.parametrize("t", [None, "", "soon", "2026-13-45T99:99:99Z", 12345, ["x"]])
def test_an_unreadable_t_is_dropped_when_there_is_a_limit_and_accepted_without_one(t):
    e = ev(t=t)
    assert real_select_alerts([e], prefs(), [], NOON) == []                              # the default limit: dropped
    assert real_select_alerts([e], prefs(), [], NOON, max_age_min=60) == []
    assert real_select_alerts([e], prefs(), [], NOON, max_age_min=None) == [e]           # no limit: accepted
    no_key = {k: v for k, v in ev().items() if k != "t"}
    assert real_select_alerts([no_key], prefs(), [], NOON) == []
    assert real_select_alerts([no_key], prefs(), [], NOON, max_age_min=None) == [no_key]


def test_t_is_read_with_any_offset_and_a_naive_t_means_utc():
    assert real_select_alerts([ev(t="2026-12-08T11:30:00+02:00")], prefs(), [], NOON, max_age_min=45) != []   # 09:30Z
    assert real_select_alerts([ev(t="2026-12-08T09:30:00")], prefs(), [], NOON, max_age_min=45) != []         # naive
    assert real_select_alerts([ev(t="2026-12-08T09:30:00Z")], prefs(), [], NOON, max_age_min=29) == []
    assert real_select_alerts([ev(t="2026-12-08T04:30:00-05:00")], prefs(), [], NOON, max_age_min=29) == []   # 09:30Z


def test_t_may_be_a_datetime_or_a_pandas_timestamp():
    when = NOON - timedelta(minutes=30)
    shapes = [when, pd.Timestamp(when), when.replace(tzinfo=None), pd.Timestamp(when).tz_localize(None),
              when.astimezone(BUCHAREST), pd.Timestamp(when).tz_convert("Europe/Bucharest"),
              when.astimezone(timezone(timedelta(hours=-5)))]
    for t in shapes:
        e = ev(t=t)
        assert real_select_alerts([e], prefs(), [], NOON) == [e], repr(t)
        assert real_select_alerts([e], prefs(), [], NOON, max_age_min=29) == [], repr(t)
        assert real_select_alerts([e], prefs(), [], NOON, max_age_min=31) == [e], repr(t)


def test_a_timestamp_with_nanoseconds_is_read_without_a_warning():
    ts = pd.Timestamp("2026-12-08T09:30:00.123456789Z")                               # -W error fails the test on a warning
    e = ev(t=ts)
    assert real_select_alerts([e], prefs(), [], NOON, max_age_min=45) == [e]
    assert notify._parse_iso(ts) == datetime(2026, 12, 8, 9, 30, 0, 123456, tzinfo=UTC)


def test_parse_iso_gives_a_plain_utc_datetime_whatever_it_is_given():
    expected = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)
    for value in (expected, expected.astimezone(BUCHAREST), expected.replace(tzinfo=None), pd.Timestamp(expected),
                  pd.Timestamp("2026-12-08 09:30"), "2026-12-08T09:30:00Z", "2026-12-08T11:30:00+02:00",
                  "2026-12-08T09:30:00", " 2026-12-08T09:30:00Z "):
        got = notify._parse_iso(value)
        assert got == expected and type(got) is datetime and got.tzinfo is timezone.utc, repr(value)
    before_year_one = datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=2)))              # not representable in UTC
    after_year_9999 = datetime(9999, 12, 31, 23, tzinfo=timezone(timedelta(hours=-2)))    # neither is this one
    for value in (None, "", "soon", 12345, 1.5, [], pd.NaT, float("nan"), "2026-13-45T00:00:00Z",
                  before_year_one, after_year_9999):
        assert notify._parse_iso(value) is None, repr(value)                              # unreadable, never an exception


def test_the_age_is_exact_across_a_daylight_saving_fold():
    # two datetimes that share one ZoneInfo subtract as wall-clock times, which is an hour off inside the fold
    first = datetime(2026, 10, 25, 3, 30, tzinfo=BUCHAREST, fold=0)            # 00:30Z, still summer time
    second = datetime(2026, 10, 25, 3, 30, tzinfo=BUCHAREST, fold=1)           # 01:30Z, winter time: an hour later
    day = prefs(quiet_from="12:00", quiet_to="12:00")                           # no quiet hours: only the age is tested
    e = ev(t=first)
    assert real_select_alerts([e], day, [], second, max_age_min=59) == []
    assert real_select_alerts([e], day, [], second, max_age_min=61) == [e]
    stop = ev("F:stop:d", "stop", "urgent", held=True, t=first)
    assert real_select_alerts([stop], day, [], second, max_age_urgent_min=59) == []
    assert real_select_alerts([stop], day, [], second, max_age_urgent_min=61) == [stop]


def test_a_stale_event_neither_blocks_its_fresh_twin_nor_uses_up_the_cap():
    stale, fresh = aged(300, "x"), aged(5, "x")
    assert real_select_alerts([stale, fresh], prefs(), [], NOON) == [fresh]
    many_stale = [aged(200 + i, f"s{i}") for i in range(10)]
    got = real_select_alerts(many_stale + [aged(1, "new")], prefs(), [], NOON, max_per_hour=1)
    assert [e["id"] for e in got] == ["new"]


def test_the_age_limit_keeps_night_alerts_from_going_out_when_quiet_hours_end():
    night = ev("N:entry:d", t=at_local(3).isoformat())                    # 03:00: held back by quiet hours
    assert real_select_alerts([night], prefs(), [], at_local(3, 5)) == []
    assert real_select_alerts([night], prefs(), [], at_local(7, 0)) == []                  # four hours old: never sent
    assert real_select_alerts([night], prefs(), [], at_local(7, 0), max_age_min=None) == [night]    # without the limit
    early = ev("E:entry:d", t=at_local(6, 30).isoformat())
    assert real_select_alerts([early], prefs(), [], at_local(7, 0)) == [early]             # 30 minutes old: still news
    assert real_select_alerts([early], prefs(), [], at_local(8, 15)) == []                 # 105 minutes: too old


def test_the_age_limit_does_not_replace_the_other_rules():
    info, off = aged(5, "i", severity="info"), aged(5, "o", type="news")
    assert real_select_alerts([info, off], prefs(types=["entry"]), [], NOON) == []
    assert real_select_alerts([aged(5, "d")], prefs(), ["d|2026-12-08T09:00:00Z"], NOON) == []
    assert real_select_alerts([aged(5)], prefs(telegram=False), [], NOON) == []


# ------------------------------------------------------------------------------------------ select_alerts: late held stops
# A stop hit on a position the owner holds must still reach the owner when the radar ran late (a delayed GitHub cron).

def stop_hit(minutes: float, eid: str = "P:stop:d", **over) -> dict:
    """An urgent stop on a held position, detected `minutes` before NOON."""
    return aged(minutes, eid, etype="stop", severity="urgent", held=True, **over)


def test_the_default_limit_for_a_held_stop_is_a_day():
    assert inspect.signature(real_select_alerts).parameters["max_age_urgent_min"].default == 1440
    assert inspect.signature(real_select_alerts).parameters["max_age_min"].default == 90        # the other one is unchanged


@pytest.mark.parametrize("minutes,kept", [(5, True), (89, True), (91, True), (125, True), (300, True), (1439, True),
                                          (1440, True), (1440.5, False), (1441, False), (3000, False)])
def test_a_late_held_stop_is_still_delivered_within_a_day(minutes, kept):
    stop = stop_hit(minutes)
    assert (real_select_alerts([stop], prefs(), [], NOON) == [stop]) is kept


def test_a_held_stop_that_is_hours_late_is_delivered_by_day_and_by_night():
    stop = ev("P:stop:d", "stop", "urgent", held=True, t=at_local(1, 0).isoformat())           # hit at 01:00, radar down
    assert real_select_alerts([stop], prefs(), [], at_local(3, 0)) == [stop]                    # 2 h late, in the night
    assert real_select_alerts([stop], prefs(), [], at_local(5, 0)) == [stop]                    # 4 h late, still quiet hours
    assert real_select_alerts([stop], prefs(), [], at_local(9, 0)) == [stop]                    # 8 h late, in the morning
    assert real_select_alerts([stop], prefs(), [], at_local(5, 0), max_age_urgent_min=60) == []


def test_only_an_urgent_stop_on_a_held_position_gets_the_long_limit():
    five_hours = 300
    others = [
        aged(five_hours, "b", etype="stop", severity="urgent", held=False),               # explicitly not held
        aged(five_hours, "c", etype="stop", severity="important", held=True),             # held, but not urgent
        aged(five_hours, "d", etype="target", severity="urgent", held=True),              # urgent and held, but a target
        aged(five_hours, "e", etype="entry", severity="urgent", held=True),
        aged(five_hours, "f", etype="news", severity="urgent", held=True),
        aged(five_hours, "h"),                                                            # a plain entry
    ]
    for e in others:
        assert real_select_alerts([e], prefs(), [], NOON) == [], e["id"]                  # 5 h old: past the 90 minutes
    stop = stop_hit(five_hours)
    unsure = [aged(five_hours, f"u{i}", etype="stop", severity="urgent", **flag)          # no flag, or anything but False
              for i, flag in enumerate(({}, {"held": None}, {"held": 0}, {"held": "yes"}))]
    assert real_select_alerts(others + [stop] + unsure, prefs(), [], NOON) == [stop] + unsure


def test_the_two_limits_are_independent():
    stop, entry = stop_hit(120, "s"), aged(120, "e")

    def run(**limits):
        return real_select_alerts([stop, entry], prefs(), [], NOON, **limits)

    assert run(max_age_min=60, max_age_urgent_min=180) == [stop]
    assert run(max_age_min=180, max_age_urgent_min=60) == [entry]
    assert run(max_age_min=None, max_age_urgent_min=60) == [entry]        # the urgent limit is used *instead of* the other
    assert run(max_age_min=60, max_age_urgent_min=None) == [stop]
    assert run(max_age_min=None, max_age_urgent_min=None) == [stop, entry]
    assert run(max_age_min=0, max_age_urgent_min=0) == []


def test_a_held_stop_is_delivered_however_old_when_its_limit_is_off():
    ten_days = stop_hit(60 * 24 * 10)
    assert real_select_alerts([ten_days], prefs(), [], NOON) == []
    assert real_select_alerts([ten_days], prefs(), [], NOON, max_age_urgent_min=None) == [ten_days]


@pytest.mark.parametrize("t", [None, "", "soon", 12345])
def test_a_held_stop_with_no_readable_time_is_treated_like_any_other_event(t):
    stop = ev("P:stop:d", "stop", "urgent", held=True, t=t)
    assert real_select_alerts([stop], prefs(), [], NOON) == []                                 # a limit is set: dropped
    assert real_select_alerts([stop], prefs(), [], NOON, max_age_urgent_min=None) == [stop]      # no limit: accepted


def test_a_late_held_stop_still_obeys_dedupe_and_the_switches_but_not_the_cap():
    stop = stop_hit(300)
    assert real_select_alerts([stop], prefs(), [f"P:stop:d|{NOON.isoformat()}"], NOON) == []     # already sent
    assert real_select_alerts([stop], prefs(), entries(6, 5), NOON) == [stop]                     # a full hour does not stop it
    assert real_select_alerts([stop], prefs(types=["entry"]), [], NOON) == []                     # stop alerts switched off
    assert real_select_alerts([stop], prefs(telegram=False), [], NOON) == []
    assert real_select_alerts([stop, stop_hit(299)], prefs(), [], NOON) == [stop]                 # the same id only once


def test_a_late_held_stop_goes_first_in_the_queue():
    late, fresh_urgent, fresh_entry = stop_hit(600, "late"), aged(2, "u", severity="urgent"), aged(1, "e")
    got = real_select_alerts([fresh_entry, fresh_urgent, late], prefs(), [], NOON)
    assert [e["id"] for e in got] == ["late", "u", "e"]                  # urgent first, and the oldest first among them
    capped = real_select_alerts([fresh_entry, fresh_urgent, late], prefs(), [], NOON, max_per_hour=1)
    assert [e["id"] for e in capped] == ["late"]


def test_a_stale_event_that_is_not_a_held_stop_stays_dropped_beside_a_late_one():
    late_stop, stale_entry = stop_hit(300, "stop"), aged(300, "entry")
    assert real_select_alerts([stale_entry, late_stop], prefs(), [], NOON) == [late_stop]


# ------------------------------------------------------------------------------------------ format_event

def test_format_event_layout():
    msg = format_event(ev(), BASE)
    assert msg == ("<b>NVDA a atins prețul de intrare (138,40)</b>\n"
                   "Conform planului, poți cumpăra acum. Stop 129,90, țintă 156,80.\n"
                   '<a href="https://trader-test.pages.dev/#/i/NVDA">Deschide în TRADER</a>')
    plain_text(msg)


def test_format_event_escapes_html_in_texts():
    e = ev(title_ro="AT&T <urgent> > 5%", text_ro='Cineva a scris "a<b>" & co. 1 < 2')
    msg = format_event(e, BASE)
    assert "<b>AT&amp;T &lt;urgent&gt; &gt; 5%</b>" in msg
    assert "Cineva a scris \"a&lt;b&gt;\" &amp; co. 1 &lt; 2" in msg
    text = plain_text(msg)                                       # well-formed, and the reader sees the originals
    assert "AT&T <urgent> > 5%" in text and 'Cineva a scris "a<b>" & co. 1 < 2' in text


def test_format_event_escapes_quotes_and_ampersands_in_the_link():
    msg = format_event(ev(link='#/i/A"B&C<D>'), BASE)
    assert 'href="https://trader-test.pages.dev/#/i/A&quot;B&amp;C&lt;D&gt;"' in msg
    plain_text(msg)
    hostile_base = format_event(ev(), 'https://x.test/?a=1&b="2"')
    assert 'href="https://x.test/?a=1&amp;b=&quot;2&quot;/#/i/NVDA"' in hostile_base
    plain_text(hostile_base)


def test_short_term_events_are_marked():
    e = ev("N:trend:t", "trend", "info", short_term=True, title_ro="Trend nou pe 15 minute: NVDA")
    msg = format_event(e, BASE)
    assert msg.startswith("<b>⚡ Trend nou pe 15 minute: NVDA (rapid, risc mai mare)</b>\n")
    plain_text(msg)
    normal = format_event(ev(short_term=False), BASE)
    assert "⚡" not in normal and "rapid" not in normal
    assert "⚡" not in format_event({k: v for k, v in ev().items() if k != "short_term"}, BASE)


@pytest.mark.parametrize("base,link,url", [
    ("https://x.pages.dev", "#/i/NVDA", "https://x.pages.dev/#/i/NVDA"),
    ("https://x.pages.dev/", "#/i/NVDA", "https://x.pages.dev/#/i/NVDA"),
    ("https://x.pages.dev//", "/#/i/NVDA", "https://x.pages.dev/#/i/NVDA"),
    ("https://x.pages.dev/", "/#/i/NVDA", "https://x.pages.dev/#/i/NVDA"),
    ("https://x.pages.dev/app", "#/i/NVDA", "https://x.pages.dev/app/#/i/NVDA"),
    ("  https://x.pages.dev  ", "  #/i/GC%3DF  ", "https://x.pages.dev/#/i/GC%3DF"),
    ("http://localhost:8787", "#/azi", "http://localhost:8787/#/azi"),
    ("https://x.pages.dev", "", "https://x.pages.dev/"),
    ("https://x.pages.dev", None, "https://x.pages.dev/"),
    ("x.pages.dev", "#/azi", "https://x.pages.dev/#/azi"),               # a pasted URL without a scheme still links
])
def test_link_is_joined_without_double_slashes(base, link, url):
    e = ev()
    e["link"] = link
    lines = format_event(e, base).split("\n")
    assert lines[-1] == f'<a href="{url}">Deschide în TRADER</a>'
    assert "//#" not in url.split("://", 1)[1]


@pytest.mark.parametrize("link", [5, 0, ["x"], False])
def test_a_link_that_is_not_text_does_not_break_the_message(link):
    msg = format_event(ev(link=link), BASE)
    assert msg.startswith("<b>NVDA a atins") and msg.endswith("Deschide în TRADER</a>")
    plain_text(msg)


@pytest.mark.parametrize("base", ["", None, "   ", "/", "ht!tp://bad url"])
def test_no_usable_base_url_means_no_link_line(base):
    msg = format_event(ev(), base)
    assert "<a" not in msg
    assert msg == ("<b>NVDA a atins prețul de intrare (138,40)</b>\n"
                   "Conform planului, poți cumpăra acum. Stop 129,90, țintă 156,80.")


def test_format_event_survives_missing_fields():
    assert format_event({"id": "x", "symbol": "NVDA"}, BASE).startswith("<b>NVDA</b>")
    bare = format_event({"id": "x"}, BASE)
    assert bare.startswith("<b>") and plain_text(bare)
    no_text = format_event(ev(text_ro=""), BASE).split("\n")
    assert len(no_text) == 2 and no_text[0].startswith("<b>")               # no empty line where the text would be


@pytest.mark.parametrize("blank", ["", "   ", "\n\t ", None])
def test_a_blank_title_falls_back_to_the_symbol_then_to_a_generic_title(blank):
    # an empty <b></b> is rejected by Telegram, and the alert would never be delivered
    assert format_event(ev(title_ro=blank), BASE).split("\n")[0] == "<b>NVDA</b>"
    assert format_event(ev(title_ro=blank, symbol=blank), BASE).split("\n")[0] == "<b>Alertă TRADER</b>"
    assert format_event(ev(title_ro=blank, symbol=None), BASE).split("\n")[0] == "<b>Alertă TRADER</b>"
    no_keys = {k: v for k, v in ev().items() if k not in ("title_ro", "symbol")}
    assert format_event(no_keys, BASE).split("\n")[0] == "<b>Alertă TRADER</b>"
    for e in (ev(title_ro=blank), ev(title_ro=blank, symbol=blank)):
        assert "<b></b>" not in format_event(e, BASE) and plain_text(format_event(e, BASE))


def test_a_blank_title_still_gets_the_short_term_marker_and_the_symbol_is_clipped():
    rapid = ev(title_ro="  ", short_term=True)
    assert format_event(rapid, BASE).split("\n")[0] == "<b>⚡ NVDA (rapid, risc mai mare)</b>"
    assert format_event(ev(title_ro="  ", symbol=" ", short_term=True), BASE).split("\n")[0] == \
        "<b>⚡ Alertă TRADER (rapid, risc mai mare)</b>"
    long_symbol = format_event(ev(title_ro="", symbol="S" * 1_000), BASE).split("\n")[0]
    assert len(long_symbol) < 330 and long_symbol.endswith("…</b>")


def test_format_event_stays_under_the_telegram_limit():
    msg = format_event(ev(title_ro="T" * 10_000, text_ro="word " * 5_000, short_term=True), BASE)
    assert len(plain_text(msg)) < notify.MESSAGE_LIMIT
    assert len(msg) < notify.MESSAGE_LIMIT
    assert msg.endswith("Deschide în TRADER</a>")


# ------------------------------------------------------------------------------------------ clipping and hygiene

def test_romanian_text_uses_comma_below_letters():
    # ș and ț with a comma below (U+0219, U+021B), never the cedilla forms (U+015F, U+0163)
    text = Path(notify.__file__).read_text(encoding="utf-8")
    cedilla = "".join(chr(code) for code in (0x15F, 0x163, 0x15E, 0x162))
    assert not any(ch in text for ch in cedilla)


def test_formatting_comes_from_the_shared_module_not_private_copies():
    for name in ("_ro_num", "_ro_price", "_ro_date", "_with_currency", "_is_number"):
        assert not hasattr(notify, name), name
    assert notify.fmt.date_ro and notify.fmt.money and notify.fmt.rr


@pytest.mark.parametrize("text,limit,expected", [
    ("short", 10, "short"), ("exactly ten", 11, "exactly ten"), ("  padded  ", 20, "padded"), (None, 5, ""), ("", 5, ""),
    ("unu doi trei patru cinci", 15, "unu doi trei…"),                    # cut back to a word boundary
    ("o_singura_cuvant_foarte_lung", 10, "o_singura…"),                    # no space near enough: hard cut
    ("ab cdefghijklmnop", 12, "ab cdefghij…"),                            # the only space is too early to be worth it
])
def test_clip_cuts_raw_text_with_an_ellipsis(text, limit, expected):
    out = notify._clip(text, limit)
    assert out == expected and len(out) <= limit


# ------------------------------------------------------------------------------------------ format_daily_summary

MOOD = {"level": "PRUDENȚĂ", "text_ro": "Piața e nehotărâtă sau azi urmează un eveniment economic important.",
        "drivers": ["VIX 22,2"]}


def pick(sym, name, score, cur="USD", entry=138.4, stop=129.9, t1=156.8, rr=2.2, v="B", cls="stock_us") -> dict:
    return {"s": sym, "n": name, "c": cls, "cur": cur, "v": v, "sc": score, "cf": "R", "l": entry, "ch": 2.1,
            "rr": rr, "hl": "Engulfing pe suport", "plan": {"e": entry, "ea": None, "s": stop, "t1": t1, "t2": t1 * 1.05},
            "flags": []}


THREE = [pick("NVDA", "Nvidia", 82),
         pick("ASML.AS", "ASML Holding", 76, "EUR", 1180.0, 1121.0, 1300.5, 2.0),
         pick("TLV.RO", "Banca Transilvania", 71, "RON", 32.1, 30.4, 36.0, 2.3)]


def latest(top=None, mood=MOOD, generated_at="2026-12-07T21:35:12Z") -> dict:
    return {"schema": 1, "generated_at": generated_at, "mood": mood, "top": THREE if top is None else top,
            "counts": {"total": 2043, "analysed": 1987, "buy": 132, "sell": 210}}


def test_daily_summary_layout():
    msg = format_daily_summary(latest(), BASE)
    assert msg == (
        "<b>Rezumatul zilei · luni, 7 decembrie 2026</b>\n"
        "Piața: <b>PRUDENȚĂ</b>\n"
        "Piața e nehotărâtă sau azi urmează un eveniment economic important.\n"
        "\n"
        "<b>Top oportunități de cumpărare</b>\n"
        "1. <b>Nvidia (NVDA)</b> · scor 82/100\n"
        "Intrare $138,40 · stop $129,90 · țintă $156,80 · risc/câștig 1:2,2\n"
        "\n"
        "2. <b>ASML Holding (ASML.AS)</b> · scor 76/100\n"
        "Intrare 1.180,00 € · stop 1.121,00 € · țintă 1.300,50 € · risc/câștig 1:2,0\n"
        "\n"
        "3. <b>Banca Transilvania (TLV.RO)</b> · scor 71/100\n"
        "Intrare 32,10 lei · stop 30,40 lei · țintă 36,00 lei · risc/câștig 1:2,3\n"
        "\n"
        '<a href="https://trader-test.pages.dev/">Deschide în TRADER</a>')
    plain_text(msg)


def numbering(text: str) -> list[str]:
    """The pick numbers ("1", "2", ...) that start a line of the visible text."""
    return re.findall(r"^(\d)\. ", text, re.M)


def test_daily_summary_lists_the_first_three_buy_picks_only():
    top = [pick("OLD", "Skipped Wait", 60, v="W"), pick("SELL", "Skipped Sell", 20, v="S")] + THREE + \
          [pick("MSFT", "Microsoft", 70), pick("AAPL", "Apple", 69)]
    text = plain_text(format_daily_summary(latest(top), BASE))
    assert "Skipped" not in text and "Microsoft" not in text and "Apple" not in text
    assert text.index("Nvidia") < text.index("ASML Holding") < text.index("Banca Transilvania")
    assert numbering(text) == ["1", "2", "3"]


def test_daily_summary_shows_fewer_picks_when_there_are_fewer():
    text = plain_text(format_daily_summary(latest(THREE[:2]), BASE))
    assert "Nvidia" in text and "ASML" in text and "Banca" not in text and numbering(text) == ["1", "2"]
    one = plain_text(format_daily_summary(latest(THREE[:1]), BASE))
    assert "Nvidia" in one and numbering(one) == ["1"]


def test_daily_summary_shows_the_mood_the_date_and_the_link():
    msg = format_daily_summary(latest(), BASE)
    assert "luni, 7 decembrie 2026" in msg                   # generated_at is 23:35 in Bucharest
    assert "PRUDENȚĂ" in msg and MOOD["text_ro"] in msg
    assert msg.endswith('<a href="https://trader-test.pages.dev/">Deschide în TRADER</a>')
    late = format_daily_summary(latest(generated_at="2026-12-07T22:30:00Z"), BASE)
    assert "marți, 8 decembrie 2026" in late                 # 00:30 the next day in Bucharest


def test_daily_summary_without_buy_picks_says_so_plainly():
    sentence = "Azi nu e nicio oportunitate clară — e în regulă să stai deoparte."
    mood = {"level": "PERICOL", "text_ro": "Bursele scad puternic."}
    for top in ([], [pick("W1", "Wait", 55, v="W"), pick("S1", "Sell", 20, v="S")]):
        msg = format_daily_summary(latest(top, mood), BASE)
        assert msg == ("<b>Rezumatul zilei · luni, 7 decembrie 2026</b>\n"
                       "Piața: <b>PERICOL</b>\n"
                       "Bursele scad puternic.\n"
                       "\n" + sentence + "\n"
                       "\n"
                       '<a href="https://trader-test.pages.dev/">Deschide în TRADER</a>')
        text = plain_text(msg)
        assert "scor" not in text and "Wait" not in text and "Sell" not in text and "Top oportunități" not in text


def test_daily_summary_escapes_html():
    top = [pick("JNJ", "Johnson & Johnson", 80), pick("T", "AT&T <inc>", 75)]
    mood = {"level": "PRUDENȚĂ", "text_ro": "S&P 500 < 5.000 și VIX > 20"}
    msg = format_daily_summary(latest(top, mood), BASE)
    assert "Johnson &amp; Johnson (JNJ)" in msg and "AT&amp;T &lt;inc&gt; (T)" in msg
    assert "S&amp;P 500 &lt; 5.000 și VIX &gt; 20" in msg
    text = plain_text(msg)
    assert "Johnson & Johnson (JNJ)" in text and "S&P 500 < 5.000 și VIX > 20" in text


def test_daily_summary_name_equal_to_symbol_is_shown_once():
    text = plain_text(format_daily_summary(latest([pick("AMD", "AMD", 77)]), BASE))
    assert "1. AMD · scor 77/100" in text and "AMD (AMD)" not in text


def test_daily_summary_risk_reward_puts_the_risk_first():
    # "1:2,2" is risking 1 to win 2.2, so the label names the risk first (the app's wording)
    text = plain_text(format_daily_summary(latest(THREE[:1]), BASE))
    assert "risc/câștig 1:2,2" in text and "câștig/risc" not in text


def test_daily_summary_uses_adaptive_decimals_for_cheap_instruments():
    top = [pick("XRP-USD", "XRP", 74, "USD", 0.5523, 0.4811, 0.7234, 1.8, cls="crypto")]
    text = plain_text(format_daily_summary(latest(top), BASE))
    assert "Intrare $0,5523 · stop $0,4811 · țintă $0,7234 · risc/câștig 1:1,8" in text


def test_daily_summary_prices_follow_the_instrument_class():
    coin = pick("OP-USD", "Optimism", 73, "USD", 0.06453, 0.0571, 0.0802, 1.5, cls="crypto")
    pence = pick("SHEL.L", "Shell", 72, "GBp", 2650.0, 2540.0, 2900.0, 2.3, cls="stock_eu")
    forex = pick("EURUSD=X", "EUR/USD", 71, "USD", 1.08734, 1.0712, 1.1021, 1.8, cls="forex")
    text = plain_text(format_daily_summary(latest([coin, pence, forex]), BASE))
    assert "Intrare $0,06453 · stop $0,05710 · țintă $0,08020 · risc/câștig 1:1,5" in text         # 4 significant digits
    assert "Intrare 2.650,00 GBp · stop 2.540,00 GBp · țintă 2.900,00 GBp · risc/câștig 1:2,3" in text   # pence, as the app
    assert "Intrare $1,0873 · stop $1,0712 · țintă $1,1021 · risc/câștig 1:1,8" in text           # forex: 4 decimals


def test_daily_summary_row_without_a_class_still_gets_the_price_rule_not_whole_cents():
    row = pick("XRP-USD", "XRP", 74, "USD", 0.5523, 0.4811, 0.7234, 1.8)
    del row["c"]
    text = plain_text(format_daily_summary(latest([row]), BASE))
    assert "Intrare $0,5523 · stop $0,4811 · țintă $0,7234" in text
    row["c"] = ""
    assert "Intrare $0,5523" in plain_text(format_daily_summary(latest([row]), BASE))
    # the generic rule, not a forex one: from 1 up it is two decimals even below 20
    mid = pick("MID", "Mid", 70, "USD", 5.347, 5.1, 5.9, 2.0)
    del mid["c"]
    assert "Intrare $5,35 · stop $5,10 · țintă $5,90" in plain_text(format_daily_summary(latest([mid]), BASE))


def test_daily_summary_tolerates_missing_fields():
    msg = format_daily_summary({}, BASE)
    assert msg.startswith("<b>Rezumatul zilei</b>") and "nicio oportunitate clară" in msg and BASE in msg
    plain_text(msg)
    row = {"s": "XYZ", "v": "B"}                                      # no name, score, plan or R/R
    assert "1. <b>XYZ</b>" in format_daily_summary({"top": [row]}, BASE)
    partial = pick("PART", "Partial", None, entry=10.0)
    partial["plan"] = {"e": 10.0, "s": None, "t1": float("nan")}
    partial["rr"] = None
    junk = [None, "junk", {"v": "B"}, {"s": "", "n": "No symbol", "v": "B"}]          # rows without a symbol are ignored
    text = plain_text(format_daily_summary(latest([partial] + junk), BASE))
    assert "1. Partial (PART)\nIntrare $10,00\n" in text and numbering(text) == ["1"]
    assert "scor" not in text and "stop" not in text and "țintă" not in text and "câștig" not in text
    assert "risc" not in text and "No symbol" not in text
    no_mood = plain_text(format_daily_summary(latest(mood=None), BASE))
    assert "Piața:" not in no_mood and "Nvidia" in no_mood


def test_daily_summary_without_a_base_url_has_no_link():
    for base in ("", None):
        msg = format_daily_summary(latest(), base)
        assert "<a" not in msg and msg.endswith("risc/câștig 1:2,3")
        plain_text(msg)


def test_daily_summary_never_exceeds_the_telegram_limit():
    huge = "Foarte lung " * 3_000
    top = [pick(f"S{i}", huge, 80) for i in range(3)]
    msg = format_daily_summary(latest(top, {"level": "L" * 500, "text_ro": huge}), BASE)
    assert len(msg) <= notify.MESSAGE_LIMIT
    plain_text(msg)
    assert BASE in msg                                                # the link is kept
    assert msg.startswith("<b>Rezumatul zilei")


def test_daily_summary_limit_holds_when_escaping_inflates_the_text():
    amp = "&" * 6_000                                                 # every '&' becomes '&amp;'
    top = [pick(f"S{i}", amp, 80) for i in range(3)]
    msg = format_daily_summary(latest(top, {"level": amp, "text_ro": amp}), BASE)
    assert len(msg) <= notify.MESSAGE_LIMIT
    plain_text(msg)
    assert msg.endswith("Deschide în TRADER</a>")


def test_daily_summary_drops_whole_picks_from_the_end_never_half_a_tag():
    amp = "&" * 700                                                   # escaped, the header alone is ~2,700 characters
    long_base = "https://" + "a" * 900 + ".example"                    # and a very long link on top
    top = [pick(f"S{i}", amp, 80) for i in range(3)]
    msg = format_daily_summary(latest(top, {"level": "PRUDENȚĂ", "text_ro": amp}), long_base)
    text = plain_text(msg)
    assert len(msg) <= notify.MESSAGE_LIMIT
    assert numbering(text) in ([], ["1"], ["1", "2"])                 # at least one pick had to go, always from the end
    assert "Rezumatul zilei" in msg and long_base in msg              # the header and the link stay
    # the same texts with a normal link fit with every pick, so the drop above came from the length
    assert numbering(plain_text(format_daily_summary(latest(top, {"level": "PRUDENȚĂ", "text_ro": amp}), BASE))) == \
        ["1", "2", "3"]


def test_daily_summary_with_an_absurd_base_url_drops_the_link_instead_of_breaking():
    msg = format_daily_summary(latest(), "https://" + "a" * 5_000 + ".example")
    assert len(msg) <= notify.MESSAGE_LIMIT and "<a" not in msg
    plain_text(msg)


# ------------------------------------------------------------------------------------------ Telegram: setup

def test_enabled_needs_token_and_chat_id():
    assert Telegram(TOKEN, CHAT).enabled() is True
    assert Telegram(TOKEN, None).enabled() is False
    assert Telegram(None, CHAT).enabled() is False
    assert Telegram(None, None).enabled() is False
    assert Telegram("", "").enabled() is False
    assert Telegram("  ", CHAT).enabled() is False


def test_credentials_are_trimmed_and_chat_id_is_text():
    tg = Telegram(f"  {TOKEN}\n", -1001234567)
    assert (tg.token, tg.chat_id) == (TOKEN, "-1001234567")


def test_default_session_is_a_requests_session_and_clock_is_utc():
    tg = Telegram(TOKEN, CHAT)
    assert isinstance(tg.session, requests.Session)
    assert tg.now().tzinfo is not None and tg.now().utcoffset() == timedelta(0)
    fixed = lambda: NOON                                            # noqa: E731
    assert Telegram(TOKEN, CHAT, now=fixed).now() == NOON


@pytest.fixture
def clean_env(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    return monkeypatch


def write_creds(var_dir, **fields) -> None:
    (var_dir / "telegram.json").write_text(json.dumps(fields), encoding="utf-8")


def test_from_env_prefers_the_environment(clean_env, tmp_path):
    write_creds(tmp_path, token="111:from-file", chat_id="1")
    clean_env.setenv("TELEGRAM_BOT_TOKEN", "222:from-env")
    clean_env.setenv("TELEGRAM_CHAT_ID", "2")
    tg = Telegram.from_env(var_dir=tmp_path)
    assert (tg.token, tg.chat_id, tg.enabled()) == ("222:from-env", "2", True)


def test_from_env_falls_back_to_the_file(clean_env, tmp_path):
    write_creds(tmp_path, token="111:from-file", chat_id=12345)          # a number is fine, saved as text
    tg = Telegram.from_env(var_dir=tmp_path)
    assert (tg.token, tg.chat_id, tg.enabled()) == ("111:from-file", "12345", True)
    write_creds(tmp_path, token="111:from-file", chat_id="-100987")      # group ids are negative
    assert Telegram.from_env(var_dir=str(tmp_path)).chat_id == "-100987"


def test_from_env_is_disabled_without_any_credentials(clean_env, tmp_path):
    tg = Telegram.from_env(var_dir=tmp_path)
    assert tg.enabled() is False and tg.token is None and tg.chat_id is None
    assert tg.send("x") is False


def test_empty_environment_variables_count_as_unset(clean_env, tmp_path):
    # GitHub Actions passes an unset secret as an empty string
    write_creds(tmp_path, token="111:from-file", chat_id="1")
    clean_env.setenv("TELEGRAM_BOT_TOKEN", "")
    clean_env.setenv("TELEGRAM_CHAT_ID", "  ")
    assert Telegram.from_env(var_dir=tmp_path).token == "111:from-file"
    clean_env.delenv("TELEGRAM_CHAT_ID")
    assert Telegram.from_env(var_dir=tmp_path).token == "111:from-file"
    assert Telegram.from_env(var_dir=tmp_path / "missing").enabled() is False


@pytest.mark.parametrize("token,chat", [("  ", "2"), ("\n", "2"), ("222:from-env", " \t "), ("", "2")])
def test_blank_environment_values_do_not_block_the_file(clean_env, tmp_path, token, chat):
    write_creds(tmp_path, token="111:from-file", chat_id="1")
    clean_env.setenv("TELEGRAM_BOT_TOKEN", token)
    clean_env.setenv("TELEGRAM_CHAT_ID", chat)
    tg = Telegram.from_env(var_dir=tmp_path)
    assert (tg.token, tg.chat_id) == ("111:from-file", "1")


def test_environment_values_are_trimmed(clean_env, tmp_path):
    clean_env.setenv("TELEGRAM_BOT_TOKEN", "  222:from-env\n")
    clean_env.setenv("TELEGRAM_CHAT_ID", " 2 ")
    tg = Telegram.from_env(var_dir=tmp_path)
    assert (tg.token, tg.chat_id) == ("222:from-env", "2")


def test_half_set_environment_is_ignored_not_mixed_with_the_file(clean_env, tmp_path):
    write_creds(tmp_path, token="111:from-file", chat_id="1")
    clean_env.setenv("TELEGRAM_BOT_TOKEN", "222:from-env")           # chat id missing
    tg = Telegram.from_env(var_dir=tmp_path)
    assert (tg.token, tg.chat_id) == ("111:from-file", "1")          # the pair comes from one place only
    assert Telegram.from_env(var_dir=tmp_path / "missing").enabled() is False


def test_from_env_reads_a_file_saved_with_a_bom(clean_env, tmp_path):
    # Windows Notepad can save UTF-8 with a BOM
    (tmp_path / "telegram.json").write_bytes(b"\xef\xbb\xbf" + json.dumps({"token": "1:t", "chat_id": "2"}).encode())
    assert Telegram.from_env(var_dir=tmp_path).enabled() is True


@pytest.mark.parametrize("content", [
    "", "not json", "[]", '"text"', "null", "{}", '{"token": "1:t"}', '{"chat_id": "2"}',
    '{"token": 5, "chat_id": "2"}', '{"token": "1:t", "chat_id": null}', '{"token": "1:t", "chat_id": true}',
    '{"token": "1:t", "chat_id": ["2"]}', '{"token": "", "chat_id": "2"}', '{"token": "1:t", "chat_id": "  "}',
])
def test_from_env_with_a_broken_file_is_disabled_and_does_not_raise(clean_env, tmp_path, content):
    (tmp_path / "telegram.json").write_text(content, encoding="utf-8")
    assert Telegram.from_env(var_dir=tmp_path).enabled() is False


def test_from_env_with_an_unreadable_file_is_disabled(clean_env, tmp_path):
    (tmp_path / "telegram.json").write_bytes(b"\xff\xfe\x00 not utf-8 \x80")
    assert Telegram.from_env(var_dir=tmp_path).enabled() is False
    (tmp_path / "telegram.json").unlink()
    (tmp_path / "telegram.json").mkdir()                                  # a directory where the file should be
    assert Telegram.from_env(var_dir=tmp_path).enabled() is False


def test_from_env_default_directory_is_the_configured_var_dir():
    assert inspect.signature(Telegram.from_env).parameters["var_dir"].default == config.VAR


# ------------------------------------------------------------------------------------------ Telegram: sending

def test_send_posts_the_exact_request():
    session = FakeSession()
    tg = Telegram(TOKEN, CHAT, session=session)
    assert tg.send("<b>Salut</b> & co") is True
    assert session.calls == [{
        "url": f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        "json": {"chat_id": CHAT, "text": "<b>Salut</b> & co", "parse_mode": "HTML", "disable_web_page_preview": True},
        "timeout": 10,
    }]


def test_send_silent_asks_telegram_for_a_message_without_a_sound():
    session = FakeSession()
    assert Telegram(TOKEN, CHAT, session=session).send("<b>Rezumat</b>", silent=True) is True
    assert session.calls == [{
        "url": f"https://api.telegram.org/bot{TOKEN}/sendMessage",
        "json": {"chat_id": CHAT, "text": "<b>Rezumat</b>", "parse_mode": "HTML", "disable_web_page_preview": True,
                 "disable_notification": True},
        "timeout": 10,
    }]


def test_send_is_not_silent_unless_asked():
    session = FakeSession()
    tg = Telegram(TOKEN, CHAT, session=session)
    tg.send("a")
    tg.send("b", silent=False)
    tg.send("c", False)
    tg.send("d", silent=None)
    assert len(session.calls) == 4
    assert all("disable_notification" not in c["json"] for c in session.calls)        # the payload stays as it was
    tg.send("e", True)                                                                 # silent may also be positional
    assert session.calls[-1]["json"]["disable_notification"] is True


def test_a_silent_send_succeeds_and_fails_like_any_other_and_never_raises():
    assert Telegram(TOKEN, CHAT, session=FakeSession(FakeResponse(400, {"ok": False}))).send("x", silent=True) is False
    assert Telegram(TOKEN, CHAT, session=FakeSession(exc=requests.Timeout("slow"))).send("x", silent=True) is False
    assert Telegram(TOKEN, CHAT, session=FakeSession(FakeResponse(200, {"ok": False}))).send("x", silent=True) is False
    nothing = FakeSession()
    assert Telegram(None, None, session=nothing).send("x", silent=True) is False
    assert Telegram(TOKEN, CHAT, session=nothing).send("  ", silent=True) is False
    assert nothing.calls == []                                                         # disabled or empty: no request


def test_the_nightly_pattern_a_summary_is_sent_silently_only_in_quiet_hours():
    # what the deep job does: quiet_now decides, send(silent=...) obeys
    for now, expected in ((at_local(0, 20), True), (at_local(3, 0), True), (at_local(6, 59), True),
                          (at_local(7, 0), False), (at_local(12, 0), False), (at_local(23, 35), False)):
        session = FakeSession()
        assert Telegram(TOKEN, CHAT, session=session).send("x", silent=notify.quiet_now(prefs(), now)) is True
        assert ("disable_notification" in session.calls[0]["json"]) is expected, now.isoformat()


def test_send_sends_romanian_text_untouched():
    session = FakeSession()
    text = "Șt. Țară: în piață, risc/câștig 1:2,2 — ok"
    Telegram(TOKEN, CHAT, session=session).send(text)
    assert session.calls[0]["json"]["text"] == text


def test_disabled_sender_is_a_no_op():
    session = FakeSession()
    for tg in (Telegram(None, None, session=session), Telegram(TOKEN, None, session=session),
               Telegram(None, CHAT, session=session)):
        assert tg.send("x") is False
    assert session.calls == []


@pytest.mark.parametrize("text", ["", "   \n", None])
def test_empty_text_is_not_sent(text):
    session = FakeSession()
    assert Telegram(TOKEN, CHAT, session=session).send(text) is False
    assert session.calls == []


@pytest.mark.parametrize("status", [400, 401, 403, 404, 409, 429, 500, 502, 503])
def test_http_errors_return_false_without_raising(status):
    body = {"ok": False, "error_code": status, "description": "Bad Request: chat not found"}
    session = FakeSession(FakeResponse(status, body))
    assert Telegram(TOKEN, CHAT, session=session).send("x") is False
    assert len(session.calls) == 1                                       # one attempt: the next radar run retries


def test_http_errors_with_unreadable_bodies_return_false():
    for resp in (FakeResponse(500, None, "<html>Bad gateway</html>"), FakeResponse(502, [1, 2]),
                 FakeResponse(400, {"description": 5})):
        assert Telegram(TOKEN, CHAT, session=FakeSession(resp)).send("x") is False


def test_a_200_whose_body_says_not_ok_is_a_failure():
    session = FakeSession(FakeResponse(200, {"ok": False, "description": "oops"}))
    assert Telegram(TOKEN, CHAT, session=session).send("x") is False
    assert Telegram(TOKEN, CHAT, session=FakeSession(FakeResponse(200, None, "OK"))).send("x") is True   # no JSON: trust 2xx


@pytest.mark.parametrize("exc", [
    requests.ConnectionError("no route to host"), requests.Timeout("read timed out"),
    requests.exceptions.SSLError("bad certificate"), requests.exceptions.ChunkedEncodingError("cut"),
    OSError("network is unreachable"), ValueError("weird"), RuntimeError("boom"), TypeError("bad call"),
])
def test_exceptions_return_false_without_raising(exc):
    session = FakeSession(exc=exc)
    assert Telegram(TOKEN, CHAT, session=session).send("x") is False
    assert len(session.calls) == 1


def test_a_session_without_post_does_not_raise():
    assert Telegram(TOKEN, CHAT, session=object()).send("x") is False


def test_a_response_without_a_status_is_a_failure():
    class Odd:                                                          # neither status_code nor json()
        pass
    assert Telegram(TOKEN, CHAT, session=FakeSession(Odd())).send("x") is False
    nothing = FakeSession()
    nothing.response = None                                             # post() returned None
    assert Telegram(TOKEN, CHAT, session=nothing).send("x") is False


def test_keyboard_interrupt_is_not_swallowed():
    with pytest.raises(KeyboardInterrupt):
        Telegram(TOKEN, CHAT, session=FakeSession(exc=KeyboardInterrupt())).send("x")


# ------------------------------------------------------------------------------------------ logging hygiene

def all_log_text(caplog) -> str:
    parts = [caplog.text]
    for r in caplog.records:
        parts += [r.getMessage(), repr(r.args), str(r.msg), r.exc_text or "", repr(r.exc_info)]
    return "\n".join(parts)


SECRET_PARTS = (TOKEN, "123456", "FAKE", "token_for", "for-tests")        # what is left after a hyphen or an underscore


def assert_no_secret(text: str) -> None:
    """Not the token, and not a piece of it either: a redaction that stops at a hyphen would leave the tail behind."""
    for part in SECRET_PARTS:
        assert part not in text, f"a piece of the bot token is in the log: {part!r}"


def test_text_that_only_looks_a_little_like_a_token_is_left_alone(caplog):
    Telegram(TOKEN, CHAT, session=FakeSession()).send("x")
    caplog.set_level(logging.DEBUG)
    text = "the robot:arm moved, a bot: said hi, bot42 and bot42: are fine"
    logging.getLogger("urllib3.connectionpool").warning(text)
    assert caplog.records[0].getMessage() == text


def test_the_token_never_appears_in_log_records(caplog):
    caplog.set_level(logging.DEBUG)
    url_in_message = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    scenarios = [
        FakeSession(),                                                                     # success
        FakeSession(FakeResponse(400, {"ok": False, "description": "Bad Request: chat not found"})),
        FakeSession(FakeResponse(403, {"ok": False, "description": "Forbidden: bot was blocked by the user"})),
        FakeSession(FakeResponse(429, {"ok": False, "description": "Too Many Requests: retry after 5",
                                       "parameters": {"retry_after": 5}})),
        FakeSession(FakeResponse(500, None, f"upstream error at {url_in_message}")),
        FakeSession(FakeResponse(400, {"ok": False, "description": f"echoes the token {TOKEN} back"})),
        FakeSession(exc=requests.ConnectionError(
            f"HTTPSConnectionPool(host='api.telegram.org', port=443): Max retries exceeded with url: "
            f"/bot{TOKEN}/sendMessage (Caused by NameResolutionError('no dns'))")),
        FakeSession(exc=RuntimeError(f"failed POST {url_in_message}")),
        FakeSession(exc=requests.Timeout(f"timeout for {TOKEN}")),
    ]
    for session in scenarios:
        Telegram(TOKEN, CHAT, session=session).send("POZITIE-PRIVATA-NU-SE-LOGHEAZA")
    assert any(r.levelno >= logging.WARNING for r in caplog.records), "failures should be logged"
    logged = all_log_text(caplog)
    assert_no_secret(logged)
    assert "POZITIE-PRIVATA" not in logged                                # message texts are personal data too
    assert f" {CHAT}" not in logged and f"'{CHAT}'" not in logged         # nor is the chat id
    assert all(r.exc_info is None for r in caplog.records), "a traceback would carry the request URL"


def test_failures_are_logged_with_a_redacted_url(caplog):
    caplog.set_level(logging.WARNING)
    Telegram(TOKEN, CHAT, session=FakeSession(FakeResponse(400, {"ok": False, "description": "chat not found"}))).send("x")
    assert "https://api.telegram.org/bot<redacted>/sendMessage" in caplog.text
    assert "400" in caplog.text and "chat not found" in caplog.text
    caplog.clear()
    Telegram(TOKEN, CHAT, session=FakeSession(exc=requests.ConnectionError(f"url /bot{TOKEN}/sendMessage"))).send("x")
    assert "ConnectionError" in caplog.text and "bot<redacted>" in caplog.text
    assert_no_secret(caplog.text)


def test_long_error_texts_are_cut_before_they_reach_the_log(caplog):
    caplog.set_level(logging.DEBUG)
    long_text = "lorem ipsum " * 2_000
    Telegram(TOKEN, CHAT, session=FakeSession(exc=RuntimeError(long_text))).send("x")
    Telegram(TOKEN, CHAT, session=FakeSession(FakeResponse(400, {"ok": False, "description": long_text}))).send("x")
    assert all(len(r.getMessage()) < 600 for r in caplog.records)
    assert len(caplog.records) == 2


def test_urllib3_debug_records_cannot_leak_the_token(caplog):
    # With DEBUG on, urllib3 itself logs 'POST /bot<token>/sendMessage'. Sending installs a filter that rewrites it.
    Telegram(TOKEN, CHAT, session=FakeSession()).send("x")
    caplog.set_level(logging.DEBUG)
    path = f"/bot{TOKEN}/sendMessage"
    logging.getLogger("urllib3.connectionpool").debug('%s://%s:%s "%s %s %s" %s %s', "https", "api.telegram.org", 443,
                                                      "POST", path, "HTTP/1.1", 200, 55)
    logging.getLogger("urllib3.connectionpool").warning("Retrying (%r) after connection broken by '%r': %s",
                                                        "Retry(total=2)", OSError("reset"), path)
    logging.getLogger("urllib3.util.retry").debug("Incremented Retry for (url='%s'): %r", path, "Retry(total=-1)")
    logging.getLogger("urllib3.poolmanager").info("Redirecting %s -> %s", path, f"https://x.test{path}")
    logging.getLogger("urllib3.connectionpool").debug("Starting new HTTPS connection (%d): %s:%s", 1, "example.test", 443)
    logged = all_log_text(caplog)
    assert len(caplog.records) == 5
    assert_no_secret(logged)
    assert 'https://api.telegram.org:443 "POST /bot<redacted>/sendMessage HTTP/1.1" 200 55' in caplog.text
    assert "Starting new HTTPS connection (1): example.test:443" in caplog.text           # other records are untouched


# every urllib3 module that logs: a version of urllib3 may put a URL into any of them
URLLIB3_LOGGERS = ("urllib3.connection", "urllib3.connectionpool", "urllib3.poolmanager", "urllib3.response",
                   "urllib3.util.retry", "urllib3.http2.connection", "urllib3.contrib.pyopenssl")


def test_urllib3_connection_warning_with_the_url_cannot_leak_the_token(caplog):
    # A server that sends a malformed header line makes urllib3.connection log, at WARNING and with the traceback,
    # "Failed to parse headers (url=...)": and the URL holds the bot token.
    from urllib3.exceptions import HeaderParsingError
    Telegram(TOKEN, CHAT, session=FakeSession()).send("x")                         # sending installs the guards
    caplog.set_level(logging.WARNING)
    url = f"https://api.telegram.org:443/bot{TOKEN}/sendMessage"
    try:
        raise HeaderParsingError([], "BadHeaderLineWithoutColon")
    except HeaderParsingError as hpe:
        logging.getLogger("urllib3.connection").warning("Failed to parse headers (url=%s): %s", url, hpe, exc_info=True)
    assert len(caplog.records) == 1 and caplog.records[0].levelno == logging.WARNING
    assert_no_secret(all_log_text(caplog))
    assert "Failed to parse headers (url=https://api.telegram.org:443/bot<redacted>/sendMessage)" in caplog.text
    assert "unparsed data: 'BadHeaderLineWithoutColon'" in caplog.text                # the rest of the line survives


def test_a_traceback_that_quotes_the_url_cannot_leak_the_token_either(caplog):
    Telegram(TOKEN, CHAT, session=FakeSession()).send("x")
    caplog.set_level(logging.DEBUG)
    try:
        raise RuntimeError(f"Max retries exceeded with url: /bot{TOKEN}/sendMessage")
    except RuntimeError:
        logging.getLogger("urllib3.connectionpool").warning("Retrying after a failure", exc_info=True)
    assert_no_secret(all_log_text(caplog))                    # not even in the live exception a handler could still format
    assert "Max retries exceeded with url: /bot<redacted>/sendMessage" in caplog.text
    assert "RuntimeError" in caplog.text and "Traceback" in caplog.text                # still a useful traceback
    assert caplog.records[0].exc_info is None and "bot<redacted>" in caplog.records[0].exc_text


def test_an_ordinary_traceback_is_left_alone(caplog):
    Telegram(TOKEN, CHAT, session=FakeSession()).send("x")
    caplog.set_level(logging.DEBUG)
    try:
        raise RuntimeError("nothing secret here")
    except RuntimeError:
        logging.getLogger("urllib3.connectionpool").warning("Retrying after a failure", exc_info=True)
    assert "RuntimeError: nothing secret here" in caplog.text and "bot<redacted>" not in caplog.text
    assert caplog.records[0].exc_info is not None                           # the record keeps its exception: nothing to hide


def test_every_urllib3_logger_is_guarded_whatever_it_logs(caplog):
    Telegram(TOKEN, CHAT, session=FakeSession()).send("x")
    caplog.set_level(logging.DEBUG)
    assert set(notify._HTTP_LOGGERS) == set(URLLIB3_LOGGERS)
    for name in URLLIB3_LOGGERS:
        logging.getLogger(name).warning("as part of the message: /bot%s/sendMessage", TOKEN)
        logging.getLogger(name).warning("as an argument: %s", f"https://x.test/bot{TOKEN}/sendMessage")
    assert len(caplog.records) == 2 * len(URLLIB3_LOGGERS)
    assert_no_secret(all_log_text(caplog))
    assert caplog.text.count("bot<redacted>") == 2 * len(URLLIB3_LOGGERS)


def test_the_log_filter_never_raises_and_is_installed_once():
    for _ in range(3):
        Telegram(TOKEN, CHAT, session=FakeSession()).send("x")
    for name in URLLIB3_LOGGERS:
        assert sum(isinstance(f, notify._HideBotToken) for f in logging.getLogger(name).filters) == 1, name
    guard = notify._HideBotToken()
    broken = logging.LogRecord("urllib3.connectionpool", logging.DEBUG, __file__, 1, "%s and %s", ("only one",), None)
    assert guard.filter(broken) is True                                       # the bad format is left for logging to report
    odd = logging.LogRecord("urllib3.connectionpool", logging.DEBUG, __file__, 1, 12345, None, None)
    assert guard.filter(odd) is True
    spoiled = logging.LogRecord("urllib3.connectionpool", logging.DEBUG, __file__, 1, "x", None, (ValueError, None, None))
    assert guard.filter(spoiled) is True                                      # an exc_info that cannot be rendered
    cached = logging.LogRecord("urllib3.connectionpool", logging.DEBUG, __file__, 1, "x", None, None)
    cached.exc_text = f"RuntimeError: Max retries exceeded with url: /bot{TOKEN}/sendMessage"   # formatted beforehand
    assert guard.filter(cached) is True
    assert cached.exc_text == "RuntimeError: Max retries exceeded with url: /bot<redacted>/sendMessage"
    both = logging.LogRecord("urllib3.connectionpool", logging.DEBUG, __file__, 1, "%s and %s", ("only one",), None)
    both.exc_text = f"RuntimeError: url /bot{TOKEN}/sendMessage"            # a message that cannot be formatted, and a secret
    assert guard.filter(both) is True
    assert_no_secret(both.exc_text)                                          # the traceback is still cleaned


def test_other_bot_tokens_in_error_text_are_redacted_too(caplog):
    caplog.set_level(logging.DEBUG)
    other = "987654:SOME-OTHER-fake_token"
    Telegram(TOKEN, CHAT, session=FakeSession(exc=OSError(f"GET /bot{other}/getMe failed"))).send("x")
    for part in ("987654", "SOME", "OTHER", "fake_token"):                 # nothing of it, hyphen and underscore included
        assert part not in all_log_text(caplog), part
    assert "bot<redacted>/getMe failed" in caplog.text


def test_a_broken_credentials_file_is_not_echoed_to_the_log(clean_env, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    (tmp_path / "telegram.json").write_text('{"token": "999:LEAKY-fake-token", "chat_id": ', encoding="utf-8")
    assert Telegram.from_env(var_dir=tmp_path).enabled() is False
    assert "LEAKY" not in all_log_text(caplog) and "999:" not in all_log_text(caplog)
    assert caplog.records, "a broken file deserves a warning"


def test_a_half_set_environment_logs_names_not_values(clean_env, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    clean_env.setenv("TELEGRAM_BOT_TOKEN", "888:HALF-set-fake-token")
    Telegram.from_env(var_dir=tmp_path)
    assert "HALF-set" not in all_log_text(caplog)
    assert "TELEGRAM_CHAT_ID" in caplog.text


# ------------------------------------------------------------------------------------------ the whole flow

def test_select_format_send_then_dedupe_on_the_next_run():
    session = FakeSession()
    tg = Telegram(TOKEN, CHAT, session=session)
    events = [ev("A:entry:d"), ev("B:stop:d", "stop", "urgent", held=True, title_ro="Stop atins: ASML.AS")]
    sent_log: list[str] = []
    for e in real_select_alerts(events, prefs(), sent_log, NOON):                  # the real defaults, end to end
        if tg.send(format_event(e, BASE)):
            sent_log.append(f"{e['id']}|{NOON.isoformat()}")
    assert [c["json"]["text"].split("\n")[0] for c in session.calls] == [
        "<b>Stop atins: ASML.AS</b>", "<b>NVDA a atins prețul de intrare (138,40)</b>"]      # urgent goes first
    assert sent_log == [f"B:stop:d|{NOON.isoformat()}", f"A:entry:d|{NOON.isoformat()}"]
    later = NOON + timedelta(minutes=15)
    assert real_select_alerts(events, prefs(), sent_log, later) == []                         # nothing is repeated
    assert real_select_alerts(events + [ev("C:entry:d")], prefs(), sent_log, later) == [ev("C:entry:d")]


def test_failed_sends_stay_out_of_the_sent_log_and_are_retried():
    session = FakeSession(FakeResponse(502, None, "bad gateway"))
    tg = Telegram(TOKEN, CHAT, session=session)
    events, sent_log = [ev("A:entry:d")], []
    for e in real_select_alerts(events, prefs(), sent_log, NOON):
        if tg.send(format_event(e, BASE)):
            sent_log.append(f"{e['id']}|{NOON.isoformat()}")
    assert sent_log == []
    assert real_select_alerts(events, prefs(), sent_log, NOON + timedelta(minutes=15)) == events
    # ...but only while the event is still news: three hours on, it is dropped instead of being sent late
    assert real_select_alerts(events, prefs(), sent_log, NOON + timedelta(hours=3)) == []


# ------------------------------------------------------------------------------------------ dedupe tie-break (Task 8 follow-up)

def test_of_two_equally_urgent_copies_a_held_one_beats_an_older_one_that_is_not_held():
    plain = ev("X:entry:d", t="2026-12-08T08:00:00Z", held=False, title_ro="older, not held")
    held = ev("X:entry:d", t="2026-12-08T09:00:00Z", held=True, title_ro="newer, held")
    assert select_alerts([plain, held], prefs(), [], NOON) == [held]
    assert select_alerts([held, plain], prefs(), [], NOON) == [held]


def test_a_held_stop_beats_an_older_urgent_copy_that_says_it_is_not_held():
    other = ev("S:stop:d", "stop", "urgent", held=False, t="2026-12-08T08:00:00Z", title_ro="not held")
    stop = ev("S:stop:d", "stop", "urgent", t="2026-12-08T09:00:00Z", title_ro="held stop")     # no flag: counts as held
    assert select_alerts([other, stop], prefs(), [], NOON) == [stop]
    assert select_alerts([other, stop], prefs(), [], at_local(3)) == [stop]                      # and it alone passes at night


def test_the_rank_still_comes_before_the_held_flag_and_the_delivery_order_is_unchanged():
    mild_held = ev("X:entry:d", severity="important", held=True, t="2026-12-08T08:00:00Z", title_ro="mild, held")
    sharp = ev("X:entry:d", severity="urgent", held=False, t="2026-12-08T09:30:00Z", title_ro="sharp")
    assert select_alerts([mild_held, sharp], prefs(), [], NOON) == [sharp]                       # rank first
    older = ev("a", t="2026-12-08T07:00:00Z", held=False)
    newer_held = ev("b", t="2026-12-08T09:00:00Z", held=True)
    assert [e["id"] for e in select_alerts([newer_held, older], prefs(), [], NOON)] == ["a", "b"]   # still oldest first
