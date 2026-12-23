"""Household prayer requests, the "praying" tap, and the answered history.

The household's testimony log (docs/CROSS_SERVICE_SYNERGIES.md section 7): a
member posts a request, the family taps "praying", and the poster marks it
**answered** with a note of how it was answered. Answered prayers move into a
visible history the whole family can see and celebrate.

Visibility is not a new consent scheme. It is exactly the consent the Bible
activity feed already uses -- Identity's ``UserActivitySharing`` ``bible``
scope -- so a member who has not opted in keeps their prayers to themselves,
and no other service is asked to decide who may read a prayer.

This module holds the rules that do not need a database: how long a request
may be, how a row is shown to a viewer, and the consent round trip. The routes
and the storage live in ``main.py`` beside every other reading feature.

Kid-safe by construction: the body is plain text that is length-limited and
stripped, a read is refused (404) unless consent says yes, and a tap or an
answer is refused for a prayer the caller may not read. Nothing here invents a
fallback: if Identity cannot be reached the answer is "no", never "guess".
"""

from __future__ import annotations

from typing import Any

#: A very long request is refused rather than truncated: a prayer silently cut
#: in half would be quoted back to the family as something the person did not
#: write. 2,000 characters is a long paragraph; more than that is a document.
MAX_PRAYER_CHARACTERS = 2_000

#: The note on an answered prayer ("how it was answered"). Shorter than the
#: request on purpose: it is a line of testimony, not a second essay.
MAX_ANSWER_CHARACTERS = 1_000

#: Known kinds, kept here so a typo in a UI label can be caught by a test
#: rather than stored as a new category. ``request`` is the default.
PRAYER_KINDS = ("request", "praise", "thanksgiving")

#: The push category every prayer notice is sent under (docs/PUSH.md).
PRAYER_NOTICE_CATEGORY = "faith"


class PrayerError(ValueError):
    """A request the API refuses, named in the caller's own words."""


def clean_body(value: str) -> str:
    """The request as it is stored: stripped, non-empty, within the limit.

    Raises ``PrayerError`` naming the limit for anything else. Whitespace-only
    is empty: a blank prayer card would read as a bug to whoever saw it.
    """
    body = str(value or "").strip()
    if not body:
        raise PrayerError("A prayer request needs a few words before it can be shared.")
    if len(body) > MAX_PRAYER_CHARACTERS:
        raise PrayerError(
            f"That request is {len(body)} characters; the limit is "
            f"{MAX_PRAYER_CHARACTERS}. Write a shorter one."
        )
    return body


def clean_answer(value: str) -> str:
    """The answered note: stripped and length-limited. Empty is allowed.

    Some answers are a single word ("Yes!"); a note is offered, not demanded.
    """
    note = str(value or "").strip()
    if len(note) > MAX_ANSWER_CHARACTERS:
        raise PrayerError(
            f"That answer note is {len(note)} characters; the limit is "
            f"{MAX_ANSWER_CHARACTERS}."
        )
    return note


def prayer_view(row: Any, *, taps: int, tapped_by_me: bool) -> dict:
    """One prayer as a viewer sees it.

    ``taps`` is the row count of who is praying, passed in so the count can
    never drift from the people behind it (see ``PrayerTap``). The body is only
    included for a prayer the caller is already allowed to read; the caller
    decides that before calling here.
    """
    return {
        "id": row.id,
        "username": row.username,
        "body": row.body,
        "created_at": row.created_at,
        "answered": bool(row.answered),
        "answered_at": row.answered_at,
        "answered_by": row.answered_by,
        "answered_note": row.answered_note,
        "taps": int(taps),
        "tapped_by_me": bool(tapped_by_me),
    }


def request_title(username: str) -> str:
    """The title of the family-chat card for a new request."""
    return f"{username} asked for prayer"


def answered_title(username: str) -> str:
    """The title of the family-chat card for an answered prayer."""
    return f"Answered: {username}'s prayer"


def card_message(row: Any) -> str:
    """The human-readable line that opens the card.

    The request body is included verbatim: whoever can read the card is
    already someone the poster shares Bible activity with, because the card is
    only posted when the family-wide consent check passes.
    """
    if row.answered:
        return f"{row.username}'s prayer was answered: {row.body}"
    return f"{row.username} asked the family to pray: {row.body}"
