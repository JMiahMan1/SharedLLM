"""Tests for Choose-Your-Own-Adventure family stories (family_games + talk)."""
from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from services.execution.handlers import family_games as games
from services.execution.handlers import talk
from services.execution.schemas import TalkRequest, UserContext


def test_all_bundled_stories_have_valid_graphs_and_reachable_endings():
    assert len(games.STORY_ADVENTURES) >= 3
    for story in games.STORY_ADVENTURES:
        title = story["title"]
        passages = story["passages"]
        start = story["start"]
        assert start in passages, f"{title}: missing start passage {start}"

        # BFS reachability from start
        visited: set[str] = set()
        queue = [start]
        endings = 0
        while queue:
            pid = queue.pop(0)
            if pid in visited:
                continue
            visited.add(pid)
            node = passages[pid]
            assert str(node.get("text") or "").strip(), f"{title}/{pid}: empty text"
            choices = node.get("choices") or []
            if not choices:
                endings += 1
            else:
                assert len(choices) >= 2, f"{title}/{pid}: non-ending needs >= 2 choices"
                for c in choices:
                    assert str(c.get("text") or "").strip()
                    goto = c["goto"]
                    assert goto in passages, f"{title}/{pid}: broken goto {goto}"
                    queue.append(goto)

        assert endings >= 2, f"{title}: expected multiple reachable endings"
        unreachable = set(passages) - visited
        assert not unreachable, f"{title}: unreachable passages {unreachable}"


def test_story_choice_matching_and_roster_enforcement():
    story = games.STORY_ADVENTURES[0]  # The Lantern and the Lost Lamb
    reg = games.GameRegistry()
    state = reg.start_story(
        "room-1",
        story=story,
        roster={"mom": "mom", "noah": "noah"},
        roster_names={"mom": "Mom", "noah": "Noah"},
    )
    prompt = games.story_prompt(state)
    assert "The Lantern and the Lost Lamb" in prompt
    assert "1." in prompt and "2." in prompt

    # Non-roster caller is silently ignored
    ignored = games.apply_story_choice(state, "stranger", "1")
    assert ignored["ignored"] is True
    assert state.passage == "dusk"

    # Nonsense reply does not advance
    bad = games.apply_story_choice(state, "noah", "banana")
    assert bad["valid"] is False
    assert state.passage == "dusk"

    # Choice by wrapped number word ("I pick choice one")
    r1 = games.apply_story_choice(state, "noah", "I pick choice one")
    assert r1["valid"] is True
    assert r1["ending"] is False
    assert r1["stars"] == 1
    assert state.passage == "lantern"

    # Choice by distinctive word ("hymn" -> choice 2 "song")
    r2 = games.apply_story_choice(state, "mom", "sing the hymn")
    assert r2["valid"] is True
    assert state.passage == "song"

    # Choice to ending ("2" -> "homer")
    r3 = games.apply_story_choice(state, "noah", "2")
    assert r3["valid"] is True
    assert r3["ending"] is True
    assert state.over is True
    assert r3["stars"] == 2

    # Further replies after ending are ignored
    after = games.apply_story_choice(state, "mom", "1")
    assert after["ignored"] is True


@pytest.mark.asyncio
async def test_talk_story_start_answer_ending_and_stop(monkeypatch):
    from types import SimpleNamespace

    posted: list[str] = []

    async def fake_request(provider, method, endpoint, **kwargs):
        if method == "POST" and kwargs.get("data"):
            posted.append(str(kwargs["data"].get("message") or ""))
        return True, {"ocs": {"data": [
            {"actorId": "noah", "displayName": "Noah"},
            {"actorId": "mom", "displayName": "Mom"},
        ]}}, ""

    monkeypatch.setenv("FAMILY_GAMES_ENABLED", "1")
    monkeypatch.setattr(talk, "_talk_request_with_retry", fake_request)
    monkeypatch.setattr(talk, "_bank_game_stars", AsyncMock())
    monkeypatch.setattr("services.execution.activity.record", AsyncMock())
    monkeypatch.setattr(games.random, "choice", lambda seq: seq[0])
    games.registry.drop("tok-story")

    provider = SimpleNamespace(username="mom", password="x")
    start_req = TalkRequest(
        user_context=UserContext(user="mom"),
        action="game",
        token="tok-story",
        game_command="start",
        game_kind="story",
    )
    res = await talk._run_game_command(start_req, provider)
    assert res.status == "SUCCESS", res.message
    assert len(posted) == 1
    assert "The Lantern and the Lost Lamb" in posted[0]

    # Answer choice 1 -> lantern, choice 1 -> rocks, choice 1 -> starlight (ending)
    for choice in ("1", "1", "1"):
        ans_req = TalkRequest(
            user_context=UserContext(user="noah"),
            action="game",
            token="tok-story",
            game_command="answer",
            message=choice,
        )
        ans_res = await talk._run_game_command(ans_req, provider)
        assert ans_res.status == "SUCCESS", ans_res.message

    # Story ended and was dropped from registry
    assert games.registry.get("tok-story") is None
    assert any("The End!" in m for m in posted)

    # Stop regex matches "stop the story"
    assert talk._STOP_GAME.match("stop the story")
    assert talk._STOP_GAME.match("please end this story!")
