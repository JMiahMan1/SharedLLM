import os
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "check_changed.sh"


def run(cmd, *, cwd, env=None):
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )


def test_clean_file_passes(tmp_path):
    clean = tmp_path / "clean.py"
    clean.write_text("def greet(name: str) -> str:\n    return f'hello {name}'\n")
    result = run(["bash", str(SCRIPT), "ruff", "clean.py"], cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_file_with_error_fails(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("def broken(\n")
    result = run(["bash", str(SCRIPT), "ruff", "bad.py"], cwd=tmp_path)
    assert result.returncode != 0


def test_missing_tool_fails(tmp_path):
    clean = tmp_path / "clean.py"
    clean.write_text("x = 1\n")
    bash_path = shutil.which("bash")
    assert bash_path is not None
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "bash").symlink_to(bash_path)
    env = {"PATH": str(bin_dir), "HOME": os.environ.get("HOME", "")}
    result = run(["bash", str(SCRIPT), "ruff", "clean.py"], cwd=tmp_path, env=env)
    assert result.returncode != 0


def test_path_with_space_works(tmp_path):
    spaced = tmp_path / "my file.py"
    spaced.write_text("value = 42\n")
    result = run(["bash", str(SCRIPT), "ruff", "my file.py"], cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
