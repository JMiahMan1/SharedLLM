"""Long prose prompts must not be hijacked by the plain media fast path."""
import pytest

from services.gateway.main import is_plain_media_command


@pytest.mark.parametrize("query", [
    (
        "You are a screenwriter. Write a romantic video scene in a kitchen. "
        "The characters stop at the door and talk softly for a moment before dinner."
    ),
    (
        "Please write a detailed romantic video scene in a warm kitchen where the husband "
        "comes home and they stop at the counter and talk together before dinner and then embrace happily"
    ),
    "Write a romantic video scene where they stop the music and talk.",
    "Describe a scene for a movie where she stops at the door.",
    "Stop the music. Write a video prompt.",
    "What is the next song?",
])
def test_long_or_prose_prompt_is_not_a_plain_media_command(query):
    assert is_plain_media_command(query) is False


@pytest.mark.parametrize("query", [
    "stop",
    "Pause please.",
    "Jarvis, stop",
    "Can you skip this track?",
    "Since you can't skip the track, stop the music please.",
    "Just stop the music on the study TV.",
    "stop the video",
    "pause the music",
    "next song",
    "skip back 30 seconds",
    "next chapter",
    "go to chapter 5",
    "speed 1.5",
    "set a sleep timer for 30 minutes",
    "stop at the end of the chapter",
    "stop playing in 20 minutes",
])
def test_short_direct_media_commands_still_match(query):
    assert is_plain_media_command(query) is True


@pytest.mark.parametrize("query", ["Stop the timer", "Pause the vacuum"])
def test_non_media_commands_are_still_rejected(query):
    assert is_plain_media_command(query) is False
