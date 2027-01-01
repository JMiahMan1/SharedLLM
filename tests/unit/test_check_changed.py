import json
import os
import re
import shutil
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "check_changed.sh"


def run(cmd, *, cwd, env=None):
    return subprocess.run(
        cmd,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
    )


def test_clean_file_passes(tmp_path):
    init_ruff_repo(tmp_path)
    clean = tmp_path / "clean.py"
    clean.write_text("def greet(name: str) -> str:\n    return f'hello {name}'\n")
    result = run(["bash", str(SCRIPT), "ruff", "clean.py"], cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_file_with_error_fails(tmp_path):
    init_ruff_repo(tmp_path)
    bad = tmp_path / "bad.py"
    bad.write_text("def broken(\n")
    result = run(["bash", str(SCRIPT), "ruff", "bad.py"], cwd=tmp_path)
    assert result.returncode != 0


def test_missing_tool_fails(tmp_path):
    init_ruff_repo(tmp_path)
    clean = tmp_path / "clean.py"
    clean.write_text("x = 1\n")
    bash_path = shutil.which("bash")
    git_path = shutil.which("git")
    python3_path = shutil.which("python3")
    assert bash_path and git_path and python3_path
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, src in [("bash", bash_path), ("git", git_path), ("python3", python3_path)]:
        (bin_dir / name).symlink_to(src)
    env = {"PATH": str(bin_dir), "HOME": os.environ.get("HOME", "")}
    result = run(["bash", str(SCRIPT), "ruff", "clean.py"], cwd=tmp_path, env=env)
    assert result.returncode != 0


def test_path_with_space_works(tmp_path):
    init_ruff_repo(tmp_path)
    spaced = tmp_path / "my file.py"
    spaced.write_text("value = 42\n")
    result = run(["bash", str(SCRIPT), "ruff", "my file.py"], cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def curator_glob_to_re(pattern: str) -> re.Pattern[str]:
    # Curator glob: **/ = any folders, * = anything but a slash, every other char literal.
    i = 0
    out = "^"
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:[^/]+/)*"
            i += 3
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    out += "$"
    return re.compile(out)


def curator_match(pattern: str, path: str) -> bool:
    return curator_glob_to_re(pattern).match(path) is not None


def test_checks_json_globs_match_expected_files():
    checks = json.loads((REPO_ROOT / ".curator/checks.json").read_text())
    by_name = {c["name"]: c for c in checks["checks"]}

    def matches(check_name, path):
        check = by_name[check_name]
        return any(curator_match(glob, path) for glob in check["when_changed"])

    for name in ("ui-eslint", "ui-tsc"):
        assert matches(name, "services/ui/src/a/B.tsx")
        assert matches(name, "services/ui/e2e/x.spec.ts")
        assert not matches(name, "services/gateway/main.py")

    assert matches("python-ruff", "services/gateway/main.py")
    assert not matches("python-ruff", "services/ui/src/a/B.tsx")

    assert matches("docs-toc", "docs/FEATURE_MAP.md")
    assert matches("docs-toc", "docs/design/plan.md")
    assert matches("docs-toc", "README.md")
    assert not matches("docs-toc", "scripts/check_changed.sh")

    docs_toc_spec = by_name["docs-toc"]["changed_specs"]
    assert curator_match(docs_toc_spec, "docs/FEATURE_MAP.md")
    assert curator_match(docs_toc_spec, "README.md")

    assert matches("json-syntax", "services/gateway/package.json")
    assert matches("json-syntax", ".curator/checks.json")
    assert not matches("json-syntax", "services/gateway/main.py")
    assert curator_match(by_name["json-syntax"]["changed_specs"], "config/settings.json")

    assert matches("toml-syntax", "pyproject.toml")
    assert matches("toml-syntax", "services/gateway/pyproject.toml")
    assert not matches("toml-syntax", "services/gateway/main.py")
    assert curator_match(by_name["toml-syntax"]["changed_specs"], "pyproject.toml")

    assert matches("shell-syntax", "scripts/check_changed.sh")
    assert matches("shell-syntax", "docker/start.sh")
    assert not matches("shell-syntax", "services/gateway/main.py")
    assert curator_match(by_name["shell-syntax"]["changed_specs"], "scripts/check_changed.sh")

    assert matches("text-chars", "services/ui/src/a/B.tsx")
    assert matches("text-chars", "services/ui/e2e/x.spec.ts")
    assert matches("text-chars", "services/gateway/main.py")

    for name in ("ui-eslint", "ui-tsc"):
        spec = by_name[name]["changed_specs"]
        assert curator_match(spec, "services/ui/src/a/B.tsx")
        assert curator_match(spec, "services/ui/e2e/x.spec.ts")
        assert curator_match(spec, "services/ui/src/foo.ts")
    assert curator_match(by_name["python-ruff"]["changed_specs"], "services/gateway/main.py")


def test_changed_browser_tests_are_run():
    checks = json.loads((REPO_ROOT / ".curator/checks.json").read_text())
    check = next(c for c in checks["checks"] if c["name"] == "ui-browser")
    assert "browser" in check["run"] and "{changed_specs}" in check["run"]
    for key in (check["when_changed"][0], check["changed_specs"]):
        assert curator_match(key, "services/ui/e2e/layout/x.spec.ts")
        assert curator_match(key, "services/ui/e2e/x.spec.ts")
        assert not curator_match(key, "services/ui/e2e/fixtures/homeMocks.ts")


def browser_check(tmp_path, *, listed="Total: 3 tests in 1 file", ran="  3 passed (2.0s)", code=0, spec="e2e/a.spec.ts"):
    """The script in a small copy of the folders, with a stand-in for npx that answers as Playwright does."""
    ui = tmp_path / "services" / "ui"
    (ui / "node_modules").mkdir(parents=True)
    (ui / "e2e").mkdir()
    (ui / "e2e" / "a.spec.ts").write_text("")
    (tmp_path / "scripts").mkdir()
    shutil.copy(SCRIPT, tmp_path / "scripts")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    npx = bin_dir / "npx"
    npx.write_text(f'''#!/bin/bash
echo "$@" >> "{tmp_path}/asked"
case "$*" in *--list*) echo "{listed}"; exit 0;; esac
echo "{ran}"; exit {code}
''')
    npx.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}
    result = run(["bash", "scripts/check_changed.sh", "browser", f"services/ui/{spec}"], cwd=tmp_path, env=env)
    asked = tmp_path / "asked"
    return result, asked.read_text() if asked.exists() else ""


def test_browser_tests_that_pass(tmp_path):
    result, asked = browser_check(tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "/e2e/a\\.spec\\.ts$" in asked and "hermetic-mobile" in asked and "hermetic-desktop" in asked


def test_browser_tests_that_fail_or_check_nothing(tmp_path):
    result, _ = browser_check(tmp_path / "fails", ran="  1 failed", code=1)
    assert result.returncode == 1 and "browser tests failed" in result.stdout
    result, _ = browser_check(tmp_path / "skips", ran="  3 skipped")
    assert result.returncode == 1 and "nothing was checked" in result.stdout


def test_browser_check_leaves_out_other_and_removed_files(tmp_path):
    result, asked = browser_check(tmp_path / "live", listed="Total: 0 tests in 0 files", ran="", code=1)
    assert result.returncode == 0 and asked.count("\n") == 1
    result, asked = browser_check(tmp_path / "gone", spec="e2e/removed.spec.ts")
    assert result.returncode == 0 and not asked


def git(cwd, *args):
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


def init_ruff_repo(tmp_path):
    git(tmp_path, "init")
    git(tmp_path, "config", "user.email", "t@example.com")
    git(tmp_path, "config", "user.name", "t")
    (tmp_path / "base.py").write_text("x = 1\n")
    git(tmp_path, "add", "base.py")
    git(tmp_path, "commit", "-m", "base")
    git(tmp_path, "update-ref", "refs/remotes/origin/microservices", "HEAD")


def test_ruff_old_error_alone_passes(tmp_path):
    init_ruff_repo(tmp_path)
    bad = tmp_path / "bad.py"
    bad.write_text("import os\n")
    git(tmp_path, "add", "bad.py")
    git(tmp_path, "commit", "-m", "add bad")
    git(tmp_path, "update-ref", "refs/remotes/origin/microservices", "HEAD")
    bad.write_text("import os\n# changed comment\n")
    result = run(["bash", str(SCRIPT), "ruff", "bad.py"], cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_ruff_added_error_fails(tmp_path):
    init_ruff_repo(tmp_path)
    bad = tmp_path / "bad.py"
    bad.write_text("import os\n")
    git(tmp_path, "add", "bad.py")
    git(tmp_path, "commit", "-m", "add bad")
    git(tmp_path, "update-ref", "refs/remotes/origin/microservices", "HEAD")
    bad.write_text("import os\nimport sys\n")
    result = run(["bash", str(SCRIPT), "ruff", "bad.py"], cwd=tmp_path)
    assert result.returncode != 0
    assert "added by this change" in result.stderr


def test_ruff_new_file_with_error_fails(tmp_path):
    init_ruff_repo(tmp_path)
    newf = tmp_path / "new.py"
    newf.write_text("import os\n")
    result = run(["bash", str(SCRIPT), "ruff", "new.py"], cwd=tmp_path)
    assert result.returncode != 0
    assert "new file must be clean" in result.stderr


def test_ruff_missing_base_fails(tmp_path):
    git(tmp_path, "init")
    git(tmp_path, "config", "user.email", "t@example.com")
    git(tmp_path, "config", "user.name", "t")
    (tmp_path / "f.py").write_text("x = 1\n")
    git(tmp_path, "add", "f.py")
    git(tmp_path, "commit", "-m", "base")
    result = run(["bash", str(SCRIPT), "ruff", "f.py"], cwd=tmp_path)
    assert result.returncode != 0
    assert "cannot determine merge base" in result.stderr

def test_json_syntax_valid_passes(tmp_path):
    good = tmp_path / "ok.json"
    good.write_text('{"a": 1, "b": [true, null]}\n')
    result = run(["bash", str(SCRIPT), "json", "ok.json"], cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_json_syntax_invalid_fails(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text('{"a": 1,}\n')
    result = run(["bash", str(SCRIPT), "json", "bad.json"], cwd=tmp_path)
    assert result.returncode != 0
    assert "invalid JSON" in result.stderr
    assert "bad.json" in result.stderr


def test_json_syntax_skips_deleted_file(tmp_path):
    result = run(["bash", str(SCRIPT), "json", "missing.json"], cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_toml_syntax_valid_passes(tmp_path):
    good = tmp_path / "ok.toml"
    good.write_text('[tool]\nname = "demo"\n')
    result = run(["bash", str(SCRIPT), "toml", "ok.toml"], cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_toml_syntax_invalid_fails(tmp_path):
    bad = tmp_path / "bad.toml"
    bad.write_text('[tool\nname = "demo"\n')
    result = run(["bash", str(SCRIPT), "toml", "bad.toml"], cwd=tmp_path)
    assert result.returncode != 0
    assert "invalid TOML" in result.stderr
    assert "bad.toml" in result.stderr


def test_sh_syntax_valid_passes(tmp_path):
    good = tmp_path / "ok.sh"
    good.write_text('#!/usr/bin/env bash\nset -euo pipefail\necho hi\n')
    result = run(["bash", str(SCRIPT), "sh-syntax", "ok.sh"], cwd=tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


def test_sh_syntax_invalid_fails(tmp_path):
    bad = tmp_path / "bad.sh"
    bad.write_text('#!/usr/bin/env bash\nif [ 1 -eq 1 ]; then\n  echo hi\n')
    result = run(["bash", str(SCRIPT), "sh-syntax", "bad.sh"], cwd=tmp_path)
    assert result.returncode != 0
    assert "bad.sh" in result.stderr
