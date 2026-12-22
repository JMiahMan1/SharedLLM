"""The couple's private voice briefing: narrow phrasing, couple-only, no sealed content.

Three layers are checked, like the rest of Beloved:

* ``parse`` is a pure phrase matcher - only "our"/"us"/"beloved" beside
  "briefing" is claimed; every other briefing falls through to the model.
* ``compose`` is a pure function - the greeting, the date line, the devotion
  or the couple's study, the queued kind word and its count, all without a
  network, a clock or a store.
* ``gather`` is checked against a real (temporary) store and the family
  directory: a spouse gets the briefing, anyone who is not one of the couple
  gets nothing (the ask falls through, naming nothing), and not one sealed
  record ever reaches the spoken text.
"""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from services.common import household_tz
from services.gateway import beloved, beloved_briefing, beloved_catalog, beloved_studies, private_chat
from services.gateway.tests.test_private_chat import PEOPLE, SEALED, _create, env  # noqa: F401  (env is a fixture)

TOKEN = "room123abc"
TZ = ZoneInfo("UTC")
#: A fixed local morning: Thursday, 15 January 2026, 08:00 UTC.
MORNING = datetime(2026, 1, 15, 8, 0, tzinfo=TZ).timestamp()
NOON = datetime(2026, 1, 15, 12, 30, tzinfo=TZ).timestamp()
EVENING = datetime(2026, 1, 15, 20, 0, tzinfo=TZ).timestamp()


@pytest.fixture
def couple(env, monkeypatch):  # noqa: F811  (the imported fixture)
    """An enrolled couple (alex the father, sam the mother) and a fixed UTC zone."""
    monkeypatch.setattr(household_tz, "zoneinfo", lambda: TZ)
    _create(env)
    return env


def _chat(members=("alex", "sam"), token=TOKEN):
    return {"token": token, "members": list(members)}


# --- parse: the phrasing is claimed narrowly ------------------------------------


@pytest.mark.parametrize("query", [
    "beloved briefing",
    "the beloved briefing",
    "our briefing",
    "read me our briefing",
    "give me our daily briefing",
    "what's our briefing",
    "what is our briefing",
    "Jarvis, read me our beloved briefing",
    "OK Jarvis, what is our briefing please",
    "hey jarvis, give us our morning briefing",
    "Our briefing, please.",
])
def test_briefing_asks_match(query):
    assert beloved_briefing.parse(query) is not None


@pytest.mark.parametrize("query", [
    None,
    "",
    "briefing",
    "the briefing",
    "tell me about the raven briefing",
    "what is a briefing",
    "mission briefing status",
    "brief the team",
    "read the news briefing",
    "our briefing " + "x" * beloved_briefing.MAX_QUERY_CHARS,
])
def test_other_briefings_and_noise_pass_on(query):
    assert beloved_briefing.parse(query) is None


# --- compose: the pure spoken text ------------------------------------------------


def _compose(**over):
    kwargs = dict(name="Alex", other_name="Sam", local=datetime.fromtimestamp(MORNING, TZ),
                  devotion=beloved_catalog.devotion_for_day(datetime.fromtimestamp(MORNING, TZ).date()),
                  study=None, queued=None, queued_waiting=0)
    kwargs.update(over)
    return beloved_briefing.compose(**kwargs)


def test_greeting_and_date_line():
    text = _compose()
    assert text.startswith("Good morning, Alex.")
    assert "Thursday, January 15" in text


def test_afternoon_and_evening_greetings():
    assert _compose(local=datetime.fromtimestamp(NOON, TZ)).startswith("Good afternoon, Alex.")
    assert _compose(local=datetime.fromtimestamp(EVENING, TZ)).startswith("Good evening, Alex.")


def test_devotion_line_names_reference_and_title():
    devotion = beloved_catalog.devotion_for_day(datetime.fromtimestamp(MORNING, TZ).date())
    text = _compose(devotion=devotion)
    assert devotion["ref"] in text
    assert devotion["title"] in text
    assert "couple study" not in text


def test_the_couple_study_stands_in_for_the_catalog_devotion():
    text = _compose(study={"scripture_ref": "Micah 6:8", "title": "Walking Together"})
    assert "Walking Together" in text
    assert "Micah 6:8" in text
    assert "couple study" in text


def test_a_half_study_falls_back_to_the_catalog_devotion():
    text = _compose(study={"scripture_ref": "", "title": ""})
    devotion = beloved_catalog.devotion_for_day(datetime.fromtimestamp(MORNING, TZ).date())
    assert devotion["ref"] in text


def test_nothing_readable_is_still_a_gentle_line():
    text = _compose(devotion=None)
    assert "Today's verse and devotion are waiting in Beloved." in text


def test_a_queued_kind_word_is_read_aloud():
    text = _compose(queued={"text": "You are my greatest adventure."})
    assert "And a kind word from Sam: You are my greatest adventure." in text


def test_more_waiting_words_are_counted():
    text = _compose(queued={"text": "Thank you for everything."}, queued_waiting=2)
    assert "Sam has 2 more words waiting for you." in text
    one = _compose(queued={"text": "Thank you."}, queued_waiting=1)
    assert "Sam has 1 more word waiting for you." in one
    assert "more words" not in one


def test_no_count_line_when_nothing_is_waiting():
    text = _compose(queued={"text": "I love you."}, queued_waiting=0)
    assert "waiting for you" not in text


def test_the_closing_points_to_beloved():
    assert _compose().endswith("Everything else is waiting in Beloved, in your private chat.")


# --- gather: couple-only, and never a sealed record --------------------------------


async def test_a_spouse_gets_the_briefing(couple):
    beloved.add_encouragement_entry(TOKEN, "sam", "You are my greatest adventure.")
    text = await beloved_briefing.gather(TOKEN, _chat(), dict(PEOPLE), "alex", now=MORNING)
    assert text is not None
    assert text.startswith("Good morning, Alex.")
    devotion = beloved_catalog.devotion_for_day(datetime.fromtimestamp(MORNING, TZ).date())
    assert devotion["ref"] in text
    assert "You are my greatest adventure." in text
    assert "Sam" in text


async def test_the_other_spouse_gets_their_own(couple):
    beloved.add_encouragement_entry(TOKEN, "alex", "You mean everything to me.")
    text = await beloved_briefing.gather(TOKEN, _chat(), dict(PEOPLE), "sam", now=MORNING)
    assert text is not None
    assert text.startswith("Good morning, Sam.")
    assert "You mean everything to me." in text


async def test_someone_who_is_not_a_member_gets_nothing(couple):
    assert await beloved_briefing.gather(TOKEN, _chat(), dict(PEOPLE), "uncle", now=MORNING) is None


async def test_a_chat_that_is_not_a_couple_gets_nothing(couple):
    # alex with gran (family role "other") is a private chat but not the couple.
    private_chat.get_store().save({"token": "familychat", "members": ["alex", "gran"]})
    assert await beloved_briefing.gather("familychat", _chat(("alex", "gran"), "familychat"),
                                         dict(PEOPLE), "alex", now=MORNING) is None


async def test_two_fathers_are_not_the_couple(couple):
    private_chat.get_store().save({"token": "dadson1", "members": ["alex", "uncle"]})
    # uncle is not even a parent, so the chat is neither a couple nor Beloved's.
    assert await beloved_briefing.gather("dadson1", _chat(("alex", "uncle"), "dadson1"),
                                         dict(PEOPLE), "alex", now=MORNING) is None


async def test_without_a_household_time_zone_nothing_is_said(couple, monkeypatch):
    def boom():
        raise household_tz.HouseholdTimeZoneError("no zone set")

    monkeypatch.setattr(household_tz, "zoneinfo", boom)
    assert await beloved_briefing.gather(TOKEN, _chat(), dict(PEOPLE), "alex", now=MORNING) is None


async def test_the_couple_study_is_read_when_there_is_one(couple):
    beloved_studies.save_sources(TOKEN, {"enabled": True, "books": [{"id": 1, "title": "The Practice of Godly Love"}]})
    beloved_studies._save_daily(TOKEN, {
        "day": "2026-01-15", "title": "Walking Together", "scripture_ref": "Micah 6:8",
        "reflection": "Walk with God.", "prayer": "Help us walk.", "discussion_questions": ["How?"],
    })
    text = await beloved_briefing.gather(TOKEN, _chat(), dict(PEOPLE), "alex", now=MORNING)
    assert text is not None
    assert "Walking Together" in text
    assert "Micah 6:8" in text


async def test_your_own_kind_word_is_not_read_back(couple):
    beloved.add_encouragement_entry(TOKEN, "alex", "My own note to myself.")
    text = await beloved_briefing.gather(TOKEN, _chat(), dict(PEOPLE), "alex", now=MORNING)
    assert text is not None
    assert "My own note to myself." not in text
    assert "kind word" not in text


async def test_reading_a_briefing_does_not_consume_the_queue(couple):
    beloved.add_encouragement_entry(TOKEN, "sam", "You are my greatest adventure.")
    await beloved_briefing.gather(TOKEN, _chat(), dict(PEOPLE), "alex", now=MORNING)
    queued = [e for e in beloved.list_encouragement_queue(TOKEN) if e.get("status") == "queued"]
    assert len(queued) == 1  # the daily picker still delivers it in its own hour


async def test_no_sealed_record_ever_reaches_the_spoken_text(couple):
    store = beloved.get_store()
    store.add(TOKEN, "note", "sam", SEALED)
    store.add(TOKEN, "prayer", "sam", SEALED)
    text = await beloved_briefing.gather(TOKEN, _chat(), dict(PEOPLE), "alex", now=MORNING)
    assert text is not None
    assert "jarvis-envelope" not in text
    assert "Encrypted message" not in text
    # The queue is the one clear-text kind word channel; the sealed records above
    # are never read by the briefing at all.
    assert "kind word" not in text


async def test_the_waiting_count_follows_the_queue(couple):
    beloved.add_encouragement_entry(TOKEN, "sam", "First kind word.")
    beloved.add_encouragement_entry(TOKEN, "sam", "Second kind word.")
    beloved.add_encouragement_entry(TOKEN, "sam", "Third kind word.")
    # Alex's own queued notes for Sam must NOT inflate Alex's waiting count.
    beloved.add_encouragement_entry(TOKEN, "alex", "For Sam 1.")
    beloved.add_encouragement_entry(TOKEN, "alex", "For Sam 2.")
    text = await beloved_briefing.gather(TOKEN, _chat(), dict(PEOPLE), "alex", now=MORNING)
    assert text is not None
    assert "First kind word." in text
    assert "Sam has 2 more words waiting for you." in text
