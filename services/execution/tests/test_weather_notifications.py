"""Storms, official warnings and the morning outlook (docs/WEATHER.md)."""
import json
import re
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from services.execution import weather as w

H = 3600
NOW = 1_800_000_000 - (1_800_000_000 % H) + 600  # ten past an hour
OFFSET = -6 * H

AZ_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "nws_alerts_az_2026-12-02.json"
AZ_NOW = datetime(2026, 12, 2, 15, 0, tzinfo=ZoneInfo("America/Phoenix")).timestamp()
AZ_OFFSET = -7 * H


def az_alerts():
    return w.parse_nws_alerts(json.loads(AZ_FIXTURE.read_text()))



def hour(i, **kw):
    """Forecast hour ``i`` hours from the current one."""
    base = {"ts": NOW - 600 + i * H, "temp": 50.0, "precip_prob": 5.0, "precip": 0.0, "snow": 0.0,
            "icon": "clear", "label": "Clear", "gust": 10.0, "code": 0}
    return {**base, **kw}


def forecast(hours, units="imperial", daily=None):
    u = {"imperial": {"temp": "°F", "wind": "mph", "precip": "in", "snow": "in"},
         "metric": {"temp": "°C", "wind": "km/h", "precip": "mm", "snow": "cm"}}[units]
    return {"units": {"system": units, **u}, "utc_offset_seconds": OFFSET, "hourly": hours,
            "daily": daily or [], "current": {"temp": hours[0]["temp"] if hours else None}}


def storm_forecast(first=3):
    hours = [hour(i) for i in range(10)]
    hours[first] = hour(first, code=95, icon="storm", label="Thunderstorm", gust=35, precip=0.05,
                        precip_prob=80)
    hours[first + 1] = hour(first + 1, code=95, icon="storm", label="Thunderstorm", gust=30, precip=0.04,
                            precip_prob=70)
    return forecast(hours)


# --- built-in events --------------------------------------------------------


def test_event_detection_covers_every_built_in_kind():
    storm = w.detect_events(storm_forecast(), NOW)
    assert [e["kind"] for e in storm] == ["thunderstorm"]
    assert storm[0]["title"].startswith("Thunderstorms likely")
    assert "Gusts to 35 mph" in storm[0]["body"]

    rain = [hour(i) for i in range(6)]
    rain[2] = hour(2, precip=0.35, precip_prob=90, icon="rain", label="Heavy rain")
    assert "heavy_rain" in [e["kind"] for e in w.detect_events(forecast(rain), NOW)]

    snow = [hour(i) for i in range(8)]
    snow[2] = hour(2, snow=0.6, icon="snow", label="Snow")
    assert "snow" in [e["kind"] for e in w.detect_events(forecast(snow), NOW)]

    freezing = [hour(i) for i in range(5)]
    freezing[1] = hour(1, code=66, icon="sleet", label="Freezing rain", precip=0.1)
    assert "freezing_rain" in [e["kind"] for e in w.detect_events(forecast(freezing), NOW)]

    windy = [hour(i) for i in range(5)]
    windy[1] = hour(1, gust=55)
    wind = [e for e in w.detect_events(forecast(windy), NOW) if e["kind"] == "wind"]
    assert wind and "55 mph" in wind[0]["body"]

    hot = [hour(i) for i in range(5)]
    hot[1] = hour(1, temp=101)
    assert "heat" in [e["kind"] for e in w.detect_events(forecast(hot), NOW)]

    cold = [hour(i) for i in range(5)]
    cold[1] = hour(1, temp=-5)
    assert "cold" in [e["kind"] for e in w.detect_events(forecast(cold), NOW)]

    dropping = [hour(0, temp=80)] + [hour(i, temp=50) for i in range(1, 6)]
    drop = [e for e in w.detect_events(forecast(dropping), NOW) if e["kind"] == "temperature_drop"]
    assert drop and drop[0]["title"] == "Turning much colder" and "30°F" in drop[0]["body"]


def test_a_daily_rain_total_announces_even_without_an_hour_over_the_rate():
    hours = [hour(i, precip=0.1, precip_prob=60, icon="rain", label="Rain") for i in range(4)]
    day = {"ts": NOW - (NOW % 86400), "precip": 1.4}
    assert "heavy_rain" in [e["kind"] for e in w.detect_events(forecast(hours, daily=[day]), NOW)]


def test_events_are_announced_once_shift_once_and_clear_once():
    event = w.detect_events(storm_forecast(), NOW)[0]
    notes, state = w.evaluate_events([event], NOW)
    assert len(notes) == 1
    assert notes[0]["category"] == "weather" and notes[0]["kind"] == "weather_event"
    assert notes[0]["data"]["link"]["href"] == "/weather?day=today"

    quiet, state = w.evaluate_events([event], NOW + H, state)
    assert quiet == []

    moved = {**event, "start": event["start"] + 3 * H, "end": event["end"] + 3 * H,
             "title": "Thunderstorms likely 7 AM"}
    changed, state = w.evaluate_events([moved], NOW + 2 * H, state)
    assert len(changed) == 1 and changed[0]["title"].startswith("Update:")
    assert changed[0]["tag"] == "weather:event:thunderstorm"

    cleared, state = w.evaluate_events([], NOW + 2 * H, state)
    assert len(cleared) == 1 and cleared[0]["title"] == "All clear: Thunderstorms"
    assert cleared[0]["priority"] == 2

    assert w.evaluate_events([], NOW + 2 * H, state)[0] == []  # one all-clear only
    assert w.evaluate_events([], moved["end"] + 1, state)[1] == {}


def test_event_state_survives_a_restart_and_a_gap():
    event = w.detect_events(storm_forecast(), NOW)[0]
    _notes, state = w.evaluate_events([event], NOW)
    restored = {kind: dict(value) for kind, value in state.items()}
    assert w.evaluate_events([event], NOW + 2 * H, restored)[0] == []


# --- official warnings ------------------------------------------------------


def nws_fixture():
    return {"features": [
        {"properties": {"id": "urn:tornado", "event": "Tornado Warning", "severity": "Extreme",
                        "urgency": "Immediate", "headline": "Tornado Warning until 5 PM",
                        "description": "Take shelter now.", "areaDesc": "Davidson",
                        "onset": "2026-01-01T15:00:00-06:00", "ends": "2026-01-01T17:00:00-06:00"}},
        {"properties": {"id": "urn:flood", "event": "Flood Watch", "severity": "Moderate",
                        "headline": "Flood Watch through morning", "areaDesc": "Davidson"}},
        {"properties": {"id": "urn:frost", "event": "Frost Advisory", "severity": "Minor",
                        "headline": "Frost Advisory overnight", "areaDesc": "Davidson"}},
    ]}


def test_nws_alerts_map_severity_and_minor_is_digest_only():
    alerts = w.parse_nws_alerts(nws_fixture())
    assert [a["event"] for a in alerts] == ["Tornado Warning", "Flood Watch", "Frost Advisory"]
    assert [a["priority"] for a in alerts] == [5, 3, 2]
    notes, state = w.alert_updates(alerts, NOW, offset=OFFSET)
    assert [n["data"]["alert"] for n in notes] == ["urn:tornado", "urn:flood"]
    assert all("Tornado Warning" in n["title"] or "Flood Watch" in n["title"] for n in notes)
    assert notes[0]["priority"] == 5 and notes[1]["priority"] == 3
    assert notes[0]["category"] == "weather_warning"
    assert notes[0]["data"]["link"]["href"] == "/weather?alert=urn%3Atornado"
    assert len(notes[0]["body"]) <= 300
    assert "..." not in notes[0]["body"]
    assert state["urn:frost"]["announced"] is False


def test_an_alert_upgrades_and_ends_once():
    alerts = w.parse_nws_alerts(nws_fixture())
    notes, state = w.alert_updates(alerts, NOW, offset=OFFSET)
    assert len(notes) == 2

    again, state = w.alert_updates(alerts, NOW + 60, state, offset=OFFSET)
    assert again == []

    upgraded = [dict(a) for a in alerts]
    upgraded[1] = {**upgraded[1], "severity": "Severe", "rank": 3, "priority": 4,
                   "headline": "Flood Warning now"}
    notes, state = w.alert_updates(upgraded, NOW + 120, state, offset=OFFSET)
    assert len(notes) == 1 and notes[0]["title"].startswith("Update: Flood Watch")
    assert notes[0]["priority"] == 4

    remaining = [upgraded[1]]
    ended, state = w.alert_updates(remaining, NOW + 180, state, offset=OFFSET)
    assert [n["title"] for n in ended] == ["Tornado Warning ended"]
    assert ended[0]["priority"] == 2
    assert "urn:tornado" not in state


def test_a_cancelled_alert_is_an_ended_note():
    alerts = w.parse_nws_alerts(nws_fixture())
    _notes, state = w.alert_updates(alerts, NOW, offset=OFFSET)
    cancelled = {**alerts[0], "cancelled": True}
    notes, state = w.alert_updates([cancelled], NOW + 60, state, offset=OFFSET, cancel_missing=False)
    assert [n["title"] for n in notes] == ["Tornado Warning ended"]
    assert "urn:tornado" not in state


async def test_an_extreme_warning_goes_out_in_quiet_hours_and_the_rest_wait(monkeypatch):
    from services.common import household_tz, notify

    store = FakeRedis()
    sent = []

    async def fake_r():
        return store

    async def no_forecast(*_args, **_kwargs):
        return None

    async def family():
        return ["alex"]

    async def prefs(_user):
        return {"notifications": {"warnings": True}}

    async def send_many(users, make):
        for user in users:
            sent.append(make(user))
        return len(users)

    monkeypatch.setattr(w, "_r", fake_r)
    monkeypatch.setattr(w, "home_forecast", no_forecast)
    monkeypatch.setattr(w, "person_prefs", prefs)
    monkeypatch.setattr(notify, "family", family)
    monkeypatch.setattr(notify, "send_many", send_many)
    monkeypatch.setattr(household_tz, "zoneinfo", lambda: ZoneInfo("UTC"))
    alerts = w.parse_nws_alerts(nws_fixture())

    night = datetime(2026, 1, 1, 23, 0, tzinfo=ZoneInfo("UTC")).timestamp()
    assert await w.check_alerts(night, alerts) == 1
    assert [n["data"]["alert"] for n in sent] == ["urn:tornado"]

    noon = datetime(2026, 1, 2, 12, 0, tzinfo=ZoneInfo("UTC")).timestamp()
    assert await w.check_alerts(noon, alerts) == 1
    assert [n["data"]["alert"] for n in sent] == ["urn:tornado", "urn:flood"]


def test_quiet_hours_hold_everything_but_an_extreme_warning():
    zone = ZoneInfo("America/Chicago")
    night = datetime(2026, 1, 1, 23, 0, tzinfo=zone).timestamp()
    noon = datetime(2026, 1, 1, 12, 0, tzinfo=zone).timestamp()
    alerts = w.parse_nws_alerts(nws_fixture())
    assert w.in_quiet_hours(night, zone) and not w.in_quiet_hours(noon, zone)
    assert [a["event"] for a in w.visible_alerts(alerts, night, zone)] == ["Tornado Warning"]
    assert len(w.visible_alerts(alerts, noon, zone)) == 3


def test_special_weather_statement_narrative_has_plain_hazard_summary():
    raw = {"features": [{"properties": {
        "id": "urn:sws", "event": "Special Weather Statement", "severity": "Minor",
        "headline": "Special Weather Statement issued December 2 at 1:35PM MST by NWS Phoenix AZ",
        "description": (
            "At 133 PM MST, Doppler radar was tracking a strong thunderstorm near "
            "Glendale... moving northeast at 20 mph. Wind gusts up to 40 mph and pea size hail "
            "are possible with this storm."
        ),
        "instruction": "If outdoors, consider seeking shelter inside a building.",
        "areaDesc": "Maricopa, AZ; Pinal, AZ",
        "ends": "2026-12-02T21:00:00Z",
    }}]}
    alerts = w.parse_nws_alerts(raw)
    notes, state = w.alert_updates(alerts, NOW, offset=0)
    assert notes == []
    assert state["urn:sws"]["announced"] is False

    # Minor is held for outlook, but the formatting itself must be useful when surfaced.
    shaped = w._alert_note(alerts[0], "new", 0, NOW)
    assert "Special Weather Statement" in shaped["title"]
    assert "40 mph" in shaped["title"] or "40 mph" in shaped["body"]
    assert "Glendale" in shaped["title"] or "Glendale" in shaped["body"]
    assert "..." not in shaped["title"]
    assert "..." not in shaped["body"]
    assert len(shaped["body"]) <= 300
    assert "seeking shelter" in shaped["body"].lower()
    assert shaped["data"]["link"]["href"] == "/weather?alert=urn%3Asws"


def test_severe_thunderstorm_warning_uses_what_where_when_impacts():
    raw = {"features": [{"properties": {
        "id": "urn:svr", "event": "Severe Thunderstorm Warning", "severity": "Severe",
        "headline": "Severe Thunderstorm Warning issued by NWS",
        "description": (
            "* WHAT...60 mph wind gusts and quarter size hail.\n\n"
            "* WHERE...Maricopa County in south central Arizona.\n\n"
            "* WHEN...Until 245 PM MST.\n\n"
            "* IMPACTS...Hail damage to vehicles is expected. Expect wind damage to roofs and trees."
        ),
        "instruction": "For your protection move to an interior room on the lowest floor of a building.",
        "areaDesc": "Maricopa, AZ",
        "ends": "2026-12-02T21:45:00Z",
    }}]}
    alert = w.parse_nws_alerts(raw)[0]
    note = w._alert_note(alert, "new", 0, NOW)
    assert "Severe Thunderstorm Warning" in note["title"]
    assert "60 mph" in note["title"] or "60 mph" in note["body"]
    assert "Maricopa" in note["title"] or "Maricopa" in note["body"]
    assert "What:" in note["body"]
    assert "Where:" in note["body"]
    assert "Impacts:" in note["body"]
    assert "interior room" in note["body"].lower()
    assert "..." not in note["body"]
    assert len(note["body"]) <= 300
    assert note["data"]["link"]["href"] == "/weather?alert=urn%3Asvr"


def test_flood_watch_and_no_description_alerts_are_readable():
    flood = w.parse_nws_alerts({"features": [{"properties": {
        "id": "urn:flood2", "event": "Flood Watch", "severity": "Moderate",
        "headline": "Flood Watch from this evening through Thursday morning",
        "description": (
            "* WHAT...Flooding caused by excessive rainfall is possible.\n"
            "* WHERE...Portions of central Arizona.\n"
            "* WHEN...From this evening through Thursday morning.\n"
            "* IMPACTS...Low-water crossings may become flooded."
        ),
        "instruction": "You should monitor later forecasts and be alert for possible Flood Warnings.",
        "areaDesc": "Gila, AZ",
        "ends": "2026-12-04T12:00:00Z",
    }}]})[0]
    flood_note = w._alert_note(flood, "new", 0, NOW)
    assert "Flood Watch" in flood_note["title"]
    assert "Flooding" in flood_note["body"] or "flooding" in flood_note["body"].lower()
    assert "..." not in flood_note["body"]
    assert len(flood_note["body"]) <= 300
    assert flood_note["data"]["link"]["href"] == "/weather?alert=urn%3Aflood2"

    empty = w.parse_nws_alerts({"features": [{"properties": {
        "id": "urn:empty", "event": "Dust Advisory", "severity": "Moderate",
        "headline": "", "description": "", "instruction": "", "areaDesc": "Pinal, AZ",
    }}]})[0]
    empty_note = w._alert_note(empty, "new", 0, NOW)
    assert "Dust Advisory" in empty_note["title"]
    assert empty_note["body"]
    assert "..." not in empty_note["body"]
    assert len(empty_note["body"]) <= 300
    assert empty_note["data"]["link"]["href"] == "/weather?alert=urn%3Aempty"


def test_alert_upgrade_and_end_notes_use_same_treatment():
    raw = {"features": [{"properties": {
        "id": "urn:svr2", "event": "Severe Thunderstorm Warning", "severity": "Severe",
        "description": "* WHAT...60 mph wind gusts.\n* WHERE...Phoenix.\n* WHEN...Until 3 PM.\n* IMPACTS...Tree damage.",
        "instruction": "Move indoors.",
        "areaDesc": "Maricopa, AZ",
        "ends": "2026-12-02T22:00:00Z",
    }}]}
    alert = w.parse_nws_alerts(raw)[0]
    update = w._alert_note(alert, "update", 0, NOW)
    ended = w._alert_note(alert, "cancel", 0, NOW)
    assert update["title"].startswith("Update:")
    assert "60 mph" in update["body"] or "What:" in update["body"]
    assert "..." not in update["body"]
    assert len(update["body"]) <= 300
    assert ended["title"] == "Severe Thunderstorm Warning ended"
    assert ended["body"] == "Severe Thunderstorm Warning has ended."
    assert ended["data"]["link"]["href"] == "/weather?alert=urn%3Asvr2"


def test_real_yavapai_gauge_flood_warning_reads_cleanly():
    alert = az_alerts()[0]
    note = w._alert_note(alert, "new", AZ_OFFSET, AZ_NOW)
    assert note["title"] == "Flash Flood Warning for Yavapai County"
    assert note["body"] == (
        "At 2:56 PM, A gauge on Sycamore Creek near Dugas (SNDA3) has reported a peak "
        "around 8.23 feet and has started to decrease over the past 45 minutes, but remains "
        "elevated and will be slow to decrease. Until 4:15 PM. Source: NWS Flagstaff AZ."
    )


def test_real_gila_flood_warning_reads_cleanly():
    alert = az_alerts()[1]
    note = w._alert_note(alert, "new", AZ_OFFSET, AZ_NOW)
    assert note["title"] == "Flash Flood Warning for Gila County, Maricopa County and 1 more"
    assert note["body"] == (
        "At 2:52 PM, Doppler radar indicated thunderstorms producing heavy rain across the "
        "warned area. Between 1 and 2 inches of rain have fallen. Turn around, don't drown when "
        "encountering flooded roads. Most flood deaths occur in vehicles. Flooding is occurring "
        "or is imminent. Until 6:45 PM."
    )


def test_real_maricopa_flood_warning_reads_cleanly():
    alert = az_alerts()[2]
    note = w._alert_note(alert, "new", AZ_OFFSET, AZ_NOW)
    assert note["title"] == "Flood Warning for Maricopa County"
    assert note["body"] == (
        "What: Small stream flooding caused by excessive rainfall is expected. Where: Maricopa "
        "County. Impacts: Flooding of rivers, creeks, streams, and other low-lying and "
        "flood-prone locations is imminent or occurring. Turn around, don't drown when "
        "encountering flooded roads. Until 6:15 PM."
    )


def test_real_agua_fria_flood_warning_reads_cleanly():
    alert = az_alerts()[3]
    note = w._alert_note(alert, "new", AZ_OFFSET, AZ_NOW)
    assert note["title"] == "Flash Flood Warning for Yavapai County"
    assert note["body"] == (
        "At 2:21 PM, a river gauge on the Agua Fria River at Old Black Canyon Highway (AFBA3) "
        "has shown a rise of over 3 feet in the past hour from heavy rain over the Agua Fria "
        "River. Turn Around, Don't Drown! Avoid driving across the Squaw Valley Road low "
        "water crossing in Black Canyon City. Until 4:00 PM."
    )


def test_real_flood_watch_reads_cleanly():
    alert = az_alerts()[4]
    note = w._alert_note(alert, "new", AZ_OFFSET, AZ_NOW)
    assert note["title"] == "Flood Watch for Cave Creek/New River, New River Mesa and 9 more"
    assert note["body"] == (
        "What: Flooding caused by excessive rainfall continues to be possible. Where: Cave "
        "Creek/New River, New River Mesa and 9 more. Impacts: Excessive runoff may result in "
        "flooding of rivers, creeks, streams, and other low-lying and flood-prone locations. "
        "Until 5:00 PM. Source: NWS Phoenix AZ."
    )


def test_nws_alert_bodies_have_plain_clock_times():
    for alert in az_alerts():
        for change in ("new", "update"):
            body = w._alert_note(alert, change, AZ_OFFSET, AZ_NOW)["body"]
            assert not re.search(r"\b\d{3,4}\s*(?:AM|PM)\b", body, re.I), body


# --- the morning outlook ----------------------------------------------------


def outlook_forecast():
    zone = ZoneInfo("Etc/GMT+6")
    local_now = datetime.fromtimestamp(NOW, tz=zone)
    day_ts = datetime(local_now.year, local_now.month, local_now.day, tzinfo=zone).timestamp()
    hours = []
    for i in range(24):
        ts = NOW - 600 + i * H
        clock_hour = (datetime.fromtimestamp(ts, tz=zone).hour)
        label = "Clear"
        if clock_hour >= 18:
            label = "Rain"
        elif clock_hour >= 12:
            label = "Partly cloudy"
        hours.append(hour(i, label=label, precip_prob=70 if label == "Rain" else 5,
                          precip=0.05 if label == "Rain" else 0.0, gust=12))
    day = {"ts": day_ts, "date": "2026-01-01", "high": 72.0, "low": 55.0,
           "label": "Sunny", "gust": 12.0, "uv_max": 6.0, "sunrise": "2026-01-01T06:42",
           "sunset": "2026-01-01T17:12", "hints": ["Bring a jacket tonight."]}
    return forecast(hours, daily=[day])


def test_the_outlook_has_a_short_title_and_the_full_day_in_the_body():
    alerts = w.parse_nws_alerts(nws_fixture())[:1]
    title, body = w.outlook_text(outlook_forecast(), NOW, alerts)
    assert title.startswith("Today: 72°F and sunny")
    assert "rain after" in title
    for text in ("High 72°F, low 55°F.", "Morning", "afternoon", "evening", "Rain after",
                 "Wind 12 mph", "UV 6", "Sunrise 6:42 AM", "sunset 5:12 PM",
                 "Warnings: Tornado Warning", "Bring a jacket tonight."):
        assert text in body


def test_the_outlook_is_once_a_day_at_the_chosen_time_even_after_a_restart():
    local = datetime(2026, 1, 1, 6, 45)
    prefs = {"notifications": {"outlook": True}, "outlook_time": "06:30"}
    assert w.outlook_due(prefs, local) is True
    assert w.outlook_due(prefs, local, "2026-01-01") is False
    assert w.outlook_due(prefs, datetime(2026, 1, 1, 6, 0)) is False
    assert w.outlook_due(prefs, datetime(2026, 1, 1, 13, 0)) is False
    assert w.outlook_due({"notifications": {"outlook": False}}, local) is False
    assert w.outlook_due({"outlook_time": "11:30"}, datetime(2026, 1, 1, 11, 45)) is True


class FakeRedis:
    def __init__(self):
        self.hashes: dict[str, dict[str, str]] = {}

    async def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    async def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = value

    async def hdel(self, key, field):
        self.hashes.get(key, {}).pop(field, None)


async def test_the_outlook_goes_out_once_a_day_even_after_a_restart(monkeypatch):
    from services.common import household_tz, notify

    store = FakeRedis()

    async def fake_r():
        return store

    async def family():
        return ["alex"]

    async def prefs(_user):
        return {"notifications": {"outlook": True}, "outlook_time": "06:30"}

    sent = []

    async def send(payload):
        sent.append(payload)
        return True

    monkeypatch.setattr(w, "_r", fake_r)
    monkeypatch.setattr(w, "person_prefs", prefs)
    monkeypatch.setattr(notify, "family", family)
    monkeypatch.setattr(notify, "send", send)
    monkeypatch.setattr(household_tz, "zoneinfo", lambda: ZoneInfo("UTC"))
    now = datetime(2026, 1, 1, 6, 45, tzinfo=ZoneInfo("UTC")).timestamp()
    forecast = outlook_forecast()
    assert await w.check_outlook(now, forecast) == 1
    assert sent[0]["category"] == "weather" and sent[0]["data"]["link"]["href"] == "/weather?day=today"
    # A restart reads the same store and still sends nothing that day.
    assert await w.check_outlook(now + 60, forecast) == 0
    assert len(sent) == 1
    # The next morning is a new date.
    assert await w.check_outlook(now + 86400, forecast) == 1


async def test_person_opt_outs_are_honoured(monkeypatch):
    saved = {
        "alex": {"notifications": {"storms": False, "warnings": True}},
        "sam": {"notifications": {"storms": True, "warnings": False}},
    }

    async def prefs(user):
        return saved[user]

    monkeypatch.setattr(w, "person_prefs", prefs)
    assert await w._opted_in(["alex", "sam"], "storms") == ["sam"]
    assert await w._opted_in(["alex", "sam"], "warnings") == ["alex"]
    assert await w._opted_in([], "storms") == []


def test_every_weather_notice_opens_the_weather_page():
    event = w.detect_events(storm_forecast(), NOW)[0]
    event_note = w.evaluate_events([event], NOW)[0][0]
    alert_note = w.alert_updates(w.parse_nws_alerts(nws_fixture()), NOW, offset=OFFSET)[0][0]
    title, body = w.outlook_text(outlook_forecast(), NOW)
    assert event_note["data"]["link"]["route"] == "weather"
    assert alert_note["data"]["link"]["route"] == "weather"
    assert "rain after" in title or body

# --- regression: duplicate / flapping weather notifications ------------------


def test_nws_multi_segment_freeze_watch_coalesces_to_one_notice():
    def seg(n, *, ends):
        return {"properties": {
            "id": f"urn:oid:2.49.0.1.840.0.TESTHASH.008.{n}",
            "event": "Freeze Watch",
            "severity": "Severe",
            "headline": "Freeze Watch",
            "description": "Sub-freezing temperatures possible.",
            "areaDesc": "Example County",
            "onset": "2026-01-01T00:00:00Z",
            "ends": ends,
            "messageType": "Alert",
            "status": "Actual",
        }}

    raw = {"features": [seg(1, ends="2026-01-01T12:00:00Z"),
                        seg(2, ends="2026-01-02T12:00:00Z"),
                        seg(3, ends="2026-01-03T12:00:00Z")]}
    alerts = w.parse_nws_alerts(raw)
    # Coalesced into one logical alert spanning min(onset)..max(ends).
    assert len(alerts) == 1
    assert alerts[0]["event"] == "Freeze Watch"
    assert alerts[0]["ends"] == w._iso_ts("2026-01-03T12:00:00Z")
    assert set(alerts[0]["ids"]) == {
        "urn:oid:2.49.0.1.840.0.TESTHASH.008.1",
        "urn:oid:2.49.0.1.840.0.TESTHASH.008.2",
        "urn:oid:2.49.0.1.840.0.TESTHASH.008.3",
    }

    notes, state = w.alert_updates(alerts, NOW, offset=OFFSET)
    assert len(notes) == 1
    assert notes[0]["kind"] == "weather_alert"
    assert "Freeze Watch" in notes[0]["title"]

    # Same segments again: no duplicate.
    again, state = w.alert_updates(alerts, NOW + 600, state, offset=OFFSET)
    assert again == []

    # All segments clear -> exactly one ended notification.
    ended, state = w.alert_updates([], NOW + 1200, state, offset=OFFSET)
    assert len(ended) == 1
    assert ended[0]["title"] == "Freeze Watch ended"
    assert state == {}


def test_nws_update_reference_no_duplicate_or_false_end():
    old = {"features": [{"properties": {
        "id": "urn:oid:2.49.0.1.840.0.OLDHASH.001.1",
        "event": "Winter Storm Warning",
        "severity": "Severe",
        "headline": "Winter Storm Warning",
        "description": "Heavy snow expected.",
        "instruction": "Avoid travel.",
        "areaDesc": "Example County",
        "onset": "2026-01-01T00:00:00Z",
        "ends": "2026-01-01T12:00:00Z",
        "messageType": "Alert",
        "status": "Actual",
    }}]}
    new_same = {"features": [{"properties": {
        "id": "urn:oid:2.49.0.1.840.0.NEWHASH.001.1",
        "event": "Winter Storm Warning",
        "severity": "Severe",
        "headline": "Winter Storm Warning",
        "description": "Heavy snow expected.",
        "instruction": "Avoid travel.",
        "areaDesc": "Example County",
        "onset": "2026-01-01T00:00:00Z",
        "ends": "2026-01-01T14:00:00Z",
        "messageType": "Update",
        "status": "Actual",
        "references": [{"identifier": "urn:oid:2.49.0.1.840.0.OLDHASH.001.1",
                        "@id": "https://api.weather.gov/alerts/urn:oid:2.49.0.1.840.0.OLDHASH.001.1",
                        "sender": "w-nws.webmaster@noaa.gov",
                        "sent": "2026-01-01T00:00:00Z"}],
    }}]}
    alerts_old = w.parse_nws_alerts(old)
    notes, state = w.alert_updates(alerts_old, NOW, offset=OFFSET)
    assert len(notes) == 1
    assert notes[0]["title"].startswith("Winter Storm Warning")

    # Same severity refresh with new URN referencing old: no new, no false ended.
    alerts_new = w.parse_nws_alerts(new_same)
    notes2, state2 = w.alert_updates(alerts_new, NOW + 600, state, offset=OFFSET)
    assert notes2 == []
    # Old key migrated/covered; no stale duplicate state entries.
    assert len(state2) == 1

    # Severity upgrade on another update -> exactly one update notice.
    upgraded = {"features": [{"properties": {
        **new_same["features"][0]["properties"],
        "id": "urn:oid:2.49.0.1.840.0.NEWERHASH.001.1",
        "severity": "Extreme",
        "messageType": "Update",
        "references": [{"identifier": "urn:oid:2.49.0.1.840.0.NEWHASH.001.1"}],
    }}]}
    notes3, state3 = w.alert_updates(w.parse_nws_alerts(upgraded), NOW + 1200, state2, offset=OFFSET)
    assert len(notes3) == 1
    assert notes3[0]["title"].startswith("Update:")
    assert "extreme" in notes3[0]["body"].lower()
    assert len(state3) == 1


def test_temperature_drop_does_not_spam_updates_across_advancing_hours():
    # Same cold-front episode: warm now, drops to 55F around hour 6 and stays
    # cold through hour 9. As "now" advances, the detection window slides but
    # this is the same episode (no 3-hourly update spam / no flapping).
    hours = [hour(i, temp=80) for i in range(6)] + [hour(i, temp=55) for i in range(6, 10)] + [hour(i, temp=60) for i in range(10, 14)]
    fc = forecast(hours)

    notes, state = w.evaluate_events(w.detect_events(fc, NOW), NOW)
    drops = [n for n in notes if n["data"]["event"] == "temperature_drop"]
    assert len(drops) == 1
    assert drops[0]["title"] == "Turning much colder"

    all_notes = []
    for step in range(1, 6):
        t = NOW + step * H
        notes_step, state = w.evaluate_events(w.detect_events(fc, t), t, state)
        all_notes.extend(notes_step)

    assert not any(n["data"]["event"] == "temperature_drop" for n in all_notes)
    assert not any("Update:" in n.get("title", "") for n in all_notes)
    assert not any("All clear" in n.get("title", "") for n in all_notes)
