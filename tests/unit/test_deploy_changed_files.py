"""deploy_remote.sh must notice files that changed but are not being deployed.

A deploy ran with "identity gateway ui" for a version that also changed the
Caddyfile. Everything reported OK, but Caddy went on with the old routes, so a
new feature did not work on the live site until "caddy" was deployed too. The
guards pinned here:

* the Caddyfile the RUNNING container serves is compared with the one of the
  version being deployed; when it differs and caddy is not in the deploy list,
  caddy is added and that is said;
* every other service whose files changed between the running version and the
  new one, and which is not in the list, is warned about ("Changed but not
  deployed: ...") at the start and again as the last line -- never added;
* the file-to-service mapping is built_from(), the script's own, not a second
  hardcoded list;
* at the end, the deploy fails when the running Caddy does not really have the
  new Caddyfile;
* --dry-run shows both checks without changing anything.

The checks run against a real temporary git repo with fake ``ssh`` and
``docker`` commands in PATH, in the style of the other deploy_remote tests.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "deploy_remote.sh"


def _source(name: str) -> str:
    """One shell function, whole, as the script defines it."""
    text = SCRIPT.read_text()
    start = text.index(f"{name}() {{")
    end = text.index("\n}\n", start) + len("\n}\n")
    return text[start:end]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> dict[str, str]:
    """A repo with two commits:

    c1 (the "running" version): old Caddyfile, gateway, homehub, execution.
    c2 (HEAD, the version being deployed): new Caddyfile, homehub changed.

    So between the running version and the new one: the Caddyfile changed and
    homehub changed; gateway and execution did not.
    """
    work = tmp_path / "repo"
    work.mkdir()
    _git(work, "init", "-q")
    _git(work, "config", "user.email", "test@example.com")
    _git(work, "config", "user.name", "Test")

    def commit(name: str, files: dict[str, str]) -> None:
        for path, content in files.items():
            f = work / path
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(content)
        _git(work, "add", ".")
        _git(work, "commit", "-q", "-m", name)

    commit("c1", {
        "Caddyfile": "old routes\n",
        "services/gateway/x.py": "g1\n",
        "services/homehub/x.py": "h1\n",
        "services/execution/x.py": "e1\n",
    })
    c1 = _git(work, "rev-parse", "HEAD")
    commit("c2", {
        "Caddyfile": "new routes\n",
        "services/homehub/x.py": "h2\n",
    })
    return {"dir": str(work), "c1": c1, "c2": _git(work, "rev-parse", "HEAD")}


@pytest.fixture
def fakebin(tmp_path: Path, repo: dict[str, str]) -> Path:
    """Fake ssh and docker in PATH, driven by two fixture files:

    * running_sha: the commit the host runs (its git rev-parse HEAD);
    * running_caddyfile: what the caddy container serves.

    Defaults: the host runs c1 and its caddy container serves the old
    Caddyfile. Tests overwrite the fixture files to stage other states.
    Every remote command ssh is asked to run is appended to calls.log, so a
    test can prove nothing mutating was attempted.
    """
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    (fixtures / "running_sha").write_text(repo["c1"])
    (fixtures / "running_caddyfile").write_text("old routes\n")
    (fixtures / "revisions").write_text("")
    (fixtures / "calls.log").write_text("")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "ssh").write_text(
        "#!/bin/bash\n"
        'cmd="${!#}"\n'
        f'printf "%s\\n" "$cmd" >> "{fixtures}/calls.log"\n'
        'case "$cmd" in\n'
        '    *"git rev-parse HEAD"*)\n'
        f'        cat "{fixtures}/running_sha"\n'
        '        ;;\n'
        '    *docker*)\n'
        '        bash -c "$cmd"\n'
        '        ;;\n'
        '    *)\n'
        '        echo "fake-ssh: unhandled remote command: $cmd" >&2\n'
        '        exit 0\n'
        '        ;;\n'
        'esac\n'
    )
    (bin_dir / "ssh").chmod(0o755)
    (bin_dir / "docker").write_text(
        "#!/bin/bash\n"
        f'printf "docker %s\\n" "$*" >> "{fixtures}/calls.log"\n'
        'if [ "$1" = "ps" ]; then\n'
        f'    cat "{fixtures}/revisions"\n'
        '    exit 0\n'
        'fi\n'
        'if [ "$1" = "exec" ] && [ "$2" = "sharedllm_caddy" ] && [ "$3" = "cat" ]; then\n'
        f'    cat "{fixtures}/running_caddyfile"\n'
        '    exit 0\n'
        'fi\n'
        'echo "fake-docker: unhandled: $*" >&2\n'
        'exit 1\n'
    )
    (bin_dir / "docker").chmod(0o755)
    return bin_dir


def _run_checks(repo: dict[str, str], fakebin: Path, services: str, *extra: str) -> subprocess.CompletedProcess:
    """Run the script's own check functions against the fake host."""
    harness = (
        "set -euo pipefail\n"
        f"export PATH='{fakebin}':$PATH\n"
        "SSH_OPTS=\"-o BatchMode=yes\"\n"
        + _source("built_from") + "\n"
        + _source("check_changed_services") + "\n"
        + f'SERVICES="{services}"\n'
        + "check_changed_services host dir\n"
        + 'echo "RESULT_SERVICES=$SERVICES"\n'
        + 'echo "RESULT_CHANGED=${CHANGED_NOT_DEPLOYED:-}"\n'
    )
    for name in extra:
        harness += f"{name}\n"
    return subprocess.run(
        ["bash", "-c", harness], cwd=repo["dir"], capture_output=True, text=True,
    )


def _calls(fakebin: Path) -> str:
    return (fakebin.parent / "fixtures" / "calls.log").read_text()


def _result(out: subprocess.CompletedProcess, prefix: str) -> str:
    """One RESULT_ line from a check harness run."""
    return next(line for line in out.stdout.splitlines() if line.startswith(prefix))


# ---------------------------------------------------------------- point 1

def test_caddyfile_changed_and_not_listed_is_added_and_said(repo, fakebin):
    out = _run_checks(repo, fakebin, "gateway")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "adding caddy" in out.stdout
    assert "caddy" in _result(out, "RESULT_SERVICES="), out.stdout


def test_caddyfile_changed_and_listed_is_not_added_twice(repo, fakebin):
    out = _run_checks(repo, fakebin, "gateway caddy")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "adding caddy" not in out.stdout
    assert _result(out, "RESULT_SERVICES=").count("caddy") == 1, out.stdout


def test_caddyfile_not_changed_adds_nothing(repo, fakebin):
    # The host already runs HEAD: nothing changed anywhere.
    fixtures = fakebin.parent / "fixtures"
    (fixtures / "running_sha").write_text(repo["c2"])
    (fixtures / "running_caddyfile").write_text("new routes\n")
    out = _run_checks(repo, fakebin, "gateway")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "adding caddy" not in out.stdout
    assert "Changed but not deployed" not in out.stdout


def test_another_changed_service_is_warned_about_but_never_added(repo, fakebin):
    out = _run_checks(repo, fakebin, "gateway caddy")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "Changed but not deployed: homehub" in out.stdout
    assert "homehub" not in _result(out, "RESULT_SERVICES="), out.stdout
    assert _result(out, "RESULT_CHANGED=") == "RESULT_CHANGED=homehub", out.stdout


def test_a_service_skipped_by_an_earlier_deploy_is_still_named(repo, fakebin):
    # The checkout on the host is already on HEAD, the homehub container is not.
    fixtures = fakebin.parent / "fixtures"
    (fixtures / "running_sha").write_text(repo["c2"])
    (fixtures / "running_caddyfile").write_text("new routes\n")
    (fixtures / "revisions").write_text(f"sharedllm_gateway {repo['c2']}\nsharedllm_homehub {repo['c1']}\n")
    out = _run_checks(repo, fakebin, "gateway")
    assert _result(out, "RESULT_CHANGED=") == "RESULT_CHANGED=homehub", out.stdout + out.stderr


def test_a_service_already_on_the_new_image_is_not_named(repo, fakebin):
    fixtures = fakebin.parent / "fixtures"
    (fixtures / "revisions").write_text(f"sharedllm_homehub {repo['c2']}\n")
    out = _run_checks(repo, fakebin, "gateway caddy")
    assert _result(out, "RESULT_CHANGED=") == "RESULT_CHANGED=", out.stdout + out.stderr


def test_documents_and_tests_alone_are_not_named(repo, fakebin):
    work = Path(repo["dir"])
    for name in ("services/gateway/README.md", "services/gateway/tests/test_x.py"):
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text("x\n")
    _git(work, "add", ".")
    _git(work, "commit", "-q", "-m", "c3")
    out = _run_checks(repo, fakebin, "homehub caddy")
    assert _result(out, "RESULT_CHANGED=") == "RESULT_CHANGED=", out.stdout + out.stderr


def _resolve_branch(repo: dict[str, str], **env: str) -> subprocess.CompletedProcess:
    harness = (
        "set -euo pipefail\n" + _source("resolve_deploy_branch")
        + '\nresolve_deploy_branch\necho "RESULT_BRANCH=$BRANCH"\n'
    )
    clean = {k: v for k, v in os.environ.items() if k != "DEPLOY_BRANCH"}
    return subprocess.run(
        ["bash", "-c", harness], cwd=repo["dir"], capture_output=True, text=True, env={**clean, **env},
    )


def test_a_branch_github_does_not_have_is_refused_at_once(repo, tmp_path):
    work, origin = Path(repo["dir"]), tmp_path / "origin.git"
    _git(work, "branch", "-M", "microservices")
    subprocess.run(["git", "clone", "-q", "--bare", str(work), str(origin)], check=True)
    _git(work, "remote", "add", "origin", str(origin))

    assert "RESULT_BRANCH=microservices" in _resolve_branch(repo).stdout
    _git(work, "switch", "-q", "-c", "only-here")
    refused = _resolve_branch(repo)
    assert refused.returncode != 0
    assert "'only-here' is not on GitHub" in refused.stdout
    assert "RESULT_BRANCH=microservices" in _resolve_branch(repo, DEPLOY_BRANCH="microservices").stdout
    _git(work, "switch", "-q", "--detach")
    assert "RESULT_BRANCH=microservices" in _resolve_branch(repo).stdout


def test_the_check_uses_built_from_and_no_second_service_list():
    src = _source("check_changed_services")
    assert "built_from" in src, "the check must map files to services with built_from()"
    for name in ("homehub", "execution", "identity", "gateway"):
        assert name not in src, f"a hardcoded service list is back: {name!r} in check_changed_services"


# ---------------------------------------------------------------- point 2

def _run_verify_caddyfile(repo: dict[str, str], fakebin: Path) -> subprocess.CompletedProcess:
    """Run the script's own verify_running_caddyfile in its default (fail) mode."""
    harness = (
        "set -euo pipefail\n"
        f"export PATH='{fakebin}':$PATH\n"
        "SSH_OPTS=\"-o BatchMode=yes\"\n"
        + _source("verify_running_caddyfile") + "\n"
        + "verify_running_caddyfile host\n"
    )
    return subprocess.run(["bash", "-c", harness], cwd=repo["dir"], capture_output=True, text=True)


def test_caddy_still_old_after_the_deploy_fails_the_deploy(repo, fakebin):
    # The deploy finished but the container still serves the old Caddyfile.
    out = _run_verify_caddyfile(repo, fakebin)
    assert out.returncode != 0, out.stdout + out.stderr
    assert "Caddyfile" in out.stdout + out.stderr


def test_caddy_serving_the_new_file_passes(repo, fakebin):
    # Same fixtures, but the container serves what HEAD has.
    (fakebin.parent / "fixtures" / "running_caddyfile").write_text("new routes\n")
    out = _run_verify_caddyfile(repo, fakebin)
    assert out.returncode == 0, out.stdout + out.stderr


def test_the_verdict_checks_the_running_caddy_before_ok():
    text = SCRIPT.read_text()
    verdict = text[text.rindex('DEPLOY_STEP="verifying image revisions"'):]
    assert "verify_running_caddyfile" in verdict
    assert verdict.index("verify_running_caddyfile") < verdict.index("[OK] Deployment Verification Successful.")
    # The changed-but-not-deployed warning is the last line of a good deploy.
    tail = verdict[:verdict.index("[OK] Deployment Verification Successful.")]
    assert "Changed but not deployed" in tail


# ---------------------------------------------------------------- --dry-run tests

def _run_dry_run(repo: dict[str, str], fakebin: Path, services: str) -> subprocess.CompletedProcess:
    """Run the real script with --dry-run against the fake host.

    The script itself is invoked (not a reconstruction of its dry-run
    section), so the test pins the mode the operator gets: both checks are
    shown and nothing on the host is touched. Every remote command the run
    attempts is logged to calls.log by the fake ssh, so a test can prove no
    mutating command was ever sent.
    """
    env = {**os.environ, "PATH": f"{fakebin}:{os.environ['PATH']}"}
    return subprocess.run(
        ["bash", str(SCRIPT), "--dry-run", "host", "dir", *services.split()],
        cwd=repo["dir"], capture_output=True, text=True, env=env,
    )


def test_dry_run_shows_caddyfile_changed_warning(repo, fakebin):
    """--dry-run shows when the Caddyfile changed but caddy is not listed."""
    out = _run_dry_run(repo, fakebin, "gateway")
    assert out.returncode == 0, out.stdout + out.stderr
    # --dry-run should show that caddy would be added
    assert "adding caddy to the deploy" in out.stdout
    # The SERVICES should now include caddy (the check adds it)
    assert "gateway caddy" in out.stdout
    # ...and it must have changed nothing on the host: every remote command the
    # fake ssh saw is logged, and none of them may be a mutating deploy step.
    calls = _calls(fakebin)
    assert calls, "the dry run should have read the host's state over ssh"
    for mutating in ("compose", "mkdir", "rm ", "cat >"):
        assert mutating not in calls, f"--dry-run sent a mutating command: {mutating!r}"


def test_dry_run_shows_other_changed_services(repo, fakebin):
    """--dry-run shows other changed services but does not add them."""
    out = _run_dry_run(repo, fakebin, "gateway caddy")
    assert out.returncode == 0, out.stdout + out.stderr
    assert "Changed but not deployed: homehub" in out.stdout


def test_dry_run_passes_when_caddy_has_new_file(repo, fakebin):
    """--dry-run passes when running Caddy serves the new Caddyfile."""
    # The container serves what HEAD has
    (fakebin.parent / "fixtures" / "running_caddyfile").write_text("new routes\n")
    out = _run_dry_run(repo, fakebin, "gateway")
    assert out.returncode == 0, out.stdout + out.stderr
    # Should show success message about caddyfile
    assert "running Caddy serves the deployed Caddyfile" in out.stdout


def test_dry_run_warns_when_caddy_still_old(repo, fakebin):
    """--dry-run shows warning when running Caddy does not serve the new Caddyfile."""
    # The container still serves the old file
    fixtures = fakebin.parent / "fixtures"
    (fixtures / "running_sha").write_text(repo["c1"])
    (fixtures / "running_caddyfile").write_text("old routes\n")
    out = _run_dry_run(repo, fakebin, "gateway")
    # verify_running_caddyfile with 'report' mode returns 0 but prints warning
    assert "does not serve the deployed Caddyfile" in out.stdout
