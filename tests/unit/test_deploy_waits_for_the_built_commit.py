"""deploy_remote.sh waits for the commit the images were built from.

A docs-only HEAD gets no "Build & Push Images" run (the workflow has a
`paths` filter), so waiting for HEAD hung every deploy for 15 minutes and then
failed. The paths the script looks at must stay the workflow's.
"""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "deploy_remote.sh"


def _workflow_paths() -> set[str]:
    text = (ROOT / ".github/workflows/build-images.yml").read_text()
    block = text.split("push:", 1)[1].split("pull_request:", 1)[0]
    return {p.rstrip("/*") for p in re.findall(r"-\s*'([^']+)'", block.split("paths:", 1)[1])}


def test_the_deploy_script_follows_the_build_workflows_paths():
    script = SCRIPT.read_text()
    m = re.search(r"EXPECT_SHA=\$\(git log -1 --format=%H HEAD -- (.+?) 2>/dev/null", script, re.S)
    assert m, "deploy_remote.sh no longer picks the built commit"
    script_paths = set(m.group(1).replace("\\\n", " ").split())
    assert script_paths == _workflow_paths()


def test_a_build_of_a_later_docs_only_commit_counts():
    """A code commit pushed with docs commits on top is built under the push's
    newest SHA (GitHub filters paths over the whole push), so the wait must
    accept every commit from the built one up to HEAD, not that SHA alone."""
    script = SCRIPT.read_text()
    assert 'git rev-list "${expect_sha}..HEAD"' in script
    assert "select(.headSha as $h | $shas | index($h))" in script


def test_wait_for_build_finds_run_only_in_unfiltered_list(tmp_path: Path):
    """GitHub's --branch filter can omit the finished run for the newest merge
    commit, so gh is queried without --branch and the run is selected by
    headSha + headBranch in jq. A fake gh that returns the run only without
    --branch must still lead to a successful wait."""
    # A real repo with one commit so `git rev-list "${expect_sha}..HEAD"` in
    # wait_for_build succeeds (it fails with set -euo pipefail otherwise).
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True)
    (repo / "x").write_text("c1")
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "c1"], check=True)
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=True,
    ).stdout.strip()

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # Fake gh: hides the run when --branch is used, returns it otherwise.
    gh_script = (
        "#!/bin/bash\n"
        'if [[ " $* " == *" --branch "* ]]; then echo "[]"; exit 0; fi\n'
        f'echo \'[{{"headSha":"{sha}","headBranch":"main","status":"completed","conclusion":"success","event":"push"}}]\'\n'
    )
    (bin_dir / "gh").write_text(gh_script)
    (bin_dir / "gh").chmod(0o755)
    # Fake sleep: instant no-op so the wait loop never actually waits.
    (bin_dir / "sleep").write_text("#!/bin/bash\nexit 0\n")
    (bin_dir / "sleep").chmod(0o755)

    text = SCRIPT.read_text()
    start = text.index("wait_for_build() {")
    end = text.index("\n}\n", start) + len("\n}\n")
    func = text[start:end]

    test_script = tmp_path / "test_wait.sh"
    test_script.write_text(
        "#!/bin/bash\n"
        "set -euo pipefail\n"
        f"PATH='{bin_dir}':$PATH\n"
        "export PATH\n"
        f"cd '{repo}'\n"
        + func
        + "\n"
        # Capture exit instead of actually exiting, so failure is observable.
        "captured_exit=\"\"\n"
        "exit() { captured_exit=\"${1:-0}\"; return 0; }\n"
        f"wait_for_build main {sha}\n"
        'if [ -z "$captured_exit" ]; then echo "WAIT_OK"; else echo "WAIT_FAIL $captured_exit"; fi\n'
        'echo "BUILT_SHA=$BUILT_SHA"\n'
    )
    test_script.chmod(0o755)

    result = subprocess.run(
        ["bash", str(test_script)], capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stderr
    assert "WAIT_OK" in result.stdout, result.stdout + result.stderr
    assert f"BUILT_SHA={sha}" in result.stdout, result.stdout + result.stderr
