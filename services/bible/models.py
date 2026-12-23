# services/bible/models.py
"""SQLModel tables for the Bible service.

Three very different kinds of data live here and they are kept apart on purpose:

1. **Corpus** (``BibleVersion`` / ``BibleEdition`` / ``BibleBook`` /
   ``BibleVerse`` / ``StudyNote`` / ``Devotional``) -- imported, immutable,
   shared by every user. Never written to on a request path; only the importer
   writes here.
2. **Reading state** (``UserBibleState`` / ``VerseMark`` / ``ReadingEvent`` /
   ``AchievementEarned``) -- per user, written on nearly every tap, and the
   only place a reader's own behaviour is recorded.

The corpus has **two axes, not one**. ``BibleVersion`` is the translation --
``nkjv`` is *the* New King James Version, imported exactly once, because two
copies of the same translation would drift apart. ``BibleEdition`` is a study
Bible published on top of that translation -- the Thomas Nelson NKJV Study
Bible, the MacArthur NKJV, a set of sermons, someone else's commentary. The
verse text is identical across editions of one translation, so
``BibleVerse`` is keyed on the translation alone and is never duplicated;
only ``StudyNote`` carries ``edition_code``. That is what lets a family read
NKJV from one study Bible on Sunday and another on Wednesday without either
one overwriting the other, and it is why ``import_notes()`` deletes by
``(version_code, edition_code)`` rather than by version.

Nothing here holds Scripture text the user wrote, a note body, or a quiz
answer the user should not see again: notes live in Nextcloud (they are Notes,
not Bible rows), and event payloads are shapes the API defines, not blobs.

The whole corpus + user state is one SQLite file at ``/data/bible.db`` so the
read path never needs a network round trip to the UI -- see
docs/BIBLE_STUDY.md "Reading is offline-first".
"""
from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import LargeBinary, UniqueConstraint
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    """Now, in UTC, with its zone attached (sqlmodel refuses naive datetimes)."""
    return datetime.now(UTC)


class BibleVersion(SQLModel, table=True):
    """One imported translation. ``code`` is the lowercase short id used in
    URLs and query params (``kjv``, ``asv``, ``web``, ``ylt``)."""

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    code: str = Field(index=True, unique=True)
    name: str
    language: str = Field(default="en")
    # "public_domain" | "copyrighted" -- gates what the UI may offer and keeps
    # the licensing decision next to the text it applies to.
    license_class: str = Field(default="public_domain")
    # Verse count read at import time. A mismatch against reality is how a
    # truncated download announces itself instead of silently serving holes.
    verse_count: int = Field(default=0)
    imported_at: datetime = Field(default_factory=utcnow)


class BibleEdition(SQLModel, table=True):
    """One study Bible published on top of an imported translation.

    A translation answers "whose words are these"; an edition answers "who is
    explaining them". They are separate rows because a family will own more than
    one study Bible over the same translation -- two commentaries, a study Bible
    plus a set of sermons, the same notes in a second language -- and the text
    underneath is shared, not re-imported.

    ``code`` is the id used in query params (``nkjv-tmn``, ``nkjv-macarthur``)
    and is unique across the whole corpus, so an edition may be named without
    repeating the translation. Every installed translation gets at least one
    edition: the implicit ``<code>`` row meaning "text only, no study material",
    which is what makes "this translation has no notes" a question with an
    answer rather than a gap in the data.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    code: str = Field(index=True, unique=True)
    version_code: str = Field(index=True)
    name: str
    publisher: str = Field(default="")
    language: str = Field(default="en")
    # A study Bible is separately licensed from the translation it explains, so
    # this repeats the licence rather than inheriting it.
    license_class: str = Field(default="public_domain")
    rights_holder: str = Field(default="")
    # Notes read at import time. Read back so the picker can say "12,055 notes"
    # without counting 44k rows per request.
    note_count: int = Field(default=0)
    note_kinds: str = Field(default="")
    imported_at: datetime = Field(default_factory=utcnow)


class BibleBook(SQLModel, table=True):
    """One book of one imported version.

    Books exist per version because a partial import is legitimate (an
    abridged or partial-language edition) and the reader must be able to show
    a book list that matches what it can actually serve.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    version_code: str = Field(index=True)
    osis: str = Field(index=True)
    name: str
    order: int = Field(default=0)
    chapters: int = Field(default=0)


class BibleVerse(SQLModel, table=True):
    """A single verse. Primary key is the natural key -- there is no reason for
    an autoincrement id on an immutable row, and the natural key is what every
    query uses."""

    __table_args__ = {"extend_existing": True}
    version_code: str = Field(primary_key=True)
    osis: str = Field(primary_key=True)
    chapter: int = Field(primary_key=True)
    verse: int = Field(primary_key=True)
    text: str


class Devotional(SQLModel, table=True):
    """One day's devotional from one source.

    ``day_of_year`` is the addressing scheme every devotional on earth uses
    (``?doy=N``), which is what makes a day-addressable table work for
    year-round sources and for local files dropped into the devotionals
    directory.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    source: str = Field(index=True)
    work: str = Field(index=True)
    day_of_year: int = Field(index=True)
    title: str = Field(default="")
    reference: str = Field(default="")
    text: str = Field(default="")
    # Set when the entry is a pointer at another site rather than vendored
    # text (the BLB devotionals). One of "text" | "link".
    kind: str = Field(default="text")
    url: str = Field(default="")
    # Day of the month the entry starts at, for sources addressed by month/day
    # rather than day-of-year. 0 when not applicable.
    month: int = Field(default=0)
    day: int = Field(default=0)


class UserBibleState(SQLModel, table=True):
    """Per-user reading position and typographic preferences.

    One row per user, written whenever the reader moves. The UI reads this on
    cold start to open where the reader left off, which is the single most
    important feel in a reading app.
    """

    __table_args__ = {"extend_existing": True}
    username: str = Field(primary_key=True)
    last_book: str = Field(default="")
    last_chapter: int = Field(default=1)
    last_verse: int = Field(default=1)
    # How far into the verse the reader's top edge was when they stopped (0 to 1),
    # so returning lands exactly where they were rather than at the verse's top.
    last_verse_fraction: float = Field(default=0.0)
    last_open_day: str = Field(default="")
    last_read_at: datetime | None = None
    default_version: str = Field(default="")
    default_edition: str = Field(default="")
    # The reader's own favourite, kept apart from the default so that "start me
    # where I left off" and "open my favourite" stay two different decisions.
    favorite_version: str = Field(default="")
    # The translation set beside the default one when the reader compares. Blank
    # means no comparison; it is never guessed, because quietly showing a second
    # version the reader did not ask for would make it unclear which words they
    # are reading.
    compare_version: str = Field(default="")
    # Whether study panels may show commentary published against another
    # translation. Off by default: such a note is commentary on different words.
    cross_version_notes: bool = Field(default=False)
    # Whether the chapter's commentary sits beside the text while reading, rather
    # than waiting behind a tap. Off by default so the reader starts as text.
    show_notes: bool = Field(default=False)
    font_scale: float = Field(default=1.0)
    line_height: float = Field(default=1.6)
    theme: str = Field(default="serif")
    # The paper the text is set on: an opaque page, never the app background.
    page: str = Field(default="dark")
    # Daily reading reminder, "HH:MM" local time; empty is off.
    reminder_time: str = Field(default="")
    # Whether to send reengagement nudges to this reader when they have not read
    # recently. Off by default for readers who set a reminder time; the reminder
    # covers them. On by default for everyone else.
    reengage: bool = Field(default=True)
    # ISO day of the last reengagement nudge sent, so the same day is never
    # nudged twice. Empty means no nudge has been sent yet.
    reengage_last_sent: str = Field(default="")
    read_aloud_voice: str = Field(default="")
    split_view: str = Field(default="compare")
    #: How a chapter is set: "flow" (verses run on in paragraphs, as a printed
    #: Bible) or "verses" (one verse to a line).
    layout: str = Field(default="flow")
    #: Imported devotional whose daily reading leads the Today tab; blank
    #: uses the built-in devotional sources.
    devotional_work: str = Field(default="")
    #: Whether the reader has used their one grace day for the current streak.
    #: A grace day preserves the streak across one missed day.
    grace_day_used: bool = Field(default=False)
    #: Date the grace day was used (ISO format), empty if none used.
    grace_day_date: str = Field(default="")
    #: Last reading plan being followed, if the reader was in a plan.
    last_plan_id: str = Field(default="")
    #: Last plan day read (1-based), for deep linking back to that day's reading.
    last_plan_day: int = Field(default=0)
    #: Last imported study book being read (book ID).
    last_study_book_id: int = Field(default=0)
    #: Last study section/page ordinal read.
    last_study_section_ordinal: int = Field(default=0)
    #: How far into the section the reader's top edge was (0 to 1).
    last_study_scroll_fraction: float = Field(default=0.0)
    #: Whether to send family quiz-nudge notifications when the reader counts
    #: their first daily game. Defaults on; readers may turn it off in Bible
    #: preferences.
    quiz_nudges: bool = Field(default=True)


class VerseMark(SQLModel, table=True):
    """A highlight or bookmark.

    ``note_path`` points at a note in Nextcloud -- the note *body* is not
    duplicated here (see docs/BIBLE_STUDY.md "one notes store").
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True)
    version_code: str = Field(default="")
    osis: str = Field(index=True)
    chapter: int = Field(default=1)
    verse_start: int = Field(default=1)
    verse_end: int | None = None
    kind: str = Field(default="highlight")
    color: str = Field(default="")
    note_path: str = Field(default="")
    note_preview: str = Field(default="")
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class StudyNote(SQLModel, table=True):
    """Study material published alongside the text of one verse.

    Extracted separately from the verse text so reading is never slowed down by
    commentary, and keyed by the same canonical position the verse uses so the
    reader can ask "explain this verse" without a second lookup table. ``verse``
    is 0 for material that belongs to the whole chapter.

    ``edition_code`` is what makes several study Bibles of the same translation
    coexist: two rows with the same position and kind are two different
    commentaries, not a duplicate, so this column is part of a note's identity
    rather than a label on it.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    version_code: str = Field(index=True)
    edition_code: str = Field(default="", index=True)
    osis: str = Field(index=True)
    chapter: int = Field(default=1)
    verse: int = Field(default=0)
    kind: str = Field(default="commentary", index=True)
    ordinal: int = Field(default=0)
    body: str = Field(default="")
    source: str = Field(default="")
    imported_at: datetime = Field(default_factory=utcnow)


class NarrationAudio(SQLModel, table=True):
    """A spoken rendering of one piece of a passage, kept so it is only synthesised once.

    A whole passage is spoken as a *sequence* of chunks, because the speech
    engine's window is about a thousand characters and because a reader should
    hear the first sentence while the rest is still being rendered. ``key`` is a
    digest of translation, reference, voice, chunk index *and the chunk's own
    text* (see ``narration.chunk_key``), so re-importing a translation cannot
    leave a chunk's audio sitting under a key that now means different words.
    ``audio`` holds the WAV bytes as SQLite stores them -- a chunk is a fraction
    of a megabyte, far cheaper than re-running the engine when somebody presses
    Play again.
    """

    __table_args__ = {"extend_existing": True}
    key: str = Field(primary_key=True)
    version_code: str = Field(default="", index=True)
    reference: str = Field(default="")
    voice: str = Field(default="")
    #: Which piece of the passage this is. Rows written before passages were
    #: split predate the column and read back as 0, which is also the first
    #: chunk, so an old row is simply a passage that happens to be one piece.
    chunk_index: int = Field(default=0, index=True)
    verse_count: int = Field(default=0)
    mime_type: str = Field(default="audio/wav")
    audio: bytes = Field(default=b"", sa_type=LargeBinary)
    created_at: datetime = Field(default_factory=utcnow)


class LexiconEntry(SQLModel, table=True):
    """One Strong's dictionary entry, read from a concordance in the library.

    ``strongs`` is ``H1843`` or ``G2744``. ``usage`` is a JSON list of the
    KJV's renderings, ``[{"word": "mercy", "count": 137}, ...]``, and
    ``usage_total`` their sum, which is how often the KJV translates the word.
    """

    __table_args__ = {"extend_existing": True}
    strongs: str = Field(primary_key=True)
    language: str = Field(default="")  # hebrew, aramaic or greek
    transliteration: str = Field(default="")
    part_of_speech: str = Field(default="")
    gk: str = Field(default="")
    definition: str = Field(default="")
    usage: str = Field(default="[]")
    usage_total: int = Field(default=0)
    source: str = Field(default="")
    imported_at: datetime = Field(default_factory=utcnow)


class ConcordanceLine(SQLModel, table=True):
    """One verse a Strong's number is in, as the concordance prints it."""

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    strongs: str = Field(index=True)
    osis: str = Field(index=True)
    chapter: int = Field(index=True)
    verse: int
    word: str = Field(default="")
    context: str = Field(default="")


class ConcordanceGuess(SQLModel, table=True):
    """The number a KJV word nearly always carries in one Testament.

    Read from the concordance itself: where it prints "loved" in the New
    Testament, nine times in ten or more it is G25. The word-for-word view
    uses it, marked as inferred, for a verse line the scan did not keep.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    word: str = Field(index=True)
    testament: str = Field(default="")  # "OT" or "NT"
    strongs: str = Field(default="")
    share: float = Field(default=0.0)
    samples: int = Field(default=0)


class InterlinearVerse(SQLModel, table=True):
    """One verse of an imported interlinear (see ``services/bible/interlinear``).

    ``words`` is a JSON list, one object per original-language word:
    ``w`` original, ``t`` transliteration, ``e`` English, ``s`` Strong's,
    ``g`` grammar code, ``l`` lexical form, ``d`` gloss, and ``k`` the
    edition code when the word is not in every edition.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    book: str = Field(index=True)
    chapter: int = Field(index=True)
    verse: int
    language: str = Field(default="")
    words: str = Field(default="[]")
    source: str = Field(default="")
    imported_at: datetime = Field(default_factory=utcnow)


class ImportRun(SQLModel, table=True):
    """One attempt to install a translation or a study Bible.

    The refusals are the interesting half. "Extracted 2 of 66 books, so nothing
    was written" and "the checksum does not match the manifest" are answers the
    operator has to be able to find after the fact, so failed runs are recorded
    exactly like successful ones. ``log`` is the newline-joined transcript the
    admin page shows; ``status`` is ``succeeded`` or ``failed``.

    ``source`` names where the bytes came from -- a path, an upload, or
    ``provider:id`` -- so the same translation installed two ways is
    distinguishable. No scripture text is stored here.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    source: str = Field(default="", index=True)
    kind: str = Field(default="json", index=True)
    code: str = Field(default="", index=True)
    name: str = Field(default="")
    provider: str = Field(default="")
    provider_id: str = Field(default="")
    status: str = Field(default="", index=True)
    message: str = Field(default="")
    verse_count: int = Field(default=0)
    book_count: int = Field(default=0)
    note_count: int = Field(default=0)
    log: str = Field(default="")
    duration_ms: int = Field(default=0)
    created_at: datetime = Field(default_factory=utcnow)


class ReadingEvent(SQLModel, table=True):
    """One thing the reader did.

    Metadata only: the kind, a reference, and a small numeric value. Never the
    text of a chapter read, a note written, or a question asked. The consent
    boundary is the same one Identity's ``FeatureUsage`` enforces, and the
    events themselves are opt-in sharing (``UserActivitySharing``).
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True)
    kind: str = Field(index=True)
    ref: str = Field(default="")
    day: str = Field(index=True)
    value: int = Field(default=0)
    created_at: datetime = Field(default_factory=utcnow)


class AchievementEarned(SQLModel, table=True):
    """The bank of achievements a user has earned.

    Definitions stay in ``bible_achievements.json`` and progress stays derived
    (see ``achievements.py``, which mirrors services/geo/achievements.py); this
    table exists only to make ``earned_on`` stable, so a user cannot lose a
    badge because a rule's inputs were re-evaluated.
    """

    __table_args__ = {"extend_existing": True}
    username: str = Field(primary_key=True)
    achievement_id: str = Field(primary_key=True)
    points: int = Field(default=0)
    earned_on: date = Field(default_factory=date.today)

class GameScore(SQLModel, table=True):
    """One finished Bible game.

    The questions are not stored: they are regenerated from ``(mode, seed,
    version)``, which is also how the server scores an attempt without ever
    sending the answer key to the client. Only the first daily-quiz attempt of
    a day ``counts`` toward the family leaderboard and stars; replays are
    practice.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True)
    mode: str = Field(index=True)
    day: str = Field(index=True)
    seed: str = Field(default="")
    version_code: str = Field(default="")
    correct: int = Field(default=0)
    total: int = Field(default=0)
    duration_ms: int = Field(default=0)
    counted: bool = Field(default=False)
    #: The choices made, as a JSON list, so the attempt can be reviewed later
    #: by regenerating the questions. Empty for attempts from before reviews.
    answers: str = Field(default="")
    created_at: datetime = Field(default_factory=utcnow)


class AuthoredQuestion(SQLModel, table=True):
    """A quiz question Jarvis wrote and the corpus verified.

    Rows are written only by :mod:`services.bible.quiz_authoring`, after the
    reference was found in ``version_code`` and the answer was checked against
    that verse. The coordinates are kept alongside the display reference so a
    question can be re-checked (and skipped) if the corpus is re-imported, and
    ``options`` holds the four choices as JSON in the order the server built
    them. ``active`` lets an operator retire a question without deleting it.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    version_code: str = Field(index=True)
    kind: str = Field(index=True)
    osis: str = Field(default="")
    chapter: int = Field(default=0)
    verse: int = Field(default=0)
    reference: str = Field(default="")
    prompt: str = Field(default="")
    answer: str = Field(default="")
    options: str = Field(default="[]")
    model: str = Field(default="")
    active: bool = Field(default=True)
    created_at: datetime = Field(default_factory=utcnow)


class MemoryVerse(SQLModel, table=True):
    """A verse (or short passage) a reader is memorising.

    The text is never stored: it is read from the corpus in ``version_code``
    each time, so a recall is always graded against the Bible on the server.
    ``level`` climbs the recall ladder (0 read, 1 fill the gaps, 2 first
    letters, 3-4 full recall, 5 mastered); ``due_on`` is the next review.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True)
    ref: str = Field(default="")
    osis: str = Field(default="")
    chapter: int = Field(default=1)
    verse_start: int = Field(default=1)
    verse_end: int = Field(default=1)
    version_code: str = Field(default="")
    set_id: str = Field(default="")
    level: int = Field(default=0)
    due_on: str = Field(default="", index=True)
    reviews: int = Field(default=0)
    lapses: int = Field(default=0)
    last_score: float = Field(default=0.0)
    created_at: datetime = Field(default_factory=utcnow)


class PlanEnrollment(SQLModel, table=True):
    """A reader following a reading plan.

    The plan itself is data (``games/plans.json``); this row is only when the
    reader started and which days they have read. ``completed_days`` is a
    comma-separated list of day numbers.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True)
    plan_id: str = Field(index=True)
    started_on: str = Field(default="")
    completed_days: str = Field(default="")
    finished_on: str = Field(default="")
    active: bool = Field(default=True)
    #: Set when this enrollment belongs to a shared plan group (see PlanGroup).
    #: The reader keeps their own ``started_on``; the group board shows pace,
    #: so joining or leaving a group never rewrites anyone's history.
    group_id: int | None = Field(default=None, index=True)
    created_at: datetime = Field(default_factory=utcnow)


class PlanGroup(SQLModel, table=True):
    """A reading plan being done together, e.g. "the whole family, NT in 90 days".

    The plan is data; this row is the group around it. ``started_on`` is the
    common start the creator chose (everyone reads the same day from that date);
    a reader's own enrollment keeps its own ``started_on``, which is what makes
    the group pace view non-destructive.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    plan_id: str = Field(index=True)
    name: str = Field(default="")
    created_by: str = Field(index=True)
    started_on: str = Field(default="")  # YYYY-MM-DD
    created_at: datetime = Field(default_factory=utcnow)


class PlanGroupMember(SQLModel, table=True):
    """One person's membership in a plan group.

    ``status`` is ``invited`` (asked, not yet answered), ``joined`` (accepted)
    or ``declined`` (said no; kept so the inviter can see the answer).
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    group_id: int = Field(index=True)
    username: str = Field(index=True)
    status: str = Field(default="joined")
    invited_by: str | None = None
    joined_at: str | None = None  # YYYY-MM-DD
    created_at: datetime = Field(default_factory=utcnow)


class PlanReflection(SQLModel, table=True):
    """What a reader took from one day of a reading plan, in their words.

    One per reader, plan and day (saving again replaces it). The gateway also
    puts it into study memory (RAG) with a citable id, so Jarvis can recall
    what this family already drew from a passage.
    """

    __table_args__ = (UniqueConstraint("username", "plan_id", "day", name="uq_plan_reflection"), {"extend_existing": True})
    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True)
    plan_id: str = Field(index=True)
    day: int
    text: str = Field(default="")
    updated_at: datetime = Field(default_factory=utcnow)


class VerseContext(SQLModel, table=True):
    """Jarvis's context note for one verse, kept so it is only written once.

    The note is about the verse, not about the day it happened to be the Verse
    of the Day: the same verse can be drawn again in another year or for another
    translation, and regenerating it would spend the model's time to produce a
    second answer to the same question. ``key`` is the canonical position plus
    the translation, because context written from the KJV's words is not
    necessarily the note for the same verse in another translation.

    ``body`` is the model's answer and ``text`` is the verse it was asked
    about. Neither is a place for a reader's own words; this is shared study
    material, like a commentary row.
    """

    __table_args__ = {"extend_existing": True}
    key: str = Field(primary_key=True)
    version_code: str = Field(default="", index=True)
    edition_code: str = Field(default="")
    osis: str = Field(default="", index=True)
    chapter: int = Field(default=1)
    verse: int = Field(default=1)
    reference: str = Field(default="")
    text: str = Field(default="")
    body: str = Field(default="")
    model: str = Field(default="")
    verses_used: int = Field(default=0)
    notes_used: int = Field(default=0)
    generated_at: datetime = Field(default_factory=utcnow)


class ImportedBook(SQLModel, table=True):
    """A PDF or EPUB the family added for devotionals or study.

    These are *books*, not translations. A daily devotional is usually a
    chapter per day; a study book is read alongside Scripture. Keeping them in
    their own table means importing a 365-day devotional can never make the
    Bible importer think a translation is missing 65 books.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    title: str = Field(index=True)
    author: str = Field(default="")
    kind: str = Field(default="study", index=True)  # devotional | study
    source: str = Field(default="upload")  # nextcloud | calibre | upload
    source_path: str = Field(default="")
    cadence: str = Field(default="day")  # day | week
    chapter_count: int = Field(default=0)
    created_at: datetime = Field(default_factory=utcnow)
    #: Which normalisation produced the sections (``study_blocks.FORMAT_VERSION``);
    #: 0 is the original one-text-blob-per-section import.
    format_version: int = Field(default=0)
    #: JSON: what the normaliser did (running heads removed, words rejoined...).
    import_report: str = Field(default="")
    #: The local copy the sections were read from, so the book can be reformatted.
    stored_file: str = Field(default="")


class ImportedBookChapter(SQLModel, table=True):
    """One readable section of an imported book, in reading order."""

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    book_id: int = Field(index=True)
    ordinal: int = Field(index=True)
    label: str = Field(default="")
    text: str = Field(default="")
    #: JSON array of questions found at the end of the section.
    questions: str = Field(default="")
    #: A stable id derived from the section title ("s-lesson-3-the-vine"), which
    #: a link or a reading position can name across a reformat.
    section_id: str = Field(default="", index=True)
    #: JSON array of structured blocks (see ``study_blocks.Block``); empty for
    #: books imported before the normaliser, which the reader shows as text.
    blocks: str = Field(default="")


class ImportedBookAlias(SQLModel, table=True):
    """Where an old section went when a book was reformatted.

    Reading positions and links made before a reformat name the old ordinal or
    section id; this is how they still land on the same words.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    book_id: int = Field(index=True)
    old_ordinal: int = Field(default=0)
    old_section_id: str = Field(default="")
    section_id: str = Field(default="")
    ordinal: int = Field(default=0)
    created_at: datetime = Field(default_factory=utcnow)


class ImportedBookAsset(SQLModel, table=True):
    """An image from an imported book, served to the reader by key."""

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    book_id: int = Field(index=True)
    key: str = Field(index=True)
    mime: str = Field(default="application/octet-stream")
    data: bytes = Field(default=b"", sa_type=LargeBinary)


class StudySession(SQLModel, table=True):
    """One open Bible study, so a reader can keep several passages going.

    The panel used to be a single overlay: opening another passage replaced the
    first conversation. A session is deliberately small (reference, translation
    and a title); its turns live in ``StudySessionTurn`` and the actual answer
    still comes from the grounded ``/study/ask`` path.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True)
    title: str = Field(default="")
    reference: str = Field(default="")
    version: str = Field(default="")
    edition: str = Field(default="")
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class StudySessionTurn(SQLModel, table=True):
    """A question and grounded answer kept inside one study session."""

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    session_id: int = Field(index=True)
    question: str = Field(default="")
    answer: str = Field(default="")
    references: str = Field(default="")
    created_at: datetime = Field(default_factory=utcnow)


class DoctrinalDocument(SQLModel, table=True):
    """One catechism, creed or confession on the corpus axis.

    Like a Bible translation it is imported, immutable in spirit (re-import
    replaces its items wholesale) and shared by every reader, so the same
    document is never half-copied per user. ``complete`` is what the source
    said about itself: a starter catechism of ten questions is honest about
    being a starter, and the admin knows to install the whole thing.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    slug: str = Field(index=True)
    name: str = Field(default="")
    #: Every bundled or imported document must declare where its text came
    #: from; "public-domain" or "cc0" only.
    license: str = Field(default="")
    complete: bool = Field(default=True)
    #: "bundled" (shipped with the service) or "admin" (operator import).
    source: str = Field(default="admin")
    #: JSON array of curated topic words, from the source document, that help
    #: match a question whose words the items themselves never use ("trinity"
    #: for a catechism that says "three persons in the Godhead").
    topics: str = Field(default="")
    created_at: datetime = Field(default_factory=utcnow)


class DoctrinalItem(SQLModel, table=True):
    """One question-and-answer, article or paragraph of a doctrinal document.

    ``label`` is the locator the reader already knows ("Q.21", "Article I",
    "Lord's Day 9"); it is what a citation marker names, so it is what the
    citation verifier resolves. ``text`` holds the item as the document
    prints it, which is the only text the model may quote.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    document_id: int = Field(index=True)
    ordinal: int = Field(default=0)
    label: str = Field(default="", index=True)
    text: str = Field(default="")


class SermonNote(SQLModel, table=True):
    """A family member's notes on one sermon, theirs alone.

    Preaching notes and what was heard in a service are private: rows are
    indexed on the owner's username and every read is scoped to it, the same
    rule as the memorization sets. The ``outline`` column is filled only by
    the local model, never a cloud fallback -- a note never leaves the house.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True)
    title: str = Field(default="")
    speaker: str = Field(default="")
    delivered_on: str = Field(default="")
    reference: str = Field(default="")
    text: str = Field(default="")
    outline: str = Field(default="")
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class PrayerRequest(SQLModel, table=True):
    """One household prayer request, and later its answer.

    The household's testimony log (docs/CROSS_SERVICE_SYNERGIES.md section 7):
    a member posts a request, others tap "praying", and the poster marks it
    **answered** with a note of how. Who may read a request is the same consent
    the Bible activity feed uses -- Identity's ``UserActivitySharing`` ``bible``
    scope -- so a member who has not opted in keeps their prayers to themselves
    and the answered history stays a family surface, never a private one.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    username: str = Field(index=True)
    body: str = Field(default="")
    created_at: datetime = Field(default_factory=utcnow)
    answered: bool = Field(default=False, index=True)
    answered_at: datetime | None = None
    answered_by: str = Field(default="")
    answered_note: str = Field(default="")


class PrayerTap(SQLModel, table=True):
    """One "I am praying for this" tap.

    A row per (prayer, member): the tap is idempotent by construction and the
    count is the row count, so no counter can drift from the people who made
    it. Taps are only ever made on a request the tapper may already read.
    """

    __table_args__ = (
        UniqueConstraint("prayer_id", "username", name="uq_prayer_tap"),
        {"extend_existing": True},
    )
    id: int | None = Field(default=None, primary_key=True)
    prayer_id: int = Field(index=True)
    username: str = Field(index=True)
    created_at: datetime = Field(default_factory=utcnow)


class ParentApprovedStorySource(SQLModel, table=True):
    """A story source a parent has approved for their child.

    Sources can be Bible passages (e.g., "Genesis 1-2", "Psalm 23") or sections
    from imported study/devotional books. The parent chooses the source, gives
    it a child-friendly title, and optionally sets a reading depth (child/teen/adult)
    that overrides the child's default for this story. The child can then read
    or listen to these stories without further parent interaction.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    # The parent who approved this story
    parent_username: str = Field(index=True)
    # The child this story is approved for
    child_username: str = Field(index=True)
    # A parent-chosen title for the story (e.g., "Creation", "David and Goliath")
    title: str = Field(default="")
    # Source type: "bible" | "imported_book"
    source_type: str = Field(default="bible", index=True)
    # For Bible: the reference (e.g., "Genesis 1:1-2:3", "Psalm 23")
    bible_reference: str = Field(default="")
    # For Bible: the translation code (e.g., "kjv", "esv")
    bible_version: str = Field(default="")
    # For Bible: the study edition code (optional, for study notes)
    bible_edition: str = Field(default="")
    # For imported_book: the book ID
    book_id: int | None = Field(default=None, index=True)
    # For imported_book: the chapter/section ordinal
    book_ordinal: int | None = Field(default=None)
    # Optional: override the child's default reading depth for this story
    # None means use the child's default depth from their profile
    reading_depth: str | None = Field(default=None)  # child | teen | adult | None
    # Whether this story is currently available to the child
    is_active: bool = Field(default=True, index=True)
    # Display order for the child's story list
    display_order: int = Field(default=0)
    # When this was approved
    created_at: datetime = Field(default_factory=utcnow)
    # When this was last updated
    updated_at: datetime = Field(default_factory=utcnow)


class ChildStorySession(SQLModel, table=True):
    """A child's reading/listening session for an approved story.

    Tracks when a child starts, continues, or finishes a parent-approved story.
    Parents can see these sessions for visibility into what their child is
    reading. No unsolicited AI disclaimers or gatekeeping - the parent's
    pre-approval is the gate.
    """

    __table_args__ = {"extend_existing": True}
    id: int | None = Field(default=None, primary_key=True)
    # The child reading the story
    child_username: str = Field(index=True)
    # The approved story source
    story_source_id: int = Field(index=True)
    # Session kind: "read" | "listen" | "homework"
    kind: str = Field(default="read", index=True)
    # For homework: the question asked
    question: str = Field(default="")
    # For homework: the answer given
    answer: str = Field(default="")
    # For homework: the depth used
    depth_used: str = Field(default="")
    # Current position (for resume)
    position: str = Field(default="")  # e.g., "chunk_3" or "verse_5"
    # Whether the child completed this session
    completed: bool = Field(default=False)
    # When the session started
    started_at: datetime = Field(default_factory=utcnow)
    # When the session was last updated
    updated_at: datetime = Field(default_factory=utcnow)
    # When the session was completed (if applicable)
    completed_at: datetime | None = Field(default=None)
