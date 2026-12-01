"""Family game notices: the encouraging score notice, the rematch, the dethrone."""
import pytest

from services.gateway import notices

SLUG = "space-invaders"
TITLE = "Space Invaders"
NOW = 1768000000.0


def test_no_encouragement_without_a_personal_best_or_a_top_rank():
    assert notices.game_score_encouragement("sam", slug=SLUG, title=TITLE, score=100, personal_best=False, top_rank=False, now=NOW) is None


def test_a_personal_best_gets_a_warm_encouraging_notice():
    notice = notices.game_score_encouragement("sam", slug=SLUG, title=TITLE, score=1234, personal_best=True, top_rank=False, now=NOW)
    assert notice is not None
    assert notice["user"] == "sam"
    assert notice["category"] == "games"
    assert notice["kind"] == "game_score"
    assert notice["title"] == "New high score in Space Invaders"
    # Warm wording for kids: the play is the point, never the shame of the score.
    assert "personal best" in notice["body"]
    assert "1234" in notice["body"]
    assert notice["data"]["link"]["href"] == f"/family?tab=games&play={SLUG}"
    assert notice["tag"] == f"game:{SLUG}:sam"
    assert notice["once"].startswith(f"games:score:sam:{SLUG}:")
    assert notice["actions"][0]["type"] == "view"


def test_a_top_rank_gets_the_board_encouragement():
    notice = notices.game_score_encouragement("sam", slug=SLUG, title=TITLE, score=4321, personal_best=False, top_rank=True, now=NOW)
    assert notice is not None
    assert notice["title"] == f"Top of the board in {TITLE}"


def test_the_encouragement_takes_the_player_straight_to_that_game():
    notice = notices.game_score_encouragement("sam", slug=SLUG, title=TITLE, score=99, personal_best=True, top_rank=False, now=NOW)
    assert notice["data"]["link"]["route"] == "family"
    assert notice["data"]["link"]["query"] == {"tab": "games", "play": SLUG}


def test_the_rematch_is_friendly_and_asks_for_one():
    notice = notices.game_score_rematch("sam", slug=SLUG, title=TITLE, score=4321, beater="Alex", now=NOW)
    assert notice["category"] == "games"
    assert notice["kind"] == "game_rematch"
    assert notice["title"] == "Alex beat your score"
    assert "just beat your score in Space Invaders - want a rematch?" in notice["body"]
    assert notice["data"]["link"]["href"] == f"/family?tab=games&play={SLUG}"


def test_dethroned_members_tolerates_the_field_being_absent():
    assert notices.dethroned_members(None) == []
    assert notices.dethroned_members({}) == []
    assert notices.dethroned_members({"dethroned": []}) == []


def test_dethroned_members_names_the_beaten_not_the_beater():
    assert notices.dethroned_members({"dethroned": ["sam", "kid"]}, beater="alex") == ["sam", "kid"]
    assert notices.dethroned_members({"dethroned": ["sam"]}, beater="sam") == []


_SENT: list[dict] = []


@pytest.mark.asyncio
async def test_the_score_round_tells_the_player_and_the_dethroned(monkeypatch):
    from services.common import notify as notify_module

    async def send(payload, **kw):
        _SENT.append(payload)
        return True

    monkeypatch.setattr(notify_module, "send", send)
    sent = await notices.game_score_notices(
        slug=SLUG, payload={"personal_best": True, "title": TITLE, "dethroned": ["sam"]}, user="alex", score=1234, title=TITLE, now=NOW,
    )
    assert sent == 2
    assert [n["user"] for n in _SENT] == ["alex", "sam"]
    # The player who set the personal best is encouraged; the member they dethroned is asked for a rematch.
    assert _SENT[0]["kind"] == "game_score" and _SENT[0]["user"] == "alex"
    assert _SENT[1]["kind"] == "game_rematch" and _SENT[1]["user"] == "sam"
    assert "just beat your score in Space Invaders - want a rematch?" in _SENT[1]["body"]


@pytest.mark.asyncio
async def test_the_score_round_without_a_personal_best_sends_no_encouragement_but_the_rematch(monkeypatch):
    from services.common import notify as notify_module

    async def send(payload, **kw):
        _SENT.append(payload)
        return True

    monkeypatch.setattr(notify_module, "send", send)
    _SENT.clear()
    sent = await notices.game_score_notices(
        slug=SLUG, payload={"dethroned": ["sam"]}, user="alex", score=1234, title=TITLE, now=NOW,
    )
    assert sent == 1
    assert [n["kind"] for n in _SENT] == ["game_rematch"]


def test_a_plain_score_is_not_a_round_at_all():
    # Only a personal best, a top rank or a dethrone warrants a round when the
    # arcade says so; the common quiet save is skipped (no family lookup either).
    assert notices.game_round_worth_a_notice({"success": True, "score": 10}) is False
    assert notices.game_round_worth_a_notice(None) is False
    assert notices.game_round_worth_a_notice({"personal_best": True}) is True
    assert notices.game_round_worth_a_notice({"top_rank": True}) is True
    assert notices.game_round_worth_a_notice({"is_top": True}) is True
    assert notices.game_round_worth_a_notice({"rank": 1}) is True
    assert notices.game_round_worth_a_notice({"rank": 4}) is False
    assert notices.game_round_worth_a_notice({"dethroned": ["sam"]}) is True
    assert notices.game_round_worth_a_notice({"dethroned": []}) is False
