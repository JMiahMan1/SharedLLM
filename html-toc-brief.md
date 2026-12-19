# SharedLLM: generated HTML table of contents for files and services

## Objective

Create a **generated static HTML table of contents/index** for SharedLLM's files and services, sourced from the git-tracked repository (not hand-maintained HTML). It should make services, docs, and key files easy to browse/search, and stay in sync via CI.

Baseline: SharedLLM `microservices` at `e50e0e546` (docs cleanup `f91ac2608` and markdown lint cleanup `9f6ffae4d` already integrated). Read the repo structure and existing docs first; keep changes scoped; commit locally; do not push; no local image builds/deployments.

## Design / requirements

### 1. Generator script

Add a deterministic, stdlib-only Python 3 script (e.g. `scripts/gen_docs_toc.py`) that:

- Scans **git-tracked files only** (use `git ls-files` or equivalent) so `.tmp/`, `.worktrees/`, caches, `.env*`, local/private files, node_modules, venvs, and generated build artifacts are automatically excluded.
- Accepts `--output` (default `docs/toc.html`) and `--check` mode. `--check` regenerates in memory / temp and exits non-zero with a clear diff message if the checked-in `docs/toc.html` is missing or stale. No current timestamps or volatile ordering in output (deterministic sorted output).
- Builds a self-contained page (inline CSS/JS, no external CDN dependency, works offline from the repo):
  - Header: title, short description, counts, search box, category/type filter.
  - **Services** section: each `services/<name>/` with display name (from README heading if available), link to its README/index, and a collapsible listing of its tracked docs/files. Include services even if no README, using a readable directory name.
  - **Documentation** section: all tracked `docs/**/*.md` grouped by folder/category (root docs, design, audit, ADR, etc.), title taken from the first Markdown heading (fallback filename), relative link and path shown.
  - **Repository files** section for important root/tracked files (`README.md`, `CONTRIBUTING.md`, key docs/config/scripts), or a compact all-file tree grouped by top-level directory if feasible without huge/noisy output.
  - Client-side search across titles, paths, and service names; category filters; collapsed service/directory groups; mobile-friendly layout; accessible labels/keyboard-friendly controls.
  - All titles/paths/descriptions HTML-escaped; never embed file contents, secrets, `.env` contents, or personal data. Only relative links that work from `docs/toc.html`.
  - Deterministic output sorted predictably (services alphabetically, docs by path, files by path).
- Keep generator logic importable/testable (functions for inventory, grouping, HTML rendering).

### 2. Generated output and links

- Generate and commit **`docs/toc.html`** from the current baseline.
- Add a clear link/reference to the generated HTML TOC from `docs/INDEX.md` and the repo `README.md` (e.g. "Browse the generated file/service table of contents: `docs/toc.html`").
- Document the generated file/script in `docs/SCRIPTS.md` (or appropriate docs) including "do not edit generated HTML by hand; run `python scripts/gen_docs_toc.py`".
- Do not touch/rewrite the existing curated docs content beyond adding the TOC link where appropriate.

### 3. Tests and CI

- Add unit tests (e.g. `tests/unit/test_docs_toc.py`) covering: deterministic output, tracked-only exclusion behavior (ignored/untracked/temp paths not included), heading title extraction/fallback, HTML escaping, service grouping, relative links, `--check` passes when current and fails when stale/modified, and no secret/environment values embedded.
- Run the generator and verify `python scripts/gen_docs_toc.py --check` passes.
- Update `.github/workflows/DOCUMENTATION.yml` so Documentation Check:
  - runs the generator drift check (`python scripts/gen_docs_toc.py --check`), and
  - fixes its Markdown lint glob so it actually lints all project docs (e.g. quote the glob for recursive markdownlint expansion and include `services/*/README.md` as well as `docs/**/*.md` and `README.md`). All tracked Markdown files already pass `markdownlint --config .markdownlint.json`; preserve that and do not weaken checks. Keep `doc_validator.sh` behavior intact (or note any pre-existing limitation rather than silently breaking it).
- Run relevant tests: new TOC tests, docs endpoint tests, markdownlint on all tracked `.md` files, and any script/doc tests; run ruff if Python changes are in scope; `bash scripts/check_no_dashes.sh` if present. Report exact commands/results.

## Constraints

- No secrets, credentials, real personal/household data, or `.env` contents in the generated page, tests, or logs.
- Keep edits inside the assigned worktree; do not modify other worktrees or deployment scripts; no local image builds.
- Commit locally with a clear message; write the standard Curator JSON report including files changed, tests run, and remaining issues; do not push.
