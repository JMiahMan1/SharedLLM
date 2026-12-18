"""Chapter numbers the way a book's author numbers them, for speech and metadata alike.

"Play chapter 5 of Wild at Heart" and an ABS chapter titled "Chapter Five: The Key"
are the same number written two ways: digits, number words, ordinals and roman
numerals all name one chapter. The parsing lives here because both the gateway
(services/gateway/library_names.py reads a chapter out of a question) and the
execution service (services/execution/handlers/audiobookshelf.py resolves the
chapter inside a book's metadata) need it, and neither service may import the
other.

Pure and standard-library only, so it is tested without a library or a network.
"""
from __future__ import annotations

import re

_UNITS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
    "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70,
         "eighty": 80, "ninety": 90}
_ORDINALS = {
    "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
    "eighth": 8, "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13,
    "fourteenth": 14, "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18,
    "nineteenth": 19, "twentieth": 20, "thirtieth": 30, "fortieth": 40, "fiftieth": 50,
}
#: Chapter numbers above this are not chapters ("chapter MIX" is a word, not 1009).
MAX_CHAPTER = 200
_ROMAN = re.compile(r"M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})", re.I)
_TENS_ALT = "|".join(_TENS)
_NUMBER_WORD = (
    rf"(?:(?:{_TENS_ALT})(?:[\s-]+(?:{'|'.join(_UNITS)}|{'|'.join(_ORDINALS)}))?"
    rf"|{'|'.join(sorted({**_UNITS, **_ORDINALS}, key=len, reverse=True))})"
)
#: The shape a chapter-number token takes: "5", "5th", "five", "twenty-one", "fifth", "IV".
CHAPTER_NUM_TOKEN = rf"\d{{1,3}}(?:st|nd|rd|th)?|{_NUMBER_WORD}|[ivxlcdm]{{1,8}}"

#: "chapter 4", "chapter four", "chapter IV", "ch. 4", "chapter twenty-one".
CHAPTER_AFTER = re.compile(
    rf"\b(?:chapter|chap\.|ch\.)\s*(?P<num>{CHAPTER_NUM_TOKEN})\b",
    re.I,
)
#: "the fourth chapter", "the 4th chapter", "the twenty-first chapter".
CHAPTER_BEFORE = re.compile(
    rf"\b(?P<num>\d{{1,3}}(?:st|nd|rd|th)|{_NUMBER_WORD})\s+chapter\b",
    re.I,
)


def chapter_number(token: str) -> int | None:
    """A chapter number in digits, words, an ordinal or roman numerals (4, four, fourth, IV)."""
    token = str(token or "").strip().strip(".:").lower()
    if not token:
        return None
    number: int | None = None
    if token.isdigit():
        number = int(token)
    elif m := re.fullmatch(r"(\d+)(?:st|nd|rd|th)", token):
        number = int(m.group(1))
    else:
        parts = [p for p in re.split(r"[\s-]+", token) if p]
        if len(parts) == 1 and parts[0] in _UNITS:
            number = _UNITS[parts[0]]
        elif len(parts) == 1 and parts[0] in _ORDINALS:
            number = _ORDINALS[parts[0]]
        elif len(parts) == 1 and parts[0] in _TENS:
            number = _TENS[parts[0]]
        elif len(parts) == 2 and parts[0] in _TENS:
            tail = _UNITS.get(parts[1]) or _ORDINALS.get(parts[1])
            number = _TENS[parts[0]] + tail if tail and tail < 10 else None
        elif len(parts) == 1 and _ROMAN.fullmatch(parts[0]):
            values = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}
            total = 0
            for i, ch in enumerate(parts[0]):
                value = values[ch]
                total += -value if i + 1 < len(parts[0]) and values[parts[0][i + 1]] > value else value
            number = total or None
    if number is None or not 1 <= number <= MAX_CHAPTER:
        return None
    return number


# --- A chapter's own title ---------------------------------------------------------------

#: "Chapter 5: The Key", "Chapter Five", "Ch. 5", "chap 5 - ...": the author's marker.
_TITLE_CHAPTER_AFTER = re.compile(
    rf"^\s*(?:chapter|chap\.?|ch\.?)\s+(?P<num>{CHAPTER_NUM_TOKEN})\b",
    re.I,
)
#: "The Fifth Chapter", "5th chapter".
_TITLE_CHAPTER_BEFORE = re.compile(
    rf"^\s*(?:the\s+)?(?P<num>\d{{1,3}}(?:st|nd|rd|th)?|{_NUMBER_WORD})\s+chapter\b",
    re.I,
)
#: "5. The Key", "5 - The Key", "5: The Key" (the shape services/storage/book_chapters.py numbers by).
_TITLE_DIGIT_PREFIX = re.compile(r"^\s*(?P<num>\d{1,3}(?:st|nd|rd|th)?)\s*(?:[.:)\-\u2013\u2014]\s*|\s+)(?P<title>\S.*)?$")
#: "V. The Key", "IV" (the shape services/storage/book_chapters.py numbers by).
_TITLE_ROMAN_PREFIX = re.compile(r"^\s*(?P<num>[IVXLC]{1,7})(?:\s*[.:\-\u2013\u2014]\s*(?P<title>\S.*)?|\s*$)", re.I)
#: "Five", "Five - The Key" (the shape services/storage/book_chapters.py numbers by).
_TITLE_WORD_PREFIX = re.compile(rf"^\s*(?P<num>{_NUMBER_WORD})\s*(?:[.:\-\u2013\u2014]\s*(?P<title>.*))?$", re.I)

#: Labels that are front or back matter rather than a chapter of the story (the shape
#: services/storage/book_chapters.py uses, plus the extras an audiobook's chapter list
#: carries: interviews, bonuses, excerpts).
_MATTER_TITLE = re.compile(
    r"^(?:cover|title(?:\s+page)?|half\s+title|copyright|contents|table\s+of\s+contents|toc|"
    r"dedication|epigraph|acknowledg(?:e)?ments?|foreword|preface|introduction|prologue|"
    r"epilogue|afterword|about\s+the\b.*|also\s+by\b.*|other\s+books\s+by\b.*|"
    r"praise\s+for\b.*|endorsements?|notes|endnotes|bibliography|index|glossary|appendix\b.*|"
    r"study\s+guide|discussion\s+guide|readers?\s+guide|front\s+matter|back\s+matter|"
    r"part\s+\w+\b.*|book\s+(?:[ivxlc]+|\d+|one|two|three|four|five)\b.*|"
    r"(?:author|guest|reader)s?\s+interviews?\b.*|interviews?\b.*|bonus\b.*|excerpts?\b.*|"
    r"author\s+note\b.*|a\s+note\s+from\b.*|"
    r"unabridged\s+excerpt\b.*|what\s+you\s+should\s+know\b.*)$",
    re.I,
)


def chapter_number_in_title(title: str) -> int | None:
    """The chapter number a chapter's own title identifies, the way its author numbered it.

    "Chapter 5: The Key", "Chapter Five", "Ch. 5", "The Fifth Chapter", "5. The Key",
    "V. The Key" and "Five" all give 5; "Introduction", "Part Two" and "The Long Road"
    give None: they do not number a chapter.
    """
    text = str(title or "").strip()
    if not text:
        return None
    for pattern in (_TITLE_CHAPTER_AFTER, _TITLE_CHAPTER_BEFORE, _TITLE_DIGIT_PREFIX,
                    _TITLE_ROMAN_PREFIX, _TITLE_WORD_PREFIX):
        m = pattern.match(text)
        if not m:
            continue
        raw = m.group("num")
        # A lower-case one-letter roman numeral is an English word ("I liked it").
        if len(raw) == 1 and raw.isalpha() and raw.islower():
            continue
        number = chapter_number(raw)
        if number is not None:
            return number
    return None


def is_front_matter_title(title: str) -> bool:
    """Whether a chapter title is front or back matter rather than a chapter of the story."""
    return bool(_MATTER_TITLE.match(str(title or "").strip()))
