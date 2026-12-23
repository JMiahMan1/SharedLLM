"""Tests for gateway /api/email routes authentication and user_id scoping."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException

from services.gateway import email_routes


class _FakeReq:
    def __init__(self) -> None:
        self.headers: dict[str, str] = {}


@pytest.mark.asyncio
async def test_email_settings_requires_verified_identity(monkeypatch):
    from services.gateway import main as gateway

    monkeypatch.setattr(gateway, "_acting_identity", AsyncMock(return_value=None))
    with pytest.raises(HTTPException) as exc:
        await email_routes.get_email_settings(_FakeReq())
    assert exc.value.status_code == 401


@pytest.mark.asyncio
async def test_send_test_email_blocks_non_admin_user_impersonation(monkeypatch):
    from services.gateway import main as gateway

    monkeypatch.setattr(gateway, "_acting_identity", AsyncMock(return_value={"user": "noah", "is_admin": False}))
    with pytest.raises(HTTPException) as exc:
        await email_routes.send_test_email(email_routes.TestEmailRequest(user_id="dad"), _FakeReq())
    assert exc.value.status_code == 403
