"""A failed test leaves a note on the GitHub check, so Curator can say what to repair."""
from types import SimpleNamespace

import conftest


def test_the_note_names_the_file_the_line_and_the_reason_on_one_line():
    report = SimpleNamespace(nodeid="tests/unit/test_a.py::test_b[1,2]", location=("tests/unit/test_a.py", 6, "test_b"),
                             longrepr=SimpleNamespace(reprcrash=SimpleNamespace(message="AssertionError: 50% is\nnot enough")))
    assert conftest._github_note(report) == (
        "::error file=tests/unit/test_a.py,line=7::tests/unit/test_a.py::test_b[1,2]%0AAssertionError: 50%25 is%0Anot enough")


def test_a_failure_without_a_crash_line_says_what_it_has():
    report = SimpleNamespace(nodeid="tests/x.py", location=("tests/x.py", None, ""), longrepr="cannot import")
    assert conftest._github_note(report).endswith("line=1::tests/x.py%0Acannot import")
