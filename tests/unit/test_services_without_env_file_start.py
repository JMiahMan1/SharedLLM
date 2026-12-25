"""A service that docker-compose.yml gives only named settings must start with just those.

The picture frame service passed every test and then restarted for ever on the server: under pytest the
settings it was never given are filled in.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def _services() -> dict[str, tuple[str, list[str]]]:
    """Name -> (module, names of the settings) of our own Python services without ``env_file``."""
    found = {}
    for name, service in yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"].items():
        build = service.get("build")
        dockerfile = ROOT / str(build.get("dockerfile") if isinstance(build, dict) else "")
        if service.get("env_file") or not dockerfile.is_file():
            continue
        module = re.search(r"services\.(\w+)\.main", dockerfile.read_text())
        if module:
            found[name] = (module[0], [entry.split("=", 1)[0] for entry in service.get("environment") or []])
    return found


def test_there_is_one():
    assert "frames" in _services()


@pytest.mark.parametrize("name", sorted(_services()))
def test_it_starts_with_the_settings_it_is_given(name, tmp_path):
    module, given = _services()[name]
    code = (
        "import logging, sys\n"
        "from services.common import central_log\n"
        "central_log.CentralLogHandler.start = lambda self: None\n"
        f"import {module}\n"
        "assert any(isinstance(h, central_log.CentralLogHandler) for h in logging.getLogger().handlers)\n"
    )
    env = {"PATH": os.environ["PATH"], "PYTHONPATH": str(ROOT)}
    env |= {key: str(tmp_path) if key.endswith("_DIR") else "x" for key in given if key.endswith(("_DIR", "SECRET"))}
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True, timeout=90)
    assert done.returncode == 0, done.stderr[-1500:]
