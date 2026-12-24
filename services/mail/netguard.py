"""Where a mail check may connect to.

A signed-in person can type any server name, and this service then opens a
connection to it. So the name is resolved once, the answer is checked, and the
connection goes to exactly that address: a name that later points somewhere
else changes nothing. The household's own mail server on the home network is a
normal target; this machine, its link-local neighbours and the platform's own
containers are not.
"""

from __future__ import annotations

import errno
import ipaddress
import re
import socket
import ssl
import struct
import time
from dataclasses import dataclass
from pathlib import Path

#: SMTP, POP3, IMAP, their encrypted twins, ManageSieve and HTTPS.
MAIL_PORTS = frozenset({25, 110, 143, 443, 465, 587, 993, 995, 2525, 4190})
CONNECT_TIMEOUT_S = 5.0
_HOST_RE = re.compile(r"^(?!-)[a-z0-9_-]{1,63}(?<!-)(\.(?!-)[a-z0-9_-]{1,63}(?<!-))*$")

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network


class CheckFailed(Exception):
    """One step of a check failed: what happened, and what to do about it."""

    def __init__(self, step: str, message: str, hint: str = "", code: str = "") -> None:
        super().__init__(message)
        self.step = step
        self.message = message
        self.hint = hint
        self.code = code


@dataclass(frozen=True)
class Endpoint:
    """A server name with the addresses that were allowed for it."""

    host: str
    port: int
    ips: tuple[str, ...]


def own_networks() -> list[IPNetwork]:
    """The networks this container sits on directly: the platform's own services."""
    found: list[IPNetwork] = []
    try:
        for line in Path("/proc/net/route").read_text().splitlines()[1:]:
            parts = line.split()
            if len(parts) < 8 or parts[2] != "00000000" or parts[7] == "00000000":
                continue
            address = socket.inet_ntoa(struct.pack("<L", int(parts[1], 16)))
            mask = socket.inet_ntoa(struct.pack("<L", int(parts[7], 16)))
            found.append(ipaddress.ip_network(f"{address}/{mask}", strict=False))
    except (OSError, ValueError):
        pass
    try:
        for line in Path("/proc/net/if_inet6").read_text().splitlines():
            parts = line.split()
            address = ":".join(parts[0][i : i + 4] for i in range(0, 32, 4))
            found.append(ipaddress.ip_network(f"{address}/{int(parts[2], 16)}", strict=False))
    except (OSError, ValueError, IndexError):
        pass
    return found


def address_blocked(address: str) -> bool:
    """True for this machine, link-local, special and own-container addresses."""
    try:
        ip: IPAddress = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return True
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    if ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return True
    return any(ip.version == net.version and ip in net for net in own_networks())


def clean_host(value: object) -> str:
    """A bare, lower-case server name, or a CheckFailed that says what is wrong."""
    host = str(value or "").strip().rstrip(".").lower()
    if not host:
        raise CheckFailed("name", "No server name was entered", "Enter the name of the mail server, for example mail.example.com.")
    try:
        ipaddress.ip_address(host)
        return host
    except ValueError:
        pass
    if "://" in host or "/" in host or ":" in host:
        raise CheckFailed("name", "The server name has extra characters", "Enter only the name, without https:// and without a port.")
    try:
        ascii_host = host.encode("idna").decode("ascii") if not host.isascii() else host
    except UnicodeError:
        ascii_host = ""
    if len(ascii_host) > 253 or not _HOST_RE.match(ascii_host):
        raise CheckFailed("name", "This is not a valid server name", "Check the spelling of the server name.")
    return ascii_host


def resolve(host_value: object, port: int, *, any_port: bool = False) -> Endpoint:
    """Resolve once and keep only addresses that may be contacted."""
    host = clean_host(host_value)
    if not 1 <= port <= 65535 or (not any_port and port not in MAIL_PORTS):
        raise CheckFailed(
            "name",
            f"Port {port} is not a mail port",
            "Usual ports: IMAP 993 or 143, SMTP 465 or 587, POP3 995 or 110, filters 4190.",
        )
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        raise CheckFailed("name", f"The name {host} was not found", "Check the spelling of the server name.") from None
    ips = list(dict.fromkeys(str(info[4][0]) for info in infos))
    allowed = tuple(ip for ip in ips if not address_blocked(ip))
    if not allowed:
        raise CheckFailed(
            "name",
            "This address cannot be used as a mail server",
            "The name points to this Jarvis server itself. Use the mail server's own name.",
        )
    return Endpoint(host=host, port=port, ips=allowed)


def connect(endpoint: Endpoint, timeout: float = CONNECT_TIMEOUT_S) -> socket.socket:
    """Open a plain connection to one of the addresses that were checked."""
    refused = timed_out = blocked = False
    until = time.monotonic() + timeout
    for ip in endpoint.ips:
        left = until - time.monotonic()
        if left <= 0:
            timed_out = True
            break
        try:
            return socket.create_connection((ip, endpoint.port), timeout=left)
        except ConnectionRefusedError:
            refused = True
        except TimeoutError:
            timed_out = True
        except OSError as err:
            blocked = blocked or err.errno in (errno.EHOSTUNREACH, errno.ENETUNREACH)
    if refused:
        raise CheckFailed(
            "reach",
            f"Port {endpoint.port} on {endpoint.host} is closed",
            "Check the port number, or switch this kind of access on at the mail server.",
        )
    if timed_out:
        raise CheckFailed(
            "reach",
            f"{endpoint.host} did not answer in time",
            "The server may be off, or a firewall blocks this port.",
        )
    if blocked:
        raise CheckFailed(
            "reach",
            f"Port {endpoint.port} on {endpoint.host} is blocked on the way",
            "A router or firewall turned the connection away. Your name and password were not tried.",
        )
    raise CheckFailed("reach", f"{endpoint.host} could not be reached", "Check that the server is on and connected.")


def certificate_problem(host: str, error: ssl.SSLCertVerificationError) -> CheckFailed:
    """Which thing about the certificate is wrong, in plain words."""
    code = getattr(error, "verify_code", 0)
    if code == 10:
        return CheckFailed("encryption", f"The certificate of {host} has expired", "Renew the certificate on the mail server.", "certificate")
    if code in (62, 64):
        return CheckFailed(
            "encryption",
            f"The certificate belongs to another name than {host}",
            "Use the name that the certificate was made for.",
            "certificate",
        )
    if code in (18, 19, 20, 21):
        return CheckFailed(
            "encryption",
            f"The certificate of {host} is not from a known issuer",
            "The server needs a certificate from a public issuer such as Let's Encrypt.",
            "certificate",
        )
    return CheckFailed("encryption", f"The certificate of {host} is not valid", "Check the certificate on the mail server.", "certificate")


def describe_certificate(sock: ssl.SSLSocket) -> str:
    """The certificate's name and end date, for the check's list of steps."""
    cert = sock.getpeercert() or {}
    names = [str(value) for kind, value in cert.get("subjectAltName", ()) if kind == "DNS"]
    until = ""
    if cert.get("notAfter"):
        until = time.strftime("%Y-%m-%d", time.gmtime(ssl.cert_time_to_seconds(str(cert["notAfter"]))))
    if names and until:
        return f"Encrypted, certificate for {names[0]}, valid until {until}"
    return "Encrypted"


def verifying_context() -> ssl.SSLContext:
    """The context every check uses; tests put their own authority in here."""
    return ssl.create_default_context()


def speaks_tls(endpoint: Endpoint) -> bool:
    """Does this port start with encryption? Used only to give the right hint."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # no secret travels: only the handshake is tried
    try:
        with connect(endpoint, 2.0) as raw, context.wrap_socket(raw, server_hostname=endpoint.host):
            return True
    except (CheckFailed, OSError):
        return False
