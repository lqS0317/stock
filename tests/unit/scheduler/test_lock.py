from pathlib import Path

import pytest

from paper_observer.scheduler.lock import SchedulerLock


def test_scheduler_lock_rejects_second_process(tmp_path: Path):
    path = tmp_path / "scheduler.lock"

    with SchedulerLock(path):
        with pytest.raises(RuntimeError, match="already running"):
            with SchedulerLock(path):
                pass

    with SchedulerLock(path):
        pass
