"""Email settings and notifications API.

This is the household's *notification* email path (per-user SMTP settings and
template sends), not the Jarvis Email Client. The client - a person reading
their own mailbox - lives at /api/mail (services/gateway/mail_routes.py over
services/mail). Keeping the two apart means mail-platform work never changes
how a device-arrival alert is sent.
"""
from __future__ import annotations

import asyncio
import smtplib
from datetime import UTC, datetime
from urllib.parse import quote

import aiohttp
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from services.gateway.config import CONTROL_PLANE_URL, IDENTITY_SVC, INTERNAL_SECRET
from services.gateway.shared import log, shared_http_client

router = APIRouter(prefix="/api/email", tags=["email"])


class EmailSettings(BaseModel):
    smtp_host: str
    smtp_port: int
    username: str
    password: str
    from_email: str
    use_tls: bool = True
    to_email: str | None = None


class TestEmailRequest(BaseModel):
    user_id: str | None = None  # defaults to authenticated user


class SendEmailRequest(BaseModel):
    user_id: str
    template: str
    context: dict


async def _verified_identity(request: Request) -> dict:
    from services.gateway import main as gateway

    ident = await gateway._acting_identity(request)
    if not ident or not ident.get("user"):
        raise HTTPException(status_code=401, detail="Authentication required")
    return ident


@router.get("/settings")
async def get_email_settings(request: Request):
    """Get current user's email settings (password masked)."""
    ident = await _verified_identity(request)
    user = str(ident["user"])

    # Try to fetch from Identity
    try:
        async with shared_http_client() as client:
            resp = await client.get(
                f"{IDENTITY_SVC}/api/users/{quote(user, safe='')}/email-settings",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                timeout=aiohttp.ClientTimeout(total=5),
            )
            if resp.status == 200:
                settings = await resp.json()
                # Mask password
                if "password" in settings:
                    settings["password"] = "***"
                return {"settings": settings}
            elif resp.status == 404:
                return {"settings": None}
    except Exception as e:
        log.warning("Failed to fetch email settings for %s: %s", user, e)

    return {"settings": None}


@router.post("/settings")
async def save_email_settings(body: EmailSettings, request: Request):
    """Save email settings (tests connection first)."""
    ident = await _verified_identity(request)
    user = str(ident["user"])

    # Test SMTP connection
    def _test() -> bool:
        server = smtplib.SMTP(body.smtp_host, body.smtp_port, timeout=10)
        if body.use_tls:
            server.starttls()
        server.login(body.username, body.password)
        server.quit()
        return True

    try:
        await asyncio.to_thread(_test)
    except Exception as e:
        raise HTTPException(400, f"SMTP test failed: {e}") from None

    # Save to Identity
    async with shared_http_client() as client:
        resp = await client.post(
            f"{IDENTITY_SVC}/api/users/{quote(user, safe='')}/email-settings",
            headers={"X-Internal-Secret": INTERNAL_SECRET},
            json=body.model_dump(),
            timeout=aiohttp.ClientTimeout(total=10),
        )
        if resp.status != 200:
            text = await resp.text()
            raise HTTPException(500, f"Failed to save settings: {text}") from None
        return await resp.json()


@router.post("/test")
async def send_test_email(body: TestEmailRequest, request: Request):
    """Send a test email to verify configuration."""
    ident = await _verified_identity(request)
    user = str(ident["user"])

    target_user = (body.user_id or "").strip() or user
    if target_user != user and not ident.get("is_admin"):
        raise HTTPException(status_code=403, detail="Only admins can send test email as another user")
    user_id = target_user

    # Send test email via email service
    try:
        async with shared_http_client() as client:
            resp = await client.post(
                f"{CONTROL_PLANE_URL}/api/email/send",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                json={
                    "user_id": user_id,
                    "template": "device_arrival",
                    "context": {
                        "name": "Test Device",
                        "mac": "aa:bb:cc:dd:ee:ff",
                        "ip": "192.168.1.100",
                        "hostname": "test-device",
                        "device_type": "phone",
                        "time": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC"),
                    },
                },
                timeout=aiohttp.ClientTimeout(total=30),
            )
            if resp.status == 200:
                return {"success": True, "message": "Test email sent"}
            text = await resp.text()
            raise HTTPException(500, f"Failed to send test email: {text}") from None
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Failed to send test email: {e}") from None


@router.post("/send")
async def send_email(body: SendEmailRequest, request: Request):
    """Send an email using a template (for automation/webhooks)."""
    # Check internal secret for service-to-service calls
    from services.gateway.main import secret_matches

    internal_secret = request.headers.get("X-Internal-Secret")
    if not secret_matches(internal_secret, INTERNAL_SECRET):
        raise HTTPException(401, "Invalid internal secret")

    try:
        async with shared_http_client() as client:
            resp = await client.post(
                f"{CONTROL_PLANE_URL}/api/email/send",
                headers={"X-Internal-Secret": INTERNAL_SECRET},
                json=body.model_dump(),
                timeout=aiohttp.ClientTimeout(total=30),
            )
            if resp.status == 200:
                return await resp.json()
            text = await resp.text()
            raise HTTPException(500, f"Failed to send email: {text}") from None
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, f"Failed to send email: {e}") from None
