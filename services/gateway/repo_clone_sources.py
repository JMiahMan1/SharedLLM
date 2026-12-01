"""Repository-clone source tracking for citation validation.

A mission may shell out to ``git clone https://github.com/<org>/<repo> [dir]``
inside the workspace and then read files under the cloned directory.  Those
reads are already recorded as workspace-read sources keyed by workspace path.
This module makes citations of the repository itself validate against what was
actually fetched:

1. ``parse_git_clone`` recognises clone commands (pure, mission-agnostic);
2. ``register_clone_source`` records the clone URL (with and without a trailing
   ``.git``, plus its ssh spelling) as a fetched source, so citing
   ``https://github.com/<org>/<repo>`` is no longer "never fetched";
3. ``remap_read_paths_after_clone`` aliases GitHub blob/raw URL forms of every
   file the mission read under the clone directory back to the workspace-read
   source holding its read window, so ``.../blob/<ref>/<path>#L<n>`` citations
   validate exactly like the underlying read (line numbers must fall inside
   lines actually shown);

Repositories were never cloned stay unfetched: when no clone was recorded, no
URL is accepted for that repo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from urllib.parse import urlsplit, urlunsplit

from . import citations

_SSH_URL_RE = re.compile(r"^git@([^:/]+):([^/]+/.+?)(?:\.git)?/?$")
_VALUE_FLAGS = frozenset({
    "-b", "-c", "-o", "-u",
    "--branch", "--depth", "--config", "--origin", "--reference",
    "--separate-git-dir", "--template", "--shallow-since", "--shallow-exclude",
    "--jobs", "--upload-pack",
})
_BOOL_FLAGS = frozenset({
    "--single-branch", "--no-single-branch", "--mirror", "--bare", "--lfs",
    "--progress", "--verbose", "--quiet", "--local", "--no-hardlinks",
    "--shared", "--dissociate", "--recurse-submodules", "--no-tags",
    "--filter", "--sparse", "--force", "-f", "--recurse", "-n", "--dry-run",
})


def normalize_repo_url(raw: str) -> str | None:
    """Normalize a git URL to the canonical ``https`` repo URL (no ``.git``).

    Accepts https(s), ssh (``git@host:path``) and bare ``host/path`` spellings.
    Returns ``None`` when *raw* does not look like a repository URL.
    """
    url = re.sub(r"\s+", "", str(raw or "")).strip().strip("'\"")
    if not url:
        return None
    ssh = _SSH_URL_RE.match(url)
    if ssh:
        host, path = ssh.group(1).lower(), ssh.group(2)
        url = f"https://{host}/{path}"
    # ``gh repo clone owner/repo`` shorthand -> canonical https GitHub URL.
    lowered = url.strip().strip("/").lower()
    if "://" not in lowered and "@" not in lowered and "/" in lowered:
        base = lowered
        if base.startswith("github.com/"):
            base = base[len("github.com/"):]
        base = base.strip("/")
        if base and "/" in base:
            url = f"https://github.com/{base}"
    parsed = urlsplit(url)
    if not parsed.scheme:
        parsed = urlsplit(f"https://{url}")
    host = (parsed.netloc or "").lower()
    path = (parsed.path or "").strip()
    if not host or not path or " " in url:
        return None
    # Drop a trailing ".git" (one or more slashes around it).
    path = re.sub(r"(.+?)(?:\.git)+/?$", r"\1", path, flags=re.IGNORECASE)
    path = path.strip("/")
    if not path:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https", "git", "ssh"):
        return None
    return urlunsplit((scheme, host, path, "", ""))


def _github_target(url: str) -> tuple[str, str] | None:
    """Return ``(owner, repo)`` when *url* points at github.com."""
    normalized = normalize_repo_url(url or "")
    parsed = urlsplit(normalized or "")
    if parsed.netloc not in ("github.com", "www.github.com"):
        return None
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) < 2:
        return None
    return parts[0], parts[1]


@dataclass(frozen=True)
class CloneRecord:
    """One repository cloned into the workspace by a shell command."""

    url: str  # normalized repo URL (https, no trailing .git)
    target_dir: str | None  # workspace-relative clone destination, if known
    ref: str | None  # checked-out branch/tag after the clone (None = default)

    @property
    def owner(self) -> str:
        return (_github_target(self.url) or ("", ""))[0]

    @property
    def repo(self) -> str:
        return (_github_target(self.url) or ("", ""))[1]


def _tokens(command: object) -> list[str]:
    if isinstance(command, str):
        return re.sub(r"\s+", " ", command.strip()).split(" ")
    if isinstance(command, (list, tuple)):
        return [str(t).strip() for t in command if str(t).strip()]
    return []


def _command_segments(command: object) -> list[str]:
    """Split a shell command into simple segments (``&&``, ``||``, ``;``, pipes)."""
    if isinstance(command, str):
        parts = re.split(r"&&|\|\||[;\n|]", command)
        return [" ".join(part.split()) for part in parts if part.strip()]
    if isinstance(command, (list, tuple)):
        joined = " ".join(str(part) for part in command if str(part).strip())
        return [joined] if joined else []
    return []


def parse_git_clone(command: object) -> CloneRecord | None:
    """Extract the clone record from a ``git clone ...`` command segment.

    recognises ``git clone`` and ``gh repo clone`` (the workspace *is* already
    a git repo: an add/clone with an explicit target directory is the local
    convention).  Returns ``None`` for anything that is not a clone.
    """
    for segment in _command_segments(command):
        record = _parse_clone_segment(segment)
        if record is not None:
            return record
    return None


def _parse_clone_segment(command: str) -> CloneRecord | None:
    tokens = _tokens(command)
    if not tokens:
        return None
    # Skip a leading env/flags prefix such as "env GIT_TERMINAL_PROMPT=0 git".
    clone_at = None
    for index, tok in enumerate(tokens):
        if tok in ("clone",):
            clone_at = index
            break
    if clone_at is None:
        return None
    # "gh repo clone" allowed; anything else (e.g. "git remote add ... clone")
    # still works since the option walker skips flags.
    args = tokens[clone_at + 1:]
    target_dir: str | None = None
    ref: str | None = None
    bare: list[str] = []
    index = 0
    while index < len(args):
        tok = args[index]
        if tok in _BOOL_FLAGS:
            index += 1
            continue
        if tok in _VALUE_FLAGS:
            index += 2
            continue
        if tok in ("--single-branch",):
            index += 1
            continue
        if tok.startswith("-") and tok not in ("--",):
            # Unknown joint forms like "-bmain" handled below; otherwise skip
            # bare flag tokens defensively.
            index += 1
            continue
        bare.append(tok)
        index += 1

    # recovery for joint short options such as "-bmain" / "-bv1.0"
    joint_refs = [t[len("-b"):] for t in args if re.match(r"^-b\w", t)]
    if joint_refs:
        ref = joint_refs[0]
    if not bare:
        return None
    url = normalize_repo_url(bare[0])
    if url is None:
        return None
    if len(bare) > 1:
        target_dir = bare[-1].strip("/") or None
    branch_flags = [a for a in args if a in ("-b", "--branch")]
    if branch_flags and ref is None:
        positions = [args.index(f) for f in branch_flags]
        picked = next((args[p + 1] for p in sorted(positions) if p + 1 < len(args)), None)
        ref = picked
    if target_dir is None:
        # git's default: the repository's last path component.
        _, path = urlsplit(url).netloc, urlsplit(url).path.strip("/")
        target_dir = path.rsplit("/", 1)[-1]
    if target_dir:
        target_dir = target_dir.rstrip("/")
        if target_dir in (".", "..", ""):
            target_dir = None
    return CloneRecord(url=url, target_dir=target_dir, ref=ref)


def parse_git_checkout(command: object, cwd: str | None = None) -> tuple[str, str] | None:
    """Return ``(clone_dir, ref)`` for ``git checkout/switch <ref>`` commands.

    The directory is resolved from ``git -C <dir>``, a preceding ``cd <dir>``
    segment, or the command's ``cwd`` (returned only when a workspace path).
    """
    directory: str | None = None
    for segment in _command_segments(command):
        tokens = _tokens(segment)
        if not tokens:
            continue
        if tokens[0] == "cd" and len(tokens) > 1:
            directory = tokens[1].strip("/") or None
            continue
        git_at = next((i for i, t in enumerate(tokens) if t == "git"), None)
        if git_at is None:
            continue
        rest = tokens[git_at + 1:]
        dir_from_args: str | None = None
        if len(rest) >= 2 and rest[0] == "-C":
            dir_from_args = rest[1].strip("/") or None
            rest = rest[2:]
        if not rest or rest[0] not in ("checkout", "switch"):
            continue
        ref = next((t for t in rest[1:] if not t.startswith("-")), None)
        if not ref or ref == "-":
            continue
        target = dir_from_args or directory or (str(cwd).strip().strip("/") if cwd else None)
        if not target:
            continue
        return target.strip("/"), ref.replace("origin/", "")
    return None


def register_clone_source(
    sources: dict[str, str],
    record: CloneRecord,
    command_text: str | None = None,
    persisted: list[dict] | None = None,
) -> list[str]:
    """Record the cloned repository URL as a fetched source.

    The repository object itself (provenance README) becomes a real source
    entry under both the ``.git`` and bare spellings, so a report may cite
    ``https://github.com/<org>/<repo>`` once the mission cloned it.
    Returns the source keys registered.
    """
    if record is None or not record.url:
        return []
    dir_text = record.target_dir or "the workspace"
    ref_text = record.ref or "the repository default"
    lines = [
        "# Repository clone",
        "",
        f"- URL: {record.url}",
        f"- Cloned into workspace directory: {dir_text}",
        f"- Ref: {ref_text}",
        "- Files read from this clone are recorded as separate sources.",
    ]
    if command_text:
        lines.insert(1, "")
        lines.insert(2, f"- Command: {command_text}")
    text = "\n".join(lines) + "\n"
    keys: list[str] = []
    spellings = [record.url, f"{record.url}.git"]
    target = _github_target(record.url)
    if target is not None:
        owner, repo = target
        spellings.extend(
            [f"git@github.com:{owner}/{repo}.git", f"git@github.com:{owner}/{repo}"]
        )
    for spelling in spellings:
        key = citations.normalize_url(spelling)
        if not key or key in keys:
            continue
        citations.record_source(sources, key, text)
        keys.append(key)
        if persisted is not None:
            persisted.append({
                "source": key,
                "text": text,
                "resolved_url": key,
                "aliases": [],
                "complete": True,
                "full_chars": None,
            })
    return keys


def clone_dir_prefixes(record: CloneRecord) -> list[str]:
    """Workspace-relative directory prefixes the clone's files live under."""
    prefixes: list[str] = []
    if record.target_dir:
        prefixes.append(record.target_dir.strip("/"))
    default_dir = record.repo
    if default_dir:
        prefixes.append(default_dir)
    seen: set[str] = set()
    out: list[str] = []
    for prefix in prefixes:
        key = prefix.lower().strip("/")
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(prefix)
    return out


def _ref_candidates(record: CloneRecord) -> list[str]:
    refs: list[str] = []
    if record.ref:
        refs.append(record.ref)
    refs.extend(("HEAD", "main", "master"))
    seen: set[str] = set()
    out: list[str] = []
    for ref in refs:
        r = ref.strip()
        if r and r.lower() not in seen:
            seen.add(r.lower())
            out.append(r)
    return out


def remap_read_paths_after_clone(
    sources: dict[str, str],
    records: list[CloneRecord],
    recorded_path_keys: list[str],
    persisted: list[dict] | None = None,
) -> list[str]:
    """Alias GitHub blob/raw URLs of read clone files back to their read windows.

    ``recorded_path_keys`` holds workspace path source keys just recorded for
    this turn (as returned by ``record_workspace_shell_read`` or computed for
    ``record_workspace_file_read``).  Paths under a clone directory get URL
    aliases of the form
    ``https://github.com/<owner>/<repo>/blob/<ref>/<rel>`` (and ``/raw/`` and
    ``raw.githubusercontent.com`` forms) pointing at the underlying read.
    Returns the alias URL spellings recorded.
    """
    aliases: list[str] = []
    if not records or not recorded_path_keys:
        return aliases
    alias_by_target: dict[str, list[str]] = {}
    for record in records:
        target = _github_target(record.url)
        if target is None:
            continue
        owner, repo = target
        for prefix in clone_dir_prefixes(record):
            prefix_key = f"{prefix.lower()}/"
            for path_key in recorded_path_keys:
                clean = str(path_key or "").strip().lower()
                if not clean.startswith(prefix_key):
                    continue
                rel = clean[len(prefix_key):]
                if not rel:
                    continue
                for ref in _ref_candidates(record):
                    for spelling in (
                        f"https://github.com/{owner}/{repo}/blob/{ref}/{rel}",
                        f"https://github.com/{owner}/{repo}/raw/{ref}/{rel}",
                        f"https://raw.githubusercontent.com/{owner}/{repo}/{ref}/{rel}",
                    ):
                        key = citations.normalize_url(spelling)
                        before = sources.get(key)
                        citations.record_url_alias(sources, spelling, path_key)
                        if sources.get(key) != before:
                            alias_by_target.setdefault(path_key, []).append(spelling)
                            if key not in aliases:
                                aliases.append(key)
    # Persist alias mappings on the target read records so restarts keep them.
    if persisted is not None:
        for path_key, spellings in alias_by_target.items():
            existing = next(
                (item for item in persisted if str(item.get("source") or "") == path_key),
                None,
            )
            if existing is not None:
                existing["aliases"] = sorted(set(existing.get("aliases") or []) | set(spellings))
    return aliases


def _dir_matches(directory: str, prefixes: list[str]) -> bool:
    """True when *directory* names one of the clone's workspace directories."""
    dir_key = directory.lower().strip("/")
    if not dir_key:
        return False
    for prefix in prefixes:
        prefix_key = prefix.lower().strip("/")
        if not prefix_key:
            continue
        if dir_key == prefix_key or dir_key.endswith(f"/{prefix_key}"):
            return True
        if prefix_key.endswith(f"/{dir_key}"):
            return True
    return False


def update_clone_refs(
    records: list[CloneRecord],
    parsed: tuple[str, str] | None,
) -> list[CloneRecord]:
    """Point the clone record whose directory matched at a newly checked-out ref."""
    if not parsed:
        return records
    directory, ref = parsed
    updated = list(records)
    for index, record in enumerate(updated):
        if _dir_matches(directory, clone_dir_prefixes(record)):
            updated[index] = replace(record, ref=ref.rstrip())
            break
    return updated
