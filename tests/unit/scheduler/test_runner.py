from unittest.mock import MagicMock

import pytest

from paper_observer.scheduler.runner import schedule_loop


def test_schedule_loop_continues_after_cycle_failure():
    config = MagicMock()
    config.poll_interval_seconds = 1
    calls = 0

    def run_cycle(_config):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary failure")

    def sleeper(_seconds):
        if calls >= 2:
            raise StopIteration

    with pytest.raises(StopIteration):
        schedule_loop(config, run_cycle=run_cycle, sleeper=sleeper)

    assert calls == 2
