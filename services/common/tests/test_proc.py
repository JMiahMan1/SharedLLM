import os
import time

from services.common.proc import run_process


def _still_running(pid: int) -> bool:
    """True when the pid exists AND is not a zombie corpse.

    ``os.kill(pid, 0)`` alone is not enough: a process that was killed but not
    yet reaped still has a PID entry and accepts signal 0. The timeout kills
    the whole process group, so the child's parent (the shell) dies first and
    the child is orphaned to init -- which reaps orphans promptly on a normal
    host, but NOT in every environment (a container whose PID 1 does not reap).
    There the corpse lingers as a zombie and a plain existence check reports
    "alive" forever. ``Z`` in /proc/<pid>/stat is the truth: dead.
    """
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    try:
        # stat format: pid (comm) state ... -- comm may contain spaces and
        # parens, so split after the LAST ')'.
        with open(f"/proc/{pid}/stat", encoding="ascii") as fh:
            state = fh.read().rsplit(")", 1)[1].split()[0]
    except FileNotFoundError:
        return True  # no /proc (macOS): fall back to the existence check
    except (IndexError, OSError):
        return False  # exited between the two probes
    return state != "Z"


async def test_a_timeout_kills_the_children_too(tmp_path):
    pidfile = tmp_path / "child.pid"
    # The shell starts a child that would outlive a kill of the shell alone.
    rc, _, _ = await run_process(f"sleep 30 & echo $! > {pidfile}; wait", cwd=None, env=None, shell=True, timeout=0.5)
    assert rc is None
    child = int(pidfile.read_text())
    time.sleep(0.2)
    # The group kill must have landed: the child is gone (or at most an
    # unreaped corpse), never still running.
    assert not _still_running(child)


async def test_a_normal_command_returns_its_output():
    rc, out, err = await run_process(["sh", "-c", "echo hi; echo oops >&2; exit 3"], cwd=None, env=None, shell=False, timeout=5)
    assert (rc, out, err) == (3, "hi\n", "oops\n")
