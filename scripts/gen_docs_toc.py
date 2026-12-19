#!/usr/bin/env python3
"""Generate docs/toc.html: a static, offline table of contents for the repository.

The page is built from **git-tracked paths only**, so untracked, ignored and
local/private files (`.env*`, `.tmp/`, worktrees, caches, build output) can
never leak into it. Output is deterministic: no timestamps and no volatile
ordering, so `--check` can fail CI when the committed page drifts.

Usage:
    python scripts/gen_docs_toc.py                     # write docs/toc.html
    python scripts/gen_docs_toc.py --output out.html   # write elsewhere
    python scripts/gen_docs_toc.py --check             # exit 1 if missing/stale

Never edit `docs/toc.html` by hand; run the generator instead.
"""

from __future__ import annotations

import argparse
import difflib
import html
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_OUTPUT = "docs/toc.html"

#: Non-Markdown files worth listing per service. The point is a browsable
#: index, not a mirror of every source file (services/ui alone has thousands
#: of tracked assets).
KEY_BASENAMES = {
    "dockerfile",
    "docker-compose.yml",
    "eslint.config.js",
    "index.html",
    "main.py",
    "package.json",
    "playwright.config.ts",
    "pyproject.toml",
    "requirements.txt",
    "tailwind.config.js",
    "tsconfig.json",
    "vite.config.ts",
}

#: Extensions listed in the "Repository files" section (outside docs/services).
ROOT_EXTS = {
    ".md",
    ".py",
    ".sh",
    ".yml",
    ".yaml",
    ".json",
    ".toml",
    ".ini",
    ".cfg",
    ".txt",
    ".html",
    ".js",
    ".ts",
    ".conf",
}

#: Files without an extension that are still worth listing.
ROOT_BASENAMES = {"caddyfile", "dockerfile", "makefile"}


@dataclass
class Entry:
    """One link in the page."""

    title: str
    path: str  # repo-relative, POSIX
    link: str  # relative to the output file
    kind: str  # "doc" | "file"


@dataclass
class Group:
    """A collapsible block: a docs folder or a top-level directory tree."""

    name: str
    summary: str
    entries: list[Entry] = field(default_factory=list)


@dataclass
class Service:
    name: str
    display: str
    readme: str | None
    entries: list[Entry] = field(default_factory=list)


@dataclass
class Inventory:
    services: list[Service]
    doc_groups: list[Group]
    file_groups: list[Group]
    total_files: int


# --------------------------------------------------------------------------
# Inventory helpers
# --------------------------------------------------------------------------


def tracked_files(root: Path) -> list[str]:
    """Return every git-tracked path in ``root`` (sorted, POSIX separators)."""
    result = subprocess.run(
        ["git", "ls-files", "-z", "--cached"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    )
    return sorted(item for item in result.stdout.split("\0") if item)


def first_heading(text: str) -> str | None:
    """Return the first Markdown ``# `` heading title, if any.

    Fenced code blocks are skipped so a shell comment inside a snippet is not
    mistaken for the document title.
    """
    fence = False
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("```") or line.startswith("~~~"):
            fence = not fence
            continue
        if fence:
            continue
        if line.startswith("# "):
            title = line[2:].strip()
            if title:
                return title
    return None


def heading_title(root: Path, relpath: str) -> str:
    """Title for a Markdown file: its first heading, else the filename.

    Only Markdown is inspected: a ``# comment`` in a Dockerfile or Python file
    is not a document title.
    """
    fallback = Path(relpath).name
    if not relpath.lower().endswith(".md"):
        return fallback
    try:
        text = (root / relpath).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return fallback
    heading = first_heading(text)
    return heading if heading else fallback


def _count(number: int, noun: str) -> str:
    """``1 file`` / ``2 files``."""
    return f"{number} {noun}" if number == 1 else f"{number} {noun}s"


ACRONYMS = {"api": "API", "dns": "DNS", "mdm": "MDM", "rag": "RAG", "ui": "UI"}


def display_name(dirname: str) -> str:
    """Readable name for a directory: ``control_plane`` -> ``Control Plane``."""
    words = dirname.replace("-", "_").split("_")
    return " ".join(ACRONYMS.get(word.lower()) or word[:1].upper() + word[1:] for word in words if word)


def relative_link(relpath: str, output: Path) -> str:
    """Link to ``relpath`` (repo-relative) that works from the generated page."""
    depth = len(output.parent.parts)
    if depth == 0:
        return relpath
    return "../" * depth + relpath


def _is_service_entry(inner: str) -> bool:
    """A service file is listed when it is Markdown or a key build/config file."""
    return inner.lower().endswith(".md") or Path(inner).name.lower() in KEY_BASENAMES


def _is_root_entry(path: str) -> bool:
    basename = Path(path).name
    if basename.lower() in ROOT_BASENAMES:
        return True
    return Path(basename).suffix.lower() in ROOT_EXTS


def build_inventory(root: Path, output: Path) -> Inventory:
    """Group tracked files into services, documentation and repository files."""
    paths = tracked_files(root)

    services: dict[str, Service] = {}
    docs: dict[str, list[str]] = {}
    roots: dict[str, list[str]] = {}

    for path in paths:
        if path.startswith("docs/"):
            if not path.lower().endswith(".md"):
                continue
            folder = Path(path[len("docs/") :]).parent.as_posix()
            docs.setdefault("docs" if folder == "." else folder, []).append(path)
            continue

        if path.startswith("services/"):
            rest = path[len("services/") :]
            if "/" not in rest:
                continue
            service_name, inner = rest.split("/", 1)
            service = services.get(service_name)
            if service is None:
                service = Service(name=service_name, display=display_name(service_name), readme=None)
                services[service_name] = service
            if not _is_service_entry(inner):
                continue
            if inner.lower() == "readme.md" and service.readme is None:
                service.readme = path
            service.entries.append(Entry(title=heading_title(root, path), path=path, link=relative_link(path, output), kind="file"))
            continue

        if not _is_root_entry(path):
            continue
        top = path.split("/", 1)[0] if "/" in path else "."
        roots.setdefault(top, []).append(path)

    for service in services.values():
        service.entries.sort(key=lambda entry: entry.path)
        if service.readme is None:
            # A service's own top-level Markdown can serve as its entry point;
            # nested files (handlers/README.md) describe a part, not the service.
            candidates = [
                f"services/{service.name}/README.md",
                f"services/{service.name}/{service.name}.md",
                f"services/{service.name}/INDEX.md",
            ]
            service.readme = next((entry.path for entry in service.entries if entry.path in candidates), None)
        if service.readme is not None:
            service.display = heading_title(root, service.readme) or service.display

    doc_groups = [
        Group(
            name=f"docs/{name}" if name != "docs" else "docs",
            summary=_count(len(members), "document"),
            entries=sorted(
                (Entry(title=heading_title(root, path), path=path, link=relative_link(path, output), kind="doc") for path in members),
                key=lambda entry: entry.path,
            ),
        )
        for name, members in sorted(docs.items())
    ]

    file_groups = [
        Group(
            name="Repository root" if top == "." else f"{top}/",
            summary=_count(len(members), "file"),
            entries=sorted(
                (Entry(title=Path(path).name, path=path, link=relative_link(path, output), kind="file") for path in members),
                key=lambda entry: entry.path,
            ),
        )
        for top, members in sorted(roots.items())
    ]

    return Inventory(
        services=[services[name] for name in sorted(services)],
        doc_groups=doc_groups,
        file_groups=file_groups,
        total_files=len(paths),
    )


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def esc(value: str) -> str:
    """HTML-escape any text that came from the repository."""
    return html.escape(value, quote=True)


CSS = """
:root { color-scheme: light dark; --fg: #1d1b18; --bg: #fdfcf9; --muted: #6b6459; --line: #d9d3c7; --accent: #7a4b1f; }
@media (prefers-color-scheme: dark) {
  :root { --fg: #eae6dd; --bg: #17150f; --muted: #a49b8b; --line: #3a352b; --accent: #e0b07a; }
}
* { box-sizing: border-box; }
body { margin: 0; padding: 1rem; font: 16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif; color: var(--fg); background: var(--bg); }
header, main, footer { max-width: 62rem; margin-left: auto; margin-right: auto; }
h1 { margin: 0 0 .25rem; font-size: 1.6rem; }
h2 { margin: 2rem 0 .5rem; font-size: 1.2rem; border-bottom: 1px solid var(--line); padding-bottom: .25rem; }
p.lede { margin: 0 0 .75rem; color: var(--muted); }
.counts { margin: 0 0 1rem; color: var(--muted); font-size: .9rem; }
.controls { display: flex; flex-wrap: wrap; gap: .5rem; margin-bottom: 1rem; }
.controls input[type="search"] { flex: 1 1 18rem; padding: .5rem .75rem; font: inherit; border: 1px solid var(--line); border-radius: .4rem; background: transparent; color: var(--fg); }
.visually-hidden { position: absolute; width: 1px; height: 1px; margin: -1px; padding: 0; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0; }
.filters { display: flex; flex-wrap: wrap; gap: .4rem; }
.filters button { font: inherit; font-size: .9rem; padding: .35rem .7rem; border: 1px solid var(--line); border-radius: 1rem; background: transparent; color: var(--fg); cursor: pointer; }
.filters button[aria-pressed="true"] { background: var(--accent); border-color: var(--accent); color: var(--bg); }
summary:focus-visible, button:focus-visible, input:focus-visible, a:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
details.group { border: 1px solid var(--line); border-radius: .4rem; margin: .4rem 0; padding: .25rem .6rem; }
details.group > summary { cursor: pointer; font-weight: 600; }
details.group > summary .meta { font-weight: 400; color: var(--muted); font-size: .85rem; }
ul { list-style: none; margin: .4rem 0 .6rem; padding: 0; }
li.entry { padding: .2rem 0; border-top: 1px solid var(--line); }
li.entry:first-child { border-top: 0; }
li.entry code { display: block; color: var(--muted); font-size: .8rem; overflow-wrap: anywhere; }
li.entry a { color: var(--accent); }
li.entry a.service-link { font-weight: 600; }
.empty { color: var(--muted); padding: .5rem 0; }
footer { margin-top: 2rem; color: var(--muted); font-size: .85rem; }
[hidden] { display: none !important; }
@media (max-width: 34rem) {
  body { padding: .6rem; }
}
""".strip()


JS = """
(function () {
  var search = document.getElementById("toc-search");
  var buttons = Array.prototype.slice.call(document.querySelectorAll(".filters button"));
  var sections = Array.prototype.slice.call(document.querySelectorAll("section[data-section]"));

  function entriesIn(root) {
    return Array.prototype.slice.call(root.querySelectorAll("li.entry"));
  }

  function apply() {
    var query = search.value.trim().toLowerCase();
    sections.forEach(function (section) {
      var sectionVisible = section.getAttribute("data-filtered") !== "1";
      section.hidden = !sectionVisible;
      if (!sectionVisible) { return; }
      var anyVisible = false;
      Array.prototype.slice.call(section.querySelectorAll("details.group")).forEach(function (group) {
        var shown = 0;
        entriesIn(group).forEach(function (item) {
          var match = !query || (item.getAttribute("data-search") || "").indexOf(query) !== -1;
          item.hidden = !match;
          if (match) { shown += 1; }
        });
        group.hidden = shown === 0;
        if (shown > 0) { anyVisible = true; }
        group.open = query !== "" && shown > 0;
      });
      var empty = section.querySelector(".empty");
      if (empty) { empty.hidden = anyVisible; }
    });
  }

  search.addEventListener("input", apply);

  buttons.forEach(function (button) {
    button.addEventListener("click", function () {
      var category = button.getAttribute("data-category");
      buttons.forEach(function (other) {
        other.setAttribute("aria-pressed", String(other === button));
      });
      sections.forEach(function (section) {
        var show = category === "all" || section.getAttribute("data-section") === category;
        section.setAttribute("data-filtered", show ? "0" : "1");
      });
      apply();
    });
  });
})();
""".strip()


def render_entry(entry: Entry) -> str:
    return (
        f'<li class="entry" data-search="{esc((entry.title + " " + entry.path).lower())}">'
        f'<a href="{esc(entry.link)}">{esc(entry.title)}</a>'
        f"<code>{esc(entry.path)}</code></li>"
    )


def render_group(group: Group) -> str:
    body = "".join(render_entry(entry) + "\n" for entry in group.entries)
    return (
        f'<details class="group"><summary>{esc(group.name)} '
        f'<span class="meta">({esc(group.summary)})</span></summary>\n<ul>\n{body}</ul>\n</details>\n'
    )


def render_service(service: Service, output: Path) -> str:
    if service.readme:
        lead = f'<a class="service-link" href="{esc(relative_link(service.readme, output))}">{esc(service.display)}</a>'
    else:
        lead = f'<span class="service-link">{esc(service.display)}</span>'
    body = "".join(render_entry(entry) + "\n" for entry in service.entries)
    return (
        f'<details class="group"><summary>{lead} '
        f'<span class="meta">services/{esc(service.name)} ({_count(len(service.entries), "file")})</span>'
        f"</summary>\n<ul>\n{body}</ul>\n</details>\n"
    )


def render_page(inventory: Inventory, output: Path) -> str:
    """Render the whole self-contained page (inline CSS/JS, no external assets)."""
    services_html = "".join(render_service(service, output) for service in inventory.services)
    doc_html = "".join(render_group(group) for group in inventory.doc_groups)
    file_html = "".join(render_group(group) for group in inventory.file_groups)
    doc_count = sum(len(group.entries) for group in inventory.doc_groups)
    file_count = sum(len(group.entries) for group in inventory.file_groups)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SharedLLM: services, docs and files</title>
<meta name="description" content="Generated table of contents for every tracked service, document and file in SharedLLM.">
<style>
{CSS}
</style>
</head>
<body>
<header>
<h1>SharedLLM table of contents</h1>
<p class="lede">Every git-tracked service, document and repository file, generated by
<code>scripts/gen_docs_toc.py</code>. Open it from a checkout; it needs no network.</p>
<p class="counts">{_count(len(inventory.services), "service")} &middot; {_count(doc_count, "document")} &middot;
{_count(file_count, "repository file")} &middot; {_count(inventory.total_files, "tracked path")}</p>
<div class="controls">
<label for="toc-search" class="visually-hidden">Search titles, paths and services</label>
<input id="toc-search" type="search" placeholder="Search titles, paths and services" autocomplete="off" spellcheck="false">
<div class="filters" role="group" aria-label="Filter by category">
<button type="button" data-category="all" aria-pressed="true">All</button>
<button type="button" data-category="services" aria-pressed="false">Services</button>
<button type="button" data-category="docs" aria-pressed="false">Documentation</button>
<button type="button" data-category="files" aria-pressed="false">Repository files</button>
</div>
</div>
</header>
<main>
<section data-section="services" aria-labelledby="services-heading">
<h2 id="services-heading">Services</h2>
<p class="empty" hidden>No services match.</p>
{services_html}</section>
<section data-section="docs" aria-labelledby="docs-heading">
<h2 id="docs-heading">Documentation</h2>
<p class="empty" hidden>No documents match.</p>
{doc_html}</section>
<section data-section="files" aria-labelledby="files-heading">
<h2 id="files-heading">Repository files</h2>
<p class="empty" hidden>No repository files match.</p>
{file_html}</section>
</main>
<footer>
<p>Generated from git-tracked paths only; do not edit this file by hand. Run
<code>python scripts/gen_docs_toc.py</code> after changing tracked files, then commit both.</p>
</footer>
<script>
{JS}
</script>
</body>
</html>
"""


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def generate(root: Path, output: Path) -> str:
    """Build the page text for ``root``, with links relative to ``output``."""
    inventory = build_inventory(root.resolve(), output)
    return render_page(inventory, output)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate the static docs table of contents.")
    parser.add_argument("--output", default=DEFAULT_OUTPUT, help=f"output path (default: {DEFAULT_OUTPUT})")
    parser.add_argument("--check", action="store_true", help="exit non-zero if the output is missing or stale")
    parser.add_argument("--root", default=".", help="repository root (default: current directory)")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    relative_output = Path(args.output)
    out_path = relative_output if relative_output.is_absolute() else root / relative_output
    link_output = out_path.relative_to(root) if out_path.is_relative_to(root) else relative_output

    try:
        text = generate(root, link_output)
    except subprocess.CalledProcessError as exc:  # pragma: no cover - git missing/failed
        print(f"error: could not list tracked files: {exc}", file=sys.stderr)
        return 2

    if args.check:
        if not out_path.exists():
            print(f"error: {out_path} is missing. Run: python scripts/gen_docs_toc.py", file=sys.stderr)
            return 1
        current = out_path.read_text(encoding="utf-8")
        if current != text:
            print(f"error: {out_path} is stale. Run: python scripts/gen_docs_toc.py", file=sys.stderr)
            diff = difflib.unified_diff(
                current.splitlines(),
                text.splitlines(),
                fromfile=str(out_path),
                tofile="regenerated",
                lineterm="",
                n=2,
            )
            print("\n".join(list(diff)[:60]), file=sys.stderr)
            return 1
        print(f"{out_path} is up to date")
        return 0

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    print(f"wrote {out_path} ({len(text)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
