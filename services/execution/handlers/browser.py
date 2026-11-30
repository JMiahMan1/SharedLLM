# services/execution/handlers/browser.py
import asyncio
import json
import logging
import os
import re
import sys
import time
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlencode, urljoin, urlparse, urlunparse

import aiohttp
import html2text

try:
    from playwright.async_api import async_playwright
except ImportError:
    async_playwright = None

try:
    from schemas import ExecutionResult, WebReadRequest, WebSearchRequest
except ImportError:
    from ..schemas import ExecutionResult, WebReadRequest, WebSearchRequest

log = logging.getLogger("execution.browser")

#: Largest document WebReadRequest will download, in bytes. Read once at start.
WEB_READ_MAX_BYTES = int(os.getenv("WEB_READ_MAX_BYTES", str(25 * 1024 * 1024)))
#: What a page or document read returns to the model at most.
WEB_READ_MAX_CHARS = 15000
#: Main-content extraction shorter than this is treated as a miss.
MAIN_CONTENT_MIN_CHARS = 300
#: A result shorter than this that says "not found" is an error page, not content.
DEAD_PAGE_MAX_CHARS = 600

_GITHUB_BLOB_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/([^/]+)/([^/]+)/blob/([^/?#]+)/([^?#]+)",
    re.IGNORECASE,
)
#: A GitHub file/tree URL we can look for elsewhere when it 404s.
_GITHUB_FILE_URL_RE = re.compile(
    r"^https?://(?:www\.)?github\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/"
    r"(?P<kind>blob|tree|raw)/(?P<ref>[^/?#]+)/(?P<path>[^?#]+)",
    re.IGNORECASE,
)
_GITHUB_RAW_FILE_RE = re.compile(
    r"^https?://raw\.githubusercontent\.com/(?P<owner>[^/]+)/(?P<repo>[^/]+)/"
    r"(?P<ref>[^/?#]+)/(?P<path>[^?#]+)",
    re.IGNORECASE,
)
_GITHUB_API = "https://api.github.com"
#: One lookup call, and the whole "did you mean" attempt.
_GITHUB_LOOKUP_TIMEOUT_S = 3.0
_GITHUB_LOOKUP_TOTAL_S = 8.0
#: A dead-link auto-resolve: the whole walk, and the content fetches it may try.
_AUTO_RESOLVE_TOTAL_S = 10.0
_AUTO_RESOLVE_MAX_ATTEMPTS = 8
_AUTO_RESOLVE_WEB_ATTEMPTS = 2
#: The deterministic path walk: at most this many HTTP calls (cached GitHub
#: listings do not spend it), this many consecutive skipped segments, and the
#: similarity at which a listed entry is accepted as the requested segment.
_PATH_WALK_MAX_REQUESTS = 10
_PATH_WALK_MAX_SKIPS = 2
_PATH_WALK_MATCH_THRESHOLD = 0.6
_PATH_WALK_SUBTREE_THRESHOLD = 0.45
_PATH_WALK_MAX_CANDIDATES = 3
_GITHUB_SUGGESTION_TTL_S = 600
#: (owner, repo, kind, ref, path) -> (fetched_at, suggestions)
_github_suggestion_cache: dict[tuple[str, str, str, str, str], tuple[float, list[dict]]] = {}
#: GitHub directory listings and ref names are shared by every walk.
_GITHUB_CONTENTS_TTL_S = 1800
#: (owner, repo, ref, path) -> (fetched_at, HTTP status, JSON body)
_github_contents_cache: dict[tuple[str, str, str, str], tuple[float, int, object]] = {}
#: (owner, repo, endpoint) -> (fetched_at, ref names)
_github_ref_names_cache: dict[tuple[str, str, str], tuple[float, list[str]]] = {}
#: A repo tree listing is shared by 404 suggestions and code-aware search.
_GITHUB_TREE_TTL_S = 1800
_GITHUB_TREE_TIMEOUT_S = 5.0
#: (owner, repo, ref) -> (fetched_at, blob paths)
_github_tree_cache: dict[tuple[str, str, str], tuple[float, list[str]]] = {}
#: (owner, repo) -> (fetched_at, default branch); avoids a lookup per 404.
_GITHUB_BRANCH_TTL_S = 1800
_github_branch_cache: dict[tuple[str, str], tuple[float, str]] = {}
#: (owner, repo, requested ref) -> (checked_at, ref to use, ref was verified).
#: A failed check is cached too, like the tree cache, so one dead repo cannot
#: cost an extra lookup on every read.
_GITHUB_REF_TTL_S = 1800
_github_ref_cache: dict[tuple[str, str, str], tuple[float, str, bool]] = {}
#: A moved-file score at or above this is worth auto-reading; below it the
#: candidates are only offered as "Did you mean" suggestions.
_MOVED_PATH_READ_SCORE = 55.0
#: "owner/repo" or "https://github.com/owner/repo" anywhere in a search query.
_GITHUB_REPO_IN_QUERY_RE = re.compile(
    r"(?:https?://)?(?:www\.)?github\.com/(?P<uowner>[A-Za-z0-9][\w.-]*)/(?P<urepo>[A-Za-z0-9][\w.-]*)"
    r"|(?<![\w/.-])(?P<owner>[A-Za-z][\w.-]*)/(?P<repo>[A-Za-z][\w.-]*)"
)
_GITHUB_QUERY_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "this", "that", "into", "your", "you",
    "about", "github", "http", "https", "www", "com", "blob", "tree", "src",
    "main", "master", "version", "using", "code", "source", "file", "files",
    "please", "find", "show",
})
_WORD_RE = re.compile(r"[A-Za-z0-9]+")
_FETCH_TIMEOUT_S = 20
_DESKTOP_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
DOWNLOADS_FOLDER = "Downloads"

def _is_testing() -> bool:
    return "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules

_searxng_url_cache = None
_searxng_cache_ts = 0.0
_SEARXNG_CACHE_TTL = 300

async def _get_searxng_url() -> str:
    """Resolve SearXNG URL from Identity service global settings (cached)."""
    global _searxng_url_cache, _searxng_cache_ts
    if _searxng_url_cache and (time.time() - _searxng_cache_ts) < _SEARXNG_CACHE_TTL:
        return _searxng_url_cache
    if _is_testing():
        return os.environ.get("SEARXNG_URL", "http://localhost:8080").rstrip("/")
    try:
        from services.config import IDENTITY_SVC_URL, INTERNAL_SECRET
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5.0)) as client, client.get(
            f"{IDENTITY_SVC_URL}/api/settings",
            headers={"X-Internal-Secret": INTERNAL_SECRET}
        ) as resp:
            if resp.status == 200:
                settings_list = await resp.json()
            for item in settings_list:
                if item.get("key") == "searxng_url":
                    url = item.get("value", "").rstrip("/")
                    if url:
                        _searxng_url_cache = url
                        _searxng_cache_ts = time.time()
                        return url
    except Exception:
        pass
    return os.environ.get("SEARXNG_URL", "").rstrip("/") or "http://localhost:8080"

DEFAULT_ENGINES = "google,bing,duckduckgo"
DEFAULT_LANGUAGE = "en"
DEFAULT_CATEGORY = "general"
#: SearXNG's strict level: web search is family-safe unless a caller asks otherwise.
DEFAULT_SAFESEARCH = 2
#: Web results are never unfiltered, even if a caller asks for 0.
MIN_SAFESEARCH = 1
BROADER_ENGINES = "google,bing,duckduckgo,startpage,brave,google news"


async def _safesearch_for(req: WebSearchRequest) -> int:
    """SearXNG ``safesearch`` for this request: at least moderate, strict for a child.

    Video search already has a per-user level (``video_safety.safe_search_level``):
    a household setting an admin can relax only for a recognised adult. Web search
    uses that same level when no value was requested, but never sends SearXNG's
    "off" (0), and never relaxes for a child or an unrecognised speaker. An
    explicit value wins, raised to the moderate floor.
    """
    from services.execution.video_safety import SEARXNG_SAFESEARCH, is_minor, safe_search_level

    if req.safesearch is not None:
        value = max(MIN_SAFESEARCH, req.safesearch)
    else:
        try:
            level = await safe_search_level(req.user_context)
        except Exception:  # Identity unreachable: stay strict, never relax on an error
            log.warning("[browser/search] could not read the household safe-search level; using strict")
            level = "strict"
        value = max(MIN_SAFESEARCH, SEARXNG_SAFESEARCH.get(level, DEFAULT_SAFESEARCH))
    return DEFAULT_SAFESEARCH if is_minor(req.user_context) else value


async def handle_web_search(req: WebSearchRequest) -> ExecutionResult:
    """
    Performs a web search via the SearXNG JSON API (fast, structured path),
    with a Playwright DOM fallback for the rare case the JSON endpoint is
    unavailable. The instance is configured via the `searxng_url` Identity
    setting (the search instance's base URL).

    The fallback only covers a transport failure. An empty answer whose
    instance reports blocked engines is a FAILURE from the JSON path, because
    scraping that same instance would only re-report the same empty page.
    """
    log.info(f"[browser/search] query='{req.query}' category='{req.category or DEFAULT_CATEGORY}'")

    # Code questions that name a repo get GitHub results before the web results:
    # the web engines rank YouTube and Wikipedia above the actual source file.
    github_results = await _github_results_for_search(req)

    try:
        result = await _searxng_json_search(req)
        if result:
            return _with_github_results(result, github_results, req)
    except Exception as e:
        log.warning(f"[browser/search] SearXNG JSON API failed, falling back to Playwright: {e}")

    try:
        return _with_github_results(await _playwright_fallback(req), github_results, req)
    except Exception as e:
        log.error(f"[browser/search] All search methods failed: {e}")
        if github_results:
            return _with_github_results(
                ExecutionResult(
                    status="SUCCESS",
                    message="Web search failed; GitHub results are below.",
                    service="web_search",
                    detail={"results": []},
                ),
                github_results,
                req,
            )
        return ExecutionResult(status="FAILURE", message=f"Web search failed: {e!s}", service="web_search")


async def _searxng_json_search(req: WebSearchRequest) -> ExecutionResult | None:
    """
    Primary path: SearXNG JSON API. Fast, structured, no HTML scraping.

    Returns None only for a genuinely empty answer: the caller then has
    something worth scraping. When the instance itself reports unresponsive
    engines the answer is not empty but broken, and returning None would send
    the Playwright fallback back to the same broken instance, which can only
    scrape another empty page and report success. That case is returned as a
    FAILURE naming each engine and its reason, after one retry with a broader
    engine list in case only the default set was suspended.
    """
    searxng_url = await _get_searxng_url()
    params = {
        "q": req.query,
        "format": "json",
        "categories": req.category or DEFAULT_CATEGORY,
        "language": req.language or DEFAULT_LANGUAGE,
        "safesearch": await _safesearch_for(req),
        "pageno": req.pageno or 1,
    }
    # Default to a tested set of engines so an unconfigured instance still
    # searches something useful; an explicit req.engines overrides this.
    params["engines"] = req.engines or DEFAULT_ENGINES
    if req.time_range:
        params["time_range"] = req.time_range

    url = f"{searxng_url}/search?{urlencode(params)}"
    log.info(f"[browser/search] SearXNG JSON search: {url}")

    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12.0)) as client, client.get(url) as resp:
            resp.raise_for_status()
            data = await resp.json()
    except Exception:
        # Surface to the Playwright fallback; the JSON endpoint being down or
        # returning non-JSON is exactly the rare case it exists for.
        raise

    results = []
    for r in data.get("results", []):
        engines = r.get("engines")
        if isinstance(engines, list):
            engines = ", ".join(engines)
        results.append({
            "title": r.get("title", ""),
            "url": r.get("url", ""),
            "snippet": r.get("content", ""),
            "engine": engines or "",
            "publishedDate": r.get("publishedDate") or r.get("pubdate") or "",
        })

    if not results:
        unresponsive = data.get("unresponsive_engines", [])
        if unresponsive and not _is_testing():
            params["engines"] = BROADER_ENGINES
            new_url = f"{searxng_url}/search?{urlencode(params)}"
            try:
                async with aiohttp.ClientSession(
                    timeout=aiohttp.ClientTimeout(total=12.0)
                ) as client, client.get(new_url) as resp2:
                    resp2.raise_for_status()
                    data2 = await resp2.json()
                    results = data2.get("results", [])
                    if results:
                        data = data2
            except Exception:
                pass
        if not results:
            if unresponsive:
                lines = [f"- {engine}: {reason}" for engine, reason in unresponsive]
                return ExecutionResult(
                    status="FAILURE",
                    message=(
                        "Web search is unavailable: every engine was blocked. "
                        "This is not 'no results'; the SearXNG instance could not "
                        "reach these engines:\n\n" + "\n".join(lines) + "\n\n"
                        "Web search requires working upstream search engines; try again "
                        "later or configure the SearXNG instance with working engines."
                    ),
                    service="web_search",
                    detail={"results": [], "source": "searxng_json", "unresponsive_engines": unresponsive},
                )
            return None

    max_results = req.max_results or 5
    results = results[:max_results]

    summary = "\n".join([f"- {r['title']}: {r['url']}" for r in results])
    return ExecutionResult(
        status="SUCCESS",
        message=f"Search results for '{req.query}':\n{summary}",
        service="web_search",
        detail={"results": results, "formatted_content": summary, "source": "searxng_json"},
    )


async def _playwright_fallback(req: WebSearchRequest) -> ExecutionResult:
    """Fallback: Playwright DOM scraping when JSON API is unavailable."""
    searxng_url = await _get_searxng_url()
    log.info(f"[browser/search] Playwright fallback for query='{req.query}'")

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        page = await browser.new_page()

        search_params = urlencode({"q": req.query, "safesearch": await _safesearch_for(req)})
        search_url = f"{searxng_url}/search?{search_params}"
        await page.goto(search_url, wait_until="networkidle")

        results = await page.evaluate("""
            () => {
                const items = Array.from(document.querySelectorAll('article.result, .result'));
                return items.slice(0, 8).map(item => {
                    const titleEl = item.querySelector('h3, h4, .title');
                    const linkEl = item.querySelector('a');
                    const snippetEl = item.querySelector('.content, .snippet');
                    return {
                        title: titleEl ? titleEl.innerText.trim() : 'No Title',
                        url: linkEl ? linkEl.href : '',
                        snippet: snippetEl ? snippetEl.innerText.trim() : ''
                    };
                });
            }
        """)

        await browser.close()

    if not results:
        return ExecutionResult(
            status="SUCCESS",
            message="Search completed but no results were found.",
            service="web_search",
            detail={"results": [], "source": "playwright_fallback"}
        )

    formatted = "\n\n".join([
        f"### {r['title']}\nURL: {r['url']}\n{r['snippet']}"
        for r in results if r['url']
    ])

    return ExecutionResult(
        status="SUCCESS",
        message=f"Found {len(results)} search results (Playwright fallback).",
        service="web_search",
        detail={"results": results, "formatted_content": formatted, "source": "playwright_fallback"}
    )

def _is_cloudflare_challenge(title: str | None, content: str) -> bool:
    """Detect a Cloudflare interstitial page (challenge or 'Just a moment' check).

    NOTE: 'challenge-platform' is deliberately NOT a marker: Cloudflare injects
    challenge-platform scripts into normal pages served via its CDN, so it is a
    false positive on real content.
    """
    lowered_title = (title or "").lower()
    lowered = content.lower()
    if "just a moment" in lowered_title:
        return True
    return any(marker in lowered for marker in (
        "cf-chl-",
        "checking your browser before accessing",
        "cloudflare-challenge",
    ))


async def _read_with_camoufox(url: str, api_key: str | None = None) -> tuple[str, str] | None:
    """Retry a web read using the camoufox anti-bot browser. Returns (title, content) or None."""
    try:
        from camoufox.async_api import AsyncCamoufox
    except ImportError:
        log.warning("[browser/read] camoufox not installed; skipping anti-bot retry")
        return None
    try:
        ctx = await AsyncCamoufox(headless=True).__aenter__()
        try:
            page = await ctx.new_page()
            if api_key:
                from urllib.parse import urlparse
                domain = urlparse(url).netloc
                if domain:
                    log.info(f"[browser/read] Injecting jarvis_api_key for {domain} (camoufox retry)")
                    await page.context.add_cookies([{
                        'name': 'jarvis_api_key',
                        'value': api_key,
                        'domain': domain.split(':')[0],
                        'path': '/'
                    }])
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)
            title = await page.title()
            content = await page.content()
            if _is_cloudflare_challenge(title, content):
                # Cloudflare's JS challenge auto-solves after a few seconds and
                # replaces the page content in place; reloading restarts it, so
                # just wait and re-read until the real page arrives.
                log.info(f"[browser/read] camoufox waiting up to 12s for challenge to solve at {url}")
                solved = False
                for _ in range(6):
                    await asyncio.sleep(2)
                    title = await page.title()
                    content = await page.content()
                    if not _is_cloudflare_challenge(title, content):
                        solved = True
                        break
                if not solved:
                    log.warning(f"[browser/read] camoufox retry still blocked by a challenge for {url}")
                    return None
            return title, content
        finally:
            await ctx.close()
    except Exception as e:
        log.warning(f"[browser/read] camoufox retry failed: {e}")
        return None


@dataclass
class FetchedDocument:
    url: str
    status: int
    content_type: str
    data: bytes
    filename: str
    too_large: bool = False


def _filename_from(url: str, disposition: str | None) -> str:
    """The file's own name: Content-Disposition first, then the URL path."""
    if disposition:
        star = re.search(r"filename\*\s*=\s*[^']*'[^']*'([^;]+)", disposition, re.I)
        plain = re.search(r'filename\s*=\s*"?([^";]+)"?', disposition, re.I)
        found = unquote(star.group(1)) if star else (plain.group(1) if plain else "")
        found = found.strip().replace("\\", "/").rsplit("/", 1)[-1]
        if found:
            return found
    name = unquote(urlparse(url).path.rstrip("/").rsplit("/", 1)[-1]).strip()
    return name or "download"


async def _fetch_document(url: str, *, cookies: dict | None = None) -> FetchedDocument:
    """GET ``url`` without a browser, stopping past WEB_READ_MAX_BYTES."""
    limit = WEB_READ_MAX_BYTES
    timeout = aiohttp.ClientTimeout(total=_FETCH_TIMEOUT_S)
    headers = {"User-Agent": _DESKTOP_UA, "Accept": "*/*"}
    async with aiohttp.ClientSession(timeout=timeout, headers=headers, cookies=cookies) as session, \
            session.get(url, allow_redirects=True) as resp:
        ctype = resp.headers.get("Content-Type", "")
        filename = _filename_from(str(resp.url), resp.headers.get("Content-Disposition"))
        declared = resp.content_length
        if declared is not None and declared > limit:
            return FetchedDocument(str(resp.url), resp.status, ctype, b"", filename, too_large=True)
        chunks: list[bytes] = []
        size = 0
        async for chunk in resp.content.iter_chunked(64 * 1024):
            size += len(chunk)
            if size > limit:
                return FetchedDocument(str(resp.url), resp.status, ctype, b"", filename, too_large=True)
            chunks.append(chunk)
        return FetchedDocument(str(resp.url), resp.status, ctype, b"".join(chunks), filename)


def _mime(content_type: str) -> str:
    return (content_type or "").split(";", 1)[0].strip().lower()


def _charset(content_type: str) -> str:
    for part in (content_type or "").split(";")[1:]:
        key, _, value = part.strip().partition("=")
        if key.lower() == "charset" and value:
            return value.strip('"\' ')
    return "utf-8"


def _is_html_content_type(content_type: str) -> bool:
    return _mime(content_type) in ("text/html", "application/xhtml+xml")


def _is_html(doc: FetchedDocument) -> bool:
    mime = _mime(doc.content_type)
    if _is_html_content_type(mime):
        return True
    if not mime or mime == "application/octet-stream":
        head = doc.data[:512].lstrip().lower()
        return head.startswith((b"<!doctype html", b"<html"))
    return False


def _cap(text: str) -> str:
    if len(text) > WEB_READ_MAX_CHARS:
        return (
            text[:WEB_READ_MAX_CHARS]
            + f"\n\n[Truncated: showing the first {WEB_READ_MAX_CHARS:,} of "
            f"{len(text):,} characters. Use SourceQuoteRequest with start_line/end_line "
            "or search text to read the rest.]"
        )
    return text


def _document_result_with_full(
    text: str,
    *,
    title: str = "",
    content_type: str = "",
) -> dict:
    """Return a detail dict with model-visible ``content`` capped and ``full_content``
    preserved for persistence. The model only sees the capped slice; the full bytes
    are saved to the workspace so citations can quote any line range.
    """
    if len(text) > WEB_READ_MAX_CHARS:
        return {
            "title": title,
            "content": _cap(text),
            "full_content": text,
            "truncated": True,
            "content_type": content_type,
        }
    return {
        "title": title,
        "content": text,
        "full_content": text,
        "truncated": False,
        "content_type": content_type,
    }


def _html_to_markdown(html: str, url: str, title: str | None) -> tuple[str, str]:
    """(markdown, how): the main article when trafilatura finds one, else the whole page."""
    main = ""
    try:
        import trafilatura

        main = trafilatura.extract(
            html,
            url=url,
            include_links=False,
            include_tables=True,
            include_images=False,
            output_format="markdown",
        ) or ""
    except Exception as e:
        log.info(f"[browser/read] main-content extraction failed for {url}: {e}")
    if len(main.strip()) >= MAIN_CONTENT_MIN_CHARS:
        text, how = main.strip(), "main_content"
    else:
        h = html2text.HTML2Text()
        h.ignore_links = False
        h.ignore_images = True
        h.ignore_emphasis = False
        text, how = h.handle(html), "full_page"
    if title and not text.lstrip().startswith(f"# {title}"):
        text = f"# {title}\n\n{text}"
    return text, how


async def _storage_path_exists(provider, path: str) -> bool:
    try:
        from .note import _path_exists
    except ImportError:
        from handlers.note import _path_exists

    return await _path_exists(provider, path)


async def _save_download(user_context, filename: str, data: bytes, content_type: str) -> tuple[str | None, str]:
    """Store the original file under Downloads/ in the user's Nextcloud.

    Returns (path, "") or (None, why not). Never raises: a failed save must
    not cost the user the read.
    """
    try:
        from ..personal_data import missing_account_message, resolve_personal_data_provider
    except ImportError:
        from personal_data import missing_account_message, resolve_personal_data_provider
    import mimetypes

    provider = resolve_personal_data_provider(user_context)
    if provider is None:
        return None, f"The file was not saved: {missing_account_message(user_context)}"
    try:
        name = provider.sanitize_filename(filename, "download")
        stem, dot, ext = name.rpartition(".")
        if not dot or not stem:
            stem, ext = name, ""
        candidate = f"{DOWNLOADS_FOLDER}/{name}"
        number = 2
        while await _storage_path_exists(provider, candidate):
            if number > 99:
                return None, "The file was not saved: too many files with that name in Downloads."
            candidate = f"{DOWNLOADS_FOLDER}/{stem} ({number})" + (f".{ext}" if ext else "")
            number += 1
        await provider.ensure_directory(DOWNLOADS_FOLDER)
        ctype = _mime(content_type) or mimetypes.guess_type(name)[0] or "application/octet-stream"
        if not await provider.upload_file(candidate, data, ctype):
            return None, "The file was not saved: Nextcloud refused the upload."
        return candidate, ""
    except Exception as e:
        log.warning(f"[browser/read] saving {filename} failed: {e}")
        return None, f"The file was not saved: {e}"


def _github_blob_raw_url(url: str) -> str | None:
    """The raw.githubusercontent.com file behind a github.com/.../blob/... URL."""
    match = _GITHUB_BLOB_RE.match((url or "").strip())
    if not match:
        return None
    owner, repo, ref, path = match.groups()
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{path}"


@dataclass(frozen=True)
class _GithubFile:
    owner: str
    repo: str
    ref: str
    path: str

    @property
    def raw_url(self) -> str:
        return f"https://raw.githubusercontent.com/{self.owner}/{self.repo}/{self.ref}/{self.path}"


def _github_file_from_url(url: str) -> _GithubFile | None:
    """The owner/repo/ref/path a GitHub file URL names, or None for other URLs."""
    raw_match = _GITHUB_RAW_FILE_RE.match((url or "").strip())
    if raw_match:
        return _GithubFile(
            raw_match.group("owner"),
            raw_match.group("repo"),
            unquote(raw_match.group("ref")),
            unquote(raw_match.group("path")).strip("/"),
        )
    match = _GITHUB_FILE_URL_RE.match((url or "").strip())
    if not match or match.group("kind").lower() not in ("blob", "raw"):
        return None
    return _GithubFile(
        match.group("owner"),
        match.group("repo"),
        unquote(match.group("ref")),
        unquote(match.group("path")).strip("/"),
    )


def _with_resolution(
    result: ExecutionResult,
    req: WebReadRequest,
    resolved_url: str,
    why: str,
) -> ExecutionResult:
    """Return a successful read as an explicit auto-resolution of the dead URL."""
    detail = dict(result.detail) if isinstance(result.detail, dict) else {}
    detail["url"] = req.url
    detail["requested_url"] = req.url
    detail["resolved_url"] = resolved_url
    detail["resolution"] = why
    return ExecutionResult(
        status="SUCCESS",
        message=f"Requested URL was not found; read {resolved_url} instead ({why})",
        service="web_read",
        detail=detail,
    )


def _github_auto_candidates(info: _GithubFile) -> list[tuple[str, str]]:
    """Raw URLs to try for a dead GitHub file, in the order the brief sets out.

    a) the same path as a raw URL at the same ref;
    b) a ``v``-prefixed/unprefixed ref (the default branch and main/master/dev
       are added by the caller, since finding the default branch needs a lookup).
    Tree matches, ``src/`` variants and wrong-owner suggestions are appended by
    the caller.
    """
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(url: str, why: str) -> None:
        if url and url not in seen:
            seen.add(url)
            candidates.append((url, why))

    add(info.raw_url, "read as the raw file at the same ref")

    if info.ref.lower().startswith("v") and len(info.ref) > 1:
        add(
            f"https://raw.githubusercontent.com/{info.owner}/{info.repo}/{info.ref[1:]}/{info.path}",
            f"ref {info.ref} not found -> {info.ref[1:]}",
        )
    else:
        add(
            f"https://raw.githubusercontent.com/{info.owner}/{info.repo}/v{info.ref}/{info.path}",
            f"ref {info.ref} not found -> v{info.ref}",
        )
    return candidates


async def _fetch_resolved_text(
    req: WebReadRequest,
    url: str,
    deadline: float,
    attempts: list[int],
    *,
    max_attempts: int = _AUTO_RESOLVE_MAX_ATTEMPTS,
) -> FetchedDocument | None:
    """Fetch one candidate within the time/attempt budget (None on failure)."""
    remaining = deadline - time.monotonic()
    if attempts[0] >= max_attempts or remaining <= 0.2:
        return None
    attempts[0] += 1
    try:
        doc = await asyncio.wait_for(
            _fetch_document(url, cookies=_auth_cookies(req)),
            timeout=min(remaining, 6.0),
        )
    except Exception as e:
        log.info(f"[browser/read] auto-resolve candidate failed for {url}: {e}")
        return None
    if doc.too_large or doc.status >= 400:
        return None
    return doc


async def _autoresolve_github_file(
    req: WebReadRequest,
    info: _GithubFile,
    deadline: float,
) -> ExecutionResult | None:
    """Try the GitHub alternatives at the real ref; return the first real file, or None.

    The requested ref is resolved first (requested, ``v``-toggle, default branch)
    so every later step searches the ref that actually exists: a missing
    ``v2.10.9`` tag must not prevent finding a file that moved into
    ``controllers/players``.
    """
    token = _github_token(req)
    attempts = [0]
    ref, ref_why, ref_verified = await _resolve_github_ref(
        info.owner, info.repo, info.ref, token, deadline
    )
    resolved = info if ref == info.ref else _GithubFile(info.owner, info.repo, ref, info.path)
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(url: str, why: str) -> None:
        if url and url not in seen:
            seen.add(url)
            candidates.append((url, why))

    def with_ref(why: str) -> str:
        return f"{ref_why}; {why}" if ref_why else why

    if ref_verified:
        add(resolved.raw_url, with_ref("read as the raw file at the same ref"))
    else:
        # No ref could be confirmed (e.g. GitHub is unreachable): keep the old
        # ref-variant fallbacks rather than betting on a single ref.
        for url, why in _github_auto_candidates(info):
            add(url, why)

        # b) The repo's default branch, then the conventional ones.
        remaining = deadline - time.monotonic()
        if remaining > 0.5:
            try:
                default_branch = await asyncio.wait_for(
                    _github_default_branch(info.owner, info.repo, token),
                    timeout=min(remaining, _GITHUB_LOOKUP_TIMEOUT_S),
                )
            except Exception:
                default_branch = "main"
            if default_branch and default_branch not in ("main", "master", "dev"):
                add(
                    f"https://raw.githubusercontent.com/{info.owner}/{info.repo}/{default_branch}/{info.path}",
                    f"ref {info.ref} not found -> {default_branch} (default branch)",
                )
        for branch in ("main", "master", "dev"):
            add(
                f"https://raw.githubusercontent.com/{info.owner}/{info.repo}/{branch}/{info.path}",
                f"ref {info.ref} not found -> {branch}",
            )

    # c) A leading ``src/`` added or removed, at the resolved ref.
    if resolved.path.startswith("src/"):
        trimmed = resolved.path[4:]
        add(
            f"https://raw.githubusercontent.com/{resolved.owner}/{resolved.repo}/{resolved.ref}/{trimmed}",
            with_ref(f"path {resolved.path} -> {trimmed}"),
        )
    else:
        prefixed = f"src/{resolved.path}"
        add(
            f"https://raw.githubusercontent.com/{resolved.owner}/{resolved.repo}/{resolved.ref}/{prefixed}",
            with_ref(f"path {resolved.path} -> {prefixed}"),
        )

    # c) The same filename/path found in the repo tree at the real ref, best
    # fuzzy match first. Only a strong match is auto-read; weaker ones are left
    # to the "Did you mean" list.
    remaining = deadline - time.monotonic()
    if remaining > 0.5:
        try:
            tree = await asyncio.wait_for(
                _github_repo_tree(resolved.owner, resolved.repo, resolved.ref, token),
                timeout=min(remaining, _GITHUB_TREE_TIMEOUT_S),
            )
        except Exception:
            tree = []
        for moved in rank_moved_paths(resolved.path, tree, min_score=_MOVED_PATH_READ_SCORE):
            add(
                f"https://raw.githubusercontent.com/{resolved.owner}/{resolved.repo}/{resolved.ref}/{moved}",
                with_ref(f"file moved to {moved}"),
            )

    # d) A wrong owner/org, fixed by repository search (the #331 lookup).
    remaining = deadline - time.monotonic()
    if remaining > 0.5:
        try:
            suggestions = await asyncio.wait_for(
                _github_suggestions_for_url(req.url, req),
                timeout=min(remaining, _GITHUB_LOOKUP_TOTAL_S),
            )
        except Exception:
            suggestions = []
        for suggestion in suggestions or []:
            if not isinstance(suggestion, dict):
                continue
            url = str(suggestion.get("url") or "").strip()
            if not url:
                continue
            raw = _github_blob_raw_url(url) or url
            if not raw.startswith("https://raw.githubusercontent.com/"):
                continue
            # Same-repo tree matches were already ranked above: the strong ones
            # were queued for reading, the weak ones must stay suggestions.
            same_repo = f"https://raw.githubusercontent.com/{info.owner}/{info.repo}/"
            if raw.lower().startswith(same_repo.lower()):
                continue
            add(raw, str(suggestion.get("reason") or "found in another repository"))

    for url, why in candidates:
        doc = await _fetch_resolved_text(req, url, deadline, attempts)
        if doc is None:
            continue
        text = doc.data.decode(_charset(doc.content_type), errors="replace")
        if not text.strip():
            continue
        return ExecutionResult(
            status="SUCCESS",
            message=f"Requested URL was not found; read {url} instead ({why})",
            service="web_read",
            detail={
                "url": req.url,
                "requested_url": req.url,
                "resolved_url": url,
                "resolution": why,
                "raw_url": url,
                "title": doc.filename,
                "content": _cap(_numbered(text)),
                "full_content": _numbered(text),
                "truncated": len(text) > WEB_READ_MAX_CHARS,
                "line_count": len(text.splitlines()),
                "content_type": _mime(doc.content_type),
                "extraction": "github_raw_autoresolve",
            },
        )
    return None


def _web_auto_candidates(url: str) -> list[tuple[str, str]]:
    """At most two cheap variants of an ordinary dead page: slash and https."""
    parts = urlparse(url)
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(value: str, why: str) -> None:
        if value and value != url and value not in seen and len(candidates) < _AUTO_RESOLVE_WEB_ATTEMPTS:
            seen.add(value)
            candidates.append((value, why))

    path = parts.path or "/"
    if path != "/" and path.endswith("/"):
        add(parts._replace(path=path.rstrip("/")).geturl(), "removed the trailing slash")
    elif path != "/":
        add(parts._replace(path=path + "/").geturl(), "added a trailing slash")
    if parts.scheme.lower() == "http":
        add(parts._replace(scheme="https").geturl(), "http -> https")
    return candidates


# --------------------------------------------------------------- PATH WALK
#
# A dead URL is not guessed at. We walk UP to the last level that still exists,
# then DOWN one requested segment at a time, taking the closest entry the level
# actually lists. Only when walking cannot match the tail do we search inside
# the deepest valid directory. Every step is recorded in a plain trail so the
# model can see exactly which alias was chosen.


class _WalkBudget:
    """The HTTP-call and wall-clock budget of one resolution."""

    def __init__(self, deadline: float, max_requests: int = _PATH_WALK_MAX_REQUESTS) -> None:
        self.deadline = deadline
        self.max_requests = max_requests
        self.requests = 0

    @property
    def remaining(self) -> float:
        return self.deadline - time.monotonic()

    def can_spend(self) -> bool:
        return self.requests < self.max_requests and self.remaining > 0.2

    def spend(self) -> bool:
        if not self.can_spend():
            return False
        self.requests += 1
        return True


#: Short forms that mean the same segment in a source tree.
_WALK_ABBREVIATIONS = {
    "ctrl": "controller",
    "mgr": "manager",
    "cfg": "config",
    "conf": "config",
    "util": "utils",
    "svc": "service",
    "impl": "implementation",
    # A manager and a controller are the same layer under different names.
    "manager": "controller",
}


def _walk_tokens(name: str) -> list[str]:
    """Comparison tokens for an entry name: lower, split, expanded, singular."""
    clean = (name or "").strip()
    if "." in clean:
        clean = clean.rsplit(".", 1)[0]
    tokens: list[str] = []
    for raw in re.split(r"[-_.\s]+", clean.lower()):
        if not raw:
            continue
        token = raw
        if len(token) > 4 and token.endswith("ies"):
            token = token[:-3] + "y"
        elif len(token) > 3 and token.endswith("s"):
            token = token[:-1]
        token = _WALK_ABBREVIATIONS.get(token, token)
        tokens.append(token)
    return tokens


def _walk_similarity(requested: str, candidate: str) -> float:
    """How close one requested segment is to one listed entry name (0..1)."""
    wanted = _walk_tokens(requested)
    found = _walk_tokens(candidate)
    if not wanted or not found:
        return 0.0
    wanted_set, found_set = set(wanted), set(found)
    if wanted_set == found_set:
        return 1.0
    coverage = len(wanted_set & found_set) / len(wanted_set)
    ratio = SequenceMatcher(None, "_".join(wanted), "_".join(found)).ratio()
    prefix = any(
        a != b and min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a))
        for a in wanted_set
        for b in found_set
    )
    return min(0.65 * coverage + 0.35 * ratio + (0.08 if prefix else 0.0), 0.99)


def _walk_entry_name(entry: dict) -> str:
    name = str(entry.get("name") or "").strip()
    if name:
        return name
    return str(entry.get("path") or "").strip().rstrip("/").rsplit("/", 1)[-1]


def _walk_entry_kind(entry: dict) -> str:
    return str(entry.get("type") or "").strip().lower()


def _walk_closest_entry(
    segment: str,
    entries: Iterable[dict],
    *,
    allow_files: bool,
) -> tuple[dict | None, float]:
    """The listed entry closest to ``segment``, or (None, best weak score)."""
    best: dict | None = None
    best_score = 0.0
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        kind = _walk_entry_kind(entry)
        if kind not in ("file", "dir"):
            continue
        if kind == "file" and not allow_files:
            continue
        name = _walk_entry_name(entry)
        if not name:
            continue
        score = _walk_similarity(segment, name)
        if score > best_score or (
            score == best_score
            and best is not None
            and name.lower() == segment.lower()
        ):
            best, best_score = entry, score
    return best, best_score


def _walk_filename(name: str) -> str:
    """The last path component, lowercased, for exact-filename comparisons."""
    return str(name or "").strip().rstrip("/").rsplit("/", 1)[-1].lower()


def _walk_subtree_score(requested_segments: list[str], candidate: str) -> float:
    """How well a path inside the valid directory matches the remaining tail."""
    wanted: set[str] = set()
    for segment in requested_segments:
        wanted.update(_walk_tokens(segment))
    if not wanted:
        return 0.0
    parts = [part for part in candidate.strip("/").split("/") if part]
    if not parts:
        return 0.0
    found: set[str] = set()
    for part in parts:
        found.update(_walk_tokens(part))
    if not found:
        return 0.0
    coverage = len(wanted & found) / len(wanted)
    ratio = SequenceMatcher(
        None,
        "_".join(sorted(wanted)),
        "_".join(sorted(found)),
    ).ratio()
    name_hit = 1.0 if wanted & set(_walk_tokens(parts[-1])) else 0.0
    score = 0.55 * coverage + 0.30 * ratio + 0.10 * name_hit + 0.05 / len(parts)
    # The walk already proved we are inside the closest directory. A file with
    # the requested filename exactly is a strong match even when its directory
    # words differ (src/aiosendspin/server.py -> aiosendspin/server/server.py),
    # so it must clear the subtree threshold and outrank fuzzy names.
    if _walk_filename(requested_segments[-1]) == _walk_filename(parts[-1]):
        score = max(score, 0.9)
    return score


def _walk_rank_subtree(
    requested_segments: list[str],
    relative_paths: Iterable[str],
    *,
    limit: int = _PATH_WALK_MAX_CANDIDATES,
    min_score: float = 0.0,
) -> list[tuple[str, float]]:
    scored: list[tuple[float, str]] = []
    for path in relative_paths:
        clean = str(path or "").strip("/")
        if not clean:
            continue
        score = _walk_subtree_score(requested_segments, clean)
        if score >= min_score:
            scored.append((score, clean))
    scored.sort(key=lambda item: (-item[0], len(item[1]), item[1]))
    return [(path, score) for score, path in scored[:limit]]


def _walk_ref_key(name: str) -> str:
    """A ref name without its ``refs/...`` prefix and optional leading ``v``."""
    clean = re.sub(r"^refs/(?:heads|tags)/", "", str(name or "").strip().lower())
    return clean[1:] if clean.startswith("v") and len(clean) > 1 else clean


def _walk_closest_ref(requested: str, names: Iterable[str]) -> str:
    """The closest existing ref name, e.g. ``v2.10.9`` -> ``2.10.9``."""
    wanted = _walk_ref_key(requested)
    if not wanted:
        return ""
    choices = [str(name) for name in names if name]
    for name in choices:
        if name.lower() == (requested or "").lower():
            return name
    for name in choices:
        if _walk_ref_key(name) == wanted:
            return name
    scored: list[tuple[float, int, str]] = []
    for name in choices:
        scored.append((SequenceMatcher(None, wanted, _walk_ref_key(name)).ratio(), -len(name), name))
    scored.sort(reverse=True)
    return scored[0][2] if scored and scored[0][0] >= 0.8 else ""


async def _github_contents(
    owner: str,
    repo: str,
    ref: str,
    path: str,
    token: str | None,
    budget: _WalkBudget,
) -> tuple[int, object | None]:
    """GET the contents API for one level (list for a dir, dict for a file).

    Returns ``(status, body)``; status 0 means the API could not be reached, so
    the caller can fall back instead of treating the path as missing. Answers are
    cached for 30 minutes, including 404s; a rate-limit refusal raises
    ``_GithubRateLimited`` and is never cached as a missing directory.
    """
    clean = (path or "").strip("/")
    key = (owner.lower(), repo.lower(), (ref or "").lower(), clean.lower())
    now = time.time()
    cached = _github_contents_cache.get(key)
    if cached and now - cached[0] < _GITHUB_CONTENTS_TTL_S and cached[1] not in (403, 429):
        return cached[1], cached[2]
    if not budget.spend():
        return 0, None
    url = f"{_GITHUB_API}/repos/{quote(owner)}/{quote(repo)}/contents"
    if clean:
        url += "/" + quote(clean, safe="/")
    url += f"?ref={quote(ref)}"
    try:
        status, body, headers = _github_response(await _github_http("GET", url, token))
    except Exception:
        return 0, None
    limited = _github_rate_limit_reset(status, body, headers)
    if limited is not None:
        # A refusal is not a missing directory: never cache it as a 404 answer.
        raise _GithubRateLimited(limited)
    data: object | None = None
    if 200 <= status < 300:
        try:
            data = json.loads(body)
        except (TypeError, ValueError):
            data = None
    _github_contents_cache[key] = (now, status, data)
    return status, data


async def _github_ref_names(
    owner: str,
    repo: str,
    endpoint: str,
    token: str | None,
    budget: _WalkBudget,
) -> list[str]:
    """Tag or branch names, paged (two pages), cached for 30 minutes."""
    key = (owner.lower(), repo.lower(), endpoint)
    now = time.time()
    cached = _github_ref_names_cache.get(key)
    if cached and now - cached[0] < _GITHUB_CONTENTS_TTL_S:
        return list(cached[1])

    names: list[str] = []
    answered = False
    for page in (1, 2):
        if not budget.spend():
            break
        try:
            status, body, headers = _github_response(
                await _github_http(
                    "GET",
                    f"{_GITHUB_API}/repos/{quote(owner)}/{quote(repo)}/{endpoint}"
                    f"?per_page=100&page={page}",
                    token,
                )
            )
        except Exception:
            break
        limited = _github_rate_limit_reset(status, body, headers)
        if limited is not None:
            raise _GithubRateLimited(limited)
        if status != 200:
            answered = answered or status == 404
            break
        answered = True
        try:
            items = json.loads(body)
        except (TypeError, ValueError):
            break
        if not isinstance(items, list):
            break
        for item in items:
            if isinstance(item, dict) and item.get("name"):
                names.append(str(item["name"]))
        if len(items) < 100:
            break
    if answered:
        _github_ref_names_cache[key] = (now, names)
    return names


async def _walk_resolve_ref(
    owner: str,
    repo: str,
    requested: str,
    token: str | None,
    budget: _WalkBudget,
) -> tuple[str, str | None]:
    """The ref a URL meant: requested, closest tag/branch, or its v-toggle.

    Listing tags and branches by name is the fix for the live case: the
    requested tag ``v2.10.9`` does not exist, but ``2.10.9`` does.
    """
    status, _ = await _github_contents(owner, repo, requested, "", token, budget)
    if 200 <= status < 300:
        return requested, None
    if status == 0:
        # GitHub is unreachable; do not invent a ref from nothing.
        return requested, None

    tags = await _github_ref_names(owner, repo, "tags", token, budget)
    chosen = _walk_closest_ref(requested, tags)
    if chosen and chosen.lower() != (requested or "").lower():
        return chosen, f"ref {requested} not found -> {chosen}"

    branches = await _github_ref_names(owner, repo, "branches", token, budget)
    chosen = _walk_closest_ref(requested, branches)
    if chosen and chosen.lower() != (requested or "").lower():
        return chosen, f"ref {requested} not found -> {chosen}"

    for variant in _github_ref_variants(requested)[1:]:
        variant_status, _ = await _github_contents(owner, repo, variant, "", token, budget)
        if 200 <= variant_status < 300:
            return variant, f"ref {requested} not found -> {variant}"

    remaining = budget.remaining
    if remaining > 0.5:
        try:
            branch = await asyncio.wait_for(
                _github_default_branch(owner, repo, token),
                timeout=min(remaining, _GITHUB_LOOKUP_TIMEOUT_S),
            )
        except Exception:
            branch = ""
        if branch and branch.lower() not in {
            variant.lower() for variant in _github_ref_variants(requested)
        }:
            branch_status, _ = await _github_contents(owner, repo, branch, "", token, budget)
            if 200 <= branch_status < 300:
                return branch, f"ref {requested} not found -> {branch} (default branch)"
    return requested, None


def _walk_raw_url(owner: str, repo: str, ref: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{owner}/{repo}/{quote(ref, safe='')}/{quote(path, safe='/')}"


def _walk_github_result(
    req: WebReadRequest,
    doc: FetchedDocument,
    raw_url: str,
    trail: list[str],
) -> ExecutionResult:
    """Turn the first confirmed path into the same result shape reads already use."""
    text = doc.data.decode(_charset(doc.content_type), errors="replace")
    why = "; ".join(trail) if trail else "read as the raw file at the same ref"
    return ExecutionResult(
        status="SUCCESS",
        message=f"Requested URL was not found; read {raw_url} instead ({why})",
        service="web_read",
        detail={
            "url": req.url,
            "requested_url": req.url,
            "resolved_url": raw_url,
            "resolution": why,
            "raw_url": raw_url,
            "title": doc.filename,
            "content": _cap(_numbered(text)),
            "full_content": _numbered(text),
            "truncated": len(text) > WEB_READ_MAX_CHARS,
            "line_count": len(text.splitlines()),
            "content_type": _mime(doc.content_type),
            "extraction": "github_raw_autoresolve",
        },
    )


async def _walk_fetch_github(
    req: WebReadRequest,
    url: str,
    budget: _WalkBudget,
    attempts: list[int],
    *,
    max_attempts: int = _AUTO_RESOLVE_MAX_ATTEMPTS,
) -> FetchedDocument | None:
    """Fetch one raw file inside the shared walk budget."""
    if attempts[0] >= max_attempts or not budget.spend():
        return None
    attempts[0] += 1
    try:
        doc = await asyncio.wait_for(
            _fetch_document(url, cookies=_auth_cookies(req)),
            timeout=min(max(budget.remaining, 0.2), 6.0),
        )
    except Exception as e:
        log.info(f"[browser/read] path walk candidate failed for {url}: {e}")
        return None
    if doc.too_large or doc.status >= 400:
        return None
    return doc


def _walk_skip_trail(segment: str, current: str) -> str:
    if current:
        return f"'{segment}' not in {current}/ -> skipped"
    return f"'{segment}' not found at repo root -> skipped"


def _rate_limited_raw_candidates(info: _GithubFile) -> list[tuple[str, str]]:
    """Cheap raw.githubusercontent.com fallbacks when the GitHub API refuses us.

    Raw downloads are not API-rate-limited, so these can still rescue a read:
    the ``v``-toggled ref, main/master, then adding or dropping a leading
    ``src/``. Each entry is one raw GET.
    """
    candidates: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(url: str, why: str) -> None:
        if url and url not in seen:
            seen.add(url)
            candidates.append((url, why))

    refs = _github_ref_variants(info.ref)
    toggled = refs[1] if len(refs) > 1 else ""
    if toggled and toggled.lower() != info.ref.lower():
        add(
            _walk_raw_url(info.owner, info.repo, toggled, info.path),
            f"ref {info.ref} not found -> {toggled}",
        )
    for branch in ("main", "master"):
        if branch.lower() != info.ref.lower():
            add(
                _walk_raw_url(info.owner, info.repo, branch, info.path),
                f"ref {info.ref} not found -> {branch}",
            )
    for ref in refs:
        if not ref:
            continue
        variant = info.path[4:] if info.path.startswith("src/") else f"src/{info.path}"
        if variant and variant != info.path:
            why = f"path {info.path} -> {variant}"
            if ref.lower() != info.ref.lower():
                why = f"ref {info.ref} not found -> {ref}; {why}"
            add(_walk_raw_url(info.owner, info.repo, ref, variant), why)
    add(info.raw_url, "read as the raw file at the same ref")
    return candidates


async def _walk_github_rate_limited(
    req: WebReadRequest,
    info: _GithubFile,
    budget: _WalkBudget,
    trail: list[str],
    candidates: list[dict],
    reset: float | None,
) -> tuple[ExecutionResult | None, list[dict]]:
    """Try raw fallbacks after a rate-limited API, then explain the limit."""
    attempts = [0]
    for url, why in _rate_limited_raw_candidates(info):
        doc = await _walk_fetch_github(req, url, budget, attempts)
        if doc is None:
            continue
        step = why
        if step not in trail:
            trail.append(step)
        return _walk_github_result(req, doc, url, trail), candidates

    when = _rate_limit_until_text(reset)
    result = _dead_page_result(req, 404, candidates[:_PATH_WALK_MAX_CANDIDATES])
    detail = dict(result.detail or {})
    detail["rate_limited"] = True
    detail["rate_limited_until"] = when
    message = (
        f"{result.message} The GitHub API is rate-limited until {when}, "
        "so the deeper path walk could not run."
    )
    return result.model_copy(update={"message": message, "detail": detail}), candidates


async def _walk_github(
    req: WebReadRequest,
    info: _GithubFile,
    budget: _WalkBudget,
) -> tuple[ExecutionResult | None, list[dict]]:
    """Walk a dead GitHub file, falling back to raw when the API is exhausted."""
    trail: list[str] = []
    candidates: list[dict] = []
    try:
        return await _walk_github_api(req, info, budget, trail, candidates)
    except _GithubRateLimited as e:
        return await _walk_github_rate_limited(req, info, budget, trail, candidates, e.reset)


async def _walk_github_api(
    req: WebReadRequest,
    info: _GithubFile,
    budget: _WalkBudget,
    trail: list[str],
    candidates: list[dict],
) -> tuple[ExecutionResult | None, list[dict]]:
    """Walk a dead GitHub file: fix the ref, go up, then down by closest match."""
    token = _github_token(req)
    attempts = [0]

    ref, ref_note = await _walk_resolve_ref(info.owner, info.repo, info.ref, token, budget)
    if ref_note:
        trail.append(ref_note)

    # Keep the raw-URL fetch as the first step: it is the cheapest proof that
    # the same path exists once the ref is right.
    raw_tries: list[tuple[str, str | None]] = []
    if ref.lower() != (info.ref or "").lower():
        raw_tries.append((_walk_raw_url(info.owner, info.repo, ref, info.path), None))
    for url, note in raw_tries:
        doc = await _walk_fetch_github(req, url, budget, attempts)
        if doc is None:
            continue
        if note and note not in trail:
            trail.append(note)
        elif not trail:
            trail.append("read as the raw file at the same ref")
        return _walk_github_result(req, doc, url, trail), candidates

    segments = [segment for segment in info.path.split("/") if segment]
    root_status, root_data = await _github_contents(
        info.owner, info.repo, ref, "", token, budget
    )
    if not (200 <= root_status < 300):
        root_data = None
    entries: list[dict] | None = (
        [entry for entry in root_data if isinstance(entry, dict)]
        if isinstance(root_data, list)
        else None
    )
    current = ""
    depth = 0
    if entries is not None and segments:
        parent = "/".join(segments[:-1])
        parent_status, parent_data = await _github_contents(
            info.owner, info.repo, ref, parent, token, budget
        )
        if 200 <= parent_status < 300 and isinstance(parent_data, list):
            depth = len(segments) - 1
            current = parent
            entries = [entry for entry in parent_data if isinstance(entry, dict)]

    if entries is None or not segments:
        # No listing to walk (GitHub API unreachable or the path has no
        # segments): use the old cheap variants rather than failing the read.
        legacy = await _autoresolve_github_file(req, info, budget.deadline)
        return legacy, candidates

    remaining = segments[depth:]
    skips_in_a_row = 0
    while remaining:
        segment = remaining[0]
        is_last = len(remaining) == 1
        entry, score = _walk_closest_entry(segment, entries, allow_files=is_last)
        if entry is not None and score >= _PATH_WALK_MATCH_THRESHOLD:
            name = _walk_entry_name(entry)
            kind = _walk_entry_kind(entry)
            entry_path = f"{current}/{name}" if current else name
            if kind == "file" and is_last:
                if name.lower() != segment.lower():
                    trail.append(f"'{segment}' -> closest '{name}'")
                doc = await _walk_fetch_github(
                    req,
                    _walk_raw_url(info.owner, info.repo, ref, entry_path),
                    budget,
                    attempts,
                )
                if doc is not None:
                    return _walk_github_result(
                        req,
                        doc,
                        _walk_raw_url(info.owner, info.repo, ref, entry_path),
                        trail,
                    ), candidates
                break
            if kind == "dir":
                if is_last:
                    # The last requested segment names a directory, not a
                    # file. Do not consume it: search inside the parent for a
                    # file matching that segment (server.py -> server/server.py).
                    break
                current = entry_path
                remaining.pop(0)
                skips_in_a_row = 0
                if name.lower() != segment.lower():
                    trail.append(f"'{segment}' -> closest '{name}'")
                listing_status, listing = await _github_contents(
                    info.owner, info.repo, ref, current, token, budget
                )
                if not (200 <= listing_status < 300 and isinstance(listing, list)):
                    break
                entries = [item for item in listing if isinstance(item, dict)]
                continue
        if not is_last and skips_in_a_row < _PATH_WALK_MAX_SKIPS:
            trail.append(_walk_skip_trail(segment, current))
            remaining.pop(0)
            skips_in_a_row += 1
            continue
        break

    if not remaining:
        return None, candidates

    # The remaining tail cannot be walked segment by segment. Search only the
    # subtree of the deepest valid directory, so a renamed file inside a
    # renamed directory is ranked against the whole tail at once.
    tree = await _github_repo_tree(info.owner, info.repo, ref, token)
    prefix = f"{current}/" if current else ""
    relative = [path[len(prefix):] for path in tree if path.startswith(prefix)]
    ranked = _walk_rank_subtree(
        remaining,
        relative,
        min_score=_PATH_WALK_SUBTREE_THRESHOLD,
    )
    for path, _score in ranked:
        url = _walk_raw_url(info.owner, info.repo, ref, f"{prefix}{path}")
        candidates.append(
            {
                "url": url,
                "reason": f"closest match in {current or 'the repo root'}",
            }
        )
    if ranked:
        path = ranked[0][0]
        full_path = f"{prefix}{path}"
        tail = "/".join(remaining)
        doc = await _walk_fetch_github(
            req,
            _walk_raw_url(info.owner, info.repo, ref, full_path),
            budget,
            attempts,
        )
        if doc is not None:
            trail.append(f"'{tail}' -> '{path}'")
            return _walk_github_result(
                req,
                doc,
                _walk_raw_url(info.owner, info.repo, ref, full_path),
                trail,
            ), candidates

    # Nothing was readable; keep the best 3 candidates from the walk.
    existing = {item["url"] for item in candidates}
    for suggestion in await _github_suggestions_for_url(req.url, req):
        if len(candidates) >= _PATH_WALK_MAX_CANDIDATES:
            break
        url = str((suggestion or {}).get("url") or "")
        if url and url not in existing:
            candidates.append(suggestion)
            existing.add(url)
    return None, candidates[:_PATH_WALK_MAX_CANDIDATES]


class _LinkParser(HTMLParser):
    """Collect the ``href`` values on a page for the generic site walk."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() != "a":
            return
        href = dict(attrs).get("href")
        if href:
            self.links.append(href)


def _page_links(html: str, base_url: str) -> list[str]:
    """Same-site absolute links on a page, in document order, de-duplicated."""
    parser = _LinkParser()
    try:
        parser.feed(html)
    except Exception:
        return []
    base = urlparse(base_url)
    links: list[str] = []
    seen: set[str] = set()
    for href in parser.links:
        absolute = urljoin(base_url, href)
        parsed = urlparse(absolute)
        if parsed.scheme not in ("http", "https") or parsed.netloc != base.netloc:
            continue
        clean = urlunparse(parsed._replace(query="", fragment=""))
        if clean not in seen:
            seen.add(clean)
            links.append(clean)
    return links


def _path_segments(url: str) -> list[str]:
    return [unquote(segment) for segment in urlparse(url).path.split("/") if segment]


async def _walk_fetch_page(
    req: WebReadRequest,
    url: str,
    budget: _WalkBudget,
) -> FetchedDocument | None:
    if not budget.spend():
        return None
    try:
        return await asyncio.wait_for(
            _fetch_document(url, cookies=_auth_cookies(req)),
            timeout=min(max(budget.remaining, 0.2), 6.0),
        )
    except Exception as e:
        log.info(f"[browser/read] path walk page failed for {url}: {e}")
        return None


async def _walk_page_result(
    req: WebReadRequest,
    doc: FetchedDocument,
    resolved_url: str,
    why: str,
) -> ExecutionResult | None:
    """Read one resolved web page or file, or None when it is a dead page."""
    if doc.too_large or doc.status >= 400:
        return None
    if _is_html(doc):
        page_html = doc.data.decode(_charset(doc.content_type), errors="replace")
        title_match = re.search(r"<title[^>]*>(.*?)</title>", page_html, re.IGNORECASE | re.DOTALL)
        title = re.sub(r"\s+", " ", title_match.group(1)).strip()[:200] if title_match else ""
        markdown, how = _html_to_markdown(page_html, resolved_url, title)
        uncapped_markdown = markdown
        markdown = _cap(markdown)
        if not markdown.strip() or _looks_like_dead_page(title, markdown):
            return None
        return _with_resolution(
            ExecutionResult(
                status="SUCCESS",
                message=f"Successfully read page: {title}",
                service="web_read",
                detail={
                    "title": title,
                    "content": markdown,
                    "full_content": uncapped_markdown,
                    "truncated": len(uncapped_markdown) > WEB_READ_MAX_CHARS,
                    "extraction": how,
                },
            ),
            req,
            resolved_url,
            why,
        )
    result = await _document_result(req.model_copy(update={"url": resolved_url}), doc)
    if result is not None and str(result.status).upper() in ("SUCCESS", "OK"):
        return _with_resolution(result, req, resolved_url, why)
    return None


async def _walk_web(
    req: WebReadRequest,
    budget: _WalkBudget,
) -> tuple[ExecutionResult | None, list[dict]]:
    """Walk a dead ordinary page: cheap variants first, then its own links."""
    candidates: list[dict] = []
    for url, why in _web_auto_candidates(req.url):
        doc = await _walk_fetch_page(req, url, budget)
        if doc is None:
            continue
        result = await _walk_page_result(req, doc, url, why)
        if result is not None:
            return result, candidates

    parts = urlparse(req.url)
    segments = _path_segments(req.url)
    if not segments:
        return None, candidates

    trail: list[str] = []
    anchor_url = ""
    anchor_html = ""
    depth = 0
    # Walk up one segment at a time until a level answers with a real page.
    for level in range(len(segments) - 1, -1, -1):
        path = "/" + "/".join(quote(part, safe="") for part in segments[:level])
        if level:
            path += "/"
        url = urlunparse(parts._replace(path=path, query="", fragment=""))
        if url == req.url:
            continue
        doc = await _walk_fetch_page(req, url, budget)
        if doc is None or doc.too_large or doc.status >= 400 or not _is_html(doc):
            continue
        anchor_url = url
        anchor_html = doc.data.decode(_charset(doc.content_type), errors="replace")
        depth = level
        break

    if not anchor_url:
        return None, candidates

    current_segments = segments[:depth]
    remaining = segments[depth:]
    page_links = _page_links(anchor_html, anchor_url)
    skips_in_a_row = 0

    while remaining:
        segment = remaining[0]
        best_url = ""
        best_name = ""
        best_score = 0.0
        for link in page_links:
            link_segments = _path_segments(link)
            if len(link_segments) <= len(current_segments):
                continue
            if [part.lower() for part in link_segments[: len(current_segments)]] != [
                part.lower() for part in current_segments
            ]:
                continue
            next_name = link_segments[len(current_segments)]
            score = _walk_similarity(segment, next_name)
            if score > best_score:
                best_url, best_name, best_score = link, next_name, score
        if best_url and best_score >= _PATH_WALK_MATCH_THRESHOLD:
            if best_name.lower() != segment.lower():
                trail.append(f"'{segment}' -> closest '{best_name}'")
            remaining.pop(0)
            skips_in_a_row = 0
            current_segments = _path_segments(best_url)[: len(current_segments) + 1]
            doc = await _walk_fetch_page(req, best_url, budget)
            if doc is None or doc.too_large or doc.status >= 400:
                break
            if remaining:
                if not _is_html(doc):
                    break
                page_links = _page_links(
                    doc.data.decode(_charset(doc.content_type), errors="replace"),
                    best_url,
                )
                anchor_url = best_url
                continue
            result = await _walk_page_result(req, doc, best_url, "; ".join(trail))
            if result is not None:
                return result, candidates
            break

        if best_url and len(candidates) < _PATH_WALK_MAX_CANDIDATES:
            candidates.append(
                {
                    "url": best_url,
                    "reason": f"closest link for '{segment}'",
                }
            )
        if remaining and skips_in_a_row < _PATH_WALK_MAX_SKIPS:
            trail.append(_walk_skip_trail(segment, "/".join(current_segments)))
            remaining.pop(0)
            skips_in_a_row += 1
            continue
        break

    return None, candidates[:_PATH_WALK_MAX_CANDIDATES]


async def _walk_dead_url(req: WebReadRequest) -> tuple[ExecutionResult | None, list[dict]]:
    """Resolve a dead URL by walking its path. Never raises."""
    deadline = time.monotonic() + _AUTO_RESOLVE_TOTAL_S
    budget = _WalkBudget(deadline)
    try:
        info = _github_file_from_url(req.url)
        if info is not None:
            return await _walk_github(req, info, budget)
        return await _walk_web(req, budget)
    except Exception as e:
        log.info(f"[browser/read] path walk skipped for {req.url}: {e}")
        return None, []


async def _autoresolve_dead_url(req: WebReadRequest) -> ExecutionResult | None:
    """Read a working alternative for a dead URL, within the walk budget. Never raises."""
    result, _candidates = await _walk_dead_url(req)
    return result


def _numbered(text: str) -> str:
    """Prefix every line with a fixed-width number so the model can cite it."""
    lines = text.splitlines()
    if not lines:
        return ""
    return "\n".join(f"{number:>5}| {line}" for number, line in enumerate(lines, 1))


def _dead_page_message(url: str, http_status: int) -> str:
    return (
        f"URL not found ({http_status}): {url}. Do not retry it; find the correct path "
        "(e.g. search the repo, or use raw.githubusercontent.com/"
        "<owner>/<repo>/<ref>/<path>)."
    )


def _dead_page_result(
    req: WebReadRequest,
    http_status: int = 404,
    suggestions: list[dict] | None = None,
) -> ExecutionResult:
    message = _dead_page_message(req.url, http_status)
    detail: dict = {
        "url": req.url,
        "http_status": http_status,
        "dead_page": True,
    }
    if suggestions:
        detail["suggestions"] = suggestions
        rendered = "; ".join(
            f"{item.get('url')} ({item.get('reason')})" for item in suggestions if item.get("url")
        )
        if rendered:
            message += f" Did you mean: {rendered}"
    return ExecutionResult(
        status="ERROR",
        message=message,
        service="web_read",
        detail=detail,
    )


def _github_token(req: object | None = None) -> str | None:
    """The caller's GitHub token when present, else the service's own.

    The token is only ever placed in an Authorization header; it is never logged.
    """
    context = getattr(req, "user_context", None)
    token = (
        context.get("github_token")
        if isinstance(context, dict)
        else getattr(context, "github_token", None)
    )
    if not token:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    return token or None


async def _github_http(
    method: str,
    url: str,
    token: str | None,
    *,
    timeout: float = _GITHUB_LOOKUP_TIMEOUT_S,
) -> tuple[int, bytes, dict[str, str]]:
    """One GitHub HTTP call. A thin seam so tests can mock the network."""
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": _DESKTOP_UA,
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    async with (
        aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session,
        session.request(method, url, headers=headers, allow_redirects=True) as resp,
    ):
        body = await resp.read()
        return resp.status, body, {key.lower(): value for key, value in resp.headers.items()}


def _github_response(result: tuple) -> tuple[int, bytes, dict[str, str]]:
    """Normalise a mocked 2-tuple response or the real 3-tuple one."""
    if len(result) >= 3:
        return result[0], result[1], dict(result[2] or {})
    return result[0], result[1], {}


class _GithubRateLimited(Exception):
    """GitHub refused the API call; the cheap raw fallbacks can still run."""

    def __init__(self, reset: float | None = None) -> None:
        super().__init__("GitHub API rate limit exceeded")
        self.reset = reset


def _github_rate_limit_reset(
    status: int,
    body: bytes,
    headers: dict[str, str],
) -> float | None:
    """The reset timestamp when this response means "rate limited", else None."""
    if status not in (403, 429):
        return None
    remaining = str(headers.get("x-ratelimit-remaining") or "").strip()
    text = body.decode("utf-8", errors="replace").lower() if isinstance(body, bytes) else str(body or "").lower()
    if status == 403 and remaining != "0" and "api rate limit exceeded" not in text and "secondary rate limit" not in text:
        return None
    raw = str(headers.get("x-ratelimit-reset") or "").strip()
    try:
        return float(raw) if raw else 0.0
    except ValueError:
        return 0.0


def _rate_limit_until_text(reset: float | None) -> str:
    if not reset:
        return "GitHub's next reset"
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(reset))


async def _github_api_json(path: str, token: str | None) -> dict | None:
    """GET an api.github.com path; None on any failure (lookups are best-effort)."""
    try:
        status, body, _headers = _github_response(
            await _github_http("GET", f"{_GITHUB_API}{path}", token)
        )
    except Exception:
        return None
    if not 200 <= status < 300:
        return None
    try:
        data = json.loads(body)
    except (ValueError, TypeError):
        return None
    return data if isinstance(data, dict) else None


async def _github_repo_tree(owner: str, repo: str, ref: str, token: str | None) -> list[str]:
    """Blob paths in a repo at ``ref``, cached per (owner, repo, ref) for 30 min.

    The public trees API needs no token. The whole call is bounded so a slow or
    failing tree fetch can never hold up a read.
    """
    key = (owner.lower(), repo.lower(), ref.lower())
    now = time.time()
    cached = _github_tree_cache.get(key)
    if cached and now - cached[0] < _GITHUB_TREE_TTL_S:
        return list(cached[1])
    data = None
    async def fetch() -> dict | None:
        try:
            status, body, headers = _github_response(
                await _github_http(
                    "GET",
                    f"{_GITHUB_API}/repos/{quote(owner)}/{quote(repo)}/git/trees/{quote(ref)}?recursive=1",
                    token,
                )
            )
        except Exception:
            return None
        limited = _github_rate_limit_reset(status, body, headers)
        if limited is not None:
            raise _GithubRateLimited(limited)
        if not 200 <= status < 300:
            return None
        try:
            parsed = json.loads(body)
        except (TypeError, ValueError):
            return None
        return parsed if isinstance(parsed, dict) else None

    try:
        data = await asyncio.wait_for(fetch(), timeout=_GITHUB_TREE_TIMEOUT_S)
    except _GithubRateLimited:
        raise
    except Exception:
        data = None
    paths: list[str] = []
    tree = (data or {}).get("tree")
    if isinstance(tree, list):
        for item in tree:
            if not isinstance(item, dict) or item.get("type") != "blob":
                continue
            path = str(item.get("path") or "").strip("/")
            if path:
                paths.append(path)
    _github_tree_cache[key] = (now, paths)
    return list(paths)


def _github_ref_variants(ref: str) -> list[str]:
    """The requested ref and its ``v``-toggled variant, in that order."""
    if not ref:
        return []
    variants = [ref]
    if ref[:1].lower() == "v" and len(ref) > 1:
        variants.append(ref[1:])
    else:
        variants.append(f"v{ref}")
    return variants


def _ref_change_why(requested: str, chosen: str) -> str | None:
    if chosen and chosen.lower() != (requested or "").lower():
        return f"ref {requested} not found -> {chosen}"
    return None


async def _github_ref_exists(
    owner: str,
    repo: str,
    ref: str,
    token: str | None,
    deadline: float,
) -> bool:
    """One cheap call: does ``ref`` name a commit (branch, tag or SHA) here?"""
    remaining = deadline - time.monotonic()
    if not ref or remaining <= 0.2:
        return False
    try:
        data = await asyncio.wait_for(
            _github_api_json(
                f"/repos/{quote(owner)}/{quote(repo)}/commits/{quote(ref)}",
                token,
            ),
            timeout=min(remaining, _GITHUB_LOOKUP_TIMEOUT_S),
        )
    except Exception:
        return False
    return data is not None


async def _resolve_github_ref(
    owner: str,
    repo: str,
    ref: str,
    token: str | None,
    deadline: float,
) -> tuple[str, str | None, bool]:
    """The first of [requested ref, v-toggle, default branch] that exists.

    Returns ``(ref_to_use, why_it_changed, verified)``. Every later step of the
    auto-resolve (raw variants, ``src/`` toggle, tree fuzzy match) must use the
    returned ref, so a missing tag cannot hide a file that moved. ``verified``
    is False when no probe could confirm a ref, in which case the caller keeps
    the old ref-variant fallbacks.
    """
    key = (owner.lower(), repo.lower(), (ref or "").lower())
    now = time.time()
    cached = _github_ref_cache.get(key)
    if cached and now - cached[0] < _GITHUB_REF_TTL_S:
        return cached[1], _ref_change_why(ref, cached[1]), cached[2]

    for variant in _github_ref_variants(ref):
        if await _github_ref_exists(owner, repo, variant, token, deadline):
            _github_ref_cache[key] = (now, variant, True)
            return variant, _ref_change_why(ref, variant), True

    branch = ""
    if deadline - time.monotonic() > 0.5:
        try:
            branch = await asyncio.wait_for(
                _github_default_branch(owner, repo, token),
                timeout=min(deadline - time.monotonic(), _GITHUB_LOOKUP_TIMEOUT_S),
            )
        except Exception:
            branch = ""
    known_variants = {variant.lower() for variant in _github_ref_variants(ref)}
    if branch and branch.lower() not in known_variants and await _github_ref_exists(
        owner, repo, branch, token, deadline
    ):
        _github_ref_cache[key] = (now, branch, True)
        return branch, _ref_change_why(ref, branch), True
    _github_ref_cache[key] = (now, ref, False)
    return ref, None, False


def _stem_words(text: str) -> set[str]:
    """Lowercase words with a naive singular form, for filename/directory matching."""
    words: set[str] = set()
    for word in _WORD_RE.findall((text or "").lower()):
        words.add(word)
        if len(word) > 3 and word.endswith("s"):
            words.add(word[:-1])
    return words


def _path_parts(path: str) -> tuple[str, str]:
    clean = (path or "").strip("/")
    if "/" in clean:
        directory, filename = clean.rsplit("/", 1)
    else:
        directory, filename = "", clean
    return directory, filename


def _word_prefix_hits(left: Iterable[str], right: Iterable[str]) -> int:
    """Distinct word pairs where one is a prefix of the other (ctrl/controller)."""
    return sum(
        1
        for a in left
        for b in right
        if a != b and min(len(a), len(b)) >= 3 and (a.startswith(b) or b.startswith(a))
    )


def _moved_path_relevance(requested_path: str, candidate_path: str) -> tuple[float, bool]:
    """Score how likely ``candidate_path`` is the moved ``requested_path``.

    Same filename wins outright; otherwise filename similarity (player_ctrl.py ~
    players.py / player_controller.py) is weighted by shared filename words and,
    only when the names are related, by shared directory words. Gating the
    directory score keeps an unrelated file in the same directory (settings.py)
    below a moved file whose name still matches (controllers/players.py).
    """
    req_dir, req_name = _path_parts(requested_path)
    cand_dir, cand_name = _path_parts(candidate_path)
    req_file = req_name.lower()
    cand_file = cand_name.lower()
    req_stem = req_file.rsplit(".", 1)[0]
    cand_stem = cand_file.rsplit(".", 1)[0]

    req_words = _stem_words(req_stem)
    cand_words = _stem_words(cand_stem)
    shared_name_words = req_words & cand_words
    similarity = SequenceMatcher(None, req_stem, cand_stem).ratio()
    same_name = bool(req_file) and req_file == cand_file
    related = same_name or similarity >= 0.45 or bool(shared_name_words)

    score = 100.0 if same_name else 40.0 * similarity
    score += 20.0 * len(shared_name_words)
    score += 8.0 * _word_prefix_hits(req_words, cand_words)
    if related:
        req_dir_words = _stem_words(req_dir)
        cand_dir_words = _stem_words(cand_dir)
        score += 5.0 * len(req_dir_words & cand_dir_words)
        score += 2.0 * _word_prefix_hits(req_words, cand_dir_words)

    return score, related


def rank_moved_paths(
    requested_path: str,
    paths: Iterable[str],
    *,
    limit: int = 3,
    min_score: float = 0.0,
) -> list[str]:
    """Up to ``limit`` existing paths that best match a missing requested path.

    ``min_score`` lets auto-resolve take only strong matches while the
    suggestion list still shows the best weak ones.
    """
    scored: list[tuple[float, str]] = []
    for path in paths:
        clean = str(path or "").strip("/")
        if not clean or clean == requested_path.strip("/"):
            continue
        score, relevant = _moved_path_relevance(requested_path, clean)
        if relevant and score >= min_score:
            scored.append((score, clean))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [path for _, path in scored[:limit]]


def github_repo_from_query(query: str) -> tuple[str, str] | None:
    """The GitHub ``(owner, repo)`` a search query names, if any."""
    match = _GITHUB_REPO_IN_QUERY_RE.search(query or "")
    if not match:
        return None
    owner = (match.group("uowner") or match.group("owner") or "").strip(".-")
    repo = (match.group("urepo") or match.group("repo") or "").strip(".-")
    if not owner or not repo:
        return None
    return owner, repo


def github_query_words(query: str) -> list[str]:
    """Meaningful words from a query with repo names, versions and filler removed."""
    stripped = _GITHUB_REPO_IN_QUERY_RE.sub(" ", query or "")
    words: list[str] = []
    for word in _WORD_RE.findall(stripped.lower()):
        if len(word) < 3 or word in _GITHUB_QUERY_STOPWORDS:
            continue
        if any(ch.isdigit() for ch in word):
            continue
        if word not in words:
            words.append(word)
    return words


async def _github_default_branch(owner: str, repo: str, token: str | None) -> str:
    key = (owner.lower(), repo.lower())
    now = time.time()
    cached = _github_branch_cache.get(key)
    if cached and now - cached[0] < _GITHUB_BRANCH_TTL_S:
        return cached[1]
    data = await _github_api_json(f"/repos/{quote(owner)}/{quote(repo)}", token)
    branch = str((data or {}).get("default_branch") or "").strip() or "main"
    _github_branch_cache[key] = (now, branch)
    return branch


def _github_hit_result(hit: dict, default_repo: str, *, branch: str = "main") -> dict | None:
    path = str(hit.get("path") or "").strip("/")
    if not path:
        return None
    repo_obj = hit.get("repository") if isinstance(hit.get("repository"), dict) else {}
    full_name = str(repo_obj.get("full_name") or "").strip() or default_repo
    html_url = str(hit.get("html_url") or "").strip()
    if not html_url:
        hit_branch = str(repo_obj.get("default_branch") or branch)
        html_url = f"https://github.com/{full_name}/blob/{hit_branch}/{path}"
    return {
        "title": f"{path} — {full_name}",
        "url": html_url,
        "snippet": f"GitHub code match in {full_name}",
        "engine": "github",
    }


def _rank_tree_paths(paths: Iterable[str], words: Iterable[str], *, limit: int = 5) -> list[str]:
    """Repo paths most related to the query words, filename hits first."""
    wanted = [word for word in words if word]
    scored: list[tuple[int, int, str]] = []
    for path in paths:
        clean = str(path or "").strip("/")
        if not clean:
            continue
        lower = clean.lower()
        name = lower.rsplit("/", 1)[-1]
        hits = [word for word in wanted if word in lower]
        if not hits:
            continue
        name_hits = [word for word in wanted if word in name]
        scored.append((3 * len(name_hits) + len(hits), len(clean), clean))
    scored.sort(key=lambda item: (-item[0], item[1], item[2]))
    return [path for _, _, path in scored[:limit]]


async def _github_code_search(
    owner: str,
    repo: str,
    words: list[str],
    token: str | None,
) -> list[dict]:
    """Code search inside one repo; GitHub requires a token for this endpoint."""
    if not token or not words:
        return []
    full_name = f"{owner}/{repo}"
    data = await _github_api_json(
        f"/search/code?q={quote(' '.join(words))}+repo:{quote(full_name)}&per_page=5",
        token,
    )
    hits = (data or {}).get("items")
    if not isinstance(hits, list):
        return []
    results: list[dict] = []
    for hit in hits:
        if not isinstance(hit, dict):
            continue
        item = _github_hit_result(hit, full_name)
        if item and item["url"] not in {existing["url"] for existing in results}:
            results.append(item)
    return results


async def _github_repo_search(
    owner: str,
    repo: str,
    words: list[str],
    token: str | None,
) -> list[dict]:
    """Repository search fallback when code search is unavailable."""
    query = " ".join(words) or repo
    data = await _github_api_json(
        f"/search/repositories?q={quote(query)}+in:name,description&per_page=3", token
    )
    items = (data or {}).get("items")
    if not isinstance(items, list):
        return []
    results: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        full_name = str(item.get("full_name") or "").strip()
        if not full_name:
            continue
        results.append({
            "title": full_name,
            "url": str(item.get("html_url") or f"https://github.com/{full_name}"),
            "snippet": str(item.get("description") or "GitHub repository")[:300],
            "engine": "github",
        })
    return results


async def _github_results_for_search(req: WebSearchRequest) -> list[dict]:
    """GitHub results to put above web results when the query names a repo.

    Never raises: a failed or slow GitHub lookup leaves the normal search intact.
    """
    pair = github_repo_from_query(req.query)
    if pair is None:
        return []
    owner, repo = pair
    token = _github_token(req)
    words = github_query_words(req.query)
    full_name = f"{owner}/{repo}"

    async def lookup() -> list[dict]:
        results = await _github_code_search(owner, repo, words, token)
        if results:
            return results
        results = await _github_repo_search(owner, repo, words, token)
        branch = await _github_default_branch(owner, repo, token)
        tree = await _github_repo_tree(owner, repo, branch, token)
        seen = {item["url"] for item in results}
        for path in _rank_tree_paths(tree, words):
            url = f"https://github.com/{full_name}/blob/{branch}/{path}"
            if url in seen:
                continue
            seen.add(url)
            results.append({
                "title": f"{path} — {full_name}",
                "url": url,
                "snippet": f"File in {full_name} matching the query",
                "engine": "github",
            })
        return results

    try:
        found = await asyncio.wait_for(lookup(), timeout=_GITHUB_LOOKUP_TOTAL_S)
    except Exception as e:
        log.info(f"[browser/search] GitHub result lookup failed: {e}")
        return []
    return [item for item in found if isinstance(item, dict) and item.get("url")][:6]


def _with_github_results(
    result: ExecutionResult,
    github_results: list[dict],
    req: WebSearchRequest,
) -> ExecutionResult:
    """Put GitHub results at the top of a successful web search answer."""
    if not github_results or str(result.status).upper() not in ("SUCCESS", "OK"):
        return result
    detail = dict(result.detail) if isinstance(result.detail, dict) else {}
    existing = [item for item in (detail.get("results") or []) if isinstance(item, dict)]
    seen = {str(item.get("url") or "") for item in existing}
    top = [item for item in github_results if item.get("url") not in seen]
    if not top:
        return result
    merged = top + existing
    summary = "\n".join(f"- {item.get('title')}: {item.get('url')}" for item in merged)
    detail["results"] = merged
    detail["formatted_content"] = summary
    detail["github_results"] = len(top)
    return ExecutionResult(
        status=result.status,
        message=f"Search results for '{req.query}':\n{summary}",
        service=result.service or "web_search",
        detail=detail,
    )


async def _github_path_exists(
    full_name: str,
    ref: str,
    path: str,
    kind: str,
    token: str | None,
) -> bool:
    """True when ``path`` exists at ``ref`` in ``full_name`` (HEAD or contents GET)."""
    clean_path = path.strip("/")
    if not clean_path:
        return False
    if kind == "tree":
        data = await _github_api_json(
            f"/repos/{full_name}/contents/{quote(clean_path)}?ref={quote(ref)}", token
        )
        return data is not None
    raw_url = f"https://raw.githubusercontent.com/{full_name}/{ref}/{clean_path}"
    try:
        status, _body, _headers = _github_response(await _github_http("HEAD", raw_url, token))
    except Exception:
        return False
    return 200 <= status < 400


async def _github_lookup(
    owner: str,
    repo: str,
    kind: str,
    ref: str,
    path: str,
    token: str | None,
) -> list[dict]:
    """Suggest moved files in the same repo, or the same path under the real owner.

    Two failures hide behind one GitHub 404: the owner is wrong, or the path moved
    inside the right repo. Repository search fixes the first; the repo tree fixes
    the second, even with no token (the public trees API needs none).
    """
    search = await _github_api_json(
        f"/search/repositories?q={quote(repo)}+in:name&per_page=5", token
    )
    items = (search or {}).get("items")
    if not isinstance(items, list):
        items = []

    # Exact repo-name matches, most-starred first. A guessed org is exactly the
    # case this exists for: the name is right, the owner is not.
    candidates = [
        item
        for item in items
        if isinstance(item, dict)
        and str(item.get("name") or "").lower() == repo.lower()
    ]
    candidates.sort(key=lambda item: int(item.get("stargazers_count") or 0), reverse=True)

    original_owner_repo = f"{owner}/{repo}".lower()
    filename = path.strip("/").rsplit("/", 1)[-1]
    suggestions: list[dict] = []
    seen: set[str] = set()

    def add(url: str, reason: str) -> None:
        key = url.lower()
        if key in seen or len(suggestions) >= 3:
            return
        seen.add(key)
        suggestions.append({"url": url, "reason": reason})

    # 0) The path moved inside the repo the URL already names.
    if kind in ("blob", "raw") and path:
        tree = await _github_repo_tree(owner, repo, ref, token)
        for moved in rank_moved_paths(path, tree):
            add(
                f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{moved}",
                f"file in {owner}/{repo} at {ref} with a similar path",
            )

    for item in candidates:
        full_name = str(item.get("full_name") or "").strip()
        if not full_name:
            login = (item.get("owner") or {}).get("login") if isinstance(item.get("owner"), dict) else ""
            full_name = f"{login}/{item.get('name')}".strip("/")
        if not full_name or full_name.lower() == original_owner_repo:
            continue
        default_branch = str(item.get("default_branch") or "main")

        # 1) The same ref and path under the real owner.
        if await _github_path_exists(full_name, ref, path, kind, token):
            add(
                f"https://github.com/{full_name}/{kind}/{ref}/{path.strip('/')}",
                f"same path in {full_name}",
            )
            continue

        # 2) The same path on the repo's default branch (the file moved).
        if default_branch.lower() != ref.lower() and await _github_path_exists(
            full_name, default_branch, path, kind, token
        ):
            add(
                f"https://github.com/{full_name}/{kind}/{default_branch}/{path.strip('/')}",
                f"{full_name} has this path on its default branch ({default_branch})",
            )
            continue

        # 3) Code search for the file name (needs a token; best-effort).
        if token and filename:
            found = await _github_api_json(
                f"/search/code?q=filename:{quote(filename)}+repo:{full_name}", token
            )
            hits = (found or {}).get("items")
            if isinstance(hits, list):
                for hit in hits:
                    hit_path = str((hit or {}).get("path") or "").strip()
                    if not hit_path:
                        continue
                    if await _github_path_exists(full_name, default_branch, hit_path, "blob", token):
                        add(
                            f"https://github.com/{full_name}/blob/{default_branch}/{hit_path.lstrip('/')}",
                            f"file found by code search in {full_name}",
                        )
                    break

    return suggestions[:3]


async def _github_suggestions_for_url(url: str, req: WebReadRequest | None = None) -> list[dict]:
    """"Did you mean" URLs for a dead GitHub file URL. Never raises, never blocks long."""
    match = _GITHUB_FILE_URL_RE.match((url or "").strip())
    if not match:
        return []
    owner = match.group("owner")
    repo = match.group("repo")
    kind = match.group("kind").lower()
    ref = match.group("ref")
    path = unquote(match.group("path")).strip("/")
    key = (owner.lower(), repo.lower(), kind, ref.lower(), path.lower())
    now = time.time()
    cached = _github_suggestion_cache.get(key)
    if cached and now - cached[0] < _GITHUB_SUGGESTION_TTL_S:
        return list(cached[1])
    token = _github_token(req)
    deadline = time.monotonic() + _GITHUB_LOOKUP_TOTAL_S
    ref, _, _ = await _resolve_github_ref(owner, repo, ref, token, deadline)
    remaining = deadline - time.monotonic()
    try:
        suggestions = await asyncio.wait_for(
            _github_lookup(owner, repo, kind, ref, path, token),
            timeout=max(remaining, 0.1),
        )
    except Exception as e:
        log.info(f"[browser/read] GitHub suggestion lookup failed for {url}: {e}")
        suggestions = []
    if not isinstance(suggestions, list):
        suggestions = []
    _github_suggestion_cache[key] = (now, suggestions)
    return suggestions


async def _http_status_result(req: WebReadRequest, http_status: int) -> ExecutionResult:
    """Map an origin HTTP error to the status the mission model should see.

    Only 404/410 mean the resource is gone. Auth errors are not retried by the
    model; throttling and server errors are transient and may be retried.
    """
    if http_status in (404, 410):
        resolved, walk_candidates = await _walk_dead_url(req)
        if resolved is not None:
            return resolved
        suggestions: list[dict] = [
            item for item in walk_candidates if isinstance(item, dict) and item.get("url")
        ][:_PATH_WALK_MAX_CANDIDATES]
        if not suggestions:
            try:
                suggestions = await _github_suggestions_for_url(req.url, req)
            except Exception as e:  # a failed lookup must never fail the read
                log.info(f"[browser/read] suggestion lookup skipped: {e}")
        return _dead_page_result(req, http_status, suggestions)
    if http_status in (401, 403):
        return ExecutionResult(
            status="ERROR",
            message=f"Access denied (HTTP {http_status}) for {req.url}",
            service="web_read",
            detail={"url": req.url, "http_status": http_status, "dead_page": False},
        )
    if http_status == 429 or 500 <= http_status <= 599:
        return ExecutionResult(
            status="FAILURE",
            message=f"Temporary error (HTTP {http_status}); you may retry later.",
            service="web_read",
            detail={"url": req.url, "http_status": http_status, "dead_page": False},
        )
    return ExecutionResult(
        status="ERROR",
        message=f"HTTP {http_status} for {req.url}",
        service="web_read",
        detail={"url": req.url, "http_status": http_status, "dead_page": False},
    )


def _looks_like_dead_page(title: str | None, text: str) -> bool:
    """True when an HTML page is a 404 rendered with HTTP 200.

    This heuristic is only for browser-rendered pages. Raw files and plain text
    are judged by their HTTP status: a source file may legitimately contain the
    words "not found".
    """
    title_text = (title or "").strip().lower()
    if "file not found" in title_text or "page not found" in title_text:
        return True
    if title_text == "404" or title_text.startswith("404 "):
        return True
    normalized = re.sub(r"\s+", " ", text or "").strip().lower()
    return len(normalized) < DEAD_PAGE_MAX_CHARS and "not found" in normalized


async def _read_github_blob(req: WebReadRequest, raw_url: str) -> ExecutionResult:
    """Read the raw file behind a GitHub blob URL and prefix its line numbers."""
    doc = await _fetch_document(raw_url, cookies=_auth_cookies(req))
    if doc.too_large:
        limit_mb = WEB_READ_MAX_BYTES / (1024 * 1024)
        return ExecutionResult(
            status="FAILURE",
            message=f"The file at {raw_url} is larger than the {limit_mb:g} MB read limit, so it was not downloaded.",
            service="web_read",
            detail={"content_type": _mime(doc.content_type), "url": req.url},
        )
    if doc.status >= 400:
        return await _http_status_result(req, doc.status)

    text = doc.data.decode(_charset(doc.content_type), errors="replace")
    numbered = _cap(_numbered(text))
    return ExecutionResult(
        status="SUCCESS",
        message=f"Read GitHub file: {req.url}",
        service="web_read",
        detail={
            "url": req.url,
            "raw_url": raw_url,
            "title": doc.filename,
            "content": numbered,
            "full_content": _numbered(text),
            "truncated": len(text) > WEB_READ_MAX_CHARS,
            "line_count": len(text.splitlines()),
            "content_type": _mime(doc.content_type),
            "extraction": "github_raw",
        },
    )


async def _document_result(req: WebReadRequest, doc: FetchedDocument) -> ExecutionResult | None:
    """Read a fetched file. None means it is an HTML page (the browser should read it)."""
    if doc.too_large:
        limit_mb = WEB_READ_MAX_BYTES / (1024 * 1024)
        return ExecutionResult(
            status="FAILURE",
            message=f"The file at {req.url} is larger than the {limit_mb:g} MB read limit, so it was not downloaded.",
            service="web_read",
            detail={"content_type": _mime(doc.content_type), "url": doc.url},
        )
    if doc.status >= 400:
        return await _http_status_result(req, doc.status)

    try:
        from ..pdf_text import PdfReadError, extract_pdf_text, is_pdf
    except ImportError:
        from pdf_text import PdfReadError, extract_pdf_text, is_pdf

    mime = _mime(doc.content_type)
    if is_pdf(doc.content_type, doc.data):
        try:
            pdf = await asyncio.to_thread(
                extract_pdf_text,
                doc.data, start_page=req.start_page, max_chars=WEB_READ_MAX_CHARS, fallback_title=doc.filename
            )
        except PdfReadError as e:
            return ExecutionResult(status="FAILURE", message=f"Could not read the PDF at {req.url}: {e}", service="web_read")
        except ValueError as e:
            return ExecutionResult(status="FAILURE", message=str(e), service="web_read")
        detail = pdf.as_detail()
        message = f"Read PDF: {pdf.title} ({pdf.pages_label})"
        if pdf.scanned:
            message = f"Read PDF: {pdf.title} ({pdf.pages_label}). It is a scanned image with no text layer."
    elif _is_html(doc):
        return None
    elif mime.startswith("text/") or mime in ("application/json", "application/xml"):
        text = doc.data.decode(_charset(doc.content_type), errors="replace")
        detail = _document_result_with_full(text, title=doc.filename, content_type=mime)
        message = f"Read text file: {doc.filename}"
    else:
        kind = mime or "an unknown type"
        if not req.save:
            return ExecutionResult(
                status="FAILURE",
                message=(
                    f"{req.url} is not a web page or a document with text ({kind}); it cannot be read. "
                    "Ask again with save: true to keep the file."
                ),
                service="web_read",
                detail={"content_type": mime, "url": doc.url},
            )
        detail = {"title": doc.filename, "content": "", "content_type": mime}
        message = f"{doc.filename} is {kind}, which has no text to read"

    detail["url"] = doc.url
    if req.save:
        path, why_not = await _save_download(req.user_context, doc.filename, doc.data, doc.content_type)
        if path:
            detail["saved_path"] = path
            message += f". Saved to {path}"
        else:
            detail["save_error"] = why_not
            message += f". {why_not}"
    return ExecutionResult(status="SUCCESS", message=message, service="web_read", detail=detail)


def _auth_cookies(req: WebReadRequest) -> dict | None:
    if req.use_current_user_auth and req.user_context.api_key:
        return {"jarvis_api_key": req.user_context.api_key}
    return None


async def _read_document(req: WebReadRequest) -> ExecutionResult | None:
    doc = await _fetch_document(req.url, cookies=_auth_cookies(req))
    return await _document_result(req, doc)


async def handle_web_read(req: WebReadRequest) -> ExecutionResult:
    """
    Reads a URL: a web page's main content as markdown, a PDF's text page by
    page, or a plain-text file.

    A URL ending in .pdf, and any URL whose page turns out to be a download, is
    fetched without a browser. Pages use Playwright; behind a Cloudflare
    challenge they retry with the camoufox anti-bot browser, and if that still
    fails the result says to use WebScraperRequest (camoufox by default).
    """
    log.info(f"[browser/read] url='{req.url}'")

    try:
        raw_blob_url = _github_blob_raw_url(req.url)
        if raw_blob_url:
            return await _read_github_blob(req, raw_blob_url)

        if urlparse(req.url).path.lower().endswith(".pdf"):
            result = await _read_document(req)
            if result is not None:
                return result

        is_download = False
        content = title = ""
        response_mime = ""
        http_status: int | None = None
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            try:
                page = await browser.new_page()

                if req.use_current_user_auth and req.user_context.api_key:
                    domain = urlparse(req.url).netloc
                    if domain:
                        log.info(f"[browser/read] Injecting jarvis_api_key for {domain}")
                        await page.context.add_cookies([{
                            'name': 'jarvis_api_key',
                            'value': req.user_context.api_key,
                            'domain': domain.split(':')[0],
                            'path': '/'
                        }])

                try:
                    response = await page.goto(req.url, wait_until="domcontentloaded", timeout=30000)
                    http_status = getattr(response, "status", None) if response is not None else None
                    # A non-HTML response is a file (text, JSON, etc.), not a page:
                    # let the document reader keep its whole text. An absent or
                    # empty content type is unknown, so it stays on the page path.
                    response_headers = getattr(response, "headers", None) or {}
                    response_mime = _mime(response_headers.get("content-type", ""))
                    content = await page.content()
                    title = await page.title()
                except Exception as e:
                    if "Download is starting" not in str(e):
                        raise
                    is_download = True
            finally:
                await browser.close()

        if is_download:
            log.info(f"[browser/read] {req.url} is a download; fetching it directly")
            result = await _read_document(req)
            if result is not None:
                return result
            return ExecutionResult(
                status="FAILURE",
                message=f"Web read failed: {req.url} started a download the reader could not open.",
                service="web_read",
            )

        if response_mime and not _is_html_content_type(response_mime):
            log.info(f"[browser/read] {req.url} returned {response_mime}; reading it as a document")
            result = await _read_document(req)
            if result is not None:
                return result
            # A non-HTML response that the document reader cannot open still
            # falls back to whatever the browser rendered.

        used_anti_bot = False
        if _is_cloudflare_challenge(title, content):
            log.info(f"[browser/read] Cloudflare challenge detected for {req.url}; retrying with camoufox")
            retry = await _read_with_camoufox(req.url, req.user_context.api_key if req.use_current_user_auth else None)
            if retry is None:
                return ExecutionResult(
                    status="FAILURE",
                    message="Cloudflare challenge detected and the anti-bot retry could not bypass it. Use WebScraperRequest (camoufox engine) for this URL instead.",
                    service="web_read",
                )
            title, content = retry
            used_anti_bot = True
            http_status = None

        markdown, how = _html_to_markdown(content, req.url, title)
        uncapped_markdown = markdown
        markdown = _cap(markdown)
        if http_status is not None and http_status >= 400:
            log.info(f"[browser/read] HTTP {http_status} for {req.url} (title={title!r})")
            return await _http_status_result(req, http_status)
        if _looks_like_dead_page(title, markdown):
            log.info(f"[browser/read] dead page for {req.url} (title={title!r}, HTTP {http_status})")
            return await _http_status_result(req, 404)

        detail = {
            "title": title,
            "content": markdown,
            "full_content": uncapped_markdown,
            "truncated": len(uncapped_markdown) > WEB_READ_MAX_CHARS,
            "extraction": how,
        }
        notes = []
        if used_anti_bot:
            notes.append("Retrieved via camoufox anti-bot browser after a Cloudflare challenge")
        if req.save:
            notes.append("save applies to downloaded files (PDFs and other documents), not web pages; nothing was saved")
        if notes:
            detail["note"] = ". ".join(notes)
        return ExecutionResult(
            status="SUCCESS",
            message=f"Successfully read page: {title}",
            service="web_read",
            detail=detail,
        )

    except Exception as e:
        log.error(f"Web read failed: {e}")
        return ExecutionResult(status="FAILURE", message=f"Web read failed: {e!s}", service="web_read")
