"""The wake-voice clips folder must exist, owned by the gateway's uid, before startup.

Live bug (2026-12-02): docker-compose bind-mounted ``./data/wake_voice`` and the
host folder did not exist, so Docker created it as root. The gateway runs as
PUID (sharedllm) and could not write a single clip ("Permission denied"); it
was fixed by hand with chown, so a fresh host would hit it again.

Both the deploy scripts now create the folder as the deploying user -- the same uid
compose passes as PUID -- before ``docker compose up``. Only
``scripts/deploy_remote.sh`` remains: the local-build deploy script was removed so
that images are built by CI and pulled from GHCR. These assert the text of the
scripts and the compose file, the same level as test_deploy_safety.py: the bug was
in what the script and compose file say, and there is no unit to call.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = [
    ROOT / "scripts" / "deploy_remote.sh",
]
COMPOSE = ROOT / "docker-compose.yml"
MOUNT = "./data/wake_voice:/app/data/wake_voice"


def code_only(src: str) -> str:
    """Strip comments: they explain the bug and would otherwise match the check."""
    return "\n".join(line for line in src.splitlines() if not line.lstrip().startswith("#"))


def test_compose_mounts_the_folder_the_gateway_writes():
    code = code_only(COMPOSE.read_text())
    assert MOUNT in code
    assert "WAKE_VOICE_DIR=/app/data/wake_voice" in code


@pytest.mark.parametrize("path", SCRIPTS, ids=lambda p: p.name)
def test_deploy_creates_the_folder_before_the_gateway_starts(path: Path):
    code = code_only(path.read_text())
    created = re.search(r"mkdir -p data/wake_voice\b", code)
    assert created, f"{path.name} never creates data/wake_voice"
    ups = list(re.finditer(r"docker compose up[^\n]*", code))
    assert ups, f"{path.name} has no docker compose up"
    assert created.start() < ups[-1].start(), (
        f"{path.name} creates data/wake_voice only after starting the gateway"
    )
