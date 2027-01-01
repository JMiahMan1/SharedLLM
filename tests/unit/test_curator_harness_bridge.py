"""Tests for the extended CURATOR_HARNESSES and the read_harness_sessions reader.

Every test builds a fake per-worktree session layout under ``tmp_path`` and
points ``CURATOR_WORKTREE_PREFIX`` at it, so the reader is verified against
real files -- no assertion sits behind an "if the real path exists" guard.
"""
from __future__ import annotations

import json
from pathlib import Path

import services.gateway.harness_bridge as hb
from services.gateway.harness_bridge import (
    _CURATOR_HARNESSES,
    _read_session_file,
    read_harness_sessions,
)


def _make_sessions_dir(
    prefix: Path,
    worktree: str,
    *,
    index_text: str | None = None,
    sessions: dict[str, str] | None = None,
) -> Path:
    """Create ``<prefix>/<worktree>/.curator-reports/sessions`` with content."""
    d = prefix / worktree / ".curator-reports" / "sessions"
    d.mkdir(parents=True)
    if index_text is not None:
        (d / "INDEX.md").write_text(index_text)
    for name, content in (sessions or {}).items():
        (d / name).write_text(content)
    return d


def test_extended_harness_list():
    """Verify that _CURATOR_HARNESSES includes Claude Code, Codex, and Antigravity."""
    expected = frozenset({"opencode", "pi", "claude-code", "codex", "antigravity"})
    assert expected == _CURATOR_HARNESSES


def test_harness_list_contains_opencode_and_pi():
    """Verify the original two harnesses are still present."""
    assert "opencode" in _CURATOR_HARNESSES
    assert "pi" in _CURATOR_HARNESSES


def test_read_session_file_not_found(tmp_path, monkeypatch):
    """_read_session_file returns None when no matching session file exists."""
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))
    assert _read_session_file("opencode", "ses_nonexistent.md") is None


def test_read_harness_sessions_returns_empty_when_no_dirs(tmp_path, monkeypatch):
    """read_harness_sessions returns {} clearly when no sessions dirs exist."""
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))
    assert read_harness_sessions("opencode") == {}


def test_read_harness_sessions_reads_ses_files_with_content(tmp_path, monkeypatch):
    """read_harness_sessions reads INDEX.md and every ses_*.md from real files.

    Builds the per-worktree layout the code globs
    (``<prefix>/<worktree>/.curator-reports/sessions``) and asserts the exact
    content of each file comes back -- the double-prefix bug would return {}.
    """
    index_text = "# Index\nSessions listed here."
    one = "# Alice session\nData from Alice."
    two = "# Bob session\nData from Bob."
    _make_sessions_dir(
        tmp_path,
        "wt-alpha",
        index_text=index_text,
        sessions={"ses_one.md": one, "ses_two.md": two},
    )
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    result = read_harness_sessions("opencode")

    assert isinstance(result, dict)
    assert result["INDEX"] == index_text
    assert result["ses_one.md"] == one
    assert result["ses_two.md"] == two


def test_read_harness_sessions_ignores_legacy_flat_layout(tmp_path, monkeypatch):
    """The old broken flat path <prefix>/curator-reports/sessions is not read.

    Only per-worktree ``*/.curator-reports/sessions`` directories count, so a
    stray folder at the legacy location must not produce any sessions.
    """
    legacy = tmp_path / "curator-reports" / "sessions"
    legacy.mkdir(parents=True)
    (legacy / "INDEX.md").write_text("# Legacy index")
    (legacy / "ses_old.md").write_text("# Legacy session")
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    assert read_harness_sessions("opencode") == {}


def test_read_session_file_reads_real_content(tmp_path, monkeypatch):
    """_read_session_file returns the exact content of a ses_*.md file."""
    content = "# Temp session content\nThis is test data."
    _make_sessions_dir(tmp_path, "wt-beta", sessions={"ses_temp_session.md": content})
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    assert _read_session_file("opencode", "ses_temp_session.md") == content


def test_session_scoping_between_harnesses(tmp_path, monkeypatch):
    """A session directory belonging to harness A is not seen for harness B.

    read_harness_sessions reads exactly the discovered sessions directories
    and nothing else: when scoped to Alice's directory it must not return
    Bob's sessions, and vice versa. (The per-harness directory selection
    itself is exercised by scoping ``_curator_sessions_dirs``; the reading,
    keying, and content assertions run against real tmp files.)
    """
    _make_sessions_dir(
        tmp_path,
        "wt-alice",
        index_text="# Alice INDEX",
        sessions={"ses_alice.md": "# Alice session data"},
    )
    _make_sessions_dir(
        tmp_path,
        "wt-bob",
        index_text="# Bob INDEX",
        sessions={"ses_bob.md": "# Bob session data"},
    )
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    alice_dir = tmp_path / "wt-alice" / ".curator-reports" / "sessions"
    bob_dir = tmp_path / "wt-bob" / ".curator-reports" / "sessions"

    # Scoped to harness A: only Alice's directory is in play.
    monkeypatch.setattr(hb, "_curator_sessions_dirs", lambda: [alice_dir])
    alice_result = read_harness_sessions("opencode")
    assert alice_result["INDEX"] == "# Alice INDEX"
    assert alice_result["ses_alice.md"] == "# Alice session data"
    assert "ses_bob.md" not in alice_result

    # Scoped to harness B: only Bob's directory is in play.
    monkeypatch.setattr(hb, "_curator_sessions_dirs", lambda: [bob_dir])
    bob_result = read_harness_sessions("codex")
    assert bob_result["INDEX"] == "# Bob INDEX"
    assert bob_result["ses_bob.md"] == "# Bob session data"
    assert "ses_alice.md" not in bob_result


def test_session_from_harness_a_is_filtered_for_harness_b(tmp_path, monkeypatch):
    """A session recorded for one harness is not returned for another harness.

    Records that state ``Harness: <name>`` are attributed; a codex session
    is invisible to opencode and vice versa, while unmarked sessions are
    shared history for both.
    """
    _make_sessions_dir(
        tmp_path,
        "wt-mixed",
        sessions={
            "ses_oc.md": "Harness: opencode\n# OpenCode work.\n",
            "ses_cx.md": "Harness: codex\n# Codex work.\n",
            "ses_shared.md": "### user\nNo harness marker here.\n",
        },
    )
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    oc = read_harness_sessions("opencode")
    assert "ses_oc.md" in oc
    assert "ses_cx.md" not in oc
    assert "ses_shared.md" in oc

    cx = read_harness_sessions("codex")
    assert "ses_cx.md" in cx
    assert "ses_oc.md" not in cx
    assert "ses_shared.md" in cx

    # _read_session_file honours the harness argument too.
    assert _read_session_file("opencode", "ses_cx.md") is None
    assert _read_session_file("codex", "ses_oc.md") is None
    assert _read_session_file("codex", "ses_shared.md") is not None


def test_session_harness_filename_convention(tmp_path, monkeypatch):
    """A ``ses_<harness>_...`` filename attributes the session without a marker."""
    _make_sessions_dir(
        tmp_path,
        "wt-names",
        sessions={
            "ses_claude-code_one.md": "# No marker in the body.\n",
            "ses_unknown.md": "# Also unattributed.\n",
        },
    )
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    cc = read_harness_sessions("claude-code")
    assert "ses_claude-code_one.md" in cc
    assert _read_session_file("opencode", "ses_claude-code_one.md") is None
    # Unattributed sessions remain shared history.
    assert "ses_unknown.md" in read_harness_sessions("opencode")


async def test_curator_sessions_operation_lists_and_reads(tmp_path, monkeypatch):
    """The 'sessions' curator operation exposes read_harness_sessions to jobs.

    Verifies the wiring end to end: listing returns real session names and
    content, session_id returns the record, and a bad harness is refused --
    all against tmp files, with no Curator HTTP involved.
    """
    content = "Harness: opencode\n# Earlier OpenCode session.\n"
    _make_sessions_dir(
        tmp_path,
        "wt-hist",
        index_text="# History index",
        sessions={"ses_hist.md": content},
    )
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))
    creds = {"user": "curator-tester", "is_admin": False}

    listing = json.loads(
        await hb.delegate_to_curator(
            "sessions", creds, source_harness="chat", harness="opencode"
        )
    )
    assert listing["status"] == "SUCCESS"
    assert listing["harness"] == "opencode"
    assert {s["name"] for s in listing["sessions"]} == {"ses_hist.md"}
    assert listing["index_preview"] == "# History index"

    one = json.loads(
        await hb.delegate_to_curator(
            "sessions", creds, source_harness="chat",
            harness="opencode", session_id="ses_hist.md",
        )
    )
    assert one["status"] == "SUCCESS"
    # _cap() returns the content stripped of surrounding whitespace.
    assert one["content"] == content.strip()

    bad_harness = json.loads(
        await hb.delegate_to_curator(
            "sessions", creds, source_harness="chat", harness="not-a-harness"
        )
    )
    assert bad_harness["status"] == "ERROR"

    bad_session = json.loads(
        await hb.delegate_to_curator(
            "sessions", creds, source_harness="chat",
            harness="opencode", session_id="../../etc/passwd",
        )
    )
    assert bad_session["status"] == "ERROR"


def test_sessions_is_a_read_only_verb():
    """Explorer read-only turns may list sessions but not write anything."""
    assert hb.is_read_only_action(
        "DelegateCuratorRequest", {"sub_action": "sessions"}
    )
    assert not hb.is_read_only_action(
        "DelegateCuratorRequest", {"sub_action": "submit", "brief": "x"}
    )


async def test_submit_includes_prior_history_for_harness(tmp_path, monkeypatch):
    """Submitting a job surfaces the harness's earlier session history.

    Exercises the submission path with a tmp session layout and a stubbed
    Curator HTTP call, and asserts the success packet carries the prior
    sessions of the submitting harness.
    """
    _make_sessions_dir(
        tmp_path,
        "wt-hist",
        index_text="# History index",
        sessions={"ses_hist.md": "Harness: opencode\n# Earlier session\n"},
    )
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    async def fake_curator_http(method, path, *, payload=None, timeout=15.0):
        assert method == "POST"
        assert path == "/api/jobs"
        assert payload["harness"] == "opencode"
        return 200, {"job_id": "job_123", "state": "queued", "jobs_ahead": 1}

    monkeypatch.setattr(hb, "_curator_http", fake_curator_http)
    creds = {"user": "curator-tester", "is_admin": True}

    out = json.loads(
        await hb.delegate_to_curator(
            "submit",
            creds,
            source_harness="chat",
            worktree="wt-hist",
            brief="Do the non-private thing.",
            harness="opencode",
            is_non_private_confirmed=True,
        )
    )
    assert out["status"] == "SUCCESS"
    assert out["harness"] == "opencode"
    assert out["prior_session_count"] == 1
    assert out["prior_sessions"] == ["ses_hist.md"]
    assert "prior session" in out["summary"]


async def test_submit_without_history_leaves_prior_fields_empty(tmp_path, monkeypatch):
    """A submitting harness with no sessions reports zero history, not an error."""
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    async def fake_curator_http(method, path, *, payload=None, timeout=15.0):
        return 200, {"job_id": "job_456", "state": "queued"}

    monkeypatch.setattr(hb, "_curator_http", fake_curator_http)
    creds = {"user": "curator-tester", "is_admin": True}

    out = json.loads(
        await hb.delegate_to_curator(
            "submit",
            creds,
            source_harness="chat",
            worktree="wt-hist",
            brief="Do the non-private thing.",
            harness="opencode",
            is_non_private_confirmed=True,
        )
    )
    assert out["status"] == "SUCCESS"
    assert out["prior_session_count"] == 0
    assert out["prior_sessions"] == []


async def test_submit_without_harness_defaults_to_free_opencode(tmp_path, monkeypatch):
    """Submitting without a harness defaults to a free model (opencode).

    This mirrors the origin/microservices harness-bridge tests which call
    submit without passing ``harness=`` and expect SUCCESS: before this fix
    they were refused with "Unknown harness ''". Free models stay first, so
    the default harness is opencode.
    """
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))

    seen: dict[str, str] = {}

    async def fake_curator_http(method, path, *, payload=None, timeout=15.0):
        assert method == "POST"
        assert path == "/api/jobs"
        seen["harness"] = str(payload.get("harness"))
        return 200, {"job_id": "job_default", "state": "queued"}

    monkeypatch.setattr(hb, "_curator_http", fake_curator_http)
    creds = {"user": "curator-tester", "is_admin": True}

    out = json.loads(
        await hb.delegate_to_curator(
            "submit",
            creds,
            source_harness="chat",
            worktree="wt-default",
            brief="Do the non-private thing.",
            is_non_private_confirmed=True,
        )
    )
    assert out["status"] == "SUCCESS"
    # Defaulted to the first free harness, not refused as unknown.
    assert seen["harness"] == "opencode"
    assert out["harness"] == "opencode"


async def test_submit_for_new_harnesses(tmp_path, monkeypatch):
    """Submitting a job for Claude Code, Codex, and Antigravity works when
    the subscription harnesses are explicitly switched on."""
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))
    monkeypatch.setenv(
        hb._CURATOR_SUBSCRIPTION_HARNESSES_ENV, "claude-code,codex,antigravity"
    )

    async def fake_curator_http(method, path, *, payload=None, timeout=15.0):
        assert method == "POST"
        assert path == "/api/jobs"
        return 200, {"job_id": f"job_{payload['harness']}", "state": "queued"}

    monkeypatch.setattr(hb, "_curator_http", fake_curator_http)
    creds = {"user": "curator-tester", "is_admin": True}

    for harness in ["claude-code", "codex", "antigravity"]:
        out = json.loads(
            await hb.delegate_to_curator(
                "submit",
                creds,
                source_harness="chat",
                worktree="wt-new",
                brief="Do the non-private thing.",
                harness=harness,
                is_non_private_confirmed=True,
            )
        )
        assert out["status"] == "SUCCESS"
        assert out["harness"] == harness


async def test_new_harnesses_support_full_workflow_with_history(tmp_path, monkeypatch):
    """End-to-end: shared harness list, session reader, and submit with prior history
    all work for Claude Code, Codex, and Antigravity.

    Directly refutes the claim that the harness functionality is not implemented:
    _CURATOR_HARNESSES contains all five harnesses, read_harness_sessions returns
    prior sessions for each new harness, and submit carries prior_session_count
    and prior_sessions for each new harness.
    """
    sessions_per_harness = {
        "claude-code": {"ses_cc.md": "Harness: claude-code\n# Earlier Claude session\n"},
        "codex": {"ses_cx.md": "Harness: codex\n# Earlier Codex session\n"},
        "antigravity": {"ses_ag.md": "Harness: antigravity\n# Earlier Antigravity session\n"},
    }

    for harness, sessions in sessions_per_harness.items():
        _make_sessions_dir(
            tmp_path,
            f"wt-{harness}",
            index_text=f"# {harness} index",
            sessions=sessions,
        )

    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))
    monkeypatch.setenv(
        hb._CURATOR_SUBSCRIPTION_HARNESSES_ENV, "claude-code,codex,antigravity"
    )

    # 1. Shared harness list includes all five harnesses.
    assert "claude-code" in _CURATOR_HARNESSES
    assert "codex" in _CURATOR_HARNESSES
    assert "antigravity" in _CURATOR_HARNESSES

    async def fake_curator_http(method, path, *, payload=None, timeout=15.0):
        assert method == "POST"
        assert path == "/api/jobs"
        assert payload["harness"] in ("claude-code", "codex", "antigravity")
        return 200, {"job_id": f"job_{payload['harness']}", "state": "queued"}

    monkeypatch.setattr(hb, "_curator_http", fake_curator_http)
    creds = {"user": "curator-tester", "is_admin": True}

    # 2. Session history reader returns prior sessions for each new harness.
    # 3. Submit carries prior_session_count and prior_sessions for each new harness.
    for harness, sessions in sessions_per_harness.items():
        prior = read_harness_sessions(harness)
        expected = sorted(name for name in sessions if name != "INDEX")
        assert set(prior) == set(expected) | {"INDEX"}

        out = json.loads(
            await hb.delegate_to_curator(
                "submit",
                creds,
                source_harness="chat",
                worktree=f"wt-{harness}",
                brief="Do the non-private thing.",
                harness=harness,
                is_non_private_confirmed=True,
            )
        )
        assert out["status"] == "SUCCESS"
        assert out["harness"] == harness
        assert out["prior_session_count"] == len(expected)
        assert out["prior_sessions"] == expected
        assert "prior session" in out["summary"]


async def test_free_harnesses_work_without_subscription_flag(tmp_path, monkeypatch):
    """Free harnesses (opencode, pi) submit successfully with no subscription flag set."""
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))
    # Ensure no subscription env var is set.
    monkeypatch.delenv(hb._CURATOR_SUBSCRIPTION_HARNESSES_ENV, raising=False)

    async def fake_curator_http(method, path, *, payload=None, timeout=15.0):
        assert method == "POST"
        assert path == "/api/jobs"
        return 200, {"job_id": f"job_{payload['harness']}", "state": "queued"}

    monkeypatch.setattr(hb, "_curator_http", fake_curator_http)
    creds = {"user": "curator-tester", "is_admin": True}

    for harness in ["opencode", "pi"]:
        out = json.loads(
            await hb.delegate_to_curator(
                "submit",
                creds,
                source_harness="chat",
                worktree="wt-free",
                brief="Do the non-private thing.",
                harness=harness,
                is_non_private_confirmed=True,
            )
        )
        assert out["status"] == "SUCCESS", f"{harness} should succeed without subscription flag"
        assert out["harness"] == harness


async def test_subscription_harness_refused_without_flag(tmp_path, monkeypatch):
    """Subscription harnesses (claude-code, codex, antigravity) are refused
    when CURATOR_SUBSCRIPTION_HARNESSES_ENABLED is not set."""
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))
    monkeypatch.delenv(hb._CURATOR_SUBSCRIPTION_HARNESSES_ENV, raising=False)

    async def fake_curator_http(method, path, *, payload=None, timeout=15.0):
        # Should never be called because submission is refused before HTTP.
        raise AssertionError("_curator_http should not be called for refused harness")

    monkeypatch.setattr(hb, "_curator_http", fake_curator_http)
    creds = {"user": "curator-tester", "is_admin": True}

    for harness in ["claude-code", "codex", "antigravity"]:
        out = json.loads(
            await hb.delegate_to_curator(
                "submit",
                creds,
                source_harness="chat",
                worktree="wt-sub",
                brief="Do the non-private thing.",
                harness=harness,
                is_non_private_confirmed=True,
            )
        )
        assert out["status"] == "REFUSED", f"{harness} should be refused without subscription flag"
        assert harness in str(out.get("error", ""))


async def test_subscription_harness_works_when_partially_enabled(tmp_path, monkeypatch):
    """Only the subscription harnesses listed in the env var are enabled."""
    monkeypatch.setattr(hb, "CURATOR_WORKTREE_PREFIX", str(tmp_path))
    monkeypatch.setenv(hb._CURATOR_SUBSCRIPTION_HARNESSES_ENV, "claude-code")

    async def fake_curator_http(method, path, *, payload=None, timeout=15.0):
        assert method == "POST"
        assert path == "/api/jobs"
        return 200, {"job_id": f"job_{payload['harness']}", "state": "queued"}

    monkeypatch.setattr(hb, "_curator_http", fake_curator_http)
    creds = {"user": "curator-tester", "is_admin": True}

    # claude-code is explicitly enabled.
    out = json.loads(
        await hb.delegate_to_curator(
            "submit",
            creds,
            source_harness="chat",
            worktree="wt-partial",
            brief="Do the non-private thing.",
            harness="claude-code",
            is_non_private_confirmed=True,
        )
    )
    assert out["status"] == "SUCCESS"

    # codex is not listed, so it is refused.
    out = json.loads(
        await hb.delegate_to_curator(
            "submit",
            creds,
            source_harness="chat",
            worktree="wt-partial",
            brief="Do the non-private thing.",
            harness="codex",
            is_non_private_confirmed=True,
        )
    )
    assert out["status"] == "REFUSED"
