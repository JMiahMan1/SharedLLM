"""Family members' sermon notes: validation and the outline request.

A note is private text -- what someone heard or preached, kept on the
reading axis, scoped to its owner on every route. The one model call here
turns a note into a preaching or reading outline, sent through the same
``study_ask.ask`` plumbing as every other bible question. There is
deliberately no online fallback: a note never leaves the machine.
"""

from __future__ import annotations

from . import study_ask

#: A very long note is a refusal, not a truncation: an outline built from a
#: silently shortened note would present points the writer never made.
MAX_NOTE_CHARACTERS = 20_000
MAX_TITLE_CHARACTERS = 300
MAX_SPEAKER_CHARACTERS = 200
MAX_REFERENCE_CHARACTERS = 200
OUTLINE_TIMEOUT = study_ask.STUDY_ASK_TIMEOUT

OUTLINE_SYSTEM = (
    "You are a careful writing assistant for a family. You turn sermon notes "
    "into a clear outline. Work only from the note given to you: every point "
    "in the outline must come from what the note says, and where the note is "
    "unclear you leave that plainly marked rather than filling it in. Quote "
    "Scripture only as the note quotes it, and name any other passage by its "
    "reference (Book Chapter:Verse) without quoting it from memory. Do not "
    "invent verse text, quotations, sources or doctrine the note does not "
    "carry. Keep the outline short and skimmable: headings, sub-points and "
    "one-line prompts, no prose paragraphs."
)


def build_outline_prompt(*, title: str, speaker: str, delivered_on: str,
                         reference: str, text: str) -> str:
    """The note as it goes in front of the model, with the rules attached.

    Raises ``study_ask.StudyAskError`` for a note that cannot be outlined:
    empty, or longer than the limit, named by the number.
    """
    body = str(text or "").strip()
    if not body:
        raise study_ask.StudyAskError(
            "This note has no text yet, so there is nothing to outline."
        )
    if len(body) > MAX_NOTE_CHARACTERS:
        raise study_ask.StudyAskError(
            f"That note is {len(body)} characters; the limit is "
            f"{MAX_NOTE_CHARACTERS}. Outline a shorter note."
        )
    header = [f"Sermon note: {title.strip() or 'Untitled'}"]
    if speaker.strip():
        header.append(f"Speaker: {speaker.strip()}")
    if delivered_on.strip():
        header.append(f"Date: {delivered_on.strip()}")
    if reference.strip():
        header.append(f"Passage: {reference.strip()}")
    return "\n".join([
        *header,
        "",
        "The note, as written:",
        "",
        body,
        "",
        "Turn this note into an outline. Every point must come from the note; "
        "where the note is unclear or unfinished, mark that plainly instead of "
        "inventing what it might have meant. Keep it short and skimmable.",
    ])
