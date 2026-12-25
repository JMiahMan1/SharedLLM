"""The family chat on our own service, asked by the handler the whole app uses.

``handle_talk`` runs as it does in the house; the chat service is the real one on SQLite, both
over HTTP. What the page and the phones read must not differ from what Talk gave them.
"""

from __future__ import annotations

import asyncio
import base64
import importlib
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlmodel import Session, select
from test_chat_files import SECRET, Nextcloud, photo, serve

from services.execution.handlers import family_chat, talk
from services.execution.schemas import TalkRequest

PEOPLE = [
    {"username": "mom", "family_role": "mother", "display_name": "Mia", "account": "mia.cloud"},
    {"username": "dad", "family_role": "father", "display_name": "Dan", "account": "dad"},
    {"username": "noah", "family_role": "child", "display_name": "Noah", "account": "noah"},
    {"username": "lea", "family_role": "teen", "display_name": "Lea", "account": ""},
]


@pytest.fixture()
def house(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_DATABASE_URL", f"sqlite:///{tmp_path}/chat.db")
    monkeypatch.setenv("INTERNAL_SECRET", SECRET)
    from services.chat import main as chat

    chat = importlib.reload(chat)

    async def household():
        return PEOPLE

    async def own():
        return "own"

    def nobody_asks_talk(_ctx):
        raise AssertionError("Nextcloud Talk was asked")

    monkeypatch.setattr(family_chat, "_household", household)
    monkeypatch.setattr(family_chat, "backend", own)
    monkeypatch.setattr(family_chat.config, "INTERNAL_SECRET", SECRET)
    monkeypatch.setattr(talk, "resolve_personal_data_provider", nobody_asks_talk)
    monkeypatch.setattr(talk, "_jarvis_bot", lambda: None)
    cloud = Nextcloud()
    with serve(cloud.app) as cloud_url, serve(chat.app) as chat_url:
        for key, value in (("URL", cloud_url), ("USER", "household"), ("PASS", "made-up")):
            monkeypatch.setenv(f"NEXTCLOUD_{key}", value)
        monkeypatch.setattr(family_chat.config, "CHAT_SVC_URL", chat_url)
        yield SimpleNamespace(chat=chat, url=chat_url, cloud=cloud)


def ask(user, action, **fields):
    return asyncio.run(talk.handle_talk(TalkRequest(user_context={"user": user}, action=action, **fields)))


def ok(user, action, **fields):
    result = ask(user, action, **fields)
    assert result.status == "SUCCESS", result.message
    return result.detail


@pytest.fixture()
def family(house):
    return ok("mom", "create_group", message="Family", participants=["dad", "noah"])["conversation"]["token"]


def say(user, token, text, **fields):
    return ok(user, "send", token=token, message=text, **fields)["message_record"]


def test_a_message_reads_like_one_from_talk(house, family):
    first = say("mom", family, "Dinner at six")
    reply = say("noah", family, "Yes! @dad come too", reply_to=first["id"])
    assert first["actor_id"] == "mia.cloud" and first["actor_display_name"] == "Mia" and isinstance(first["id"], int)
    assert reply["message"] == "Yes! {mention-user1} come too"
    assert reply["parameters"]["mention-user1"] == {"type": "user", "id": "dad", "name": "Dan"}
    assert reply["parent"] == {"id": first["id"], "actor_display_name": "Mia", "message": "Dinner at six"}
    page = ok("dad", "messages", token=family)
    assert [m["id"] for m in page["messages"]] == [reply["id"], first["id"]]  # newest first, as Talk
    assert page["last_id"] == reply["id"] and page["has_more"] is False
    [room] = ok("dad", "list")["conversations"]
    assert (room["type"], room["display_name"], room["unread_messages"], room["unread_mention"]) == (2, "Family", 2, True)
    assert room["last_message_id"] == reply["id"] and room["last_message_actor"] == "Noah" and room["can_moderate"] is True
    assert ok("noah", "list")["conversations"][0]["can_moderate"] is False


def test_reading_clears_the_count_and_tells_the_others(house, family):
    sent = say("noah", family, "hello")
    assert ok("mom", "list")["conversations"][0]["unread_messages"] == 1
    ok("mom", "mark_read", token=family)
    room = ok("mom", "list")["conversations"][0]
    assert room["unread_messages"] == 0 and room["last_read"] == sent["id"]
    assert ok("noah", "list")["conversations"][0]["last_common_read"] == 0  # dad has not read it
    ok("dad", "mark_read", token=family)
    assert ok("noah", "list")["conversations"][0]["last_common_read"] == sent["id"]


def test_a_waiting_phone_hears_of_new_messages_and_of_what_happens_to_old_ones(house, family):
    first = say("mom", family, "one")

    async def both(payload_after):
        waiting = asyncio.create_task(talk.handle_talk(
            TalkRequest(user_context={"user": "dad"}, action="wait", token=family, last_known_id=known, wait_s=10)))
        await asyncio.sleep(0.4)
        assert not waiting.done()
        await talk.handle_talk(TalkRequest(**payload_after))
        return (await asyncio.wait_for(waiting, 3)).detail

    known = first["id"]
    news = asyncio.run(both({"user_context": {"user": "noah"}, "action": "send", "token": family, "message": "two"}))
    assert [m["message"] for m in news["messages"]] == ["two"] and news["updated"] == []
    known = news["last_id"]
    for change in ({"action": "react", "reaction": "❤️"}, {"action": "unreact", "reaction": "❤️"},
                   {"action": "edit_message", "message": "one, corrected"}, {"action": "delete_message"}):
        news = asyncio.run(both({"user_context": {"user": "mom"}, "token": family, "message_id": first["id"], **change}))
        assert news["messages"] == [] and news["updated"] == [first["id"]] and news["last_id"] > known
        known = news["last_id"]
    assert ok("dad", "wait", token=family, last_known_id=known, wait_s=1) == {"messages": [], "last_id": None, "updated": []}


def test_reactions_edits_and_deletions(house, family):
    sent = say("noah", family, "look")
    detail = ok("mom", "react", token=family, message_id=sent["id"], reaction="🎉")
    assert detail["reactions"] == {"🎉": 1} and detail["reactions_self"] == ["🎉"]
    assert detail["reactors"]["🎉"][0]["display_name"] == "Mia"
    assert ok("dad", "reactions", token=family, message_id=sent["id"])["reactions_self"] == []
    assert ok("noah", "messages", token=family)["messages"][0]["reactions"] == {"🎉": 1}
    assert ask("dad", "edit_message", token=family, message_id=sent["id"], message="mine now").status == "FAILURE"
    assert ask("noah", "delete_message", token=family, message_id=say("mom", family, "keep")["id"]).status == "FAILURE"
    ok("mom", "delete_message", token=family, message_id=sent["id"])  # a parent may
    gone = ok("noah", "message", token=family, message_id=sent["id"])["message_record"]
    assert gone["deleted"] is True and "look" not in str(gone)


def test_a_poll_has_one_vote_each(house, family):
    poll = ok("mom", "create_poll", token=family, question="Pizza?", options=["Yes", "No"])["poll"]
    ok("noah", "vote_poll", token=family, poll_id=poll["id"], option_id=0)
    ok("noah", "vote_poll", token=family, poll_id=poll["id"], option_id=1)
    [seen] = ok("dad", "polls", token=family)["polls"]
    assert [o["numVotes"] for o in seen["options"]] == [0, 1] and seen["num_voters"] == 1 and seen["voted_self"] == []
    assert ok("noah", "polls", token=family)["polls"][0]["voted_self"] == [1]
    assert ask("noah", "vote_poll", token=family, poll_id=poll["id"], option_id=7).status == "FAILURE"


def fetch(user, **fields):
    from services.execution.schemas import TalkFileRequest

    return asyncio.run(talk.fetch_talk_file(TalkFileRequest(user_context={"user": user}, **fields)))


def test_a_picture_is_kept_in_the_households_nextcloud_and_only_members_see_it(house, family):
    ok("noah", "send_file", token=family, file_base64=base64.b64encode(photo()).decode(), mime_type="image/jpeg",
       file_name="Tree.jpg", caption="Our tree")
    message = ok("mom", "messages", token=family)["messages"][0]
    file = message["parameters"]["file"]
    assert message["message"] == "Our tree" and file["name"] == "Tree.jpg" and file["preview-available"] == "yes"
    assert len(house.cloud.files) == 2
    status, kind, small = fetch("mom", file_id=file["id"], preview=True)
    assert (status, kind) == (200, "image/jpeg")
    status, kind, whole = fetch("mom", path=file["path"], file_id=file["id"])
    assert status == 200 and whole == photo() and len(small) < len(whole)
    assert fetch("lea", path=file["path"], file_id=file["id"])[0] == 404
    assert fetch("lea", file_id=file["id"], preview=True)[0] == 404


def test_a_voice_message_is_one(house, family):
    ok("dad", "send_voice", token=family, audio_base64=base64.b64encode(b"sound").decode(), mime_type="audio/webm")
    message = ok("mom", "messages", token=family)["messages"][0]
    assert message["message_type"] == "voice-message" and message["message"] == "{file}"


def test_who_is_not_in_the_room_gets_nothing(house, family):
    sent = say("mom", family, "a secret")
    assert ok("lea", "list")["conversations"] == []
    for action, fields in (("messages", {}), ("open", {}), ("participants", {}), ("send", {"message": "hi"}), ("polls", {}),
                           ("message", {"message_id": sent["id"]}), ("reactions", {"message_id": sent["id"]}),
                           ("react", {"message_id": sent["id"], "reaction": "x"}), ("wait", {"last_known_id": 0 + sent["id"], "wait_s": 1}),
                           ("add_participant", {"target_user": "lea"}), ("delete_conversation", {}), ("mentions", {}),
                           ("mark_read", {}), ("call_join", {})):
        result = ask("lea", action, token=family, **fields)
        assert result.status == "FAILURE" and "secret" not in str(result), action


def test_members_come_and_go_by_the_houses_rules(house, family):
    ok("dad", "add_participant", token=family, target_user="lea")
    people = {p["actor_id"]: p for p in ok("lea", "participants", token=family)["participants"]}
    assert set(people) == {"mia.cloud", "dad", "noah", "lea"} and people["lea"]["is_moderator"] is False
    assert ask("noah", "remove_participant", token=family, attendee_id=people["dad"]["attendee_id"]).status == "FAILURE"
    ok("mom", "remove_participant", token=family, attendee_id=people["lea"]["attendee_id"])
    assert ok("lea", "list")["conversations"] == []
    refused = ask("noah", "create_group", message="Kids", participants=["lea"])
    assert refused.status == "FAILURE" and "parent" in refused.message
    assert ask("noah", "delete_conversation", token=family, delete_only=True).status == "FAILURE"
    assert ok("noah", "delete_conversation", token=family) == {"deleted": False, "left": True}
    assert ok("mom", "delete_conversation", token=family) == {"deleted": True}
    assert ok("dad", "list")["conversations"] == []


def test_a_chat_of_two_comes_back_with_what_was_said(house):
    token = ok("noah", "open", target_user="mia.cloud")["conversation"]["token"]
    say("noah", token, "I need to talk")
    [room] = ok("mom", "list")["conversations"]
    assert (room["type"], room["display_name"]) == (1, "Noah")
    ok("mom", "delete_conversation", token=token)
    assert ok("mom", "list")["conversations"] == []
    say("noah", token, "please")
    assert [m["message"] for m in ok("mom", "messages", token=token)["messages"]] == ["please", "I need to talk"]
    assert ok("mom", "open", target_user="noah")["conversation"]["token"] == token


def test_a_message_by_voice_finds_the_person_and_the_group(house, family):
    assert "Dan" in ask("mom", "send", target_user="dan", message="on my way").message
    assert ok("dad", "list")["conversations"][0]["last_message"] == "on my way"
    ok("mom", "send", target_room="family chat", message="home soon")
    assert ok("noah", "messages", token=family)["messages"][0]["message"] == "home soon"


def test_a_speaker_that_knows_nobody_may_write_to_the_family_but_read_nothing(house, family):
    say("mom", family, "only for us")
    ok("household", "send", target_room="Family", message="dinner is ready")
    newest = ok("mom", "messages", token=family)["messages"][0]
    assert newest["actor_id"] == "jarvis" and newest["message"].endswith("dinner is ready") and "[From" in newest["message"]
    assert "only for us" not in str(ask("household", "list"))
    assert ask("household", "messages", token=family).status == "FAILURE"
    # Said up front, so the worker that answers "@Jarvis" does not keep asking.
    assert ok("household", "list")["conversations"][0]["can_read"] is False
    assert ok("mom", "list")["conversations"][0]["can_read"] is True


def test_jarvis_answers_as_himself_where_the_person_may_write(house, family):
    async def answer(user):
        provider = await family_chat.own_chat(SimpleNamespace(user=user, nextcloud_user=None))
        return await talk._post_as_jarvis(provider, family, {"message": "It is six."})

    assert asyncio.run(answer("noah"))[0] is True
    assert ok("mom", "messages", token=family)["messages"][0]["actor_id"] == "jarvis"
    assert asyncio.run(answer("lea"))[0] is False


def test_old_chats_keep_their_token_and_their_numbers(house):
    start = datetime(2026, 1, 1, tzinfo=UTC)
    old = {"token": "abc123", "kind": "group", "name": "Old", "members": [
        {"username": "mom", "family_role": "mother", "last_read": 502}, {"username": "noah", "family_role": "child"}],
        "messages": [{"talk_id": 501 + n, "sender": "noah" if n else "talk:gran", "body": f"m{n}", "created_at": (start + timedelta(minutes=n)).isoformat(),
                      "meta": {} if n else {"sender_name": "Gran"}} for n in range(3)]}
    assert httpx.post(f"{house.url}/import/room", json=old, headers={"X-Internal-Secret": SECRET}).status_code == 200
    page = ok("mom", "messages", token="abc123")["messages"]
    assert [m["id"] for m in page] == [503, 502, 501] and page[-1]["actor_display_name"] == "Gran"
    room = ok("mom", "list")["conversations"][0]
    assert room["token"] == "abc123" and room["unread_messages"] == 1 and room["last_read"] == 502
    assert say("mom", "abc123", "new")["id"] == 504
    # Started again later, with something Talk got in between under a number that is taken here by now.
    old["messages"].append({"talk_id": 504, "sender": "noah", "body": "late", "created_at": (start + timedelta(hours=1)).isoformat()})
    assert httpx.post(f"{house.url}/import/room", json=old, headers={"X-Internal-Secret": SECRET}).status_code == 200
    assert len({m["id"] for m in ok("mom", "messages", token="abc123")["messages"]}) == 5


def test_messages_from_before_the_numbers_get_one(house, family):
    from services.chat.models import Message, utcnow
    from services.chat.talk_shape import number_old_messages

    say("mom", family, "a")
    with Session(house.chat.engine) as session:
        session.connection().exec_driver_sql("DROP INDEX uq_chat_message_number")
        session.connection().exec_driver_sql("UPDATE chat_messages SET number = NULL")
        room = session.exec(select(Message)).first().room_id
        session.connection().exec_driver_sql(
            "INSERT INTO chat_messages (id, room_id, sender, kind, body, created_at, meta) VALUES ('old', ?, 'dad', 'text', 'b', ?, '{\"talk_id\": 70}')",
            (room, str(utcnow() - timedelta(days=9))))
        session.commit()
    assert number_old_messages(house.chat.engine) == 2
    assert [(m["message"], m["id"]) for m in ok("mom", "messages", token=family)["messages"]] == [("a", 71), ("b", 70)]


def test_when_the_chat_does_not_answer_nothing_goes_to_talk(house, family, monkeypatch):
    monkeypatch.setattr(family_chat.config, "CHAT_SVC_URL", "http://127.0.0.1:9")
    result = ask("mom", "send", token=family, message="hello")
    assert result.status == "FAILURE" and result.message == family_chat.NOT_THERE


def test_the_copying_of_old_chats_still_reads_talk(house, monkeypatch):
    monkeypatch.setattr(talk, "resolve_personal_data_provider", lambda _ctx: None)
    result = ask("mom", "list", nextcloud_talk=True)
    assert result.status == "FAILURE" and "Mia" not in str(result)


def test_the_shape_is_only_for_our_own_services(house):
    assert httpx.post(f"{house.url}/talk", json={"method": "GET", "path": "/x", "username": "mom"}).status_code == 401
    assert httpx.get(f"{house.url}/internal/talk/files/1").status_code == 401


def test_talk_stays_until_the_household_switches(monkeypatch):
    monkeypatch.setattr(family_chat, "_backend", (0.0, ""))
    assert asyncio.run(family_chat.own_chat(SimpleNamespace(user="mom", nextcloud_user=None))) is None
