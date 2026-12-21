"""Safe HTML sanitizing for email bodies, using only the standard library.

Mail is hostile input: marketing mail carries tracking pixels, phishing mail
carries script and spoofed forms. The reader pane only ever renders the output
of :func:`sanitize_html`, which rebuilds the body from a tag and attribute
allowlist (denylist sanitizers always trail the latest trick). Everything the
allowlist does not name is dropped; dangerous tags drop their content, so a
script's payload is gone, not just its tag.

Run on the mail service, before a body crosses the gateway to a browser.
"""

from __future__ import annotations

import contextlib
import html
from html.parser import HTMLParser

# Tags the reader may keep, with the attributes each may keep.
_ALLOWED: dict[str, tuple[str, ...]] = {
    "a": ("href",),
    "b": (),
    "blockquote": (),
    "br": (),
    "code": (),
    "div": (),
    "em": (),
    "h1": (),
    "h2": (),
    "h3": (),
    "h4": (),
    "h5": (),
    "h6": (),
    "hr": (),
    "i": (),
    "img": ("alt", "height", "src", "width"),
    "li": (),
    "ol": (),
    "p": (),
    "pre": (),
    "s": (),
    "small": (),
    "span": (),
    "strong": (),
    "sub": (),
    "sup": (),
    "table": (),
    "tbody": (),
    "td": ("colspan", "rowspan"),
    "tfoot": (),
    "th": ("colspan", "rowspan"),
    "thead": (),
    "tr": (),
    "u": (),
    "ul": (),
}
# Tags whose content is dropped with them: a script body is the payload.
_DROP_WITH_CONTENT = frozenset(
    {
        "applet",
        "audio",
        "button",
        "form",
        "frame",
        "frameset",
        "head",
        "iframe",
        "math",
        "noscript",
        "object",
        "select",
        "script",
        "style",
        "svg",
        "template",
        "textarea",
        "title",
        "video",
    }
)
# Void drop elements: the tag goes, but there is no content and no end tag,
# so they must not push the drop depth.
_DROP_TAGS_ONLY = frozenset({"base", "embed", "input", "link", "meta"})
# Elements written without a closing tag.
_VOID_ELEMENTS = frozenset({"br", "hr", "img"})
_URL_SCHEMES = ("http://", "https://", "mailto:")
# An image src can only ever be fetched, never "followed": mailto: in an img
# is a broken image at best, so images accept http(s) and nothing else.
_IMAGE_URL_SCHEMES = ("http://", "https://")


def _safe_url(value: str, schemes: tuple[str, ...] = _URL_SCHEMES) -> str | None:
    """The URL if the scheme is one a mail reader may follow, else None.

    Whitespace is removed before checking because ``java script:`` and
    ``java\\nscript:`` were both live schemes in some browsers. Relative URLs
    are dropped too: a mail body has no base, so they never resolved to
    anything the reader promised to show. An empty value is dropped as well:
    ``href=""`` points at the reader's own page.
    """
    compact = "".join(value.split()).lower()
    if not compact:
        return None
    if any(compact.startswith(s) for s in schemes):
        return value.strip()
    return None


def _tracking_pixel(attrs: list[tuple[str, str | None]]) -> bool:
    """True when an img is too small to be anything but a read receipt."""
    width = _pixel_size("width", attrs)
    height = _pixel_size("height", attrs)
    if width is not None and width <= 2:
        return True
    return height is not None and height <= 2


def _pixel_size(name: str, attrs: list[tuple[str, str | None]]) -> int | None:
    for key, value in attrs:
        if key == name and value:
            digits = "".join(ch for ch in value if ch.isdigit())
            if digits:
                return int(digits)
    return None


class _Sanitizer(HTMLParser):
    """Rebuilds a fragment out of allowlisted tags, attributes and text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        # Open allowlisted tags, so end tags only close what this parser opened
        # and malformed mail cannot inject ``</td>`` it never opened.
        self.open: list[str] = []
        # Depth inside a drop-with-content tag, counting nested such tags.
        self.dropping = 0

    # -- tags ----------------------------------------------------------------

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.dropping:
            if tag in _DROP_WITH_CONTENT:
                self.dropping += 1
            return
        if tag in _DROP_TAGS_ONLY:
            return  # tag only; nothing to hide and no end tag to expect
        if tag in _DROP_WITH_CONTENT:
            self.dropping += 1
            return
        if tag not in _ALLOWED:
            return  # unknown tag: drop the tag, keep any text inside it
        if tag == "img":
            src = next((value for key, value in attrs if key == "src"), None)
            if src is None or not _safe_url(src, _IMAGE_URL_SCHEMES):
                return  # no src, or not an http(s) image: the tag goes too
            if _tracking_pixel(attrs):
                return
        self.out.append(f"<{tag}{self._attrs(tag, attrs)}>")
        if tag not in _VOID_ELEMENTS:
            self.open.append(tag)

    def handle_endtag(self, tag: str) -> None:
        if self.dropping:
            if tag in _DROP_WITH_CONTENT:
                self.dropping -= 1
            return
        if tag in self.open:
            # Close intermediate open tags first, so the fragment stays
            # well formed even when the original markup did not.
            while self.open:
                popped = self.open.pop()
                if popped not in _VOID_ELEMENTS:
                    self.out.append(f"</{popped}>")
                if popped == tag:
                    break

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag not in _VOID_ELEMENTS and not self.dropping:
            self.handle_endtag(tag)

    def handle_data(self, data: str) -> None:
        if not self.dropping and data:
            self.out.append(html.escape(data, quote=False))

    def handle_comment(self, data: str) -> None:
        return  # comments hide conditional payloads; none are kept

    # -- attributes ----------------------------------------------------------

    def _attrs(self, tag: str, attrs: list[tuple[str, str | None]]) -> str:
        allowed = _ALLOWED[tag]
        kept: list[str] = []
        kept_keys: set[str] = set()
        for key, value in attrs:
            if key not in allowed or value is None:
                continue  # style and on* handlers are never in the allowlist
            if key == "href":
                value = _safe_url(value)
                if value is None:
                    continue
            if key == "src" and not _safe_url(value, _IMAGE_URL_SCHEMES):
                continue  # a mailto:, data: or relative src is never an image
            kept.append(f'{key}="{html.escape(value, quote=True)}"')
            kept_keys.add(key)
        if tag == "a" and "href" in kept_keys:
            kept.append('rel="noopener noreferrer"')
        return f" {' '.join(kept)}" if kept else ""


class _TextExtractor(HTMLParser):
    """Plain text view of an email body, for the no-HTML fallback and snippets."""

    # Only true block elements wrap lines; inline tags (b, i, a, span...)
    # must not split a sentence across lines.
    _BLOCKS = frozenset(
        [
            "blockquote",
            "br",
            "center",
            "div",
            "h1",
            "h2",
            "h3",
            "h4",
            "h5",
            "h6",
            "hr",
            "li",
            "ol",
            "p",
            "pre",
            "table",
            "tbody",
            "td",
            "tfoot",
            "th",
            "thead",
            "tr",
            "ul",
        ]
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.dropping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.dropping:
            if tag in _DROP_WITH_CONTENT:
                self.dropping += 1
            return
        if tag in _DROP_TAGS_ONLY:
            return
        if tag in _DROP_WITH_CONTENT:
            self.dropping += 1
            return
        if tag in ("br", "hr") or tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if self.dropping:
            if tag in _DROP_WITH_CONTENT:
                self.dropping -= 1
            return
        if tag in self._BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.dropping and data:
            self.parts.append(data)


def sanitize_html(raw: str) -> str:
    """The body a browser may safely render: allowlisted tags and text only."""
    if not raw:
        return ""
    parser = _Sanitizer()
    with contextlib.suppress(Exception):
        parser.feed(raw)
        parser.close()
        # Tags the mail left open are closed here, innermost first, so the
        # fragment is well formed: "<p><b>hello" renders as
        # "<p><b>hello</b></p>" instead of swallowing what follows it.
        for tag in reversed(parser.open):
            if tag not in _VOID_ELEMENTS:
                parser.out.append(f"</{tag}>")
    return "".join(parser.out).strip()


def html_to_text(raw: str) -> str:
    """Readable plain text for the text view and the list snippet."""
    if not raw:
        return ""
    parser = _TextExtractor()
    with contextlib.suppress(Exception):
        parser.feed(raw)
        parser.close()
    lines = [line.strip() for line in "".join(parser.parts).splitlines()]
    text = "\n".join(line for line in lines if line)
    # Collapse a long run of blank lines left by nested block tags.
    while "\n\n\n" in text:
        text = text.replace("\n\n\n", "\n\n")
    return text.strip()
