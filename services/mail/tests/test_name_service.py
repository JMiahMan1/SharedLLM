"""Where mail server names are looked up, and what is said when a router blocks the way."""

from __future__ import annotations

import errno
from pathlib import Path

import dns.resolver
import pytest
import yaml

from services.mail import discover, netguard

COMPOSE = Path(__file__).parents[3] / "docker-compose.yml"


def test_addresses_come_from_the_house_name_service_only():
    services = yaml.safe_load(COMPOSE.read_text())["services"]
    house = services["dns"]["networks"]["sharedllm"]["ipv4_address"]
    assert services["mail"]["dns"] == [house]


@pytest.mark.parametrize(("setting", "asked"), [("192.0.2.1, 192.0.2.2", ["192.0.2.1", "192.0.2.2"]), ("", None)])
def test_setup_records_come_from_the_servers_in_the_setting(monkeypatch, setting, asked):
    seen = []

    class Resolver:
        nameservers = None

        def __init__(self, configure=True):
            self.configure = configure

        def resolve(self, name, kind):
            seen.append((self.configure, self.nameservers))
            return []

    monkeypatch.setattr(dns.resolver, "Resolver", Resolver)
    monkeypatch.setenv("MAIL_RECORD_NAME_SERVERS", setting)
    discover._records("example.com", "MX")
    assert seen == [(asked is None, asked)]


@pytest.mark.parametrize(("number", "words"), [(errno.EHOSTUNREACH, "blocked"), (errno.EIO, "could not be reached")])
def test_a_blocked_port_is_not_blamed_on_the_password(monkeypatch, number, words):
    def refuse(*_args, **_kwargs):
        raise OSError(number, "no")

    monkeypatch.setattr(netguard.socket, "create_connection", refuse)
    with pytest.raises(netguard.CheckFailed) as failed:
        netguard.connect(netguard.Endpoint("mail.example.com", 993, ("192.0.2.1",)))
    assert failed.value.step == "reach"
    assert words in failed.value.message
