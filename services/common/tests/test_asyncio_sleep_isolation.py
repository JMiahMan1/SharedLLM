"""Guard: a test must never replace ``asyncio.sleep`` for the whole program.

``monkeypatch.setattr(module.asyncio, "sleep", fake)`` mutates the one shared
``asyncio`` module, so the fake also runs in every other module and library —
including helper threads in CI, whose calls burn the fake's count and make an
unrelated test fail at random. Patch the module under test's ``asyncio``
instead (``services/common/tests/asyncio_stub.py``).
"""

import os
import re

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

# The two shapes that mutate the single shared asyncio module. ``setattr`` on a
# module ATTRIBUTE (the fixed form) does not match because it sets "asyncio",
# not "sleep".
_WHOLE_PROGRAM_PATTERNS = (
    # monkeypatch.setattr(<anything>.asyncio, "sleep", fake) / setattr(asyncio, ...)
    re.compile(r"""setattr\(\s*[\w.]*\basyncio\s*,\s*["']sleep["']"""),
    # patch("asyncio.sleep"), patch("<module>.asyncio.sleep")
    re.compile(r"""patch\(\s*["'][\w.]*\basyncio\.sleep["']"""),
    # patch.object(asyncio, "sleep") / patch.object(<module>.asyncio, "sleep")
    re.compile(r"""patch\.object\(\s*[\w.]*\basyncio\s*,\s*["']sleep["']"""),
)

# Files whose whole point is this check, or that are fixed on another branch.
_ALLOWED = {
    os.path.join("services", "common", "tests", "test_asyncio_sleep_isolation.py"),
    os.path.join("services", "common", "tests", "asyncio_stub.py"),
    # Already fixed on another branch; leave it untouched here.
    os.path.join("services", "execution", "tests", "test_background_loops_log_failures.py"),
}


def find_whole_program_sleep_patches(source):
    """Return the 1-based line numbers of whole-program asyncio.sleep patches."""
    hits = []
    for lineno, line in enumerate(source.splitlines(), start=1):
        if line.lstrip().startswith("#"):
            continue
        if any(pattern.search(line) for pattern in _WHOLE_PROGRAM_PATTERNS):
            hits.append(lineno)
    return hits


def _test_files():
    for root_dir in ("tests", "services", "tools"):
        for base, dirs, files in os.walk(os.path.join(_REPO_ROOT, root_dir)):
            dirs[:] = [d for d in dirs if d not in {".git", "node_modules", "__pycache__"}]
            for name in files:
                if not (name.startswith("test_") or name.endswith("_test.py")):
                    continue
                if not name.endswith(".py"):
                    continue
                path = os.path.join(base, name)
                rel = os.path.relpath(path, _REPO_ROOT)
                if rel in _ALLOWED:
                    continue
                yield rel, path


def test_scanner_flags_whole_program_sleep_patch():
    """Positive control: the check really does catch the leaking shape."""
    bad = 'monkeypatch.setattr(exec_main.asyncio, "sleep", fake)\n'
    assert find_whole_program_sleep_patches(bad) == [1]
    assert find_whole_program_sleep_patches('patch("asyncio.sleep", AsyncMock())\n') == [1]
    assert find_whole_program_sleep_patches('patch("services.execution.main.asyncio.sleep")\n') == [1]
    # The fixed shape and an unrelated patch are not flagged.
    good = (
        'monkeypatch.setattr(exec_main, "asyncio", SimpleNamespace(**{**vars(asyncio), "sleep": fake}))\n'
        'patch("services.execution.main.httpx")\n'
    )
    assert find_whole_program_sleep_patches(good) == []


def test_no_test_replaces_whole_program_asyncio_sleep():
    offenders = []
    for rel, path in _test_files():
        with open(path, encoding="utf-8") as handle:
            source = handle.read()
        for lineno in find_whole_program_sleep_patches(source):
            offenders.append(f"{rel}:{lineno} replaces asyncio.sleep for the whole program")
    if offenders:
        pytest.fail(
            "Patch the module's own asyncio via "
            "services/common/tests/asyncio_stub.py instead of the shared asyncio module:\n"
            + "\n".join(offenders)
        )
