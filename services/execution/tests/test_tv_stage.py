"""TV stage: discovered screens, per-platform display, and the live stream guard."""
import asyncio
import time
from typing import ClassVar

import pytest

from services.common.tests.asyncio_stub import stub_sleep
from services.execution import stage_stream
from services.execution.handlers import tv_stage


def _ha_tv(eid, name, platform, **companions):
    return {
        "entity_id": eid, "name": name, "kind": "tv", "platform": platform,
        "state": "on", "companions": {k: v for k, v in companions.items() if v},
    }


def _cast(name, uuid, cast_type="cast", host="10.0.0.9"):
    return {"uuid": uuid, "name": name, "host": host, "port": 8009, "model": "Chromecast",
            "cast_type": cast_type, "manufacturer": "Google"}


# --------------------------------------------------------------------------- build_screens

def test_android_tv_and_its_cast_sibling_are_one_screen_with_cast_first():
    ha = [
        _ha_tv("media_player.study_tv", "Study TV", "android_tv",
               cast_sibling="media_player.study_tv_2", remote_sibling="remote.study_tv"),
        _ha_tv("media_player.study_tv_2", "Study TV", "cast"),
    ]
    screens = tv_stage.build_screens(ha, [_cast("Study TV", "u-1")])
    assert [s["id"] for s in screens] == ["ha:media_player.study_tv"]
    study = screens[0]
    assert study["methods"][:2] == ["cast_web", "android_link"]
    assert study["cast"]["host"] == "10.0.0.9"
    assert study["display"] == "web"


def test_cast_sibling_name_matches_mdns_even_when_tv_name_differs():
    ha = [_ha_tv("media_player.den", "Den Television", "android_tv", cast_sibling="media_player.den_cast")]
    states = [{"entity_id": "media_player.den_cast", "attributes": {"friendly_name": "Den Chromecast"}}]
    screens = tv_stage.build_screens(ha, [_cast("Den", "u-2")], states)
    assert len(screens) == 1 and screens[0]["cast"]["uuid"] == "u-2"


def test_audio_only_cast_and_groups_are_not_screens():
    casts = [_cast("Kitchen speaker", "a", "audio"), _cast("Whole house", "g", "group"), _cast("Bedroom TV", "b")]
    screens = tv_stage.build_screens([], casts)
    assert [s["name"] for s in screens] == ["Bedroom TV"]
    assert screens[0]["id"] == "cast:b" and screens[0]["methods"] == ["cast_web"]


def test_roku_gets_a_live_stream_and_is_labelled_video():
    screens = tv_stage.build_screens([_ha_tv("media_player.taylor_roku", "Taylor TV", "roku")], [])
    assert screens[0]["methods"] == ["roku_stream"]
    assert screens[0]["display"] == "video"


def test_lg_and_samsung_use_their_own_browsers():
    ha = [_ha_tv("media_player.lg", "Living Room", "webos"), _ha_tv("media_player.sam", "Attic", "samsung")]
    by_name = {s["name"]: s for s in tv_stage.build_screens(ha, [])}
    assert by_name["Living Room"]["methods"][:3] == ["webos_app", "webos_direct", "webos_browser"]
    assert by_name["Attic"]["methods"][0] == "samsung_browser"
    assert all(s["display"] == "web" for s in by_name.values())


def test_web_screens_sort_before_video_screens_and_speakers_are_ignored():
    ha = [
        _ha_tv("media_player.r", "A Roku", "roku"),
        _ha_tv("media_player.lg", "B LG", "webos"),
        {"entity_id": "media_player.spk", "name": "Speaker", "kind": "speaker", "platform": "cast"},
    ]
    names = [s["name"] for s in tv_stage.build_screens(ha, [])]
    assert names == ["B LG", "A Roku"]


def test_public_screen_omits_addresses_and_entities():
    screen = tv_stage.build_screens([], [_cast("TV", "u")])[0]
    pub = tv_stage.public_screen(screen)
    assert "cast" not in pub and "companions" not in pub and "host" not in str(pub)


# --------------------------------------------------------------------------- show

def test_validate_page_url_rejects_non_http():
    for bad in ("", "javascript:alert(1)", "file:///etc/passwd", "/tv/ABCD"):
        with pytest.raises(ValueError):
            tv_stage.validate_page_url(bad)
    assert tv_stage.validate_page_url("http://10.0.0.2:5001/tv/ABCD") == "http://10.0.0.2:5001/tv/ABCD"


def test_show_falls_back_to_the_next_method_and_reports_every_attempt(monkeypatch):
    screen = tv_stage.build_screens(
        [_ha_tv("media_player.study_tv", "Study TV", "android_tv",
                cast_sibling="media_player.study_tv_2", remote_sibling="remote.study_tv")], [],
    )[0]

    async def fake_find(screen_id, ha_url, ha_token):
        return screen

    async def cast_fails(*a):
        return {"ok": False, "detail": "Cast device did not answer"}

    async def link_ok(*a):
        return {"ok": True, "verified": False, "detail": "Opened the page link"}

    monkeypatch.setattr(tv_stage, "find_screen", fake_find)
    monkeypatch.setitem(tv_stage._HANDLERS, "cast_web", cast_fails)
    monkeypatch.setitem(tv_stage._HANDLERS, "android_link", link_ok)
    out = asyncio.run(tv_stage.show("ha:media_player.study_tv", "http://h:5001/tv/ZION", "u", "t"))
    assert out["success"] is True and out["method"] == "android_link" and out["display"] == "web"
    assert [a["method"] for a in out["attempts"]] == ["cast_web", "android_link"]
    assert out["attempts"][0]["ok"] is False


def test_show_reports_failure_honestly_when_nothing_works(monkeypatch):
    screen = tv_stage.build_screens([_ha_tv("media_player.r", "Roku", "roku")], [])[0]

    async def fake_find(*a):
        return screen

    async def fails(*a):
        return {"ok": False, "detail": "Roku IP not found"}

    monkeypatch.setattr(tv_stage, "find_screen", fake_find)
    monkeypatch.setitem(tv_stage._HANDLERS, "roku_stream", fails)
    out = asyncio.run(tv_stage.show("ha:media_player.r", "http://h/tv/A", "u", "t"))
    assert out["success"] is False and out["error"] == "Roku IP not found"


def test_show_unknown_screen(monkeypatch):
    async def none(*a):
        return None

    monkeypatch.setattr(tv_stage, "find_screen", none)
    out = asyncio.run(tv_stage.show("ha:media_player.nope", "http://h/tv/A", "u", "t"))
    assert out["success"] is False and "not found" in out["error"]


def test_webos_launches_the_browser_at_the_page(monkeypatch):
    calls = []

    async def call_service(ha_url, ha_token, domain, service, entity_id="", data=None, **kw):
        calls.append((domain, service, entity_id, data))
        return {"ok": True}

    async def get_state(ha_url, ha_token, eid):
        return {"state": "on", "attributes": {"source": "Web Browser"}}

    async def no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(tv_stage.ha_client, "call_service", call_service)
    monkeypatch.setattr(tv_stage.ha_client, "get_state", get_state)
    stub_sleep(monkeypatch, tv_stage, no_sleep)
    screen = tv_stage.build_screens([_ha_tv("media_player.lg", "LG", "webos")], [])[0]
    assert screen["methods"] == ["webos_app", "webos_direct", "webos_browser"]
    res = asyncio.run(tv_stage.show_via_webos(screen, "http://h/tv/ZION", "u", "t"))
    assert res["ok"] and res["verified"]
    assert ("webostv", "command", "media_player.lg",
            {"command": "system.launcher/launch",
             "payload": {"id": "com.webos.app.browser", "target": "http://h/tv/ZION"}}) in calls


def test_android_link_sends_the_url_as_the_remote_activity(monkeypatch):
    calls = []

    async def call_service(ha_url, ha_token, domain, service, entity_id="", data=None, **kw):
        calls.append((domain, service, entity_id, data))
        return {"ok": True}

    async def get_state(*a):
        return {"state": "on"}

    monkeypatch.setattr(tv_stage.ha_client, "call_service", call_service)
    monkeypatch.setattr(tv_stage.ha_client, "get_state", get_state)
    screen = tv_stage.build_screens(
        [_ha_tv("media_player.atv", "ATV", "android_tv", remote_sibling="remote.atv")], [])[0]
    res = asyncio.run(tv_stage.show_via_android_link(screen, "http://h/tv/Z", "u", "t"))
    assert res["ok"]
    assert ("remote", "turn_on", "remote.atv", {"activity": "http://h/tv/Z"}) in calls


def test_lan_host_prefers_configuration(monkeypatch):
    monkeypatch.setenv("EXECUTION_EXTERNAL_HOST", "jarvis.lan")
    assert tv_stage.lan_host_for("10.0.0.5") == "jarvis.lan"


# --------------------------------------------------------------------------- stage_stream

def test_resolve_file_serves_only_live_streams_and_plain_names(tmp_path):
    s = stage_stream.StageStream(sid="abc", url="http://h/tv", directory=tmp_path)
    (tmp_path / "index.m3u8").write_text("#EXTM3U\n")
    (tmp_path / "seg00001.ts").write_bytes(b"\x47" * 188)
    stage_stream._streams["abc"] = s
    try:
        s.last_access = 0
        _path, mt = stage_stream.resolve_file("abc", "index.m3u8")
        assert mt == "application/vnd.apple.mpegurl" and s.last_access > 0
        assert stage_stream.resolve_file("abc", "seg00001.ts")[1] == "video/mp2t"
        for bad in ("../secret", "index.m3u8/../x", "x.ts", ".env"):
            assert stage_stream.resolve_file("abc", bad) is None
        assert stage_stream.resolve_file("nope", "index.m3u8") is None
    finally:
        stage_stream._streams.pop("abc", None)


def test_streams_expire_when_idle_or_too_old(tmp_path):
    s = stage_stream.StageStream(sid="x", url="u", directory=tmp_path)

    class P:
        returncode = None

    s.proc = P()  # type: ignore[assignment]
    now = time.time()
    s.last_access = now
    assert not stage_stream.expired(s, now)
    assert stage_stream.expired(s, now + stage_stream.IDLE_TIMEOUT_S + 1)
    s.started_at = now - stage_stream.MAX_AGE_S - 1
    assert stage_stream.expired(s, now)


def test_ffmpeg_command_writes_a_rolling_hls_playlist(tmp_path):
    cmd = stage_stream.ffmpeg_command(tmp_path)
    assert cmd[0] == "ffmpeg" and "-shortest" in cmd
    assert cmd[-1] == str(tmp_path / "index.m3u8")
    assert "delete_segments+independent_segments+omit_endlist" in cmd


# --------------------------------------------------------------------------- real-house cases

def test_guest_room_samsung_and_its_plugged_in_chromecast_are_both_listed():
    """A legacy Samsung with a Chromecast attached, plus that Chromecast's MA wrapper."""
    ha = [
        {**_ha_tv("media_player.guest_room_samsung", "Guest Room Samsung", "samsung",
                  cast_sibling="media_player.guest_room_tv", ma_sibling="media_player.guest_room_tv_2"),
         "os_version": "Samsung Orsay (Legacy)"},
        _ha_tv("media_player.guest_room_tv", "Guest Room TV", "cast"),
        _ha_tv("media_player.guest_room_tv_2", "Guest Room TV", "music_assistant",
               cast_sibling="media_player.guest_room_tv"),
    ]
    cc = _cast("Guest Room TV", "16b00000-0000-4000-8000-000000000001", host="172.16.1.240")
    uuids = {"media_player.guest_room_tv": "16b00000000040008000000000000001"}
    screens = tv_stage.build_screens(ha, [cc], None, uuids)
    by_id = {s["id"]: s for s in screens}
    assert set(by_id) == {"ha:media_player.guest_room_samsung", "ha:media_player.guest_room_tv"}
    for s in screens:  # either entry reaches the TV through the Chromecast, found on another subnet
        assert s["methods"] == ["cast_web"]
        assert s["cast"]["host"] == "172.16.1.240"


def test_cast_device_is_matched_by_cast_id_before_name():
    ha = [_ha_tv("media_player.den", "Den", "cast")]
    wrong_name = _cast("Something Else", "AAAA-1", host="10.0.0.5")
    screens = tv_stage.build_screens(ha, [wrong_name], None, {"media_player.den": "aaaa1"})
    assert [s["id"] for s in screens] == ["ha:media_player.den"]
    assert screens[0]["cast"]["host"] == "10.0.0.5"


def test_built_in_cast_is_still_one_screen():
    ha = [_ha_tv("media_player.gtv", "Den TV", "google_tv", cast_sibling="media_player.gtv_cast"),
          _ha_tv("media_player.gtv_cast", "Den TV", "cast")]
    assert [s["id"] for s in tv_stage.build_screens(ha, [])] == ["ha:media_player.gtv"]


# --------------------------------------------------------------------------- cross-subnet cast discovery

def test_neighbour_networks_cover_both_sides():
    import ipaddress
    nets = tv_stage.neighbour_networks({ipaddress.ip_network("172.16.2.0/24")})
    assert {str(n) for n in nets} == {"172.16.1.0/24", "172.16.3.0/24"}


def test_known_hosts_are_read_from_the_options_form():
    flow = {"flow_id": "f", "data_schema": [
        {"name": "known_hosts", "description": {"suggested_value": ["172.16.1.240", "bogus", "172.16.1.240"]}},
        {"name": "uuid", "description": {"suggested_value": ["x"]}},
    ]}
    assert tv_stage.known_hosts_from_flow(flow) == ["172.16.1.240"]


def test_eureka_answer_becomes_a_cast_device():
    info = {"name": "Guest Room TV", "device_info": {
        "ssdp_udn": "16b00000-0000-4000-8000-000000000001", "model_name": "Chromecast",
        "manufacturer": "Google", "capabilities": {"display_supported": True}}}
    dev = tv_stage.cast_from_eureka("172.16.1.240", info)
    assert dev["name"] == "Guest Room TV" and dev["cast_type"] == "cast" and dev["host"] == "172.16.1.240"
    speaker = tv_stage.cast_from_eureka("1.2.3.4", {"name": "Kitchen", "ssdp_udn": "u",
                                                     "device_info": {"capabilities": {"display_supported": False}}})
    assert speaker["cast_type"] == "audio"


def test_mdns_and_unicast_results_merge_by_cast_id():
    a = _cast("Study TV", "81df-ea8f", host="172.16.2.88")
    b = {**_cast("Study TV", "81DFEA8F", host="172.16.2.88"), "found_by": "unicast"}
    c = {**_cast("Bedroom", "16b0", host="172.16.1.240"), "found_by": "unicast"}
    merged = tv_stage.merge_cast_devices([a], [b, c])
    assert [d["host"] for d in merged] == ["172.16.2.88", "172.16.1.240"]


def test_cross_subnet_discovery_works_without_home_assistant(monkeypatch, tmp_path):
    import ipaddress
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)
    monkeypatch.setattr(tv_stage, "_local_networks", lambda: {ipaddress.ip_network("172.16.2.0/24")})
    tv_stage._sweep_cache.update({"at": 0.0, "key": "", "devices": []})

    async def port_open(ip, port=8009):
        return ip == "172.16.1.240"

    async def info(ip):
        return tv_stage.cast_from_eureka(ip, {"name": "Guest Room TV", "ssdp_udn": "16b0"})

    async def no_router():
        return {}

    monkeypatch.setattr(tv_stage, "_port_open", port_open)
    monkeypatch.setattr(tv_stage, "_cast_info", info)
    monkeypatch.setattr(tv_stage, "_router_status", no_router)
    found = asyncio.run(tv_stage.discover_remote_cast_devices("", "", force=True))
    assert [d["host"] for d in found] == ["172.16.1.240"]
    assert tv_stage._learned_hosts() == ["172.16.1.240"]


def test_router_device_list_is_asked_instead_of_sweeping(monkeypatch, tmp_path):
    import ipaddress
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)
    monkeypatch.setattr(tv_stage, "_local_networks", lambda: {ipaddress.ip_network("172.16.2.0/24")})
    tv_stage._sweep_cache.update({"at": 0.0, "key": "", "devices": []})
    probed = []

    async def port_open(ip, port=8009):
        probed.append(ip)
        return ip == "10.9.0.7"

    async def info(ip):
        return tv_stage.cast_from_eureka(ip, {"name": "Garage TV", "ssdp_udn": "g1"})

    async def router():
        return {"configured": True, "networks": [{"name": "lan", "cidr": "172.16.2.1/24"},
                                                 {"name": "iot", "cidr": "10.9.0.1/24"}],
                "devices": {"aa": {"name": "Garage TV", "ip": "10.9.0.7"}, "bb": {"name": "pc", "ip": "172.16.2.50"},
                            "cc": {"name": "lamp", "ip": "10.9.0.8"}}}

    monkeypatch.setattr(tv_stage, "_port_open", port_open)
    monkeypatch.setattr(tv_stage, "_cast_info", info)
    monkeypatch.setattr(tv_stage, "_router_status", router)
    found = asyncio.run(tv_stage.discover_remote_cast_devices("", "", force=True))
    assert [d["name"] for d in found] == ["Garage TV"]
    assert sorted(probed) == ["10.9.0.7", "10.9.0.8"]  # only the router's devices, no sweep


def test_router_view_reads_networks_and_addresses():
    nets, ips = tv_stage.router_view({"networks": [{"cidr": "172.16.1.1/24"}, {"cidr": "bogus"}],
                                      "devices": {"m": {"ip": "172.16.1.240"}, "n": {"ip": None}}})
    assert {str(n) for n in nets} == {"172.16.1.0/24"} and ips == ["172.16.1.240"]


def test_audio_only_players_are_not_offered_video():
    ha = [_ha_tv("media_player.a25_macbook", "[TV]Master", "music_assistant"),
          _ha_tv("media_player.rv_tv", "RV TV", "speaker")]
    assert tv_stage.build_screens(ha, []) == []


def test_a_plain_dlna_tv_gets_the_video_stream():
    screens = tv_stage.build_screens([_ha_tv("media_player.den_dlna", "Den", "dlna")], [])
    assert screens[0]["methods"] == ["media_stream"] and screens[0]["display"] == "video"


def test_show_stays_inside_its_time_budget(monkeypatch):
    screen = tv_stage.build_screens(
        [_ha_tv("media_player.atv", "ATV", "android_tv", cast_sibling="media_player.atv_cast", remote_sibling="remote.atv")],
        [])[0]

    async def fake_find(*a):
        return screen

    async def hangs(*a):
        await asyncio.sleep(30)

    monkeypatch.setattr(tv_stage, "find_screen", fake_find)
    monkeypatch.setattr(tv_stage, "SHOW_BUDGET_S", 0.3)
    monkeypatch.setitem(tv_stage._HANDLERS, "cast_web", hangs)
    monkeypatch.setitem(tv_stage._HANDLERS, "android_link", hangs)
    out = asyncio.run(tv_stage.show("ha:media_player.atv", "http://h/tv/A", "u", "t"))
    assert out["success"] is False
    assert all(not a["ok"] for a in out["attempts"])


def test_a_sleeping_chromecast_is_woken_and_found_again(monkeypatch):
    screen = tv_stage.build_screens(
        [_ha_tv("media_player.bed", "Guest Room Samsung", "samsung", cast_sibling="media_player.bed_cast")], [])[0]
    calls = []

    async def call_service(ha_url, ha_token, domain, service, entity_id="", data=None, **kw):
        calls.append((domain, service, entity_id))
        return {"ok": True}

    async def get_state(ha_url, ha_token, eid):
        return {"state": "on", "attributes": {"friendly_name": "Guest Room TV"}}

    rounds = iter([[], [_cast("Guest Room TV", "u-9", host="10.0.0.42")]])

    async def discover(timeout=3.0):
        return next(rounds, [])

    async def no_sleep(*a, **k):
        return None

    shown = {}

    def fake_cast(cast_dev, host, url):
        shown.update(cast=cast_dev, url=url)
        return True, "Showing on Guest Room TV"

    monkeypatch.setattr(tv_stage.ha_client, "call_service", call_service)
    monkeypatch.setattr(tv_stage.ha_client, "get_state", get_state)
    monkeypatch.setattr(tv_stage, "discover_cast_devices", discover)
    stub_sleep(monkeypatch, tv_stage, no_sleep)
    monkeypatch.setattr(tv_stage, "_cast_show_sync", fake_cast)
    res = asyncio.run(tv_stage.show_via_cast(screen, "http://h/tv/Z", "u", "t"))
    assert res["ok"] and shown["cast"]["host"] == "10.0.0.42"
    assert ("media_player", "turn_on", "media_player.bed_cast") in calls


def test_live_house_shape_lists_samsung_and_chromecast_and_drops_the_wrapper():
    """What HA really reports: no cast_sibling on the Samsung, Cast entities not classified."""
    ha = [
        {**_ha_tv("media_player.guest_room_samsung", "Guest Room Samsung", "samsung",
                  ma_sibling="media_player.guest_room_tv_2", remote_sibling="remote.guest_room_samsung"),
         "os_version": "Samsung Orsay (Legacy)"},
        _ha_tv("media_player.guest_room_tv_2", "Guest Room TV", "music_assistant",
               ma_sibling="media_player.guest_room_tv_2"),
    ]
    states = [{"entity_id": "media_player.guest_room_tv", "attributes": {"friendly_name": "Guest Room TV"}},
              {"entity_id": "media_player.guest_room_tv_2", "attributes": {"friendly_name": "Guest Room TV"}}]
    cc = {**_cast("Guest Room TV", "16b00000-0000-4000-8000-000000000001", host="172.16.1.240"),
          "found_by": "unicast"}
    uuids = {"media_player.guest_room_tv": "16b00000000040008000000000000001"}
    screens = tv_stage.build_screens(ha, [cc], states, uuids)
    by_id = {s["id"]: s for s in screens}
    assert set(by_id) == {"ha:media_player.guest_room_samsung", "ha:media_player.guest_room_tv"}
    sam = by_id["ha:media_player.guest_room_samsung"]
    assert sam["methods"] == ["cast_web"] and sam["cast_entity"] == "media_player.guest_room_tv"
    assert by_id["ha:media_player.guest_room_tv"]["platform"] == "cast"



def test_the_owning_integration_decides_the_platform_not_the_name():
    # Reported: the LG would not cast. Its Music Assistant AirPlay player is named
    # "[LG] webOS TV ..." and was treated as the LG; the real webOS entity
    # ("Living Room TV") was treated as a generic TV.
    ha = [_ha_tv("media_player.lg_webos_tv_lgtv_airplay", "[LG] webOS TV lgtv (AirPlay)", "webos"),
          _ha_tv("media_player.living_room_tv", "Living Room TV", "generic_tv")]
    platforms = {"media_player.lg_webos_tv_lgtv_airplay": "music_assistant",
                 "media_player.living_room_tv": "webos"}
    screens = {s["id"]: s for s in tv_stage.build_screens(ha, [], platforms=platforms)}
    assert "ha:media_player.lg_webos_tv_lgtv_airplay" not in screens  # an AirPlay speaker shows no page
    assert screens["ha:media_player.living_room_tv"]["methods"] == ["webos_app", "webos_direct", "webos_browser"]
    # A Roku reached through its Music Assistant entity keeps its stream (it goes to the Roku itself).
    roku = tv_stage.build_screens([_ha_tv("media_player.playroom_tv", "Playroom TV", "roku")], [],
                                  platforms={"media_player.playroom_tv": "music_assistant"})
    assert roku and roku[0]["methods"] == ["roku_stream"]


def _webos_fakes(monkeypatch, states):
    calls = []

    async def call_service(ha_url, ha_token, domain, service, entity_id="", data=None, **kw):
        calls.append((domain, service, entity_id))
        return {"ok": True}

    seq = iter(states)

    async def get_state(ha_url, ha_token, eid):
        return next(seq, states[-1])

    async def no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(tv_stage.ha_client, "call_service", call_service)
    monkeypatch.setattr(tv_stage.ha_client, "get_state", get_state)
    stub_sleep(monkeypatch, tv_stage, no_sleep)
    return calls


def test_an_unreachable_lg_is_reported_not_claimed_as_opened(monkeypatch):
    calls = _webos_fakes(monkeypatch, [{"state": "unavailable", "attributes": {}}])
    screen = tv_stage.build_screens([_ha_tv("media_player.lg", "Living Room TV", "webos")], [])[0]
    res = asyncio.run(tv_stage.show_via_webos(screen, "http://h/tv/ZION", "u", "t"))
    assert not res["ok"] and "not connected" in res["detail"]
    assert ("media_player", "turn_on", "media_player.lg") in calls  # it tried to wake it
    assert not any(c[0] == "webostv" for c in calls)  # and sent nothing into the void


def test_a_sleeping_lg_is_woken_then_shown(monkeypatch):
    calls = _webos_fakes(monkeypatch, [{"state": "off"}, {"state": "off"},
                                       {"state": "on", "attributes": {"source": "Web Browser"}}])
    screen = tv_stage.build_screens([_ha_tv("media_player.lg", "Living Room TV", "webos")], [])[0]
    res = asyncio.run(tv_stage.show_via_webos(screen, "http://h/tv/ZION", "u", "t"))
    assert res["ok"] and res["verified"]
    assert calls[0] == ("media_player", "turn_on", "media_player.lg") and ("webostv", "command", "media_player.lg") in calls



def test_the_lg_is_found_by_its_network_name_even_after_its_address_changes():
    # Home Assistant still had 172.16.2.160; the TV had moved to 172.16.4.156.
    screen = {"name": "Living Room TV", "entity_id": "media_player.living_room_tv"}
    router = {"02:00:00:22:1a:7c": {"name": "LivingRoomTv", "ip": "172.16.4.156"},
              "02:00:00:91:d8:15": {"name": "02:00:00:91:d8:15", "ip": "172.16.4.215"}}
    assert tv_stage.webos_host_candidates(screen, router, remembered="172.16.4.100", ha_ip="172.16.2.160") == [
        "172.16.4.156", "172.16.4.100", "172.16.2.160"]


class _FakeWebOs:
    instances: ClassVar[list] = []

    def __init__(self, host, client_key=None, connect_timeout=2):
        self.host, self.client_key, self.requests = host, client_key, []
        _FakeWebOs.instances.append(self)

    async def connect(self):
        self.client_key = self.client_key or "granted-key"

    async def request(self, uri, payload=None):
        self.requests.append((uri, payload))
        return {}

    async def get_current_app(self):
        return "com.webos.app.browser"

    async def disconnect(self):
        return None


def test_the_lg_browser_opens_directly_and_the_pairing_key_is_kept(monkeypatch, tmp_path):
    import sys
    import types

    monkeypatch.setitem(sys.modules, "aiowebostv", types.SimpleNamespace(WebOsClient=_FakeWebOs))
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)

    async def host(*_a, **_k):
        stored = tv_stage._webos_store().get("media_player.living_room_tv") or {}
        return "172.16.4.156", stored.get("client_key")

    async def no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(tv_stage, "_webos_find_host", host)
    stub_sleep(monkeypatch, tv_stage, no_sleep)
    _FakeWebOs.instances.clear()
    screen = tv_stage.build_screens([_ha_tv("media_player.living_room_tv", "Living Room TV", "webos")], [])[0]
    res = asyncio.run(tv_stage.show_via_webos_direct(screen, "http://h/tv/ZION", "", ""))
    assert res["ok"] and res["verified"]
    assert _FakeWebOs.instances[0].requests[0] == ("system.launcher/open", {"target": "http://h/tv/ZION"})
    # Next time it connects with the key the TV granted: no prompt.
    asyncio.run(tv_stage.show_via_webos_direct(screen, "http://h/tv/ZION", "", ""))
    assert _FakeWebOs.instances[1].client_key == "granted-key"



def test_an_lg_that_answers_directly_is_listed_as_on(monkeypatch, tmp_path):
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)
    tv_stage._webos_remember("media_player.living_room_tv", host="172.16.4.156", client_key="k")

    async def port_open(ip, port=8009):
        return ip == "172.16.4.156"

    monkeypatch.setattr(tv_stage, "_port_open", port_open)
    screens = [{"platform": "webos", "state": "unavailable", "entity_id": "media_player.living_room_tv"},
               {"platform": "webos", "state": "unavailable", "entity_id": "media_player.other_lg"}]
    asyncio.run(tv_stage._webos_live_state(screens))
    assert [s["state"] for s in screens] == ["on", "unavailable"]



def test_a_samsung_is_found_by_its_own_name_after_its_address_changes(monkeypatch, tmp_path):
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)

    async def name_at(ip):
        return {"172.16.4.114": "[TV] Attic Samsung qled", "172.16.4.50": "[TV] Other"}.get(ip, "")

    async def no_ip(*_a, **_k):
        return "172.16.2.77"  # Home Assistant's stale address: nothing answers there

    async def router():
        return {"devices": {"a": {"name": "LoftTV", "ip": "172.16.4.114"}, "b": {"name": "x", "ip": "172.16.4.50"}}}

    monkeypatch.setattr(tv_stage, "_samsung_name_at", name_at)
    monkeypatch.setattr(tv_stage, "_entity_ip", no_ip)
    monkeypatch.setattr(tv_stage, "_router_status", router)
    screen = {"name": "[TV] Attic Samsung qled", "entity_id": "media_player.attic_tv_dlna_2"}
    assert asyncio.run(tv_stage._samsung_find_host(screen, "u", "t")) == "172.16.4.114"
    tv_stage._samsung_remember(screen["entity_id"], "172.16.4.114")
    screens = [{"platform": "samsung", "state": "unavailable", "entity_id": screen["entity_id"]}]
    asyncio.run(tv_stage._webos_live_state(screens))
    assert screens[0]["state"] == "on"


def test_casting_over_a_page_already_up_closes_it_and_sends_the_new_address(monkeypatch):
    """The web receiver already showing a page (an earlier game) made the
    check pass at once; the connection closed before the new address went
    out, so the TV kept the old page while the cast reported success."""
    import sys
    import types

    calls = []

    class Status:
        def __init__(self, app_id):
            self.app_id = app_id

    class FakeCast:
        name = "Study TV"

        def __init__(self):
            self.status = Status(tv_stage.DASHCAST_APP_ID)

        def wait(self, timeout=None):
            calls.append("wait")

        def register_handler(self, h):
            h.cc = self

        def quit_app(self):
            calls.append("quit")
            self.status = Status(None)

        def disconnect(self, timeout=None):
            calls.append("disconnect")

    class FakeDash:
        def load_url(self, url, force=False):
            calls.append(("load", url))
            self.cc.status = Status(tv_stage.DASHCAST_APP_ID)

    fake = FakeCast()
    pc = types.ModuleType("pychromecast")
    pc.get_chromecast_from_host = lambda *a, **k: fake
    ctl = types.ModuleType("pychromecast.controllers")
    dc = types.ModuleType("pychromecast.controllers.dashcast")
    dc.DashCastController = FakeDash
    monkeypatch.setitem(sys.modules, "pychromecast", pc)
    monkeypatch.setitem(sys.modules, "pychromecast.controllers", ctl)
    monkeypatch.setitem(sys.modules, "pychromecast.controllers.dashcast", dc)
    monkeypatch.setattr(tv_stage, "CAST_SETTLE_S", 0)
    ok, _ = tv_stage._cast_show_sync({"host": "10.0.0.5", "port": 8009}, "", "https://games.example/jubilee/tv/NEW")
    assert ok
    assert calls.index("quit") < calls.index(("load", "https://games.example/jubilee/tv/NEW"))
    assert calls[-1] == "disconnect"


# --------------------------------------------------------------------------- webOS games app

class _FakeGamesTV:
    """A pretend LG answering with the shapes the real webOS API uses.

    get_apps_all()/get_apps() answer a list of dicts ({"id": ...}); the games
    app may be in the list or not; the front app is what get_current_app()
    answers, and a launch only brings it forward when ``become_front`` is set.
    """
    instances: ClassVar[list] = []
    app_list: ClassVar[list] = []
    front_app: ClassVar[str] = "com.webos.app.home"
    become_front: ClassVar[bool] = True
    raise_on_list: ClassVar[bool] = False

    def __init__(self, host, client_key=None, connect_timeout=2):
        self.host, self.client_key = host, client_key
        self.requests: list[tuple] = []
        self.launches: list[tuple] = []
        self.list_calls = 0
        _FakeGamesTV.instances.append(self)

    async def connect(self):
        self.client_key = self.client_key or "granted-key"

    async def get_apps_all(self):
        self.list_calls += 1
        if _FakeGamesTV.raise_on_list:
            raise RuntimeError("TV refused the app list")
        return _FakeGamesTV.app_list

    async def get_apps(self):
        self.list_calls += 1
        if _FakeGamesTV.raise_on_list:
            raise RuntimeError("TV refused the app list")
        return _FakeGamesTV.app_list

    async def get_current_app(self):
        return _FakeGamesTV.front_app

    async def launch_app_with_params(self, app_id, params):
        self.launches.append((app_id, params))
        if _FakeGamesTV.become_front:
            _FakeGamesTV.front_app = app_id

    async def request(self, uri, payload=None):
        self.requests.append((uri, payload))
        return {}

    async def disconnect(self):
        return None


def _games_tv_fakes(monkeypatch, tmp_path):
    """Fake aiowebostv with the pretend TV, fresh per test, fast waits."""
    import sys
    import types

    monkeypatch.setitem(sys.modules, "aiowebostv", types.SimpleNamespace(WebOsClient=_FakeGamesTV))
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)
    _FakeGamesTV.instances.clear()
    _FakeGamesTV.front_app = "com.webos.app.home"
    _FakeGamesTV.become_front = True
    _FakeGamesTV.raise_on_list = False

    async def host(*_a, **_k):
        stored = tv_stage._webos_store().get("media_player.living_room_tv") or {}
        return "172.16.4.156", stored.get("client_key")

    async def no_sleep(*_a, **_k):
        return None

    monkeypatch.setattr(tv_stage, "_webos_find_host", host)
    stub_sleep(monkeypatch, tv_stage, no_sleep)
    # The front-app poll would otherwise wait its real five seconds.
    monkeypatch.setattr(tv_stage, "WEBOS_APP_FRONT_WAIT_S", 0.05)
    # Somebody has pressed "Allow" on this TV before.
    tv_stage._webos_remember("media_player.living_room_tv", client_key="granted-key")


def _show_on_webos(monkeypatch):
    """Run the method walker for a built webOS screen."""
    screen = tv_stage.build_screens([_ha_tv("media_player.living_room_tv", "Living Room TV", "webos")], [])[0]

    async def fake_find(screen_id, ha_url, ha_token):
        return screen

    monkeypatch.setattr(tv_stage, "find_screen", fake_find)
    return asyncio.run(tv_stage.show("ha:media_player.living_room_tv", "http://h/tv/ZION", "", ""))


def test_webos_app_installed_opens_the_app_with_the_page_not_the_browser(monkeypatch, tmp_path):
    _games_tv_fakes(monkeypatch, tmp_path)
    _FakeGamesTV.app_list = [{"id": "com.webos.app.browser"}, {"id": "com.alpaca.familygames"}]
    out = _show_on_webos(monkeypatch)
    assert out["success"] is True and out["method"] == "webos_app" and out["verified"] is True
    assert out["attempts"] == [{"method": "webos_app", **out["attempts"][0]}] and out["attempts"][0]["ok"] is True
    fake = _FakeGamesTV.instances[0]
    # The app was launched with the page's address as its parameter.
    assert fake.launches == [("com.alpaca.familygames", {"contentTarget": "http://h/tv/ZION"})]
    # And the browser was never opened: no launcher request at all.
    assert [r[0] for inst in _FakeGamesTV.instances for r in inst.requests if "launcher" in r[0]] == []


def test_webos_app_missing_opens_the_browser_and_second_start_skips_the_list(monkeypatch, tmp_path):
    _games_tv_fakes(monkeypatch, tmp_path)
    _FakeGamesTV.app_list = [{"id": "com.webos.app.browser"}]  # the games app is not installed
    out = _show_on_webos(monkeypatch)
    assert out["success"] is True and out["method"] == "webos_direct"
    assert out["attempts"][0]["method"] == "webos_app" and out["attempts"][0]["ok"] is False
    assert "not installed" in out["attempts"][0]["detail"]
    # The browser was opened at the page by the direct route (a second client).
    assert any(("system.launcher/open", {"target": "http://h/tv/ZION"}) in inst.requests
               for inst in _FakeGamesTV.instances)
    # The missing memory was written for this TV.
    assert tv_stage._webos_is_missing_cached("media_player.living_room_tv")
    # Second start does not ask for the app list again.
    _FakeGamesTV.instances.clear()
    out2 = _show_on_webos(monkeypatch)
    assert out2["success"] is True and out2["method"] == "webos_direct"
    assert all(inst.list_calls == 0 for inst in _FakeGamesTV.instances)


def test_webos_app_list_refused_or_silent_falls_back_to_the_browser_quickly(monkeypatch, tmp_path):
    _games_tv_fakes(monkeypatch, tmp_path)
    _FakeGamesTV.raise_on_list = True  # the TV refuses (or stays silent on) both list calls
    out = _show_on_webos(monkeypatch)
    assert out["success"] is True and out["method"] == "webos_direct"
    assert out["attempts"][0]["method"] == "webos_app" and out["attempts"][0]["ok"] is False
    assert "did not respond" in out["attempts"][0]["detail"]
    assert any(("system.launcher/open", {"target": "http://h/tv/ZION"}) in inst.requests
               for inst in _FakeGamesTV.instances)


def test_webos_app_never_coming_to_the_front_is_a_failure_so_the_browser_tries(monkeypatch, tmp_path):
    _games_tv_fakes(monkeypatch, tmp_path)
    _FakeGamesTV.app_list = [{"id": "com.alpaca.familygames"}]
    _FakeGamesTV.become_front = False  # the launch is accepted but the app never shows
    out = _show_on_webos(monkeypatch)
    assert out["success"] is True and out["method"] == "webos_direct"
    assert out["attempts"][0]["method"] == "webos_app" and out["attempts"][0]["ok"] is False
    assert "front" in out["attempts"][0]["detail"]
    assert _FakeGamesTV.instances[0].launches == [("com.alpaca.familygames", {"contentTarget": "http://h/tv/ZION"})]


def test_show_via_webos_app_reports_did_not_answer_when_no_host(monkeypatch, tmp_path):
    """When _webos_find_host returns no host, show_via_webos_app says the TV did not answer."""
    async def host_returns_none(*_a, **_k):
        # Return no host and no key: the host check runs first after our reorder.
        return "", None

    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)
    monkeypatch.setattr(tv_stage, "_webos_find_host", host_returns_none)
    monkeypatch.setattr(tv_stage, "WEBOS_APP_FRONT_WAIT_S", 0.05)

    screen = tv_stage.build_screens([_ha_tv("media_player.living_room_tv", "Living Room TV", "webos")], [])[0]

    async def fake_find(_eid, _ha_url, _ha_token):
        return screen

    monkeypatch.setattr(tv_stage, "find_screen", fake_find)

    out = asyncio.run(tv_stage.show("ha:media_player.living_room_tv", "http://h/tv/ZION", "", ""))
    # show() returns {"success": False, "error": ..., "attempts": [...]}
    assert out["success"] is False
    assert "did not answer on the network" in out["error"], f"Expected 'did not answer on the network' but got: {out['error']}"


def test_show_via_webos_app_reports_not_allowed_when_host_found_but_key_mismatch(monkeypatch, tmp_path):
    """When _webos_find_host returns a host but trusted_key is None (id mismatch), show_via_webos_app says has not allowed Jarvis yet."""
    # First ensure there IS a stored key so we test the id-mismatch path, not the no-key path.
    tv_stage._webos_remember("media_player.living_room_tv", client_key="granted-key")

    async def host_returns_with_key(*_a, **_k):
        # Return a host but with trusted_key None to simulate stable id mismatch
        return "192.168.1.50", None

    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)
    monkeypatch.setattr(tv_stage, "_webos_find_host", host_returns_with_key)
    monkeypatch.setattr(tv_stage, "WEBOS_APP_FRONT_WAIT_S", 0.05)

    screen = tv_stage.build_screens([_ha_tv("media_player.living_room_tv", "Living Room TV", "webos")], [])[0]

    async def fake_find(_eid, _ha_url, _ha_token):
        return screen

    monkeypatch.setattr(tv_stage, "find_screen", fake_find)

    out = asyncio.run(tv_stage.show("ha:media_player.living_room_tv", "http://h/tv/ZION", "", ""))
    # show() returns {"success": False, "error": ..., "attempts": [...]}
    assert out["success"] is False
    assert "has not allowed Jarvis yet" in out["error"], f"Expected 'has not allowed Jarvis yet' but got: {out['error']}"


def test_closing_closes_the_games_app_when_it_is_the_one_in_front(monkeypatch, tmp_path):
    _games_tv_fakes(monkeypatch, tmp_path)
    tv_stage._webos_remember("media_player.living_room_tv", host="172.16.4.156", client_key="k")
    screen = tv_stage.build_screens([_ha_tv("media_player.living_room_tv", "Living Room TV", "webos")], [])[0]
    _FakeGamesTV.front_app = "com.alpaca.familygames"
    assert asyncio.run(tv_stage._webos_close_direct(screen, "", "")) is True
    assert ("system.launcher/close", {"id": "com.alpaca.familygames"}) in _FakeGamesTV.instances[0].requests
    # A browser in front is closed as before, not the games app.
    _FakeGamesTV.instances.clear()
    _FakeGamesTV.front_app = "com.webos.app.browser"
    assert asyncio.run(tv_stage._webos_close_direct(screen, "", "")) is True
    assert ("system.launcher/close", {"id": "com.webos.app.browser"}) in _FakeGamesTV.instances[0].requests


def test_a_new_tv_is_asked_to_allow_jarvis_once_by_the_browser_method(monkeypatch, tmp_path):
    _games_tv_fakes(monkeypatch, tmp_path)
    (tmp_path / tv_stage._WEBOS_KEYS).unlink()
    out = _show_on_webos(monkeypatch)
    assert out["success"] is True and out["method"] == "webos_direct"
    assert len(_FakeGamesTV.instances) == 1


def test_a_tv_is_said_to_have_the_games_app_only_when_it_said_so(monkeypatch, tmp_path):
    _games_tv_fakes(monkeypatch, tmp_path)

    def listed():
        screens = tv_stage.build_screens([_ha_tv("media_player.living_room_tv", "Living Room TV", "webos")], [])
        asyncio.run(tv_stage._webos_live_state(screens))
        return screens[0]["games_app"]

    assert listed() is False
    _FakeGamesTV.app_list = [{"id": "com.alpaca.familygames"}]
    _show_on_webos(monkeypatch)
    assert listed() is True
    # LG took the app away when its time ran out.
    _FakeGamesTV.app_list = []
    _show_on_webos(monkeypatch)
    assert listed() is False


# --------------------------------------------------------------------------- hub address lookup

def test_webos_find_host_prefers_hub_address_and_remembers_it(monkeypatch, tmp_path):
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)

    async def no_router():
        return {}

    async def find_host(*_a, **_k):
        return None

    async def hub_returns(_entity_id):
        return {"host": "192.0.2.50", "id": "tv-uuid-1"}

    async def port_open(ip, port=8009):
        return ip == "192.0.2.50"

    monkeypatch.setattr(tv_stage, "_router_status", no_router)
    monkeypatch.setattr(tv_stage, "_hub_entry_address", hub_returns)
    monkeypatch.setattr(tv_stage, "_entity_ip", find_host)
    monkeypatch.setattr(tv_stage, "_port_open", port_open)
    tv_stage._webos_remember("media_player.living_room_tv", host="192.0.2.10", client_key="keep-key")
    screen = {"entity_id": "media_player.living_room_tv", "name": "Living Room TV", "platform": "webos"}
    host, key = asyncio.run(tv_stage._webos_find_host(screen, "u", "t"))
    assert host == "192.0.2.50"
    assert key == "keep-key"
    stored = tv_stage._webos_store()["media_player.living_room_tv"]
    assert stored["host"] == "192.0.2.50" and stored["client_key"] == "keep-key"


def test_webos_find_host_falls_back_when_hub_address_is_silent(monkeypatch, tmp_path):
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)

    async def no_router():
        return {}

    async def hub_answers_elsewhere(_entity_id):
        # The hub answers with a DIFFERENT address than the remembered one.
        return {"host": "192.0.2.50", "id": "tv-uuid-1"}

    async def remembered_answers(ip, port=8009):
        return ip == "192.0.2.10"

    async def no_rescan(_entity_id):
        return None

    monkeypatch.setattr(tv_stage, "_router_status", no_router)
    monkeypatch.setattr(tv_stage, "_hub_entry_address", hub_answers_elsewhere)
    monkeypatch.setattr(tv_stage, "_hub_rescan_entry_address", no_rescan)
    monkeypatch.setattr(tv_stage, "_entity_ip", lambda *_a, **_k: asyncio.sleep(0, result=""))
    monkeypatch.setattr(tv_stage, "_port_open", remembered_answers)
    tv_stage._webos_remember("media_player.living_room_tv", host="192.0.2.10")
    screen = {"entity_id": "media_player.living_room_tv", "name": "Living Room TV", "platform": "webos"}
    host, _key = asyncio.run(tv_stage._webos_find_host(screen, "u", "t"))
    assert host == "192.0.2.10"
    # The hub's address did not answer, so the remembered one stays as it was.
    stored = tv_stage._webos_store()["media_player.living_room_tv"]
    assert stored["host"] == "192.0.2.10"


def test_webos_find_host_asks_nothing_when_hub_is_unreachable(monkeypatch, tmp_path):
    import aiohttp

    import services.common.hub_login as hub_login_module

    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)

    calls = []

    class FakeSession:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        def get(self, url, headers=None, **kwargs):
            calls.append({"url": url, "headers": headers})
            raise OSError("no hub reachable")

    async def no_router():
        return {}

    async def remembered_answers(ip, port=8009):
        return ip == "192.0.2.10"

    monkeypatch.setattr(aiohttp, "ClientSession", FakeSession)
    monkeypatch.setattr(hub_login_module, "stack_login", lambda: None)
    monkeypatch.setattr(tv_stage, "_router_status", no_router)
    monkeypatch.setattr(tv_stage, "_entity_ip", lambda *_a, **_k: asyncio.sleep(0, result=""))
    monkeypatch.setattr(tv_stage, "_port_open", remembered_answers)
    tv_stage._webos_remember("media_player.living_room_tv", host="192.0.2.10", client_key="keep-key")
    screen = {"entity_id": "media_player.living_room_tv", "name": "Living Room TV", "platform": "webos"}
    host, key = asyncio.run(tv_stage._webos_find_host(screen, "u", "t"))
    assert host == "192.0.2.10"
    assert key == "keep-key"
    assert tv_stage._webos_store()["media_player.living_room_tv"]["client_key"] == "keep-key"
    assert calls == []


def test_webos_find_host_rescans_by_stable_id_when_no_candidate_answers(monkeypatch, tmp_path):
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)

    async def no_router():
        return {}

    async def hub_knows_nothing(_entity_id):
        return None

    rescan_calls = []

    async def rescan(_entity_id):
        rescan_calls.append(_entity_id)
        return {"host": "192.0.2.77", "id": "tv-uuid-1"}

    # Nothing answers except the rescanned address.
    async def answers_rescanned_only(ip, port=8009):
        return ip == "192.0.2.77"

    monkeypatch.setattr(tv_stage, "_router_status", no_router)
    monkeypatch.setattr(tv_stage, "_hub_entry_address", hub_knows_nothing)
    monkeypatch.setattr(tv_stage, "_hub_rescan_entry_address", rescan)
    monkeypatch.setattr(tv_stage, "_entity_ip", lambda *_a, **_k: asyncio.sleep(0, result=""))
    monkeypatch.setattr(tv_stage, "_port_open", answers_rescanned_only)

    # Hub knows nothing and the old remembered address does not answer.
    tv_stage._webos_remember("media_player.living_room_tv", host="192.0.2.10", client_key="keep-key", device_id="tv-uuid-1")
    screen = {"entity_id": "media_player.living_room_tv", "name": "Living Room TV", "platform": "webos"}

    host, key = asyncio.run(tv_stage._webos_find_host(screen, "u", "t"))
    assert host == "192.0.2.77"
    assert key == "keep-key"  # same stable id -> key may be reused
    assert rescan_calls == ["media_player.living_room_tv"]
    stored = tv_stage._webos_store()["media_player.living_room_tv"]
    assert stored["host"] == "192.0.2.77"
    assert stored["client_key"] == "keep-key"
    assert stored["device_id"] == "tv-uuid-1"


def test_webos_find_host_refuses_stored_key_when_hub_id_differs(monkeypatch, tmp_path):
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)

    async def no_router():
        return {}

    async def hub_returns_different_device(_entity_id):
        # Hub reports a DIFFERENT stable id than the one the key belongs to.
        return {"host": "192.0.2.50", "id": "different-tv-uuid"}

    async def port_open(ip, port=8009):
        return ip == "192.0.2.50"

    monkeypatch.setattr(tv_stage, "_router_status", no_router)
    monkeypatch.setattr(tv_stage, "_hub_entry_address", hub_returns_different_device)
    monkeypatch.setattr(tv_stage, "_entity_ip", lambda *_a, **_k: asyncio.sleep(0, result=""))
    monkeypatch.setattr(tv_stage, "_port_open", port_open)
    tv_stage._webos_remember(
        "media_player.living_room_tv", host="192.0.2.10", client_key="keep-key", device_id="tv-uuid-1"
    )
    screen = {"entity_id": "media_player.living_room_tv", "name": "Living Room TV", "platform": "webos"}
    host, key = asyncio.run(tv_stage._webos_find_host(screen, "u", "t"))
    assert host == "192.0.2.50"
    # The id differs: the stored pairing key must NOT be sent to this device.
    assert key is None
    stored = tv_stage._webos_store()["media_player.living_room_tv"]
    # The address must not be remembered as the trusted device for this key.
    assert stored["host"] == "192.0.2.10"
    assert stored["client_key"] == "keep-key"
    assert stored["device_id"] == "tv-uuid-1"


def test_webos_find_host_refuses_rescan_result_with_different_id(monkeypatch, tmp_path):
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)

    async def no_router():
        return {}

    async def hub_knows_nothing(_entity_id):
        return None

    async def rescan(_entity_id):
        # Rescan found a device whose stable id differs from the stored one.
        return {"host": "192.0.2.77", "id": "different-tv-uuid"}

    async def answers_rescanned_only(ip, port=8009):
        return ip == "192.0.2.77"

    monkeypatch.setattr(tv_stage, "_router_status", no_router)
    monkeypatch.setattr(tv_stage, "_hub_entry_address", hub_knows_nothing)
    monkeypatch.setattr(tv_stage, "_hub_rescan_entry_address", rescan)
    monkeypatch.setattr(tv_stage, "_entity_ip", lambda *_a, **_k: asyncio.sleep(0, result=""))
    monkeypatch.setattr(tv_stage, "_port_open", answers_rescanned_only)

    tv_stage._webos_remember("media_player.living_room_tv", host="192.0.2.10", client_key="keep-key", device_id="tv-uuid-1")
    screen = {"entity_id": "media_player.living_room_tv", "name": "Living Room TV", "platform": "webos"}

    host, key = asyncio.run(tv_stage._webos_find_host(screen, "u", "t"))
    assert host == "192.0.2.77"
    # The id differs: no stored pairing key may be sent to this device.
    assert key is None
    stored = tv_stage._webos_store()["media_player.living_room_tv"]
    # The address must not be remembered as the trusted device for this key.
    assert stored["host"] == "192.0.2.10"
    assert stored["client_key"] == "keep-key"
    assert stored["device_id"] == "tv-uuid-1"


def test_webos_find_host_refuses_key_for_router_candidate_with_unknown_id(monkeypatch, tmp_path):
    """A router-named candidate resolved no stable id: the gate must not hand it
    the stored pairing key or remember its address while an id is on file."""
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)

    async def no_router():
        return {}

    async def hub_knows_nothing(_entity_id):
        return None

    async def no_rescan(_entity_id):
        return None

    async def router():
        return {"devices": {"aa": {"name": "LivingRoomTv", "ip": "192.0.2.77"}}}

    async def answers_rescanned_only(ip, port=8009):
        return ip == "192.0.2.77"  # the old remembered address is silent

    monkeypatch.setattr(tv_stage, "_router_status", router)
    monkeypatch.setattr(tv_stage, "_hub_entry_address", hub_knows_nothing)
    monkeypatch.setattr(tv_stage, "_hub_rescan_entry_address", no_rescan)
    monkeypatch.setattr(tv_stage, "_entity_ip", lambda *_a, **_k: asyncio.sleep(0, result=""))
    monkeypatch.setattr(tv_stage, "_port_open", answers_rescanned_only)
    tv_stage._webos_remember("media_player.living_room_tv", host="192.0.2.10", client_key="keep-key", device_id="tv-uuid-1")
    screen = {"entity_id": "media_player.living_room_tv", "name": "Living Room TV", "platform": "webos"}
    host, key = asyncio.run(tv_stage._webos_find_host(screen, "u", "t"))
    assert host == "192.0.2.77"
    # No id could be resolved for this candidate: no stored key, no remember.
    assert key is None
    stored = tv_stage._webos_store()["media_player.living_room_tv"]
    assert stored["host"] == "192.0.2.10"
    assert stored["client_key"] == "keep-key"
    assert stored["device_id"] == "tv-uuid-1"


def test_webos_find_host_refuses_key_when_hub_reports_no_id(monkeypatch, tmp_path):
    """The hub route may answer with a host but an empty id; with an id on file
    that unresolved candidate must not get the stored pairing key either."""
    monkeypatch.setattr(tv_stage, "TOKEN_DIR", tmp_path)

    async def no_router():
        return {}

    async def hub_returns_host_without_id(_entity_id):
        return {"host": "192.0.2.50", "id": ""}

    async def no_rescan(_entity_id):
        return None

    async def port_open(ip, port=8009):
        return ip == "192.0.2.50"

    monkeypatch.setattr(tv_stage, "_router_status", no_router)
    monkeypatch.setattr(tv_stage, "_hub_entry_address", hub_returns_host_without_id)
    monkeypatch.setattr(tv_stage, "_hub_rescan_entry_address", no_rescan)
    monkeypatch.setattr(tv_stage, "_entity_ip", lambda *_a, **_k: asyncio.sleep(0, result=""))
    monkeypatch.setattr(tv_stage, "_port_open", port_open)
    tv_stage._webos_remember("media_player.living_room_tv", host="192.0.2.10", client_key="keep-key", device_id="tv-uuid-1")
    screen = {"entity_id": "media_player.living_room_tv", "name": "Living Room TV", "platform": "webos"}
    host, key = asyncio.run(tv_stage._webos_find_host(screen, "u", "t"))
    assert host == "192.0.2.50"
    # An empty hub id proves nothing: no stored key, no remember.
    assert key is None
    stored = tv_stage._webos_store()["media_player.living_room_tv"]
    assert stored["host"] == "192.0.2.10"
    assert stored["client_key"] == "keep-key"
    assert stored["device_id"] == "tv-uuid-1"


def test_hub_entry_address_never_sends_secret_to_foreign_ha_url(monkeypatch):
    import aiohttp

    import services.common.hub_login as hub_login_module

    calls = []

    class FakeSession:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return False

        def get(self, url, headers=None, **kwargs):
            calls.append({"url": url, "headers": headers})
            raise OSError("no hub reachable")

    monkeypatch.setattr(aiohttp, "ClientSession", FakeSession)

    def fake_stack_login():
        return ("http://homehub.test:8123", "stack-secret")

    monkeypatch.setattr(hub_login_module, "stack_login", fake_stack_login)
    monkeypatch.setattr(tv_stage, "_router_status", lambda: asyncio.sleep(0, result={}))
    monkeypatch.setattr(tv_stage, "_entity_ip", lambda *_a, **_k: asyncio.sleep(0, result=""))

    screen = {"entity_id": "media_player.living_room_tv", "name": "Living Room TV", "platform": "webos"}
    # ha_url is a foreign address (person-typed in Settings): secret must NOT go there
    asyncio.run(tv_stage._webos_find_host(screen, "http://foreign-ha.example:8123", "ha-token"))
    assert len(calls) == 1
    assert calls[0]["url"] == "http://homehub.test:8123/hub/entry_address/media_player.living_room_tv"
    assert calls[0]["headers"].get("X-Internal-Secret") == "stack-secret"
    assert "foreign-ha.example" not in calls[0]["url"]
