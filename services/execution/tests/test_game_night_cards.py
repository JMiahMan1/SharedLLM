import os
import sys

sys.path.insert(0, os.path.abspath("."))

from services.execution.handlers.game_nights import game_night_leaderboard_card


def test_game_night_leaderboard_card_shows_rsvp_standings():
    night = {
        "id": "gn-1",
        "organiser": "alex",
        "title": "Friday Family Game Night",
        "start_time": "2026-12-25T19:00:00-07:00",
        "duration_minutes": 60,
        "game_slug": "trivia",
        "invitees": ["sam", "mia", "jo"],
        "rsvp": {"sam": "join", "mia": "decline"},
    }

    card = game_night_leaderboard_card(night)

    assert card["kind"] == "game"
    assert card["title"] == "Friday Family Game Night"
    assert "60 min" in (card.get("detail") or "")
    assert "trivia" in (card.get("detail") or "")
    assert card["stats"] == [
        {"label": "alex", "value": "Host"},
        {"label": "sam", "value": "Joined"},
        {"label": "mia", "value": "Can't make it"},
        {"label": "jo", "value": "Invited"},
    ]


def test_game_night_leaderboard_card_handles_missing_optional_fields():
    card = game_night_leaderboard_card({"title": "Game time", "organiser": "mom", "invitees": []})

    assert card["kind"] == "game"
    assert card["title"] == "Game time"
    assert card["stats"] == [{"label": "mom", "value": "Host"}]
