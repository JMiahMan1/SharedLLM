"""Every mail action against a fake IMAP server, with and without MOVE.

The server keeps folders, UIDs and flags in dictionaries and answers only the
commands a correct server knows: an unknown command is an error, never a quiet
success. All the mail here is made up, on ``mail.invalid``.
"""

from __future__ import annotations

from typing import Any

import pytest

from services.mail import adapter
from services.mail.adapter import ImapConfig, MailCowImapAdapter, MailError


class IMAPError(adapter.imaplib.IMAP4.error):
    """What a refused command looks like on the wire."""


class FakeMailServer:
    """Folders of UIDs, flags per UID, and MOVE only when the server offers it."""

    def __init__(
        self,
        *,
        with_move: bool = True,
        trash: str | None = "Trash",
        archive: str | None = "Archive",
        flags_by_uid: dict[int, str] | None = None,
    ) -> None:
        self.with_move = with_move
        self.trash_name = trash
        self.archive_name = archive
        self.folders: dict[str, dict[int, str]] = {"INBOX": dict(flags_by_uid or {1: "", 2: "\\Seen", 3: "", 4: "\\Seen \\Flagged"})}
        if trash:
            self.folders[trash] = {90: ""}
        if archive:
            self.folders[archive] = {}
        self.special: dict[str, str] = {}
        if trash:
            self.special["Trash"] = trash
        if archive:
            self.special["Archive"] = archive
        # A real server gives a message a new number in every folder it goes to.
        self.next_uid = {name: 200 + 100 * index for index, name in enumerate(self.folders)}
        self.message_ids: dict[tuple[str, int], str] = {
            (name, uid): f"<{name.lower()}-{uid}@mail.invalid>" for name, uids in self.folders.items() for uid in uids
        }
        self.selected = "INBOX"
        self.readonly = True
        self.commands: list[tuple[Any, ...]] = []
        self.created: list[str] = []
        self.capabilities: tuple[str, ...] = ("IMAP4REV1", "UIDPLUS") + (("MOVE",) if with_move else ())

    # -- the imaplib surface the adapter uses ------------------------------

    def login(self, user: str, password: str) -> tuple[str, list]:
        self.commands.append(("LOGIN", user))
        return "OK", [b"logged in"]

    def starttls(self, ssl_context: Any = None) -> tuple[str, list]:
        return "OK", [b"go ahead"]

    def capability(self) -> tuple[str, list]:
        return "OK", [" ".join(self.capabilities).encode()]

    def list(self) -> tuple[str, list]:
        lines: list[bytes] = []
        for name in self.folders:
            flags = ["\\HasNoChildren"]
            for use, folder in self.special.items():
                if folder.lower() == name.lower():
                    flags = [use]
            lines.append(f'({" ".join(flags)}) "/" "{name}"'.encode())
        return "OK", lines

    def select(self, folder: str, readonly: bool = False) -> tuple[str, list]:
        name = folder.strip('"')
        if name not in self.folders:
            raise IMAPError(f"no such mailbox {name}")
        self.selected, self.readonly = name, readonly
        return "OK", [str(len(self.folders[name])).encode()]

    def create(self, folder: str) -> tuple[str, list]:
        name = folder.strip('"')
        self.created.append(name)
        self.folders.setdefault(name, {})
        return "OK", [b"created"]

    def expunge(self) -> tuple[str, list]:
        folder = self.folders[self.selected]
        gone = [uid for uid, flags in folder.items() if "\\deleted" in flags.lower()]
        for uid in gone:
            del folder[uid]
        return "OK", [str(uid).encode() for uid in gone]

    def logout(self) -> tuple[str, list]:
        return "BYE", [b"bye"]

    def uid(self, command: str, *args: Any) -> tuple[str, list]:
        self.commands.append((command, *args))
        verb = command.upper()
        if verb == "SEARCH":
            return self._search(*args)
        if verb == "FETCH":
            return self._fetch(args[0], args[1])
        if verb == "STORE":
            return self._store(*args)
        if verb == "COPY":
            return self._copy(args[0], args[1])
        if verb == "MOVE":
            return self._move(args[0], args[1])
        if verb == "EXPUNGE":
            return self._uid_expunge(args[0])
        raise IMAPError(f"unknown command {verb}")

    # -- helpers -----------------------------------------------------------

    def _uids(self, uid_set: Any) -> list[int]:
        text = uid_set.decode() if isinstance(uid_set, bytes) else str(uid_set)
        return [int(part) for part in text.split(",") if part.strip()]

    def _search(self, *args: Any) -> tuple[str, list]:
        wanted = " ".join(str(arg) for arg in args).upper()
        folder = self.folders[self.selected]
        if args[:2] == ("HEADER", "Message-ID"):
            part = str(args[2]).strip('"')
            uids = [uid for uid in folder if part in self.message_ids.get((self.selected, uid), "")]
        elif "DELETED" in wanted:
            uids = [uid for uid, flags in folder.items() if "\\deleted" in flags.lower()]
        else:
            uids = sorted(folder)
        return "OK", [b" ".join(b"%d" % uid for uid in uids)]

    def _fetch(self, uid_set: Any, what: str) -> tuple[str, list]:
        folder = self.folders[self.selected]
        if "MESSAGE-ID" in what:
            rows: list[Any] = []
            for uid in self._uids(uid_set):
                if uid in folder:
                    value = self.message_ids.get((self.selected, uid), "")
                    text = (f"Message-ID: {value}\r\n\r\n" if value else "\r\n").encode()
                    rows += [(b"%d (UID %d BODY[HEADER.FIELDS (MESSAGE-ID)] {%d}" % (uid, uid, len(text)), text), b")"]
            return "OK", rows
        rows = [
            f"{uid} (UID {uid} FLAGS ({folder[uid]}))".encode()
            for uid in self._uids(uid_set)
            if uid in folder
        ]
        return "OK", rows

    def _store(self, uid_set: Any, *spec: Any) -> tuple[str, list]:
        if self.readonly:
            raise IMAPError("mailbox is read-only")
        text = " ".join(str(part) for part in spec)
        adding = "+FLAGS" in text
        flags = text[text.index("(") + 1 : text.index(")")].split()
        folder = self.folders[self.selected]
        for uid in self._uids(uid_set):
            current = folder.get(uid, "").split()
            for flag in flags:
                if adding and flag not in current:
                    current.append(flag)
                if not adding and flag in current:
                    current.remove(flag)
            folder[uid] = " ".join(current)
        return "OK", [b"stored"]

    def _copy(self, uid_set: Any, target: Any) -> tuple[str, list]:
        name = str(target).strip('"')
        if name not in self.folders:
            raise IMAPError("no such mailbox")
        source, destination = self.folders[self.selected], self.folders[name]
        for uid in self._uids(uid_set):
            if uid in source:
                new_uid = self.next_uid.setdefault(name, 900)
                self.next_uid[name] = new_uid + 1
                destination[new_uid] = source[uid]
                self.message_ids[(name, new_uid)] = self.message_ids.get((self.selected, uid), "")
        return "OK", [b"copied"]

    def _move(self, uid_set: Any, target: Any) -> tuple[str, list]:
        if not self.with_move:
            raise IMAPError("MOVE is not supported")
        self._copy(uid_set, target)
        self._uid_expunge(uid_set)
        return "OK", [b"moved"]

    def _uid_expunge(self, uid_set: Any) -> tuple[str, list]:
        if "UIDPLUS" not in self.capabilities:
            raise IMAPError("UID EXPUNGE is not supported")
        folder = self.folders[self.selected]
        for uid in self._uids(uid_set):
            folder.pop(uid, None)
        return "OK", [b"expunged"]

    # -- what the test asks it afterwards ----------------------------------

    def flags_in(self, folder: str, uid: int) -> str:
        return self.folders[folder][uid]

    def holds(self, folder: str, message_id: str) -> bool:
        return any(self.message_ids.get((folder, uid)) == message_id for uid in self.folders[folder])

    def verbs(self) -> list[str]:
        return [str(command[0]).upper() for command in self.commands]


@pytest.fixture()
def config() -> ImapConfig:
    return ImapConfig(
        host="imap.mail.invalid",
        port=993,
        tls=True,
        user="casey@mail.invalid",
        password="not-a-real-password",
    )


def _adapter(monkeypatch: pytest.MonkeyPatch, config: ImapConfig, server: FakeMailServer) -> MailCowImapAdapter:
    def _factory(host: str, port: int, **_kwargs: Any) -> FakeMailServer:
        return server

    # Only the TLS constructor: patching imaplib.IMAP4 as well would hide the
    # real IMAP4.error that the adapter catches.
    monkeypatch.setattr(adapter.imaplib, "IMAP4_SSL", _factory)
    return MailCowImapAdapter(config)


@pytest.mark.parametrize("with_move", [True, False])
def test_mark_read_and_unread(monkeypatch: pytest.MonkeyPatch, config: ImapConfig, with_move: bool) -> None:
    server = FakeMailServer(with_move=with_move)
    mail = _adapter(monkeypatch, config, server)

    read = mail.apply_action("INBOX", [1, 3], "mark_read")
    assert read["ok"] is True and read["failed"] == 0
    assert read["action"] == "mark_read" and read["folder"] == "INBOX"
    assert all(row["ok"] for row in read["results"])
    assert "\\Seen" in server.flags_in("INBOX", 1)
    assert "\\Seen" in server.flags_in("INBOX", 3)

    unread = mail.apply_action("INBOX", [2], "mark_unread")
    assert unread["ok"] is True
    assert "Seen" not in server.flags_in("INBOX", 2)


@pytest.mark.parametrize("with_move", [True, False])
def test_star_and_unstar(monkeypatch: pytest.MonkeyPatch, config: ImapConfig, with_move: bool) -> None:
    server = FakeMailServer(with_move=with_move)
    mail = _adapter(monkeypatch, config, server)

    starred = mail.apply_action("INBOX", [1, 2], "star")
    assert starred["ok"] is True
    assert "\\Flagged" in server.flags_in("INBOX", 1)
    assert "\\Flagged" in server.flags_in("INBOX", 2)

    unstarred = mail.apply_action("INBOX", [4], "unstar")
    assert unstarred["ok"] is True
    assert "Flagged" not in server.flags_in("INBOX", 4)


@pytest.mark.parametrize("with_move", [True, False])
def test_move_to_a_folder(monkeypatch: pytest.MonkeyPatch, config: ImapConfig, with_move: bool) -> None:
    server = FakeMailServer(with_move=with_move)
    server.folders["Work"] = {}
    mail = _adapter(monkeypatch, config, server)

    answer = mail.apply_action("INBOX", [2, 3], "move", "Work")
    assert answer["ok"] is True and answer["target"] == "Work"
    assert sorted(answer["results"][0]) == ["error", "new_uid", "ok", "uid"]
    assert [row["uid"] for row in answer["results"]] == [2, 3]
    assert 2 not in server.folders["INBOX"] and 3 not in server.folders["INBOX"]
    assert len(server.folders["Work"]) == 2
    if with_move:
        assert "MOVE" in server.verbs()
    else:
        assert "MOVE" not in server.verbs()
        assert "COPY" in server.verbs()
        # Exactly the chosen UIDs went: the rest of INBOX is untouched.
        assert sorted(server.folders["INBOX"]) == [1, 4]


@pytest.mark.parametrize("with_move", [True, False])
def test_move_can_fail_for_one_message_and_say_so(
    monkeypatch: pytest.MonkeyPatch, config: ImapConfig, with_move: bool
) -> None:
    server = FakeMailServer(with_move=with_move)
    server.folders["Work"] = {}
    mail = _adapter(monkeypatch, config, server)

    answer = mail.apply_action("INBOX", [1, 99], "move", "Work")
    rows = {row["uid"]: row for row in answer["results"]}
    assert rows[1]["ok"] is True
    assert rows[99]["ok"] is False and rows[99]["error"]
    assert answer["ok"] is False and answer["failed"] == 1


@pytest.mark.parametrize("with_move", [True, False])
def test_archive_uses_the_special_use_folder(
    monkeypatch: pytest.MonkeyPatch, config: ImapConfig, with_move: bool
) -> None:
    server = FakeMailServer(with_move=with_move, archive="Saved")
    mail = _adapter(monkeypatch, config, server)

    answer = mail.apply_action("INBOX", [1], "archive")
    assert answer["ok"] is True and answer["target"] == "Saved"
    assert 1 not in server.folders["INBOX"] and server.holds("Saved", "<inbox-1@mail.invalid>")


@pytest.mark.parametrize("with_move", [True, False])
def test_archive_falls_back_to_a_usual_name_and_makes_one_when_missing(
    monkeypatch: pytest.MonkeyPatch, config: ImapConfig, with_move: bool
) -> None:
    usual = FakeMailServer(with_move=with_move, archive=None)
    usual.folders["All Mail"] = {}
    usual.folders["Trash"] = {90: ""}
    answer = _adapter(monkeypatch, config, usual).apply_action("INBOX", [3], "archive")
    assert answer["target"] == "All Mail" and answer["ok"] is True
    assert usual.holds("All Mail", "<inbox-3@mail.invalid>")

    none = FakeMailServer(with_move=with_move, archive=None)
    made = _adapter(monkeypatch, config, none).apply_action("INBOX", [3], "archive")
    assert made["ok"] is True and made["target"] == "Archive"
    assert none.created == ["Archive"]
    assert none.holds("Archive", "<inbox-3@mail.invalid>")


@pytest.mark.parametrize("with_move", [True, False])
def test_delete_moves_to_the_trash(monkeypatch: pytest.MonkeyPatch, config: ImapConfig, with_move: bool) -> None:
    server = FakeMailServer(with_move=with_move)
    mail = _adapter(monkeypatch, config, server)

    answer = mail.apply_action("INBOX", [2], "delete")
    assert answer["ok"] is True and answer["target"] == "Trash"
    assert 2 not in server.folders["INBOX"] and server.holds("Trash", "<inbox-2@mail.invalid>")


@pytest.mark.parametrize("with_move", [True, False])
def test_delete_from_the_trash_is_permanent(monkeypatch: pytest.MonkeyPatch, config: ImapConfig, with_move: bool) -> None:
    server = FakeMailServer(with_move=with_move)
    mail = _adapter(monkeypatch, config, server)

    answer = mail.apply_action("Trash", [90], "delete")
    assert answer["ok"] is True and answer["target"] is None
    assert 90 not in server.folders["Trash"]


def test_delete_without_a_trash_folder_says_so(monkeypatch: pytest.MonkeyPatch, config: ImapConfig) -> None:
    server = FakeMailServer(trash=None)
    mail = _adapter(monkeypatch, config, server)
    with pytest.raises(MailError) as err:
        mail.apply_action("INBOX", [1], "delete")
    assert "trash" in str(err.value).lower()


def test_without_uidplus_other_deleted_messages_are_spared(
    monkeypatch: pytest.MonkeyPatch, config: ImapConfig
) -> None:
    """No UID EXPUNGE: a plain EXPUNGE must not take a stranger's message."""
    server = FakeMailServer(with_move=True)
    server.folders["INBOX"][7] = "\\Deleted"
    mail = _adapter(monkeypatch, config, server)
    # Pretend this server offers neither MOVE nor UIDPLUS.
    server.capabilities = ("IMAP4REV1",)
    server.with_move = False

    answer = mail.apply_action("INBOX", [1], "move", "Archive")
    assert answer["ok"] is True
    assert 1 not in server.folders["INBOX"]
    assert 7 in server.folders["INBOX"]
    assert "Deleted" not in server.flags_in("INBOX", 7) or 7 in server.folders["INBOX"]


def test_an_unknown_action_is_refused(monkeypatch: pytest.MonkeyPatch, config: ImapConfig) -> None:
    server = FakeMailServer()
    with pytest.raises(MailError):
        _adapter(monkeypatch, config, server).apply_action("INBOX", [1], "shred")


def test_no_message_chosen_is_refused(monkeypatch: pytest.MonkeyPatch, config: ImapConfig) -> None:
    server = FakeMailServer()
    with pytest.raises(MailError):
        _adapter(monkeypatch, config, server).apply_action("INBOX", [], "mark_read")


def test_move_without_a_target_is_refused(monkeypatch: pytest.MonkeyPatch, config: ImapConfig) -> None:
    server = FakeMailServer()
    with pytest.raises(MailError):
        _adapter(monkeypatch, config, server).apply_action("INBOX", [1], "move", "  ")


def test_acting_never_shows_the_password(monkeypatch: pytest.MonkeyPatch, config: ImapConfig) -> None:
    server = FakeMailServer()
    server.folders.pop("Trash")
    server.special.pop("Trash", None)
    with pytest.raises(MailError) as err:
        _adapter(monkeypatch, config, server).apply_action("INBOX", [1], "delete")
    assert "not-a-real-password" not in str(err.value)
    assert "imap.mail.invalid" not in str(err.value)


@pytest.mark.parametrize("with_move", [True, False])
@pytest.mark.parametrize("action,target", [("archive", None), ("delete", None), ("move", "Work")])
def test_what_went_away_comes_back_and_nothing_else(
    monkeypatch: pytest.MonkeyPatch, config: ImapConfig, with_move: bool, action: str, target: str | None
) -> None:
    server = FakeMailServer(with_move=with_move)
    server.folders["Work"] = {}
    # A different message already has the same number in every folder it could go to.
    for name in ("Trash", "Archive", "Work"):
        server.folders[name][1] = ""
        server.message_ids[(name, 1)] = f"<other-{name.lower()}@mail.invalid>"
    mail = _adapter(monkeypatch, config, server)

    answer = mail.apply_action("INBOX", [1, 2], action, target)
    went_to = answer["target"]
    new_uids = [row["new_uid"] for row in answer["results"]]
    assert answer["ok"] is True and None not in new_uids and 1 not in new_uids

    back = mail.apply_action(went_to, new_uids, "move", "INBOX")
    assert back["ok"] is True
    assert server.holds("INBOX", "<inbox-1@mail.invalid>") and server.holds("INBOX", "<inbox-2@mail.invalid>")
    assert server.holds(went_to, f"<other-{went_to.lower()}@mail.invalid>")
    assert not server.holds("INBOX", f"<other-{went_to.lower()}@mail.invalid>")


def test_a_new_number_is_only_given_when_it_is_certain(monkeypatch: pytest.MonkeyPatch, config: ImapConfig) -> None:
    server = FakeMailServer()
    server.message_ids[("INBOX", 1)] = ""
    server.message_ids[("INBOX", 2)] = "mail"  # part of every other one here
    server.message_ids[("INBOX", 3)] = 'x" DELETED "y\x07'
    answer = _adapter(monkeypatch, config, server).apply_action("INBOX", [1, 2, 3], "archive")
    rows = {row["uid"]: row for row in answer["results"]}
    assert answer["ok"] is True
    assert rows[1]["new_uid"] is None and rows[3]["new_uid"] is None
    assert server.message_ids[("Archive", rows[2]["new_uid"])] == "mail"


def test_messages_cannot_go_to_the_folder_they_are_in(monkeypatch: pytest.MonkeyPatch, config: ImapConfig) -> None:
    server = FakeMailServer()
    with pytest.raises(MailError, match="already in that folder"):
        _adapter(monkeypatch, config, server).apply_action("INBOX", [1], "move", "Inbox")
    assert sorted(server.folders["INBOX"]) == [1, 2, 3, 4]
