"""scripts/changelog.py: which merged changes went live with a deploy, read from git."""
from __future__ import annotations

import importlib.util
import json
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "changelog.py"


def _load():
    spec = importlib.util.spec_from_file_location("changelog_script", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


changelog = _load()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME"):
        monkeypatch.setenv(key, "Alex")
    for key in ("GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.setenv(key, "alex@example.test")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    _git("init", "-q", "-b", "main")
    _commit("services/gateway/main.py", "Start")
    return tmp_path


def _git(*args):
    subprocess.run(["git", *args], check=True, capture_output=True)


def _commit(path, message):
    file = Path(path)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(file.read_text() + "x\n" if file.exists() else "x\n")
    _git("add", path)
    _git("commit", "-q", "-m", message)


def _merge(number, title, commits):
    _git("checkout", "-q", "-b", f"b{number}")
    for path, message in commits:
        _commit(path, message)
    _git("checkout", "-q", "main")
    _git("merge", "-q", "--no-ff", f"b{number}", "-m", f"Merge pull request #{number} from someone/b{number}", "-m", title)


def _deploy(services, *more):
    changelog.main(["--services", services, "--file", "log.json", *more])
    return json.loads(Path("log.json").read_text())["deploys"]


def test_a_change_appears_when_its_own_service_is_deployed(repo, capsys):
    _deploy("gateway ui")
    _merge(7, "The list scrolls again", [("services/ui/src/a.tsx", "fix(ui): the list scrolls\n\nIt stopped at ten.\n\nCo-Authored-By: X <x@example.test>")])
    _merge(8, "Faster answers", [("services/gateway/a.py", "Faster")])

    first = _deploy("gateway")[0]
    assert [c["title"] for c in first["changes"]] == ["Faster answers"]
    second = _deploy("ui")[0]
    assert [(c["title"], c["pr"], c["services"]) for c in second["changes"]] == [("The list scrolls again", 7, ["ui"])]
    assert second["changes"][0]["details"] == ["The list scrolls", "It stopped at ten."]
    assert capsys.readouterr().out.strip().endswith(second["id"])


def test_shared_code_counts_once_and_tests_and_docs_never(repo):
    _deploy("gateway ui")
    _merge(1, "Shared fix", [("services/common/http.py", "Shared")])
    _merge(2, "Only a test", [("services/ui/src/a.test.tsx", "T"), ("services/gateway/tests/test_a.py", "T"), ("docs/A.md", "D")])
    assert [c["title"] for c in _deploy("gateway ui")[0]["changes"]] == ["Shared fix"]
    assert _deploy("telemetry")[0]["changes"] == []


def test_a_failed_deploy_says_why_and_its_changes_wait_for_the_next(repo):
    _deploy("gateway")
    _merge(3, "New thing", [("services/gateway/b.py", "New")])
    failed = _deploy("gateway", "--outcome", "failed", "--reason", "No room on the disk")[0]
    assert (failed["outcome"], failed["reason"], failed["changes"]) == ("failed", "No room on the disk", [])
    assert [c["title"] for c in _deploy("gateway")[0]["changes"]] == ["New thing"]


def test_the_first_deploy_fills_in_the_recent_past(repo):
    _merge(4, "Earlier work", [("services/homehub/a.py", "Earlier")])
    deploys = _deploy("gateway")
    assert [c["title"] for d in deploys for c in d["changes"]] == ["Earlier work", "Start"]
