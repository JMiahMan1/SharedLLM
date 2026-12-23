import json
import logging
import uuid

from services.common.logging_config import (
    JsonLogFormatter,
    RequestContextFilter,
    current_action,
    current_job_id,
    current_request_id,
    current_user,
    install_request_context,
)
from services.common.sanitizer import (
    REDACTED,
    redact_url,
    sanitize_dict,
    sanitize_key,
    sanitize_text,
)
from services.gateway.redact import redact_url as gateway_redact_url


class TestCentralSanitizer:
    def test_sanitize_key_redacts_secret_keys(self):
        assert sanitize_key("github_token", "ghp_realvalue123") == REDACTED
        assert sanitize_key("api_key", "abc123") == REDACTED
        assert sanitize_key("nextcloud_pass", "hunter2") == REDACTED
        assert sanitize_key("password", "secret") == REDACTED
        assert sanitize_key("name", "alice") == "alice"

    def test_sanitize_key_redacts_token_shaped_values(self):
        # key is innocuous but value is a token shape
        assert sanitize_key("note", "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890abcd") == REDACTED
        assert sanitize_key("note", "glpat-abc_DEF-1234567890") == REDACTED

    def test_sanitize_key_does_not_false_positive_non_secret_keys(self):
        # Non-secret identifier keys must NOT be falsely redacted.
        assert sanitize_key("keyboard", "qwerty") == "qwerty"
        assert sanitize_key("monkey", "banana") == "banana"
        assert sanitize_key("key", "item-123") == "item-123"
        assert sanitize_key("device_key", "dev-01") == "dev-01"
        assert sanitize_key("task_key", "chore-42") == "chore-42"
        assert sanitize_key("public_key", "ssh-ed25519 AAAA") == "ssh-ed25519 AAAA"
        assert sanitize_key("cacheKey", "home:status") == "home:status"
        # Credential keys still redact cleanly.
        assert sanitize_key("apiKey", "abc") == REDACTED
        assert sanitize_key("private_key", "abc") == REDACTED
        assert sanitize_key("secretKey", "abc") == REDACTED

    def test_sanitize_dict_redacts_secret_keyed_containers(self):
        payload = {
            "device_key": "dev-1",
            "credentials": {"user": "bob", "host": "internal.local"},
            "tokens": ["tok-a", "tok-b"],
            "nested": {"secret": {"a": 1}},
        }
        out = sanitize_dict(payload)
        assert out["device_key"] == "dev-1"
        assert out["credentials"] == REDACTED
        assert out["nested"]["secret"] == REDACTED

    def test_sanitize_dict_redacts_nested_secrets(self):
        payload = {
            "user": "alice",
            "github_token": "ghp_FAKE1234567890ABCDEFGHIJKLMNOPQRSTUVWXYZ",
            "nested": {"ha_token": "abc", "ok": 1},
            "items": [{"api_key": "k1"}, {"name": "safe"}],
        }
        out = sanitize_dict(payload)
        assert out["user"] == "alice"
        assert out["github_token"] == REDACTED
        assert out["nested"]["ha_token"] == REDACTED
        assert out["nested"]["ok"] == 1
        assert out["items"][0]["api_key"] == REDACTED
        assert out["items"][1]["name"] == "safe"

    def test_sanitize_dict_preserves_non_secret_structure(self):
        data = {"a": 1, "b": [1, 2, {"c": "ok"}], "d": True, "e": None}
        assert sanitize_dict(data) == data

    def test_sanitize_text_redacts_bearer_and_assignments(self):
        text = "Authorization: Bearer abcdefghijklmnop password=hunter2hunter2"
        out = sanitize_text(text)
        assert "abcdefghijklmnop" not in out
        assert "hunter2hunter2" not in out
        assert REDACTED in out

    def test_sanitize_text_redacts_known_values(self):
        secret = "super-secret-value-12345"
        out = sanitize_text(f"connecting with {secret} now", known=[secret])
        assert secret not in out
        assert REDACTED in out

    def test_redact_url_masks_sensitive_query_params(self):
        url = "https://example.com/api?token=abc&api_key=def&keep=1&access_token=ghi"
        out = redact_url(url)
        assert "token=abc" not in out
        assert "api_key=def" not in out
        assert "access_token=ghi" not in out
        assert "keep=1" in out
        assert "token=***" in out

    def test_redact_url_no_query_unchanged(self):
        url = "https://example.com/path"
        assert redact_url(url) == url

    def test_gateway_redact_url_delegates_to_central(self):
        # ADR 004: per-call-site redact.py should delegate to central sanitizer.
        url = "https://svc.local/hook?github_token=ghp_FAKE123&ok=yes"
        out = gateway_redact_url(url)
        assert "ghp_FAKE123" not in out
        assert "ok=yes" in out


class TestAgentLoopSanitizerIntegration:
    def test_sanitize_for_llm_redacts_secret_keys(self):
        from services.gateway.agent_loop import sanitize_for_llm

        payload = {
            "github_token": "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890abcd",
            "nested": {"password": "supersecret"},
            "safe": "hello",
        }
        out = sanitize_for_llm(payload)
        assert out["github_token"] == REDACTED
        assert out["nested"]["password"] == REDACTED
        assert out["safe"] == "hello"

    def test_sanitize_for_llm_redacts_string_token_shapes(self):
        from services.gateway.agent_loop import sanitize_for_llm

        out = sanitize_for_llm("use token=abc123456789")
        assert "abc123456789" not in out

    def test_payload_for_action_log_uses_central_rules(self):
        from services.gateway.agent_loop import _payload_for_action_log

        payload = {"api_key": "secret123", "repo": "demo", "nested": {"git_token": "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ1234567890abcd"}}
        out = _payload_for_action_log(payload)
        assert out["api_key"] == REDACTED
        assert out["repo"] == "demo"
        assert out["nested"]["git_token"] == REDACTED


class TestWorkspaceRuntimeRedaction:
    def test_redact_secrets_strips_identity_and_redacts_tokens(self):
        from services.workspace_runtime.main import _redact_secrets

        payload = {
            "id": "ws1",
            "resolved_identity": {"github_token": "plaintext"},
            "webhook_token": "abc",
            "config": {"ha_token": "secret", "name": "ok"},
        }
        out = _redact_secrets(payload)
        assert "resolved_identity" not in out
        assert "webhook_token" not in out
        assert out["config"]["ha_token"] == REDACTED
        assert out["config"]["name"] == "ok"


class TestLoggingConfig:
    def test_request_context_filter_injects_fields(self):
        filt = RequestContextFilter("gateway")
        record = logging.LogRecord("test", logging.INFO, __file__, 1, "hello", (), None)
        rid = str(uuid.uuid4())
        tok_r = current_request_id.set(rid)
        tok_u = current_user.set("alice")
        tok_j = current_job_id.set("job-1")
        tok_a = current_action.set("do_thing")
        try:
            assert filt.filter(record) is True
            assert record.request_id == rid
            assert record.user_id == "alice"
            assert record.job_id == "job-1"
            assert record.action == "do_thing"
            assert record.service == "gateway"
        finally:
            current_request_id.reset(tok_r)
            current_user.reset(tok_u)
            current_job_id.reset(tok_j)
            current_action.reset(tok_a)

    def test_json_formatter_emits_mandatory_fields(self):
        fmt = JsonLogFormatter("gateway")
        record = logging.LogRecord("test", logging.INFO, __file__, 1, "hello %s", ("world",), None)
        record.request_id = "rid-1"
        record.job_id = "job-1"
        record.user_id = "u1"
        record.action = "tool"
        record.iteration = 2
        record.duration_ms = 12
        record.status = "success"
        record.error_code = None
        line = fmt.format(record)
        obj = json.loads(line)
        assert obj["timestamp"].endswith("Z")
        assert obj["level"] == "INFO"
        assert obj["service"] == "gateway"
        assert obj["request_id"] == "rid-1"
        assert obj["job_id"] == "job-1"
        assert obj["user_id"] == "u1"
        assert obj["action"] == "tool"
        assert obj["iteration"] == 2
        assert obj["duration_ms"] == 12
        assert obj["status"] == "success"
        assert obj["message"] == "hello world"

    def test_normalize_request_id_rejects_crlf_and_oversized(self):
        from services.common.logging_config import normalize_request_id, normalize_trace_field

        assert normalize_request_id("req_abc-123.4") == "req_abc-123.4"
        bad = normalize_request_id("ok\r\nX-Injected: yes")
        assert "\r" not in bad and "\n" not in bad
        assert bad != "ok\r\nX-Injected: yes"
        assert normalize_trace_field("job-42") == "job-42"
        assert normalize_trace_field("bad\nvalue") is None

    def test_install_request_context_is_idempotent(self):
        logger = logging.getLogger("test.adr004.idempotent")
        logger.filters = []
        f1 = install_request_context("svc", logger)
        f2 = install_request_context("svc", logger)
        assert isinstance(f1, RequestContextFilter)
        assert isinstance(f2, RequestContextFilter)
        count = sum(isinstance(f, RequestContextFilter) for f in logger.filters)
        assert count == 1
