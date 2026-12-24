"""
Tests for the backup watch and rotation check background loops in the Control
Plane service.

The nightly backup runs on the host (cron); the container only *watches* the
newest archive it can see (services/control_plane/backup_watch.py) and the
rotation checks stop quietly when the container has no settings file.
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


class TestNoContainerSideBackup:
    """The container's image has no sqlite3; running the backup there always
    failed, so the run was removed and replaced by the watch."""

    def test_backup_loop_removed(self, control_plane_code):
        assert "def _backup_loop" not in control_plane_code
        assert "def _run_backup" not in control_plane_code
        assert "backup_databases.sh" not in control_plane_code

    def test_backup_watch_started_in_lifespan(self, control_plane_code):
        assert "backup_watch.watch_loop" in control_plane_code
        assert 'name="backup-watch"' in control_plane_code
        assert "Backup watch started" in control_plane_code


class TestBackupWatch:
    """backup_watch.py exists and is wired to the admin notice path."""

    def test_module_exists(self):
        path = os.path.join(os.path.dirname(__file__), "..", "backup_watch.py")
        assert os.path.exists(path)

    def test_checks_age_size_and_visibility(self):
        with open(os.path.join(os.path.dirname(__file__), "..", "backup_watch.py")) as f:
            code = f.read()
        assert "MAX_AGE_SECONDS" in code
        assert "MIN_SIZE_FRACTION" in code
        assert "cannot be seen" in code
        assert "notify_admins" in code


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

    def test_rotation_check_stops_quietly_without_settings_file(self, control_plane_code):
        """No settings file in the container: say so once at INFO and stop."""
        assert "def _rotation_settings_present" in control_plane_code
        assert "no settings file in this container; rotation check stopped" in control_plane_code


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

    def test_internal_secret_rotation_check_stops_quietly_without_settings_file(self, control_plane_code):
        assert "no settings file in this container; rotation check stopped" in control_plane_code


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
