"""The deploy scripts must not destroy host state or the whole stack.

Both defects here were found after the fact, in production, and neither is
visible from reading the happy path:

1. `.env` was synced with `cat >`, which truncates. It is untracked and
   gitignored, so the host's copy is the only record of anything set on the
   host, and every deploy silently replaced it with the developer's.

2. `docker compose up -d --force-recreate` was called with no service names,
   which recreates every container in the project -- including unrelated
   wsbox-* ones -- so each deploy briefly took the whole stack down.

These assert the *text* of the scripts. That is the right level here: the bug
was in what the script says to a remote shell, and there is no unit under test
to call. Parsing shell by hand would test our parser, not the deploy.

`scripts/deploy_local_build.sh` (the emergency server-side rebuild) is gone on
purpose: deployable images come only from the "Build & Push Images" workflow
in GitHub Actions, pulled from GHCR by `deploy_remote.sh`. There is no fallback
local build path, so nothing else may advertise or provide one.
"""
import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS_DIR = ROOT / "scripts"
SCRIPTS = [
    SCRIPTS_DIR / "deploy_remote.sh",
]
# Paths that told people how to build images on the server.
LOCAL_BUILD_SCRIPT = SCRIPTS_DIR / "deploy_local_build.sh"

def check(failures: list[str], name: str, ok: bool, detail: str = "") -> None:
    if not ok:
        failures.append(f"{name}{' -- ' + detail if detail else ''}")


def code_only(src: str) -> str:
    """Strip comments.

    Necessary, not cosmetic: the comments I added explaining these bugs quote
    the exact command they are warning about ("docker compose up
    --force-recreate recreates every container..."), so matching the raw text
    matched my own explanation and reported a false failure. A check that
    cannot distinguish a warning from the behaviour it warns about is not
    measuring the behaviour.
    """
    out = []
    for line in src.splitlines():
        stripped = line.lstrip()
        # Inside a quoted heredoc a '#' is literal text, not a comment.
        if stripped.startswith("#"):
            continue
        out.append(line.split(" #", 1)[0] if " #" in line and '"' not in line.split(" #", 1)[0][-40:] else line)
    return "\n".join(out)


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_deploy_script_is_safe(path: Path):
    label = path.name
    failures: list[str] = []
    src = path.read_text()
    code = code_only(src)

    # 1. .env must not be in the sync list.
    sync_lists = re.findall(r'for NON_GIT_FILE in ([^\n]+); do', code)
    env_listed = any('".env"' in lst for lst in sync_lists)
    check(failures, f"{label}: .env is not in the file-sync list", not env_listed,
          f"found .env in {sync_lists}")

    # 2. No bare `cat >` of .env anywhere.
    cat_env = re.search(r'cat > \'?\$DIR/\.env', code)
    check(failures, f"{label}: never truncates the host .env", cat_env is None)

    # 3. compose up must be scoped to services.
    # Only match lines that are actual commands (start with whitespace followed by the command),
    # not echo text that mentions the command for user guidance.
    up = re.search(r'^\s*docker compose up[^\n]*', code, re.MULTILINE)
    has_services = up is not None and "$SERVICES" in up.group(0)
    check(failures, f"{label}: docker compose up is scoped to $SERVICES", has_services,
          up.group(0).strip() if up else "no compose up found")

    # 4. compose pull (remote script only) also scoped, so images still update.
    pull = re.search(r'docker compose pull[^\n]*', code)
    if pull:
        check(failures, f"{label}: docker compose pull is scoped too", "$SERVICES" in pull.group(0),
              pull.group(0).strip())

    # 5. The service list must never fall back to "everything".
    fallback_all = re.search(r'^\s*SERVICES=""\s*$', code, re.M)
    check(failures, f"{label}: no empty SERVICES fallback that would recreate everything",
          fallback_all is None, fallback_all.group(0).strip() if fallback_all else "")

    # 6. Readiness must not depend on a log line that only exists at boot.
    #
    # Regression: the gate grepped `docker logs --tail 200` for "Application
    # startup complete". That only passes when the gateway was *just* created,
    # because the banner is printed once and scrolls out of the tail after a
    # few hundred lines of request logging. Check 2's fix (scoping the
    # recreate) stopped recreating the gateway, which is what had been keeping
    # the banner inside the tail -- so every non-gateway deploy then timed out.
    # A bug fixed can unmask the bug it was hiding.
    startup_grep = re.search(r'docker logs --tail \d+[^\n]*grep -q "Application startup complete"', code)
    check(failures, f"{label}: readiness does not grep a boot-only log line", startup_grep is None,
          startup_grep.group(0).strip() if startup_grep else "")

    # 7. Readiness must poll something that answers while running.
    if "Waiting for application startup" in code:
        health_url = re.search(r'GATEWAY_HEALTH_URL="([^"]+)"', code)
        check(failures, f"{label}: readiness polls the gateway health endpoint",
              health_url is not None and "/health" in health_url.group(1),
              health_url.group(1) if health_url else "no GATEWAY_HEALTH_URL")

    check(failures, f"{label}: syntax is valid", subprocess.run(["bash", "-n", str(path)]).returncode == 0)
    assert not failures, "\n".join(failures)


# Deployable images come from CI only. These pin the absence of a local-build
# path, because re-adding one is the failure mode: a server-side rebuild loads
# production CPU and disk for ~20 minutes and can silently drift from the
# committed SHA that CI published.
LOCAL_BUILD_SCRIPT_NAME = "deploy_local_build.sh"
ADVERTISING_DOCS = [
    ROOT / "docs" / "SCRIPTS.md",
    ROOT / "docs" / "MOBILE_OTA_UPDATES.md",
    ROOT / "CONTRIBUTING.md",
]


def test_local_build_script_does_not_exist():
    assert not LOCAL_BUILD_SCRIPT.exists(), (
        f"scripts/{LOCAL_BUILD_SCRIPT_NAME} is back; images must be built by CI and "
        "deployed from GHCR by scripts/deploy_remote.sh"
    )


@pytest.mark.parametrize("path", ADVERTISING_DOCS, ids=lambda p: p.name)
def test_docs_do_not_advertise_a_server_side_build(path: Path):
    text = path.read_text()
    assert LOCAL_BUILD_SCRIPT_NAME not in text, f"{path.name} still names {LOCAL_BUILD_SCRIPT_NAME}"
    offending = re.findall(r"[^\n]*(?:build images on the server|server-side build)[^\n]*", text)
    assert not offending, f"{path.name} advertises a server-side build: {offending}"


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_deploy_scripts_never_build_images(path: Path):
    code = code_only(path.read_text())
    builds = re.findall(r"docker build(?![a-z])[^\n]*", code)
    assert not builds, f"{path.name} builds images instead of pulling CI-built ones: {builds}"
