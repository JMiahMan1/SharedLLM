"""What the gateway treats as routine polling."""
from services.gateway import main


def test_routine_polls_are_quiet_when_they_succeed():
    for path in ("/health/ready", "/api/users/sam/location", "/api/telemetry/notifications/wait",
                 "/api/users/location", "/api/music/songs/abc123", "/api/bible/daily",
                 "/api/communication/timers", "/api/geo/trips", "/execute/entity/search"):
        assert main._is_routine_poll(path), path


def test_real_requests_are_not_routine_polls():
    for path in ("/api/users/me", "/api/users/sam/avatar/image", "/api/notes"):
        assert not main._is_routine_poll(path), path
