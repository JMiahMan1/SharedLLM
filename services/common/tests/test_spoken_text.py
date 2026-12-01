"""Wordiness rules of ``plain_speech``: markup the eye may have, but a voice must never read."""
from services.common.spoken_text import plain_speech


def test_none_and_blank_speak_nothing():
    assert plain_speech(None) == ""
    assert plain_speech("") == ""
    assert plain_speech("   \n  ") == ""


def test_emphasis_marks_go_words_stay():
    assert plain_speech("**bold** normal *ital* __under__ _thin_ ~~gone~~") == \
        "bold normal ital under thin gone"


def test_snake_case_is_never_broken():
    assert plain_speech("switch on light.living_room and file_name_backup") == \
        "switch on light.living_room and file_name_backup"


def test_multiplication_between_numbers_becomes_times():
    assert plain_speech("3*4 is 12; also 5 * 6") == "3 times 4 is 12; also 5 times 6"


def test_a_heading_becomes_its_own_sentence():
    assert plain_speech("## Setup Guide") == "Setup Guide."
    assert plain_speech("#### Still?\nBody text") == "Still?\nBody text"


def test_bulleted_and_numbered_items_are_separate_sentences():
    assert plain_speech("- Wash the dishes\n* Dry the plates\n1. Rinse the rack\n2) Wipe the counter") == \
        "Wash the dishes.\nDry the plates.\nRinse the rack.\nWipe the counter."


def test_a_code_fence_goes_and_inline_code_keeps_its_words():
    assert plain_speech("Before\n```python\nx = 1\n```\nAfter") == "Before\nAfter"
    assert plain_speech("snapshot ```yesterday.jpg``` now") == "snapshot now"
    assert plain_speech("run `systemctl restart` now") == "run systemctl restart now"


def test_a_link_speaks_as_its_text_never_its_address():
    assert plain_speech("[Music Assistant](https://github.com/music-assistant/server)") == \
        "Music Assistant"


def test_a_bare_url_speaks_as_its_host():
    assert plain_speech("see https://github.com/music-assistant/server for details") == \
        "see github.com for details"
    assert plain_speech("go to https://www.github.com/a?b=1.") == "go to github.com."


def test_table_cells_speak_as_comma_phrases_without_the_separator():
    assert plain_speech("| Name | Qty |\n|---|---:|\n| Milk | 2 |") == "Name, Qty.\nMilk, 2."


def test_emoji_and_pictographs_go():
    assert plain_speech("Great job! \U0001f389\u2728\U0001f1fa\U0001f1f8 Well done. \u23f0") == "Great job! Well done."


def test_symbols_are_worded_or_dropped():
    assert plain_speech("Chat & Docs -> settings / gremlin") == "Chat and Docs, settings or gremlin"
    assert plain_speech("<b>Loud</b> word [1] [^1] stray | mark") == "Loud word stray mark"
    assert plain_speech("> quoted words") == "quoted words"


def test_repeated_punctuation_collapses_but_an_ellipsis_stays():
    assert plain_speech("Yes!! Really?? Okay,, done..") == "Yes! Really? Okay, done."
    assert plain_speech("Wait... then go") == "Wait... then go"


def test_punctuation_apostrophes_and_contractions_stay():
    assert plain_speech("It's Ben's: won't you (please) read it? \"Yes,\" she said; 30% / 45\u00b0.") == \
        "It's Ben's: won't you (please) read it? \"Yes,\" she said; 30% or 45\u00b0."


def test_ssmd_annotations_and_pause_marks_pass_untouched():
    src = 'Say[hello]{rate="slow"} there...500ms now'
    assert plain_speech(src) == src
    assert plain_speech("alpha\x02beta") == "alpha\x02beta"


def test_citations_go_but_running_brackets_stay():
    assert plain_speech("See the paper [12] and [^3] (some note) more") == "See the paper and (some note) more"


def test_a_long_markdown_reply_becomes_plain_spoken_lines():
    reply = ("## Starting **Music Assistant** up now\n"
             "- Turning off the lamp right away\n"
             "- Closing the door quietly\n"
             "[Music Assistant](https://github.com/music-assistant/server) will be ready \U0001f389\n")
    assert plain_speech(reply) == ("Starting Music Assistant up now.\n"
                                   "Turning off the lamp right away.\n"
                                   "Closing the door quietly.\n"
                                   "Music Assistant will be ready")


def test_arrows_become_spoken_pauses():
    assert plain_speech("A -> B") == "A, B"
    assert plain_speech("A -> -> B") == "A, B"
    assert plain_speech("Step 1: open app -> tap Settings") == "Step 1: open app, tap Settings"
    assert plain_speech("-> next") == "next"
    assert plain_speech("A ->") == "A"
    assert plain_speech("First line\n-> Second line") == "First line. Second line"
    assert plain_speech("Alpha \u2192 Beta") == "Alpha, Beta"
    assert plain_speech(
        "Alpha \u2794 Beta \u27a4 Gamma \u279f Delta"
    ) == "Alpha, Beta, Gamma, Delta"
