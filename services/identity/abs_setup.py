"""The household's Audiobookshelf connection, saved once by an administrator.

One connection for the whole household. Its address and the admin's API key are
encrypted in the settings table, masked like every other secret there, and never
sent back to a browser. The connection is only saved after the address answers
and the key belongs to an administrator on that server (checked against the
server itself, in the gateway). A saved connection that no longer answers shows
its last known state plainly. Every change is audited without the key.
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

URL_KEY = "abs_url"
AUTH_KEY = "abs_auth"
USER_KEY = "abs_admin_user"
SECRET_KEY = "abs_secret_enc"
KEYS = (URL_KEY, AUTH_KEY, USER_KEY, SECRET_KEY)


class AbsConnectionWrite(BaseModel):
    """What the admin page saves. A blank secret keeps the one that is stored."""

    url: str = Field(max_length=300)
    auth: str = Field(default="api_key", pattern="^api_key$")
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
        raise HTTPException(status_code=403, detail="Only a household administrator can set up the Audiobookshelf connection")


def build_router(
    get_session: Callable[..., Any],
    require_api_key: Callable[..., Any],
    require_internal: Callable[..., Any],
    audit: Callable[..., None],
) -> APIRouter:
    router = APIRouter()

    @router.get("/api/auth/audiobookshelf/connection")
    def read_connection(session: Session = Depends(get_session), user: User = Depends(require_api_key)) -> dict[str, Any]:
        _manager(user)
        return _public(session)

    @router.put("/api/auth/audiobookshelf/connection")
    def save_connection(
        body: AbsConnectionWrite, request: Request, session: Session = Depends(get_session), user: User = Depends(require_api_key)
    ) -> dict[str, Any]:
        _manager(user)
        root = normalize_abs_url(body.url.strip())
        parts = urlsplit(root or "")
        if parts.scheme != "https" or not parts.hostname:
            raise HTTPException(status_code=422, detail="The Audiobookshelf address must start with https://")
        before = _read(session)
        secret = body.secret.strip()
        if secret:
            sealed = encrypt(secret)
        elif before.get(SECRET_KEY) and before.get(URL_KEY, "") == root:
            sealed = before[SECRET_KEY]
        else:
            raise HTTPException(status_code=422, detail="Enter the administrator's API key")
        values = {
            URL_KEY: root,
            AUTH_KEY: "api_key",
            USER_KEY: "",
            SECRET_KEY: sealed,
        }
        for key, value in values.items():
            row = session.exec(select(GlobalSetting).where(GlobalSetting.key == key)).first() or GlobalSetting(key=key, value=value)
            row.value = value
            session.add(row)
        session.commit()
        audit(
            request, session, "audiobookshelf.connection.save", "audiobookshelf", actor=user,
            changes=[{"field": key, "change": "changed"} for key in KEYS if before.get(key, "") != values[key]],
        )
        return _public(session)

    @router.delete("/api/auth/audiobookshelf/connection")
    def remove_connection(request: Request, session: Session = Depends(get_session), user: User = Depends(require_api_key)) -> dict[str, Any]:
        _manager(user)
        for row in session.exec(select(GlobalSetting).where(GlobalSetting.key.in_(KEYS))).all():  # type: ignore[attr-defined]
            session.delete(row)
        session.commit()
        audit(request, session, "audiobookshelf.connection.remove", "audiobookshelf", actor=user, before={}, after={})
        return _public(session)

    @router.get("/api/auth/audiobookshelf/connection/credentials")
    def connection_credentials(username: str, session: Session = Depends(get_session), _: None = Depends(require_internal)) -> dict[str, Any]:
        user = session.exec(select(User).where(User.username == username)).first()
        if not user:
            raise HTTPException(status_code=404, detail="User not found")
        _manager(user)
        conn = stored_connection(session)
        if not conn:
            return {"configured": False}
        return {
            "configured": True,
            "audiobookshelf_url": conn.get("url", ""),
            "audiobookshelf_user": conn.get("admin_user", ""),
            "audiobookshelf_pass": "",
            "audiobookshelf_api_key": conn.get("secret", ""),
        }

    @router.get("/api/auth/audiobookshelf/connection/status")
    async def connection_status(session: Session = Depends(get_session), user: User = Depends(require_api_key)) -> dict[str, Any]:
        _manager(user)
        conn = stored_connection(session)
        if not conn:
            return {"configured": False, "ok": False, "message": "Audiobookshelf is not connected yet."}
        import aiohttp
        from services.common.abs_connection import abs_is_admin, abs_user_from_me, abs_version_from_authorize

        base = str(conn["url"]).rstrip("/")
        headers = {"Authorization": f"Bearer {conn['secret']}"}
        try:
            async with aiohttp.ClientSession() as client:
                async with client.get(f"{base}/api/me", headers=headers, timeout=aiohttp.ClientTimeout(total=10.0)) as resp:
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
            return {"configured": True, "ok": False, "message": "The Audiobookshelf server did not answer.", "url": conn["url"]}
        if not isinstance(data, dict):
            data = {}
        if status == 200:
            user_obj = abs_user_from_me(data)
            if not abs_is_admin(user_obj):
                return {"configured": True, "ok": False, "message": "The saved key no longer belongs to an administrator.", "url": conn["url"]}
            return {"configured": True, "ok": True, "version": version, "message": "The server answers.", "url": conn["url"]}
        if status in (401, 403):
            return {"configured": True, "ok": False, "message": "The saved key is not accepted on that server.", "url": conn["url"]}
        return {"configured": True, "ok": False, "message": f"The server answered {status}.", "url": conn["url"]}

    return router
