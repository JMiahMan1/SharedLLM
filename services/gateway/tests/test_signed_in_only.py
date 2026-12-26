"""Services that cost computing time are for people who signed in."""
import pytest


@pytest.mark.parametrize(("method", "path"), [
    ("POST", "/api/stt/transcribe"),
    ("GET", "/api/geo/locations/suggestions?lat=1&lon=2"),
])
def test_a_visitor_is_asked_to_sign_in(client, method, path):
    assert client.request(method, path, headers={"Authorization": ""}).status_code == 401
