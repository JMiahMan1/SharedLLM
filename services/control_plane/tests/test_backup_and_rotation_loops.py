"""
Tests for the backup and rotation check background loops in the Control Plane service.
"""

import os

import pytest


@pytest.fixture
def control_plane_code():
    """Load the control_plane main.py code."""
    with open(
        os.path.join(os.path.dirname(__file__), "..", "main.py"),
    ) as f:
        return f.read()


class TestBackupLoop:
    """Test that the backup loop is properly configured."""

    def test_backup_interval_env_var_exists(self, control_plane_code):
        """BACKUP_INTERVAL environment variable should be defined with default 86400."""
        assert "BACKUP_INTERVAL" in control_plane_code
        assert "86400" in control_plane_code
        assert 'os.getenv("BACKUP_INTERVAL"' in control_plane_code

    def test_backup_loop_function_exists(self, control_plane_code):
        """_backup_loop function should exist."""
        assert "def _backup_loop" in control_plane_code
        assert "backup_databases.sh" in control_plane_code

    def test_run_backup_function_exists(self, control_plane_code):
        """_run_backup helper function should exist."""
        assert "def _run_backup" in control_plane_code
        assert "subprocess.run" in control_plane_code

    def test_backup_loop_started_in_lifespan(self, control_plane_code):
        """Backup loop should be started in the lifespan function."""
        assert "_backup_loop" in control_plane_code
        assert 'name="backup"' in control_plane_code
        assert "Backup loop started" in control_plane_code

    def test_backup_loop_uses_correct_script_path(self, control_plane_code):
        """Backup loop should reference the correct script path."""
        assert "backup_databases.sh" in control_plane_code
        assert "scripts" in control_plane_code


class TestFERNETRotationCheckLoop:
    """Test that the FERNET_KEY rotation check loop is properly configured."""

    def test_rotation_check_interval_env_var_exists(self, control_plane_code):
        """ROTATION_CHECK_INTERVAL environment variable should be defined with default 21600."""
        assert "ROTATION_CHECK_INTERVAL" in control_plane_code
        assert "21600" in control_plane_code
        assert 'os.getenv("ROTATION_CHECK_INTERVAL"' in control_plane_code

    def test_rotation_check_loop_function_exists(self, control_plane_code):
        """_rotation_check_loop function should exist."""
        assert "def _rotation_check_loop" in control_plane_code
        assert "rotate_fernet_key.sh" in control_plane_code

    def test_check_rotation_status_function_exists(self, control_plane_code):
        """_check_rotation_status helper function should exist."""
        assert "def _check_rotation_status" in control_plane_code

    def test_rotation_check_loop_started_in_lifespan(self, control_plane_code):
        """Rotation check loop should be started in the lifespan function."""
        assert "_rotation_check_loop" in control_plane_code
        assert 'name="rotation-check"' in control_plane_code
        assert "Rotation check loop started" in control_plane_code


class TestInternalSecretRotationCheckLoop:
    """Test that the INTERNAL_SECRET rotation check loop is properly configured."""

    def test_internal_secret_rotation_check_loop_function_exists(self, control_plane_code):
        """_internal_secret_rotation_check_loop function should exist."""
        assert "def _internal_secret_rotation_check_loop" in control_plane_code
        assert "rotate_internal_secret.sh" in control_plane_code

    def test_check_internal_secret_rotation_status_function_exists(self, control_plane_code):
        """_check_internal_secret_rotation_status helper function should exist."""
        assert "def _check_internal_secret_rotation_status" in control_plane_code

    def test_internal_secret_rotation_check_loop_started_in_lifespan(self, control_plane_code):
        """Internal secret rotation check loop should be started in the lifespan function."""
        assert "_internal_secret_rotation_check_loop" in control_plane_code
        assert 'name="internal-secret-rotation-check"' in control_plane_code
        assert "Internal secret rotation check loop started" in control_plane_code


class TestHelperScripts:
    """Test that the helper scripts exist and are executable."""

    def test_internal_secret_env_py_exists(self):
        """internal_secret_env.py should exist."""
        script_path = os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "scripts", "internal_secret_env.py"
        )
        assert os.path.exists(script_path), f"Script not found: {script_path}"

    def test_rotate_internal_secret_sh_exists(self):
        """rotate_internal_secret.sh should exist."""
        script_path = os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "scripts", "rotate_internal_secret.sh"
        )
        assert os.path.exists(script_path), f"Script not found: {script_path}"

    def test_rotate_internal_secret_sh_executable(self):
        """rotate_internal_secret.sh should be executable."""
        script_path = os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "scripts", "rotate_internal_secret.sh"
        )
        assert os.access(script_path, os.X_OK), f"Script not executable: {script_path}"
