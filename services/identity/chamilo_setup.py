"""The household's Chamilo LMS connection, saved once by an administrator.

One connection for the whole household. Its address and the admin's API key are
encrypted in the settings table, masked like every other secret there, and never
sent back to a browser. The connection is only saved after the address answers
and the key belongs to an administrator on that server (checked against the
server itself, in the gateway). A saved connection that no longer answers shows
its last known state plainly. Every change is audited without the secret.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlmodel import Session, select

from services.identity.crypto import decrypt, encrypt
from services.identity.main import normalize_abs_url
from services.identity.models import GlobalSetting, User

URL_KEY = "chamilo_url"
AUTH_KEY = "chamilo_auth"
USER_KEY = "chamilo_admin_user"
SECRET_KEY = "chamilo_secret_enc"
KEYS = (URL_KEY, AUTH_KEY, USER_KEY, SECRET_KEY)


class ChamiloConnectionWrite(BaseModel):
    """What the admin page saves. A blank secret keeps the one that is stored."""

    url: str = Field(max_length=300)
    auth: str = Field(default="api_key", pattern="^(api_key|password)$")
    admin_user: str = Field(default="", max_length=200)
    secret: str = Field(default="", max_length=500)


def _read(session: Session) -> dict[str, str]:
    rows = session.exec(select(GlobalSetting).where(GlobalSetting.key.in_(KEYS))).all()  # type: ignore[attr-defined]
    return {row.key: row.value or "" for row in rows}


def stored_connection(session: Session) -> dict[str, Any] | None:
    """The saved connection with its secret in the clear, or None."""
    values = _read(session)
    if not values.get(URL_KEY) or not values.get(SECRET_KEY):
        return None
    return {
        "url": values[URL_KEY],
        "auth": values.get(AUTH_KEY) or "api_key",
        "admin_user": values.get(USER_KEY, ""),
        "secret": decrypt(values[SECRET_KEY]),
    }


def _public(session: Session) -> dict[str, Any]:
    """What a browser may see: everything but the secret."""
    values = _read(session)
    return {
        "configured": bool(values.get(URL_KEY) and values.get(SECRET_KEY)),
        "url": values.get(URL_KEY, ""),
        "auth": values.get(AUTH_KEY) or "api_key",
        "admin_user": values.get(USER_KEY, ""),
        "has_secret": bool(values.get(SECRET_KEY)),
    }


def _manager(user: User) -> None:
    if (getattr(user, "account_scope", "family") or "family") != "family" or not (
        user.is_admin or user.family_role in {"father", "mother"}
    ):
        raise HTTPException(status_code=403, detail="Only a household administrator can set up the Chamilo LMS connection")


def build_router(
    get_session: Callable[..., Any],
    require_api_key: Callable[..., Any],
    require_internal: Callable[..., Any],
    audit: Callable[..., None],
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/auth/chamilo/connection")
    def read_connection(session: Session = Depends(get_session), user: User = Depends(require_api_key)) -> dict[str, Any]:
        _manager(user)
        return _public(session)

    @router.put("/api/auth/chamilo/connection")
    def save_connection(
        body: ChamiloConnectionWrite, request: Request, session: Session = Depends(get_session), user: User = Depends(require_api_key)
    ) -> dict[str, Any]:
        _manager(user)
        root = normalize_abs_url(body.url.strip())
        parts = urlsplit(root or "")
        if parts.scheme != "https" or not parts.hostname:
            raise HTTPException(status_code=422, detail="The Chamilo address must start with https://")
        before = _read(session)
        if body.auth == "password" and not body.admin_user.strip():
            raise HTTPException(status_code=422, detail="Enter the administrator's name")
        secret = body.secret.strip() if body.auth == "api_key" else body.secret
        if secret:
            sealed = encrypt(secret)
        elif before.get(SECRET_KEY) and _same_server(before.get(URL_KEY, ""), root) and before.get(AUTH_KEY, "api_key") == body.auth:
            sealed = before[SECRET_KEY]
        else:
            raise HTTPException(status_code=422, detail="Enter the administrator's API key or password")
        values = {
            URL_KEY: root,
            AUTH_KEY: body.auth,
            USER_KEY: body.admin_user.strip() if body.auth == "password" else "",
            SECRET_KEY: sealed,
        }
        for key, value in values.items():
            row = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first() or GlobalSetting(key=key, value=value)
            row.value = value
            session.add(row)
        session.commit()
        def _values_match(a: str, b: str, k: str) -> bool:
            """Return True if two stored values match, handling Fernet non-determinism for SECRET_KEY."""
            if k == "SECRET_KEY":
                return decrypt(a) == decrypt(b)
            return a == b

        audit(
            request, session, "chamilo.connection.save", "chamilo", actor=user,
            changes=[{"field": key, "change": "changed"} for key in KEYS if not _values_match(before.get(key, ""), values.get(key, ""), key)],
        )
        return _public(session)

    @router.delete("/api/auth/chamilo/connection")
    def remove_connection(request: Request, session: Session = Depends(get_session), user: User = Depends(require_api_key)) -> dict[str, Any]:
        _manager(user)
        for row in session.exec(select(GlobalSetting).where(GlobalSetting.key.in_(KEYS))).all():  # type: ignore[attr-defined]
            session.delete(row)
        session.commit()
        audit(request, session, "chamilo.connection.remove", "chamilo", actor=user, before={}, after={})
        return _public(session)

    @router.get("/api/auth/chamilo/connection/status")
    async def connection_status(session: Session = Depends(get_session), user: User = Depends(require_api_key)) -> dict[str, Any]:
        _manager(user)
        conn = stored_connection(session)
        if not conn:
            return {"configured": False, "ok": False, "message": "Chamilo is not connected yet."}
        import aiohttp
        base = str(conn["url"]).rstrip("/")
        headers = {"Authorization": f"Bearer {conn['secret']}"}
        try:
            async with aiohttp.ClientSession() as client:
                async with client.get(f"{base}/api/users/me", headers=headers, timeout=aiohttp.ClientTimeout(total=10.0)) as resp:
                    status = resp.status
                    try:
                        data = await resp.json(content_type=None)
                    except Exception:
                        data = {}
                if status == 200:
                    if isinstance(data, dict):
                        is_admin = data.get("is_admin") is True or data.get("role") in ("admin", "teacher", "teacher-manager", "course-manager")
                    else:
                        is_admin = False
                    if not is_admin:
                        return {"configured": True, "ok": False, "message": "The saved key no longer belongs to an administrator.", "url": conn["url"]}
                    return {"configured": True, "ok": True, "message": "The server answers.", "url": conn["url"]}
                if status in (401, 403):
                    return {"configured": True, "ok": False, "message": "The saved key is not accepted on that server.", "url": conn["url"]}
                return {"configured": True, "ok": False, "message": f"The server answered {status}.", "url": conn["url"]}
        except TimeoutError:
            return {"configured": True, "ok": False, "message": "The Chamilo server did not answer within the timeout.", "url": conn["url"]}
        except Exception:
            return {"configured": True, "ok": False, "message": "The Chamilo server did not answer.", "url": conn["url"]}

    @router.get("/internal/chamilo/connection/credentials")
    def connection_credentials(username: str, session: Session = Depends(get_session), _: None = Depends(require_internal)) -> dict[str, Any]:
        """The connection, and what the gateway must know about this person."""
        user = session.exec(select(User).where(User.username == username.strip().lower())).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        _manager(user)
        conn = stored_connection(session)
        if not conn:
            return {"configured": False}
        return {
            "configured": True,
            "chamilo_url": conn.get("url", ""),
            "chamilo_user": conn.get("admin_user", ""),
            "chamilo_pass": "",
            "chamilo_api_key": conn.get("secret", ""),
        }

    return router


def _same_server(one: str, other: str) -> bool:
    """Check if two URLs point to the same server (hostname + port)."""
    parts_one = urlsplit(one)
    parts_two = urlsplit(other)
    return (parts_one.hostname or "").lower() == (parts_two.hostname or "").lower() and (
        parts_one.port or 443
    ) == (parts_two.port or 443)
