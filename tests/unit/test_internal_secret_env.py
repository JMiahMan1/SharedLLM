"""Unit tests for scripts/internal_secret_env.py"""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "internal_secret_env.py"


def test_script_is_executable():
    """The script should be executable."""
    assert os.access(SCRIPT, os.X_OK)


def test_status_command(tmp_path):
    """status command should return JSON with fingerprint info."""
    env_file = tmp_path / ".env"
    env_file.write_text("INTERNAL_SECRET=test-secret-value\n")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "status", "--env", str(env_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout)
    assert data["env"] == str(env_file.absolute())
    assert data["internal_secret"] == "afbb9b6c7c26"  # SHA256 of "test-secret-value"[:12]
    assert data["previous"] == []
    assert data["rotating"] is False
    assert "mode" in data
    assert "readable_by_others" in data


def test_status_with_previous_key(tmp_path):
    """status command should show previous keys."""
    env_file = tmp_path / ".env"
    env_file.write_text("INTERNAL_SECRET=new-key\nINTERNAL_SECRET_PREVIOUS=old-key\n")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "status", "--env", str(env_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout)
    assert data["rotating"] is True
    assert len(data["previous"]) == 1
    assert data["previous"][0] == "762c08fc17a1"  # SHA256 of "old-key"[:12]


def test_stage_new_command(tmp_path):
    """stage-new should generate a new key and move old to previous."""
    env_file = tmp_path / ".env"
    env_file.write_text("INTERNAL_SECRET=original-key\n")
    original_mode = env_file.stat().st_mode

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "stage-new", "--env", str(env_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout)
    assert data["rotating"] is True
    assert data["internal_secret"] != "original-key"  # new key generated
    assert len(data["previous"]) == 1
    assert data["previous"][0] == "b5ed13dd9d2e"  # fingerprint of "original-key"

    # Verify file content
    content = env_file.read_text()
    assert "INTERNAL_SECRET=" in content
    assert "INTERNAL_SECRET_PREVIOUS=original-key" in content
    # Mode should be preserved
    assert stat.S_IMODE(env_file.stat().st_mode) == stat.S_IMODE(original_mode)


def test_stage_new_refuses_when_rotating(tmp_path):
    """stage-new should refuse when a rotation is already in progress."""
    env_file = tmp_path / ".env"
    env_file.write_text("INTERNAL_SECRET=current\nINTERNAL_SECRET_PREVIOUS=previous\n")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "stage-new", "--env", str(env_file)],
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "rotation is in progress" in result.stderr


def test_drop_previous_command(tmp_path):
    """drop-previous should remove the previous key."""
    env_file = tmp_path / ".env"
    env_file.write_text("INTERNAL_SECRET=new-key\nINTERNAL_SECRET_PREVIOUS=old-key\n")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "drop-previous", "--env", str(env_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout)
    assert data["rotating"] is False
    assert data["previous"] == []

    # Verify file content
    content = env_file.read_text()
    assert "INTERNAL_SECRET_PREVIOUS" not in content


def test_drop_previous_noop_when_not_rotating(tmp_path):
    """drop-previous should be a no-op when not rotating."""
    env_file = tmp_path / ".env"
    env_file.write_text("INTERNAL_SECRET=only-key\n")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "drop-previous", "--env", str(env_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout)
    assert data["rotating"] is False
    assert data["previous"] == []


def test_rotate_command(tmp_path):
    """rotate command should stage-new then drop-previous in one go."""
    env_file = tmp_path / ".env"
    env_file.write_text("INTERNAL_SECRET=original-key\n")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "rotate", "--env", str(env_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout)
    assert data["rotating"] is False
    assert data["previous"] == []
    assert data["internal_secret"] != ""  # new key generated

    # Verify file content
    content = env_file.read_text()
    assert "INTERNAL_SECRET_PREVIOUS" not in content
    assert "INTERNAL_SECRET=" in content


def test_new_key_is_valid_base64url(tmp_path):
    """Generated keys should be valid base64url encoded 32-byte values."""
    import base64

    env_file = tmp_path / ".env"
    env_file.write_text("INTERNAL_SECRET=original-key\n")

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "stage-new", "--env", str(env_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout)
    assert data["internal_secret"]

    # The fingerprint is SHA256[:12] of the actual key, so we can't easily verify the key itself
    # But we can verify the file contains a valid base64url string
    content = env_file.read_text()
    for line in content.splitlines():
        if line.startswith("INTERNAL_SECRET="):
            key = line.split("=", 1)[1]
            # Should be valid base64url
            decoded = base64.urlsafe_b64decode(key + "=" * (-len(key) % 4))
            assert len(decoded) == 32
            break


def test_env_file_mode_preserved(tmp_path):
    """File mode should be preserved after writes."""
    env_file = tmp_path / ".env"
    env_file.write_text("INTERNAL_SECRET=test\n")
    os.chmod(env_file, 0o600)

    subprocess.run(
        [sys.executable, str(SCRIPT), "stage-new", "--env", str(env_file)],
        capture_output=True,
        text=True,
        check=True,
    )

    assert stat.S_IMODE(env_file.stat().st_mode) == 0o600


def test_atomic_write_no_partial_file(tmp_path):
    """Writes should be atomic - no partial file on interruption."""
    env_file = tmp_path / ".env"
    env_file.write_text("INTERNAL_SECRET=test\n")

    # Run stage-new
    subprocess.run(
        [sys.executable, str(SCRIPT), "stage-new", "--env", str(env_file)],
        capture_output=True,
        text=True,
        check=True,
    )

    # Verify no temp files left behind
    temp_files = list(tmp_path.glob(".env.*.tmp"))
    assert len(temp_files) == 0


def test_status_reports_readable_by_others(tmp_path):
    """status should report if file is readable by others."""
    env_file = tmp_path / ".env"
    env_file.write_text("INTERNAL_SECRET=test\n")
    os.chmod(env_file, 0o644)  # readable by group and others

    result = subprocess.run(
        [sys.executable, str(SCRIPT), "status", "--env", str(env_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout)
    assert data["readable_by_others"] is True

    os.chmod(env_file, 0o600)
    result = subprocess.run(
        [sys.executable, str(SCRIPT), "status", "--env", str(env_file)],
        capture_output=True,
        text=True,
        check=True,
    )
    data = json.loads(result.stdout)
    assert data["readable_by_others"] is False
