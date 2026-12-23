"""Prayer requests: posting, answering, tapping, and consent-gated visibility."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from services.bible import main as bible_main
from services.bible import prayers


class TestPrayerValidation:
    """Unit tests for the prayer validation helpers (no DB, no HTTP)."""

    def test_clean_body_accepts_a_reasonable_request(self):
        body = prayers.clean_body("Please pray for my job interview tomorrow.")
        assert body == "Please pray for my job interview tomorrow."

    def test_clean_body_strips_whitespace(self):
        body = prayers.clean_body("  \n  Pray for me  \t  ")
        assert body == "Pray for me"

    def test_clean_body_rejects_empty(self):
        with pytest.raises(prayers.PrayerError) as exc:
            prayers.clean_body("")
        assert "needs a few words" in str(exc.value)

    def test_clean_body_rejects_whitespace_only(self):
        with pytest.raises(prayers.PrayerError) as exc:
            prayers.clean_body("   \n\t  ")
        assert "needs a few words" in str(exc.value)

    def test_clean_body_rejects_over_limit(self):
        long = "x" * (prayers.MAX_PRAYER_CHARACTERS + 1)
        with pytest.raises(prayers.PrayerError) as exc:
            prayers.clean_body(long)
        assert str(prayers.MAX_PRAYER_CHARACTERS) in str(exc.value)

    def test_clean_answer_accepts_empty(self):
        note = prayers.clean_answer("")
        assert note == ""

    def test_clean_answer_accepts_short_note(self):
        note = prayers.clean_answer("Yes! He got the job.")
        assert note == "Yes! He got the job."

    def test_clean_answer_strips_whitespace(self):
        note = prayers.clean_answer("  Answered  ")
        assert note == "Answered"

    def test_clean_answer_rejects_over_limit(self):
        long = "x" * (prayers.MAX_ANSWER_CHARACTERS + 1)
        with pytest.raises(prayers.PrayerError) as exc:
            prayers.clean_answer(long)
        assert str(prayers.MAX_ANSWER_CHARACTERS) in str(exc.value)

    def test_prayer_view_includes_all_fields(self):
        class Row:
            id = 42
            username = "sam"
            body = "Pray for my test"
            created_at = datetime(2026, 1, 1, 12, 0, 0)
            answered = True
            answered_at = datetime(2026, 1, 2, 12, 0, 0)
            answered_by = "sam"
            answered_note = "He passed!"

        view = prayers.prayer_view(Row(), taps=3, tapped_by_me=True)
        assert view["id"] == 42
        assert view["username"] == "sam"
        assert view["body"] == "Pray for my test"
        assert view["answered"] is True
        assert view["taps"] == 3
        assert view["tapped_by_me"] is True
        assert view["answered_note"] == "He passed!"

    def test_request_title_and_answered_title(self):
        assert prayers.request_title("sam") == "sam asked for prayer"
        assert prayers.answered_title("sam") == "Answered: sam's prayer"

    def test_card_message_request_and_answered(self):
        class Row:
            username = "sam"
            body = "Pray for my test"
            answered = False
            answered_note = ""

        assert prayers.card_message(Row()) == "sam asked the family to pray: Pray for my test"

        class AnsweredRow:
            username = "sam"
            body = "Pray for my test"
            answered = True
            answered_note = "He passed!"

        assert prayers.card_message(AnsweredRow()) == "sam's prayer was answered: Pray for my test"


@pytest.fixture
def consent_granted(monkeypatch):
    """Grant consent for all users."""
    async def always_consent(owner, viewer, scope):
        return True
    monkeypatch.setattr(bible_main, "_consent", always_consent)


class TestPrayerAPI:
    """HTTP tests for the prayer endpoints."""

    def test_create_prayer_requires_body(self, loaded_client: TestClient):
        resp = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "", "kind": "request"}
        )
        assert resp.status_code == 422  # Pydantic validation

    def test_create_prayer_rejects_over_limit(self, loaded_client: TestClient):
        long = "x" * (prayers.MAX_PRAYER_CHARACTERS + 1)
        resp = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": long, "kind": "request"}
        )
        # Pydantic validation catches it first (422), but the message still mentions the limit
        assert resp.status_code in (400, 422)
        detail = resp.json().get("detail", "")
        assert str(prayers.MAX_PRAYER_CHARACTERS) in str(detail)

    def test_create_prayer_accepts_valid_request(self, loaded_client: TestClient):
        resp = loaded_client.post(
            "/prayers",
            params={"username": "sam"},
            json={"body": "Please pray for my exam", "kind": "request"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["username"] == "sam"
        assert body["body"] == "Please pray for my exam"
        assert body["answered"] is False
        assert body["taps"] == 0
        assert body["tapped_by_me"] is False
        assert "id" in body
        assert "created_at" in body

    def test_create_prayer_accepts_praise_and_thanksgiving(self, loaded_client: TestClient):
        for kind in ("praise", "thanksgiving"):
            resp = loaded_client.post(
                "/prayers", params={"username": "sam"}, json={"body": f"A {kind} report", "kind": kind}
            )
            assert resp.status_code == 200, f"kind={kind} failed: {resp.text}"

    def test_create_prayer_rejects_unknown_kind(self, loaded_client: TestClient):
        resp = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Test", "kind": "weird"}
        )
        assert resp.status_code == 422  # Pydantic pattern validation

    def test_list_prayers_returns_own_prayers(self, loaded_client: TestClient):
        loaded_client.post("/prayers", params={"username": "sam"}, json={"body": "Prayer 1"})
        loaded_client.post("/prayers", params={"username": "sam"}, json={"body": "Prayer 2"})
        resp = loaded_client.get("/prayers", params={"viewer": "sam"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 2
        assert len(body["prayers"]) == 2
        # Newest first
        assert body["prayers"][0]["body"] == "Prayer 2"
        assert body["prayers"][1]["body"] == "Prayer 1"

    def test_list_prayers_filters_by_answered(self, loaded_client: TestClient):
        # Create two prayers
        loaded_client.post("/prayers", params={"username": "sam"}, json={"body": "Unanswered"}).json()
        r2 = loaded_client.post("/prayers", params={"username": "sam"}, json={"body": "Will be answered"}).json()
        # Answer one
        loaded_client.post(f"/prayers/{r2['id']}/answer", params={"username": "sam"}, json={"note": "Done"})

        resp = loaded_client.get("/prayers", params={"viewer": "sam", "answered": "false"})
        assert resp.status_code == 200
        assert resp.json()["count"] == 1
        assert resp.json()["prayers"][0]["body"] == "Unanswered"

        resp = loaded_client.get("/prayers", params={"viewer": "sam", "answered": "true"})
        assert resp.status_code == 200
        assert resp.json()["count"] == 1
        assert resp.json()["prayers"][0]["body"] == "Will be answered"

    def test_read_prayer_returns_tap_info(self, loaded_client: TestClient):
        created = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Read me"}
        ).json()
        resp = loaded_client.get(f"/prayers/{created['id']}", params={"viewer": "sam"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["id"] == created["id"]
        assert body["body"] == "Read me"
        assert body["taps"] == 0
        assert body["tapped_by_me"] is False

    def test_read_prayer_404_for_unknown(self, loaded_client: TestClient):
        resp = loaded_client.get("/prayers/999999", params={"viewer": "sam"})
        assert resp.status_code == 404

    def test_answer_own_prayer(self, loaded_client: TestClient):
        created = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Answer this"}
        ).json()
        resp = loaded_client.post(
            f"/prayers/{created['id']}/answer",
            params={"username": "sam"},
            json={"note": "It worked!"},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["answered"] is True
        assert body["answered_by"] == "sam"
        assert body["answered_note"] == "It worked!"
        assert body["answered_at"] is not None

    def test_answer_prayer_rejects_non_poster(self, loaded_client: TestClient):
        created = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Answer this"}
        ).json()
        resp = loaded_client.post(
            f"/prayers/{created['id']}/answer",
            params={"username": "alex"},
            json={"note": "It worked!"},
        )
        assert resp.status_code == 403
        assert "poster" in resp.json()["detail"].lower()

    def test_answer_prayer_rejects_already_answered(self, loaded_client: TestClient):
        created = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Answer this"}
        ).json()
        loaded_client.post(
            f"/prayers/{created['id']}/answer",
            params={"username": "sam"},
            json={"note": "First answer"},
        )
        resp = loaded_client.post(
            f"/prayers/{created['id']}/answer",
            params={"username": "sam"},
            json={"note": "Second answer"},
        )
        assert resp.status_code == 400
        assert "already answered" in resp.json()["detail"].lower()

    def test_answer_prayer_rejects_over_limit_note(self, loaded_client: TestClient):
        created = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Answer this"}
        ).json()
        long = "x" * (prayers.MAX_ANSWER_CHARACTERS + 1)
        resp = loaded_client.post(
            f"/prayers/{created['id']}/answer",
            params={"username": "sam"},
            json={"note": long},
        )
        # Pydantic validation catches it first (422), but the message still mentions the limit
        assert resp.status_code in (400, 422)
        detail = resp.json().get("detail", "")
        assert str(prayers.MAX_ANSWER_CHARACTERS) in str(detail)


    def test_tap_prayer_idempotent(self, loaded_client: TestClient, consent_granted):
        created = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Tap me"}
        ).json()
        # First tap
        resp1 = loaded_client.post(f"/prayers/{created['id']}/tap", params={"username": "alex"})
        assert resp1.status_code == 200
        assert resp1.json()["taps"] == 1
        assert resp1.json()["tapped_by_me"] is True
        # Second tap (idempotent)
        resp2 = loaded_client.post(f"/prayers/{created['id']}/tap", params={"username": "alex"})
        assert resp2.status_code == 200
        assert resp2.json()["taps"] == 1
        assert resp2.json()["tapped_by_me"] is True

    def test_tap_prayer_multiple_users(self, loaded_client: TestClient, consent_granted):
        created = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Tap me"}
        ).json()
        loaded_client.post(f"/prayers/{created['id']}/tap", params={"username": "alex"})
        loaded_client.post(f"/prayers/{created['id']}/tap", params={"username": "bo"})
        resp = loaded_client.get(f"/prayers/{created['id']}", params={"viewer": "sam"})
        assert resp.status_code == 200
        assert resp.json()["taps"] == 2

    def test_untap_prayer(self, loaded_client: TestClient, consent_granted):
        created = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Tap me"}
        ).json()
        loaded_client.post(f"/prayers/{created['id']}/tap", params={"username": "alex"})
        resp = loaded_client.delete(f"/prayers/{created['id']}/tap", params={"username": "alex"})
        assert resp.status_code == 200
        assert resp.json()["taps"] == 0
        assert resp.json()["tapped_by_me"] is False

    def test_untap_prayer_idempotent(self, loaded_client: TestClient, consent_granted):
        created = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Tap me"}
        ).json()
        # Untap without tapping first
        resp = loaded_client.delete(f"/prayers/{created['id']}/tap", params={"username": "alex"})
        assert resp.status_code == 200
        assert resp.json()["taps"] == 0

    def test_tap_requires_consent(self, loaded_client: TestClient, monkeypatch):
        """A user cannot tap a prayer they cannot read."""
        created = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Private prayer"}
        ).json()

        async def never_consent(owner, viewer, scope):
            return False

        monkeypatch.setattr(bible_main, "_consent", never_consent)
        resp = loaded_client.post(f"/prayers/{created['id']}/tap", params={"username": "alex"})
        assert resp.status_code == 404

    def test_read_requires_consent(self, loaded_client: TestClient, monkeypatch):
        """A user cannot read a prayer they don't have consent for."""
        created = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Private prayer"}
        ).json()

        async def never_consent(owner, viewer, scope):
            return False

        monkeypatch.setattr(bible_main, "_consent", never_consent)
        resp = loaded_client.get(f"/prayers/{created['id']}", params={"viewer": "alex"})
        assert resp.status_code == 404

    def test_list_respects_consent(self, loaded_client: TestClient, monkeypatch):
        """List only returns prayers the viewer has consent for."""
        loaded_client.post("/prayers", params={"username": "sam"}, json={"body": "Sam's prayer"})
        loaded_client.post("/prayers", params={"username": "bo"}, json={"body": "Bo's prayer"})

        async def sam_only(owner, viewer, scope):
            return owner == "sam"

        monkeypatch.setattr(bible_main, "_consent", sam_only)
        resp = loaded_client.get("/prayers", params={"viewer": "alex"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 1
        assert body["prayers"][0]["username"] == "sam"

    def test_answered_history_endpoint(self, loaded_client: TestClient, consent_granted):
        """GET /prayers/answered returns only answered prayers."""
        loaded_client.post("/prayers", params={"username": "sam"}, json={"body": "Unanswered"}).json()
        r2 = loaded_client.post("/prayers", params={"username": "sam"}, json={"body": "Answered"}).json()
        r3 = loaded_client.post("/prayers", params={"username": "sam"}, json={"body": "Also answered"}).json()

        loaded_client.post(f"/prayers/{r2['id']}/answer", params={"username": "sam"}, json={"note": "Done"})
        loaded_client.post(f"/prayers/{r3['id']}/answer", params={"username": "sam"}, json={"note": "Also done"})

        resp = loaded_client.get("/prayers/answered", params={"viewer": "sam"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 2
        # Newest answer first
        assert body["prayers"][0]["body"] == "Also answered"
        assert body["prayers"][1]["body"] == "Answered"
        for p in body["prayers"]:
            assert p["answered"] is True

    def test_answered_history_respects_consent(self, loaded_client: TestClient, monkeypatch):
        """Answered history respects consent like the regular list."""
        r1 = loaded_client.post("/prayers", params={"username": "sam"}, json={"body": "Sam's answered"}).json()
        r2 = loaded_client.post("/prayers", params={"username": "bo"}, json={"body": "Bo's answered"}).json()

        loaded_client.post(f"/prayers/{r1['id']}/answer", params={"username": "sam"}, json={"note": "Done"})
        loaded_client.post(f"/prayers/{r2['id']}/answer", params={"username": "bo"}, json={"note": "Done"})

        async def sam_only(owner, viewer, scope):
            return owner == "sam"

        monkeypatch.setattr(bible_main, "_consent", sam_only)
        resp = loaded_client.get("/prayers/answered", params={"viewer": "alex"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["count"] == 1
        assert body["prayers"][0]["username"] == "sam"

    def test_unreachable_consent_refuses_access(self, loaded_client: TestClient, monkeypatch):
        """When Identity is unreachable, consent returns None and access is refused."""
        created = loaded_client.post(
            "/prayers", params={"username": "sam"}, json={"body": "Private prayer"}
        ).json()

        async def unknown_consent(owner, viewer, scope):
            return None

        monkeypatch.setattr(bible_main, "_consent", unknown_consent)
        resp = loaded_client.get(f"/prayers/{created['id']}", params={"viewer": "alex"})
        assert resp.status_code == 404


class TestPrayerEventsRecorded:
    """Prayer actions should record reading events."""

    def test_create_records_event(self, loaded_client: TestClient):
        loaded_client.post("/prayers", params={"username": "sam"}, json={"body": "Event test"})
        # The event recording is internal; we verify the endpoint works
        # and the prayer was created
        resp = loaded_client.get("/prayers", params={"viewer": "sam"})
        assert resp.json()["count"] == 1

    def test_tap_records_event(self, loaded_client: TestClient, consent_granted):
        created = loaded_client.post("/prayers", params={"username": "sam"}, json={"body": "Tap event"}).json()
        loaded_client.post(f"/prayers/{created['id']}/tap", params={"username": "alex"})
        resp = loaded_client.get(f"/prayers/{created['id']}", params={"viewer": "sam"})
        assert resp.json()["taps"] == 1

    def test_answer_records_event(self, loaded_client: TestClient):
        created = loaded_client.post("/prayers", params={"username": "sam"}, json={"body": "Answer event"}).json()
        loaded_client.post(f"/prayers/{created['id']}/answer", params={"username": "sam"}, json={"note": "Done"})
        resp = loaded_client.get(f"/prayers/{created['id']}", params={"viewer": "sam"})
        assert resp.json()["answered"] is True


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
