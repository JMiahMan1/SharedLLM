"""The Audiobookshelf admin view: accounts beside the people of the household.

Covers the four states the admin answer names - linked, not linked, linked but
access refused, and an account without a person - plus the two-step set-up
(plan changes nothing; confirm says per person what worked), the member
refusal, and a half-failed set-up. Test data is made up; nothing here knows a
real household.
"""
import json

import pytest

from services.gateway import main as gateway_main


class _Resp:
    def __init__(self, status=200, payload=None):
        self.status = status
        self._payload = payload if payload is not None else {}

    async def json(self, content_type=None):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def __await__(self):
        async def _():
            return self
        return _().__await__()


class _Answer:
    def __init__(self, payload, status=200):
        self.status = status
        self.body = json.dumps(payload).encode()


class _Client:
    """Identity plus the logging transport, both faked."""

    def __init__(self, people):
        self.people = people
        self.posts = []
        self.connected = True

    def get(self, url, **kwargs):
        if "/api/auth/audiobookshelf/connection/credentials" in url:
            if not self.connected:
                return _Resp(payload={"configured": False})
            return _Resp(payload={"configured": True, "audiobookshelf_url": "https://abs.example.com", "audiobookshelf_user": "", "audiobookshelf_pass": "", "audiobookshelf_api_key": "admin-key"})
        return _Resp(payload=self.people)

    async def post(self, url, **kwargs):
        self.posts.append({"url": url, "json": kwargs.get("json")})
        return _Resp(status=200, payload={"stored": True})


class _Ctx:
    def __init__(self, client):
        self._client = client

    async def __aenter__(self):
        return self._client

    async def __aexit__(self, *exc):
        return False


def _identity_posts(fake):
    """Identity writes only: the same client is also the logging transport."""
    return [post for post in fake.posts if "/api/users/" in post["url"]]


def _people(*entries):
    return list(entries)


def _accounts(*entries):
    return {"users": list(entries)}


def _wire(mp, people, accounts, *, hub=None, post_as=None):
    fake = _Client(people)

    async def exec_abs(creds, params, *, timeout=10.0):
        fake.creds = creds
        assert params["action"] == "users"
        return _accounts(*accounts)

    async def _hub(method, path, payload=None):
        # Real signature: (method, path, payload=None) -> (status, body).
        # Accepting only this shape means a wrong-kwarg call fails the test.
        if hub is not None:
            return await hub(method, path, payload)
        return 200, {"created": [], "updated": [], "skipped": []}

    mp.setattr(gateway_main, "_media_exec_audiobookshelf", exec_abs)
    mp.setattr(gateway_main, "shared_http_client", lambda: _Ctx(fake))
    mp.setattr(gateway_main, "_ma_via_homehub", _hub)
    if post_as is not None:
        mp.setattr(gateway_main, "_execution_post_as", post_as)
    return fake


def test_admin_answer_names_all_four_states_and_never_returns_a_token(client):
    people = _people(
        {"username": "robin", "audiobookshelf_user": "robin"},          # linked
        {"username": "sky", "audiobookshelf_user": None},               # not linked
        {"username": "wren", "audiobookshelf_user": "wren-gone"},       # refused: account gone
        {"username": "default", "is_system_default": True, "audiobookshelf_user": "household"},
    )
    accounts = [
        {"id": "u1", "username": "robin", "type": "user", "is_active": True, "has_token": True, "token": "robin-secret"},
        {"id": "u2", "username": "household", "type": "admin", "is_active": True, "has_token": True, "token": "admin-secret"},
        {"id": "u3", "username": "old-account", "type": "user", "is_active": True, "has_token": False, "token": ""},
    ]
    with pytest.MonkeyPatch.context() as mp:
        _wire(mp, people, accounts)
        resp = client.get("/api/media/audiobookshelf/admin/accounts")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    by_person = {row["username"]: row for row in body["people"]}
    assert by_person["robin"]["state"] == "linked"
    assert by_person["sky"]["state"] == "not_linked"
    assert by_person["wren"]["state"] == "refused"
    assert "no longer on the server" in by_person["wren"]["reason"]
    # The system default account is never offered as a person to set up.
    assert "default" not in by_person

    by_account = {row["username"]: row for row in body["accounts"]}
    assert by_account["robin"]["state"] == "linked"
    assert by_account["robin"]["person"] == "robin"
    assert by_account["household"]["state"] == "linked"  # the household admin credential
    assert by_account["old-account"]["state"] == "unowned"
    assert by_account["old-account"]["person"] is None
    # Neither token may ever leave the server, in any field.
    assert "robin-secret" not in resp.text
    assert "admin-secret" not in resp.text
    assert "token" not in resp.text.replace("has_token", "")


def test_a_switched_off_linked_account_is_refused(client):
    people = _people({"username": "robin", "audiobookshelf_user": "robin"})
    accounts = [{"id": "u1", "username": "robin", "type": "user", "is_active": False, "has_token": True, "token": "t"}]
    with pytest.MonkeyPatch.context() as mp:
        _wire(mp, people, accounts)
        body = client.get("/api/media/audiobookshelf/admin/accounts").json()

    assert body["people"][0]["state"] == "refused"
    assert "switched off" in body["people"][0]["reason"]


def test_a_member_is_refused_by_the_admin_routes(client):
    async def _not_admin(api_key):
        return {"user": "kid", "is_admin": False}

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(gateway_main, "_resolve_strict_identity", _not_admin)
        assert client.get("/api/media/audiobookshelf/admin/accounts").status_code == 403
        assert client.post("/api/media/audiobookshelf/admin/setup/plan", json={}).status_code == 403
        assert client.post("/api/media/audiobookshelf/admin/setup/confirm", json={}).status_code == 403


def test_the_plan_changes_nothing_and_says_what_would_happen(client):
    people = _people(
        {"username": "robin", "audiobookshelf_user": "robin"},   # already linked: nothing
        {"username": "sky", "audiobookshelf_user": None},         # no account: create
        {"username": "wren", "audiobookshelf_user": None},        # same-name account: link
        {"username": "ash", "audiobookshelf_user": "ash"},        # disabled: blocked
    )
    accounts = [
        {"id": "u1", "username": "robin", "type": "user", "is_active": True, "has_token": True, "token": "t1"},
        {"id": "u2", "username": "wren", "type": "user", "is_active": True, "has_token": True, "token": "t2"},
        {"id": "u3", "username": "ash", "type": "user", "is_active": False, "has_token": True, "token": "t3"},
    ]
    made = []

    async def post_as(creds, endpoint, payload):  # pragma: no cover - must not run
        made.append(payload)
        raise AssertionError("the plan must not change anything")

    with pytest.MonkeyPatch.context() as mp:
        fake = _wire(mp, people, accounts, post_as=post_as)
        resp = client.post("/api/media/audiobookshelf/admin/setup/plan", json={})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["changes_nothing"] is True
    assert body["confirmed"] is False
    actions = {row["username"]: row["action"] for row in body["plan"]}
    assert actions == {"robin": "none", "sky": "create", "wren": "link", "ash": "blocked"}
    assert made == []
    # Nothing was written to Identity either.
    assert _identity_posts(fake) == []
    assert "t1" not in resp.text and "t2" not in resp.text


def test_confirmation_gives_each_new_account_its_own_password(client):
    people = _people(
        {"username": "sky", "audiobookshelf_user": None},
        {"username": "river", "audiobookshelf_user": None},
    )
    passwords = []
    hub_calls = []

    async def post_as(creds, endpoint, payload):
        passwords.append(payload["password"])
        return _Answer({"status": "SUCCESS", "detail": {"user": {
            "id": f"id-{payload['username']}", "username": payload["username"],
            "type": "user", "has_token": True, "token": f"{payload['username']}-token",
        }}})

    async def hub(method, path, payload=None):
        hub_calls.append(payload)
        return 200, {"created": [payload["members"][0]], "updated": [], "skipped": []}

    with pytest.MonkeyPatch.context() as mp:
        fake = _wire(mp, people, [], hub=hub, post_as=post_as)
        resp = client.post("/api/media/audiobookshelf/admin/setup/confirm", json={})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["confirmed"] is True
    assert body["worked"] == ["sky", "river"]
    assert body["failed"] == []
    assert len(passwords) == 2
    assert passwords[0] != passwords[1]  # one random password per account
    assert all(len(password) >= 16 for password in passwords)
    # Each Music Assistant account got that person's own password, never a shared one.
    assert [call["members"] for call in hub_calls] == [["sky"], ["river"]]
    assert [call["password"] for call in hub_calls] == passwords
    # Tokens were filed but never shown.
    filed = {post["url"].rsplit("/", 2)[-2]: post["json"]["token"] for post in _identity_posts(fake)}
    assert filed == {"sky": "sky-token", "river": "river-token"}
    assert "sky-token" not in resp.text and "river-token" not in resp.text
    assert not any(password in resp.text for password in passwords)


def test_a_half_failed_set_up_says_which_person_failed_and_which_worked(client):
    people = _people(
        {"username": "sky", "audiobookshelf_user": None},
        {"username": "river", "audiobookshelf_user": None},
    )

    async def post_as(creds, endpoint, payload):
        if payload["username"] == "river":
            raise gateway_main._MediaUpstreamError("the server refused the account")
        return _Answer({"status": "SUCCESS", "detail": {"user": {
            "id": "id-sky", "username": "sky", "type": "user", "has_token": True, "token": "sky-token",
        }}})

    async def hub(method, path, payload=None):
        return 200, {"created": ["sky"], "updated": [], "skipped": []}

    with pytest.MonkeyPatch.context() as mp:
        _wire(mp, people, [], hub=hub, post_as=post_as)
        resp = client.post("/api/media/audiobookshelf/admin/setup/confirm", json={})

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["worked"] == ["sky"]
    assert [entry["username"] for entry in body["failed"]] == ["river"]
    assert "refused the account" in body["failed"][0]["reason"]
    results = {row["username"]: row for row in body["results"]}
    assert results["sky"]["ok"] is True
    assert results["river"]["ok"] is False


def test_try_again_sets_up_only_the_failed_person(client):
    people = _people(
        {"username": "sky", "audiobookshelf_user": None},
        {"username": "river", "audiobookshelf_user": None},
    )

    async def post_as(creds, endpoint, payload):
        return _Answer({"status": "SUCCESS", "detail": {"user": {
            "id": f"id-{payload['username']}", "username": payload["username"],
            "type": "user", "has_token": True, "token": f"{payload['username']}-token",
        }}})

    async def hub(method, path, payload=None):
        return 200, {"created": payload["members"], "updated": [], "skipped": []}

    with pytest.MonkeyPatch.context() as mp:
        _wire(mp, people, [], hub=hub, post_as=post_as)
        resp = client.post("/api/media/audiobookshelf/admin/setup/confirm", json={"usernames": ["river"]})

    assert resp.status_code == 200, resp.text
    assert resp.json()["worked"] == ["river"]


def test_a_linked_person_can_be_linked_from_a_same_name_account(client):
    people = _people({"username": "wren", "audiobookshelf_user": None})
    accounts = [{"id": "u1", "username": "wren", "type": "user", "is_active": True, "has_token": True, "token": "wren-token"}]

    with pytest.MonkeyPatch.context() as mp:
        fake = _wire(mp, people, accounts)
        body = client.post("/api/media/audiobookshelf/admin/setup/confirm", json={}).json()

    assert body["worked"] == ["wren"]
    assert _identity_posts(fake)[0]["json"] == {"token": "wren-token", "audiobookshelf_user": "wren"}
    assert body["results"][0]["action"] == "link"


def test_an_account_without_a_token_is_reported_not_claimed(client):
    people = _people({"username": "wren", "audiobookshelf_user": None})
    accounts = [{"id": "u1", "username": "wren", "type": "user", "is_active": True, "has_token": False, "token": ""}]

    with pytest.MonkeyPatch.context() as mp:
        fake = _wire(mp, people, accounts)
        body = client.post("/api/media/audiobookshelf/admin/setup/confirm", json={}).json()

    assert body["worked"] == []
    assert "no token" in body["failed"][0]["reason"].lower()
    assert _identity_posts(fake) == []


def test_accounts_are_managed_with_the_saved_connection_else_the_own_login(client):
    """Without a saved connection the page works with the administrator's own login, as it did before."""
    with pytest.MonkeyPatch.context() as mp:
        fake = _wire(mp, _people({"username": "robin", "audiobookshelf_user": "robin"}), [])

        async def own(request, body=None):
            return {"audiobookshelf_api_key": "own-key"}

        mp.setattr(gateway_main, "_resolve_identity_from_request", own)
        for connected, key in ((True, "admin-key"), (False, "own-key")):
            fake.connected = connected
            assert client.get("/api/media/audiobookshelf/admin/accounts").status_code == 200
            assert fake.creds["audiobookshelf_api_key"] == key


def test_admin_can_turn_account_off_and_on_and_change_is_audited(client):
    people = _people({"username": "robin", "audiobookshelf_user": "robin"})
    accounts = [{"id": "u1", "username": "robin", "type": "user", "is_active": True, "has_token": True, "token": "robin-secret"}]
    updates = []

    async def post_as(creds, endpoint, payload):
        updates.append(payload)
        # Real Audiobookshelf PATCH /api/users/{id} answer shape (api.audiobookshelf.org):
        # {"success": true, "user": { ...user fields... , "isActive": ... }}
        is_active = payload["is_active"]
        accounts[0]["is_active"] = is_active
        return _Answer({"status": "SUCCESS", "detail": {"user": {
            "id": "u1", "username": "robin", "type": "user", "token": "tok",
            "isActive": is_active, "isLocked": False, "lastSeen": 0, "createdAt": 0,
            "permissions": {"download": True, "update": True, "delete": False, "upload": False,
                            "accessAllLibraries": True, "accessAllTags": True, "accessExplicitContent": False},
            "librariesAccessible": [], "itemTagsAccessible": []
        }}})

    with pytest.MonkeyPatch.context() as mp:
        fake = _wire(mp, people, accounts, post_as=post_as)

        off = client.post("/api/media/audiobookshelf/admin/accounts/u1/active", json={"is_active": False})
        assert off.status_code == 200, off.text
        body = off.json()
        assert body["account"]["is_active"] is False
        assert body["account"]["username"] == "robin"

        on = client.post("/api/media/audiobookshelf/admin/accounts/u1/active", json={"is_active": True})
        assert on.status_code == 200, on.text
        assert on.json()["account"]["is_active"] is True

    assert [u["action"] for u in updates] == ["user_update", "user_update"]
    assert updates[0]["user_id"] == "u1"
    assert updates[0]["is_active"] is False
    assert updates[1]["is_active"] is True
    # No password in these calls.
    assert "password" not in updates[0] and "password" not in updates[1]

    audit_posts = [p for p in fake.posts if p["url"].endswith("/api/internal/audit")]
    assert len(audit_posts) == 2
    assert audit_posts[0]["json"]["action"] == "audiobookshelf.account.active"
    assert audit_posts[0]["json"]["target"] == "robin"
    assert audit_posts[0]["json"]["changes"] == [{"field": "is_active", "change": "disabled", "from": True, "to": False}]
    assert "password" not in json.dumps(audit_posts[0]["json"]).lower()
    assert audit_posts[1]["json"]["changes"] == [{"field": "is_active", "change": "enabled", "from": False, "to": True}]


def test_root_account_cannot_be_turned_off_server_refuses(client):
    accounts = [{"id": "root-id", "username": "server-owner", "type": "root", "is_active": True, "has_token": True, "token": "t"}]
    updates = []

    async def post_as(creds, endpoint, payload):
        updates.append(payload)
        return _Answer({"status": "SUCCESS", "detail": {"user": {"id": "root-id", "username": "server-owner", "type": "root", "isActive": False}}})

    with pytest.MonkeyPatch.context() as mp:
        _wire(mp, _people(), accounts, post_as=post_as)
        resp = client.post("/api/media/audiobookshelf/admin/accounts/root-id/active", json={"is_active": False})

    assert resp.status_code == 409, resp.text
    assert "root account" in resp.json()["message"].lower()
    assert updates == []


def test_jarvis_management_account_cannot_be_turned_off_server_refuses(client):
    """Real shape: audiobookshelf_user is "" and the key belongs to account u-admin."""
    accounts = [{"id": "u-admin", "username": "household-admin", "type": "admin", "is_active": True, "has_token": True, "token": "t"}]
    updates = []

    async def post_as(creds, endpoint, payload):
        updates.append(payload)
        return _Answer({"status": "SUCCESS", "detail": {"user": {"id": "u-admin", "username": "household-admin", "type": "admin", "isActive": False}}})

    with pytest.MonkeyPatch.context() as mp:
        fake = _wire(mp, _people(), accounts, post_as=post_as)

        async def exec_abs(creds, params, *, timeout=10.0):
            fake.creds = creds
            assert params["action"] == "users"
            return {"users": list(accounts), "own_id": "u-admin"}

        mp.setattr(gateway_main, "_media_exec_audiobookshelf", exec_abs)
        resp = client.post("/api/media/audiobookshelf/admin/accounts/u-admin/active", json={"is_active": False})

    assert resp.status_code == 409, resp.text
    assert "jarvis" in resp.json()["message"].lower() or "manage" in resp.json()["message"].lower()
    assert updates == []


def test_own_account_cannot_be_password_reset_and_fail_closed_when_own_id_unknown(client):
    accounts = [
        {"id": "u-admin", "username": "household-admin", "type": "admin", "is_active": True, "has_token": True, "token": "t"},
        {"id": "u2", "username": "reader", "type": "user", "is_active": True, "has_token": True, "token": "t2"},
    ]
    updates = []

    async def post_as(creds, endpoint, payload):
        updates.append(payload)
        return _Answer({"status": "SUCCESS", "detail": {"user": {"id": payload.get("user_id"), "username": "x", "type": "admin", "isActive": True}}})

    with pytest.MonkeyPatch.context() as mp:
        fake = _wire(mp, _people(), accounts, post_as=post_as)

        async def exec_abs(creds, params, *, timeout=10.0):
            fake.creds = creds
            return {"users": list(accounts), "own_id": "u-admin"}

        mp.setattr(gateway_main, "_media_exec_audiobookshelf", exec_abs)
        # own account refused for password reset
        resp = client.post("/api/media/audiobookshelf/admin/accounts/u-admin/password")
        assert resp.status_code == 409, resp.text
        assert updates == []

        # unknown own_id => fail closed for admin/root
        async def exec_abs_unknown(creds, params, *, timeout=10.0):
            fake.creds = creds
            return {"users": list(accounts), "own_id": ""}

        mp.setattr(gateway_main, "_media_exec_audiobookshelf", exec_abs_unknown)
        resp2 = client.post("/api/media/audiobookshelf/admin/accounts/u-admin/active", json={"is_active": False})
        assert resp2.status_code == 409, resp2.text
        # non-admin user is not blocked by fail-closed rule when own_id unknown
        # (but still can be toggled) - ensure normal path not blocked for plain user
        # turn on is allowed regardless
        resp3 = client.post("/api/media/audiobookshelf/admin/accounts/u2/active", json={"is_active": True})
        assert resp3.status_code == 200, resp3.text


def test_active_rejects_non_boolean(client):
    accounts = [{"id": "u1", "username": "robin", "type": "user", "is_active": True, "has_token": True, "token": "t"}]
    updates = []

    async def post_as(creds, endpoint, payload):
        updates.append(payload)
        return _Answer({"status": "SUCCESS", "detail": {"user": {"id": "u1", "username": "robin", "type": "user", "isActive": True}}})

    with pytest.MonkeyPatch.context() as mp:
        _wire(mp, _people(), accounts, post_as=post_as)
        resp = client.post("/api/media/audiobookshelf/admin/accounts/u1/active", json={"is_active": "false"})
    assert resp.status_code == 400, resp.text
    assert updates == []


def test_admin_can_reset_password_once_and_audit_has_no_password(client):
    people = _people({"username": "robin", "audiobookshelf_user": "robin"})
    accounts = [{"id": "u1", "username": "robin", "type": "user", "is_active": True, "has_token": True, "token": "robin-secret"}]
    updates = []

    async def post_as(creds, endpoint, payload):
        updates.append(payload)
        # Real Audiobookshelf PATCH /api/users/{id} answer shape.
        return _Answer({"status": "SUCCESS", "detail": {"user": {
            "id": "u1", "username": "robin", "type": "user", "token": "same-token",
            "isActive": True, "isLocked": False, "lastSeen": 0, "createdAt": 0,
            "permissions": {"download": True, "update": True, "delete": False, "upload": False,
                            "accessAllLibraries": True, "accessAllTags": True, "accessExplicitContent": False},
            "librariesAccessible": [], "itemTagsAccessible": []
        }}})

    with pytest.MonkeyPatch.context() as mp:
        fake = _wire(mp, people, accounts, post_as=post_as)
        resp = client.post("/api/media/audiobookshelf/admin/accounts/u1/password")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "SUCCESS"
    assert body["account"]["username"] == "robin"
    password = body["password"]
    assert isinstance(password, str) and len(password) >= 16

    # The password was sent to ABS (PATCH password only) and never logged/stored.
    assert len(updates) == 1
    assert updates[0] == {"action": "user_update", "user_id": "u1", "password": password}
    # No username change (username change would regenerate token) and no token write.
    assert "username" not in updates[0]
    identity_posts = _identity_posts(fake)
    assert identity_posts == []

    # Audit recorded the reset but never the password.
    audit_posts = [p for p in fake.posts if p["url"].endswith("/api/internal/audit")]
    assert len(audit_posts) == 1
    audit = audit_posts[0]["json"]
    assert audit["action"] == "audiobookshelf.account.password_reset"
    assert audit["target"] == "robin"
    assert "password" not in json.dumps(audit).lower() or '"field": "password"' in json.dumps(audit).lower()
    # The actual password value must never appear in audit.
    assert password not in json.dumps(audit)


def test_password_reset_for_linked_person_keeps_saved_login_working(client):
    """Password reset changes only the ABS password; the filed token stays the same."""
    people = _people({"username": "sky", "audiobookshelf_user": "sky"})
    accounts = [{"id": "u2", "username": "sky", "type": "user", "is_active": True, "has_token": True, "token": "sky-token"}]

    async def post_as(creds, endpoint, payload):
        return _Answer({"status": "SUCCESS", "detail": {"user": {
            "id": "u2", "username": "sky", "type": "user", "isActive": True, "token": "sky-token",
            "permissions": {"download": True, "update": False, "delete": False, "upload": False,
                            "accessAllLibraries": True, "accessAllTags": True, "accessExplicitContent": False},
            "librariesAccessible": [], "itemTagsAccessible": []
        }}})

    with pytest.MonkeyPatch.context() as mp:
        fake = _wire(mp, people, accounts, post_as=post_as)
        resp = client.post("/api/media/audiobookshelf/admin/accounts/u2/password")

    assert resp.status_code == 200
    # No token was re-filed and no token field was sent to ABS.
    assert _identity_posts(fake) == []


def test_a_member_cannot_change_account_active_or_password(client):
    async def _not_admin(api_key):
        return {"user": "kid", "is_admin": False}

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(gateway_main, "_resolve_strict_identity", _not_admin)
        assert client.post("/api/media/audiobookshelf/admin/accounts/u1/active", json={"is_active": False}).status_code == 403
        assert client.post("/api/media/audiobookshelf/admin/accounts/u1/password").status_code == 403
