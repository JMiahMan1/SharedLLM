import logging
import re
import urllib.parse
from typing import Any

from services import config as _cfg
from services.config import NEXTCLOUD_PASS, NEXTCLOUD_URL, NEXTCLOUD_USER

from .http_client import request

log = logging.getLogger("execution.nextcloud")


def resolve_credentials(user_context: Any) -> tuple[str | None, str | None, str | None]:
    if _cfg.RUNTIME_CONFIG_LOADED:
        default_url = _cfg.NEXTCLOUD_URL or NEXTCLOUD_URL
        default_user = _cfg.NEXTCLOUD_USER or NEXTCLOUD_USER
        default_pass = _cfg.NEXTCLOUD_PASS or NEXTCLOUD_PASS
    else:
        default_url = NEXTCLOUD_URL or _cfg.NEXTCLOUD_URL
        default_user = NEXTCLOUD_USER or _cfg.NEXTCLOUD_USER
        default_pass = NEXTCLOUD_PASS or _cfg.NEXTCLOUD_PASS
    return (
        getattr(user_context, "nextcloud_url", None) or default_url,
        getattr(user_context, "nextcloud_user", None) or default_user,
        getattr(user_context, "nextcloud_pass", None) or default_pass,
    )


def ocs_headers() -> dict[str, str]:
    return {
        "OCS-APIRequest": "true",
        "Accept": "application/json",
    }


def safe_filename(value: str, fallback: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", value).strip("-")
    return cleaned or fallback


def webdav_url(base_url: str, username: str, path: str = "") -> str:
    base = f"{base_url.rstrip('/')}/remote.php/dav/files/{username}"
    if not path:
        return base
    encoded = "/".join(urllib.parse.quote(part) for part in path.split("/") if part)
    return f"{base}/{encoded}"


def ocs_url(base_url: str, endpoint: str) -> str:
    return f"{base_url.rstrip('/')}{endpoint}"


async def ocs_request(
    method: str,
    base_url: str,
    username: str,
    password: str,
    endpoint: str,
    *,
    params: dict[str, Any] | None = None,
    data: dict[str, Any] | None = None,
    timeout: int = 30,
) -> tuple[bool, Any, str]:
    request_params = {"format": "json"}
    if params:
        request_params.update(params)

    # A form body cannot carry a list (aiohttp refuses to encode one), and
    # Talk's poll calls take arrays (options, optionIds). OCS accepts a JSON
    # body for the same fields, so anything structured goes as JSON.
    structured = isinstance(data, dict) and any(isinstance(v, (list, dict)) for v in data.values())
    resp = await request(
        method,
        ocs_url(base_url, endpoint),
        auth=(username, password),
        headers=ocs_headers(),
        params=request_params,
        data=None if structured else data,
        json=data if structured else None,
        timeout=timeout,
        verify=False,
    )

    if resp["status_code"] == 304:
        # Talk's long poll answers 304 when nothing new arrived in its window.
        return True, [], ""

    try:
        payload = __import__("json").loads(resp["text"])
    except ValueError:
        text = (resp["text"] or "").strip()
        return resp["ok"], None, text[:400]

    if isinstance(payload, dict) and "ocs" in payload:
        meta = payload.get("ocs", {}).get("meta", {}) or {}
        data = payload.get("ocs", {}).get("data")
        ok = str(meta.get("status", "")).lower() == "ok" or int(meta.get("statuscode", 0) or 0) in {100, 200}
        message = str(meta.get("message", "") or "")
        return ok and resp["ok"], data, message

    return resp["ok"], payload, ""


async def ensure_webdav_dir(base_url: str, username: str, password: str, path: str) -> None:
    folder_url = webdav_url(base_url, username, path)
    # Depth 0 and one property: this only asks whether the folder exists. With
    # no Depth header Nextcloud answers with every file in it and every
    # default property, which made each note save and list list the folder.
    resp = await request(
        "PROPFIND", folder_url,
        auth=(username, password),
        headers={"Depth": "0", "Content-Type": "application/xml; charset=utf-8"},
        data='<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:resourcetype/></d:prop></d:propfind>',
        timeout=30,
        verify=False,
    )
    if resp["status_code"] == 404:
        made = await request(
            "MKCOL", folder_url,
            auth=(username, password),
            timeout=30,
            verify=False,
        )
        above = path.strip("/").rpartition("/")[0]
        if made["status_code"] == 409 and above:  # the folder it belongs in is missing too
            await ensure_webdav_dir(base_url, username, password, above)
            await request("MKCOL", folder_url, auth=(username, password), timeout=30, verify=False)
