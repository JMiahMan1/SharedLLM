"""The shared handler ships warnings and audit lines, and never blocks."""
import logging
import threading
import time

from services.common.central_log import CentralLogHandler, install_central_logging, installed_handler, reset_for_tests


def _record(level: int, message: str, **extra) -> logging.LogRecord:
    record = logging.LogRecord("test.logger", level, __file__, 1, message, None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return record


def test_info_is_not_shipped_but_warning_and_audit_are():
    sent = []
    handler = CentralLogHandler("test", sender=sent.extend)
    handler.emit(_record(logging.INFO, "routine poll"))
    handler.emit(_record(logging.WARNING, "something failed"))
    handler.emit(_record(logging.INFO, "auth.sign_in", audit=True, audit_event="auth.sign_in",
                         audit_user="alice", audit_origin="10.0.0.5"))
    handler.flush()
    # Nothing is sent directly from emit: the queue holds the two wanted lines.
    assert sent == []
    assert handler._queue.qsize() == 2


def test_batches_are_delivered():
    delivered = []
    arrived = threading.Event()

    def sender(entries):
        delivered.extend(entries)
        arrived.set()

    handler = CentralLogHandler("test", sender=sender, batch_size=10, flush_seconds=0.02)
    handler.start()
    try:
        handler.emit(_record(logging.WARNING, "first"))
        handler.emit(_record(logging.INFO, "audit", audit=True, audit_event="user.delete"))
        assert arrived.wait(2)
    finally:
        handler.close()

    assert [entry["message"] for entry in delivered] == ["first", "audit"]
    assert delivered[0]["service"] == "test"
    assert delivered[1]["audit"] is True


def test_a_full_queue_drops_without_blocking_and_counts():
    handler = CentralLogHandler("test", sender=lambda entries: None, capacity=2)
    for index in range(5):
        handler.emit(_record(logging.WARNING, f"failure {index}"))
    assert handler.dropped == 3


def test_a_down_logging_service_drops_without_raising_or_recursing(caplog):
    def down(entries):
        raise OSError("logging is down")

    handler = CentralLogHandler("test", sender=down, flush_seconds=0.02)
    handler.start()
    try:
        with caplog.at_level(logging.DEBUG):
            handler.emit(_record(logging.ERROR, "it broke"))
            deadline = time.monotonic() + 2
            while handler.dropped == 0 and time.monotonic() < deadline:
                time.sleep(0.01)
    finally:
        handler.close()

    assert handler.dropped == 1
    # The failure is counted, not logged back through the handler.
    assert not [record for record in caplog.records if "logging is down" in record.getMessage()]


def test_install_attaches_one_handler_per_service():
    reset_for_tests()
    try:
        handler = install_central_logging("install-test", start=False)
        assert installed_handler("install-test") is handler
        again = install_central_logging("install-test", start=False)
        assert again is handler
        assert sum(1 for h in logging.getLogger().handlers if isinstance(h, CentralLogHandler)) == 1
    finally:
        reset_for_tests()
