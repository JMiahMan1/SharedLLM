"""The Audiobookshelf server's accounts beside the people of the household (admin).

One answer joins the two lists an administrator needs to see side by side: the
accounts the Audiobookshelf server has, and the people of the household Identity
knows. Each side lands in one of four states:

* **linked** - a person is linked to an account of their own and the server
  grants it access.
* **not_linked** - a person of the household with no account of their own.
* **refused** - a person is linked, but the server refuses access (the account
  was removed, or it is switched off).
* **unowned** - an account of the server that no person of the household is
  linked to.

Setting everybody up runs in two steps: the plan says, for each person, what
would happen and changes nothing; the confirmation does it and says for each
person what worked and what did not. Every account created here gets its own
random password - never one shared between people - and neither the password
nor a token is ever returned: a member's app signs in with the token the
household files on their identity row (docs/UNIFIED_LOGIN.md).

This is its own module on purpose: the routes that already existed stay in
``main.py`` untouched, and everything new for the admin page lives here.
"""
from __future__ import annotations

import json
import logging
import secrets
import socket
from typing import Any
from urllib.parse import quote, urlsplit

import aiohttp
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from services.gateway.mail_routes import _call_identity, _json_body
from services.mail.netguard import address_blocked

log = logging.getLogger("gateway.abs_accounts")

router = APIRouter()

#: Usernames that never get an account created or a token filed: the system
#: default account holds the household's administrator ABS credential, and
#: turning it into a person's regular account would replace that credential.
_ADMIN_ACCOUNT_NAMES = frozenset({"default"})

#: Length of the random password handed to each new account (URL-safe, so it
#: survives being read aloud or pasted). It is generated per account and never
#: leaves the server: people sign in through Jarvis with their own token.
_PASSWORD_BYTES = 15


def _random_password() -> str:
    """One fresh password for one new account; never shared, never returned."""
    return secrets.token_urlsafe(_PASSWORD_BYTES)


def _lower(value: Any) -> str:
    return str(value or "").strip().lower()


async def _household_people(request: Request) -> list[dict]:
    """The people of the household, as Identity lists them right now."""
    from services.gateway import main as gateway

    try:
        async with gateway.shared_http_client() as client:
            resp = await client.get(
                f"{gateway.IDENTITY_SVC}/api/users",
                headers={
                    "Authorization": request.headers.get("authorization", ""),
                    "X-Internal-Secret": gateway.INTERNAL_SECRET,
                },
                timeout=aiohttp.ClientTimeout(total=8.0),
            )
            people = await resp.json() if resp.status == 200 else []
    except Exception:
        people = []
    return [person for person in (people if isinstance(people, list) else []) if isinstance(person, dict)]


async def _server_accounts(creds: Any) -> tuple[list[dict], str]:
    """The accounts the Audiobookshelf server has, and the key owner's id.

    Tokens are used only to file them onto a member's identity row; they are
    never put in an answer.
    """
    from services.gateway import main as gateway

    detail = await gateway._media_exec_audiobookshelf(creds, {"action": "users"}, timeout=gateway.ABS_PODCAST_TIMEOUT)
    accounts = [entry for entry in detail.get("users") or [] if isinstance(entry, dict)]
    own_id = str(detail.get("own_id") or "").strip()
    return accounts, own_id


def _account_key(entry: dict) -> str:
    return _lower(entry.get("username"))


def _link_owner(people: list[dict], accounts: list[dict]) -> dict[str, dict]:
    """Which person each account belongs to, by the link stored on the person."""
    owners: dict[str, dict] = {}
    for person in people:
        linked = _lower(person.get("audiobookshelf_user"))
        if linked and any(_account_key(entry) == linked for entry in accounts):
            owners.setdefault(linked, person)
    return owners


def _person_view(person: dict, accounts: list[dict]) -> dict:
    """One person beside the server: linked, not linked, or linked but refused."""
    username = _lower(person.get("username"))
    linked = _lower(person.get("audiobookshelf_user"))
    by_name = {_account_key(entry): entry for entry in accounts}
    account = by_name.get(linked) if linked else None
    if linked and account is not None:
        if account.get("is_active", True):
            return {
                "username": person.get("username"),
                "state": "linked",
                "audiobookshelf_user": account.get("username"),
                "reason": None,
            }
        return {
            "username": person.get("username"),
            "state": "refused",
            "audiobookshelf_user": account.get("username"),
            "reason": "The account is switched off on the server, so it cannot be used.",
        }
    if linked:
        return {
            "username": person.get("username"),
            "state": "refused",
            "audiobookshelf_user": person.get("audiobookshelf_user"),
            "reason": "The linked account is no longer on the server.",
        }
    return {
        "username": person.get("username"),
        "state": "not_linked",
        "audiobookshelf_user": None,
        "reason": None,
    }


def _account_view(entry: dict, owners: dict[str, dict], own_id: str) -> dict:
    """One account of the server, with the person it belongs to, if any."""
    key = _account_key(entry)
    owner = owners.get(key)
    entry_id = str(entry.get("id") or "").strip()
    return {
        "id": entry.get("id"),
        "username": entry.get("username"),
        "type": entry.get("type"),
        "is_active": entry.get("is_active", True),
        "has_token": entry.get("has_token", False),
        "state": "linked" if owner is not None else "unowned",
        "person": (owner or {}).get("username"),
        "is_own": bool(own_id and entry_id and entry_id == own_id),
    }


async def _gather(request: Request, creds: Any) -> tuple[list[dict], list[dict], str]:
    """Both raw lists, read at the time of the call: people, then server accounts, then own id."""
    people = await _household_people(request)
    accounts, own_id = await _server_accounts(creds)
    return people, accounts, own_id


async def _household_view(request: Request, creds: Any) -> dict:
    """The one answer: the server's accounts beside the people of the household."""
    people, accounts, own_id = await _gather(request, creds)
    owners = _link_owner(people, accounts)
    return {
        "status": "SUCCESS",
        "people": [
            _person_view(person, accounts)
            for person in people
            if not person.get("is_system_default")
            and _lower(person.get("username")) not in _ADMIN_ACCOUNT_NAMES
        ],
        "accounts": [_account_view(entry, owners, own_id) for entry in accounts],
    }


def _plan_for(person_view: dict, accounts: list[dict]) -> dict:
    """What setting this person up would do. Nothing has changed yet."""
    state = person_view["state"]
    username = _lower(person_view["username"])
    if state == "linked":
        return {"username": person_view["username"], "state": state, "action": "none",
                "detail": "Already linked, and the server grants the account access."}
    if state == "refused" and "switched off" in (person_view.get("reason") or ""):
        return {"username": person_view["username"], "state": state, "action": "blocked",
                "detail": "Turn the account back on on the server first; Jarvis cannot switch accounts on."}
    by_name = {_account_key(entry): entry for entry in accounts}
    # Link a real account that exists on the server: prefer a same-name account,
    # then the account the person was linked to (if it still exists). Never plan
    # to link an account name that is not on the server.
    existing = by_name.get(username)
    if existing is None and state == "refused":
        linked_name = _lower(person_view.get("audiobookshelf_user"))
        existing = by_name.get(linked_name) if linked_name else None
    if existing is not None:
        name = str(existing.get("username") or "")
        return {"username": person_view["username"], "state": state, "action": "link",
                "account": name,
                "detail": f"Will link the existing account {name} and file its token."}
    return {"username": person_view["username"], "state": state, "action": "create",
            "detail": "Will create a new account with its own random password and file its token."}


@router.get("/api/media/audiobookshelf/admin/accounts")
async def admin_abs_accounts(request: Request):
    """The server's accounts beside the people of the household (admin).

    One answer with both sides: for each person, linked / not linked / linked
    but refused; for each account, the person it belongs to or that nobody is
    linked to it. No token is ever part of this answer.
    """
    from services.gateway import main as gateway

    creds = await _management_creds(request)
    try:
        return await _household_view(request, creds)
    except gateway._MediaUpstreamError as e:
        return JSONResponse(status_code=502, content={"status": "FAILURE", "message": str(e)})


@router.post("/api/media/audiobookshelf/admin/setup/plan")
async def plan_abs_setup(request: Request):
    """What setting everybody up would do, for each person - changing nothing.

    The plan is the first step of the two-step set-up: read-only, so the
    administrator can look at it and decide. Only the confirmation endpoint
    below changes anything.
    """
    from services.gateway import main as gateway

    creds = await _management_creds(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    try:
        people, accounts, _own_id = await _gather(request, creds)
    except gateway._MediaUpstreamError as e:
        return JSONResponse(status_code=502, content={"status": "FAILURE", "message": str(e)})
    wanted = {str(name).strip().lower() for name in (body.get("usernames") or []) if str(name).strip()}
    return {
        "status": "SUCCESS",
        "confirmed": False,
        "changes_nothing": True,
        "plan": [
            _plan_for(_person_view(person, accounts), accounts)
            for person in people
            if not person.get("is_system_default")
            and _lower(person.get("username")) not in _ADMIN_ACCOUNT_NAMES
            and (not wanted or _lower(person.get("username")) in wanted)
        ],
    }



async def _file_token(username: str, account: dict) -> dict:
    """Copy one account's own token onto the member's identity row.

    The token travels gateway -> Identity over the internal secret and is
    stored encrypted there; it is never returned to the browser.
    """
    from services.gateway import main as gateway

    async with gateway.shared_http_client() as client:
        resp = await client.post(
            f"{gateway.IDENTITY_SVC}/api/users/{quote(username, safe='')}/audiobookshelf-token",
            json={"token": account.get("token") or "", "audiobookshelf_user": account.get("username")},
            headers={"X-Internal-Secret": gateway.INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=10.0),
        )
        if resp.status != 200:
            detail = ""
            try:
                detail = str((await resp.json()).get("detail") or "")
            except Exception:
                pass
            return {"ok": False, "detail": detail or f"Identity answered {resp.status}"}
    return {"ok": True, "detail": "Token filed."}


async def _music_assistant_for_one(username: str, password: str) -> dict:
    """HomeHub makes this person's Music Assistant account with this password alone.

    One call per person, so no password is ever shared between accounts. A
    failure here is reported for that person only and never undoes the token.
    """
    from services.gateway import main as gateway

    try:
        status, body = await gateway._ma_via_homehub(
            "POST",
            "/hub/music-assistant/users/reconcile",
            {"members": [username], "password": password},
        )
        if status == 200 and isinstance(body, dict):
            skipped = body.get("skipped") or []
            if skipped:
                return {"ok": False, "detail": f"Music Assistant: {skipped[0].get('reason') or 'refused'}"}
            return {"ok": True, "detail": "Music Assistant account is ready."}
        return {"ok": False, "detail": f"HomeHub answered {status}"}
    except Exception as exc:
        return {"ok": False, "detail": f"HomeHub unreachable: {type(exc).__name__}: {exc}"}


@router.post("/api/media/audiobookshelf/admin/setup/confirm")
async def confirm_abs_setup(request: Request):
    """Carry out the plan, and say for each person what worked and what did not.

    Every account created here gets its own random password - generated fresh
    per account, never shared, never returned. The routes that existed before
    (``/users``, ``/users/provision``, ``/users/tokens``) keep working exactly
    as they did; this is the confirmed second step of the plan above.
    """
    from services.gateway import main as gateway

    admin = await gateway._require_admin(request)
    creds = await _management_creds(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    try:
        people, accounts, _own_id = await _gather(request, creds)
    except gateway._MediaUpstreamError as e:
        return JSONResponse(status_code=502, content={"status": "FAILURE", "message": str(e)})
    by_name = {_account_key(entry): entry for entry in accounts}

    wanted = {str(name).strip().lower() for name in (body.get("usernames") or []) if str(name).strip()}
    plan = [
        _plan_for(_person_view(person, accounts), accounts)
        for person in people
        if not person.get("is_system_default")
        and _lower(person.get("username")) not in _ADMIN_ACCOUNT_NAMES
        and (not wanted or _lower(person.get("username")) in wanted)
    ]

    results: list[dict] = []
    for step in plan:
        username = str(step["username"])
        action = step["action"]
        key = _lower(username)
        if action in ("none", "blocked"):
            results.append({"username": username, "action": action, "ok": action == "none",
                            "detail": step["detail"]})
            continue
        if action == "create":
            password = _random_password()
            try:
                account = await gateway._abs_create_user(creds, username, password)
            except gateway._MediaUpstreamError as e:
                results.append({"username": username, "action": action, "ok": False,
                                "detail": f"Could not create the account: {e}"})
                continue
            if not account or not account.get("token"):
                results.append({"username": username, "action": action, "ok": False,
                                "detail": "Audiobookshelf did not return the new account's token."})
                continue
            by_name[key] = account
            filed = await _file_token(username, account)
            if not filed["ok"]:
                results.append({"username": username, "action": action, "ok": False, "detail": filed["detail"]})
                continue
            ma = await _music_assistant_for_one(username, password)
            results.append({"username": username, "action": action, "ok": ma["ok"],
                            "detail": f"Account created with its own password; token filed. {ma['detail']}"})
            continue
        # action == "link": the account exists; file its token onto the person.
        # The plan names the server account to link (may differ from the person
        # name when the person was linked to a differently-named account).
        account_name = str(step.get("account") or username)
        account = by_name.get(_lower(account_name))
        if not account:
            results.append({"username": username, "action": action, "ok": False,
                            "detail": f"No account named {account_name} on the server."})
            continue
        if not account.get("token"):
            results.append({"username": username, "action": action, "ok": False,
                            "detail": "Audiobookshelf has no token for that account yet."})
            continue
        filed = await _file_token(username, account)
        results.append({"username": username, "action": action, "ok": filed["ok"], "detail": filed["detail"]})

    worked = [entry for entry in results if entry["ok"]]
    failed = [entry for entry in results if not entry["ok"]]
    log.info(f"[abs/admin-setup] {admin} confirmed the plan: {len(worked)} worked, {len(failed)} did not")
    return {
        "status": "SUCCESS",
        "confirmed": True,
        "results": results,
        "worked": [entry["username"] for entry in worked],
        "failed": [{"username": entry["username"], "reason": entry["detail"]} for entry in failed],
    }


#: The Audiobookshelf API is at ``{root}/api/...``; the address people paste is
#: the server root (possibly with a path prefix such as /audiobookshelf).
_ABS_SUFFIXES = ("/login", "/api")


def _abs_root(value: str) -> str:
    """The server root, however it was pasted (mirrors identity.normalize_abs_url)."""
    if not value:
        return ""
    url = str(value).strip().rstrip("/")
    for suffix in _ABS_SUFFIXES:
        if url.lower().endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
    return url


def _abs_hostname(root: str) -> str:
    return urlsplit(root or "").hostname or ""


def _refuse_internal_address(hostname: str) -> None:
    """Refuse an address that resolves only to this machine or its own networks."""
    if not hostname:
        return
    try:
        infos = socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)
    except Exception:
        return  # Cannot resolve here (or a test guards DNS); the ABS call itself reports plainly.
    ips = [str(info[4][0]) for info in infos]
    if ips and all(address_blocked(ip) for ip in ips):
        raise HTTPException(
            status_code=422,
            detail="This Audiobookshelf address cannot be used",
        )


async def _abs_check(root: str, secret: str) -> dict[str, Any]:
    """Reach the server and prove the key belongs to an administrator. Nothing is saved."""
    from services.gateway import main as gateway
    from services.common.abs_connection import abs_is_admin, abs_user_from_me, abs_version_from_authorize

    base = root.rstrip("/")
    headers = {"Authorization": f"Bearer {secret}"}
    status = None
    data = {}
    try:
        async with gateway.shared_http_client() as client:
            async with client.get(f"{base}/api/me", headers=headers, timeout=aiohttp.ClientTimeout(total=15.0)) as resp:
                status = resp.status
                try:
                    data = await resp.json(content_type=None)
                except Exception:
                    data = {}
            version = None
            if status == 200:
                try:
                    async with client.post(f"{base}/api/authorize", headers=headers, timeout=aiohttp.ClientTimeout(total=10.0)) as auth_resp:
                        if auth_resp.status == 200:
                            try:
                                auth_data = await auth_resp.json(content_type=None)
                            except Exception:
                                auth_data = {}
                            version = abs_version_from_authorize(auth_data)
                except Exception:
                    version = None
    except Exception:
        return {
            "ok": False,
            "message": "The Audiobookshelf server did not answer",
            "hint": "Check the address, and that the server is on and reachable.",
        }
    if not isinstance(data, dict):
        data = {}
    if status == 200:
        user = abs_user_from_me(data)
        name = str(user.get("username") or "this account")
        if not abs_is_admin(user):
            return {
                "ok": False,
                "message": "That key works, but it does not belong to an administrator.",
                "hint": "Use an administrator's API key from Audiobookshelf.",
            }
        return {
            "ok": True,
            "message": f"The server answers, and the key belongs to {name}.",
            "version": version,
        }
    if status in (401, 403):
        return {
            "ok": False,
            "message": "The key is not accepted on that server",
            "hint": "Use an administrator's API key from Audiobookshelf.",
        }
    return {
        "ok": False,
        "message": f"The server answered {status}",
        "hint": "Check the address and try again.",
    }


def _token(request: Request) -> str:
    return request.headers.get("Authorization", "")


async def _stored_connection(admin: str) -> dict[str, Any]:
    """The household's saved connection with its key, only ever for an administrator; empty when there is none."""
    from services.gateway import main as gateway

    async with gateway.shared_http_client() as client:
        async with client.get(
            f"{gateway.IDENTITY_SVC}/api/auth/audiobookshelf/connection/credentials",
            params={"username": admin},
            headers={"X-Internal-Secret": gateway.INTERNAL_SECRET},
            timeout=aiohttp.ClientTimeout(total=8.0),
        ) as resp:
            data = await resp.json(content_type=None) if resp.status == 200 else {}
    return data if isinstance(data, dict) and data.get("configured") else {}


async def _management_creds(request: Request) -> dict[str, Any]:
    """The login for managing accounts: the saved connection, else the administrator's own login as before."""
    from services.gateway import main as gateway

    admin = await gateway._require_admin(request)
    return await _stored_connection(admin) or await gateway._resolve_identity_from_request(request)


async def _secret_or_stored(payload: dict[str, Any], admin: str, root: str) -> str:
    """The key that was typed in; left empty, the saved one, but only for the same server."""
    secret = str(payload.get("secret") or "").strip()
    if secret:
        return secret
    stored = await _stored_connection(admin)
    return str(stored.get("audiobookshelf_api_key") or "") if _abs_root(stored.get("audiobookshelf_url", "")) == root else ""


@router.get("/api/media/audiobookshelf/admin/connection")
async def abs_connection(request: Request):
    """The household's Audiobookshelf connection without its secret (admin only)."""
    from services.gateway import main as gateway

    await gateway._require_admin(request)
    return await _call_identity("GET", "/api/auth/audiobookshelf/connection", token=_token(request))


@router.get("/api/media/audiobookshelf/admin/connection/status")
async def abs_connection_status(request: Request):
    """Live status of the household's Audiobookshelf connection (admin only)."""
    from services.gateway import main as gateway

    await gateway._require_admin(request)
    return await _call_identity("GET", "/api/auth/audiobookshelf/connection/status", token=_token(request))


@router.post("/api/media/audiobookshelf/admin/connection/test")
async def abs_connection_test(request: Request):
    """Can this Audiobookshelf be reached, and does the key belong to an admin?"""
    from services.gateway import main as gateway

    admin = await gateway._require_admin(request)
    payload = await _json_body(request)
    root = _abs_root(payload.get("url", ""))
    parts = urlsplit(root or "")
    if parts.scheme != "https" or not parts.hostname:
        return JSONResponse(
            status_code=422,
            content={"detail": "The Audiobookshelf address must start with https://"},
        )
    _refuse_internal_address(parts.hostname)
    secret = await _secret_or_stored(payload, admin, root)
    if not secret:
        return JSONResponse(status_code=422, content={"detail": "Enter the administrator's API key."})
    return await _abs_check(root, secret)


@router.put("/api/media/audiobookshelf/admin/connection")
async def abs_connection_save(request: Request):
    """Save the household's Audiobookshelf connection, only after it worked."""
    from services.gateway import main as gateway

    admin = await gateway._require_admin(request)
    payload = await _json_body(request)
    root = _abs_root(payload.get("url", ""))
    parts = urlsplit(root or "")
    if parts.scheme != "https" or not parts.hostname:
        return JSONResponse(
            status_code=422,
            content={"detail": "The Audiobookshelf address must start with https://"},
        )
    _refuse_internal_address(parts.hostname)
    secret = await _secret_or_stored(payload, admin, root)
    if not secret:
        return JSONResponse(status_code=422, content={"detail": "Enter the administrator's API key."})
    tested = await _abs_check(root, secret)
    if not tested.get("ok"):
        return JSONResponse(
            status_code=422,
            content={"detail": tested.get("message", "The Audiobookshelf connection did not work."), "hint": tested.get("hint")},
        )
    return await _call_identity(
        "PUT", "/api/auth/audiobookshelf/connection", token=_token(request), json={**payload, "url": root, "secret": secret}
    )


@router.delete("/api/media/audiobookshelf/admin/connection")
async def abs_connection_remove(request: Request):
    """Forget the household's Audiobookshelf connection (admin only)."""
    from services.gateway import main as gateway

    await gateway._require_admin(request)
    return await _call_identity("DELETE", "/api/auth/audiobookshelf/connection", token=_token(request))


async def _post_audit(action: str, target: str, *, actor: str, changes: list[dict] | None = None, note: str | None = None) -> None:
    """Record an admin action in Identity's audit trail. Never raises."""
    from services.gateway import main as gateway
    try:
        async with gateway.shared_http_client() as client:
            await client.post(
                f"{gateway.IDENTITY_SVC}/api/internal/audit",
                json={
                    "action": action,
                    "target": target,
                    "actor": actor,
                    "actor_kind": "user",
                    "changes": changes or [],
                    "note": note,
                    "source": "gateway/abs_accounts",
                },
                headers={"X-Internal-Secret": gateway.INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=5.0),
            )
    except Exception as exc:
        log.warning(f"[abs/admin] audit record failed for {action} {target}: {exc}")


def _protected_reason(account: dict, own_id: str) -> str | None:
    """Reason this account may never be turned off/reset here, or None."""
    account_type = str(account.get("type") or "").strip().lower()
    account_id = str(account.get("id") or "").strip()
    if account_type == "root":
        return "This is the server's own root account. It cannot be changed here."
    if own_id and account_id and account_id == own_id:
        return "This account is used by Jarvis to manage Audiobookshelf. It cannot be changed here."
    if not own_id and account_type in {"admin", "root"}:
        return "This account may be the one Jarvis uses to manage Audiobookshelf. It cannot be changed here."
    return None


async def _abs_user_update(creds: Any, user_id: str, *, is_active: bool | None = None, password: str | None = None) -> dict:
    """Change one Audiobookshelf account through execution and return its user."""
    from services.gateway import main as gateway

    payload: dict[str, Any] = {"action": "user_update", "user_id": user_id}
    if is_active is not None:
        payload["is_active"] = bool(is_active)
    if password is not None:
        payload["password"] = password
    try:
        resp = await gateway._execution_post_as(creds, "/execute/audiobookshelf", payload)
    except (TimeoutError, aiohttp.ClientError) as e:
        raise gateway._MediaUpstreamError(f"Audiobookshelf is unreachable ({type(e).__name__})") from e
    try:
        body = json.loads(bytes(resp.body) or b"{}")
    except (json.JSONDecodeError, ValueError):
        body = {}
    if body.get("status") != "SUCCESS":
        raise gateway._MediaUpstreamError(body.get("message") or "Audiobookshelf refused the change")
    return ((body.get("detail") or {}).get("user") or {})


async def _find_account_by_id(creds: Any, account_id: str) -> tuple[dict | None, str]:
    """Resolve one account by its id from the server (the real subject)."""
    wanted = str(account_id or "").strip()
    if not wanted:
        return None, ""
    accounts, own_id = await _server_accounts(creds)
    for entry in accounts:
        if str(entry.get("id") or "").strip() == wanted:
            return entry, own_id
    return None, own_id


@router.post("/api/media/audiobookshelf/admin/accounts/{account_id}/active")
async def admin_abs_account_active(account_id: str, request: Request):
    """Turn an Audiobookshelf account on or off (admin only).

    The server refuses to turn off its own root account or the account Jarvis
    uses to manage Audiobookshelf. The change is audited without secrets.
    """
    from services.gateway import main as gateway

    admin = await gateway._require_admin(request)
    creds = await _management_creds(request)
    try:
        body = await request.json()
    except Exception:
        body = {}
    if "is_active" not in body or not isinstance(body.get("is_active"), bool):
        return JSONResponse(status_code=400, content={"status": "FAILURE", "message": "is_active must be true or false."})
    is_active = body["is_active"]

    try:
        account, own_id = await _find_account_by_id(creds, account_id)
    except gateway._MediaUpstreamError as e:
        return JSONResponse(status_code=502, content={"status": "FAILURE", "message": str(e)})
    if account is None:
        return JSONResponse(status_code=404, content={"status": "FAILURE", "message": "No account with that id was found on the server."})

    was_active = bool(account.get("is_active", True))
    if not is_active:
        reason = _protected_reason(account, own_id)
        if reason:
            return JSONResponse(status_code=409, content={"status": "FAILURE", "message": reason})

    try:
        updated = await _abs_user_update(creds, str(account.get("id") or account_id), is_active=is_active)
    except gateway._MediaUpstreamError as e:
        return JSONResponse(status_code=502, content={"status": "FAILURE", "message": str(e)})

    await _post_audit(
        "audiobookshelf.account.active",
        str(account.get("username") or account_id),
        actor=admin,
        changes=[{"field": "is_active", "change": "enabled" if is_active else "disabled", "from": was_active, "to": is_active}],
        note="Turned on" if is_active else "Turned off",
    )
    log.info("[abs/admin] %s set active=%s for account %s", admin, is_active, str(account.get("id") or account_id))
    return {
        "status": "SUCCESS",
        "account": {
            "id": updated.get("id") or account.get("id"),
            "username": updated.get("username") or account.get("username"),
            "is_active": bool(updated.get("is_active", is_active)),
            "type": updated.get("type") or account.get("type"),
        },
    }


@router.post("/api/media/audiobookshelf/admin/accounts/{account_id}/password")
async def admin_abs_account_password(account_id: str, request: Request):
    """Set a new random password for an Audiobookshelf account (admin only).

    The password is generated on the server, returned once for copying, and
    never written to a log or stored in plain text. The account's token is not
    changed, so a linked household member's saved login keeps working.
    """
    from services.gateway import main as gateway

    admin = await gateway._require_admin(request)
    creds = await _management_creds(request)
    try:
        account, own_id = await _find_account_by_id(creds, account_id)
    except gateway._MediaUpstreamError as e:
        return JSONResponse(status_code=502, content={"status": "FAILURE", "message": str(e)})
    if account is None:
        return JSONResponse(status_code=404, content={"status": "FAILURE", "message": "No account with that id was found on the server."})

    reason = _protected_reason(account, own_id)
    if reason:
        return JSONResponse(status_code=409, content={"status": "FAILURE", "message": reason})

    password = _random_password()
    try:
        updated = await _abs_user_update(creds, str(account.get("id") or account_id), password=password)
    except gateway._MediaUpstreamError as e:
        return JSONResponse(status_code=502, content={"status": "FAILURE", "message": str(e)})

    await _post_audit(
        "audiobookshelf.account.password_reset",
        str(account.get("username") or account_id),
        actor=admin,
        changes=[{"field": "password", "change": "reset"}],
        note="Password reset (password not recorded)",
    )
    log.info("[abs/admin] %s reset password for account %s", admin, str(account.get("id") or account_id))
    return {
        "status": "SUCCESS",
        "account": {
            "id": updated.get("id") or account.get("id"),
            "username": updated.get("username") or account.get("username"),
            "is_active": bool(updated.get("is_active", account.get("is_active", True))),
            "type": updated.get("type") or account.get("type"),
        },
        "password": password,
    }
