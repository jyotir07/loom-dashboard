"""The demo generator's failure path: it must survive a bad sink, but not silently."""

from __future__ import annotations

import logging
import time

import traffic


class _BrokenSink:
    def write(self, event):
        raise RuntimeError("database is locked")


def test_write_failure_is_logged_and_generator_keeps_running(caplog):
    demo = traffic.DemoTraffic(_BrokenSink(), rate_per_sec=50)
    caplog.set_level(logging.WARNING, logger="traffic")

    demo.start()
    try:
        deadline = time.time() + 2.0
        while not caplog.records and time.time() < deadline:
            time.sleep(0.01)
        assert demo.running
    finally:
        demo.stop()

    record = caplog.records[0]
    assert record.name == "traffic"
    assert record.levelno == logging.WARNING
    assert "database is locked" in str(record.exc_info[1])
