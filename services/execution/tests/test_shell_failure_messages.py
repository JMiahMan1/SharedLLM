"""A failed shell command must name the cause, not invent a missing command.

git says "Remote branch v2.10.9 not found in upstream origin" for a bad tag.
That is not an absent binary: Raven used to read the install hint and give up
on the right tag. Only the shell's own diagnostic (or exit 127) means a command
is missing, and the headline always carries the last real stderr lines.
"""
from services.execution.handlers.workspace import (
    _shell_failure_message,
    _stderr_tail,
    dependency_install_hint,
)

GIT_ERROR = "fatal: Remote branch v2.10.9 not found in upstream origin"


def test_a_git_branch_not_found_is_not_a_missing_command():
    stderr = f"Cloning into 'app'...\n{GIT_ERROR}"

    message, hint = _shell_failure_message(128, "", stderr)

    assert hint == ""
    assert dependency_install_hint("", GIT_ERROR, 128) == ""
    assert message.startswith("Command failed with exit code 128:")
    assert GIT_ERROR in message


def test_bash_command_not_found_names_the_command():
    stderr = "bash: foo: command not found"

    message, hint = _shell_failure_message(127, "", stderr)

    assert "foo" in hint
    assert "not installed" in hint
    assert stderr in message


def test_sh_command_not_found_names_the_command():
    stderr = "sh: 1: foo: not found"

    message, hint = _shell_failure_message(127, "", stderr)

    assert "foo" in hint
    assert stderr in message


def test_a_python_module_error_still_names_pip():
    message, hint = _shell_failure_message(1, "", "ModuleNotFoundError: No module named 'x'")

    assert "pip install x" in hint
    assert "No module named 'x'" in message


def test_free_text_mentioning_not_found_never_becomes_a_hint():
    assert dependency_install_hint("nothing found", "error: key not found in manifest", 1) == ""


def test_only_the_last_nonempty_stderr_lines_reach_the_headline():
    message, _ = _shell_failure_message(128, "", "first line\n\nsecond line\nthird line\nfourth line")

    assert "first line" not in message
    assert "second line\nthird line\nfourth line" in message
    assert _stderr_tail("a" * 500) == "a" * 300
