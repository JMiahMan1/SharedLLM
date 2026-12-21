"""Account resolution: every setting comes from Identity, or the request refuses."""

from __future__ import annotations

import pytest

from services.mail import mailbox


@pytest.fixture()
def identity(monkeypatch: pytest.MonkeyPatch):
    """Scripted answers for Identity's resolve and settings endpoints."""
    state: dict = {
        "resolve": (200, {}),
        "settings": (200, {}),
        "requests": [],
    }

    async def fake_request(method: str, path: str, body: dict | None) -> tuple[int, dict]:
        state["requests"].append((method, path, body))
        if path == "/api/resolve":
            return state["resolve"]
        return state["settings"]

    monkeypatch.setattr(mailbox, "_identity_request", fake_request)
    return state


async def test_linked_user_resolves_to_a_config(identity):
    identity["resolve"] = (200, {"mail_user": "casey@mail.invalid", "mail_pass": "pw", "mailcow_url": "https://mail.example.invalid/"})
    identity["settings"] = (200, {"mail_imap_port": "993", "mail_imap_tls": "true"})
    config = await mailbox.load_account("casey")
    assert config.imap.host == "mail.example.invalid"  # derived, never hardcoded
    assert config.imap.port == 993 and config.imap.tls is True
    assert config.address == "casey@mail.invalid"
    assert config.provider == "mailcow"
    assert config.smtp is None
    assert identity["requests"][0] == ("POST", "/api/resolve", {"rag_user": "casey"})


async def test_explicit_imap_host_setting_wins(identity):
    identity["resolve"] = (200, {"mail_user": "casey@mail.invalid", "mail_pass": "pw", "mailcow_url": "https://mail.example.invalid/"})
    identity["settings"] = (200, {"mail_imap_host": "imap.example.invalid", "mail_imap_port": "143", "mail_imap_tls": "false"})
    config = await mailbox.load_account("casey")
    assert config.imap.host == "imap.example.invalid"
    assert config.imap.port == 143 and config.imap.tls is False


async def test_household_mail_url_is_the_last_host_fallback(identity):
    identity["resolve"] = (200, {"mail_user": "casey@mail.invalid", "mail_pass": "pw"})
    identity["settings"] = (200, {"mail_url": "https://webmail.example.invalid/ui", "mail_imap_port": "993", "mail_imap_tls": "true"})
    config = await mailbox.load_account("casey")
    assert config.imap.host == "webmail.example.invalid"


async def test_unlinked_user_refuses(identity):
    identity["resolve"] = (200, {"mail_user": "", "mail_pass": ""})
    with pytest.raises(mailbox.MailboxNotLinked):
        await mailbox.load_account("casey")


async def test_unknown_user_refuses(identity):
    identity["resolve"] = (401, {})
    with pytest.raises(mailbox.MailboxNotLinked):
        await mailbox.load_account("ghost")


async def test_missing_port_names_the_setting(identity):
    identity["resolve"] = (200, {"mail_user": "casey@mail.invalid", "mail_pass": "pw", "mailcow_url": "https://mail.example.invalid/"})
    identity["settings"] = (200, {"mail_imap_tls": "true"})
    with pytest.raises(mailbox.SettingsIncomplete) as raised:
        await mailbox.load_account("casey")
    assert raised.value.setting == "mail_imap_port"
    assert "mail_imap_port" in str(raised.value)


async def test_missing_tls_names_the_setting(identity):
    identity["resolve"] = (200, {"mail_user": "casey@mail.invalid", "mail_pass": "pw", "mailcow_url": "https://mail.example.invalid/"})
    identity["settings"] = (200, {"mail_imap_port": "993"})
    with pytest.raises(mailbox.SettingsIncomplete) as raised:
        await mailbox.load_account("casey")
    assert raised.value.setting == "mail_imap_tls"


async def test_unresolvable_host_names_the_setting(identity):
    identity["resolve"] = (200, {"mail_user": "casey@mail.invalid", "mail_pass": "pw"})
    identity["settings"] = (200, {"mail_imap_port": "993", "mail_imap_tls": "true"})
    with pytest.raises(mailbox.SettingsIncomplete) as raised:
        await mailbox.load_account("casey")
    assert raised.value.setting == "mail_imap_host"


async def test_non_numeric_port_names_the_setting(identity):
    identity["resolve"] = (200, {"mail_user": "casey@mail.invalid", "mail_pass": "pw", "mailcow_url": "https://mail.example.invalid/"})
    identity["settings"] = (200, {"mail_imap_port": "web", "mail_imap_tls": "true"})
    with pytest.raises(mailbox.SettingsIncomplete) as raised:
        await mailbox.load_account("casey")
    assert raised.value.setting == "mail_imap_port"


async def test_smtp_built_only_when_host_and_port_are_set(identity):
    identity["resolve"] = (200, {"mail_user": "casey@mail.invalid", "mail_pass": "pw", "mailcow_url": "https://mail.example.invalid/"})
    identity["settings"] = (
        200,
        {
            "mail_imap_port": "993",
            "mail_imap_tls": "true",
            "mail_smtp_host": "smtp.example.invalid",
            "mail_smtp_port": "587",
            "mail_smtp_tls": "true",
        },
    )
    config = await mailbox.load_account("casey")
    assert config.smtp is not None
    assert config.smtp.host == "smtp.example.invalid"
    assert config.smtp.tls is True


async def test_missing_smtp_tls_names_the_setting(identity):
    """Host and port set but no TLS mode: refuse rather than guess "plain"."""
    identity["resolve"] = (200, {"mail_user": "casey@mail.invalid", "mail_pass": "pw", "mailcow_url": "https://mail.example.invalid/"})
    identity["settings"] = (
        200,
        {
            "mail_imap_port": "993",
            "mail_imap_tls": "true",
            "mail_smtp_host": "smtp.example.invalid",
            "mail_smtp_port": "465",
        },
    )
    with pytest.raises(mailbox.SettingsIncomplete) as raised:
        await mailbox.load_account("casey")
    assert raised.value.setting == "mail_smtp_tls"
    assert "mail_smtp_tls" in str(raised.value)


async def test_smtp_tls_false_is_honoured(identity):
    identity["resolve"] = (200, {"mail_user": "casey@mail.invalid", "mail_pass": "pw", "mailcow_url": "https://mail.example.invalid/"})
    identity["settings"] = (
        200,
        {
            "mail_imap_port": "993",
            "mail_imap_tls": "true",
            "mail_smtp_host": "smtp.example.invalid",
            "mail_smtp_port": "587",
            "mail_smtp_tls": "false",
        },
    )
    config = await mailbox.load_account("casey")
    assert config.smtp is not None
    assert config.smtp.port == 587 and config.smtp.tls is False


async def test_invalid_smtp_tls_names_the_setting(identity):
    identity["resolve"] = (200, {"mail_user": "casey@mail.invalid", "mail_pass": "pw", "mailcow_url": "https://mail.example.invalid/"})
    identity["settings"] = (
        200,
        {
            "mail_imap_port": "993",
            "mail_imap_tls": "true",
            "mail_smtp_host": "smtp.example.invalid",
            "mail_smtp_port": "465",
            "mail_smtp_tls": "maybe",
        },
    )
    with pytest.raises(mailbox.SettingsIncomplete) as raised:
        await mailbox.load_account("casey")
    assert raised.value.setting == "mail_smtp_tls"


async def test_settings_arrive_as_rows(identity):
    identity["resolve"] = (200, {"mail_user": "casey@mail.invalid", "mail_pass": "pw", "mailcow_url": "https://mail.example.invalid/"})
    identity["settings"] = (200, [{"key": "mail_imap_port", "value": "993"}, {"key": "mail_imap_tls", "value": "false"}])
    config = await mailbox.load_account("casey")
    assert config.imap.port == 993 and config.imap.tls is False


async def test_identity_outage_is_a_distinct_error(identity):
    identity["resolve"] = (500, {})
    with pytest.raises(mailbox.IdentityUnavailable):
        await mailbox.load_account("casey")
