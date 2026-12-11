"""The activity recorder: best-effort posts to telemetry, never raises."""

from services.execution import activity


class _Resp:
    def __init__(self, status: int = 200):
        self.status = status


class _Post:
    def __init__(self, status: int):
        self._status = status

    async def __aenter__(self):
        return _Resp(self._status)

    async def __aexit__(self, *args):
        return False


class _Client:
    def __init__(self, status: int = 200):
        self.status = status
        self.calls: list[dict] = []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append({"url": url, "json": json, "headers": headers})
        return _Post(self.status)


async def test_records_one_event(monkeypatch):
    client = _Client()
    monkeypatch.setattr("services.common.http.get_client", lambda: client)

    await activity.record("kiddo", "game", item="Trivia: blue and yellow?", action="win")

    assert len(client.calls) == 1
    call = client.calls[0]
    assert call["url"].endswith("/api/telemetry/activity")
    assert call["json"]["user"] == "kiddo"
    assert call["json"]["feature"] == "game"
    assert call["json"]["item"] == "Trivia: blue and yellow?"
    assert call["json"]["action"] == "win"
    assert "X-Internal-Secret" in call["headers"]


async def test_blank_user_or_feature_is_skipped(monkeypatch):
    client = _Client()
    monkeypatch.setattr("services.common.http.get_client", lambda: client)

    await activity.record("", "game")
    await activity.record("kiddo", "")

    assert client.calls == []


async def test_failures_are_swallowed(monkeypatch):
    def boom():
        raise RuntimeError("telemetry is down")

    monkeypatch.setattr("services.common.http.get_client", boom)

    await activity.record("kiddo", "game")  # must not raise


async def test_a_non_200_answer_is_quiet(monkeypatch):
    client = _Client(status=503)
    monkeypatch.setattr("services.common.http.get_client", lambda: client)

    await activity.record("kiddo", "page", item="Recipes")

    assert len(client.calls) == 1


async def test_record_says_whether_telemetry_kept_it(monkeypatch):
    monkeypatch.setattr("services.common.http.get_client", lambda: _Client(status=200))
    assert await activity.record("kiddo", "sms") is True
    monkeypatch.setattr("services.common.http.get_client", lambda: _Client(status=503))
    assert await activity.record("kiddo", "sms") is False


async def test_an_unreachable_telemetry_is_a_warning(monkeypatch, caplog):
    def boom():
        raise TimeoutError()

    monkeypatch.setattr("services.common.http.get_client", boom)
    monkeypatch.setattr(activity, "_warned_at", 0.0)
    monkeypatch.setattr(activity, "_unwarned", 0)

    with caplog.at_level("WARNING", logger="execution.activity"):
        assert await activity.record("kiddo", "sms") is False

    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert "TimeoutError" in warnings[0].getMessage()
    assert "telemetry is" in warnings[0].getMessage()


def test_failure_warnings_are_throttled_and_counted(monkeypatch, caplog):
    monkeypatch.setattr(activity, "_warned_at", 0.0)
    monkeypatch.setattr(activity, "_unwarned", 0)
    with caplog.at_level("WARNING", logger="execution.activity"):
        activity._warn_failure("a", "x", now=100.0)
        activity._warn_failure("a", "x", now=110.0)
        activity._warn_failure("a", "x", now=120.0)
        activity._warn_failure("a", "x", now=100.0 + activity.WARN_EVERY_S + 1)
    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 2
    assert "2 more since the last warning" in messages[1]
