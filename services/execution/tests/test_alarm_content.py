"""Rich alarm content: validation, labels and per-cycle building (no network)."""

from services.execution.handlers.alarm_content import (
    FUNNY_LINES,
    KIND_LABELS,
    MAX_CONTENT_ITEMS,
    MAX_TTS_TEXT_LEN,
    ContentResolvers,
    build_cycle,
    content_labels,
    validate_alarm_content,
)


def test_nothing_configured_is_an_empty_sequence():
    assert validate_alarm_content(None) == ([], None)
    assert validate_alarm_content([]) == ([], None)


def test_every_kind_is_accepted_and_order_is_kept():
    items = [
        {"kind": "weather"},
        {"kind": "calendar"},
        {"kind": "funny"},
        {"kind": "chime", "sound": "classic_alarm"},
        {"kind": "music", "playlist": "Morning Coffee"},
        {"kind": "tts", "text": "Good morning, the coffee is ready."},
    ]
    normalised, error = validate_alarm_content(items)
    assert error is None
    assert [i["kind"] for i in normalised] == ["weather", "calendar", "funny", "chime", "music", "tts"]
    assert normalised[3]["sound"] == "classic_alarm"
    assert normalised[4]["playlist"] == "Morning Coffee"
    assert normalised[5]["text"] == "Good morning, the coffee is ready."


def test_kinds_are_case_insensitive_and_unknown_options_are_dropped():
    normalised, error = validate_alarm_content([{"kind": "FUNNY", "volume": 9}])
    assert error is None
    assert normalised == [{"kind": "funny"}]


def test_a_sequence_that_is_not_a_list_is_refused():
    assert validate_alarm_content("weather")[1]
    assert "list" in validate_alarm_content({"kind": "weather"})[1]


def test_an_unknown_kind_names_the_ones_it_accepts():
    _, error = validate_alarm_content([{"kind": "horoscope"}])
    assert error and "horoscope" in error and "weather" in error and "music" in error


def test_too_many_items_is_refused():
    too_many = [{"kind": "funny"}] * (MAX_CONTENT_ITEMS + 1)
    _, error = validate_alarm_content(too_many)
    assert error and str(MAX_CONTENT_ITEMS) in error


def test_a_custom_message_needs_text_and_a_bounded_length():
    _, missing = validate_alarm_content([{"kind": "tts"}])
    assert missing and "text" in missing
    _, empty = validate_alarm_content([{"kind": "tts", "text": "   "}])
    assert empty
    _, too_long = validate_alarm_content([{"kind": "tts", "text": "x" * (MAX_TTS_TEXT_LEN + 1)}])
    assert too_long and str(MAX_TTS_TEXT_LEN) in too_long
    ok, error = validate_alarm_content([{"kind": "tts", "text": "x" * MAX_TTS_TEXT_LEN}])
    assert error is None and len(ok[0]["text"]) == MAX_TTS_TEXT_LEN


def test_labels_are_nice_for_every_kind():
    assert KIND_LABELS["weather"] == "Weather"
    labels = content_labels(validate_alarm_content([
        {"kind": "weather"},
        {"kind": "chime", "sound": "birds"},
        {"kind": "music", "artist": "Nina Simone"},
        {"kind": "tts", "text": "Wake up, sleepy head"},
    ])[0])
    assert labels == ["Weather", "Chime (birds)", "Music (Nina Simone)", "Custom message (Wake up, sleepy head)"]
    assert content_labels(None) == []


class FakeResolvers(ContentResolvers):
    def __init__(self, *, weather=None, calendar=None, music=None, funny=None):
        self._weather = weather
        self._calendar = calendar
        self._music = music
        self._funny = funny

    async def weather_call(self):
        return self._weather

    async def calendar_call(self):
        return self._calendar


def _resolvers(*, weather=None, calendar=None, music=None, funny=None):
    async def _w():
        if isinstance(weather, Exception):
            raise weather
        return weather

    async def _c():
        if isinstance(calendar, Exception):
            raise calendar
        return calendar

    async def _m(item):
        return music

    return ContentResolvers(
        weather=_w,
        calendar=_c,
        music_uri=_m,
        funny=funny,
    )


async def test_a_full_cycle_builds_a_speech_chime_music_sequence():
    segments = await build_cycle(
        [
            {"kind": "weather"},
            {"kind": "calendar"},
            {"kind": "funny"},
            {"kind": "chime", "sound": "birds"},
            {"kind": "music", "playlist": "Wake Up"},
            {"kind": "tts", "text": "Coffee is ready."},
        ],
        resolvers=_resolvers(
            weather="Sunny, high of 21.",
            calendar="Two events today.",
            music={"uri": "library://playlist/1", "name": "Wake Up"},
        ),
        default_sound="classic_alarm",
    )
    assert [s["kind"] for s in segments] == ["speech", "speech", "speech", "chime", "music", "speech"]
    assert segments[0] == {"kind": "speech", "text": "Sunny, high of 21.", "source": "weather"}
    assert segments[2]["text"] in FUNNY_LINES
    assert segments[3]["sound"] == "birds"
    assert segments[4] == {"kind": "music", "uri": "library://playlist/1", "name": "Wake Up"}


async def test_unavailable_sources_drop_their_item_not_the_alarm():
    segments = await build_cycle(
        [{"kind": "weather"}, {"kind": "calendar"}, {"kind": "chime"}, {"kind": "music"}],
        resolvers=_resolvers(weather=None, calendar=RuntimeError("calendar down"), music=None),
        default_sound="classic_alarm",
    )
    assert segments == [{"kind": "chime", "sound": "classic_alarm"}]


async def test_a_cycle_with_nothing_available_is_the_default_chime():
    segments = await build_cycle([{"kind": "weather"}], resolvers=_resolvers(), default_sound=None)
    assert segments == [{"kind": "chime", "sound": None}]


async def test_a_chime_item_falls_back_to_the_alarms_sound():
    segments = await build_cycle([{"kind": "chime"}], resolvers=_resolvers(), default_sound="birds")
    assert segments == [{"kind": "chime", "sound": "birds"}]


async def test_a_broken_music_source_never_raises():
    async def boom(item):
        raise RuntimeError("Music Assistant unreachable")

    segments = await build_cycle(
        [{"kind": "music"}, {"kind": "funny"}],
        resolvers=ContentResolvers(music_uri=boom),
        default_sound="classic_alarm",
    )
    assert segments[0]["kind"] == "speech" and segments[0]["source"] == "funny"


async def test_passing_music_without_a_uri_is_dropped():
    segments = await build_cycle([{"kind": "music"}], resolvers=_resolvers(music={"name": "nothing"}), default_sound="x")
    assert segments == [{"kind": "chime", "sound": "x"}]


async def test_the_funny_line_changes_between_cycles():
    items = [{"kind": "funny"}]
    first = await build_cycle(items, resolvers=_resolvers(), cycle_index=0)
    second = await build_cycle(items, resolvers=_resolvers(), cycle_index=1)
    assert first[0]["text"] != second[0]["text"]
    assert len(set(FUNNY_LINES)) == len(FUNNY_LINES), "curated lines must not repeat"


async def test_a_custom_message_is_speakable_again_every_cycle():
    items = [{"kind": "tts", "text": "Time to get up."}]
    for cycle in range(3):
        segments = await build_cycle(items, resolvers=_resolvers(), cycle_index=cycle)
        assert segments == [{"kind": "speech", "text": "Time to get up.", "source": "custom"}]
