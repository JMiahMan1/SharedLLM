"""Unit tests for Workspace privacy opt-in and zero-secret Curator Auth-Broker."""
from __future__ import annotations

import json
import time
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from services.gateway import harness_bridge as bridge
from services.gateway.schemas import ResolvedCredentials
from services.workspace_runtime import curator_broker as broker
from services.workspace_runtime.crypto import encrypt


def test_validate_workspace_privacy_rules():
    assert broker.validate_workspace_privacy(None, "local_git_authoritative") == ("private", None)
    assert broker.validate_workspace_privacy("dev", "local_git_authoritative", "SharedLLM") == ("dev", "SharedLLM")
    with pytest.raises(HTTPException) as exc:
        broker.validate_workspace_privacy("dev", "nextcloud")
    assert exc.value.status_code == 400
    with pytest.raises(HTTPException) as exc2:
        broker.validate_workspace_privacy("dev", "local_git_authoritative", "../escape")
    assert exc2.value.status_code == 400


def test_lease_mint_verify_wrong_workspace_and_revocation(monkeypatch):
    monkeypatch.setenv("INTERNAL_SECRET", "unit-test-broker-secret-key")
    lease = broker.mint_lease("ws-dev", branch="feat/test", issued_by="jarvis:admin", ttl_seconds=120)
    verified = broker.verify_lease(f"Bearer {lease['token']}", "ws-dev")
    assert verified["workspace_id"] == "ws-dev"
    assert verified["branch"] == "feat/test"

    with pytest.raises(HTTPException) as wrong_ws:
        broker.verify_lease(f"Bearer {lease['token']}", "ws-other")
    assert wrong_ws.value.status_code == 403

    broker.revoke_lease(lease["lease_id"])
    with pytest.raises(HTTPException) as revoked:
        broker.verify_lease(f"Bearer {lease['token']}", "ws-dev")
    assert revoked.value.status_code == 401


def test_redact_broker_output_scrubs_exact_and_pattern_secrets():
    raw = (
        "Running suite...\n"
        "token=SuperSecretValue12345!\n"
        "url=https://example.com/?k=SuperSecretValue12345%21\n"
        "ghp_abcdefghijklmnopqrstuvwxyz123456\n"
        "safe output line\n"
    )
    cleaned = broker.redact_broker_output(raw, ["SuperSecretValue12345!"])
    assert "SuperSecretValue12345" not in cleaned
    assert "ghp_abcdefgh" not in cleaned
    assert "safe output line" in cleaned
    assert "[REDACTED]" in cleaned


def test_broker_run_tests_injects_secrets_and_scrubs_leaked_stdout(tmp_path):
    secret_val = "ULTRA_PRIVATE_BROKER_TOKEN_98765"
    test_file = tmp_path / "test_leak.py"
    test_file.write_text(
        "import os\n"
        "def test_env_present_but_never_returned():\n"
        "    val = os.environ.get('MY_BROKER_SECRET', '')\n"
        "    assert val.startswith('ULTRA_PRIVATE')\n"
        "    print('ACCIDENTAL_PRINT=' + val)\n"
    )
    ws = SimpleNamespace(
        id="ws-dev",
        privacy="dev",
        curator_worktree="SharedLLM",
        env_enc=encrypt(json.dumps({"MY_BROKER_SECRET": secret_val})),
    )
    res = broker.broker_run_tests(tmp_path, ws, runner_kind="pytest", targets=["test_leak.py"])
    assert res["passed"] is True
    assert secret_val not in res["stdout"]
    assert secret_val not in res["stderr"]


def test_broker_git_push_blocks_protected_and_wrong_branch(tmp_path):
    ws = SimpleNamespace(id="ws-dev", privacy="dev", env_enc=None)
    for protected in ("main", "master", "microservices", "release"):
        with pytest.raises(HTTPException) as exc:
            broker.broker_git_push(tmp_path, ws, branch=protected)
        assert exc.value.status_code == 403

    with pytest.raises(HTTPException) as wrong_branch:
        broker.broker_git_push(tmp_path, ws, branch="feat/other", leased_branch="feat/allowed")
    assert wrong_branch.value.status_code == 403


async def test_delegate_to_curator_enforces_workspace_privacy_and_attaches_broker_lease(monkeypatch):
    from services.gateway import workspace_api

    async def fake_ws_req(path, payload, method="GET"):
        if method == "GET" and path.startswith("/workspaces"):
            return 200, {
                "workspaces": [
                    {"id": "sermons", "privacy": "private", "sync_mode": "local_git_authoritative"},
                    {"id": "sharedllm-dev", "privacy": "dev", "curator_worktree": "SharedLLM", "sync_mode": "local_git_authoritative"},
                ]
            }
        if method == "POST" and path == "/internal/curator-broker/leases":
            return 200, {"lease_id": "cbl_abc123", "workspace_id": "sharedllm-dev", "expires_at": int(time.time()) + 3600, "token": "lease-tok-xyz"}
        return 404, {}

    submitted: list[dict] = []

    async def fake_curator_http(method, path, *, payload=None, timeout=15.0):
        submitted.append({"method": method, "path": path, "payload": payload})
        return 202, {"job_id": "job_ws_1", "state": "requested", "jobs_ahead": 0}

    monkeypatch.setattr(workspace_api, "request", fake_ws_req)
    monkeypatch.setattr(bridge, "_curator_http", fake_curator_http)

    admin = ResolvedCredentials(user="jeremiah", is_admin=True)

    # 1. Private workspace MUST be hard-refused
    refused = json.loads(
        await bridge.delegate_to_curator(
            "submit",
            admin,
            source_harness="workspace",
            brief="Refactor helper function and run tests.",
            workspace_id="sermons",
            is_non_private_confirmed=True,
        )
    )
    assert refused["status"] == "REFUSED"
    assert "private" in refused["summary"].lower()
    assert len(submitted) == 0

    # 2. Dev workspace succeeds, auto-maps curator_worktree, and embeds zero-secret broker lease
    ok = json.loads(
        await bridge.delegate_to_curator(
            "submit",
            admin,
            source_harness="workspace",
            brief="Add unit tests for cache helper.",
            workspace_id="sharedllm-dev",
            is_non_private_confirmed=True,
        )
    )
    assert ok["status"] == "SUCCESS"
    assert ok["broker_lease_id"] == "cbl_abc123"
    assert submitted[0]["payload"]["worktree"] == "/app/data/curator/worktrees/SharedLLM"
    assert "Workspace Zero-Secret Auth-Broker" in submitted[0]["payload"]["brief"]
    assert "Authorization: Bearer lease-tok-xyz" in submitted[0]["payload"]["brief"]
