"""Test helper: give ONE module a fake ``asyncio.sleep`` instead of the program's.

Why: ``monkeypatch.setattr(module.asyncio, "sleep", fake)`` patches the single
``asyncio`` module object that the whole program shares, so every library in the
process (including helper threads in CI) silently gets the fake; when one of
those threads calls it, the fake's count is used up and an unrelated test fails
at random. Handing the module under test its own ``asyncio`` namespace keeps the
fake where the test put it.

Usage::

    from services.common.tests.asyncio_stub import stub_sleep

    stub_sleep(monkeypatch, exec_main, fake_sleep)

A test that depends on the fake reaching a second module names that module too,
so the reach is explicit::

    stub_sleep(monkeypatch, exec_main, fake_sleep, announce_helpers)
"""

import asyncio
from types import SimpleNamespace


def module_asyncio_with_sleep(fake):
    """Return an ``asyncio`` lookalike whose ``sleep`` is ``fake``."""
    return SimpleNamespace(**{**vars(asyncio), "sleep": fake})


def stub_sleep(monkeypatch, module, fake, *also):
    """Set ``module.asyncio`` (and every module in ``also``) to a private asyncio with ``fake`` sleep."""
    for target in (module, *also):
        monkeypatch.setattr(target, "asyncio", module_asyncio_with_sleep(fake))
