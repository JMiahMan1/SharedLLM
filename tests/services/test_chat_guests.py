"""Guests of the family chat, the whole way through gateway and chat service, and what they try.

Built on the servers of test_chat_files: everything here is a real request with a real cookie.
"""

from __future__ import annotations

import re
import threading
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
from sqlmodel import Session, select

from tests.services.test_chat_files import SECRET, attachment, house, photo, send  # noqa: F401 - house is a fixture

ROOT = Path(__file__).resolve().parents[2]
PEOPLE = {"mom": ("mother", "Anna"), "dad": ("father", "Ben"), "noah": ("child", "Noah S.")}


@pytest.fixture()
def home(house, monkeypatch):  # noqa: F811
    from services.chat import guests
    from services.gateway import chat_routes, guest_routes

    async def identity(request):
        user = request.headers.get("x-test-user")
        if not user:
            raise chat_routes.HTTPException(status_code=401, detail="Authentication required")
        return {"user": user, "family_role": PEOPLE[user][0]}

    async def roles():
        return {name: role for name, (role, _name) in PEOPLE.items()}

    async def names():
        return {name: called for name, (_role, called) in PEOPLE.items()}

    monkeypatch.setattr(chat_routes, "_identity", identity)
    monkeypatch.setattr(chat_routes, "_household_role_map", roles)
    monkeypatch.setattr(guest_routes, "_household_names", names)
    guests._requests.clear()
    guests._posts.clear()
    base = house.url.removesuffix("/api/chat/rooms")
    house.parent = httpx.Client(base_url=f"{base}/api/chat", headers={"x-test-user": "mom"})
    house.child = httpx.Client(base_url=f"{base}/api/chat", headers={"x-test-user": "noah"})
    house.base = base
    with house.parent, house.child:
        yield house


def link(home, name="Grandma", rooms=None):
    answer = home.parent.post("/guests", json={"name": name, "room_ids": [home.family] if rooms is None else rooms})
    assert answer.status_code == 200, answer.text
    return answer.json()


def come_in(home, token):
    guest = httpx.Client(base_url=f"{home.base}/api/guest")
    answer = guest.post("/accept", json={"token": token})
    assert answer.status_code == 200, answer.text
    assert token not in answer.text and "token" not in answer.json()
    return guest


def messages(guest, room):
    answer = guest.get(f"/rooms/{room}/messages")
    assert answer.status_code == 200, answer.text
    return answer.json()["messages"]


def test_a_guest_joins_reads_from_then_on_and_writes(home):
    home.parent.post(f"/rooms/{home.family}/messages", json={"body": "said before"})
    invited = link(home)
    grandma = come_in(home, invited["token"])
    said = home.parent.post(f"/rooms/{home.family}/messages", json={"body": "Welcome!"}).json()
    home.parent.post(f"/rooms/{home.family}/messages/{said['id']}/reactions", json={"emoji": "❤️"})

    rooms = grandma.get("/rooms").json()
    assert rooms["name"] == "Grandma"
    assert [(r["id"], sorted(r["people"]), r["unread"]) for r in rooms["rooms"]] == [(home.family, ["Anna", "Noah S."], True)]
    [seen] = messages(grandma, home.family)
    assert (seen["sender"], seen["text"], seen["mine"]) == ("Anna", "Welcome!", False)
    assert seen["reactions"] == [{"emoji": "❤️", "count": 1, "mine": False}]
    # Nobody's login name, nor anything else of the message, gets out.
    assert set(seen) == {"id", "sender", "text", "mine", "at", "edited", "deleted", "reply_to_id", "files", "reactions"}
    assert '"mom"' not in str(rooms) + str(seen)

    mine = grandma.post(f"/rooms/{home.family}/messages", json={"body": "Thank you", "reply_to_id": said["id"]})
    assert mine.status_code == 200 and mine.json()["mine"] is True
    assert grandma.put(f"/rooms/{home.family}/messages/{said['id']}/reaction", json={"emoji": "🎄"}).status_code == 200
    assert grandma.post(f"/rooms/{home.family}/read", json={"message_id": mine.json()["id"]}).status_code == 200
    family = home.parent.get(f"/rooms/{home.family}/messages").json()["messages"][-1]
    assert family["sender_name"] == "Grandma" and family["sender"].startswith("guest:")


def test_a_link_works_once_even_when_opened_twice_at_the_same_moment(home):
    token, codes = link(home)["token"], []
    tries = [threading.Thread(target=lambda: codes.append(httpx.post(f"{home.base}/api/guest/accept", json={"token": token}).status_code)) for _ in range(6)]
    [t.start() for t in tries]
    [t.join() for t in tries]
    assert sorted(codes) == [200] + [404] * 5


def test_old_links_do_not_work(home):
    from services.chat.models import GuestInvite

    first = link(home)
    second = home.parent.post(f"/guests/{first['username']}/link").json()
    assert httpx.post(f"{home.base}/api/guest/accept", json={"token": first["token"]}).status_code == 404
    with Session(home.chat.engine) as session:
        row = session.exec(select(GuestInvite)).one()
        assert second["token"] not in str(row)  # only its hash is kept
        row.expires_at -= timedelta(days=8)
        session.add(row)
        session.commit()
    assert httpx.post(f"{home.base}/api/guest/accept", json={"token": second["token"]}).status_code == 404


def test_the_cookie_is_out_of_reach_of_scripts_and_other_sites(home):
    answer = httpx.post(f"{home.base}/api/guest/accept", json={"token": link(home)["token"]}, headers={"X-Forwarded-Proto": "https"})
    cookie = answer.headers["set-cookie"].lower()
    assert all(part in cookie for part in ("httponly", "samesite=strict", "secure", "path=/api/guest"))


def test_only_parents_manage_guests(home):
    guest = link(home)["username"]
    asked = [
        home.child.get("/guests"), home.child.post("/guests", json={"name": "Friend", "room_ids": [home.family]}),
        home.child.post(f"/guests/{guest}/link"), home.child.patch(f"/guests/{guest}", json={"paused": True}),
        home.child.put(f"/guests/{guest}/children/noah", json={"allowed": True}), home.child.delete(f"/guests/{guest}"),
        home.child.post("/rooms", json={"kind": "dm", "members": [guest]}),
        home.child.post("/rooms", json={"kind": "group", "name": "Ours", "members": ["mom", guest]}),
    ]
    assert [answer.status_code for answer in asked] == [403] * len(asked)
    assert home.parent.post("/rooms", json={"kind": "dm", "members": ["guest:made-up"]}).status_code == 400


def test_a_parent_invites_only_to_group_rooms_of_their_own(home):
    others = httpx.post(f"{home.base}/api/chat/rooms", json={"kind": "group", "name": "Dad's", "members": ["noah"]}, headers={"x-test-user": "dad"}).json()["id"]
    assert home.parent.post("/guests", json={"name": "A", "room_ids": [others]}).status_code == 403
    assert home.parent.get("/guests").json()["guests"] == []


def test_a_guest_sees_no_other_room_and_is_not_told_there_is_one(home):
    grandma = come_in(home, link(home)["token"])
    secret = home.parent.post(f"/rooms/{home.parents}/messages", json={"body": "surprise"}).json()["id"]
    for room in (home.parents, "no-such-room"):
        asked = [
            grandma.get(f"/rooms/{room}/messages"), grandma.post(f"/rooms/{room}/messages", json={"body": "x"}),
            grandma.put(f"/rooms/{room}/messages/{secret}/reaction", json={"emoji": "🎄"}),
            grandma.post(f"/rooms/{room}/read", json={"message_id": secret}),
        ]
        assert {(a.status_code, a.json()["detail"]) for a in asked} == {(404, "Room not found")}
        assert grandma.get(f"/rooms/{room}/files/x").json() == {"detail": "File not found"}
    # Nor through a room of their own.
    assert grandma.put(f"/rooms/{home.family}/messages/{secret}/reaction", json={"emoji": "🎄"}).status_code == 404
    assert grandma.get(f"/rooms/{home.family}/messages", params={"before": secret}).status_code == 404
    assert grandma.get(f"/rooms/{home.family}%2F..%2F{home.parents}/messages").status_code == 404


def test_the_guest_session_opens_nothing_else(home):
    """Every route of the chat service, and every route of the gateway's chat, with only a guest's key."""
    guest = come_in(home, link(home)["token"])
    key = guest.cookies["jarvis_guest"]
    checked = 0
    for template, methods in home.chat.app.openapi()["paths"].items():
        path = re.sub(r"{[^}]+}", home.family, template)
        for method in map(str.upper, methods):
            if path in ("/health", "/info"):
                continue
            checked += 1
            direct = httpx.request(method, home.chat_url + path, headers={"X-Guest-Token": key}, json={})
            assert direct.status_code == 401, (method, path)
            # /internal and /import are for other services, which show the secret and no person.
            if not path.startswith(("/guest/", "/internal/", "/import/")):
                inside = httpx.request(method, home.chat_url + path, headers={"X-Guest-Token": key, "X-Internal-Secret": SECRET}, json={})
                assert inside.status_code in (400, 401, 403, 404, 422), (method, path)
                through = httpx.request(method, f"{home.base}/api/chat{path}", cookies={"jarvis_guest": key}, json={})
                assert through.status_code in (401, 404, 405, 422), (method, path)
    assert checked > 35


def test_no_other_part_of_jarvis_knows_the_guest_cookie_or_key():
    users = {
        str(path.relative_to(ROOT)) for path in (ROOT / "services").rglob("*.py")
        if "node_modules" not in path.parts and re.search(r"jarvis_guest|X-Guest-Token|x_guest_token", path.read_text(errors="ignore"))
    }
    assert users == {"services/gateway/guest_routes.py", "services/chat/guests.py"}


def test_private_messages_with_a_child_only_while_a_parent_allows_them(home):
    guest = link(home)
    grandma = come_in(home, guest["token"])
    assert home.parent.put(f"/guests/{guest['username']}/children/dad", json={"allowed": True}).status_code == 400

    def private():
        return [room["id"] for room in grandma.get("/rooms").json()["rooms"] if room["kind"] == "dm"]

    assert private() == []
    assert home.parent.put(f"/guests/{guest['username']}/children/noah", json={"allowed": True}).status_code == 200
    [room] = private()
    assert grandma.post(f"/rooms/{room}/messages", json={"body": "Hello Noah"}).status_code == 200
    assert home.child.post(f"/rooms/{room}/messages", json={"body": "Hi"}).status_code == 200
    assert home.parent.get("/guests").json()["guests"][0]["children"] == ["noah"]
    home.parent.put(f"/guests/{guest['username']}/children/noah", json={"allowed": False})
    assert private() == [] and home.parent.get("/guests").json()["guests"][0]["children"] == []
    assert grandma.post(f"/rooms/{room}/messages", json={"body": "still?"}).status_code == 404
    assert home.child.post(f"/rooms/{room}/messages", json={"body": "still?"}).status_code == 404
    home.parent.put(f"/guests/{guest['username']}/children/noah", json={"allowed": True})
    assert private() == [room]


def test_paused_removed_and_signed_out_count_at_once(home):
    guest = link(home)
    grandma = come_in(home, guest["token"])
    home.parent.patch(f"/guests/{guest['username']}", json={"paused": True})
    assert grandma.get("/rooms").status_code == 403
    home.parent.patch(f"/guests/{guest['username']}", json={"paused": False})
    grandma.post(f"/rooms/{home.family}/messages", json={"body": "I am here"})
    assert home.parent.delete(f"/guests/{guest['username']}").status_code == 200
    assert grandma.get("/rooms").status_code == 401
    kept = home.parent.get(f"/rooms/{home.family}/messages").json()["messages"][-1]
    assert (kept["body"], kept["sender_name"]) == ("I am here", "Grandma (former guest)")
    assert guest["username"] not in str(home.parent.get(f"/rooms/{home.family}").json()["members"])
    assert home.parent.post(f"/rooms/{home.family}/members", json={"username": guest["username"]}).status_code == 400

    other = link(home, "Uncle")
    uncle = come_in(home, other["token"])
    key = uncle.cookies["jarvis_guest"]
    uncle.post("/sign-out")
    assert httpx.get(f"{home.base}/api/guest/rooms", cookies={"jarvis_guest": key}).status_code == 401
    actions = [event["action"] for event in home.parent.get("/guests").json()["guests"][0]["events"]]
    assert actions == ["signed out", "signed in", "invited"]


def test_messages_go_too_when_a_parent_wants_that(home):
    guest = link(home)
    come_in(home, guest["token"]).post(f"/rooms/{home.family}/messages", json={"body": "unkind"})
    home.parent.delete(f"/guests/{guest['username']}", params={"delete_messages": "true"})
    assert "unkind" not in home.parent.get(f"/rooms/{home.family}/messages").text


def test_after_thirty_days_away_a_new_link_is_needed(home):
    from services.chat.models import GuestSession

    grandma = come_in(home, link(home)["token"])
    with Session(home.chat.engine) as session:
        row = session.exec(select(GuestSession)).one()
        assert grandma.cookies["jarvis_guest"] not in str(row)
        row.last_used_at -= timedelta(days=31)
        session.add(row)
        session.commit()
    assert grandma.get("/rooms").status_code == 401


def test_pictures_are_to_look_at_and_other_files_are_not_handed_out(home):
    before = attachment(send(home, photo(), "old.jpg", "image/jpeg", user="mom"))["file_id"]
    grandma = come_in(home, link(home)["token"])
    # Joined with the invitation, so this one came earlier; the next two did not.
    picture = attachment(send(home, photo(), "Noah at school.jpg", "image/jpeg", user="mom"))["file_id"]
    letter = attachment(send(home, b"tax", "tax 2026.txt", "text/plain", user="mom"))["file_id"]
    seen = grandma.get(f"/rooms/{home.family}/files/{picture}")
    assert seen.status_code == 200 and seen.headers["content-type"] == "image/jpeg"
    assert seen.headers["content-disposition"] == "inline" and seen.headers["cache-control"] == "no-store"
    assert grandma.get(f"/rooms/{home.family}/files/{letter}").status_code == 403
    assert grandma.get(f"/rooms/{home.family}/files/{before}").status_code == 404
    assert httpx.get(f"{home.base}/api/guest/rooms/{home.family}/files/{picture}").status_code == 401
    listed = messages(grandma, home.family)
    assert [file["viewable"] for message in listed for file in message["files"]] == [True, False]
    assert "school" not in str(listed) and "tax" not in str(listed)


def test_limits_on_what_a_guest_sends(home, monkeypatch):
    from services.chat import guests

    grandma = come_in(home, link(home)["token"])
    say = lambda text: grandma.post(f"/rooms/{home.family}/messages", json={"body": text}).status_code  # noqa: E731
    assert say("x" * 4001) == 422 and say("x" * 40_000) == 413 and say("  ") == 400
    assert grandma.post(f"/rooms/{home.family}/messages", content=b"[]").status_code == 400
    said = home.parent.post(f"/rooms/{home.family}/messages", json={"body": "hi"}).json()["id"]
    assert grandma.put(f"/rooms/{home.family}/messages/{said}/reaction", json={"emoji": "bad word"}).status_code == 400
    monkeypatch.setattr(guests, "MAX_POSTS", 3)
    assert [say("hello") for _ in range(4)] == [200, 200, 200, 429]
    monkeypatch.setattr(guests, "MAX_REQUESTS", 1)
    assert grandma.get("/rooms").status_code == 429
