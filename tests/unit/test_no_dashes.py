import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.unit
def test_no_em_or_en_dashes() -> None:
    result = subprocess.run(
        ["bash", "scripts/check_no_dashes.sh"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, (
        "Found em/en dashes in tracked files:\n" + result.stdout + result.stderr
    )
