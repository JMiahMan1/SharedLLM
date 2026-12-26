"""Small real mail servers for the connection tests: they listen on this machine only.

IMAP, SMTP, POP3, ManageSieve and an HTTPS server that plays MailCow, each
in a thread, with certificates made on the spot by a throwaway authority. They
speak just enough of each protocol to accept, refuse or misbehave.
"""

from __future__ import annotations

import base64
import contextlib
import datetime
import json
import socket
import ssl
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

USER, PASSWORD, HOST = "casey@mail.invalid", "right-Horse-7", "mail.invalid"


class Authority:
    """A certificate authority that lives for one test run."""

    def __init__(self, folder: Path) -> None:
        self._folder = folder
        self._key = ec.generate_private_key(ec.SECP256R1())
        self._name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test authority")])
        cert = self._build(self._name, self._key.public_key(), 30).add_extension(x509.BasicConstraints(True, None), True)
        cert = cert.add_extension(
            x509.KeyUsage(False, False, False, False, False, True, True, False, False), True
        ).add_extension(x509.SubjectKeyIdentifier.from_public_key(self._key.public_key()), False)
        self.root = cert.sign(self._key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM).decode()

    def _build(self, subject: x509.Name, key, days: int) -> x509.CertificateBuilder:
        now = datetime.datetime.now(datetime.UTC)
        return (
            x509.CertificateBuilder().subject_name(subject).issuer_name(self._name).public_key(key)
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=60))
            .not_valid_after(now + datetime.timedelta(days=days))
        )

    def server_context(self, name: str = HOST, days: int = 30) -> ssl.SSLContext:
        key = ec.generate_private_key(ec.SECP256R1())
        builder = self._build(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, name)]), key.public_key(), days)
        builder = builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(name)]), False).add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(self._key.public_key()), False
        )
        path = self._folder / f"{name}-{days}.pem"
        path.write_bytes(
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
            + builder.sign(self._key, hashes.SHA256()).public_bytes(serialization.Encoding.PEM)
        )
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.load_cert_chain(path)
        return context

    def client_context(self) -> ssl.SSLContext:
        return ssl.create_default_context(cadata=self.root)


class Line:
    """One client connection, read and written by lines."""

    def __init__(self, sock: socket.socket, context: ssl.SSLContext) -> None:
        self.sock, self._context, self._file = sock, context, sock.makefile("rb")

    def read(self) -> str:
        raw = self._file.readline()
        if not raw:
            raise ConnectionError
        return raw.decode().rstrip("\r\n")

    def send(self, *lines: str) -> None:
        self.sock.sendall("".join(f"{line}\r\n" for line in lines).encode())

    def upgrade(self) -> None:
        self.sock = self._context.wrap_socket(self.sock, server_side=True)
        self._file = self.sock.makefile("rb")


class Server:
    """A listening server; ``talk`` handles one connection."""

    def __init__(self, talk: Callable[[Line], None], context: ssl.SSLContext, direct: bool) -> None:
        self._socket = socket.create_server(("127.0.0.1", 0))
        self.port = self._socket.getsockname()[1]
        self._talk, self._context, self._direct = talk, context, direct
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        while True:
            try:
                sock, _ = self._socket.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock: socket.socket) -> None:
        sock.settimeout(8)
        with contextlib.suppress(OSError, ConnectionError, ValueError):
            line = Line(sock, self._context)
            if self._direct:
                line.upgrade()
            try:
                self._talk(line)
            finally:
                line.sock.close()

    def close(self) -> None:
        self._socket.close()


def imap(refusal: str = "[AUTHENTICATIONFAILED] Authentication failed.", starttls: bool = True, seen: list | None = None):
    def talk(line: Line) -> None:
        secure = isinstance(line.sock, ssl.SSLSocket)
        line.send("* OK ready")
        while True:
            tag, _, rest = line.read().partition(" ")
            word = rest.split(" ", 1)[0].upper()
            if word == "CAPABILITY":
                line.send("* CAPABILITY IMAP4rev1" + (" STARTTLS" if starttls and not secure else ""), f"{tag} OK done")
            elif word == "STARTTLS":
                line.send(f"{tag} OK go")
                line.upgrade()
                secure = True
            elif word == "LOGIN":
                if seen is not None:
                    seen.append(secure)
                good = USER in rest and PASSWORD in rest
                line.send(f"{tag} OK in" if good else f"{tag} NO {refusal}")
            elif word == "LIST":
                line.send('* LIST (\\HasNoChildren) "/" INBOX', '* LIST (\\Sent) "/" Sent', f"{tag} OK done")
            elif word == "STATUS":
                line.send("* STATUS INBOX (MESSAGES 12 UNSEEN 3)", f"{tag} OK done")
            elif word == "LOGOUT":
                line.send("* BYE", f"{tag} OK bye")
                return
            else:
                line.send(f"{tag} BAD what")

    return talk


def smtp(refusal: str = "535 5.7.8 Authentication failed", starttls: bool = True, sender_ok: bool = True, mails: list | None = None):
    def talk(line: Line) -> None:
        secure = isinstance(line.sock, ssl.SSLSocket)
        line.send("220 ready")
        while True:
            said = line.read()
            word = said.split(" ", 1)[0].upper()
            if word == "EHLO":
                more = ["250-STARTTLS"] if starttls and not secure else []
                line.send("250-mail", *more, "250 AUTH PLAIN")
            elif word == "STARTTLS":
                line.send("220 go")
                line.upgrade()
                secure = True
            elif word == "AUTH":
                _, user, secret = base64.b64decode(said.split(" ")[2]).decode().split("\0")
                line.send("235 in" if (user, secret) == (USER, PASSWORD) else refusal)
            elif word == "MAIL":
                line.send("250 ok" if sender_ok else "553 5.7.1 not yours")
            elif word == "DATA":
                line.send("354 go")
                text = []
                while (row := line.read()) != ".":
                    text.append(row)
                if mails is not None:
                    mails.append("\n".join(text))
                line.send("250 queued")
            elif word == "QUIT":
                line.send("221 bye")
                return
            else:
                line.send("250 ok")

    return talk


def pop3(refusal: str = "-ERR [AUTH] Authentication failed."):
    def talk(line: Line) -> None:
        line.send("+OK ready")
        while True:
            word, _, rest = line.read().partition(" ")
            if word == "STLS":
                line.send("+OK go")
                line.upgrade()
            elif word == "CAPA":
                line.send("+OK", "STLS", "USER", ".")
            elif word == "PASS":
                line.send("+OK in" if rest == PASSWORD else refusal)
            elif word == "STAT":
                line.send("+OK 1 320")
            else:
                line.send("+OK")
                if word == "QUIT":
                    return

    return talk


def sieve(line: Line) -> None:
    line.send('"IMPLEMENTATION" "test"', '"STARTTLS"', 'OK "ready"')
    while True:
        said = line.read()
        if said == "STARTTLS":
            line.send("OK")
            line.upgrade()
            line.send('"SASL" "PLAIN"', 'OK "ready"')
        elif said.startswith("AUTHENTICATE"):
            token = said.rsplit('"', 2)[1]
            line.send("OK" if base64.b64decode(token).decode() == f"\0{USER}\0{PASSWORD}" else 'NO "failed"')
        elif said == "LISTSCRIPTS":
            line.send('"main" ACTIVE', "OK")


def silent(line: Line) -> None:
    line.read()


class FakeMailcow:
    """MailCow's admin page and read API, as its own source code behaves."""

    KEY = "ABCDEF-123456"
    ADMIN = ("boss", "cow-Pass-9")

    def __init__(self, context: ssl.SSLContext) -> None:
        self.mailboxes = [
            {"username": USER, "name": "Casey", "active": 1, "quota_used": 99},
            {"username": "robin@mail.invalid", "name": "Robin", "active": "1"},
            {"username": "old@mail.invalid", "name": "Old", "active": 0},
        ]
        self.domains = [
            {"domain": "mail.invalid", "active": 1, "mailboxes": 2, "aliases": 1, "maxquota": 1024**3},
            {"domain": "old.example", "active": 0, "mailboxes": 0, "aliases": 0, "maxquota": 0},
        ]
        self.mail_queue = [{"queue_id": "A1", "sender": "a@b.invalid", "size": 12}, {"queue_id": "B2", "sender": "c@d.invalid", "size": 3}]
        self.quarantine = [{"id": 1}, {"id": 2}, {"id": 3}]
        self.containers = {
            "clamd-mailcow": {"type": "info", "state": "running", "started_at": "2026-11-01T00:00:00Z", "image": "clamav"},
            "postfix-mailcow": {"type": "info", "state": "running", "started_at": "2026-11-01T00:00:00Z", "image": "postfix"},
            "sogo-mailcow": {"type": "info", "state": "stopped", "started_at": "2026-10-30T00:00:00Z", "image": "sogo"},
        }
        self.vmail = {"type": "info", "disk": "/dev/vda1", "used": "11G", "total": "40G", "used_percent": "28%"}  # as MailCow sends it
        self.logs = {
            "postfix": [
                {"time": "1715424812", "program": "postfix/smtpd", "priority": "info", "message": "connect from unknown[203.0.113.9]"},
                {"time": "1715424811", "program": "postfix/cleanup", "priority": "info", "message": "A1: warning: header Subject: Secret birthday surprise from local; from=<x@example.org>"},
                {"time": "1715424813", "program": "postfix/cleanup", "priority": "warn", "message": "milter-reject: END-OF-MESSAGE from mail.other.example[203.0.113.8]: 4.7.1 spam; from=<alice.sender@example.org> to=<bob.receiver@example.net>"},
            ],
            "dovecot": [
                {"time": "1715424900", "program": "dovecot", "priority": "info", "message": "imap-login: Login: user=<casey.person@example.org>, method=PLAIN, rip=203.0.113.7, lip=192.0.2.10"},
            ],
            "rspamd-history": [
                {"unix_time": 1715425000, "score": 12.5, "action": "reject", "sender_smtp": "promo.sender@example.com", "rcpt_smtp": ["real.person@example.org"], "subject": "Secret subject line", "message-id": "<abc@example.com>", "ip": "203.0.113.55", "user": "unknown", "size": 1234},
            ],
            "netfilter": [
                {"time": 1715425100, "priority": "crit", "message": "1.2.3.4 matched rule id 3 (warning: dovecot: 1.2.3.4, user=<hidden.person@example.org>)"},
            ],
        }
        self.login = "ok"  # ok | second_step | new_password
        self.key_refusal = ""  # "" | address
        self.error_as_200 = False
        self.sessions: set[str] = set()
        self.logins = 0
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def _reply(self, status: int, body: str = "", **headers: str) -> None:
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name.replace("_", "-"), value)
                self.send_header("Content-Length", str(len(body.encode())))
                self.end_headers()
                self.wfile.write(body.encode())

            def _session(self) -> str:
                return (self.headers.get("Cookie") or "").partition("MCSESSID=")[2].split(";")[0]

            def do_GET(self) -> None:
                if self.path == "/admin":
                    self._reply(200, "<script>var csrf_token = '0123456789abcdef0123';</script>", Set_Cookie="MCSESSID=visitor; secure")
                    return
                if not self.path.startswith("/api/v1/get/"):
                    self._reply(404)
                    return
                key = self.headers.get("X-API-Key")
                if key is not None and outer.key_refusal == "address":
                    self._reply(401, json.dumps({"type": "error", "msg": "api access denied for ip 192.0.2.1"}))
                elif key is not None and key != outer.KEY:
                    self._reply(401, json.dumps({"type": "error", "msg": "authentication failed"}))
                elif key is None and self._session() not in outer.sessions:
                    self._reply(200, "")
                elif outer.error_as_200:
                    self._reply(200, json.dumps({"type": "danger", "msg": "access_denied"}))
                elif self.path.endswith("/status/version"):
                    self._reply(200, json.dumps({"version": "2026-11"}))
                elif self.path.endswith("/mailbox/all"):
                    self._reply(200, json.dumps(outer.mailboxes))
                elif self.path.endswith("/domain/all"):
                    self._reply(200, json.dumps(outer.domains))
                elif self.path.endswith("/mailq/all"):
                    self._reply(200, json.dumps(outer.mail_queue))
                elif self.path.endswith("/quarantine/all"):
                    self._reply(200, json.dumps(outer.quarantine))
                elif self.path.endswith("/status/containers"):
                    self._reply(200, json.dumps(outer.containers))
                elif self.path.endswith("/status/vmail"):
                    self._reply(200, json.dumps(outer.vmail))
                elif "/logs/" in self.path:
                    # /api/v1/get/logs/<kind>/<count>
                    tail = self.path.split("/logs/", 1)[1]
                    parts = tail.split("/")
                    kind = parts[0]
                    data = outer.logs.get(kind, {})
                    self._reply(200, json.dumps(data))
                else:
                    self._reply(200, json.dumps(next((m for m in outer.mailboxes if self.path.endswith(m["username"])), {})))

            def do_POST(self) -> None:
                form = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
                outer.logins += 1
                if self._session() != "visitor" or form.get("csrf_token") != ["0123456789abcdef0123"]:
                    self._reply(200, "no session")
                elif (form["login_user"][0], form["pass_user"][0]) != outer.ADMIN:
                    self._reply(200, "login page again")
                elif outer.login == "second_step":
                    self._reply(200, 'new bootstrap.Modal(document.getElementById("ConfirmTFAModal"), {})')
                elif outer.login == "new_password":
                    self._reply(302, Location="/admin")
                else:
                    name = f"boss{outer.logins}"
                    outer.sessions.add(name)
                    self._reply(302, Location="/admin/dashboard", Set_Cookie=f"MCSESSID={name}; secure")

        self._http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._http.daemon_threads = True
        self._http.socket = context.wrap_socket(self._http.socket, server_side=True)
        self.port = self._http.server_address[1]
        threading.Thread(target=self._http.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self) -> None:
        self._http.shutdown()
        self._http.server_close()
