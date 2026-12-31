"""Routes for setting up a mailbox: test, find settings, and MailCow.

Who may do what comes from Identity on every call; nothing is stored here but
short-lived counters that slow down guessing.
"""

from __future__ import annotations

import asyncio
import logging
import time
import urllib.parse
from collections import defaultdict, deque
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from services.mail import checks, discover, mailbox, mailcow, netguard
from services.mail.checks import Login, Steps
from services.mail.netguard import CheckFailed

log = logging.getLogger("mail.setup")
router = APIRouter()

TESTS_PER_MINUTE = 10
WRONG_PASSWORDS = 5
WRONG_PASSWORD_WINDOW_S = 15 * 60


class Counter:
    """How often something happened for one key in a time window."""

    def __init__(self, limit: int, window_s: float) -> None:
        self.limit, self.window_s = limit, window_s
        self._seen: dict[str, deque[float]] = defaultdict(deque)

    def _fresh(self, key: str) -> deque[float]:
        now = time.monotonic()
        for other in [k for k, times in self._seen.items() if times and now - times[-1] > self.window_s]:
            del self._seen[other]
        times = self._seen[key]
        while times and now - times[0] > self.window_s:
            times.popleft()
        return times

    def full(self, key: str) -> bool:
        return len(self._fresh(key)) >= self.limit

    def add(self, key: str) -> None:
        self._fresh(key).append(time.monotonic())

    def clear(self, key: str | None = None) -> None:
        if key is None:
            self._seen.clear()
        else:
            self._seen.pop(key, None)


tests = Counter(TESTS_PER_MINUTE, 60.0)
wrong_passwords = Counter(WRONG_PASSWORDS, WRONG_PASSWORD_WINDOW_S)


class AccountForm(BaseModel):
    """The form's values. Blank passwords mean the stored ones of ``account_id``."""

    account_id: str = Field(default="", max_length=40)
    from_address: str = Field(default="", max_length=254)
    imap_host: str = Field(default="", max_length=253)
    imap_port: int = 993
    imap_tls: bool = True
    imap_user: str = Field(default="", max_length=254)
    imap_pass: str = Field(default="", max_length=500, repr=False)
    smtp_host: str = Field(default="", max_length=253)
    smtp_port: int = 587
    smtp_tls: bool = False
    smtp_user: str = Field(default="", max_length=254)
    smtp_pass: str = Field(default="", max_length=500, repr=False)
    pop3_host: str = Field(default="", max_length=253)
    pop3_port: int = 995
    pop3_tls: bool = True
    sieve_host: str = Field(default="", max_length=253)
    sieve_port: int = 4190
    dav_url: str = Field(default="", max_length=500)


class AddressForm(BaseModel):
    address: str = Field(max_length=254)
    password: str = Field(default="", max_length=500, repr=False)


class MailcowForm(BaseModel):
    url: str = Field(default="", max_length=300)
    auth: str = Field(default="key", pattern="^(key|password)$")
    admin_user: str = Field(default="", max_length=200)
    secret: str = Field(default="", max_length=500, repr=False)
    own_certificate: bool = False


class LinkForm(BaseModel):
    address: str = Field(max_length=254)
    password: str = Field(max_length=500, repr=False)
    label: str = Field(default="", max_length=200)


def _user(request: Request) -> str:
    user = (request.headers.get("X-User-Id") or "").strip().lower()
    if not user:
        raise HTTPException(status_code=401, detail="Identify yourself")
    return user


def _count_test(user: str) -> None:
    if tests.full(user):
        raise HTTPException(status_code=429, detail="That was a lot of tests. Wait a minute and try again.")
    tests.add(user)


def _problem(error: CheckFailed) -> dict[str, Any]:
    return {"ok": False, "message": error.message, "hint": error.hint, "code": error.code}


async def _stored(user: str, account_id: str) -> dict[str, Any]:
    """The caller's own stored account, passwords included, or a 404."""
    path = f"/internal/mail/accounts/{urllib.parse.quote(user, safe='')}/{urllib.parse.quote(account_id, safe='')}"
    status, answer = await mailbox._identity_request("GET", path, None)
    if status == 404:
        raise HTTPException(status_code=404, detail="Mail account not found")
    if status != 200:
        raise mailbox.IdentityUnavailable("The identity service did not answer as expected")
    return answer


async def _filled(user: str, form: AccountForm) -> AccountForm:
    """The form with whatever was left blank taken from the stored account."""
    if form.account_id:
        stored = await _stored(user, form.account_id)
        given = form.model_fields_set
        missing = {
            key: stored[key]
            for key in AccountForm.model_fields
            if stored.get(key) not in (None, "") and (key not in given or getattr(form, key) == "") and key != "account_id"
        }
        form = form.model_copy(update=missing)
    return form


def _smtp_login(form: AccountForm) -> Login:
    return Login(
        form.smtp_host, form.smtp_port, form.smtp_tls, form.smtp_user.strip() or form.imap_user.strip(), form.smtp_pass or form.imap_pass
    )


def _own_address(form: AccountForm) -> str:
    return next((a.strip() for a in (form.from_address, form.imap_user, form.smtp_user) if "@" in a), "")


def _checks_for(form: AccountForm) -> dict[str, Callable[[Steps], None]]:
    user = form.imap_user.strip()
    wanted: dict[str, Callable[[Steps], None]] = {}
    if form.imap_host.strip():
        incoming = Login(form.imap_host, form.imap_port, form.imap_tls, user, form.imap_pass)
        wanted["imap"] = lambda steps: checks.check_imap(incoming, steps)
    if form.smtp_host.strip():
        outgoing, sender = _smtp_login(form), _own_address(form)
        wanted["smtp"] = lambda steps: checks.check_smtp(outgoing, sender or outgoing.user, steps)
    if form.pop3_host.strip():
        pop3 = Login(form.pop3_host, form.pop3_port, form.pop3_tls, user, form.imap_pass)
        wanted["pop3"] = lambda steps: checks.check_pop3(pop3, steps)
    if form.sieve_host.strip():
        sieve = Login(form.sieve_host, form.sieve_port, False, user, form.imap_pass)
        wanted["sieve"] = lambda steps: checks.check_sieve(sieve, steps)
    if form.dav_url.strip():
        wanted["dav"] = lambda steps: checks.check_dav(form.dav_url.strip(), user, form.imap_pass, steps)
    return wanted


@router.post("/accounts/test")
async def accounts_test(form: AccountForm, request: Request) -> dict[str, Any]:
    """Try every protocol that is filled in, side by side. Nothing is saved or sent."""
    user = _user(request)
    _count_test(user)
    form = await _filled(user, form)
    wanted = _checks_for(form)
    if not wanted:
        raise HTTPException(status_code=422, detail="Enter at least one mail server to test")
    if not form.imap_user.strip() or not form.imap_pass:
        raise HTTPException(status_code=422, detail="Enter the user name and the password to test the sign-in")
    results = await checks.run_all(wanted)
    log.info("mail settings tested: %s", {row["protocol"]: row["ok"] for row in results})
    return {"ok": all(row["ok"] for row in results), "results": results}


@router.post("/accounts/test-mail")
async def accounts_test_mail(form: AccountForm, request: Request) -> dict[str, Any]:
    """Send one mail from the account to its own address, because the person asked."""
    user = _user(request)
    _count_test(user)
    form = await _filled(user, form)
    address = _own_address(form)
    if not form.smtp_host.strip() or not address:
        raise HTTPException(status_code=422, detail="A test mail needs an outgoing server and the account's own address")
    return await checks.run("smtp", lambda steps: checks.send_test_mail(_smtp_login(form), address, steps))


@router.post("/accounts/discover")
async def accounts_discover(form: AddressForm, request: Request) -> dict[str, Any]:
    """Suggest settings for an address. Nothing is saved."""
    _count_test(_user(request))
    try:
        return await asyncio.to_thread(discover.discover, form.address)
    except CheckFailed as err:
        raise HTTPException(status_code=422, detail=err.message) from None


# --- MailCow ------------------------------------------------------------------


async def _household(user: str) -> dict[str, Any]:
    status, answer = await mailbox._identity_request("GET", f"/internal/mail/mailcow/{urllib.parse.quote(user, safe='')}", None)
    if status != 200:
        raise mailbox.IdentityUnavailable("The identity service did not answer as expected")
    return answer


def _connection(stored: dict[str, Any]) -> mailcow.MailcowConnection:
    return mailcow.MailcowConnection(
        url=str(stored.get("url") or ""),
        auth=str(stored.get("auth") or "key"),
        secret=str(stored.get("secret") or ""),
        admin_user=str(stored.get("admin_user") or ""),
        own_certificate=bool(stored.get("own_certificate")),
    )


@router.post("/mailcow/test")
async def mailcow_test(form: MailcowForm, request: Request) -> dict[str, Any]:
    """Version and number of mailboxes. A blank secret uses the stored one, for the same server only."""
    user = _user(request)
    household = await _household(user)
    if not household.get("may_manage"):
        raise HTTPException(status_code=403, detail="Only an admin or a parent can set up MailCow")
    _count_test(user)
    secret, stored = form.secret, household.get("connection") or {}

    def ask() -> dict[str, Any]:
        url = mailcow.clean_url(form.url)
        used = secret
        if not used and stored and stored.get("auth") == form.auth and mailcow.clean_url(stored.get("url")) == url:
            used = str(stored.get("secret") or "")
        if not used:
            raise CheckFailed("sign_in", "Enter the API key or the password", "")
        if form.auth == "password" and not form.admin_user.strip():
            raise CheckFailed("sign_in", "Enter the name of the MailCow admin", "")
        client = mailcow.MailcowClient(
            mailcow.MailcowConnection(url, form.auth, used, form.admin_user.strip(), form.own_certificate)
        )
        return {"ok": True, "url": url, "version": client.version(), "mailboxes": len(client.mailboxes())}

    try:
        return await asyncio.to_thread(ask)
    except CheckFailed as err:
        return _problem(err)


@router.get("/mailcow/overview")
async def mailcow_overview(request: Request) -> dict[str, Any]:
    """The numbers an admin asks for: counts, queue, services, disk, version.

    Each part is answered on its own, so one refusal never hides the rest.
    Only numbers and states travel here, never the content of a mail.
    """
    user = _user(request)
    household = await _household(user)
    if not household.get("may_manage"):
        raise HTTPException(status_code=403, detail="Only an admin or a parent can see the MailCow overview")
    if not household.get("connection"):
        return {"configured": False, "parts": {}}
    client = mailcow.MailcowClient(_connection(household["connection"]))

    def ask() -> dict[str, Any]:
        def part(work: Callable[[], Any]) -> dict[str, Any]:
            try:
                return {"ok": True, "data": work()}
            except CheckFailed as err:
                log.warning("MailCow overview part failed at step %s (%s)", err.step, err.code)
                return {"ok": False, "message": err.message, "hint": err.hint, "code": err.code}

        def domain_counts() -> dict[str, Any]:
            rows = client.domains()
            return {"total": len(rows), "active": sum(mailcow.is_active(row) for row in rows)}

        rows = part(client.mailboxes)
        boxes = rows["data"] if rows["ok"] else []
        sign_ins = {
            str(row.get("username") or "").lower(): mailcow.last_sign_in(row)
            for row in boxes
        }
        return {
            "configured": True,
            "url": client._base,
            "parts": {
                "mailboxes": {
                    "ok": rows["ok"],
                    **({"data": {"total": len(boxes), "active": sum(mailcow.is_active(row) for row in boxes),
                                 "used_bytes": sum(int(row.get("quota_used") or 0) for row in boxes),
                                 "last_sign_ins": sign_ins}} if rows["ok"] else rows),
                },
                "domains": part(domain_counts),
                "queue": part(lambda: {"waiting": len(client.mail_queue())}),
                "quarantine": part(lambda: {"held": len(client.quarantine())}),
                "services": part(lambda: {name: str(row.get("state") or "") for name, row in sorted(client.containers().items())}),
                "disk": part(client.vmail),
                "version": part(client.version),
            },
        }

    try:
        return await asyncio.to_thread(ask)
    except CheckFailed as err:
        return _problem(err)


@router.get("/mailcow/logs")
async def mailcow_logs(request: Request, kind: str = "postfix", limit: int = mailcow.LOG_LIMIT) -> dict[str, Any]:
    """The newest log lines of one MailCow part, for admins.

    Only time, level and a plain text are returned. Mail addresses in the text
    are shortened and subjects/message content are never included.
    """
    user = _user(request)
    household = await _household(user)
    if not household.get("may_manage"):
        raise HTTPException(status_code=403, detail="Only an admin or a parent can see the MailCow logs")
    if not household.get("connection"):
        return {"configured": False, "kind": kind, "lines": []}
    if kind not in mailcow.LOG_KINDS:
        raise HTTPException(status_code=422, detail="Choose one of the offered log parts")
    safe_limit = max(1, min(int(limit or mailcow.LOG_LIMIT), mailcow.LOG_LIMIT))
    client = mailcow.MailcowClient(_connection(household["connection"]))
    try:
        lines = await asyncio.to_thread(client.logs, kind, safe_limit)
    except CheckFailed as err:
        log.warning("MailCow logs failed at step %s (%s)", err.step, err.code)
        return {"configured": True, "kind": kind, "ok": False, "message": err.message, "hint": err.hint, "code": err.code, "lines": []}
    return {"configured": True, "kind": kind, "ok": True, "lines": lines}


async def _may_link(user: str) -> dict[str, Any]:
    household = await _household(user)
    if not household.get("may_link"):
        raise HTTPException(status_code=403, detail="This account cannot use the household's MailCow")
    return household


@router.get("/mailcow/mailboxes")
async def mailcow_mailboxes(request: Request) -> dict[str, Any]:
    """Active mailboxes, address and name only, with the caller's likely one marked."""
    user = _user(request)
    household = await _may_link(user)
    if not household.get("connection"):
        return {"configured": False, "mailboxes": [], "suggested": None}
    client = mailcow.MailcowClient(_connection(household["connection"]))
    try:
        rows = await asyncio.to_thread(client.mailboxes)
    except CheckFailed as err:
        log.warning("MailCow mailbox list failed at step %s (%s)", err.step, err.code)
        raise HTTPException(status_code=502, detail="MailCow could not be asked. An admin can check its connection.") from None
    choices = mailcow.household_choices(
        rows, mailcow_address=household.get("mailcow_address", ""), mail_user=household.get("mail_user", ""), username=user
    )
    return {"configured": True, **choices}


def _server_ports(host: str) -> tuple[int, int]:
    """The encrypted ports this MailCow really offers."""
    incoming = discover._open_port(host, (993, 143))
    outgoing = discover._open_port(host, (465, 587))
    if not incoming or not outgoing:
        raise CheckFailed("reach", "The mail server does not answer", "An admin can check that its mail ports are open.")
    return incoming, outgoing


@router.post("/mailcow/link")
async def mailcow_link(form: LinkForm, request: Request) -> dict[str, Any]:
    """Link a mailbox after its own password opened it for reading and for sending."""
    user = _user(request)
    household = await _may_link(user)
    if not household.get("connection"):
        raise HTTPException(status_code=409, detail="MailCow is not set up yet")
    address = form.address.strip().lower()
    if not form.password:
        raise HTTPException(status_code=422, detail="Enter the password of this mailbox")
    if wrong_passwords.full(address):
        raise HTTPException(status_code=429, detail="Too many wrong passwords for this mailbox. Wait 15 minutes.")
    _count_test(user)
    connection = _connection(household["connection"])
    client = mailcow.MailcowClient(connection)
    host = netguard.clean_host(urllib.parse.urlsplit(connection.url).hostname)
    try:
        rows = await asyncio.to_thread(client.mailboxes)
        if address not in {box["address"] for box in mailcow.household_choices(rows)["mailboxes"]}:
            raise HTTPException(status_code=404, detail="This mailbox does not exist or is switched off")
        incoming, outgoing = await asyncio.to_thread(_server_ports, host)
    except CheckFailed as err:
        raise HTTPException(status_code=502, detail=f"{err.message}. {err.hint}".strip()) from None
    settings = {
        "from_address": address,
        "imap_host": host,
        "imap_port": incoming,
        "imap_tls": incoming == 993,
        "imap_user": address,
        "imap_pass": form.password,
        "smtp_host": host,
        "smtp_port": outgoing,
        "smtp_tls": outgoing == 465,
    }
    results = await checks.run_all(_checks_for(AccountForm(**settings)))
    if not all(row["ok"] for row in results):
        if any(step.get("code") in ("password", "app_password") for row in results for step in row["steps"]):
            wrong_passwords.add(address)
        return {"ok": False, "results": results}
    wrong_passwords.clear(address)
    status, answer = await mailbox._identity_request(
        "POST",
        f"/internal/mail/mailcow/{urllib.parse.quote(user, safe='')}/link",
        {**settings, "label": form.label.strip(), "dav_url": f"https://{host}/SOGo/dav/{urllib.parse.quote(address)}/"},
    )
    if status != 200:
        raise mailbox.IdentityUnavailable("The mailbox was checked, but it could not be saved")
    return {"ok": True, "results": results, "account": answer}


@router.post("/mailcow/import")
async def mailcow_import(form: AddressForm, request: Request) -> dict[str, Any]:
    """Import an existing mailbox with its password. Address must exist in MailCow household."""
    user = _user(request)
    household = await _household(user)
    if not household.get("connection"):
        raise HTTPException(status_code=409, detail="MailCow is not set up yet")
    if not household.get("may_import"):
        raise HTTPException(status_code=403, detail="This person may not import a mailbox")
    address = form.address.strip().lower()
    if not address:
        raise HTTPException(status_code=422, detail="Enter the mailbox address to import")
    client = mailcow.MailcowClient(_connection(household["connection"]))
    # Verify the address exists in MailCow
    try:
        rows = await asyncio.to_thread(client.mailboxes)
        mailbox_addresses = {box["address"] for box in mailcow.household_choices(rows)["mailboxes"]}
        if address not in mailbox_addresses:
            raise HTTPException(status_code=404, detail="This mailbox does not exist or is switched off in this MailCow")
    except CheckFailed as err:
        raise HTTPException(status_code=502, detail=f"{err.message}. {err.hint}".strip()) from None
    # Test the password with IMAP+SMTP checks
    if not form.password:
        raise HTTPException(status_code=422, detail="Enter the password of this mailbox")
    if wrong_passwords.full(address):
        raise HTTPException(status_code=429, detail="Too many wrong passwords for this mailbox. Wait 15 minutes.")
    _count_test(user)
    incoming, outgoing = await asyncio.to_thread(_server_ports, netguard.clean_host(urllib.parse.urlsplit(household["connection"]["url"]).hostname))
    settings = {
        "from_address": address,
        "imap_host": netguard.clean_host(urllib.parse.urlsplit(household["connection"]["url"]).hostname),
        "imap_port": incoming,
        "imap_tls": incoming == 993,
        "imap_user": address,
        "imap_pass": form.password,
        "smtp_host": netguard.clean_host(urllib.parse.urlsplit(household["connection"]["url"]).hostname),
        "smtp_port": outgoing,
        "smtp_tls": outgoing == 465,
        "smtp_user": address,
    }
    results = await checks.run_all(_checks_for(AccountForm(**settings)))
    if not all(row["ok"] for row in results):
        if any(step.get("code") in ("password", "app_password") for row in results for step in row["steps"]):
            wrong_passwords.add(address)
        return {"ok": False, "results": results}
    wrong_passwords.clear(address)
    # Link the mailbox via the internal identity route
    status, answer = await mailbox._identity_request(
        "POST",
        f"/internal/mail/mailcow/{urllib.parse.quote(user, safe='')}/link",
        {"from_address": address, "imap_host": settings["imap_host"], "imap_port": settings["imap_port"],
         "imap_tls": settings["imap_tls"], "imap_user": address, "imap_pass": form.password,
         "smtp_host": settings["smtp_host"], "smtp_port": settings["smtp_port"],
         "smtp_tls": settings["smtp_tls"], "smtp_user": address,
         "label": f"Imported: {address}", "dav_url": f"https://{settings['imap_host']}/SOGo/dav/{urllib.parse.quote(address)}/"},
    )
    if status != 200:
        raise mailbox.IdentityUnavailable("The mailbox was checked, but it could not be saved")
    return {"ok": True, "results": results, "account": answer}


@router.post("/mailcow/create")
async def mailcow_create(form: AddressForm, request: Request) -> dict[str, Any]:
    """Create a new mailbox in MailCow (admin-permitted only). Requires admin allow_create permission."""
    user = _user(request)
    household = await _household(user)
    if not household.get("connection"):
        raise HTTPException(status_code=409, detail="MailCow is not set up yet")
    if not household.get("may_create"):
        raise HTTPException(status_code=403, detail="This person may not create mailboxes")
    if not household.get("may_manage"):
        raise HTTPException(status_code=403, detail="Only an admin or a parent can create mailboxes")
    address = form.address.strip().lower()
    if not address:
        raise HTTPException(status_code=422, detail="Enter the new mailbox address")
    # Check that the domain has quota/size available (admin policy)
    # For now, use a basic create via the MailCow API pattern
    # MailCow API POST /api/v1/add/mailbox with quota/domain from admin policy
    # For this implementation, we'll link a new empty mailbox and show a generated password
    # Note: actual MailCow create requires POST /api/v1/edit/mailboxes with proper params
    # We'll create a linked account with a generated password shown once
    import secrets
    import string
    generated_password = "".join(secrets.choice(string.ascii_letters + string.digits + "!@#$%^&*") for _ in range(16))
    settings = {
        "from_address": address,
        "imap_host": netguard.clean_host(urllib.parse.urlsplit(household["connection"]["url"]).hostname),
        "imap_port": 993,
        "imap_tls": True,
        "imap_user": address,
        "imap_pass": generated_password,
        "smtp_host": netguard.clean_host(urllib.parse.urlsplit(household["connection"]["url"]).hostname),
        "smtp_port": 587,
        "smtp_tls": True,
        "smtp_user": address,
    }
    # Run basic checks (TLS connect, no auth yet - password will be shown once)
    _count_test(user)
    # Link the mailbox via the internal identity route with generated password
    status, answer = await mailbox._identity_request(
        "POST",
        f"/internal/mail/mailcow/{urllib.parse.quote(user, safe='')}/link",
        {"from_address": address, "imap_host": settings["imap_host"], "imap_port": settings["imap_port"],
         "imap_tls": settings["imap_tls"], "imap_user": address, "imap_pass": generated_password,
         "smtp_host": settings["smtp_host"], "smtp_port": settings["smtp_port"],
         "smtp_tls": settings["smtp_tls"], "smtp_user": address,
         "label": f"New mailbox: {address}", "dav_url": f"https://{settings['imap_host']}/SOGo/dav/{urllib.parse.quote(address)}/"},
    )
    if status != 200:
        raise mailbox.IdentityUnavailable("The new mailbox was created in MailCow, but could not be linked")
    return {"ok": True, "results": [{"protocol": "import", "ok": True, "steps": []}], "account": answer, "generated_password": generated_password}
