"""The morning's "On this day": who hears of it, when, and about what."""
from datetime import datetime

import pytest

from services.gateway import memory_notice


def story(count, one="day"):
    return {"id": one, "title": "On this day", "subtitle": "2023, 2021", "pictures": [{"id": n} for n in range(count)]}


class Answer:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def json(self, **_):
        return self.body


class Client:
    """Identity, execution and nothing else."""

    def __init__(self, stories):
        self.stories, self.asked = stories, []

    def post(self, url, json=None, **_):
        if url.endswith("/api/resolve"):
            name = json["rag_user"]
            return Answer(200, {"user": "household" if name == "gone" else name})
        self.asked.append(json["user_context"]["user"])
        told = self.stories.get(json["user_context"]["user"])
        if told == "loading":
            return Answer(200, {"sources": {"mine": {"state": "loading"}}, "stories": []})
        return Answer(200 if told is not None else 502, {"stories": told})


@pytest.fixture
def morning(monkeypatch):
    sent, refuse = [], []

    async def family(**_):
        return ["alex", "gone", "molly", "sam"]

    async def send(payload, **_):
        if payload["user"] in refuse:
            return False
        sent.append(payload)
        return True

    monkeypatch.setattr(memory_notice.notify, "family", family)
    monkeypatch.setattr(memory_notice.notify, "send", send)

    async def run(client, done, hour=8, day=25):
        await memory_notice.tick(done, client=client, identity="http://i", execution="http://e", secret="x",
                                 now=datetime(2026, 12, day, hour, 5))

    run.sent, run.refuse = sent, refuse
    return run


def test_what_it_says():
    note = memory_notice.make("alex", [story(9, "month-2026-11"), story(6)], "2026-12-25")
    assert (note["title"], note["body"]) == ("On this day", "6 photos from 2023, 2021")
    assert note["category"] == "memories" and note["data"]["url"] == "/memories?story=day"
    assert note["once"] == "memories:2026-12-25:alex"
    assert memory_notice.make("alex", [story(2)], "2026-12-25") is None
    assert memory_notice.make("alex", [story(9, "month-2026-11")], "2026-12-25") is None


async def test_each_person_hears_of_their_own_once(morning):
    client, done = Client({"alex": [story(5)], "molly": [story(1)], "sam": None, "household": [story(8)]}), set()
    client.stories["molly"] = "loading"
    await morning(client, done, hour=7)
    assert client.asked == []
    await morning(client, done)
    assert [note["user"] for note in morning.sent] == ["alex"]
    assert "household" not in client.asked, "an unknown account is never told the household's photos"
    client.stories |= {"sam": [story(4)], "molly": [story(1)]}
    await morning(client, done, hour=10)
    assert [note["user"] for note in morning.sent] == ["alex", "sam"], "who could not be asked is asked again"
    await morning(client, done, hour=11)
    await morning(client, done, day=26)
    assert [note["user"] for note in morning.sent] == ["alex", "sam", "alex", "sam"]
    assert all(key.startswith("2026-12-26") for key in done)


async def test_a_held_notice_is_tried_again(morning):
    client, done = Client({"alex": [story(5)], "molly": [], "sam": []}), set()
    morning.refuse.append("alex")
    await morning(client, done)
    morning.refuse.clear()
    await morning(client, done, hour=9)
    assert [note["user"] for note in morning.sent] == ["alex"]
