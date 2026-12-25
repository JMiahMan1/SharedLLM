"""In the morning: "On this day, six photos from 2023 and 2021", when there is something worth it.

Each person hears about what they themselves can see on the Memories page: the family's photos and
their own. What was hidden there never comes up here, a day with one or two photos is not announced,
and the switch is "Memories" in everybody's own notification settings. Nothing of Beloved or the
private chat is part of Memories, so nothing of theirs can be named here.
"""
from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime
from typing import Any

import aiohttp

from services.common import household_tz, notify
from services.common.notice_links import link

log = logging.getLogger("gateway.memory_notice")

#: From eight in the morning; after eleven it is no morning notice any more.
FROM_HOUR, UNTIL_HOUR = 8, 11
#: Fewer photos than this are no reason to buzz a phone.
ENOUGH = 3
EVERY_S = 600
_TIMEOUT = aiohttp.ClientTimeout(total=120)


def make(user: str, stories: list[dict[str, Any]], day: str) -> dict[str, Any] | None:
    """The notice for this person, or None when today has nothing to look back on."""
    story = next((one for one in stories if one.get("id") == "day"), None)
    count = len(story.get("pictures") or []) if story else 0
    if not story or count < ENOUGH:
        return None
    return notify.notice(
        user, "memories", str(story.get("title") or "On this day"), f"{count} photos from {story.get('subtitle')}",
        link=link("memories", story="day"), tag="memories", replace=True, once=f"memories:{day}:{user}",
        priority=2, sender="gateway.memory_notice",
    )


async def _stories(client: Any, username: str, *, identity: str, execution: str, headers: dict[str, str]) -> list[dict]:
    async with client.post(f"{identity}/api/resolve", json={"rag_user": username}, headers=headers, timeout=_TIMEOUT) as answer:
        who = await answer.json() if answer.status == 200 else None
    # An account identity does not know is answered as the household; that must not be told to a person.
    if not isinstance(who, dict) or str(who.get("user") or "").lower() != username.lower():
        return []
    async with client.post(f"{execution}/execute/photos/stories", json={"user_context": who}, headers=headers, timeout=_TIMEOUT) as answer:
        body = await answer.json() if answer.status == 200 else None
    if not isinstance(body, dict) or any(one.get("state") == "loading" for one in (body.get("sources") or {}).values()):
        raise ValueError("not ready")  # an account looked through for the first time has no stories yet
    return list(body.get("stories") or [])


async def tick(done: set[str], *, client: Any, identity: str, execution: str, secret: str, now: datetime | None = None) -> None:
    """Tell everybody who has not been told today. ``done`` holds "day:person" and is kept by the caller."""
    moment = now or datetime.now(household_tz.zoneinfo())
    day = moment.date().isoformat()
    done -= {key for key in done if not key.startswith(day)}
    if not FROM_HOUR <= moment.hour < UNTIL_HOUR:
        return
    headers = {"X-Internal-Secret": secret}
    for person in await notify.family(client=client, identity=identity, secret=secret):
        key = f"{day}:{person}"
        if key in done:
            continue
        try:
            payload = make(person, await _stories(client, person, identity=identity, execution=execution, headers=headers), day)
        except (aiohttp.ClientError, TimeoutError, ValueError) as err:
            log.warning("Today's memories could not be read (%s); asked again later", type(err).__name__)
            continue
        # A refused or held notice is tried again until the morning is over; ``once`` keeps a restart from repeating it.
        if payload is None or await notify.send(payload, client=client, secret=secret):
            done.add(key)


async def loop() -> None:
    if "PYTEST_CURRENT_TEST" in os.environ:
        return
    from services.gateway import config
    from services.gateway.main import shared_http_client

    done: set[str] = set()
    while True:
        try:
            async with shared_http_client() as client:
                await tick(done, client=client, identity=config.IDENTITY_SVC, execution=config.EXECUTION_SVC,
                           secret=config.INTERNAL_SECRET)
        except Exception as err:
            log.warning("The memories notice did not run: %s", type(err).__name__)
        await asyncio.sleep(EVERY_S)
