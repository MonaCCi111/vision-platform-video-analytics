"""Bounded recovery of transient preview failures, without HTTP or PostgreSQL."""
from collections import Counter
from contextlib import contextmanager
import threading
from unittest.mock import Mock

import pytest
from app import checker


@pytest.fixture
def batch(monkeypatch):
    def arrange(check, current):
        connection = Mock()
        connection.execute.return_value.fetchall.return_value = current
        @contextmanager
        def connect():
            yield connection
        lock = threading.Lock()
        lock.acquire()
        monkeypatch.setattr(checker, "_run_lock", lock)
        monkeypatch.setattr(checker, "progress", {"running": True})
        monkeypatch.setattr(checker.db, "connect", connect)
        monkeypatch.setattr(checker, "check_and_save", check)
        return connection, lock
    return arrange


def test_transient_failure_recovers_after_main_queue(batch):
    calls = Counter()
    cameras = [{"id": 8}, {"id": 9}]
    def check(camera, **kwargs):
        calls[camera["id"]] += 1
        return camera["id"] == 9 or calls[camera["id"]] > 1
    _, lock = batch(check, cameras)
    assert checker._locked_run(cameras, 2, True, True) == {"ok": 2, "failed": 0}
    assert calls == Counter({8: 2, 9: 1})
    assert not checker.progress["running"] and not lock.locked()
    assert checker.progress["retry_done"] == 1


def test_permanent_failure_stops_after_one_retry(batch):
    check = Mock(return_value=False)
    batch(check, [{"id": 8}])
    assert checker._locked_run([{"id": 8}], 1, True) == {"ok": 0, "failed": 1}
    assert check.call_count == 2


def test_retry_reads_current_source_settings(batch):
    before, after = {"id": 8, "source": "old"}, {"id": 8, "source": "new"}
    check = Mock(side_effect=[False, True])
    batch(check, [after])
    checker._locked_run([before], 1, True, True)
    assert check.call_args.args[0] is after
    assert check.call_args.kwargs["force"]


def test_retries_are_sequential_after_primary_workers(batch):
    cameras = [{"id": 8}, {"id": 9}]
    calls, retry_threads = Counter(), []
    def check(camera, **kwargs):
        calls[camera["id"]] += 1
        if calls[camera["id"]] == 1:
            return False
        retry_threads.append(threading.current_thread())
        return True
    batch(check, cameras)
    assert checker._locked_run(cameras, 2, True) == {"ok": 2, "failed": 0}
    assert retry_threads == [threading.current_thread()] * 2


def test_regular_check_keeps_its_existing_single_attempt(batch):
    check = Mock(return_value=False)
    connection, _ = batch(check, [{"id": 8}])
    assert checker._locked_run([{"id": 8}], 1, False) == {"ok": 0, "failed": 1}
    check.assert_called_once()
    connection.execute.assert_not_called()


def test_deleted_camera_is_not_recreated(batch):
    check = Mock(return_value=False)
    batch(check, [])
    assert checker._locked_run([{"id": 8}], 1, True) == {"ok": 0, "failed": 1}
    check.assert_called_once()


def test_hourly_refresh_supports_one_worker(monkeypatch):
    connection = Mock()
    connection.execute.return_value.fetchall.return_value = [{"id": 8}]
    @contextmanager
    def connect():
        yield connection
    monkeypatch.setattr(checker.db, "connect", connect)
    monkeypatch.setattr(checker, "MAX_CHECKS", 1)
    start = Mock()
    monkeypatch.setattr(checker, "start", start)
    checker.start_due_previews(3600)
    start.assert_called_once_with([{"id": 8}], workers=1, refresh=True)
