"""Spoken media requests from a voice satellite (fast_media.py and the chat handler's fast path).

Every name is made up: a satellite in a made-up den with its own speaker, the den's TV,
and made-up artists and authors.
"""
from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from services.gateway import fast_media
from services.gateway import main as gateway_main
from services.gateway.intent_engine import IntentEngine

SAT = "assist_satellite.den_satellite"
SAT_SPEAKER = "media_player.den_satellite_speaker"
TV = "media_player.den_tv_cast"
KITCHEN = "media_player.kitchen_speaker"
SECRET = "made-up-internal-secret"


def _player(eid, name, state="idle"):
    return {"entity_id": eid, "state": state, "attributes": {"friendly_name": name}}


PLAYERS = [
    _player(SAT_SPEAKER, "Den Satellite Speaker"),
    _player(TV, "Den TV Chrome"),
    _player(KITCHEN, "Kitchen Speaker"),
]

VOICE = {"satellite": SAT, "media_player": SAT_SPEAKER, "area": "Den", "area_id": "den",
         "satellite_name": "Den Satellite"}


# --------------------------------------------------------------------------- the words


@pytest.mark.parametrize("query, cleaned, wake_words", [
    ("Can you play music?", "play music", None),
    ("Jarvis, could you please play some music for me", "play some music", ["Jarvis"]),
    ("Please play Example Band, Jarvis.", "play Example Band", ["Jarvis"]),
    ("I'd like you to play a song", "play a song", None),
    ("Hey Computer, play Example Band", "play Example Band", ["Hey Computer"]),
    # A device that may carry "Jarvis" in its name keeps it when wake words are not configured.
    ("Play brand in Lake on Office, Jarvis.", "Play brand in Lake on Office, Jarvis", None),
])
def test_filler_around_a_request_is_dropped(query, cleaned, wake_words):
    assert fast_media.strip_request_filler(query, wake_words=wake_words) == cleaned


@pytest.mark.parametrize("words, generic", [
    ("music", True), ("some music", True), ("a song", True), ("something", True), ("me some music", True),
    ("anything", True), ("", True), ("Example Band", False), ("relaxing music", False), ("Fake Hymns", False),
])
def test_a_request_that_names_no_music(words, generic):
    assert fast_media.is_generic_music(words) is generic


def test_the_search_words_never_include_the_question():
    assert gateway_main.extract_media_request("Can you play music?") == ("music", None)
    assert gateway_main.extract_media_request("Play brand in Lake on Office, Jarvis.") == ("brand in Lake", "Office, Jarvis")
    assert gateway_main.extract_media_request("Play Dork Diaries on this device.") == ("Dork Diaries", None)
    assert gateway_main.extract_media_request("Play Dork Diaries on this speaker") == ("Dork Diaries", None)


@pytest.mark.parametrize("query, kind, value, mine, latest", [
    ("Play my latest audiobook.", "resume", "", True, True),
    ("continue my audiobook", "resume", "", True, True),
    ("Resume my book", "resume", "", True, True),
    ("keep reading", "resume", "", True, True),
    ("continue the audiobook", "resume", "", False, True),
    ("Play the latest audio book by Ginny B. Jones.", "author", "Ginny B Jones", False, True),
    ("play the audiobook by Ann Fake", "author", "Ann Fake", False, False),
    ("Can you play an audiobook by Ann Fake please", "author", "Ann Fake", False, False),
    ("play Ann Fake's newest book", "author", "Ann Fake", False, True),
    ("play the next book in the Fake Saga series", "series", "Fake Saga", False, False),
    ("play The Silent Fakes audiobook", "title", "The Silent Fakes", False, False),
    ("play the audiobook The Silent Fakes", "title", "The Silent Fakes", False, False),
    ("play The Silent Fakes audiobook on this device", "title", "The Silent Fakes", False, False),
    ("Play Murder on the Fake Express audiobook", "title", "Murder on the Fake Express", False, False),
])
def test_audiobook_requests_are_read(query, kind, value, mine, latest):
    ask, device = fast_media.parse_audiobook_request(query)
    assert (ask.kind, ask.value, ask.mine, ask.latest, device) == (kind, value, mine, latest, None)


def test_a_device_is_split_off_only_when_it_is_one():
    known = {"den speaker"}
    ask, device = fast_media.parse_audiobook_request("play the audiobook by Ann Fake on the den speaker",
                                                     is_device=lambda d: d.lower() in known)
    assert (ask.kind, ask.value, device) == ("author", "Ann Fake", "den speaker")
    ask, device = fast_media.parse_audiobook_request("play the audiobook Murder on the Fake Express",
                                                     is_device=lambda d: d.lower() in known)
    assert (ask.kind, ask.value, device) == ("title", "Murder on the Fake Express", None)


@pytest.mark.parametrize("query", ["Can you play music?", "play Example Band", "play the jungle book",
                                   "pause", "what's on the den tv"])
def test_other_requests_are_not_audiobooks(query):
    assert fast_media.parse_audiobook_request(query) is None


def test_each_audiobook_request_goes_to_its_action():
    base = {"entity_id": SAT_SPEAKER}
    P = fast_media.audiobook_payload
    assert P(fast_media.AudiobookAsk("resume", mine=True), base) == {**base, "action": "resume"}
    assert P(fast_media.AudiobookAsk("author", "Ann Fake", latest=True), base) == \
        {**base, "action": "play_by", "author": "Ann Fake", "latest": True}
    assert P(fast_media.AudiobookAsk("series", "Fake Saga"), base) == \
        {**base, "action": "play_by", "series": "Fake Saga", "latest": False}
    assert P(fast_media.AudiobookAsk("title", "The Silent Fakes"), base) == \
        {**base, "action": "play", "query": "The Silent Fakes"}


def test_the_satellite_speaker_is_used_only_when_it_can_be():
    assert fast_media.satellite_player(VOICE, PLAYERS) == (SAT_SPEAKER, "idle")
    assert fast_media.satellite_player(VOICE, [p for p in PLAYERS if p["entity_id"] != SAT_SPEAKER]) == (None, None)
    gone = [{**p, "state": "unavailable"} if p["entity_id"] == SAT_SPEAKER else p for p in PLAYERS]
    assert fast_media.satellite_player(VOICE, gone) == (None, None)
    assert fast_media.satellite_player({"satellite": SAT}, PLAYERS) == (None, None)
    assert fast_media.satellite_player(None, PLAYERS) == (None, None)


@pytest.mark.parametrize("query, no_device", [
    ("turn it off", True), ("turn off the music", True), ("Jarvis, turn the speaker off", False),
    ("turn off the den TV", False), ("turn on the speaker", True),
])
def test_a_power_command_that_names_no_device(query, no_device):
    assert fast_media.power_names_no_device(query) is no_device


# --------------------------------------------------------------------------- the chat handler


class _Ctx:
    def __init__(self, resp):
        self.resp = resp

    async def __aenter__(self):
        return self.resp

    async def __aexit__(self, *a):
        return False


class _Either(_Ctx):
    def __await__(self):
        async def value():
            return self.resp
        return value().__await__()


def _resp(status, body):
    m = MagicMock()
    m.status = status
    m.json = AsyncMock(return_value=body)
    m.text = AsyncMock(return_value=json.dumps(body))
    m.release = AsyncMock()
    m.raise_for_status = MagicMock()
    return m


def _ask(monkeypatch, query, intent, *, voice=None, user="sam", players=PLAYERS, cache=None,
         reply="Done.", playback="this_device", confidence=0.99, identity=None, detail=None):
    """Send ``query`` as a satellite would; returns (spoken answer, [(execution path, payload)]).

    ``detail``: what the fake execution answer carries as its ``detail`` (a pending question's
    choice). A callable gets the request payload, so it can echo a value back the way
    execution's list handler echoes ``req.entity_id`` into ``detail.choice``.
    """
    executed: list = []

    class _Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def post(self, url, json=None, **kw):
            if "/execute/" not in url:
                return _Either(_resp(200, {}))
            executed.append((url.split("/execute", 1)[1], json))
            body = {"status": "SUCCESS", "message": reply}
            if detail is not None:
                body["detail"] = detail(json) if callable(detail) else detail
            return _Either(_resp(200, body))

        get = post

    def http_post(url, **kw):
        if url.endswith("/hub/conversation/triggers"):
            return _Ctx(_resp(200, {"matched": False}))
        raise AssertionError(f"the model or anything else must not be asked: {url}")

    sess = MagicMock()
    sess.post = MagicMock(side_effect=http_post)
    sess.get = MagicMock(side_effect=lambda url, **kw: _Ctx(_resp(200, {})))

    eng = IntentEngine()
    eng.update_entity_cache(players)
    monkeypatch.setattr(eng, "classify", lambda q: (intent, confidence))
    monkeypatch.setattr(gateway_main, "engine", eng)
    monkeypatch.setattr(gateway_main, "INTERNAL_SECRET", SECRET)
    monkeypatch.setattr(gateway_main, "get_http_client", lambda: sess)
    monkeypatch.setattr(gateway_main, "shared_http_client", lambda: _Client())
    monkeypatch.setattr(gateway_main, "fetch_ha_entities", AsyncMock(return_value=players))
    settings = {"voice_satellite_playback": playback}

    async def global_setting(key, default=""):
        return settings.get(key, "0.85")  # every other setting here is the fast path's threshold

    monkeypatch.setattr(gateway_main, "fetch_global_setting", global_setting)
    monkeypatch.setattr(gateway_main, "get_last_used_device", lambda u: {"entity_id": cache} if cache else None)
    monkeypatch.setattr(gateway_main, "set_last_used_device", lambda *a, **k: None)
    monkeypatch.setattr(gateway_main, "update_history", AsyncMock())
    monkeypatch.setattr(gateway_main, "_recognised_speaker", AsyncMock(return_value=None))
    monkeypatch.setattr(gateway_main, "_voice_for_reply", AsyncMock(return_value=None))
    monkeypatch.setattr(gateway_main, "_voice_teaching_reply", AsyncMock(return_value=None))
    monkeypatch.setattr(gateway_main, "_fast_drop_in_answer", AsyncMock(return_value=None))
    monkeypatch.setattr(gateway_main, "_fast_echo_bluetooth_answer", AsyncMock(return_value=None))
    from services.gateway import sentence_triggers

    monkeypatch.setattr(sentence_triggers, "ask_hub", AsyncMock(return_value=None))
    monkeypatch.setattr(gateway_main, "resolve_identity",
                        AsyncMock(return_value={"user": user, **(identity or {})}))
    body = {"query": query, "model": "any-model", "stream": False}
    if voice is not None:
        body["voice_context"] = dict(voice)
    r = TestClient(gateway_main.app).post("/api/chat", json=body, headers={
        "Authorization": "Bearer made-up-key", "X-Internal-Secret": SECRET})
    assert r.status_code == 200, r.text
    return r.json()["message"]["content"], executed


def test_play_music_at_a_satellite_plays_on_its_own_speaker_not_the_last_tv(monkeypatch):
    said, executed = _ask(monkeypatch, "Can you play music?", "play_media", voice=VOICE, cache=TV)
    assert said == "Done."
    [(path, payload)] = executed
    assert path == "/media/play"
    assert payload["entity_id"] == SAT_SPEAKER
    assert payload["query"] is None and payload["media_type"] == "music"  # never a search for the question


def test_play_request_on_this_device_uses_the_satellite_speaker(monkeypatch):
    for query in ("Play Example Band on this device", "Play Example Band on this speaker"):
        _, executed = _ask(monkeypatch, query, "play_media", voice=VOICE, cache=TV)
        [(path, payload)] = executed
        assert path == "/media/play"
        assert payload["entity_id"] == SAT_SPEAKER
        assert payload["query"] == "Example Band"
        assert payload["device_name"] != "this device"


def test_audiobook_request_on_this_device_uses_the_satellite_speaker(monkeypatch):
    _, executed = _ask(monkeypatch, "Play The Silent Fakes audiobook on this device", "play_media",
                       voice=VOICE, cache=TV)
    [(path, payload)] = executed
    assert path == "/audiobookshelf"
    assert payload["action"] == "play" and payload["query"] == "The Silent Fakes"
    assert payload["entity_id"] == SAT_SPEAKER
    assert payload["device_name"] != "this device"


def test_resolved_credentials_keep_the_audiobookshelf_api_key():
    from services.gateway.schemas import ResolvedCredentials

    creds = ResolvedCredentials.model_validate({
        "user": "madelyn",
        "audiobookshelf_url": "http://abs.example.test",
        "audiobookshelf_user": "madelyn",
        "audiobookshelf_api_key": "madelyn-abs-key",
        "mass_url": "http://ma.example.test:8095",
        "mass_token": "madelyn-ma-token",
    })
    dumped = creds.model_dump()
    assert dumped["audiobookshelf_api_key"] == "madelyn-abs-key"
    assert dumped["audiobookshelf_user"] == "madelyn"
    assert dumped["mass_token"] == "madelyn-ma-token"


def test_voice_request_passes_saved_audiobookshelf_key_and_url_to_execution(monkeypatch):
    _, executed = _ask(
        monkeypatch, "Play the Dork Diaries audiobook", "play_media",
        voice=VOICE, cache=TV,
        identity={
            "audiobookshelf_url": "http://abs.example.test",
            "audiobookshelf_user": "madelyn",
            "audiobookshelf_api_key": "madelyn-abs-key",
            "mass_url": "http://ma.example.test:8095",
            "mass_token": "madelyn-ma-token",
        },
    )
    [(path, payload)] = executed
    assert path == "/audiobookshelf"
    assert payload["entity_id"] == SAT_SPEAKER
    ctx = payload["user_context"]
    assert ctx["audiobookshelf_url"] == "http://abs.example.test"
    assert ctx["audiobookshelf_api_key"] == "madelyn-abs-key"
    assert ctx["mass_token"] == "madelyn-ma-token"


def test_clear_play_request_below_classifier_threshold_still_uses_the_fast_path(monkeypatch):
    _, executed = _ask(monkeypatch, "Can you play Junie B. Jones?", "play_media", voice=VOICE,
                       cache=TV, confidence=0.504)
    [(path, payload)] = executed
    assert path == "/media/play"
    assert payload["entity_id"] == SAT_SPEAKER
    assert payload["query"] == "Junie B. Jones"
    assert payload["search_everywhere"] is True


def test_a_named_device_still_wins_over_the_satellite(monkeypatch):
    _, executed = _ask(monkeypatch, "Play Example Band on the kitchen speaker", "play_media", voice=VOICE, cache=TV)
    [(_, payload)] = executed
    assert payload["entity_id"] == KITCHEN and payload["query"] == "Example Band"


def test_without_a_satellite_speaker_the_room_is_asked_not_the_last_player(monkeypatch):
    """No device named at a voice satellite without its own speaker: the satellite's room decides.

    The household's last-used player, some other room's, e.g. an office one, is never the default.
    """
    voice = {k: v for k, v in VOICE.items() if k != "media_player"}
    _, executed = _ask(monkeypatch, "play Example Band", "play_media", voice=voice, cache=TV)
    [(_, payload)] = executed
    assert payload["entity_id"] is None
    assert payload["device_name"] == "Den"


def test_no_device_named_never_reaches_a_previously_active_other_room(monkeypatch):
    """A satellite without its own speaker and an office player that was playing before: the den still plays."""
    office = _player("media_player.office_denon", "Office Denon AV")
    voice = {k: v for k, v in VOICE.items() if k != "media_player"}
    _, executed = _ask(monkeypatch, "play Example Band", "play_media", voice=voice, players=[*PLAYERS, office],
                       cache=office["entity_id"])
    [(_, payload)] = executed
    assert payload["entity_id"] is None and payload["device_name"] == "Den"


def test_the_local_room_named_is_the_initiating_device_not_another_room(monkeypatch):
    """'Play music in the den' at the den: the den's own device plays, not an office one named Denon."""
    office = _player("media_player.office_denon", "Office Denon AV")
    _, executed = _ask(monkeypatch, "play some music in the den", "play_media", voice=VOICE,
                       players=[*PLAYERS, office], cache=office["entity_id"])
    [(path, payload)] = executed
    assert path == "/media/play"
    assert payload["entity_id"] == SAT_SPEAKER
    assert payload["query"] is None and payload["media_type"] == "music"


def test_the_local_room_named_without_a_satellite_speaker_stays_in_the_room(monkeypatch):
    """'Play music in the den' at the den without a usable own speaker: the den's device, never the office."""
    office = _player("media_player.office_denon", "Office Denon AV")
    voice = {k: v for k, v in VOICE.items() if k != "media_player"}
    _, executed = _ask(monkeypatch, "play some music in the den", "play_media", voice=voice,
                       players=[*PLAYERS, office], cache=office["entity_id"])
    [(_, payload)] = executed
    assert payload["entity_id"] is None
    assert payload["device_name"] == "den"


def test_another_room_named_still_wins(monkeypatch):
    """'Play music in the office' from the den: the office device was asked for explicitly."""
    office = _player("media_player.office_denon", "Office Denon AV")
    _, executed = _ask(monkeypatch, "play some music in the office", "play_media", voice=VOICE,
                       players=[*PLAYERS, office], cache=SAT_SPEAKER)
    [(_, payload)] = executed
    assert payload["entity_id"] == office["entity_id"]


def test_a_media_player_claimed_by_an_outside_caller_is_ignored(monkeypatch):
    """voice_context is trusted only with the internal secret: without it the last player is used."""
    monkeypatch.setattr(gateway_main, "INTERNAL_SECRET", SECRET)
    body = {"voice_context": dict(VOICE)}
    assert gateway_main._voice_context_from(SimpleNamespace(headers={"X-Internal-Secret": "wrong"}), body) is None
    ctx = gateway_main._voice_context_from(SimpleNamespace(headers={"X-Internal-Secret": SECRET}),
                                           {"voice_context": dict(VOICE)})
    assert ctx["media_player"] == SAT_SPEAKER
    for bad in ("light.den", "media_player.Den Speaker", "media_player.", 3):
        ctx = gateway_main._voice_context_from(SimpleNamespace(headers={"X-Internal-Secret": SECRET}),
                                               {"voice_context": {**VOICE, "media_player": bad}})
        assert "media_player" not in ctx, bad


def test_pause_at_a_satellite_pauses_its_speaker_when_it_plays(monkeypatch):
    players = [_player(SAT_SPEAKER, "Den Satellite Speaker", "playing"), _player(TV, "Den TV Chrome", "playing")]
    _, executed = _ask(monkeypatch, "pause", "pause_media", voice=VOICE, players=players, cache=TV)
    [(path, payload)] = executed
    assert path == "/media/transport" and payload["entity_id"] == SAT_SPEAKER


def test_pause_at_a_satellite_reaches_what_plays_when_its_speaker_is_quiet(monkeypatch):
    players = [_player(SAT_SPEAKER, "Den Satellite Speaker", "idle"), _player(TV, "Den TV Chrome", "playing")]
    _, executed = _ask(monkeypatch, "pause", "pause_media", voice=VOICE, players=players, cache=TV)
    [(_, payload)] = executed
    assert payload["entity_id"] == TV


def test_turn_off_the_music_at_a_satellite_is_its_own_speaker(monkeypatch):
    players = [_player(SAT_SPEAKER, "Den Satellite Speaker", "playing"), _player(TV, "Den TV Chrome", "on")]
    _, executed = _ask(monkeypatch, "turn off the music", "turn_off", voice=VOICE, players=players, cache=TV)
    [(_, payload)] = executed
    assert payload["entity_id"] == SAT_SPEAKER


def test_an_audiobook_by_an_author_goes_to_audiobookshelf(monkeypatch):
    _, executed = _ask(monkeypatch, "Play the latest audio book by Ginny B. Jones.", "play_media", voice=VOICE,
                       user="household")
    [(path, payload)] = executed
    assert path == "/audiobookshelf"
    assert payload["action"] == "play_by" and payload["author"] == "Ginny B Jones" and payload["latest"] is True
    assert payload["entity_id"] == SAT_SPEAKER


def test_my_audiobook_from_someone_recognised_resumes(monkeypatch):
    _, executed = _ask(monkeypatch, "Play my latest audiobook.", "play_media", voice=VOICE, user="sam")
    [(path, payload)] = executed
    assert path == "/audiobookshelf" and payload["action"] == "resume" and payload["entity_id"] == SAT_SPEAKER


def test_my_audiobook_from_an_unrecognised_voice_says_so(monkeypatch):
    said, executed = _ask(monkeypatch, "Play my latest audiobook.", "play_media", voice=VOICE, user="household")
    assert executed == []
    assert "didn't recognise your voice" in said and "learn my voice" in said


def test_playback_setting_last_used_keeps_the_household_player(monkeypatch):
    _, executed = _ask(monkeypatch, "play Example Band", "play_media", voice=VOICE, cache=TV, playback="last_used")
    [(_, payload)] = executed
    assert payload["entity_id"] == TV


def test_playback_setting_this_device_is_the_default_and_a_bad_value_falls_back_to_it(monkeypatch):
    for value in ("this_device", "", "somewhere_else"):
        _, executed = _ask(monkeypatch, "play Example Band", "play_media", voice=VOICE, cache=TV, playback=value)
        [(_, payload)] = executed
        assert payload["entity_id"] == SAT_SPEAKER, value


def test_an_audiobook_asked_at_a_satellite_plays_on_its_speaker(monkeypatch):
    _, executed = _ask(monkeypatch, "play the latest audiobook by Example Author", "play_media", voice=VOICE, cache=TV)
    [(path, payload)] = executed
    assert path.endswith("audiobookshelf") and payload.get("entity_id") == SAT_SPEAKER


def test_by_the_artist_fillers_are_dropped_from_a_named_request():
    # 2026-11-24: "Play up by the artist, <names>" searched for an artist called "the artist, <names>".
    from services.gateway.fast_media import parse_music_request

    assert parse_music_request("Play up by the artist, Forest Fenn and Connor Pike.").query == \
        "up by Forest Fenn and Connor Pike"
    assert parse_music_request("Play the song called Up by the artist Forrest Fenn and Connor Pike.").query == \
        "song called Up by Forrest Fenn and Connor Pike"
    assert parse_music_request("Play Harbor by the band Example Band").query == "Harbor by Example Band"


# --------------------------------------------------------------------------- listing the books


@pytest.fixture
def _redis(monkeypatch):
    """Pending media questions live in redis; a fake keeps them inside this test."""
    import fakeredis

    from services.gateway import cache

    monkeypatch.setattr(cache, "_redis", fakeredis.FakeRedis(decode_responses=True))


BOOK_TITLES = [
    "Tales from a Not-So-Popular Girl",
    "Tales from a Not-So-Fabulous Life",
    "Tales from a Not-So-Happy Heartbreaker",
    "Tales from a Not-So-Glam Summer Star",
    "Tales from a Not-So-Perfect Boyfriend",
    "Tales from a Not-So-Best Friend Forever",
    "Tales from a Not-So-Posh Paris Plan",
    "Tales from a Not-So-Grad School Goals",
]


def _list_choice(count=len(BOOK_TITLES)):
    """What execution answers a list request with: one option per book, as the handler builds it."""
    options = []
    for i, title in enumerate(BOOK_TITLES[:count], 1):
        words = title.lower().replace("-", " ").split()
        options.append({
            "label": title,
            "words": list(dict.fromkeys([*words, " ".join(words)])),
            "pick": {"source": "audiobookshelf", "kind": "audiobook", "title": title,
                     "ident": f"book-{i}", "by": "Rachel Russell", "score": 1.0, "extra": {}},
        })
    return {"list": True, "query": "Dork Diaries", "entity_id": SAT_SPEAKER, "options": options}


@pytest.mark.parametrize("query, name", [
    ("list all the Dork Diaries books", "Dork Diaries"),
    ("list the Dork Diaries books", "Dork Diaries"),
    ("list Dork Diaries books", "Dork Diaries"),
    ("list all the books by Jeff Kinney", "Jeff Kinney"),
    ("list the audiobooks in the Dork Diaries series", "Dork Diaries"),
    ("what Dork Diaries books do we have", "Dork Diaries"),
    ("which audiobooks by Jeff Kinney do we have", "Jeff Kinney"),
    ("what books do we have by Jeff Kinney", "Jeff Kinney"),
    ("Jarvis, can you list all the Dork Diaries books please?", "Dork Diaries"),
])
def test_audiobook_list_requests_are_read(query, name):
    wakes = ["Jarvis"] if query.startswith("Jarvis") else None
    ask, device = fast_media.parse_audiobook_list_request(query, wake_words=wakes)
    assert (ask.kind, ask.value, device) == ("list", name, None)


@pytest.mark.parametrize("query", [
    "play Dork Diaries audiobook",          # one book, not a list
    "play the audiobook by Jeff Kinney",
    "what books do we have",                # no name to list
    "list books",
    "list my books",
    "read my book",
])
def test_a_play_or_a_nameless_request_is_not_a_list(query):
    assert fast_media.parse_audiobook_list_request(query) is None


def test_a_list_request_splits_off_a_device_only_when_it_is_one():
    known = {"den speaker"}
    ask, device = fast_media.parse_audiobook_list_request(
        "list the Dork Diaries books on the den speaker", is_device=lambda d: d.lower() in known)
    assert (ask.kind, ask.value, device) == ("list", "Dork Diaries", "den speaker")
    # An "on" phrase that is no device keeps the request unparsed rather than misrouting it.
    assert fast_media.parse_audiobook_list_request(
        "list the Dork Diaries books on the shelf", is_device=lambda d: d.lower() in known) is None


def test_a_list_request_goes_to_the_list_by_action():
    base = {"entity_id": SAT_SPEAKER}
    payload = fast_media.audiobook_payload(fast_media.AudiobookAsk("list", "Dork Diaries"), base)
    assert payload == {**base, "action": "list_by", "name": "Dork Diaries", "limit": fast_media.LIST_LIMIT}


def test_a_list_request_at_a_satellite_lists_on_its_own_speaker(monkeypatch, _redis):
    choice = _list_choice()
    said, executed = _ask(monkeypatch, "List all the Dork Diaries books", "play_media", voice=VOICE,
                          cache=TV, reply="I found 8 audiobooks.", detail={"route": "ask", "choice": choice})
    assert said == "I found 8 audiobooks."
    [(path, payload)] = executed
    assert path == "/audiobookshelf"
    assert payload["action"] == "list_by" and payload["name"] == "Dork Diaries"
    assert payload["limit"] == fast_media.LIST_LIMIT
    assert payload["entity_id"] == SAT_SPEAKER
    # The list is remembered as a pending question: its answer plays here.
    assert fast_media.pending_choice("sam")["entity_id"] == SAT_SPEAKER


def test_a_list_on_a_named_device_plays_the_answer_there(monkeypatch, _redis):
    # "List all the Dork Diaries books on the den TV": the den TV, not the satellite's own
    # speaker (no play verb, so the device is found only by the list parse), and the answer
    # plays there too. Execution echoes the asked-for player into detail.choice.
    _, executed = _ask(
        monkeypatch, "List all the Dork Diaries books on the den TV", "play_media", voice=VOICE,
        cache=TV, reply="I found 8 audiobooks.",
        detail=lambda payload: {"route": "ask",
                                "choice": {**_list_choice(), "entity_id": payload["entity_id"]}})
    [(path, payload)] = executed
    assert path == "/audiobookshelf"
    assert payload["action"] == "list_by" and payload["name"] == "Dork Diaries"
    assert payload["entity_id"] == TV
    assert payload["device_name"] == "den TV"
    assert fast_media.pending_choice("sam")["entity_id"] == TV
    _, executed = _ask(monkeypatch, "Number two", "unknown", voice=VOICE, cache=TV, reply="Playing it.")
    [(path, payload)] = executed
    assert path == "/media/play"
    assert payload["pick"]["ident"] == "book-2"
    assert payload["entity_id"] == TV  # the device the list was asked for, never another one


@pytest.mark.parametrize("answer, ident", [
    ("Number two.", "book-2"),
    ("number 2", "book-2"),
    ("book 2", "book-2"),
    ("2", "book-2"),
    ("the second one", "book-2"),
    ("third", "book-3"),
    ("the third one", "book-3"),
    ("fourth", "book-4"),
    ("last", "book-8"),
    ("Tales from a Not-So-Grad School Goals", "book-8"),
])
def test_a_list_answer_by_number_or_title_plays_that_book(monkeypatch, _redis, answer, ident):
    fast_media.remember_choice("sam", _list_choice())
    said, executed = _ask(monkeypatch, answer, "unknown", voice=VOICE, cache=TV, reply="Playing it.")
    assert said == "Playing it."
    [(path, payload)] = executed
    assert path == "/media/play"
    assert payload["pick"]["ident"] == ident
    # The book plays on the device that asked for the list, never another one.
    assert payload["entity_id"] == SAT_SPEAKER
    assert payload["query"] == "Dork Diaries" and payload["search_everywhere"] is True
    assert fast_media.pending_choice("sam") is None


def test_a_number_beyond_the_list_names_nothing():
    # A number names an option only when the list has it: past the list ("25") and "0"
    # return None, whatever the list's length, and no KeyError is raised for digits.
    choice = {
        "options": [
            {"label": "Alpha One", "words": ["alpha", "one"], "pick": {"ident": "a"}},
            {"label": "Beta Two", "words": ["beta", "two"], "pick": {"ident": "b"}},
        ],
    }
    for answer in ("0", "3", "11", "15", "99", "number 11", "book 20"):
        assert fast_media.match_choice(answer, choice) is None


def test_numbers_up_to_the_list_limit_are_taken_even_past_the_ordinal_words():
    # LIST_LIMIT is 20: "book 20" and "number 11" pick those options; the number words
    # ("eleven", "twenty") and the ordinals agree with them.
    titles = [f"Tales from a Not-So-Fake Story #{i}" for i in range(1, 21)]
    options = [{"label": t, "words": list(dict.fromkeys(t.lower().replace("-", " ").split())),
                "pick": {"source": "audiobookshelf", "kind": "audiobook", "title": t,
                         "ident": f"book-{i}", "by": "Rachel Russell", "score": 1.0, "extra": {}}}
               for i, t in enumerate(titles, 1)]
    twenty = {"list": True, "query": "Dork Diaries", "entity_id": SAT_SPEAKER, "options": options}
    for answer, ident in (("11", "book-11"), ("number 11", "book-11"), ("book 20", "book-20"),
                          ("number eleven", "book-11"), ("book eleven", "book-11"),
                          ("eleven", "book-11"), ("twenty", "book-20"),
                          ("twentieth", "book-20"), ("the eleventh one", "book-11"),
                          ("option 12", "book-12")):
        assert fast_media.match_choice(answer, twenty)["pick"]["ident"] == ident, answer
    assert fast_media.match_choice("25", twenty) is None


@pytest.mark.parametrize("answer, ident", [
    ("2", "book-2"),
    ("number two", "book-2"),
    ("the second one", "book-2"),
    ("book 4", "book-4"),
    ("Tales from a Not-So-Happy Heartbreaker", "book-3"),
])
def test_a_four_book_list_answer_by_number_or_title_plays_that_book(monkeypatch, _redis, answer, ident):
    # A short series list: the number or the title picks that book, on the player the
    # list was asked for (the satellite's own speaker here).
    fast_media.remember_choice("sam", _list_choice(4))
    said, executed = _ask(monkeypatch, answer, "unknown", voice=VOICE, cache=TV, reply="Playing it.")
    assert said == "Playing it."
    [(path, payload)] = executed
    assert path == "/media/play"
    assert payload["pick"]["ident"] == ident
    assert payload["entity_id"] == SAT_SPEAKER
    assert fast_media.pending_choice("sam") is None


def test_play_the_third_book_is_still_an_answer(monkeypatch, _redis):
    # "play" opens the answer; "third" names the option; the book is played, not searched again.
    fast_media.remember_choice("sam", _list_choice())
    _, executed = _ask(monkeypatch, "Play the third book", "unknown", voice=VOICE, cache=TV, reply="Playing it.")
    [(path, payload)] = executed
    assert path == "/media/play" and payload["pick"]["ident"] == "book-3"


def test_a_new_request_is_not_taken_as_a_list_answer(monkeypatch, _redis):
    fast_media.remember_choice("sam", _list_choice())
    _said, executed = _ask(monkeypatch, "What time is it?", "unknown", voice=VOICE, cache=TV)
    assert executed == []
    assert fast_media.pending_choice("sam") is None  # dropped, not kept for the model


def test_a_list_choice_is_asked_about_briefly(monkeypatch, _redis):
    # An answer that names no option is asked about once, without reading every title back.
    fast_media.remember_choice("sam", _list_choice())
    said, executed = _ask(monkeypatch, "Hmm.", "unknown", voice=VOICE, cache=TV)
    assert executed == []
    assert said == "Sorry, which one did you mean? Say its number or the title."
    assert fast_media.pending_choice("sam")["reasked"] is True


# --------------------------------------------------------------------------- chapters of a book


@pytest.mark.parametrize("query, title, number", [
    ("Play Chapter 5 of Wild at Heart", "Wild at Heart", 5),
    ("play Wild at Heart chapter 5", "Wild at Heart", 5),
    ("Can you play Chapter Five of Wild at Heart please?", "Wild at Heart", 5),
    ("Play the fifth chapter of Wild at Heart", "Wild at Heart", 5),
    ("Jarvis, can you resume chapter 12 of The Long Road please", "The Long Road", 12),
    ("Start chapter twenty-one of The Long Road", "The Long Road", 21),
    ("play chapter IV of The Long Road", "The Long Road", 4),
    ("Listen to chapter 3rd of The Long Road", "The Long Road", 3),
    ("play the 7th chapter of The Long Road", "The Long Road", 7),
    ("Replay chapter 2 from The Long Road", "The Long Road", 2),
    ("play Wild at Heart, chapter 5", "Wild at Heart", 5),
])
def test_a_book_chapter_request_is_read(query, title, number):
    wakes = ["Jarvis"] if query.startswith("Jarvis") else None
    ask, device = fast_media.parse_audiobook_request(query, wake_words=wakes)
    assert (ask.kind, ask.value, ask.chapter, device) == ("chapter", title, number, None)
    assert fast_media.is_audiobook_chapter_request(query, wake_words=wakes) is True


def test_a_chapter_request_splits_off_a_device_only_when_it_is_one():
    known = {"den speaker"}
    ask, device = fast_media.parse_audiobook_request(
        "play chapter 5 of Wild at Heart on the den speaker", is_device=lambda d: d.lower() in known)
    assert (ask.kind, ask.value, ask.chapter, device) == ("chapter", "Wild at Heart", 5, "den speaker")
    # An "on" phrase that is no device keeps the request's own words rather than misrouting it.
    ask, device = fast_media.parse_audiobook_request(
        "play chapter 5 of Murder on the Fake Express", is_device=lambda d: d.lower() in known)
    assert (ask.kind, ask.value, ask.chapter, device) == ("chapter", "Murder on the Fake Express", 5, None)


@pytest.mark.parametrize("query", [
    "next chapter",
    "previous chapter",
    "go to chapter 5",
    "jump to chapter 5",
    "read chapter 5 of Wild at Heart",
    "play chapter 5",                       # no book named: not a book chapter request
    "play next chapter",
    "play my latest audiobook",
    "play the audiobook by Ann Fake",
    "play Example Band",
    "play the jungle book",
    "play chapter i liked it",
])
def test_transport_and_read_aloud_phrases_are_not_book_chapter_requests(query):
    assert fast_media.is_audiobook_chapter_request(query) is False
    # The chapter transport and the read-aloud flow keep their own parses.
    if query in ("next chapter", "previous chapter", "go to chapter 5", "jump to chapter 5",
                 "read chapter 5 of Wild at Heart", "play chapter 5", "play chapter i liked it"):
        assert fast_media.parse_audiobook_request(query) is None


def test_a_chapter_request_goes_to_a_play_action_with_the_chapter():
    base = {"entity_id": SAT_SPEAKER}
    payload = fast_media.audiobook_payload(fast_media.AudiobookAsk("chapter", "Wild at Heart", chapter=5), base)
    assert payload == {**base, "action": "play", "query": "Wild at Heart", "chapter": 5}


def test_a_book_chapter_request_reaches_audiobookshelf_with_the_chapter(monkeypatch):
    # Not a music search: the sentence never reaches /media/play with "Chapter 5 of ..."
    # as its query (the bug this fixes answered "media could not be found").
    _, executed = _ask(monkeypatch, "Play Chapter 5 of Wild at Heart", "play_media", voice=VOICE, cache=TV)
    [(path, payload)] = executed
    assert path == "/audiobookshelf"
    assert payload["action"] == "play" and payload["query"] == "Wild at Heart" and payload["chapter"] == 5
    assert payload["entity_id"] == SAT_SPEAKER


def test_starting_a_chapter_below_the_classifier_threshold_still_uses_the_fast_path(monkeypatch):
    # "Start"/"resume"/"replay"/"restart" are not the clear play requests is_clear_play_request
    # recognises: the chapter parse alone routes them, before the classifier has scored them.
    for query in ("Start chapter 5 of Wild at Heart", "Resume chapter 5 of Wild at Heart",
                  "Replay chapter 5 of Wild at Heart"):
        _, executed = _ask(monkeypatch, query, "unknown", voice=VOICE, cache=TV, confidence=0.1)
        [(path, payload)] = executed
        assert path == "/audiobookshelf", query
        assert payload["query"] == "Wild at Heart" and payload["chapter"] == 5


def test_a_chapter_request_at_a_satellite_plays_on_its_own_speaker(monkeypatch):
    _, executed = _ask(monkeypatch, "Play chapter 5 of Wild at Heart on this device", "play_media",
                       voice=VOICE, cache=TV)
    [(path, payload)] = executed
    assert path == "/audiobookshelf"
    assert payload["query"] == "Wild at Heart" and payload["chapter"] == 5
    assert payload["entity_id"] == SAT_SPEAKER
    assert payload["device_name"] != "this device"


@pytest.mark.parametrize("query, cleaned", [
    ("Hey Computer, play Dork Diaries 4.", "play Dork Diaries 4"),
    ("Computer, play Dork Diaries 4.", "play Dork Diaries 4"),
    ("Hey Computer, search ABS for Dork Diaries 4", "search ABS for Dork Diaries 4"),
    ("Hi Computer, search Music Assistant for Moon Garden", "search Music Assistant for Moon Garden"),
])
def test_bare_wake_words_are_stripped(query, cleaned):
    wakes = ["Hey Computer", "Computer", "Hi Computer"]
    assert fast_media.strip_request_filler(query, wake_words=wakes) == cleaned
    assert fast_media.strip_wake_words(query, wake_words=wakes).rstrip(".!?") == cleaned


def test_wake_words_are_dynamic_not_hardcoded_to_jarvis():
    assert fast_media.strip_wake_words("Hey Jarvis, play Dork Diaries 4.", wake_words=["Hey Computer"]) == "Hey Jarvis, play Dork Diaries 4."
    assert fast_media.strip_wake_words("Hey Computer, play Dork Diaries 4.", wake_words=["Hey Computer"]) == "play Dork Diaries 4."


def test_wake_word_removed_mid_request():
    wakes = ["Hey Computer", "Computer"]
    assert fast_media.strip_wake_words("Hey Computer, search ABS for Dork Diaries 4 Computer", wake_words=wakes) == "search ABS for Dork Diaries 4"


@pytest.mark.parametrize("query, source, value", [
    ("Hey Computer, search ABS for Dork Diaries 4", "audiobookshelf", "Dork Diaries 4"),
    ("Computer, find book The Silent Fakes", "audiobookshelf", "The Silent Fakes"),
    ("look up Dork Diaries 4 in audiobooks", "audiobookshelf", "Dork Diaries 4"),
    ("search Music Assistant for Moon Garden", "media", "Moon Garden"),
    ("search music for Moon Garden", "media", "Moon Garden"),
    ("search for songs by Example Band", "media", "Example Band"),
])
def test_media_search_requests_are_read(query, source, value):
    wakes = ["Hey Computer", "Computer"]
    parsed = fast_media.parse_media_search_request(query, wake_words=wakes)
    assert parsed is not None
    assert (parsed[0].source, parsed[0].query) == (source, value)


@pytest.mark.parametrize("query", ["play Dork Diaries 4", "find my phone", "find a restaurant", "search music"])
def test_non_search_requests_are_not_media_searches(query):
    assert fast_media.parse_media_search_request(query) is None


def test_wake_word_abs_search_uses_fast_path_not_model(monkeypatch):
    def detail(payload):
        return {"choice": {"list": False, "query": payload["query"], "entity_id": SAT_SPEAKER,
                           "options": [{"label": "Tales from a Not-So-Graceful Ice Princess",
                                        "pick": {"source": "audiobookshelf", "kind": "audiobook",
                                                 "title": "Tales from a Not-So-Graceful Ice Princess",
                                                 "ident": "b4"}}]}}

    voice = {**VOICE, "wake_words": ["Hey Computer"]}
    spoken, executed = _ask(monkeypatch, "Hey Computer, search ABS for Dork Diaries 4", "unknown",
                            voice=voice, cache=TV, confidence=0.1, reply="Found 1 result(s).", detail=detail)
    assert spoken == "I found Tales from a Not-So-Graceful Ice Princess. Do you want me to play it?"
    assert len(executed) == 1
    path, payload = executed[0]
    assert path == "/audiobookshelf"
    assert payload["action"] == "search" and payload["query"] == "Dork Diaries 4"
    assert payload["entity_id"] == SAT_SPEAKER


def test_wake_word_media_search_uses_fast_path_not_model(monkeypatch):
    def detail(payload):
        return {"choice": {"list": False, "query": payload["query"], "entity_id": SAT_SPEAKER,
                           "options": [{"label": "Moon Garden", "pick": {"source": "music_assistant",
                                                                        "kind": "album", "title": "Moon Garden",
                                                                        "ident": "uri://moon"}}]}}

    voice = {**VOICE, "wake_words": ["Hey Computer"]}
    spoken, executed = _ask(monkeypatch, "Hey Computer, search Music Assistant for Moon Garden", "unknown",
                            voice=voice, cache=TV, confidence=0.1, reply="Found one.", detail=detail)
    assert spoken == "I found Moon Garden. Do you want me to play it?"
    assert len(executed) == 1
    path, payload = executed[0]
    assert path == "/media/search"
    assert payload["query"] == "Moon Garden"
    assert payload["entity_id"] == SAT_SPEAKER
