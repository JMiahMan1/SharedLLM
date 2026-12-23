"""Tests for multilingual support: per-household/per-person language + chat message translation."""
from __future__ import annotations

from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, patch

import pytest

from services.chat.models import Message
from services.identity.models import DEFAULT_GLOBAL_SETTINGS, User
from services.identity.schemas import ResolvedCredentials, UserCreate, UserRead, UserUpdate


class TestIdentityLanguageField:
    def test_user_model_and_schemas_include_language(self):
        assert User(username="test", language="es").language == "es"
        assert User(username="test").language is None
        assert UserCreate(username="test", language="fr").language == "fr"
        assert UserUpdate(language="de").language == "de"
        user_read = UserRead(
            id=1,
            username="test",
            display_name="Test User",
            is_admin=False,
            is_system_default=False,
            family_role="other",
            language="es",
        )
        assert user_read.language == "es"
        assert ResolvedCredentials(user="test", language="fr").language == "fr"
        assert ResolvedCredentials(user="test").language is None


class TestChatMessageLanguageField:
    def test_message_model_has_language_field(self):
        msg = Message(id="1", room_id="room1", sender="user1", body="Hola", language="es")
        assert msg.language == "es"
        assert Message(id="2", room_id="room1", sender="user1", body="Hello").language is None


class TestHomeHubVoiceSettings:
    def test_voice_settings_language_from_runtime_setting(self):
        from services.homehub.voice_pipeline import VoiceSettings

        with patch(
            "services.homehub.voice_pipeline._runtime_setting",
            side_effect=lambda name: "es" if name == "HOMEHUB_VOICE_LANGUAGE" else None,
        ):
            assert VoiceSettings.from_env().language == "es"

        with patch("services.homehub.voice_pipeline._runtime_setting", return_value=None):
            assert VoiceSettings.from_env().language == "en"


class TestGatewayVoiceContextLanguage:
    def test_voice_context_note_includes_language_when_present(self):
        from services.gateway.main import _voice_context_note

        note = _voice_context_note({"area": "kitchen", "language": "es"})
        assert "Reply in es" in note

        no_lang = _voice_context_note({"area": "bedroom", "whispered": True})
        assert "whispered" in no_lang.lower()
        assert "preferred language" not in no_lang


class TestGlobalSettingAndConfig:
    def test_household_language_in_defaults_and_runtime_value(self):
        setting = next((s for s in DEFAULT_GLOBAL_SETTINGS if s["key"] == "household_language"), None)
        assert setting is not None
        assert setting["value"] == "en"

        import services.config as cfg

        prev_loaded = cfg.RUNTIME_CONFIG_LOADED
        prev_val = getattr(cfg, "household_language", None)
        try:
            cfg.RUNTIME_CONFIG_LOADED = True
            cfg.household_language = "es"
            assert cfg.runtime_value("household_language", "HOMEHUB_VOICE_LANGUAGE", "en") == "es"
        finally:
            cfg.RUNTIME_CONFIG_LOADED = prev_loaded
            if prev_val is None and hasattr(cfg, "household_language"):
                delattr(cfg, "household_language")
            elif prev_val is not None:
                cfg.household_language = prev_val


class TestGatewayChatTranslation:
    @pytest.mark.asyncio
    async def test_translate_same_language_and_llm_translation(self, monkeypatch):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from services.gateway import chat_routes
        from services.gateway import main as gw_main

        async def fake_identity(_req):
            return {"user": "alex", "family_role": "father", "is_admin": True}

        async def fake_call(method, path, *, ident, **kw):
            assert method == "GET"
            assert path == "/rooms/room1/messages/msg1"
            return {"id": "msg1", "room_id": "room1", "body": "Hello family", "language": "en", "deleted_at": None}

        class FakeResp:
            status = 200

            async def json(self, content_type=None):
                return {"message": {"content": "Hola familia"}}

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_a):
                return False

        class FakeClient:
            def post(self, url, **kw):
                assert url.endswith("/api/chat")
                return FakeResp()

        @asynccontextmanager
        async def fake_http_client():
            yield FakeClient()

        monkeypatch.setattr(chat_routes, "_identity", fake_identity)
        monkeypatch.setattr(chat_routes, "_call", fake_call)
        monkeypatch.setattr(gw_main, "select_model_for_query", AsyncMock(return_value="test-model"))
        monkeypatch.setattr(gw_main, "shared_http_client", fake_http_client)

        app = FastAPI()
        app.include_router(chat_routes.router)
        client = TestClient(app)

        # Same language short-circuits without LLM call
        same = client.post("/api/chat/rooms/room1/messages/msg1/translate", json={"target_language": "en"})
        assert same.status_code == 200
        assert same.json()["translated_text"] == "Hello family"

        # Different language translates via LLM
        diff = client.post("/api/chat/rooms/room1/messages/msg1/translate", json={"target_language": "es"})
        assert diff.status_code == 200
        assert diff.json()["translated_text"] == "Hola familia"
        assert diff.json()["source_language"] == "en"
        assert diff.json()["target_language"] == "es"
