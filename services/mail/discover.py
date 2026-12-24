"""Find a mail account's settings from its address alone.

Order: the domain's DNS service records (RFC 6186), then the autoconfig file
that MailCow and many providers publish, then the mail host itself with the
usual ports, tried out. Nothing is saved and no password is involved.
"""

from __future__ import annotations

import logging
import os
import re
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from services.mail import netguard, webfetch
from services.mail.netguard import CheckFailed

log = logging.getLogger("mail.discover")

_ADDRESS_RE = re.compile(r"^[^@\s]+@([^@\s]+\.[^@\s]+)$")
_XML_LIMIT = 64 * 1024


def split_address(value: object) -> tuple[str, str]:
    """(address, domain), or a CheckFailed."""
    address = str(value or "").strip()
    match = _ADDRESS_RE.match(address)
    if not match or len(address) > 254:
        raise CheckFailed("name", "This is not a complete mail address", "It looks like name@example.com.")
    return address, netguard.clean_host(match.group(1))


def _records(name: str, kind: str) -> list[Any]:
    import dns.exception
    import dns.resolver

    # The house name service, which this service uses for addresses, has no MX or SRV records.
    servers = [part.strip() for part in os.getenv("MAIL_RECORD_NAME_SERVERS", "").split(",") if part.strip()]
    resolver = dns.resolver.Resolver(configure=not servers)
    if servers:
        resolver.nameservers = servers
    resolver.lifetime = 3.0
    try:
        return list(resolver.resolve(name, kind))
    except (dns.exception.DNSException, OSError):
        return []


def _srv(domain: str, service: str) -> tuple[str, int] | None:
    rows = sorted(_records(f"_{service}._tcp.{domain}", "SRV"), key=lambda row: (row.priority, -row.weight))
    for row in rows:
        host = str(row.target).rstrip(".").lower()
        if host and row.port in netguard.MAIL_PORTS:
            return host, int(row.port)
    return None


def from_dns(address: str, domain: str) -> dict[str, Any] | None:
    names = ("imaps", "imap", "submissions", "submission")
    with ThreadPoolExecutor(len(names)) as pool:
        found = dict(zip(names, pool.map(lambda name: _srv(domain, name), names), strict=True))
    incoming, outgoing = found["imaps"] or found["imap"], found["submissions"] or found["submission"]
    if not incoming or not outgoing:
        return None
    return {
        "imap_host": incoming[0],
        "imap_port": incoming[1],
        "imap_tls": bool(found["imaps"]),
        "imap_user": address,
        "smtp_host": outgoing[0],
        "smtp_port": outgoing[1],
        "smtp_tls": bool(found["submissions"]),
        "smtp_user": address,
    }


def parse_autoconfig(body: bytes, address: str) -> dict[str, Any] | None:
    """The first encrypted IMAP and SMTP server of an autoconfig file."""
    if len(body) > _XML_LIMIT or b"<!DOCTYPE" in body or b"<!ENTITY" in body:
        return None
    try:
        root = ET.fromstring(body)
    except ET.ParseError:
        return None
    local, _, domain = address.partition("@")

    def fill(text: str) -> str:
        for mark, value in (("%EMAILADDRESS%", address), ("%EMAILLOCALPART%", local), ("%EMAILDOMAIN%", domain)):
            text = text.replace(mark, value)
        return text.strip()

    def pick(tag: str, kind: str) -> dict[str, Any] | None:
        for server in root.iter(tag):
            if (server.get("type") or "").lower() != kind:
                continue
            how = (server.findtext("socketType") or "").strip().upper()
            host = fill(server.findtext("hostname") or "").lower()
            port = (server.findtext("port") or "").strip()
            if how in ("SSL", "STARTTLS") and host and port.isdigit() and int(port) in netguard.MAIL_PORTS:
                return {"host": host, "port": int(port), "tls": how == "SSL", "user": fill(server.findtext("username") or "") or address}
        return None

    incoming, outgoing = pick("incomingServer", "imap"), pick("outgoingServer", "smtp")
    if not incoming or not outgoing:
        return None
    return {f"{side}_{key}": value for side, row in (("imap", incoming), ("smtp", outgoing)) for key, value in row.items()}


def from_autoconfig(address: str, domain: str) -> dict[str, Any] | None:
    for url in (
        f"https://autoconfig.{domain}/mail/config-v1.1.xml",
        f"https://{domain}/.well-known/autoconfig/mail/config-v1.1.xml",
    ):
        try:
            answer = webfetch.fetch("GET", url, redirects=2, max_body=_XML_LIMIT)
        except CheckFailed:
            continue
        found = parse_autoconfig(answer.body, address) if answer.status == 200 else None
        if found:
            return found
    return None


def _open_port(host: str, ports: tuple[int, ...]) -> int | None:
    for port in ports:
        try:
            netguard.connect(netguard.resolve(host, port), 2.0).close()
        except CheckFailed:
            continue
        return port
    return None


def probe(hosts: list[str], address: str) -> dict[str, Any] | None:
    """The first host that answers on both an IMAP and an SMTP port."""

    def ask(host: str) -> tuple[int | None, int | None]:
        incoming = _open_port(host, (993, 143))
        return incoming, _open_port(host, (465, 587)) if incoming else None

    if not hosts:
        return None
    with ThreadPoolExecutor(len(hosts)) as pool:
        answers = list(pool.map(ask, hosts))
    for host, (incoming, outgoing) in zip(hosts, answers, strict=True):
        if incoming and outgoing:
            return {
                "imap_host": host,
                "imap_port": incoming,
                "imap_tls": incoming == 993,
                "imap_user": address,
                "smtp_host": host,
                "smtp_port": outgoing,
                "smtp_tls": outgoing == 465,
                "smtp_user": address,
            }
    return None


def from_mail_host(address: str, domain: str) -> dict[str, Any] | None:
    exchangers = sorted(_records(domain, "MX"), key=lambda row: row.preference)
    hosts = [str(row.exchange).rstrip(".").lower() for row in exchangers[:2]]
    hosts = [host for host in hosts if host] + [f"mail.{domain}", f"imap.{domain}"]
    return probe(list(dict.fromkeys(hosts)), address)


def discover(value: object) -> dict[str, Any]:
    """{"found", "source", "settings"} for an address; never raises for "nothing found"."""
    address, domain = split_address(value)
    for source, search in (("dns", from_dns), ("autoconfig", from_autoconfig), ("mail_host", from_mail_host)):
        settings = search(address, domain)
        if settings:
            return {"found": True, "source": source, "settings": settings}
    return {"found": False, "source": None, "settings": {"imap_user": address, "smtp_user": address}}
