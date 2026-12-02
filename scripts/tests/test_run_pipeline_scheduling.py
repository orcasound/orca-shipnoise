import threading
import time
from datetime import datetime, timezone

import pytest

import run_pipeline as rp


@pytest.fixture(autouse=True)
def reset_state(monkeypatch):
    monkeypatch.setattr(rp, "_processed_dates", set())
    monkeypatch.setattr(rp, "_processing_thread", None)
    monkeypatch.setattr(rp, "_shutdown", False)


def test_processing_runs_in_background_and_is_not_retriggered(monkeypatch):
    release = threading.Event()
    calls = []

    def slow_processing(date):
        calls.append(date)
        release.wait(5)

    monkeypatch.setattr(rp, "should_process_now", lambda: "20261201")
    monkeypatch.setattr(rp, "run_daily_processing", slow_processing)

    t0 = time.time()
    thread = rp.start_daily_processing_if_due()
    assert thread is not None
    assert time.time() - t0 < 1  # returned immediately; collection is not blocked
    assert "20261201" in rp._processed_dates

    # Next hourly cycle while processing is still running: no second run.
    assert rp.start_daily_processing_if_due() is None

    release.set()
    thread.join(5)
    assert calls == ["20261201"]


def test_nothing_due_starts_nothing(monkeypatch):
    monkeypatch.setattr(rp, "should_process_now", lambda: None)
    assert rp.start_daily_processing_if_due() is None
    assert rp._processing_thread is None


def test_should_process_now_skips_processed_date(monkeypatch):
    class FakeDT(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 2, 11, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(rp, "datetime", FakeDT)
    assert rp.should_process_now() == "20261201"
    rp._processed_dates.add("20261201")
    assert rp.should_process_now() is None


def test_daily_processing_steps_and_errors_do_not_escape(monkeypatch):
    order = []
    monkeypatch.setattr(rp, "get_timestamps", lambda d: order.append("ts"))
    monkeypatch.setattr(rp, "process_pipeline", lambda d: order.append("pipeline"))

    def boom():
        raise RuntimeError("disk gone")

    monkeypatch.setattr(rp, "cleanup_old_data", boom)
    rp.run_daily_processing("20261201")  # must not raise into the thread
    assert order == ["ts", "pipeline"]


def test_main_loop_backs_off_only_after_short_chunk(monkeypatch, tmp_path):
    sleeps = []
    chunks = iter([3600, 10])  # one normal chunk, then one that died early
    fake_clock = [0.0]

    def fake_collect(api_key):
        fake_clock[0] += next(chunks)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.fromtimestamp(1796000000 + fake_clock[0], tz=timezone.utc)

    def fake_sleep(s):
        sleeps.append(s)
        rp._shutdown = True  # stop the loop after the backoff

    monkeypatch.setattr(rp, "get_api_key", lambda: "k")
    monkeypatch.setattr(rp, "collect_ais", fake_collect)
    monkeypatch.setattr(rp, "start_daily_processing_if_due", lambda: None)
    monkeypatch.setattr(rp, "datetime", Clock)
    monkeypatch.setattr(rp.time, "sleep", fake_sleep)
    monkeypatch.setattr(rp, "SITES_DIR", tmp_path)

    rp.main()
    assert sleeps == [rp.FAILURE_BACKOFF_SECS]  # no 30s pause after the normal chunk
