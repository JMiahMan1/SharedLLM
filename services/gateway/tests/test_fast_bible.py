"""Bible study asks on the fast path: look up, search, explain, notes, daily, memorize, quiz.

The Bible reference parser is the real one (services.bible.refs); execution and the
Bible service are fakes answering the shapes the handlers read.
"""
from __future__ import annotations

import fakeredis
import pytest

from services.gateway import fast_bible, fast_read


@pytest.fixture(autouse=True)
def _redis(monkeypatch):
    from services.gateway import cache

    monkeypatch.setattr(cache, "_redis", fakeredis.FakeRedis(decode_responses=True))


# --------------------------------------------------------------------------- #
# Parsing: what each kind of ask claims                                        #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize(("query", "ref"), [
    ("look up John 3:16", "John 3:16"),
    ("show me psalm 23", "psalm 23"),
    ("What does John 3:16 say?", "John 3:16"),
    ("Open the Bible to Romans 8", "Romans 8"),
    ("psalm twenty three", "psalm 23"),
    ("John 3:16", "John 3:16"),
    ("first Corinthians thirteen", "1 Corinthians 13"),
    ("Jarvis, look up first John chapter four, please", "1 John 4"),
])
def test_a_reference_said_on_its_own_is_looked_up(query, ref):
    ask = fast_bible.parse(query)
    assert ask is not None and ask.kind == "lookup"
    assert ask.scripture.text == ref


def test_reading_a_reference_stays_with_the_read_path():
    # "Read John 3:16" is fast_read's ask; this module must not steal it.
    assert fast_bible.parse("Read John 3:16") is None
    assert fast_bible.parse("keep reading") is None


@pytest.mark.parametrize(("query", "topic"), [
    ("where does the Bible say love your neighbor", "love your neighbor"),
    ("Where does the Bible say that I should not worry?", "I should not worry"),
    ("what does the Bible say about forgiveness", "forgiveness"),
    ("What does the Bible teach about money?", "money"),
    ("find Bible verses about anxiety", "anxiety"),
    ("show me bible verses on fear", "fear"),
    ("Bible verses about joy", "joy"),
    ("find verses about hope", "hope"),
    ("where in the Bible is the Lord's prayer", "the Lord's prayer"),
])
def test_a_topic_search_names_the_bible(query, topic):
    ask = fast_bible.parse(query)
    assert ask is not None and ask.kind == "search"
    assert ask.topic == topic


@pytest.mark.parametrize(("query", "ref", "depth"), [
    ("explain John 3:16", "John 3:16", "adult"),
    ("What does Romans 8:28 mean?", "Romans 8:28", "adult"),
    ("What is John 3:16 about?", "John 3:16", "adult"),
    ("explain John 3:16 like I'm 5", "John 3:16", "child"),
    ("explain Psalm 23 simply", "Psalm 23", "child"),
    ("explain Romans 8 for a teen", "Romans 8", "teen"),
    ("Explain John chapter 3 in simple terms", "John 3", "child"),
])
def test_explaining_a_named_passage_goes_to_the_study_ask(query, ref, depth):
    ask = fast_bible.parse(query)
    assert ask is not None and ask.kind == "explain"
    assert ask.scripture.text == ref
    assert ask.depth == depth


@pytest.mark.parametrize("query", [
    "explain that", "Explain it to me", "explain like I'm 5", "what does that mean?",
    "tell me more", "Explain", "go deeper on that", "in simple terms please",
])
def test_a_bare_explain_is_a_follow_up_on_the_last_reading(query):
    ask = fast_bible.parse(query)
    assert ask is not None and ask.kind == "explain"
    assert ask.follow_up is True


@pytest.mark.parametrize(("query", "ref"), [
    ("study notes for John 3", "John 3"),
    ("What are the study notes for Romans 8?", "Romans 8"),
    ("commentary on psalm 23", "psalm 23"),
])
def test_study_notes_and_commentary(query, ref):
    ask = fast_bible.parse(query)
    assert ask is not None and ask.kind == "notes"
    assert ask.scripture.text == ref


@pytest.mark.parametrize(("query", "part"), [
    ("What's the verse of the day?", "verse"),
    ("verse of the day", "verse"),
    ("what's my devotional today", "devotional"),
    ("read my devotional", "devotional"),
    ("Read today's devotional, please", "devotional"),
    ("the devotional", "devotional"),
    ("how's my reading plan going", "plan"),
    ("what's my bible plan", "plan"),
    ("where am I in my reading plan", "plan"),
    ("how many days in a row have I read my bible", "streak"),
    ("how is my bible streak", "streak"),
])
def test_the_daily_dashboard_asks(query, part):
    ask = fast_bible.parse(query)
    assert ask is not None and ask.kind == "daily"
    assert ask.daily_part == part


@pytest.mark.parametrize("query", [
    "what memory verses are due", "What's due for memorization?",
    "any memory verses to review", "how am I doing on my memorization",
])
def test_memory_practice_asks(query):
    assert fast_bible.parse(query) is not None
    assert fast_bible.parse(query).kind == "memorize"


@pytest.mark.parametrize("query", [
    "play the Bible quiz", "Bible quiz", "quiz me on the bible", "Jarvis, quiz me on the Bible",
    "start the scripture quiz",
])
def test_quiz_asks_with_the_bible_named(query):
    ask = fast_bible.parse(query)
    assert ask is not None and ask.kind == "quiz"


# --------------------------------------------------------------------------- #
# Parsing: what stays with the model and the other paths                       #
# --------------------------------------------------------------------------- #


@pytest.mark.parametrize("query", [
    "explain quantum physics", "explain the trinity", "what does that word mean",
    "explain how the toaster works please", "look up the weather", "look at the garden",
    "show me my photos", "what does my boss say", "open the garage",
    "what's my plan for the weekend", "how are the kids doing",
    "quiz me on my spelling words", "quiz me", "play the quiz", "play abbey road",
    "quiz me on the beatitudes",  # topic quizzes are a pending task, not a route
    "read my messages", "read the news", "play Psalm 23", "what's the weather",
    "42", "2024", "where are my keys", "what's due on the mortgage",
    "memorize psalm 23", "add a note to John 3", "take notes on Romans 8",
    "explain\na multiline prompt",
])
def test_unrelated_and_write_asks_are_not_claimed(query):
    assert fast_bible.parse(query) is None


def test_reading_a_devotional_leaves_the_read_path():
    # "Read my devotional" is not a library book ask: it belongs to the daily route.
    assert fast_read.parse("read my devotional") is None
    ask = fast_bible.parse("read my devotional")
    assert ask is not None and ask.kind == "daily" and ask.daily_part == "devotional"


# --------------------------------------------------------------------------- #
# Answering                                                                    #
# --------------------------------------------------------------------------- #


class FakeExecution:
    """Execution's /execute/bible, answering with the shapes the handlers read."""

    def __init__(self, results=None, count=None, fail=False, message=""):
        self.calls: list[tuple[str, dict]] = []
        self.results = results if results is not None else []
        self.count = count
        self.fail = fail
        self.message = message

    async def __call__(self, path: str, payload: dict) -> dict:
        self.calls.append((path, payload))
        assert path == "/execute/bible"
        if self.fail:
            return {"status": "FAILURE", "message": self.message}
        if payload["action"] == "read":
            return {"status": "SUCCESS",
                    "message": f"{payload['ref']} (TEST), 1 verse:\n\nBook 1:1 First words.",
                    "detail": {"reference": payload["ref"], "version": "test", "count": 1}}
        if payload["action"] == "study_notes":
            return {"status": "SUCCESS", "message": "The passage shows God's hospitality."}
        return {"status": "SUCCESS",
                "message": "2 verses match",
                "detail": {"query": payload["q"], "version": "test",
                           "count": self.count if self.count is not None else len(self.results),
                           "results": self.results}}


class FakeBible:
    """The Bible service endpoints the handlers call, keyed by (method, path)."""

    def __init__(self, answers: dict | None = None, error: dict | None = None):
        self.calls: list[tuple] = []
        self.answers = answers or {}
        self.error = error

    async def __call__(self, method: str, path: str, *, params=None, json=None, timeout=None):
        self.calls.append((method, path, params, json))
        if self.error is not None:
            return {**self.error, "__error__": self.error.get("detail", "down"), "__status__": 503}
        return self.answers[(method, path)]


@pytest.mark.asyncio
async def test_a_lookup_is_read_aloud_and_remembered_for_follow_ups():
    post = FakeExecution()
    said = await fast_bible.handle(fast_bible.parse("look up John 3:16"), post, {"user": "u"}, "u")
    assert said == "John 3:16, TEST. First words."
    assert post.calls[0] == ("/execute/bible", {"action": "read", "ref": "John 3:16", "user_context": {"user": "u"}})
    assert fast_bible.last_study("u") == {"reference": "John 3:16"}


@pytest.mark.asyncio
async def test_a_search_says_the_verses_it_found():
    post = FakeExecution(results=[
        {"reference": "Matthew 22:39", "text": "Love your neighbor as yourself."},
        {"reference": "Romans 13:9", "text": "Love your neighbor as yourself."},
    ], count=7)
    said = await fast_bible.handle(fast_bible.parse("what does the Bible say about loving your neighbor"),
                                   post, {"user": "u"}, "u")
    assert said.startswith("Matthew 22:39: Love your neighbor as yourself.")
    assert "the first of 7 verses about loving your neighbor" in said
    assert post.calls[0][1]["action"] == "search" and post.calls[0][1]["q"] == "loving your neighbor"


@pytest.mark.asyncio
async def test_a_search_with_no_hits_says_so():
    post = FakeExecution()
    said = await fast_bible.handle(fast_bible.parse("find Bible verses about zzqx"), post, {"user": "u"}, "u")
    assert said == "I couldn't find any verses about zzqx."


@pytest.mark.asyncio
async def test_study_notes_are_said():
    post = FakeExecution()
    said = await fast_bible.handle(fast_bible.parse("study notes for John 3"), post, {"user": "u"}, "u")
    assert said == "Study notes for John 3. The passage shows God's hospitality."
    assert post.calls[0][1]["action"] == "study_notes"


@pytest.mark.asyncio
async def test_an_explain_goes_to_the_study_ask_with_the_named_depth():
    bible = FakeBible({("POST", "/study/ask"): {"reference": "John 3:16", "answer": "It means God's love."}})
    said = await fast_bible.handle(fast_bible.parse("explain John 3:16 like I'm 5"), None, {"user": "u"}, "u",
                                   bible_call=bible)
    assert said == "It means God's love."
    method, path, params, body = bible.calls[0]
    assert (method, path) == ("POST", "/study/ask")
    assert body["depth"] == "child" and body["ref"] == "John 3:16"
    assert body["question"] == "explain John 3:16 like I'm 5"
    assert params == {"username": "u"}
    assert fast_bible.last_study("u") == {"reference": "John 3:16"}


@pytest.mark.asyncio
async def test_a_follow_up_explains_what_was_just_read():
    bible = FakeBible({("POST", "/study/ask"): {"reference": "Psalm 23", "answer": "The shepherd keeps them."}})
    fast_bible.note_scripture_read("u", "Psalm 23")
    said = await fast_bible.handle(fast_bible.parse("explain that like I'm 5"), None, {"user": "u"}, "u",
                                   bible_call=bible)
    assert said == "The shepherd keeps them."
    assert bible.calls[0][3]["ref"] == "Psalm 23"
    assert bible.calls[0][3]["depth"] == "child"


@pytest.mark.asyncio
async def test_a_bare_explain_with_no_recent_reading_is_not_claimed():
    assert await fast_bible.handle(fast_bible.parse("explain like I'm 5"), None, {"user": "u"}, "u",
                                   bible_call=FakeBible()) is None


@pytest.mark.asyncio
async def test_a_daily_verse_is_said():
    bible = FakeBible({("GET", "/daily"): {"verse_of_day": {"reference": "John 3:16", "version": "web",
                                                            "text": "For God so loved..."}}})
    said = await fast_bible.handle(fast_bible.parse("what's the verse of the day"), None, {"user": "u"}, "u",
                                   bible_call=bible)
    assert said == "John 3:16, WEB. For God so loved..."
    assert bible.calls[0][2] == {"username": "u"}


@pytest.mark.asyncio
async def test_a_devotional_and_the_plans_and_the_streak_are_said():
    bible = FakeBible({("GET", "/daily"): {"devotional": {"entry": {"reference": "Psalm 23", "title": "Kept",
                                                                    "text": "The Lord is my shepherd."}},
                                           "plans": [{"name": "Gospel of John", "percent": 40, "behind": 2}],
                                           "streaks": {"read_streak_current": 3, "read_streak_longest": 9}}})
    said = await fast_bible.handle(fast_bible.parse("what's my devotional today"), None, {"user": "u"}, "u",
                                   bible_call=bible)
    assert said == "Psalm 23. Kept. The Lord is my shepherd."
    said = await fast_bible.handle(fast_bible.parse("how's my reading plan going"), None, {"user": "u"}, "u",
                                   bible_call=bible)
    assert said == "Your reading plans: Gospel of John: 40% through, 2 days behind."
    said = await fast_bible.handle(fast_bible.parse("how is my bible streak"), None, {"user": "u"}, "u",
                                   bible_call=bible)
    assert said == "Your reading streak is 3 days. Your longest is 9."


@pytest.mark.asyncio
async def test_an_empty_daily_answer_is_said_plainly():
    bible = FakeBible({("GET", "/daily"): {"verse_of_day": {}, "devotional": {"entry": None}, "plans": []}})
    assert await fast_bible.handle(fast_bible.parse("verse of the day"), None, {"user": "u"}, "u",
                                   bible_call=bible) == "I couldn't get the verse of the day just now."
    assert await fast_bible.handle(fast_bible.parse("read my devotional"), None, {"user": "u"}, "u",
                                   bible_call=bible) == "I couldn't find a devotional for today."
    assert await fast_bible.handle(fast_bible.parse("what's my bible plan"), None, {"user": "u"}, "u",
                                   bible_call=bible) == "You're not on a reading plan right now."


@pytest.mark.asyncio
async def test_memory_practice_reports_what_is_due():
    bible = FakeBible({("GET", "/memorize/due"): {"count": 2, "due": [{"ref": "John 3:16"}, {"ref": "Psalm 23"}]}})
    said = await fast_bible.handle(fast_bible.parse("what memory verses are due"), None, {"user": "u"}, "u",
                                   bible_call=bible)
    assert said == "2 memory verses are due for practice, starting with John 3:16."
    assert bible.calls[0][2] == {"username": "u", "limit": 5}
    bible = FakeBible({("GET", "/memorize/due"): {"count": 0, "due": []}})
    said = await fast_bible.handle(fast_bible.parse("what's due for memorization"), None, {"user": "u"}, "u",
                                   bible_call=bible)
    assert said == "Nothing is due for memorization practice right now."


@pytest.mark.asyncio
async def test_a_quiz_ask_reports_todays_standing_and_where_to_play():
    bible = FakeBible({("GET", "/games/leaderboard"): {"entries": [{"username": "u", "correct": 7, "total": 10,
                                                                    "you": True}]}})
    said = await fast_bible.handle(fast_bible.parse("play the Bible quiz"), None, {"user": "u"}, "u",
                                   bible_call=bible)
    assert said == "You've played today's Daily Quiz: 7 of 10 right. It's in the Bible app's Play tab."
    assert bible.calls[0][2] == {"viewer": "u"}
    bible = FakeBible({("GET", "/games/leaderboard"): {"entries": []}})
    said = await fast_bible.handle(fast_bible.parse("quiz me on the bible"), None, {"user": "u"}, "u",
                                   bible_call=bible)
    assert said == "You haven't played today's Daily Quiz yet. It's in the Bible app's Play tab."


@pytest.mark.asyncio
async def test_a_failed_service_is_said_plainly_not_guessed_at():
    bible = FakeBible(error={"detail": "no corpus"})
    assert await fast_bible.handle(fast_bible.parse("what's my devotional today"), None, {"user": "u"}, "u",
                                   bible_call=bible) == fast_bible.UNAVAILABLE_MESSAGE
    assert await fast_bible.handle(fast_bible.parse("what memory verses are due"), None, {"user": "u"}, "u",
                                   bible_call=bible) == fast_bible.UNAVAILABLE_MESSAGE
    bible = FakeBible(error={"detail": "model offline"})
    assert await fast_bible.handle(fast_bible.parse("explain John 3:16"), None, {"user": "u"}, "u",
                                   bible_call=bible) == fast_bible._STUDY_UNAVAILABLE_MESSAGE
