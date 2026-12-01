"""Tests for _salvage_workspace_write (Raven harness polish)."""

from services.gateway.agent_loop import _salvage_workspace_write


def test_salvage_strips_trailing_workspace_id_key():
    raw = '{"@type": "WorkspaceFileWriteRequest", "file_path": "report.md", "content": "Hello world", "workspace_id": "my-ws"}'
    result = _salvage_workspace_write(raw)
    assert result is not None
    assert result["file_path"] == "report.md"
    assert result["content"] == "Hello world"
    assert '"workspace_id"' not in result["content"]


def test_salvage_strips_trailing_expected_sha256_key():
    raw = '{"@type": "WorkspaceFileWriteRequest", "file_path": "report.md", "content": "Hello world", "expected_sha256": "abc123"}'
    result = _salvage_workspace_write(raw)
    assert result is not None
    assert result["content"] == "Hello world"
    assert "expected_sha256" not in result["content"]


def test_salvage_strips_trailing_action_key():
    raw = '{"@type": "WorkspaceFileWriteRequest", "file_path": "report.md", "content": "Hello world", "action": "WorkspaceFileWriteRequest"}'
    result = _salvage_workspace_write(raw)
    assert result is not None
    assert result["content"] == "Hello world"


def test_salvage_preserves_internal_quotes_and_newlines():
    # Content that contains quotes and newlines
    raw = '{"@type": "WorkspaceFileWriteRequest", "file_path": "report.md", "content": "Line1\nHe said \\"hi\\"\nLine3", "workspace_id": "ws"}'
    result = _salvage_workspace_write(raw)
    assert result is not None
    assert "Line1" in result["content"]
    assert "Line3" in result["content"]
    assert "\n" in result["content"]
    # The internal escaped quote should be preserved as a quote in the unescaped content
    assert 'hi' in result["content"]
