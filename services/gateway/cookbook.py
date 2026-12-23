"""The family cookbook: one shelf of recipes the whole house reads.

Recipes live in the household (Admin) account's ``Recipes/`` folder, so every
member reads the same shelf. Each recipe names who added it on an
``Added by:`` line, and only they change or delete it. A recipe the Admin
account added (or one from before the line existed) is changed by any admin.
Anyone else can suggest a change: it waits in ``Recipes/Suggestions/`` until
the recipe's owner or an admin approves it.

The gateway is the only way in. Members never hold the Admin account's
credentials, and the owner line is written here, never taken from the client.
"""
from __future__ import annotations

import asyncio
import math
import re
import secrets
import unicodedata
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from services.common import household_tz

# Module-level nutrition cache: bounded, keyed by household + path + etag
_NUTRITION_CACHE: dict[str, tuple[str, dict | None]] = {}
_NUTRITION_CACHE_MAX = 500

COOKBOOK_DIR = "Recipes"
SUGGESTIONS_DIR = "Recipes/Suggestions"
#: Each member's week plan and shopping list sit in their own Recipes/ folder
#: (the Admin account's too); they are not recipes.
NOT_RECIPES = frozenset({
    "Recipes/Meal plan.md",
    "Recipes/Meal-plan.md",
    "Recipes/Shopping list.md",
    "Recipes/Shopping-list.md",
})
MAX_MESSAGE = 500

_OWNER_LINE = re.compile(r"^Added by:[ \t]*(.*?)[ \t]*$", re.IGNORECASE)
#: The recipe's photo: a link to the file kept beside the note (or, before it
#: is pulled, the photo's web address).
_IMAGE_LINE = re.compile(r"^Image:[ \t]*(\S+)[ \t]*$", re.IGNORECASE)
_HEADER_LINE = re.compile(r"^(Tags|Times|Source):", re.IGNORECASE)
#: The header the note API writes on every note: "# <title>", "Category: <dir>", blank.
# Notes written by the bulk importer have a blank line between the two.
_STORED_HEADER = re.compile(r"\A[ \t]*\n*# [^\n]*\n(?:[ \t]*\n)?Category: [^\n]*\n(?:[ \t]*\n)?")
_ATTACHMENT_LINK = re.compile(r"\]\(<?(\.attachments\.[0-9]{1,20}/[^)\s>]+)>?\)")
_SUGGESTION_KEYS = {
    "recipe": "Recipe",
    "recipe_title": "Recipe title",
    "by": "Suggested by",
    "at": "Suggested at",
    "message": "Message",
}
_SEPARATOR = "\n---\n"

#: Runs one note action against execution with the given credentials and
#: returns its result (``status``, ``message``, ``detail``).
Runner = Callable[[dict, dict], Awaitable[dict]]


@dataclass
class Caller:
    """Who is asking, and the household account the cookbook lives in."""

    user: str
    is_admin: bool
    house: str
    house_creds: dict
    own_creds: dict
    #: An admin adding a recipe as the Admin account (the "Send as" switch).
    as_house: bool = False

    @property
    def author(self) -> str:
        return self.house if self.as_house else self.user


def clean_path(path: Any) -> str:
    return str(path or "").strip().lstrip("/")


def _safe(path: str) -> bool:
    return path.endswith(".md") and ".." not in path.split("/") and "\\" not in path


def is_recipe_path(path: Any) -> bool:
    """A recipe in the cookbook: under Recipes/, not a plan, list or suggestion."""
    p = clean_path(path)
    return (
        _safe(p)
        and p.startswith(COOKBOOK_DIR + "/")
        and not p.startswith(SUGGESTIONS_DIR + "/")
        and p not in NOT_RECIPES
    )


def is_suggestion_path(path: Any) -> bool:
    p = clean_path(path)
    return _safe(p) and p.startswith(SUGGESTIONS_DIR + "/") and p.count("/") == 2


def strip_stored_header(text: str | None) -> str:
    """A note's text without the header(s) the note API stores on it."""
    out = text or ""
    while (m := _STORED_HEADER.match(out)):
        out = out[m.end():]
    return out


_SMALL_WORDS = {"a", "an", "and", "as", "at", "for", "in", "of", "on", "or", "the", "to", "with"}


def readable_title(name: str) -> str:
    """A file-name title made readable ("beef-and-bean-burritos" is "Beef and
    Bean Burritos"), as the browsing shelf shows it; a name with spaces is kept.
    Saving under it writes the readable name back into the note."""
    name = name.strip()
    if " " in name or not re.search(r"[-_]", name):
        return name
    words = [w for w in re.split(r"[-_]+", name) if w]
    return " ".join(
        w if i and w.lower() in _SMALL_WORDS else w[:1].upper() + w[1:] for i, w in enumerate(words)
    )


def tidy_title(name: Any) -> str:
    """A recipe's name in the cookbook's style, every character kept.

    A file-name slug ("quick-beef-stew") becomes words; a name typed all in
    lower case is capitalised word by word ("mom's chili-mac" is "Mom's
    Chili-mac", "crème brûlée" is "Crème Brûlée"); anything with a capital is
    kept exactly as written ("$5 Tacos", "50/50 Bars", "Chili-Mac")."""
    title = " ".join(str(name or "").split())
    if " " not in title and re.search(r"[-_]", title) and title == title.lower():
        return readable_title(title)
    if title != title.lower():
        return title
    words = title.split(" ")
    return " ".join(
        w if i and w in _SMALL_WORDS else w[:1].upper() + w[1:] for i, w in enumerate(words)
    )


def display_title(stored: str, path: str) -> str:
    """The name to show: the stored "# title" exactly, unless it is only the
    lower-case file name it was saved under (then that file name as words)."""
    stem = path.rsplit("/", 1)[-1].removesuffix(".md")
    # Only a lower-case slug was a file name (the bulk import's "5-tacos"); a
    # name with a capital was typed ("Chili-Mac") and is kept.
    if stored and (stored != stem or stored != stored.lower()):
        return stored
    return readable_title(stored or stem)


def stored_title(text: str | None) -> str:
    """The title in a stored note's "# <title>" header, or ""."""
    m = _STORED_HEADER.match(text or "")
    return m.group(0).lstrip().split("\n", 1)[0][2:].strip() if m else ""


def recipe_owner(body: str | None, default: str) -> str:
    """Who added the recipe, from its "Added by:" line (``default`` if none)."""
    for line in (body or "").splitlines():
        if line.startswith("## "):
            break
        m = _OWNER_LINE.match(line)
        if m and m.group(1):
            return m.group(1).strip().lower()
    return default


def without_owner(body: str | None) -> str:
    """The recipe without its "Added by:" and "Image:" lines (the server keeps those)."""
    lines = [line for line in (body or "").split("\n") if not (_OWNER_LINE.match(line) or _IMAGE_LINE.match(line))]
    return "\n".join(lines)


def recipe_image(body: str | None) -> str | None:
    """The recipe's photo link from its "Image:" line, if it has one."""
    for line in (body or "").splitlines():
        if line.startswith("## "):
            break
        m = _IMAGE_LINE.match(line)
        if m:
            return m.group(1)
    return None


def with_owner(body: str | None, owner: str, image: str | None = None) -> str:
    """The recipe with one "Added by:" line (and its photo), after its Tags/Times/Source lines."""
    lines = without_owner(body).split("\n")
    at = 0
    while at < len(lines) and _HEADER_LINE.match(lines[at]):
        at += 1
    entry = ([f"Image: {image}"] if image else []) + [f"Added by: {owner}"]
    if at == 0 and lines and lines[0].strip():
        entry.append("")
    return "\n".join(lines[:at] + entry + lines[at:])


def can_change(owner: str, caller: Caller) -> bool:
    """Only whoever added a recipe changes it; the Admin account's, any admin."""
    if owner == caller.house:
        return caller.is_admin
    return owner == caller.user


def can_review(owner: str, caller: Caller) -> bool:
    """A suggested change is approved by the recipe's owner or by an admin."""
    return can_change(owner, caller) or caller.is_admin


def owner_label(owner: str, caller: Caller) -> str:
    if owner == caller.house:
        return "an admin"
    return owner[:1].upper() + owner[1:]


def suggestion_text(recipe_path: str, recipe_title: str, by: str, message: str, body: str) -> str:
    one_line = " ".join((message or "").split())[:MAX_MESSAGE]
    meta = [
        f"Recipe: {recipe_path}",
        f"Recipe title: {recipe_title}",
        f"Suggested by: {by}",
        f"Suggested at: {datetime.now(UTC).strftime('%Y-%m-%dT%H:%M:%SZ')}",
    ]
    if one_line:
        meta.append(f"Message: {one_line}")
    return "\n".join(meta) + _SEPARATOR + body


def parse_suggestion(text: str | None) -> dict | None:
    """A stored suggestion's fields and proposed body, or None if malformed."""
    raw = strip_stored_header(text)
    head, sep, body = raw.partition(_SEPARATOR)
    if not sep:
        return None
    fields: dict[str, str] = {}
    labels = {label.lower(): key for key, label in _SUGGESTION_KEYS.items()}
    for line in head.splitlines():
        label, colon, value = line.partition(":")
        key = labels.get(label.strip().lower())
        if colon and key:
            fields[key] = value.strip()
    if not is_recipe_path(fields.get("recipe")) or not fields.get("by"):
        return None
    return {
        "recipe": clean_path(fields["recipe"]),
        "recipe_title": fields.get("recipe_title") or "",
        "by": fields["by"].lower(),
        "at": fields.get("at") or "",
        "message": fields.get("message") or "",
        "content": body,
    }


_ATTACHED_IMAGE = re.compile(r"!\[[^\]\n]*\]\(<?(\.attachments\.[0-9]{1,20}/[^)\s>]+)>?\)")


def recipe_picture(body: str | None) -> str | None:
    """What a recipe's cover shows: its photo, else the picture it was read from."""
    if link := recipe_image(body):
        return link
    m = _ATTACHED_IMAGE.search(body or "")
    return m.group(1) if m else None


def attachment_links(text: str | None) -> list[str]:
    """The relative attachment links in a note's markdown, in order."""
    return list(dict.fromkeys(_ATTACHMENT_LINK.findall(text or "")))


def _ok(message: str, **detail: Any) -> dict:
    return {"status": "SUCCESS", "message": message, "service": "cookbook", "detail": detail}


def _fail(message: str, **detail: Any) -> dict:
    return {"status": "FAILURE", "message": message, "service": "cookbook", "detail": detail}


def _succeeded(result: dict) -> bool:
    return isinstance(result, dict) and result.get("status") == "SUCCESS"


def _note(action: str, **fields: Any) -> dict:
    return {"action": action, "storage": "nextcloud", **fields}


async def _listing(run: Runner, creds: dict, directory: str) -> tuple[list[dict] | None, dict]:
    res = await run(creds, _note("list", directories=[directory]))
    if not _succeeded(res):
        return None, res
    return list((res.get("detail") or {}).get("notes") or []), res


async def _read(run: Runner, creds: dict, path: str) -> tuple[str | None, str | None, dict]:
    res = await run(creds, _note("read", path=path, title=path.rsplit("/", 1)[-1][:-3]))
    if not _succeeded(res):
        return None, None, res
    return str(res.get("message") or ""), (res.get("detail") or {}).get("etag"), res


async def list_recipes(run: Runner, caller: Caller) -> dict:
    notes, res = await _listing(run, caller.house_creds, COOKBOOK_DIR)
    if notes is None:
        return res
    shelf = [n for n in notes if is_recipe_path(n.get("path"))]
    return _ok("Recipes listed", notes=shelf, me=caller.user, is_admin=caller.is_admin)


async def _find_by_title(run: Runner, caller: Caller, title: str) -> str | None:
    notes, _ = await _listing(run, caller.house_creds, COOKBOOK_DIR)
    wanted = title_key(title)
    for note in notes or []:
        if is_recipe_path(note.get("path")) and title_key(note.get("title")) == wanted:
            return clean_path(note.get("path"))
    return None


def title_key(title: Any) -> str:
    """A recipe name to compare by, as its file name would be: "$5 Tacos",
    "5 tacos" and "5-Tacos" match, as do "Crème Brûlée" and "creme-brulee"."""
    plain = unicodedata.normalize("NFKD", str(title or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain.lower()).split())


async def read_recipe(run: Runner, caller: Caller, path: Any = None, title: Any = None) -> dict:
    """One recipe: its text without the owner line, and who may change it."""
    target = clean_path(path)
    if not target and str(title or "").strip():
        target = await _find_by_title(run, caller, str(title)) or ""
        if not target:
            return _fail(f'"{title}" is not in the cookbook.')
    if not is_recipe_path(target):
        return _fail("That is not a recipe in the cookbook.")
    text, etag, res = await _read(run, caller.house_creds, target)
    if text is None:
        return res
    body = strip_stored_header(text)
    owner = recipe_owner(body, caller.house)
    image = recipe_image(body)
    return {
        "status": "SUCCESS",
        "message": without_owner(body),
        "service": "cookbook",
        "detail": {
            "path": target,
            "title": display_title(stored_title(text), target),
            "etag": etag,
            "owner": owner,
            "image": image,
            "owner_label": owner_label(owner, caller),
            "can_change": can_change(owner, caller),
            "can_review": can_review(owner, caller),
        },
    }


async def _create(run: Runner, caller: Caller, title: str, body: str) -> dict:
    """Write a new recipe, never over one already there."""
    res = await run(caller.house_creds, _note(
        "write", title=title, category=COOKBOOK_DIR, content=body, if_none_match=True,
    ))
    if (res.get("detail") or {}).get("conflict"):
        return _fail(f'A recipe called "{title}" is already in the cookbook.', exists=True)
    return res


async def save_recipe(
    run: Runner, caller: Caller, title: Any, content: Any, path: Any = None, if_match: Any = None,
) -> dict:
    """Add a recipe (owned by whoever adds it), or change one the caller owns."""
    name = tidy_title(title)
    if not name:
        return _fail("Give the recipe a name.")
    body = without_owner(str(content or ""))
    target = clean_path(path)
    if not target:
        owner = caller.author
        res = await _create(run, caller, name, with_owner(body, owner, recipe_image(str(content or ""))))
        if _succeeded(res):
            res.setdefault("detail", {})["owner"] = owner
        return res

    current = await read_recipe(run, caller, target)
    if not _succeeded(current):
        return current
    detail = current["detail"]
    owner = detail["owner"]
    if not detail["can_change"]:
        return _fail(
            f"Only {owner_label(owner, caller)} can change this recipe. Suggest the change instead.",
            owner=owner, forbidden=True,
        )
    # The photo stays unless the change brings its own.
    stamped = with_owner(body, owner, recipe_image(str(content or "")) or detail.get("image"))
    if name == tidy_title(detail["title"]):
        res = await run(caller.house_creds, _note(
            "write", title=name, category=COOKBOOK_DIR, path=target, content=stamped,
            if_match=str(if_match) if if_match else None,
        ))
        if _succeeded(res):
            res.setdefault("detail", {})["owner"] = owner
        return res

    # A rename moves the file, then saves it under the new name. Moving keeps
    # its Nextcloud file id, and with it the ".attachments.<id>" folder its
    # photos live in. (Writing a new file and deleting the old one lost them:
    # Nextcloud Notes deletes a deleted note's attachment folder.)
    if await _find_by_title(run, caller, name) not in (None, target):
        return _fail(f'A recipe called "{name}" is already in the cookbook.', exists=True)
    moved = await run(caller.house_creds, _note("move", path=target, title=name))
    if not _succeeded(moved):
        return moved
    new_path = clean_path((moved.get("detail") or {}).get("path")) or target
    res = await run(caller.house_creds, _note(
        "write", title=name, category=COOKBOOK_DIR, path=new_path, content=stamped,
    ))
    if _succeeded(res):
        res.setdefault("detail", {}).update(path=new_path, owner=owner, renamed_from=target)
    return res


async def delete_recipe(run: Runner, caller: Caller, path: Any) -> dict:
    current = await read_recipe(run, caller, path)
    if not _succeeded(current):
        return current
    detail = current["detail"]
    if not detail["can_change"]:
        return _fail(
            f"Only {owner_label(detail['owner'], caller)} can delete this recipe.",
            owner=detail["owner"], forbidden=True,
        )
    res = await run(caller.house_creds, _note("delete", title=detail["title"], path=detail["path"]))
    if _succeeded(res):
        # Its waiting suggestions go with it: there is nothing left to change.
        for suggestion in await _suggestions(run, caller):
            if suggestion["recipe"] == detail["path"]:
                await run(caller.house_creds, _note("delete", title=suggestion["id"], path=suggestion["path"]))
    return res


async def attach(run: Runner, caller: Caller, path: Any, filename: Any, data: Any) -> dict:
    """Keep a file (the original photo) beside a recipe the caller may change."""
    current = await read_recipe(run, caller, path)
    if not _succeeded(current):
        return current
    if not current["detail"]["can_change"]:
        return _fail("Only the person who added this recipe can attach files to it.", forbidden=True)
    return await run(caller.house_creds, _note(
        "attachment_upload", path=current["detail"]["path"], filename=filename, data=data,
    ))


async def suggest(run: Runner, caller: Caller, path: Any, content: Any, message: Any = None) -> dict:
    """Leave a change to someone else's recipe for its owner (or an admin) to approve."""
    current = await read_recipe(run, caller, path)
    if not _succeeded(current):
        return current
    detail = current["detail"]
    if detail["can_change"]:
        return _fail("This is your recipe: save the change instead.")
    body = without_owner(str(content or ""))
    if body.strip() == str(current["message"]).strip():
        return _fail("That is the recipe as it already stands.")
    note_title = f"Suggestion {datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}-{secrets.token_hex(3)}"
    text = suggestion_text(detail["path"], detail["title"], caller.user, str(message or ""), body)
    res = await run(caller.house_creds, _note(
        "write", title=note_title, category=SUGGESTIONS_DIR, content=text, if_none_match=True,
    ))
    if not _succeeded(res):
        return res
    return _ok(
        f"Sent to {owner_label(detail['owner'], caller)} to approve.",
        path=(res.get("detail") or {}).get("path"),
    )


async def _suggestions(run: Runner, caller: Caller) -> list[dict]:
    notes, _ = await _listing(run, caller.house_creds, SUGGESTIONS_DIR)
    out: list[dict] = []
    for note in notes or []:
        path = clean_path(note.get("path"))
        if not is_suggestion_path(path):
            continue
        text, _, _ = await _read(run, caller.house_creds, path)
        parsed = parse_suggestion(text)
        if parsed:
            out.append({"id": path.rsplit("/", 1)[-1][:-3], "path": path, **parsed})
    out.sort(key=lambda s: s["at"])
    return out


async def list_suggestions(run: Runner, caller: Caller) -> dict:
    """The changes the caller can approve, and the ones they are waiting on."""
    shown: list[dict] = []
    recipes: dict[str, dict] = {}
    for suggestion in await _suggestions(run, caller):
        recipe = recipes.get(suggestion["recipe"])
        if recipe is None:
            recipe = recipes[suggestion["recipe"]] = await read_recipe(run, caller, suggestion["recipe"])
        found = _succeeded(recipe)
        owner = recipe["detail"]["owner"] if found else caller.house
        mine = suggestion["by"] == caller.user
        reviewable = can_review(owner, caller) if found else caller.is_admin
        if not (mine or reviewable):
            continue
        shown.append({
            **suggestion,
            "current": recipe["message"] if found else None,
            "owner": owner,
            "owner_label": owner_label(owner, caller),
            "mine": mine,
            "can_review": reviewable,
        })
    return _ok(f"{len(shown)} suggested change(s)", suggestions=shown)


async def resolve_suggestion(run: Runner, caller: Caller, path: Any, decision: Any) -> dict:
    """Approve (apply it), reject, or withdraw (the person who sent it) a suggestion."""
    target = clean_path(path)
    if decision not in ("approve", "reject", "withdraw"):
        return _fail("Choose approve, reject or withdraw.")
    if not is_suggestion_path(target):
        return _fail("That is not a suggested change.")
    text, _, res = await _read(run, caller.house_creds, target)
    if text is None:
        return res
    suggestion = parse_suggestion(text)
    if suggestion is None:
        return _fail("That suggestion could not be read.")
    recipe = await read_recipe(run, caller, suggestion["recipe"])
    found = _succeeded(recipe)

    if decision == "withdraw":
        if suggestion["by"] != caller.user:
            return _fail("Only the person who suggested it can withdraw it.", forbidden=True)
    else:
        allowed = can_review(recipe["detail"]["owner"], caller) if found else caller.is_admin
        if not allowed:
            return _fail("Only the recipe's owner or an admin can decide on this change.", forbidden=True)
    if decision == "approve":
        if not found:
            return _fail("That recipe is no longer in the cookbook, so the change cannot be applied.")
        detail = recipe["detail"]
        write = await run(caller.house_creds, _note(
            "write", title=detail["title"], category=COOKBOOK_DIR, path=detail["path"],
            content=with_owner(suggestion["content"], detail["owner"], detail.get("image")),
        ))
        if not _succeeded(write):
            return write
    gone = await run(caller.house_creds, _note("delete", title=target.rsplit("/", 1)[-1][:-3], path=target))
    if not _succeeded(gone) and decision != "approve":
        return gone
    message = {"approve": "Change approved.", "reject": "Change turned down.", "withdraw": "Suggestion withdrawn."}
    return _ok(message[decision], recipe=suggestion["recipe"])


async def week_suggestions(
    run: Runner,
    caller: Caller,
    calorie_target: int | None = None,
    protein_target: int | None = None,
) -> dict:
    """Suggest a week of dinners from the cookbook, with nutrition targets.

    Reads every recipe with a stated per-serving nutrition line, ranks them by
    calories, then picks a week's spread of 7 dinners - light, mid and heartier
    options - with their nutrition summaries. Recipes without nutrition are
    left out (nothing is estimated).

    Uses the per-serving calorie and protein targets entered by the person.
    Excludes dishes already on this week's plan, prefers ones not planned recently,
    and varies by week deterministically (seed from the ISO week).
    """
    # Validate calorie_target and protein_target as positive finite numbers (not booleans, not < 1)
    if calorie_target is not None:
        if isinstance(calorie_target, bool) or not isinstance(calorie_target, (int, float)) or not math.isfinite(calorie_target) or calorie_target < 1:
            return _fail("calorie_target must be a positive finite number >= 1", status_code=422)
        calorie_target = int(calorie_target)
    if protein_target is not None:
        if isinstance(protein_target, bool) or not isinstance(protein_target, (int, float)) or not math.isfinite(protein_target) or protein_target < 1:
            return _fail("protein_target must be a positive finite number >= 1", status_code=422)
        protein_target = int(protein_target)

    notes, _listing_res = await _listing(run, caller.house_creds, COOKBOOK_DIR)
    if notes is None:
        return _ok("No recipes available for suggestions", suggestions=[])
    recipes = [n for n in notes if is_recipe_path(n.get("path"))]
    if not recipes:
        return _ok("No recipes available for suggestions", suggestions=[])

    # Read this week's meal plan to exclude already-planned dishes.
    # The week plan is each person's OWN note (see usePlan.ts / mealPlanStore.ts);
    # the household plan is only read when acting as the house account.
    # Use the same parser as the meal plan page (services/ui/src/lib/mealPlan.ts)
    plan_creds = caller.house_creds if caller.as_house else caller.own_creds
    plan_path = "Recipes/Meal plan.md"
    plan_text, _, _ = await _read(run, plan_creds, plan_path)
    if not plan_text:
        # Older saves used the file name the server derives from the note title.
        plan_text, _, _ = await _read(run, plan_creds, "Recipes/Meal-plan.md")
    planned_titles: set[str] = set()
    if plan_text:
        plan = _parse_meal_plan(plan_text)
        for day in plan.values():
            if day["title"]:
                planned_titles.add(title_key(day["title"]))

    # Extract per-serving nutrition from each recipe's body with bounded concurrency
    # and a module-level cache keyed by household + path + etag from listing.
    # If the listing has no etag/mtime, skip the cache for that recipe.
    semaphore = asyncio.Semaphore(10)  # bounded concurrency

    async def read_nutrition(note: dict) -> dict | None:
        path = clean_path(note.get("path"))
        title = note.get("title") or path.rsplit("/", 1)[-1][:-3]
        listing_etag = note.get("etag") or ""

        # If listing has no etag, skip cache entirely for this recipe
        use_cache = bool(listing_etag)
        cache_key = f"{caller.house}:{path}:{listing_etag}" if use_cache else None

        # Check module-level cache
        if use_cache and cache_key and cache_key in _NUTRITION_CACHE:
            cached_nutrition = _NUTRITION_CACHE[cache_key][1]
            if cached_nutrition is not None and "calories" in cached_nutrition:
                return {
                    "title": title,
                    "path": path,
                    "calories": cached_nutrition.get("calories"),
                    "protein_g": cached_nutrition.get("protein_g"),
                    "carbs_g": cached_nutrition.get("carbs_g"),
                    "fat_g": cached_nutrition.get("fat_g"),
                    "image": cached_nutrition.get("image"),
                }
            if cached_nutrition is None:
                return None

        async with semaphore:
            text, _read_etag, _ = await _read(run, caller.house_creds, path)
            if text is None:
                return None
            body = strip_stored_header(text)
            nutrition = _extract_nutrition(body)
            image = recipe_image(body)
            # Store in cache only if listing had etag
            if use_cache and cache_key:
                cached = {**nutrition, "image": image} if nutrition else None
                _NUTRITION_CACHE[cache_key] = (listing_etag, cached)
                # Bound the cache
                if len(_NUTRITION_CACHE) > _NUTRITION_CACHE_MAX:
                    # Remove oldest entries (first items)
                    keys_to_remove = list(_NUTRITION_CACHE.keys())[: len(_NUTRITION_CACHE) - _NUTRITION_CACHE_MAX]
                    for k in keys_to_remove:
                        _NUTRITION_CACHE.pop(k, None)
            if nutrition is None or "calories" not in nutrition:
                return None
            return {
                "title": title,
                "path": path,
                "calories": nutrition.get("calories"),
                "protein_g": nutrition.get("protein_g"),
                "carbs_g": nutrition.get("carbs_g"),
                "fat_g": nutrition.get("fat_g"),
                "image": image,
            }

    scored: list[dict] = []
    tasks = [read_nutrition(note) for note in recipes]
    results = await asyncio.gather(*tasks)
    for result in results:
        if result is not None:
            scored.append(result)

    if not scored:
        return _ok("No recipes with nutrition data available for suggestions", suggestions=[])

    # Deduplicate by title (case-insensitive) before picking
    seen_titles: set[str] = set()
    unique_scored: list[dict] = []
    for recipe in scored:
        title_norm = title_key(recipe["title"])
        if title_norm in seen_titles:
            continue
        seen_titles.add(title_norm)
        unique_scored.append(recipe)

    # Exclude dishes already on this week's plan - return only unplanned ones
    available = [r for r in unique_scored if title_key(r["title"]) not in planned_titles]
    if not available:
        # Nothing left to suggest, but there ARE recipes with nutrition: say so
        # truthfully instead of claiming the cookbook has none.
        return _ok(
            "Every recipe with nutrition data is already on this week's plan",
            suggestions=[],
            all_planned=True,
        )

    # If target is provided, rank by closeness to target; otherwise keep light-to-hearty spread
    has_target = calorie_target is not None or protein_target is not None
    if has_target:
        # Rank by combined distance to calorie and protein targets
        def target_distance(recipe: dict) -> float:
            cal = recipe["calories"] or 0
            prot = recipe["protein_g"]
            # Ensure prot is numeric; if not, treat as very large distance
            if not isinstance(prot, (int, float)) or not math.isfinite(prot):
                dist_prot = float('inf') if protein_target is not None else 0.0
            else:
                dist_prot = abs(prot - protein_target) / max(protein_target, 1) if protein_target is not None else 0.0

            dist = 0.0
            if calorie_target is not None:
                dist += abs(cal - calorie_target) / max(calorie_target, 1)
            if protein_target is not None:
                dist += dist_prot
            return dist
        available.sort(key=target_distance)
    else:
        # Sort light to heartier
        available.sort(key=lambda r: (r["calories"] or 0, r["title"].lower()))

    # Deterministic selection by ISO week using the household's timezone
    now = datetime.now(household_tz.zoneinfo())
    _iso_year, iso_week, _ = now.isocalendar()
    week_seed = iso_week - 1  # 0-51

    # Pick recipes: with a target, use a window of 14 and rotate 7; without, use bands
    if has_target:
        window_size = min(len(available), 14)
        window = available[:window_size]
        if len(window) <= 7:
            picked = window
        else:
            # Rotate which 7 of the window by week_seed, contiguous slice (no wrap-around).
            # Never include a dish farther than a skipped one outside the window.
            start = week_seed % (len(window) - 6)
            picked = window[start:start + 7]
            picked.sort(key=target_distance)  # Show closest first
    else:
        picked = _pick_from_bands(available, week_seed)

    suggestions: list[dict] = []
    for recipe in picked:
        cal = recipe["calories"]
        if cal is not None and cal <= 400:
            meal_type = "Lighter option"
        elif cal is not None and cal <= 700:
            meal_type = "Balanced option"
        elif cal is not None:
            meal_type = "Heartier option"
        else:
            # Missing calorie value - never label as "Heartier option"
            meal_type = "Option"
        suggestions.append({
            "title": recipe["title"],
            "path": recipe["path"],
            "calories": cal,
            "protein_g": recipe["protein_g"],
            "carbs_g": recipe["carbs_g"],
            "fat_g": recipe["fat_g"],
            "meal_type": meal_type,
            "image": recipe.get("image"),
        })

    return _ok(
        f"{len(suggestions)} recipe suggestion(s) for the week",
        suggestions=suggestions,
    )


def _parse_meal_plan(body: str) -> dict[str, dict[str, str | bool]]:
    """Parse a meal plan note body using the same format as the meal plan page.

    The plan uses one checklist line per day: "- [ ] Mon \u00b7 Chicken Chili"
    This mirrors the parser in services/ui/src/lib/mealPlan.ts.
    """
    from services.gateway.meal_plan_parser import parse_meal_plan as parse_mp
    return parse_mp(body)


def _pick_from_bands(available: list[dict], week_seed: int) -> list[dict]:
    """Split the sorted list into 7 equal bands and pick one per band by week_seed."""
    n = len(available)
    if n == 0:
        return []
    if n <= 7:
        return available

    # Split into 7 bands
    band_size = n / 7
    bands: list[list[dict]] = []
    for i in range(7):
        start = int(i * band_size)
        end = int((i + 1) * band_size) if i < 6 else n
        band = available[start:end]
        if band:
            bands.append(band)

    # Pick one from each band using week_seed for deterministic variation
    picked: list[dict] = []
    for i, band in enumerate(bands):
        if band:
            idx = (week_seed + i) % len(band)
            picked.append(band[idx])

    return picked


_NUTRITION_SECTION = re.compile(r"^\s*#{1,6}\s*nutrition\s*$", re.IGNORECASE)
_NUTRITION_NEXT_HEADING = re.compile(r"^#{1,6}\s")
_NUTRITION_NUMBER = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(.*?)\s*$")


def _nutrition_section(body: str) -> str | None:
    """The text under the `## Nutrition` heading, up to the next heading."""
    lines = body.split("\n")
    start = next((i for i, line in enumerate(lines) if _NUTRITION_SECTION.match(line)), None)
    if start is None:
        return None
    rest: list[str] = []
    for line in lines[start + 1:]:
        if _NUTRITION_NEXT_HEADING.match(line.strip()):
            break
        rest.append(line)
    return "\n".join(rest)


def _nutrition_field(label: str) -> str | None:
    """Which logged core field one `350.2 kcal` / `12 g fat` part names."""
    text = label.lower().strip()
    if re.search(r"\bkcal$|\bcalories$", text):
        return "calories"
    if re.search(r"sat(urated)? fat$", text):
        return None
    if re.search(r"\bfat$", text):
        return "fat_g"
    if re.search(r"\bcarbs$|\bcarbohydrates?$", text):
        return "carbs_g"
    if re.search(r"\bprotein$", text):
        return "protein_g"
    if re.search(r"\bfib(er|re)$", text):
        return "fiber_g"
    if re.search(r"\bsugars?$", text):
        return "sugar_g"
    if re.search(r"\bsodium$", text):
        return "sodium_mg"
    return None


def _extract_nutrition(body: str) -> dict | None:
    """Per-serving nutrition from a note's `## Nutrition` section.

    Reads the `Per serving` line the importer writes (`350.2 kcal \u00b7 12 g fat \u00b7 25 g
    protein`) and the hand-typed example (`280 kcal \u00b7 9 g fat`), returning the stated
    values - never estimated. `None` when the section or the line is absent, or
    nothing parses.
    """
    section = _nutrition_section(body)
    if section is None:
        return None
    for line in section.splitlines():
        if not re.search(r"per serving", line, re.IGNORECASE):
            continue
        # Everything after the line's first colon carries the values.
        values_text = line.split(":", 1)[1] if ":" in line else line
        values_text = values_text.replace("*", "")
        found: dict[str, float] = {}
        for part in re.split(r"[\u00b7|]", values_text):
            match = _NUTRITION_NUMBER.match(part)
            if not match:
                continue
            value = float(match.group(1))
            field = _nutrition_field(match.group(2))
            if field and field not in found:
                found[field] = value
        return found or None
    return None


async def personal_recipes(run: Runner, caller: Caller) -> list[dict]:
    """Recipes still in the caller's own Recipes/ folder, from before the cookbook."""
    if caller.user == caller.house:
        return []
    notes, _ = await _listing(run, caller.own_creds, COOKBOOK_DIR)
    return [n for n in notes or [] if is_recipe_path(n.get("path"))]


async def adopt(run: Runner, caller: Caller) -> dict:
    """Move the caller's own recipes into the cookbook, owned by them.

    Each is written to the cookbook first (with its attachments) and only then
    removed from the caller's folder. One already in the cookbook under that
    name, or one whose attachments could not be copied, stays where it is.
    """
    moved: list[str] = []
    kept: list[dict] = []
    for note in await personal_recipes(run, caller):
        path = clean_path(note.get("path"))
        text, _, _ = await _read(run, caller.own_creds, path)
        if text is None:
            kept.append({"title": note.get("title"), "reason": "could not be read"})
            continue
        title = stored_title(text) or str(note.get("title") or path.rsplit("/", 1)[-1][:-3])
        stamped = with_owner(strip_stored_header(text), caller.user)
        body = stamped
        created = await _create(run, caller, title, body)
        if not _succeeded(created):
            kept.append({"title": title, "reason": created.get("message") or "could not be copied"})
            continue
        new_path = clean_path((created.get("detail") or {}).get("path"))
        copied_all = True
        for link in attachment_links(body):
            got = await run(caller.own_creds, _note("attachment_read", path=path, attachment=link))
            data = (got.get("detail") or {}).get("data") if _succeeded(got) else None
            put = await run(caller.house_creds, _note(
                "attachment_upload", path=new_path, filename=link.rsplit("/", 1)[-1], data=data,
            )) if data else {}
            new_link = (put.get("detail") or {}).get("link") if _succeeded(put) else None
            if not new_link:
                copied_all = False
                continue
            body = body.replace(link, new_link)
        if body != stamped:
            await run(caller.house_creds, _note(
                "write", title=title, category=COOKBOOK_DIR, path=new_path, content=body,
            ))
        if not copied_all:
            kept.append({"title": title, "reason": "a photo could not be copied, so your copy was kept"})
            continue
        await run(caller.own_creds, _note("delete", title=title, path=path))
        moved.append(title)
    message = f"Moved {len(moved)} recipe(s) into the family cookbook."
    if kept:
        message += f" {len(kept)} stayed in your folder."
    return _ok(message, moved=moved, kept=kept)


async def set_image(run: Runner, caller: Caller, path: Any, link: str) -> dict:
    """Point a recipe's "Image:" line at ``link`` (a photo just kept beside it)."""
    target = clean_path(path)
    if not is_recipe_path(target):
        return _fail("That is not a recipe in the cookbook.")
    text, _, res = await _read(run, caller.house_creds, target)
    if text is None:
        return res
    body = strip_stored_header(text)
    owner = recipe_owner(body, caller.house)
    return await run(caller.house_creds, _note(
        "write", title=stored_title(text) or target.rsplit("/", 1)[-1][:-3], category=COOKBOOK_DIR,
        path=target, content=with_owner(body, owner, link),
    ))


# ── Photos ──────────────────────────────────────────────────────────────────
# A recipe's photos are pictures kept beside its note, each linked on a line
# of its own at the end ("![Photo by mom](.attachments.42/dinner.jpg)"). The
# "Image:" line names the cover. Anyone in the family may add a photo of what
# they cooked; choosing the cover and removing a photo is for whoever may
# change the recipe.

_PHOTO_LINE = re.compile(r"^!\[[^\]\n]*\]\(<?(\.attachments\.[0-9]{1,20}/[^)\s>]+)>?\)\s*$")


def recipe_photos(body: str | None) -> list[str]:
    """Every picture a recipe shows, cover first, once each."""
    links = [recipe_image(body) or ""]
    links += [m.group(1) for line in (body or "").split("\n") if (m := _PHOTO_LINE.match(line.strip()))]
    return [link for link in dict.fromkeys(links) if link]


async def _write_back(run: Runner, caller: Caller, target: str, text: str, body: str, image: str | None, etag: str | None) -> dict:
    owner = recipe_owner(body, caller.house)
    return await run(caller.house_creds, _note(
        "write", title=stored_title(text) or target.rsplit("/", 1)[-1][:-3], category=COOKBOOK_DIR,
        path=target, content=with_owner(body, owner, image), if_match=etag,
    ))


async def add_photo(run: Runner, caller: Caller, path: Any, filename: Any, data: Any) -> dict:
    """Keep a photo with a recipe; it becomes the cover when there is none."""
    current = await read_recipe(run, caller, path)
    if not _succeeded(current):
        return current
    target = current["detail"]["path"]
    up = await run(caller.house_creds, _note(
        "attachment_upload", path=target, filename=filename or "photo.jpg", data=data,
    ))
    link = (up.get("detail") or {}).get("link") if _succeeded(up) else None
    if not link:
        return up if not _succeeded(up) else _fail("The photo could not be kept.")
    text, etag, res = await _read(run, caller.house_creds, target)
    if text is None:
        return res
    body = strip_stored_header(text)
    label = f"Photo by {caller.user}".replace("]", "")
    body = body.rstrip() + f"\n\n![{label}]({link})\n"
    res = await _write_back(run, caller, target, text, body, recipe_image(body) or link, etag)
    if not _succeeded(res):
        await run(caller.house_creds, _note("attachment_delete", path=target, attachment=link))
        return res
    return _ok("Photo added.", link=link)


async def set_cover(run: Runner, caller: Caller, path: Any, link: Any) -> dict:
    """Make one of a recipe's photos its cover."""
    current = await read_recipe(run, caller, path)
    if not _succeeded(current):
        return current
    if not current["detail"]["can_change"]:
        return _fail(f"Only {current['detail']['owner_label']} can choose this recipe's cover.", forbidden=True)
    target = current["detail"]["path"]
    text, etag, res = await _read(run, caller.house_creds, target)
    if text is None:
        return res
    body = strip_stored_header(text)
    if str(link or "") not in recipe_photos(body):
        return _fail("That is not one of this recipe's photos.")
    # A cover that is only on the "Image:" line stays among the photos.
    old = recipe_image(body)
    if old and old not in recipe_photos(without_owner(body)):
        body = body.rstrip() + f"\n\n![Photo]({old})\n"
    res = await _write_back(run, caller, target, text, body, str(link), etag)
    return _ok("Cover chosen.", link=str(link)) if _succeeded(res) else res


async def remove_photo(run: Runner, caller: Caller, path: Any, link: Any) -> dict:
    """Take a photo off a recipe and delete the file kept for it."""
    current = await read_recipe(run, caller, path)
    if not _succeeded(current):
        return current
    if not current["detail"]["can_change"]:
        return _fail(f"Only {current['detail']['owner_label']} can remove this recipe's photos.", forbidden=True)
    target = current["detail"]["path"]
    text, etag, res = await _read(run, caller.house_creds, target)
    if text is None:
        return res
    body = strip_stored_header(text)
    link = str(link or "")
    if link not in recipe_photos(body):
        return _fail("That is not one of this recipe's photos.")
    kept = [line for line in body.split("\n") if not ((m := _PHOTO_LINE.match(line.strip())) and m.group(1) == link)]
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(kept))
    cover = recipe_image(body)
    if cover == link:  # the next photo, if any, takes its place
        rest = recipe_photos(without_owner(body))
        cover = rest[0] if rest else None
    res = await _write_back(run, caller, target, text, body, cover, etag)
    if not _succeeded(res):
        return res
    if not link.startswith(("http://", "https://")):
        await run(caller.house_creds, _note("attachment_delete", path=target, attachment=link))
    return _ok("Photo removed.", cover=cover)
