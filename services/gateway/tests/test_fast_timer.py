"""Timer sentences that never need a model."""
from services.gateway import fast_timer


def test_a_timer_cancelled_by_its_length_matches_the_name_it_was_given():
    assert fast_timer.parse("cancel the two minute timer").title == "2 minute"
    assert fast_timer.parse("cancel the pasta timer").title == "pasta"
    assert fast_timer.parse("cancel the timer").title is None


def test_a_timer_set_in_plain_words():
    ask = fast_timer.parse("Set a timer for 2 minutes.")
    assert (ask.kind, ask.type, ask.duration_str, ask.title) == ("add", "timer", "2 minutes", None)
