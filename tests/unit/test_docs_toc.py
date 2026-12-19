"""The generated docs table of contents: deterministic, tracked-only, escaped, and drift-checked."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "gen_docs_toc.py"
COMMITTED_PAGE = REPO_ROOT / "docs" / "toc.html"


def load_module():
    spec = importlib.util.spec_from_file_location("gen_docs_toc", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["gen_docs_toc"] = module
    spec.loader.exec_module(module)
    return module


gen = load_module()


def git(root: Path, *args: str) -> None:
    env = {
        **os.environ,
        "GIT_AUTHOR_NAME": "Test",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test",
        "GIT_COMMITTER_EMAIL": "test@example.com",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
    }
    subprocess.run(
        ["git", "-c", "init.defaultBranch=main", *args],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    """A throwaway git repo with tracked docs, services and one ignored secret."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init")
    (root / ".gitignore").write_text(".env\n.tmp/\n", encoding="utf-8")
    (root / "docs" / "design").mkdir(parents=True)
    (root / "docs" / "INDEX.md").write_text("# The docs index\n\nBody.\n", encoding="utf-8")
    (root / "docs" / "design" / "NOHEADING.md").write_text("no heading here\n", encoding="utf-8")
    (root / "services" / "alpha").mkdir(parents=True)
    (root / "services" / "alpha" / "README.md").write_text("# Alpha service\n\nWhat it does.\n", encoding="utf-8")
    (root / "services" / "alpha" / "main.py").write_text("print('hi')\n", encoding="utf-8")
    (root / "services" / "beta").mkdir(parents=True)
    (root / "services" / "beta" / "main.py").write_text("print('beta')\n", encoding="utf-8")
    (root / "README.md").write_text("# Project\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "init")

    # Untracked and ignored files must never reach the page.
    (root / ".env").write_text("INTERNAL_SECRET=super-secret-value\n", encoding="utf-8")
    (root / ".tmp").mkdir()
    (root / ".tmp" / "scratch.md").write_text("# scratch\n", encoding="utf-8")
    (root / "docs" / "untracked.md").write_text("# Untracked doc\n", encoding="utf-8")
    (root / "services" / "alpha" / "notes.local.md").write_text("# Local note\n", encoding="utf-8")
    return root


def test_tracked_files_are_sorted_and_posix(tmp_path: Path, repo: Path):
    paths = gen.tracked_files(repo)
    assert paths == sorted(paths)
    assert "docs/INDEX.md" in paths
    assert all("\\" not in path for path in paths)


def test_only_tracked_files_are_indexed(repo: Path):
    page = gen.generate(repo, Path("docs") / "toc.html")
    assert "docs/INDEX.md" in page
    assert "services/alpha/README.md" in page
    assert "super-secret-value" not in page
    assert ".env" not in page
    assert "scratch.md" not in page
    assert "untracked.md" not in page
    assert "notes.local.md" not in page


def test_output_is_deterministic(repo: Path):
    output = Path("docs") / "toc.html"
    first = gen.generate(repo, output)
    second = gen.generate(repo, output)
    assert first == second
    # No wall clock in the page, so CI drift checks stay stable.
    assert "Generated on" not in first
    assert str(repo) not in first


def test_heading_titles_and_fallback(repo: Path):
    assert gen.heading_title(repo, "docs/INDEX.md") == "The docs index"
    assert gen.heading_title(repo, "docs/design/NOHEADING.md") == "NOHEADING.md"
    assert gen.heading_title(repo, "services/alpha/main.py") == "main.py"


def test_first_heading_skips_code_fences():
    assert gen.first_heading("```bash\n# not a title\n```\n# Real title\n") == "Real title"
    assert gen.first_heading("## Only h2\n") is None


def test_services_are_grouped_alphabetically_with_display_names(repo: Path):
    inventory = gen.build_inventory(repo, Path("docs") / "toc.html")
    names = [service.name for service in inventory.services]
    assert names == ["alpha", "beta"]
    alpha = inventory.services[0]
    assert alpha.display == "Alpha service"
    assert alpha.readme == "services/alpha/README.md"
    beta = inventory.services[1]
    # No README: a readable directory name and no broken entry link.
    assert beta.display == "Beta"
    assert beta.readme is None


def test_docs_groups_by_folder_and_uses_relative_links(repo: Path):
    inventory = gen.build_inventory(repo, Path("docs") / "toc.html")
    groups = {group.name: group for group in inventory.doc_groups}
    assert set(groups) == {"docs", "docs/design"}
    index_entry = groups["docs"].entries[0]
    assert index_entry.title == "The docs index"
    # The page lives in docs/, so links are one level up.
    assert index_entry.link == "../docs/INDEX.md"
    assert groups["docs/design"].entries[0].link == "../docs/design/NOHEADING.md"


def test_relative_links_follow_the_output_location(repo: Path):
    at_root = gen.generate(repo, Path("toc.html"))
    assert 'href="services/alpha/README.md"' in at_root
    nested = gen.generate(repo, Path("docs") / "toc.html")
    assert 'href="../services/alpha/README.md"' in nested


def test_titles_and_paths_are_html_escaped(tmp_path: Path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init")
    (root / "docs").mkdir()
    (root / "docs" / "TRICKY.md").write_text('# Call <script>alert("x")</script> & more\n', encoding="utf-8")
    git(root, "add", "-A")
    git(root, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "init")

    page = gen.generate(root, Path("docs") / "toc.html")
    assert "<script>alert" not in page
    assert "&lt;script&gt;" in page
    assert "&amp; more" in page


def test_page_is_self_contained_and_accessible(repo: Path):
    page = gen.generate(repo, Path("docs") / "toc.html")
    assert "<style>" in page and "<script>" in page
    assert "http://" not in page and "https://" not in page
    assert 'type="search"' in page
    assert 'aria-pressed="true"' in page
    assert 'for="toc-search"' in page or 'aria-label="Search' in page
    assert "@media (max-width" in page


def test_check_passes_when_current_and_fails_when_stale(repo: Path, capsys):
    output = Path("docs") / "toc.html"
    assert gen.main(["--root", str(repo), "--check"]) == 1
    assert "missing" in capsys.readouterr().err

    assert gen.main(["--root", str(repo)]) == 0
    assert gen.main(["--root", str(repo), "--check"]) == 0
    assert "up to date" in capsys.readouterr().out

    page = repo / output
    page.write_text(page.read_text(encoding="utf-8") + "<!-- hand edit -->\n", encoding="utf-8")
    assert gen.main(["--root", str(repo), "--check"]) == 1
    assert "stale" in capsys.readouterr().err


def test_check_fails_when_a_tracked_file_is_added(repo: Path):
    assert gen.main(["--root", str(repo)]) == 0
    (repo / "docs" / "EXTRA.md").write_text("# Extra\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "-c", "user.name=Test", "-c", "user.email=test@example.com", "commit", "-m", "extra")
    assert gen.main(["--root", str(repo), "--check"]) == 1


def test_committed_page_is_up_to_date():
    # The committed page must be regenerated whenever tracked files change;
    # CI runs the same check (`python scripts/gen_docs_toc.py --check`).
    current = COMMITTED_PAGE.read_text(encoding="utf-8")
    assert current == gen.generate(REPO_ROOT, Path("docs") / "toc.html")


def test_committed_page_contains_no_environment_secrets():
    page = COMMITTED_PAGE.read_text(encoding="utf-8")
    for name in ("INTERNAL_SECRET", "FERNET_KEY", "PASSWORD", "API_KEY", "TOKEN"):
        assert name not in page
    assert ".env" not in page


def test_committed_page_links_exist():
    page = COMMITTED_PAGE.read_text(encoding="utf-8")
    base = COMMITTED_PAGE.parent
    hrefs = [href for href in __import__("re").findall(r'href="([^"]+)"', page) if not href.startswith(("#", "http"))]
    assert hrefs, "the page should contain links"
    missing = [href for href in hrefs if not (base / href).resolve().exists()]
    assert missing == []
