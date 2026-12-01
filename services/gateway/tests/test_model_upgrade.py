from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from services.gateway.agent_loop import mission_stopped_early
from services.gateway.background_worker import RavenWorker


def _aio_resp(status=200, json_data=None, text=""):
    """aiohttp-compatible mock response (code does `await resp.json()`/`resp.status`)."""
    m = MagicMock()
    m.status = status
    m.json = AsyncMock(return_value=json_data if json_data is not None else {"status": "SUCCESS"})
    m.text = AsyncMock(return_value=text)
    return m


class TestModelUpgrade:
    """Tests for automatic model upgrade on schema failures."""

    def setup_method(self):
        self.worker = RavenWorker()

    def test_schema_error_triggers_upgrade(self):
        result = 'SCHEMA ERROR (422): [{"type": "missing", "loc": ["body", "patch"]}]'
        payload = {"_retry_count": 0}
        assert self.worker._should_upgrade_model(result, payload) is True

    def test_short_suspicious_success_triggers_upgrade(self):
        result = "Successfully wrote to services/tests/test_identity_resolution.py."
        payload = {"_retry_count": 0}
        assert self.worker._should_upgrade_model(result, payload) is True

    def test_no_upgrade_after_max_retries(self):
        result = 'SCHEMA ERROR (422): [{"type": "missing"}]'
        payload = {"_retry_count": 1}
        assert self.worker._should_upgrade_model(result, payload) is False

    def test_meaningful_failure_no_upgrade(self):
        result = "The CI test was fixed by adding an Authorization header. Verified with pytest."
        payload = {"_retry_count": 0}
        assert self.worker._should_upgrade_model(result, payload) is False

    def test_read_only_no_upgrade(self):
        result = "Read 11 lines from services/tests/test_identity_resolution.py (offset=0)"
        payload = {"_retry_count": 0}
        assert self.worker._should_upgrade_model(result, payload) is False

    def test_validation_error_triggers_upgrade(self):
        result = "Validation error: field 'patch' is required"
        payload = {"_retry_count": 0}
        assert self.worker._should_upgrade_model(result, payload) is True

    def test_no_valid_tool_call_triggers_upgrade(self):
        result = "ERROR: Agent failed to produce valid tool calls after multiple attempts."
        payload = {"_retry_count": 0}
        assert self.worker._should_upgrade_model(result, payload) is True

    def test_failed_to_produce_valid_tool_triggers_upgrade(self):
        result = "Mission did not accomplish meaningful work. Result: failed to produce valid tool"
        payload = {"_retry_count": 0}
        assert self.worker._should_upgrade_model(result, payload) is True

    def test_partial_report_is_stopped_and_never_upgraded(self):
        result = (
            "ERROR: Partial report kept at r.md: 2 required question(s) not answered: "
            "why it is blocked locally"
        )
        payload = {"_retry_count": 0}
        assert mission_stopped_early(result) is True
        assert self.worker._should_upgrade_model(result, payload) is False

    def test_pydantic_validation_error_triggers_upgrade(self):
        result = "1 validation error for X\nfield required (type=value_error.missing)"
        payload = {"_retry_count": 0}
        assert self.worker._should_upgrade_model(result, payload) is True

    def test_ordinary_words_are_not_schema_errors(self):
        result = "the clock is local"
        payload = {"_retry_count": 0}
        assert self.worker._should_upgrade_model(result, payload) is False

    def test_stopped_stall_with_missing_deliverable_never_upgrades(self):
        result = (
            "MISSION STOPPED: required deliverable never written: r.md. "
            "ERROR: Agent stalled: produced no tool calls for several turns."
        )
        payload = {"_retry_count": 0}
        assert mission_stopped_early(result) is True
        assert self.worker._should_upgrade_model(result, payload) is False


class TestDynamicModelSelection:
    """Tests for dynamic model upgrade selection via Ollama API."""

    def setup_method(self):
        self.worker = RavenWorker()

    @pytest.mark.asyncio
    async def test_selects_largest_same_family_model(self):
        """Picks the largest model within the current model's family, ignoring bigger cross-family models."""
        mock_resp = _aio_resp(200, {
            "models": [
                {"name": "qwen3:8b", "size": 5_000_000_000},
                {"name": "qwen3:14b", "size": 9_000_000_000},
                {"name": "qwen3:32b", "size": 20_000_000_000},
                {"name": "qwen3.6-35b-a3b:q4_k_m", "size": 21_000_000_000},
                {"name": "qwen2.5-coder:7b", "size": 4_000_000_000},
            ]
        })

        mock_settings = AsyncMock(return_value={"llm_local_url": "http://localhost:11434"})

        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=mock_resp)
        mock_ctx = MagicMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_client)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch("services.gateway.orchestrator.get_all_settings", mock_settings), patch("services.gateway.background_worker._shared_http_client", return_value=mock_ctx):
            result = await self.worker._get_upgrade_model("qwen3:8b")
            assert result == "qwen3:32b"

    @pytest.mark.asyncio
    async def test_excludes_current_model(self):
        """No same-family alternative -> keeps the current model (no cross-family jump)."""
        mock_resp = _aio_resp(200, {
            "models": [
                {"name": "qwen3.6-35b-a3b:q4_k_m", "size": 21_000_000_000},
                {"name": "qwen3:8b", "size": 5_000_000_000},
            ]
        })

        mock_settings = AsyncMock(return_value={"llm_local_url": "http://localhost:11434"})

        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=mock_resp)
        mock_ctx = MagicMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_client)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch("services.gateway.orchestrator.get_all_settings", mock_settings), patch("services.gateway.background_worker._shared_http_client", return_value=mock_ctx):
            result = await self.worker._get_upgrade_model("qwen3.6-35b-a3b:q4_k_m")
            assert result == "qwen3.6-35b-a3b:q4_k_m"

    @pytest.mark.asyncio
    async def test_cross_family_never_upgrades_router_id(self):
        """
        Regression: a flattened router-style id (no colon, e.g. the UI default
        qwen3-6-35b-a3b-ud-iq4-nl-mtp) must never be replaced by a bigger model
        from a different family (e.g. ornith:35b-q4_K_M).
        """
        mock_resp = _aio_resp(200, {
            "models": [
                {"name": "ornith:35b-q4_K_M", "size": 21_200_000_000},
                {"name": "qwen3-6-35b-a3b-ud-iq4-nl", "size": 18_500_000_000},
                {"name": "qwen3-6-35b-a3b-ud-iq4-nl-mtp", "size": 18_500_000_000},
                {"name": "ornith-1-0-35b-ud-iq4-nl", "size": 18_100_000_000},
                {"name": "qwen2.5-coder:7b", "size": 4_700_000_000},
            ]
        })

        mock_settings = AsyncMock(return_value={"llm_local_url": "http://localhost:11434"})

        mock_client = MagicMock()
        mock_client.get = AsyncMock(return_value=mock_resp)
        mock_ctx = MagicMock()
        mock_ctx.__aenter__ = AsyncMock(return_value=mock_client)
        mock_ctx.__aexit__ = AsyncMock(return_value=False)

        with patch("services.gateway.orchestrator.get_all_settings", mock_settings), patch("services.gateway.background_worker._shared_http_client", return_value=mock_ctx):
            result = await self.worker._get_upgrade_model("qwen3-6-35b-a3b-ud-iq4-nl-mtp")
            assert result == "qwen3-6-35b-a3b-ud-iq4-nl-mtp"

    @pytest.mark.asyncio
    async def test_returns_current_on_api_failure(self):
        mock_resp = _aio_resp(500)

        with patch("aiohttp.ClientSession") as mock_client:
            mock_client.return_value.__aenter__ = AsyncMock(return_value=mock_client.return_value)
            mock_client.return_value.__aexit__ = AsyncMock(return_value=False)
            mock_client.return_value.get = AsyncMock(return_value=mock_resp)

            result = await self.worker._get_upgrade_model("qwen3:8b")
            assert result == "qwen3:8b"

    @pytest.mark.asyncio
    async def test_returns_current_on_no_models(self):
        mock_resp = _aio_resp(200, {"models": []})

        with patch("aiohttp.ClientSession") as mock_client:
            mock_client.return_value.__aenter__ = AsyncMock(return_value=mock_client.return_value)
            mock_client.return_value.__aexit__ = AsyncMock(return_value=False)
            mock_client.return_value.get = AsyncMock(return_value=mock_resp)

            result = await self.worker._get_upgrade_model("qwen3:8b")
            assert result == "qwen3:8b"

    @pytest.mark.asyncio
    async def test_returns_current_on_exception(self):
        with patch("aiohttp.ClientSession") as mock_client:
            mock_client.return_value.__aenter__ = AsyncMock(side_effect=Exception("Connection refused"))
            mock_client.return_value.__aexit__ = AsyncMock(return_value=False)

            result = await self.worker._get_upgrade_model("qwen3:8b")
            assert result == "qwen3:8b"
