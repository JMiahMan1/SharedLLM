"""Repository-clone source tracking for citation validation (brief addenda).

Covers the generic clone handling: recognising ``git clone`` / ``gh repo clone``
commands, registering the cloned URL as a fetched source, aliasing blob/raw
GitHub URLs of files the mission read under the clone directory back to those
reads, and the end-to-end rule that a citation only validates for a repo the
mission actually cloned.
"""

from __future__ import annotations

from services.gateway import agent_loop, citations
from services.gateway import repo_clone_sources as rcs


def test_parse_git_clone_normalizes_the_url_and_target_dir():
    record = rcs.parse_git_clone("git clone https://github.com/acme/widgets.git widgets")
    assert record is not None
    assert record.url == "https://github.com/acme/widgets"
    assert record.target_dir == "widgets"
    assert record.ref is None


def test_parse_git_clone_reads_the_checked_out_ref():
    record = rcs.parse_git_clone("git clone -b v1.2.3 https://github.com/acme/widgets.git widgets")
    assert record is not None
    assert record.url == "https://github.com/acme/widgets"
    assert record.ref == "v1.2.3"


def test_parse_git_clone_accepts_gh_repo_clone():
    record = rcs.parse_git_clone("gh repo clone acme/widgets widgets")
    assert record is not None
    assert record.url == "https://github.com/acme/widgets"
    assert record.target_dir == "widgets"


def test_parse_git_clone_rejects_non_clone_commands():
    assert rcs.parse_git_clone("git status") is None
    assert rcs.parse_git_clone(None) is None


def test_normalize_repo_url_handles_shorthand_and_ssh_spellings():
    assert rcs.normalize_repo_url("https://github.com/acme/widgets.git") == "https://github.com/acme/widgets"
    assert rcs.normalize_repo_url("git@github.com:acme/widgets.git") == "https://github.com/acme/widgets"
    assert rcs.normalize_repo_url("acme/widgets") == "https://github.com/acme/widgets"
    assert rcs.normalize_repo_url("github.com/acme/widgets") == "https://github.com/acme/widgets"
    assert rcs.normalize_repo_url("not a repo url") is None


def test_register_clone_source_records_url_and_ssh_spellings():
    sources: dict[str, str] = {}
    persisted: list[dict] = []
    record = rcs.CloneRecord(url="https://github.com/acme/widgets", target_dir="widgets", ref="v1.2.3")
    keys = rcs.register_clone_source(
        sources,
        record,
        command_text="git clone -b v1.2.3 https://github.com/acme/widgets.git widgets",
        persisted=persisted,
    )
    assert len(keys) >= 2
    assert "https://github.com/acme/widgets" in sources
    assert "https://github.com/acme/widgets.git" in sources
    assert "git@github.com:acme/widgets.git" in sources
    assert any(entry.get("source") for entry in persisted)


def test_clone_read_citation_validates_only_the_read_lines():
    sources: dict[str, str] = {}
    record = rcs.CloneRecord(url="https://github.com/acme/widgets", target_dir="widgets", ref="v1.2.3")
    rcs.register_clone_source(sources, record, command_text="git clone https://github.com/acme/widgets.git widgets", persisted=[])

    path_key = citations.normalize_url("widgets/src/server.py")
    fetched = citations.record_source(
        sources,
        path_key,
        "one\ntwo\n" + citations.UNREAD_LINE + "\n" + citations.UNREAD_LINE + "\n" + citations.WORKSPACE_READ_TAIL,
    )
    assert fetched is not None
    aliases = rcs.remap_read_paths_after_clone(sources, [record], [path_key], persisted=[])
    assert aliases

    blob = "https://github.com/acme/widgets/blob/v1.2.3/src/server.py#L1-L2"
    alias_key = citations.normalize_url(blob)
    assert alias_key in sources
    assert citations.is_alias_source(sources[alias_key])
    assert citations._resolved_alias_target(sources, alias_key) == path_key

    inside = f"## Keepalive\n\nThe behaviour is documented in {blob}.\n"
    problems = citations.verify_citations(inside, sources, require_citations=True)
    assert not problems, [problem.message for problem in problems]

    outside = "## Keepalive\n\nThe behaviour is documented in https://github.com/acme/widgets/blob/v1.2.3/src/server.py#L3.\n"
    problems_outside = citations.verify_citations(outside, sources, require_citations=True)
    assert any(problem.kind == "unseen_line_source" for problem in problems_outside), [
        problem.message for problem in problems_outside
    ]


def test_cite_of_a_repo_that_was_never_cloned_still_fails():
    sources: dict[str, str] = {}
    problems = citations.verify_citations(
        "# According to https://github.com/acme/never-cloned/widgets/blob/main/src/a.py the behaviour differs.",
        sources,
        require_citations=True,
    )
    assert problems, "an un-cloned repository must stay unfetched"


def test_record_workspace_read_sources_registers_the_clone_and_its_reads():
    sources: dict[str, str] = {}
    clone_records: list[rcs.CloneRecord] = []
    command = (
        "git clone -b v1.2.3 https://github.com/acme/widgets.git widgets "
        "&& sed -n '1,2p' widgets/src/server.py"
    )
    exec_data = {
        "status": "SUCCESS",
        "detail": {"command": command, "stdout": "one\ntwo\n", "returncode": 0},
    }
    agent_loop.record_workspace_read_sources(
        exec_data,
        "workspaceshellrequest",
        {"command": command},
        sources,
        persisted=[],
        clone_records=clone_records,
    )
    assert len(clone_records) == 1
    assert clone_records[0].url == "https://github.com/acme/widgets"
    assert clone_records[0].ref == "v1.2.3"
    assert "https://github.com/acme/widgets" in sources
    read_key = citations.normalize_url("widgets/src/server.py")
    assert any(key.startswith("widgets/") for key in sources)

    # The clone + its read become citable: the blob URL of a read line resolves
    # to the workspace-read source that proved those lines.
    blob = "https://github.com/acme/widgets/blob/v1.2.3/src/server.py#L1-L2"
    alias_key = citations.normalize_url(blob)
    assert alias_key in sources
    assert citations.is_alias_source(sources[alias_key])
    assert citations._resolved_alias_target(sources, alias_key) == read_key
    inside = f"## Keepalive\n\nThe behaviour is documented in {blob}.\n"
    problems = citations.verify_citations(inside, sources, require_citations=True)
    assert not problems, [problem.message for problem in problems]
    outside = "## Keepalive\n\nThe behaviour is documented in https://github.com/acme/widgets/blob/v1.2.3/src/server.py#L3.\n"
    problems_outside = citations.verify_citations(outside, sources, require_citations=True)
    # The clone + sed read proved lines 1-2, so citing L3 (past the read window)
    # must fail; the recorded read content ends at line 2, which surfaces as line_range.
    assert problems_outside, [problem.message for problem in problems_outside]
    assert any(problem.kind == "line_range" for problem in problems_outside), [
        problem.message for problem in problems_outside
    ]


def test_update_clone_refs_points_the_record_at_the_checked_out_ref():
    records = [rcs.CloneRecord(url="https://github.com/acme/widgets", target_dir="widgets", ref=None)]
    updated = agent_loop.repo_clone_sources.update_clone_refs(
        records, agent_loop.repo_clone_sources.parse_git_checkout("git -C widgets checkout v9.9.9")
    )
    assert updated[0].ref == "v9.9.9"


def test_parse_git_clone_normalizes_dot_slash_target_dir():
    record = rcs.parse_git_clone("git clone https://github.com/org/repo ./repo")
    assert record is not None
    assert record.target_dir == "repo"


def test_parse_git_checkout_normalizes_dot_slash_paths():
    assert rcs.parse_git_checkout("cd ./repo && git checkout v2") == ("repo", "v2")
    assert rcs.parse_git_checkout("git -C ./repo checkout v2") == ("repo", "v2")
    assert rcs.parse_git_checkout("git checkout v2", cwd="./repo") == ("repo", "v2")


def test_remap_read_paths_after_clone_aliases_rel_path_and_handles_dot_slash_keys():
    sources: dict[str, str] = {}
    record = rcs.CloneRecord(url="https://github.com/acme/widgets", target_dir="repo", ref="main")
    path_key = "repo/services/execution/handlers/light.py"
    sources[path_key] = "line1\nline2\n"
    aliases = rcs.remap_read_paths_after_clone(sources, [record], ["./" + path_key], persisted=[])
    rel = "services/execution/handlers/light.py"
    rel_key = citations.normalize_url(rel)
    assert rel_key in sources
    assert citations.is_alias_source(sources[rel_key])
    assert citations._resolved_alias_target(sources, rel_key) == path_key
    assert rel_key in aliases


def test_clone_aliases_preserve_suffix_collapse_and_verify_all_citation_forms():
    from services.gateway.source_store import source_path

    sources: dict[str, str] = {}
    record = rcs.parse_git_clone(
        "git clone --branch microservices https://github.com/JMiahMan1/SharedLLM ./repo"
    )
    assert record is not None

    rcs.register_clone_source(sources, record)
    path_key = "repo/services/execution/handlers/light.py"
    citations.record_source(sources, path_key, "\n".join(f"line {n}" for n in range(1, 21)))
    rcs.remap_read_paths_after_clone(sources, [record], [path_key])

    persisted = source_path(path_key)
    citation_forms = [
        "services/execution/handlers/light.py:10",
        "repo/services/execution/handlers/light.py:10",
        persisted,
        f"{persisted}:10",
        "https://raw.githubusercontent.com/JMiahMan1/SharedLLM/microservices/services/execution/handlers/light.py#L10",
        "https://github.com/JMiahMan1/SharedLLM/blob/microservices/services/execution/handlers/light.py#L10",
    ]
    for citation in citation_forms:
        report = f"## Findings\n\nSee {citation}.\n"
        problems = citations.verify_citations(report, sources, require_citations=True)
        assert problems == [], (citation, [problem.message for problem in problems])

    sources_with_conflict = dict(sources)
    citations.record_source(
        sources_with_conflict, "repo/a/light.py", "\n".join(f"a {n}" for n in range(1, 21))
    )
    citations.record_source(
        sources_with_conflict, "repo/b/light.py", "\n".join(f"b {n}" for n in range(1, 21))
    )
    ambiguous = citations.verify_citations(
        "## Findings\n\nSee light.py:10.\n", sources_with_conflict, require_citations=True
    )
    assert ambiguous, "bare basename should remain ambiguous across distinct files"
    assert any(
        problem.kind in {"unfetched_line_source", "ambiguous_line_source"}
        for problem in ambiguous
    ) or any("ambiguous" in problem.message.lower() for problem in ambiguous)
