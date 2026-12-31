"""Setting up a mailbox: connection checks, settings finder and MailCow, against real small servers."""

from __future__ import annotations

import json
import socket

import pytest

from services.mail import checks, discover, mailbox, mailcow, netguard, setup_routes
from services.mail.netguard import CheckFailed
from services.mail.tests import servers
from services.mail.tests.servers import HOST, PASSWORD, USER, FakeMailcow, Server


@pytest.fixture(scope="module")
def authority(tmp_path_factory):
    return servers.Authority(tmp_path_factory.mktemp("ca"))


@pytest.fixture()
def net(monkeypatch, authority):
    """mail.invalid is this machine, random ports are fine, and our authority is trusted."""
    real = socket.getaddrinfo

    def lookup(host, port, *args, **kwargs):
        if host == HOST:
            return real("127.0.0.1", port, *args, **kwargs)
        if str(host).endswith(".invalid"):
            raise socket.gaierror("not found")
        return real(host, port, *args, **kwargs)

    class AnyPort(frozenset):
        def __contains__(self, port):
            return True

    monkeypatch.setattr(netguard.socket, "getaddrinfo", lookup)
    monkeypatch.setattr(netguard, "address_blocked", lambda address: False)
    monkeypatch.setattr(netguard, "MAIL_PORTS", AnyPort())
    monkeypatch.setattr(netguard, "verifying_context", authority.client_context)
    setup_routes.tests.clear()
    setup_routes.wrong_passwords.clear()


@pytest.fixture()
def serve(net, authority):
    running = []

    def start(talk, *, direct=True, context=None):
        server = Server(talk, context or authority.server_context(), direct)
        running.append(server)
        return server.port

    yield start
    for server in running:
        server.close()


@pytest.fixture()
def cow(net, authority):
    server = FakeMailcow(authority.server_context())
    yield server
    server.close()


def _try(protocol, port, *, direct=True, password=PASSWORD, host=HOST):
    """Run one check; returns (ok, steps)."""
    login = checks.Login(host, port, direct, USER, password)
    work = {
        "imap": lambda steps: checks.check_imap(login, steps),
        "smtp": lambda steps: checks.check_smtp(login, USER, steps),
        "pop3": lambda steps: checks.check_pop3(login, steps),
        "sieve": lambda steps: checks.check_sieve(login, steps),
    }[protocol]
    import asyncio

    answer = asyncio.run(checks.run(protocol, work))
    assert password not in json.dumps(answer)
    return answer["ok"], answer["steps"]


# --- each protocol, both kinds of encryption ----------------------------------


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("protocol", ["imap", "smtp", "pop3"])
def test_a_good_account_passes_every_step(serve, protocol, direct):
    talk = {"imap": servers.imap(), "smtp": servers.smtp(), "pop3": servers.pop3()}[protocol]
    ok, steps = _try(protocol, serve(talk, direct=direct), direct=direct)
    assert ok, steps
    last = "sender" if protocol == "smtp" else "read"
    assert [step["step"] for step in steps] == ["name", "reach", "encryption", "sign_in", last]
    assert "certificate for mail.invalid, valid until 20" in steps[2]["message"]


def test_imap_reports_folders_and_unread(serve):
    _ok, steps = _try("imap", serve(servers.imap()))
    assert steps[-1]["message"] == "2 folders, 3 unread in the inbox"


def test_sieve_signs_in_after_upgrading(serve):
    ok, steps = _try("sieve", serve(servers.sieve, direct=False), direct=False)
    assert ok, steps
    assert steps[-1]["message"] == "1 filter"


@pytest.mark.parametrize("protocol", ["imap", "smtp", "pop3", "sieve"])
def test_a_wrong_password_is_named(serve, protocol):
    talk = {"imap": servers.imap(), "smtp": servers.smtp(), "pop3": servers.pop3(), "sieve": servers.sieve}[protocol]
    direct = protocol != "sieve"
    ok, steps = _try(protocol, serve(talk, direct=direct), direct=direct, password="wrong-One-1")
    assert not ok
    assert (steps[-1]["step"], steps[-1]["code"]) == ("sign_in", "password")


@pytest.mark.parametrize(
    ("protocol", "talk", "code"),
    [
        ("imap", servers.imap("[ALERT] Application-specific password required"), "app_password"),
        ("smtp", servers.smtp("534 5.7.9 Application-specific password required"), "app_password"),
        ("imap", servers.imap("Your account is not enabled for IMAP use"), "switched_off"),
        ("smtp", servers.smtp("535 5.7.139 Authentication unsuccessful, SmtpClientAuthentication is disabled"), "switched_off"),
        ("pop3", servers.pop3("-ERR POP3 access disabled"), "switched_off"),
    ],
)
def test_other_reasons_for_a_refusal_are_told_apart(serve, protocol, talk, code):
    ok, steps = _try(protocol, serve(talk), password="wrong-One-1")
    assert not ok
    assert steps[-1]["code"] == code


@pytest.mark.parametrize("protocol", ["imap", "smtp", "pop3"])
def test_the_wrong_kind_of_encryption_is_explained_both_ways(serve, protocol):
    talk = {"imap": servers.imap(), "smtp": servers.smtp(), "pop3": servers.pop3()}[protocol]
    ok, steps = _try(protocol, serve(talk, direct=False), direct=True)
    assert not ok and steps[-1]["code"] == "encryption_kind" and "STARTTLS" in steps[-1]["hint"]
    ok, steps = _try(protocol, serve(talk, direct=True), direct=False)
    assert not ok and steps[-1]["code"] == "encryption_kind" and "SSL/TLS" in steps[-1]["hint"]


@pytest.mark.parametrize("protocol", ["imap", "smtp"])
def test_without_encryption_the_password_is_never_sent(serve, protocol):
    seen: list = []
    talk = servers.imap(starttls=False, seen=seen) if protocol == "imap" else servers.smtp(starttls=False)
    ok, steps = _try(protocol, serve(talk, direct=False), direct=False)
    assert not ok and steps[-1]["code"] == "no_encryption"
    assert seen == []


@pytest.mark.parametrize(
    ("name", "days", "words"),
    [("other.invalid", 30, "another name"), (HOST, -5, "expired")],
)
def test_a_bad_certificate_is_explained(serve, authority, name, days, words):
    ok, steps = _try("imap", serve(servers.imap(), context=authority.server_context(name, days)))
    assert not ok
    assert (steps[-1]["step"], steps[-1]["code"]) == ("encryption", "certificate")
    assert words in steps[-1]["message"]


def test_an_unknown_issuer_is_explained(serve, tmp_path):
    ok, steps = _try("imap", serve(servers.imap(), context=servers.Authority(tmp_path).server_context()))
    assert not ok and "known issuer" in steps[-1]["message"]


def test_name_not_found_and_closed_port(net):
    ok, steps = _try("imap", 993, host="nowhere.invalid")
    assert not ok and steps[-1]["step"] == "name" and "not found" in steps[-1]["message"]
    with socket.create_server(("127.0.0.1", 0)) as gone:
        port = gone.getsockname()[1]
    ok, steps = _try("imap", port)
    assert not ok and steps[-1]["step"] == "reach" and "closed" in steps[-1]["message"]


def test_a_silent_server_runs_into_the_limit_and_keeps_its_steps(serve, monkeypatch):
    monkeypatch.setattr(checks, "PROTOCOL_LIMIT_S", 0.4)
    ok, steps = _try("imap", serve(servers.silent, direct=False), direct=False)
    assert not ok
    assert [step["step"] for step in steps] == ["name", "reach", "reach"]
    assert steps[-1]["code"] == "timeout"


def test_a_refused_sender_is_reported_and_nothing_is_sent(serve):
    mails: list = []
    ok, steps = _try("smtp", serve(servers.smtp(sender_ok=False, mails=mails)))
    assert not ok and steps[-1]["step"] == "sender"
    ok, _steps = _try("smtp", serve(servers.smtp(mails=mails)))
    assert ok and mails == []


# --- where a check may connect ------------------------------------------------


@pytest.mark.parametrize("address", ["127.0.0.1", "::1", "169.254.169.254", "fe80::1", "0.0.0.0", "::ffff:127.0.0.1", "224.0.0.1"])
def test_this_machine_and_special_addresses_are_refused(address):
    assert netguard.address_blocked(address)


def test_own_containers_are_refused_and_the_home_network_is_not(monkeypatch):
    import ipaddress

    monkeypatch.setattr(netguard, "own_networks", lambda: [ipaddress.ip_network("172.30.0.0/16")])
    assert netguard.address_blocked("172.30.0.9")
    assert not netguard.address_blocked("192.168.50.7")
    assert not netguard.address_blocked("8.8.8.8")


def test_only_mail_ports_and_plain_names_are_accepted():
    with pytest.raises(CheckFailed, match="not a mail port"):
        netguard.resolve("8.8.8.8", 22)
    for bad in ("", "https://mail.example.com", "mail.example.com:993", "a b", "-x.example.com"):
        with pytest.raises(CheckFailed):
            netguard.clean_host(bad)


def test_a_name_that_points_inside_is_refused(monkeypatch):
    monkeypatch.setattr(netguard.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 993))])
    with pytest.raises(CheckFailed, match="cannot be used"):
        netguard.resolve("sneaky.example.com", 993)


# --- the routes ---------------------------------------------------------------


@pytest.fixture()
def identity(monkeypatch):
    """Identity's internal answers; ``calls`` records what was asked."""
    state = {"stored": {}, "household": {"may_link": True, "may_manage": True, "connection": None}, "calls": []}

    async def answer(method, path, body):
        state["calls"].append((method, path, body))
        if path.startswith("/internal/mail/accounts/"):
            return (200, state["stored"]) if state["stored"] else (404, {})
        if path.endswith("/link"):
            return 200, {"id": "7", "label": body["label"] or "MailCow", "provider": "mailcow", "from_address": body["from_address"]}
        return 200, state["household"]

    monkeypatch.setattr(mailbox, "_identity_request", answer)
    return state


def _form(imap_port, smtp_port, **more):
    return {
        "imap_host": HOST, "imap_port": imap_port, "imap_tls": True, "imap_user": USER, "imap_pass": PASSWORD,
        "smtp_host": HOST, "smtp_port": smtp_port, "smtp_tls": True, **more,
    }


def test_the_form_is_tested_per_protocol(owner_client, identity, serve):
    answer = owner_client.post("/accounts/test", json=_form(serve(servers.imap()), serve(servers.smtp("535 no")), smtp_pass="wrong-One-1"))
    assert answer.status_code == 200
    body = answer.json()
    assert body["ok"] is False
    assert [(row["protocol"], row["ok"]) for row in body["results"]] == [("imap", True), ("smtp", False)]
    assert PASSWORD not in answer.text and "wrong-One-1" not in answer.text


def test_blank_passwords_use_the_stored_account(owner_client, identity, serve):
    form = _form(serve(servers.imap()), serve(servers.smtp()))
    identity["stored"] = {**form, "smtp_pass": ""}
    answer = owner_client.post("/accounts/test", json={"account_id": "3", "imap_pass": ""})
    assert answer.json()["ok"] is True, answer.text
    assert identity["calls"][0][1] == "/internal/mail/accounts/casey/3"


def test_changed_values_win_over_the_stored_ones(owner_client, identity, serve):
    good = _form(serve(servers.imap()), serve(servers.smtp()))
    identity["stored"] = {**good, "imap_port": 1}
    answer = owner_client.post("/accounts/test", json={"account_id": "3", "imap_port": good["imap_port"], "imap_pass": ""})
    assert answer.json()["ok"] is True, answer.text


def test_somebody_elses_account_is_not_found(owner_client, identity):
    assert owner_client.post("/accounts/test", json={"account_id": "9"}).status_code == 404


def test_ten_tests_a_minute(owner_client, identity, net):
    codes = [owner_client.post("/accounts/discover", json={"address": "nonsense"}).status_code for _ in range(11)]
    assert codes == [422] * 10 + [429]


def test_the_test_mail_goes_to_the_accounts_own_address(owner_client, identity, serve):
    mails: list = []
    answer = owner_client.post("/accounts/test-mail", json=_form(993, serve(servers.smtp(mails=mails)), from_address=USER))
    assert answer.json()["ok"] is True, answer.text
    assert len(mails) == 1
    assert f"To: {USER}" in mails[0] and f"From: {USER}" in mails[0]


# --- finding settings ---------------------------------------------------------

AUTOCONFIG = b"""<clientConfig version="1.1"><emailProvider id="x">
<incomingServer type="pop3"><hostname>pop.example.com</hostname><port>995</port><socketType>SSL</socketType></incomingServer>
<incomingServer type="imap"><hostname>imap.%EMAILDOMAIN%</hostname><port>993</port><socketType>SSL</socketType><username>%EMAILADDRESS%</username></incomingServer>
<outgoingServer type="smtp"><hostname>smtp.example.com</hostname><port>587</port><socketType>STARTTLS</socketType><username>%EMAILLOCALPART%</username></outgoingServer>
</emailProvider></clientConfig>"""


def test_autoconfig_is_read():
    found = discover.parse_autoconfig(AUTOCONFIG, "casey@example.com")
    assert found == {
        "imap_host": "imap.example.com", "imap_port": 993, "imap_tls": True, "imap_user": "casey@example.com",
        "smtp_host": "smtp.example.com", "smtp_port": 587, "smtp_tls": False, "smtp_user": "casey",
    }


def test_unsafe_or_broken_autoconfig_is_ignored():
    assert discover.parse_autoconfig(b"<!DOCTYPE x [<!ENTITY a 'b'>]>" + AUTOCONFIG, "a@example.com") is None
    assert discover.parse_autoconfig(b"<html>", "a@example.com") is None
    assert discover.parse_autoconfig(AUTOCONFIG.replace(b"SSL", b"plain"), "a@example.com") is None


def test_dns_records_come_first(monkeypatch):
    table = {"imaps": ("imap.example.com", 993), "submission": ("smtp.example.com", 587)}
    monkeypatch.setattr(discover, "_srv", lambda domain, service: table.get(service))
    found = discover.discover("casey@example.com")
    assert found["source"] == "dns"
    assert (found["settings"]["imap_tls"], found["settings"]["smtp_tls"]) == (True, False)


def test_nothing_found_is_a_normal_answer(monkeypatch):
    for name in ("from_dns", "from_autoconfig", "from_mail_host"):
        monkeypatch.setattr(discover, name, lambda address, domain: None)
    assert discover.discover("casey@example.com") == {
        "found": False, "source": None, "settings": {"imap_user": "casey@example.com", "smtp_user": "casey@example.com"},
    }


# --- MailCow ------------------------------------------------------------------


def _client(cow, auth="key", secret=None, **more):
    secret = secret or (cow.KEY if auth == "key" else cow.ADMIN[1])
    return mailcow.MailcowClient(mailcow.MailcowConnection(f"https://{HOST}:{cow.port}", auth, secret, cow.ADMIN[0], **more))


@pytest.mark.parametrize("auth", ["key", "password"])
def test_mailcow_answers_with_key_and_with_password(cow, auth):
    client = _client(cow, auth)
    assert client.version() == "2026-11"
    assert len(client.mailboxes()) == 3
    assert cow.logins == (0 if auth == "key" else 1)


def test_an_ended_session_is_renewed_once(cow):
    client = _client(cow, "password")
    client.version()
    cow.sessions.clear()
    assert client.version() == "2026-11"
    assert cow.logins == 2


@pytest.mark.parametrize(
    ("setup", "auth", "code"),
    [
        ({"login": "second_step"}, "password", "need_key"),
        ({"login": "new_password"}, "password", "need_key"),
        ({"key_refusal": "address"}, "key", "key_address"),
        ({"error_as_200": True}, "key", "answer"),
    ],
)
def test_mailcow_problems_say_what_to_do(cow, setup, auth, code):
    for name, value in setup.items():
        setattr(cow, name, value)
    with pytest.raises(CheckFailed) as caught:
        _client(cow, auth).version()
    assert caught.value.code == code and caught.value.hint


def test_a_wrong_secret_is_tried_only_once(cow):
    """MailCow blocks an address after a few refused sign-ins."""
    with pytest.raises(CheckFailed) as caught:
        _client(cow, "password", "wrong-One-1").version()
    assert caught.value.code == "password" and cow.logins == 1
    with pytest.raises(CheckFailed) as caught:
        _client(cow, "key", "WRONG-KEY").version()
    assert caught.value.code == "key"


def test_a_self_made_certificate_needs_the_switch(cow, monkeypatch):
    import ssl

    monkeypatch.setattr(netguard, "verifying_context", ssl.create_default_context)
    with pytest.raises(CheckFailed, match="known issuer"):
        _client(cow).version()
    assert _client(cow, own_certificate=True).version() == "2026-11"


def test_the_stored_admin_secret_is_not_sent_to_another_server(owner_client, identity, cow):
    identity["household"]["connection"] = {"url": "https://real.example.com", "auth": "key", "secret": cow.KEY}
    answer = owner_client.post("/mailcow/test", json={"url": f"https://{HOST}:{cow.port}", "auth": "key"})
    assert answer.json()["ok"] is False and "Enter the API key" in answer.json()["message"]
    identity["household"]["connection"]["url"] = f"https://{HOST}:{cow.port}"
    answer = owner_client.post("/mailcow/test", json={"url": f"{HOST}:{cow.port}", "auth": "key"})
    assert answer.json() == {"ok": True, "url": f"https://{HOST}:{cow.port}", "version": "2026-11", "mailboxes": 3}
    assert cow.KEY not in answer.text


def test_only_managers_test_and_only_family_links(owner_client, identity):
    identity["household"].update(may_manage=False, may_link=False)
    assert owner_client.post("/mailcow/test", json={"url": "https://x.example.com"}).status_code == 403
    assert owner_client.get("/mailcow/mailboxes").status_code == 403
    assert owner_client.post("/mailcow/link", json={"address": USER, "password": "x"}).status_code == 403
    assert owner_client.get("/mailcow/overview").status_code == 403


def test_only_managers_see_the_overview(owner_client, identity):
    identity["household"].update(may_manage=False, may_link=True, connection={"url": "https://x.example.com", "auth": "key", "secret": "k"})
    answer = owner_client.get("/mailcow/overview")
    assert answer.status_code == 403
    assert "Only an admin or a parent" in answer.json()["detail"]


@pytest.fixture()
def linked_cow(cow, identity, serve, monkeypatch):
    identity["household"]["connection"] = {"url": f"https://{HOST}:{cow.port}", "auth": "key", "secret": cow.KEY}
    ports = (serve(servers.imap(), direct=False), serve(servers.smtp(), direct=False))
    monkeypatch.setattr(setup_routes, "_server_ports", lambda host: ports)
    return cow


def test_the_list_shows_active_mailboxes_and_marks_mine(owner_client, identity, linked_cow):
    body = owner_client.get("/mailcow/mailboxes").json()
    assert body == {
        "configured": True,
        "mailboxes": [{"address": USER, "name": "Casey"}, {"address": "robin@mail.invalid", "name": "Robin"}],
        "suggested": USER,
    }
    identity["household"]["mailcow_address"] = "Robin@mail.invalid"
    assert owner_client.get("/mailcow/mailboxes").json()["suggested"] == "robin@mail.invalid"


def test_linking_needs_the_mailboxs_own_password(owner_client, identity, linked_cow):
    saved = lambda: [call for call in identity["calls"] if call[1].endswith("/link")]  # noqa: E731
    for secret in (linked_cow.KEY, linked_cow.ADMIN[1]):
        assert owner_client.post("/mailcow/link", json={"address": USER, "password": secret}).json()["ok"] is False
    assert saved() == []
    answer = owner_client.post("/mailcow/link", json={"address": USER, "password": PASSWORD})
    assert answer.json()["ok"] is True, answer.text
    assert PASSWORD not in answer.text
    body = saved()[0][2]
    assert (body["imap_user"], body["imap_host"], body["imap_tls"]) == (USER, HOST, False)
    assert body["dav_url"] == f"https://{HOST}/SOGo/dav/casey%40mail.invalid/"


def test_a_switched_off_mailbox_cannot_be_linked(owner_client, identity, linked_cow):
    assert owner_client.post("/mailcow/link", json={"address": "old@mail.invalid", "password": "x"}).status_code == 404


def test_the_overview_counts_every_part(owner_client, identity, linked_cow):
    first, second, third = linked_cow.mailboxes
    first.update(last_imap_login=1_766_000_000, last_pop3_login=0, last_sso_login=1_766_400_000)
    second.update(last_imap_login=0, last_pop3_login=1_766_200_000, last_sso_login=0)
    third.update(last_imap_login=0, last_pop3_login=0, last_sso_login=0)
    body = owner_client.get("/mailcow/overview").json()
    assert body["configured"] is True and body["url"] == f"https://{HOST}:{linked_cow.port}"
    assert body["parts"]["version"] == {"ok": True, "data": "2026-11"}
    assert body["parts"]["mailboxes"] == {
        "ok": True,
        "data": {"total": 3, "active": 2, "used_bytes": 99, "last_sign_ins": {
            first["username"].lower(): 1_766_400_000, second["username"].lower(): 1_766_200_000, third["username"].lower(): 0}},
    }
    assert body["parts"]["domains"] == {"ok": True, "data": {"total": 2, "active": 1}}
    assert body["parts"]["queue"] == {"ok": True, "data": {"waiting": 2}}
    assert body["parts"]["quarantine"] == {"ok": True, "data": {"held": 3}}
    assert body["parts"]["services"] == {
        "ok": True,
        "data": {"clamd-mailcow": "running", "postfix-mailcow": "running", "sogo-mailcow": "stopped"},
    }
    assert body["parts"]["disk"] == {"ok": True, "data": {"disk": "/dev/vda1", "used": "11G", "total": "40G", "used_percent": "28%"}}
    answer = owner_client.get("/mailcow/overview")
    assert linked_cow.KEY not in answer.text and linked_cow.ADMIN[1] not in answer.text


def test_one_failing_part_never_hides_the_rest(owner_client, identity, linked_cow):
    linked_cow.containers = {}
    linked_cow.vmail = {"disk": "/dev/null"}
    body = owner_client.get("/mailcow/overview").json()
    assert body["configured"] is True
    assert body["parts"]["mailboxes"]["ok"] is True and body["parts"]["version"]["ok"] is True
    for name in ("services", "disk"):
        part = body["parts"][name]
        assert part["ok"] is False and part["message"] and part["hint"] and part["code"]
    answer = owner_client.get("/mailcow/overview")
    assert linked_cow.KEY not in answer.text


def test_the_overview_without_a_connection_is_a_quiet_no(owner_client, identity):
    answer = owner_client.get("/mailcow/overview")
    assert answer.status_code == 200
    assert answer.json() == {"configured": False, "parts": {}}


def test_a_mailcow_that_refuses_everything_reports_each_part(owner_client, identity, linked_cow):
    linked_cow.error_as_200 = True
    body = owner_client.get("/mailcow/overview").json()
    assert body["configured"] is True
    assert all(part["ok"] is False for part in body["parts"].values())
    assert all(part["message"] and part["hint"] for part in body["parts"].values())


def test_logs_need_a_manager(owner_client, identity):
    identity["household"].update(may_manage=False, may_link=True, connection={"url": "https://x.example.com", "auth": "key", "secret": "k"})
    answer = owner_client.get("/mailcow/logs?kind=postfix")
    assert answer.status_code == 403
    assert "Only an admin or a parent" in answer.json()["detail"]


def test_logs_return_safe_lines_without_subject_or_full_address(owner_client, identity, linked_cow):
    body = owner_client.get("/mailcow/logs?kind=postfix&limit=200").json()
    assert body["configured"] is True and body["ok"] is True and body["kind"] == "postfix"
    assert len(body["lines"]) == 3
    assert "birthday" not in json.dumps(body)
    line = body["lines"][2]
    assert line["time"] == "2024-05-11T10:53:33Z"
    assert line["level"] in ("info", "warning", "error", "notice", "debug")
    assert "postfix/cleanup" in line["text"]
    # full addresses are never exposed
    dumped = json.dumps(body)
    assert "alice.sender@example.org" not in dumped
    assert "bob.receiver@example.net" not in dumped
    # shortened form is present
    assert "a***@example.org" in dumped
    assert "b***@example.net" in dumped

    rspamd = owner_client.get("/mailcow/logs?kind=rspamd-history&limit=200").json()
    dumped = json.dumps(rspamd)
    assert "Secret subject line" not in dumped
    assert "promo.sender@example.com" not in dumped
    assert "real.person@example.org" not in dumped
    assert "p***@example.com" in dumped
    assert "r***@example.org" in dumped
    assert rspamd["lines"][0]["level"] in ("warning", "error", "info", "notice")

    netfilter = owner_client.get("/mailcow/logs?kind=netfilter&limit=200").json()
    dumped = json.dumps(netfilter)
    assert "hidden.person@example.org" not in dumped
    assert "h***@example.org" in dumped

    dovecot = owner_client.get("/mailcow/logs?kind=dovecot&limit=200").json()
    dumped = json.dumps(dovecot)
    assert "casey.person@example.org" not in dumped
    assert "c***@example.org" in dumped


def test_logs_reject_unknown_kind_and_cap_limit(owner_client, identity, linked_cow):
    bad = owner_client.get("/mailcow/logs?kind=secrets")
    assert bad.status_code == 422
    # asking for more than 200 still works (server caps)
    many = owner_client.get("/mailcow/logs?kind=postfix&limit=999").json()
    assert many["ok"] is True
    assert len(many["lines"]) <= 200


def test_logs_without_connection_say_so(owner_client, identity):
    answer = owner_client.get("/mailcow/logs?kind=postfix")
    assert answer.status_code == 200
    assert answer.json() == {"configured": False, "kind": "postfix", "lines": []}


def test_logs_report_mailcow_errors_in_plain_words(owner_client, identity, linked_cow):
    linked_cow.error_as_200 = True
    body = owner_client.get("/mailcow/logs?kind=postfix").json()
    assert body["configured"] is True
    assert body["ok"] is False
    assert body["lines"] == []
    assert body["message"]
    assert body["hint"]


def test_five_wrong_passwords_make_a_pause(owner_client, identity, linked_cow):
    for _ in range(5):
        assert owner_client.post("/mailcow/link", json={"address": USER, "password": "wrong-One-1"}).json()["ok"] is False
    assert owner_client.post("/mailcow/link", json={"address": USER, "password": PASSWORD}).status_code == 429


# --- import and create --------------------------------------------------------


def test_import_needs_permission(owner_client, identity, linked_cow):
    """Import fails when may_import is false."""
    identity["household"]["may_import"] = False
    answer = owner_client.post("/mailcow/import", json={"address": USER, "password": PASSWORD})
    assert answer.status_code == 403
    assert "may not import" in answer.json()["detail"]


def test_import_works_with_permission(owner_client, identity, linked_cow):
    """Import succeeds when may_import is true and password is correct."""
    identity["household"]["may_import"] = True
    answer = owner_client.post("/mailcow/import", json={"address": USER, "password": PASSWORD})
    assert answer.status_code == 200
    assert answer.json()["ok"] is True
    assert PASSWORD not in answer.text


def test_import_fails_with_wrong_password(owner_client, identity, linked_cow):
    """Import fails when password is wrong."""
    identity["household"]["may_import"] = True
    answer = owner_client.post("/mailcow/import", json={"address": USER, "password": "wrong-One-1"})
    assert answer.status_code == 200
    assert answer.json()["ok"] is False


def test_import_fails_without_connection(owner_client, identity):
    """Import fails when MailCow is not set up."""
    identity["household"]["may_import"] = True
    identity["household"]["connection"] = None
    answer = owner_client.post("/mailcow/import", json={"address": USER, "password": PASSWORD})
    assert answer.status_code == 409
    assert "not set up" in answer.json()["detail"]


def test_import_rejects_empty_password(owner_client, identity, linked_cow):
    """Import must not attempt a mailbox sign-in with no password."""
    identity["household"]["may_import"] = True
    answer = owner_client.post("/mailcow/import", json={"address": USER, "password": ""})
    assert answer.status_code == 422
    assert "password" in answer.json()["detail"].lower()


def test_five_wrong_passwords_make_a_pause_on_import(owner_client, identity, linked_cow):
    """The per-address wrong-password pause applies to import too."""
    identity["household"]["may_import"] = True
    for _ in range(5):
        assert owner_client.post("/mailcow/import", json={"address": USER, "password": "wrong-One-1"}).json()["ok"] is False
    answer = owner_client.post("/mailcow/import", json={"address": USER, "password": PASSWORD})
    assert answer.status_code == 429


def test_create_needs_permission(owner_client, identity, linked_cow):
    """Create fails when may_create is false."""
    identity["household"]["may_create"] = False
    answer = owner_client.post("/mailcow/create", json={"address": "new@mail.invalid"})
    assert answer.status_code == 403
    assert "may not create" in answer.json()["detail"]


def test_create_works_with_permission(owner_client, identity, linked_cow):
    """Create succeeds when may_create is true and user is a manager."""
    identity["household"]["may_create"] = True
    identity["household"]["may_manage"] = True
    answer = owner_client.post("/mailcow/create", json={"address": "new@mail.invalid"})
    assert answer.status_code == 200
    assert answer.json()["ok"] is True
    assert "generated_password" in answer.json()
    assert len(answer.json()["generated_password"]) == 16


def test_create_needs_manager_role(owner_client, identity, linked_cow):
    """Create fails when user is not a manager, even with may_create true."""
    identity["household"]["may_create"] = True
    identity["household"]["may_manage"] = False
    answer = owner_client.post("/mailcow/create", json={"address": "new@mail.invalid"})
    assert answer.status_code == 403
    assert "admin or a parent" in answer.json()["detail"]


def test_create_fails_without_connection(owner_client, identity):
    """Create fails when MailCow is not set up."""
    identity["household"]["may_create"] = True
    identity["household"]["may_manage"] = True
    identity["household"]["connection"] = None
    answer = owner_client.post("/mailcow/create", json={"address": "new@mail.invalid"})
    assert answer.status_code == 409
    assert "not set up" in answer.json()["detail"]


# --- accounts that are already stored -----------------------------------------


def _resolved(**more):
    return {"id": "4", "imap_host": HOST, "imap_user": USER, "imap_pass": "x", "smtp_host": HOST, **more}


def test_tls_on_an_upgrade_port_is_read_as_starttls(net):
    """The old form saved port 587 with TLS on, which could never connect."""
    import asyncio

    config = asyncio.run(mailbox._config_from_resolved(_resolved(imap_port=993, imap_tls=True, smtp_port=587, smtp_tls=True), "casey"))
    assert config.imap.tls is True and config.smtp.tls is False


def test_a_stored_account_cannot_point_inside(monkeypatch):
    import asyncio

    monkeypatch.setattr(mailbox.socket, "getaddrinfo", lambda *a, **k: [(2, 1, 6, "", ("127.0.0.1", 0))])
    with pytest.raises(mailbox.SettingsIncomplete, match="cannot be used"):
        asyncio.run(mailbox._config_from_resolved(_resolved(imap_port=993), "casey"))
