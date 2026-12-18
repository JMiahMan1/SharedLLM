"""Chapter numbers the way a book's author numbers them (services/common/chapter_numbers.py).

The gateway reads a chapter number out of a question ("chapter 5 of <title>"); the
execution service finds the chapter inside a book's metadata ("Chapter Five: The Key").
Both read the numbers from this one module, so its shapes are pinned here: digits,
number words, ordinals, roman numerals, and the front matter that is never a chapter.
"""
import pytest

from services.common import chapter_numbers as cn


@pytest.mark.parametrize("token, number", [
    ("5", 5), ("05", 5), ("5th", 5), ("21st", 21),
    ("five", 5), ("Five", 5), ("twenty-one", 21), ("twenty one", 21), ("TWENTY-TWO", 22),
    ("fifth", 5), ("First", 1), ("twentieth", 20),
    ("IV", 4), ("ix", 9), ("XII", 12), ("xiv", 14),
    ("", None), ("mix", None), ("MIX", None),          # 1009 is not a chapter
    ("0", None), ("201", None),                          # past MAX_CHAPTER
])
def test_chapter_number(token, number):
    assert cn.chapter_number(token) == number


@pytest.mark.parametrize("title, number", [
    ("Chapter 5", 5),
    ("Chapter 5: The Key", 5),
    ("Chapter Five: The Key", 5),
    ("chapter five", 5),
    ("Ch. 5", 5),
    ("chap 5 - The Key", 5),
    ("Chapter IV", 4),
    ("The Fifth Chapter", 5),
    ("5th chapter", 5),
    ("5. The Key", 5),
    ("5 - The Key", 5),
    ("5: The Key", 5),
    ("V. The Key", 5),
    ("IV", 4),
    ("Five", 5),
    ("Five - The Key", 5),
    ("One", 1),
    # Not a chapter number:
    ("Introduction", None),
    ("Part Two", None),
    ("The Long Road", None),
    ("", None),
    ("I liked it", None),          # a lower-case one-letter roman is an English word
    ("1984", None),                # four digits are not a 1-3 digit chapter number
])
def test_chapter_number_in_title(title, number):
    assert cn.chapter_number_in_title(title) == number


@pytest.mark.parametrize("title", [
    "Introduction", "Prologue", "Foreword", "Preface", "About the Author",
    "Author Interview", "Interview with the Author", "Dedication", "Acknowledgments",
    "Copyright", "Contents", "Bonus Chapter", "Excerpt", "Epilogue", "Afterword",
])
def test_front_matter_is_recognised(title):
    assert cn.is_front_matter_title(title) is True


@pytest.mark.parametrize("title", [
    "The Harbour", "Chapter One: The Harbour", "The Long Road", "",
])
def test_a_chapter_of_the_story_is_not_front_matter(title):
    assert cn.is_front_matter_title(title) is False
