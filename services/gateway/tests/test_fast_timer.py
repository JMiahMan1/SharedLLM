"""Timer sentences that never need a model."""
from services.gateway import fast_timer


def test_a_timer_cancelled_by_its_length_matches_the_name_it_was_given():
    assert fast_timer.parse("cancel the two minute timer").title == "2 minute"
    assert fast_timer.parse("cancel the pasta timer").title == "pasta"
    assert fast_timer.parse("cancel the timer").title is None


def test_a_timer_set_in_plain_words():
    ask = fast_timer.parse("Set a timer for 2 minutes.")
    assert (ask.kind, ask.type, ask.duration_str, ask.title) == ("add", "timer", "2 minutes", None)


def test_how_much_time_is_left_needs_no_model():
    for said in ("How much time is left on the timer?", "how long is left on my timer", "what's left on the timer?",
                 "Hey Jarvis, how much longer is left on the timer", "how much time do I have left on the timer please?"):
        ask = fast_timer.parse(said)
        assert ask is not None and (ask.kind, ask.title) == ("left", None), said
    assert fast_timer.parse("how much time is left on the pasta timer?").title == "pasta"
    assert fast_timer.parse("how do I set a timer on my phone?") is None
    assert fast_timer.parse("how much time is left in the game?") is None
