"""Contracts for bounded, recoverable parallel content operations."""

from __future__ import annotations

import threading

import pytest

import keyassort.content_parallel as content_parallel
from keyassort.content_parallel import coordinate


def test_overlapping_dispatches_return_in_input_order_on_coordinator_thread() -> None:
    coordinator_thread = threading.get_ident()
    first_wave = threading.Barrier(2, timeout=5)
    second_accepted = threading.Event()
    lock = threading.Lock()
    active = 0
    peak = 0
    prepared = []
    accepted = []
    dispatch_threads = []

    def check_control():
        assert threading.get_ident() == coordinator_thread
        return None

    def prepare(job):
        assert threading.get_ident() == coordinator_thread
        prepared.append(job)
        return (job, f"operation-{job}")

    def dispatch(payload):
        nonlocal active, peak
        job, operation = payload
        assert operation == f"operation-{job}"
        with lock:
            active += 1
            peak = max(peak, active)
            dispatch_threads.append(threading.get_ident())
        try:
            if job in (0, 1):
                first_wave.wait()
            if job == 0:
                assert second_accepted.wait(5)
            return f"response-{job}"
        finally:
            with lock:
                active -= 1

    def accept(outcome):
        assert threading.get_ident() == coordinator_thread
        accepted.append(outcome.index)
        if outcome.index == 1:
            second_accepted.set()

    report = coordinate(
        [0, 1, 2, 3],
        max_workers=2,
        check_control=check_control,
        prepare=prepare,
        dispatch=dispatch,
        accept=accept,
    )

    assert report.blocker is None
    assert peak == 2
    assert all(thread_id != coordinator_thread for thread_id in dispatch_threads)
    assert prepared == [0, 1, 2, 3]
    assert accepted.index(1) < accepted.index(0)
    assert [outcome.index for outcome in report.outcomes] == [0, 1, 2, 3]
    assert [outcome.result for outcome in report.outcomes] == [
        "response-0", "response-1", "response-2", "response-3"
    ]


def test_pause_stops_new_prepare_and_drains_inflight() -> None:
    pause_now = threading.Event()
    release_slow = threading.Event()
    prepared = []
    accepted = []

    def check_control():
        return "pause" if pause_now.is_set() else None

    def prepare(job):
        prepared.append(job)
        return job

    def dispatch(job):
        if job == 1:
            assert release_slow.wait(5)
        return f"response-{job}"

    def accept(outcome):
        accepted.append(outcome.index)
        if outcome.index == 0:
            pause_now.set()
            release_slow.set()

    report = coordinate(
        [0, 1, 2, 3],
        max_workers=2,
        check_control=check_control,
        prepare=prepare,
        dispatch=dispatch,
        accept=accept,
    )

    assert report.blocker is not None
    assert report.blocker.phase == "pause"
    assert prepared == [0, 1]
    assert accepted == [0, 1]
    assert [outcome.index for outcome in report.outcomes] == [0, 1, 2, 3]
    assert report.outcomes[0].result == "response-0"
    assert report.outcomes[1].result == "response-1"
    assert report.outcomes[2].state == "unstarted"
    assert report.outcomes[3].state == "unstarted"


def test_prepare_error_records_failure_and_drains_inflight() -> None:
    boom = RuntimeError("reserve failed")
    prepared = []

    def check_control():
        return None

    def prepare(job):
        prepared.append(job)
        if job == 1:
            raise boom
        return job

    def dispatch(job):
        return f"response-{job}"

    def accept(outcome):
        pass

    report = coordinate(
        [0, 1, 2],
        max_workers=2,
        check_control=check_control,
        prepare=prepare,
        dispatch=dispatch,
        accept=accept,
    )

    assert report.blocker is not None
    assert report.blocker.phase == "prepare"
    assert report.blocker.index == 1
    assert report.blocker.cause is boom
    assert report.outcomes[1].state == "failed"
    assert report.outcomes[1].error is boom
    assert report.outcomes[0].result == "response-0"
    assert report.outcomes[2].state == "unstarted"
    assert prepared == [0, 1]


def test_dispatch_error_records_failed_outcome_without_retry() -> None:
    boom = RuntimeError("network down")
    dispatch_calls = []

    def check_control():
        return None

    def prepare(job):
        return job

    def dispatch(job):
        dispatch_calls.append(job)
        if job == 1:
            raise boom
        return f"response-{job}"

    def accept(outcome):
        pass

    report = coordinate(
        [0, 1],
        max_workers=2,
        check_control=check_control,
        prepare=prepare,
        dispatch=dispatch,
        accept=accept,
    )

    assert report.blocker is not None
    assert report.blocker.phase == "dispatch"
    assert report.blocker.index == 1
    assert report.blocker.cause is boom
    assert report.outcomes[1].state == "failed"
    assert report.outcomes[1].error is boom
    assert report.outcomes[1].result is None
    assert report.outcomes[0].result == "response-0"
    assert dispatch_calls == [0, 1]


def test_accept_error_keeps_every_dispatched_result() -> None:
    boom = ValueError("disk full")
    gate = threading.Event()
    accepted = []

    def check_control():
        return None

    def prepare(job):
        return job

    def dispatch(job):
        if job == 0:
            assert gate.wait(5)
        return f"response-{job}"

    def accept(outcome):
        accepted.append(outcome.index)
        if outcome.index == 1:
            gate.set()
            raise boom

    report = coordinate(
        [0, 1, 2],
        max_workers=2,
        check_control=check_control,
        prepare=prepare,
        dispatch=dispatch,
        accept=accept,
    )

    assert report.blocker is not None
    assert report.blocker.phase == "accept"
    assert report.blocker.index == 1
    assert report.blocker.cause is boom
    assert accepted == [1, 0]
    assert report.outcomes[0].result == "response-0"
    assert report.outcomes[0].accept_error is None
    assert report.outcomes[1].result == "response-1"
    assert report.outcomes[1].accept_error is boom
    assert report.outcomes[2].state == "unstarted"


def test_interrupt_preserves_all_dispatched_answers(monkeypatch) -> None:
    real_wait = content_parallel.wait
    calls = {"count": 0}

    def flaky_wait(futures, **kwargs):
        calls["count"] += 1
        if calls["count"] == 1:
            raise KeyboardInterrupt
        return real_wait(futures, **kwargs)

    monkeypatch.setattr(content_parallel, "wait", flaky_wait)

    def dispatch(job):
        return f"response-{job}"

    def accept(outcome):
        pass

    with pytest.raises(content_parallel.CoordinatorInterrupted) as excinfo:
        coordinate(
            [0, 1, 2],
            max_workers=2,
            check_control=lambda: None,
            prepare=lambda job: job,
            dispatch=dispatch,
            accept=accept,
        )

    report = excinfo.value.report
    assert report.blocker is not None
    assert report.blocker.phase == "interrupt"
    assert report.outcomes[0].result == "response-0"
    assert report.outcomes[1].result == "response-1"
    assert report.outcomes[2].state == "unstarted"


def test_control_failure_stops_before_prepare() -> None:
    boom = RuntimeError("control channel lost")
    calls = {"count": 0}
    prepared = []

    def check_control():
        calls["count"] += 1
        if calls["count"] == 2:
            raise boom
        return None

    def prepare(job):
        prepared.append(job)
        return job

    def dispatch(job):
        return f"response-{job}"

    def accept(outcome):
        pass

    report = coordinate(
        [0, 1],
        max_workers=2,
        check_control=check_control,
        prepare=prepare,
        dispatch=dispatch,
        accept=accept,
    )

    assert report.blocker is not None
    assert report.blocker.phase == "control"
    assert report.blocker.index == 1
    assert report.blocker.cause is boom
    assert prepared == [0]
    assert report.outcomes[0].result == "response-0"
    assert report.outcomes[1].state == "unstarted"


def test_max_workers_must_be_positive() -> None:
    with pytest.raises(ValueError):
        coordinate(
            [],
            max_workers=0,
            check_control=lambda: None,
            prepare=lambda job: job,
            dispatch=lambda job: job,
            accept=lambda outcome: None,
        )