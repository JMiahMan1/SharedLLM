"""Custom weather rules: every trigger, conditions, messages, people and actions.

docs/WEATHER.md, "Weather reminders" and "Weather rules and actions".
"""
import json
from datetime import UTC, datetime, timedelta

import pytest

from services.execution import weather as w
from services.execution import weather_bus as b

H = 3600
NOW = 1_800_000_000 - (1_800_000_000 % H) + 600
OFFSET = -6 * H


def hour(i, **kw):
    base = {"ts": NOW - 600 + i * H, "temp": 50.0, "precip_prob": 5.0, "precip": 0.0, "snow": 0.0,
            "icon": "clear", "label": "Clear", "gust": 10.0, "code": 0}
    return {**base, **kw}


def forecast(hours, units="imperial"):
    u = {"imperial": {"temp": "°F", "wind": "mph", "precip": "in"},
         "metric": {"temp": "°C", "wind": "km/h", "precip": "mm"}}[units]
    return {"units": {"system": units, **u}, "utc_offset_seconds": OFFSET, "hourly": hours,
            "daily": [], "current": {"temp": hours[0]["temp"] if hours else None}}


def rule(**kw):
    return w.parse_rules(json.dumps([{"id": "hay", "kind": "rain", "title": "Cover the hay", **kw}]))[0]


# --- the old rules keep working --------------------------------------------


def test_old_rules_parse_and_fire_unchanged():
    old = w.parse_rules(json.dumps([{"id": "hay", "kind": "rain", "title": "Cover the hay",
                                     "people": ["alex"], "threshold": 50}]))[0]
    assert old["people"] == ["alex"] and old["roles"] == [] and old["lead_time"] is None
    assert old["actions"] == [] and old["conditions"] is None and old["acknowledge"] is False
    note, state = w.evaluate(old, forecast([hour(2, precip_prob=80)]), NOW)
    assert note["title"] == "Cover the hay"
    assert note["body"].startswith("Rain likely from ")
    assert note["priority"] == 3
    # No follow-up, no extra state: exactly the keys the old rules had.
    assert set(state) == {"last_hit_ts", "notified_for"}


# --- every trigger ---------------------------------------------------------


@pytest.mark.parametrize("kind,hours,body", [
    ("thunderstorm", [hour(1, code=95, icon="storm")], "Thunderstorms likely"),
    ("heavy_rain", [hour(1, precip=0.5, icon="rain")], "Heavy rain from"),
    ("freezing_rain", [hour(1, code=56, precip=0.2, icon="sleet")], "Freezing rain from"),
    ("cold", [hour(1, temp=5)], "Down to 5°F"),
    ("temperature_drop", [hour(0, temp=60), hour(3, temp=35)], "Down 25°F"),
])
def test_each_new_kind_fires(kind, hours, body):
    r = w.parse_rules(json.dumps([{"id": "x", "kind": kind}]))[0]
    note, _ = w.evaluate(r, forecast(hours), NOW)
    assert note is not None and note["kind"] == f"weather_{kind}"
    assert body in note["body"]


def test_heavy_rain_also_counts_a_very_wet_day():
    r = w.parse_rules(json.dumps([{"id": "x", "kind": "heavy_rain"}]))[0]
    fc = forecast([hour(i, precip=0.05, icon="rain") for i in range(8)])
    fc["daily"] = [{"precip": 1.2}]
    assert w.evaluate(r, fc, NOW)[0] is not None


def test_official_warning_rules_filter_by_event_type_and_severity():
    alert = {"id": "nws-1", "event": "Tornado Warning", "severity": "Severe", "rank": 3,
             "priority": 4, "headline": "Take cover now", "ends": NOW + 3600, "cancelled": False}
    minor = {**alert, "id": "nws-2", "event": "Flood Advisory", "severity": "Minor", "rank": 1, "priority": 2}
    flood = {**alert, "id": "nws-3", "event": "Flood Warning", "severity": "Moderate", "rank": 2, "priority": 3}
    r = w.parse_rules(json.dumps([{"id": "tw", "kind": "warning", "title": "Take cover",
                                   "warning_event": "Tornado", "warning_severity": "Severe"}]))[0]
    note, state = w.evaluate(r, forecast([hour(0)]), NOW, alerts=[minor, flood, alert])
    assert note is not None
    assert note["title"] == "Take cover"
    assert note["data"]["alert"] == "nws-1"
    # Same alert does not fire again; a different matching alert does.
    again, state2 = w.evaluate(r, forecast([hour(0)]), NOW + 60, state, alerts=[alert])
    assert again is None
    new_alert = {**alert, "id": "nws-4", "onset": NOW + 120}
    fired, _ = w.evaluate(r, forecast([hour(0)]), NOW + 120, state2, alerts=[alert, new_alert])
    assert fired is not None and fired["data"]["alert"] == "nws-4"


# --- combined conditions ---------------------------------------------------


def test_combined_conditions_all_any_and_none():
    windy_wet = w.parse_rules(json.dumps([{
        "id": "garage", "kind": "combined", "title": "Close the garage",
        "conditions": {"match": "all", "items": [
            {"field": "gust", "op": ">=", "value": 30},
            {"field": "chance", "op": ">=", "value": 60},
        ]},
    }]))[0]
    both = forecast([hour(1, gust=35, precip_prob=70, icon="rain")])
    assert w.evaluate(windy_wet, both, NOW)[0] is not None
    dry_windy = forecast([hour(1, gust=35, precip_prob=20)])
    assert w.evaluate(windy_wet, dry_windy, NOW)[0] is None

    either = {**windy_wet, "conditions": {"match": "any", "items": windy_wet["conditions"]["items"]}}
    assert w.evaluate(either, dry_windy, NOW)[0] is not None

    no_conditions = w.parse_rules(json.dumps([{"id": "c", "kind": "combined"}]))[0]
    assert w.evaluate(no_conditions, both, NOW)[0] is None


def test_conditions_narrow_an_ordinary_kind():
    r = rule(conditions={"match": "all", "items": [{"field": "gust", "op": ">=", "value": 40}]})
    assert w.evaluate(r, forecast([hour(1, precip_prob=90, gust=45)]), NOW)[0] is not None
    assert w.evaluate(r, forecast([hour(1, precip_prob=90, gust=20)]), NOW)[0] is None


def test_parse_conditions_accepts_flags_and_drops_junk():
    cond = w.parse_conditions({"match": "any", "items": [
        {"field": "thunderstorm", "op": "is", "value": True},
        {"field": "gust", "op": ">=", "value": "30"},
        {"field": "nonsense", "op": ">=", "value": 1},
        {"field": "temp", "op": "sometimes", "value": 1},
    ]})
    assert cond == {"match": "any", "items": [
        {"field": "thunderstorm", "op": "is", "value": True},
        {"field": "gust", "op": ">=", "value": 30.0},
    ]}
    assert w.conditions_match({"match": "all", "items": [{"field": "thunderstorm", "op": "is", "value": True}]},
                              {"code": 95}, "imperial")
    assert w.parse_conditions({"items": []}) is None


# --- lead time, when started, dedupe --------------------------------------


def test_lead_time_waits_until_the_event_is_close_then_dedupes():
    r = rule(hours=12, lead_time=2)
    fc = forecast([hour(i) for i in range(6)] + [hour(6, precip_prob=90)])
    assert w.evaluate(r, fc, NOW)[0] is None  # almost 6 h away
    note, state = w.evaluate(r, fc, NOW + 4 * H)
    assert note is not None
    assert w.evaluate(r, fc, NOW + 4 * H + 900, state)[0] is None  # same episode


def test_when_started_waits_for_the_first_wet_hour():
    r = rule(hours=12, when_started=True)
    later = forecast([hour(i) for i in range(2)] + [hour(2, precip_prob=90)])
    assert w.evaluate(r, later, NOW)[0] is None
    assert w.evaluate(r, later, NOW + 2 * H)[0] is not None


# --- messages --------------------------------------------------------------


def test_a_templated_note_is_the_whole_message_and_the_title_is_filled():
    r = rule(title="Cover the hay: {amount}{precip_unit}",
             note="Chance {chance}%, gusts {gust} {wind_unit} from {start_time}. Unknown {nope}.")
    fc = forecast([hour(2, precip_prob=80, precip=0.25, gust=22)])
    note, _ = w.evaluate(r, fc, NOW)
    assert note["title"].startswith("Cover the hay: 0.25in")
    assert note["body"].startswith("Chance 80%, gusts 22 mph from ")
    assert not note["body"].startswith("Rain likely")
    assert "{nope}" not in note["body"]


def test_a_note_without_placeholders_is_appended_after_the_forecast():
    r = rule(note="Tarps are in the barn.")
    note, _ = w.evaluate(r, forecast([hour(1, precip_prob=90)]), NOW)
    assert "(90% chance" in note["body"] and note["body"].endswith("Tarps are in the barn.")


# --- people ----------------------------------------------------------------


META = [
    {"username": "alex", "family_role": "father", "is_admin": True, "is_minor": False, "notifications": {}},
    {"username": "sam", "family_role": "mother", "is_admin": False, "is_minor": False, "notifications": {}},
    {"username": "kid", "family_role": "child", "is_admin": False, "is_minor": True, "notifications": {}},
    {"username": "teen", "family_role": "teen", "is_admin": False, "is_minor": True, "notifications": {}},
]


def test_roles_expand_and_named_people_join_them():
    everyone = rule()
    assert w.rule_recipients(everyone, META, ["alex", "sam", "kid", "teen"]) == ["alex", "kid", "sam", "teen"]
    parents = {**everyone, "people": [], "roles": ["parents"]}
    assert w.rule_recipients(parents, META, []) == ["alex", "sam"]
    kids = {**everyone, "people": ["sam"], "roles": ["kids"]}
    assert w.rule_recipients(kids, META, []) == ["kid", "sam", "teen"]


def test_a_personal_rule_only_ever_notifies_its_owner():
    personal = {**rule(), "people": [], "roles": ["everyone"], "_owner": "kid"}
    assert w.rule_recipients(personal, META, ["alex", "sam", "kid"]) == ["kid"]


def test_personal_rules_are_built_from_each_persons_own_list():
    meta = [dict(META[0], reminders=[{"id": "wash", "kind": "wind", "title": "Bring the washing in"}]),
            dict(META[2], reminders=[])]
    rules = w.personal_rules(meta, "imperial")
    assert len(rules) == 1
    assert rules[0]["title"] == "Bring the washing in" and rules[0]["_owner"] == "alex"
    assert rules[0]["actions"] == [] and rules[0]["id"].startswith("personal-")


# --- a round: recipients, acknowledgements, follow-ups, personal rules ----


class FakeRedis:
    def __init__(self):
        self.h: dict[str, dict] = {}
        self.stream: list[dict] = []

    async def xadd(self, name, fields, **kw):
        self.stream.append(fields)
        return f"{len(self.stream)}-0"

    async def hgetall(self, key):
        return dict(self.h.get(key, {}))

    async def hset(self, key, field, value):
        self.h.setdefault(key, {})[field] = value

    async def hget(self, key, field):
        return self.h.get(key, {}).get(field)


@pytest.fixture
def round_(monkeypatch):
    from services.common import notify

    sent, redis = [], FakeRedis()
    cfg = {w.SETTING_RULES: "[]"}
    meta = [dict(p) for p in META]

    async def settings():
        return cfg

    async def forecasts(rules, c):
        return {"home": forecast([hour(1, precip_prob=90)])}

    async def send_many(users, make, **kw):
        sent.extend(make(u) for u in users)
        return len(users)

    async def family(**kw):
        return [p["username"] for p in meta]

    async def household_meta():
        return list(meta)

    async def prefs(user):
        return {}

    async def r():
        return redis

    monkeypatch.setattr(w, "settings", settings)
    monkeypatch.setattr(w, "_forecasts_for", forecasts)
    monkeypatch.setattr(w, "_r", r)
    monkeypatch.setattr(w, "household_meta", household_meta)
    monkeypatch.setattr(w, "person_prefs", prefs)
    monkeypatch.setattr(notify, "send_many", send_many)
    monkeypatch.setattr(notify, "family", family)
    return sent, redis, cfg, meta


async def test_a_round_uses_roles_and_only_the_owner_for_personal_rules(round_):
    sent, _redis, cfg, meta = round_
    cfg[w.SETTING_RULES] = json.dumps([{"id": "yard", "kind": "rain", "title": "Check the yard",
                                        "roles": ["parents"]}])
    meta[2]["reminders"] = [{"id": "wash", "kind": "rain", "title": "Bring the washing in"}]
    assert await w.check_reminders(NOW) == 3
    assert [(n["user"], n["title"]) for n in sent] == [
        ("alex", "Check the yard"), ("sam", "Check the yard"), ("kid", "Bring the washing in")]


async def test_a_follow_up_asks_once_and_stops_when_acknowledged(round_):
    sent, redis, cfg, _meta = round_
    cfg[w.SETTING_RULES] = json.dumps([{
        "id": "hay", "kind": "rain", "title": "Cover the hay", "people": ["alex"],
        "acknowledge": True, "followup": {"hours": 1, "title": "Did you cover the hay?"},
    }])
    assert await w.check_reminders(NOW) == 1
    note = sent[0]
    assert note["actions"] == [{"label": "Acknowledge", "type": "callback", "callback": "weather_ack",
                                "params": {"rule": "hay", "episode": int(note["data"]["starts_at"])}}]
    state = json.loads(redis.h[w._RULE_STATE]["hay"])
    assert state["followup_sent"] is False and state["notified"] == ["alex"]

    # Two hours later nobody has tapped it: one follow-up, and only one.
    assert await w.check_reminders(NOW + 2 * H) == 1
    assert sent[-1]["title"] == "Did you cover the hay?"
    assert await w.check_reminders(NOW + 3 * H) == 0


async def test_acknowledging_before_the_follow_up_stops_it(round_):
    sent, redis, cfg, _meta = round_
    cfg[w.SETTING_RULES] = json.dumps([{
        "id": "hay", "kind": "rain", "title": "Cover the hay", "people": ["alex"],
        "acknowledge": True, "followup": {"hours": 1},
    }])
    await w.check_reminders(NOW)
    episode = int(sent[0]["data"]["starts_at"])
    assert await w.ack_route(w.WeatherAck(rule="hay", episode=episode, user="alex")) == {"acknowledged": True}
    assert await w.check_reminders(NOW + 2 * H) == 0
    assert sent == sent[:1]
    assert json.loads(redis.h[w._RULE_STATE]["hay"])["followup_sent"] is True


async def test_quiet_hours_holds_the_notice_until_the_morning(round_, monkeypatch):
    sent, redis, cfg, _meta = round_
    cfg[w.SETTING_RULES] = json.dumps([{"id": "hay", "kind": "rain", "title": "Cover the hay",
                                        "quiet_hours": True}])
    monkeypatch.setattr(w, "in_quiet_hours", lambda now: True)
    assert await w.check_reminders(NOW) == 0
    assert w._RULE_STATE not in redis.h and sent == []
    monkeypatch.setattr(w, "in_quiet_hours", lambda now: False)
    assert await w.check_reminders(NOW + 900) == 4
    assert sent and sent[0]["title"] == "Cover the hay"


# --- actions ---------------------------------------------------------------


async def test_a_conditional_device_action_checks_the_sensor_first(monkeypatch):
    from services import config
    from services.common import notify
    from services.execution import ha_client, hardware_router
    from services.execution import main as execution_main

    calls, told = [], []

    async def first_user():
        return {}

    def hub_pair(_user):
        return "http://hub.test", "token"

    async def get_state(url, token, entity_id, account=""):
        return {"state": "open", "attributes": {"friendly_name": "Garage door"},
                "last_updated": datetime.now(UTC).isoformat()}

    async def call_service(url, token, domain, service, entity_id="", service_data=None,
                           return_response=False, origin=None):
        calls.append({"service": f"{domain}.{service}", "entity_id": entity_id, "origin": origin})
        return {"ok": True}

    async def send_many(users, make, **kw):
        told.extend(make(u) for u in users)
        return len(users)

    monkeypatch.setattr(config, "any_home_hub", lambda: True)
    monkeypatch.setattr(hardware_router, "hub_pair", hub_pair)
    monkeypatch.setattr(execution_main, "resolve_first_user", first_user)
    monkeypatch.setattr(ha_client, "get_state", get_state)
    monkeypatch.setattr(ha_client, "call_service", call_service)
    monkeypatch.setattr(notify, "send_many", send_many)

    actions = b.parse_actions([{"type": "ha_service", "service": "cover.close_cover",
                                "entity_id": "cover.garage_door",
                                "if": {"entity_id": "cover.garage_door", "state": "open", "fresh_s": 900}}])
    event = {"rule": "garage", "title": "Close the garage", "kind": "rain", "people": ["alex"]}
    assert await b.run_actions(actions, event) == 1
    assert calls == [{"service": "cover.close_cover", "entity_id": "cover.garage_door",
                      "origin": "weather rule Close the garage"}]
    assert told == []


async def test_a_conditional_action_skips_quietly_when_the_state_is_already_right(monkeypatch):
    from services import config
    from services.common import notify
    from services.execution import ha_client, hardware_router
    from services.execution import main as execution_main

    calls, told = [], []

    async def get_state(*a, **kw):
        return {"state": "closed", "last_updated": datetime.now(UTC).isoformat()}

    async def call_service(*a, **kw):
        calls.append(a)
        return {"ok": True}

    async def send_many(users, make, **kw):
        told.extend(make(u) for u in users)
        return len(users)

    async def first_user():
        return {}

    monkeypatch.setattr(config, "any_home_hub", lambda: True)
    monkeypatch.setattr(hardware_router, "hub_pair", lambda _u: ("http://hub.test", "token"))
    monkeypatch.setattr(execution_main, "resolve_first_user", first_user)
    monkeypatch.setattr(ha_client, "get_state", get_state)
    monkeypatch.setattr(ha_client, "call_service", call_service)
    monkeypatch.setattr(notify, "send_many", send_many)

    actions = b.parse_actions([{"type": "ha_service", "service": "cover.close_cover",
                                "entity_id": "cover.garage_door",
                                "if": {"state": "open", "fresh_s": 900}}])
    event = {"rule": "garage", "title": "Close the garage", "people": ["alex"]}
    assert await b.run_actions(actions, event) == 0
    assert calls == [] and told == []


@pytest.mark.parametrize("state,why", [
    ({"state": "unknown"}, "reports unknown"),
    ({"state": "unavailable"}, "reports unavailable"),
    ({"state": "open", "last_updated": (datetime.now(UTC) - timedelta(hours=1)).isoformat()}, "min old"),
    ({"state": "open"}, "has no time"),
    (None, "could not be read"),
])
async def test_an_unknown_or_stale_sensor_is_never_toggled_and_the_people_are_told(
        monkeypatch, state, why):
    from services import config
    from services.common import notify
    from services.execution import ha_client, hardware_router
    from services.execution import main as execution_main

    calls, told = [], []

    async def get_state(*a, **kw):
        return state

    async def call_service(*a, **kw):
        calls.append(a)
        return {"ok": True}

    async def send_many(users, make, **kw):
        told.extend(make(u) for u in users)
        return len(users)

    async def first_user():
        return {}

    monkeypatch.setattr(config, "any_home_hub", lambda: True)
    monkeypatch.setattr(hardware_router, "hub_pair", lambda _u: ("http://hub.test", "token"))
    monkeypatch.setattr(execution_main, "resolve_first_user", first_user)
    monkeypatch.setattr(ha_client, "get_state", get_state)
    monkeypatch.setattr(ha_client, "call_service", call_service)
    monkeypatch.setattr(notify, "send_many", send_many)

    actions = b.parse_actions([{"type": "ha_service", "service": "cover.close_cover",
                                "entity_id": "cover.garage_door",
                                "if": {"state": "open", "fresh_s": 600}}])
    event = {"rule": "garage", "title": "Close the garage", "people": ["alex"]}
    assert await b.run_actions(actions, event) == 0
    assert calls == []
    assert [n["user"] for n in told] == ["alex"]
    assert "did not run cover.close_cover" in told[0]["body"] and why in told[0]["body"]


async def test_a_garden_pause_action_calls_the_garden_as_the_rule(monkeypatch):

    seen = []

    class Resp:
        status = 200

        async def json(self, content_type=None):
            return {"paused": 2, "until": "later"}

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    class Client:
        def post(self, url, json=None, headers=None, timeout=None):
            seen.append({"url": url, "json": json, "headers": headers})
            return Resp()

    monkeypatch.setattr("services.common.http.get_client", lambda: Client())
    actions = b.parse_actions([{"type": "garden_pause", "hours": 12, "reason": "Rain"}])
    event = {"rule": "water", "title": "Pause watering", "people": []}
    assert await b.run_actions(actions, event) == 1
    assert seen[0]["json"] == {"hours": 12, "reason": "Rain", "actions": ["water"],
                               "origin": "weather rule Pause watering"}
    assert seen[0]["headers"]["X-Jarvis-Origin"] == "weather rule Pause watering"


def test_parse_actions_cleans_garden_pause_and_conditionals():
    actions = b.parse_actions([
        {"type": "garden_pause", "days": 2, "actions": ["water", "mist"]},
        {"type": "garden_pause", "hours": 999},
        {"type": "ha_service", "service": "cover.close_cover",
         "if": {"entity_id": "cover.garage_door", "state": " Open ", "fresh_s": 5}},
        {"type": "ha_service", "service": "not a service"},
    ])
    assert actions[0] == {"type": "garden_pause", "hours": 48.0, "reason": "", "actions": ["water", "mist"]}
    assert actions[1]["hours"] == 168.0
    assert actions[2]["if"] == {"entity_id": "cover.garage_door", "state": "open", "fresh_s": 60.0}
    assert len(actions) == 3
