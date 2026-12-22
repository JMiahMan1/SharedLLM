"""Beloved (couple's page) vs family/private chat store isolation.

Beloved keeps sealed records under ``beloved/<token>/`` (notes, prayers, hearts,
days, plans, etc.). The family/private chat keeps its own encrypted content in
separate stores: messages (``messages/<token>/``), gallery entries
(``gallery/<token>/``) and blobs (``blobs/<token>/``). These are different kinds
of encrypted content that must never be readable through, or mixed into, each
other's stores or routes.
"""

from __future__ import annotations

import base64
import json

from services.gateway import beloved, private_chat, private_chat_messages
from services.gateway.tests.test_private_chat import (  # noqa: F401
    PEOPLE,
    _as,
    _create,
    env,
)

TOKEN = "room123abc"
BELOVED_BASE = f"/api/private-chat/chats/{TOKEN}/beloved"
MESSAGES_BASE = f"/api/private-chat/chats/{TOKEN}/messages"
GALLERY_BASE = f"/api/private-chat/chats/{TOKEN}/gallery"


def _envelope(label: bytes) -> str:
    """A well-formed sealed envelope whose ciphertext is distinguishable."""
    body = {
        "kind": "sealed",
        "title": "Encrypted message",
        "v": 1,
        "iv": base64.b64encode(b"\x01" * 12).decode(),
        "ct": base64.b64encode(label + b"\x02" * 32).decode(),
    }
    return f"\U0001f512 Encrypted message\n\n```jarvis-envelope\n{json.dumps(body)}\n```"


def _make_couple(env):  # noqa: F811
    assert _create(env).status_code == 200
    env["redis"].kv.clear()
    return env


def _add_beloved(env, kind="note", user="alex", label=b"BELOVED-ONLY"):  # noqa: F811
    resp = env["client"].post(
        f"{BELOVED_BASE}/{kind}",
        json={"sealed": _envelope(label)},
        headers=_as(user),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _send_message(env, user="alex", label=b"FAMILY-CHAT-ONLY"):  # noqa: F811
    resp = env["client"].post(
        MESSAGES_BASE,
        json={"sealed": _envelope(label)},
        headers=_as(user),
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["detail"]["message"]


def _add_gallery(env, user="alex", label=b"GALLERY-ONLY"):  # noqa: F811
    # Gallery entries are stored through the private chat store (same family chat
    # content domain). Use the store directly to avoid coupling to upload routes.
    return private_chat.get_store().add_entry(TOKEN, user, _envelope(label))


def test_beloved_and_family_chat_stores_use_separate_directories(env):  # noqa: F811
    _make_couple(env)
    beloved_record = _add_beloved(env)
    message = _send_message(env)
    gallery = _add_gallery(env)

    root = env["root"]
    beloved_file = root / "beloved" / TOKEN / "note" / f"{beloved_record['id']}.json"
    message_file = root / "messages" / TOKEN / "m" / f"{message['id']}.json"
    gallery_file = root / "gallery" / TOKEN / f"{gallery['id']}.json"

    assert beloved_file.is_file()
    assert message_file.is_file()
    assert gallery_file.is_file()

    # Beloved records live only under beloved/, never under messages/ or gallery/.
    beloved_bytes = beloved_file.read_bytes()
    assert json.loads(beloved_bytes)["id"] == beloved_record["id"]
    assert not any(p.read_bytes() == beloved_bytes for p in (root / "messages").rglob("*.json"))
    assert not any(p.read_bytes() == beloved_bytes for p in (root / "gallery").rglob("*.json"))

    # Family chat message/gallery content lives only under its own stores.
    message_bytes = message_file.read_bytes()
    gallery_bytes = gallery_file.read_bytes()
    assert json.loads(message_bytes)["id"] == message["id"]
    assert json.loads(gallery_bytes)["id"] == gallery["id"]
    assert not any(p.read_bytes() == message_bytes for p in (root / "beloved").rglob("*.json"))
    assert not any(p.read_bytes() == gallery_bytes for p in (root / "beloved").rglob("*.json"))


def test_beloved_store_listing_never_returns_family_chat_records(env):  # noqa: F811
    _make_couple(env)
    beloved_record = _add_beloved(env, kind="prayer", label=b"BELOVED-SECRET")
    message = _send_message(env, label=b"FAMILY-MESSAGE-SECRET")
    gallery = _add_gallery(env, label=b"FAMILY-GALLERY-SECRET")

    records = beloved.get_store().all(TOKEN)
    assert [r["id"] for r in records] == [beloved_record["id"]]
    dumped = json.dumps(records)
    assert "RkFNSUxZLU1FU1NBR0UtU0VDUkVU" not in dumped  # base64("FAMILY-MESSAGE-SECRET")
    assert "RkFNSUxZLUdBTExFUlktU0VDUkVU" not in dumped  # base64("FAMILY-GALLERY-SECRET")
    assert str(message["id"]) not in {str(r.get("id")) for r in records}
    assert gallery["id"] not in {r.get("id") for r in records}


def test_family_chat_stores_never_return_beloved_records(env):  # noqa: F811
    _make_couple(env)
    beloved_record = _add_beloved(env, kind="note", label=b"BELOVED-SECRET")
    message = _send_message(env, label=b"FAMILY-MESSAGE-SECRET")
    gallery = _add_gallery(env, label=b"FAMILY-GALLERY-SECRET")

    message_ids = private_chat_messages.get_store().ids(TOKEN)
    assert message_ids == [message["id"]]
    message_dump = json.dumps(private_chat_messages.get_store().page(TOKEN, 50))
    assert "QkVMT1ZFRC1TRUNSRVQ=" not in message_dump  # base64("BELOVED-SECRET")
    assert beloved_record["id"] not in message_dump

    gallery_entries = private_chat.get_store().entries(TOKEN)
    assert [e["id"] for e in gallery_entries] == [gallery["id"]]
    gallery_dump = json.dumps(gallery_entries)
    assert "QkVMT1ZFRC1TRUNSRVQ=" not in gallery_dump  # base64("BELOVED-SECRET")
    assert beloved_record["id"] not in gallery_dump


def test_beloved_routes_do_not_leak_family_chat_messages_or_gallery(env):  # noqa: F811
    _make_couple(env)
    beloved_record = _add_beloved(env, kind="day", label=b"BELOVED-ROUTE")
    _send_message(env, label=b"FAMILY-MESSAGE-ROUTE")
    gallery = _add_gallery(env, label=b"FAMILY-GALLERY-ROUTE")

    resp = env["client"].get(BELOVED_BASE, headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert [r["id"] for r in body["records"]] == [beloved_record["id"]]
    dumped = json.dumps(body)
    assert "RkFNSUxZLU1FU1NBR0UtUk9VVEU=" not in dumped  # base64("FAMILY-MESSAGE-ROUTE")
    assert "RkFNSUxZLUdBTExFUlktUk9VVEU=" not in dumped  # base64("FAMILY-GALLERY-ROUTE")
    assert gallery["id"] not in dumped
    # No message-shaped fields leak into the beloved record list.
    assert "message_type" not in dumped
    assert "actor_id" not in dumped

    # Beloved has no route that serves family chat message/gallery content.
    for path in ("messages", "gallery", "blobs"):
        resp = env["client"].get(f"{BELOVED_BASE}/{path}", headers=_as("alex"))
        assert resp.status_code != 200, path
        # Nothing that looks like a family-chat message list is returned.
        body_text = resp.text
        assert "RkFNSUxZLU1FU1NBR0UtUk9VVEU=" not in body_text
        assert "RkFNSUxZLUdBTExFUlktUk9VVEU=" not in body_text


def test_family_chat_routes_do_not_leak_beloved_records(env):  # noqa: F811
    _make_couple(env)
    beloved_record = _add_beloved(env, kind="prayer", label=b"BELOVED-SECRET-ROUTE")
    _send_message(env, label=b"FAMILY-MESSAGE-ROUTE")

    resp = env["client"].get(MESSAGES_BASE, headers=_as("alex"))
    assert resp.status_code == 200, resp.text
    body = resp.json()
    dumped = json.dumps(body)
    assert "QkVMT1ZFRC1TRUNSRVQtUk9VVEU=" not in dumped  # base64("BELOVED-SECRET-ROUTE")
    assert beloved_record["id"] not in dumped
    # Message payload shape is the family chat message shape, not a beloved record.
    assert body["detail"]["messages"]
    message = body["detail"]["messages"][0]
    assert "kind" not in message
    assert "message" in message  # sealed envelope is carried as the message body
    assert "actor_id" in message
    # No beloved-record fields leak into message payloads.
    assert "updated_at" not in message
    assert "own" not in message


def test_beloved_record_id_cannot_read_or_delete_family_chat_gallery_entry(env):  # noqa: F811
    _make_couple(env)
    gallery = _add_gallery(env, label=b"GALLERY-STAYS")
    beloved_record = _add_beloved(env, kind="note", label=b"BELOVED-NOTE")

    # The gallery store only resolves its own ids; a beloved record id is not a gallery entry.
    assert private_chat.get_store().entry_path(TOKEN, beloved_record["id"]).is_file() is False

    # Gallery entries remain intact and unreadable through beloved record routes.
    assert env["client"].delete(f"{BELOVED_BASE}/note/{gallery['id']}", headers=_as("alex")).status_code == 404
    assert private_chat.get_store().entry_path(TOKEN, gallery["id"]).is_file()
    entries = private_chat.get_store().entries(TOKEN)
    assert [e["id"] for e in entries] == [gallery["id"]]
    assert entries[0]["sealed"] == gallery["sealed"]


def test_family_chat_message_delete_does_not_delete_beloved_record(env):  # noqa: F811
    _make_couple(env)
    beloved_record = _add_beloved(env, kind="note", label=b"BELOVED-SURVIVES")
    message = _send_message(env, label=b"FAMILY-MESSAGE")

    # Delete the real family chat message.
    resp = env["client"].delete(f"{MESSAGES_BASE}/{message['id']}", headers=_as("alex"))
    assert resp.status_code == 200, resp.text

    # The beloved record is untouched.
    kept = beloved.get_store().get(TOKEN, "note", beloved_record["id"])
    assert kept is not None
    assert kept["sealed"] == beloved_record["sealed"]
    listed = env["client"].get(BELOVED_BASE, headers=_as("alex")).json()["records"]
    assert [r["id"] for r in listed] == [beloved_record["id"]]


def test_beloved_remove_all_does_not_delete_family_chat_messages_or_gallery(env):  # noqa: F811
    _make_couple(env)
    _add_beloved(env, kind="note", label=b"BELOVED-GONE")
    message = _send_message(env, label=b"FAMILY-MESSAGE-STAYS")
    gallery = _add_gallery(env, label=b"FAMILY-GALLERY-STAYS")

    beloved.get_store().remove_all(TOKEN)

    assert beloved.get_store().all(TOKEN) == []
    assert private_chat_messages.get_store().ids(TOKEN) == [message["id"]]
    assert [e["id"] for e in private_chat.get_store().entries(TOKEN)] == [gallery["id"]]
    # The family chat routes still serve the family chat content.
    resp = env["client"].get(MESSAGES_BASE, headers=_as("alex"))
    assert resp.status_code == 200
    assert resp.json()["detail"]["messages"][0]["id"] == message["id"]


def test_beloved_records_are_scoped_to_their_chat_token(env):  # noqa: F811
    """A couple's beloved records are not readable under another chat token."""
    _make_couple(env)
    _add_beloved(env, kind="note", label=b"ONLY-THIS-CHAT")

    other_token = "otherroom999"
    # No beloved records exist for a different token; listing is empty, not a leak.
    assert beloved.get_store().all(other_token) == []
    resp = env["client"].get(f"/api/private-chat/chats/{other_token}/beloved", headers=_as("alex"))
    # Not a member of this token (it doesn't exist) -> same 404 as any missing chat.
    assert resp.status_code == 404
    assert resp.json()["detail"] == "Not available."
