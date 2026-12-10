"""Bounded coordination of independent content operations.

The coordinator owns every side effect and runs on the calling thread: before
each dispatch it re-checks the control signal and calls ``prepare``
synchronously, so window checks, atomic reservations and operation-binding
writes happen in one place. Workers only ever receive the immutable prepared
payload, so ``dispatch`` stays a pure network/stub call - no project, DB,
checkpoint or budget access. Every outcome, including exceptions, is handed
back to the coordinator for validation and saving (``accept``); an ``accept``
failure never discards the response it carried.
"""

from __future__ import annotations

from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from typing import Callable, Generic, Iterable, TypeVar

Job = TypeVar("Job")
Prepared = TypeVar("Prepared")
Result = TypeVar("Result")

UNSTARTED = "unstarted"
PREPARED = "prepared"
DONE = "done"
FAILED = "failed"


@dataclass(frozen=True)
class Outcome(Generic[Job, Prepared, Result]):
    """Terminal state of one job, addressable by its input position."""

    index: int
    job: Job
    state: str
    prepared: Prepared | None = None
    result: Result | None = None
    error: BaseException | None = None
    accept_error: BaseException | None = None


@dataclass(frozen=True)
class Blocker:
    """First fatal event: a control signal or a prepare/dispatch/accept failure."""

    phase: str
    index: int | None
    cause: BaseException | str


@dataclass(frozen=True)
class Report(Generic[Job, Prepared, Result]):
    """One outcome per input job, in fixed input order, plus the single blocker."""

    outcomes: tuple[Outcome[Job, Prepared, Result], ...]
    blocker: Blocker | None = None


class CoordinatorInterrupted(Exception):
    """The coordinator loop itself was interrupted.

    ``report`` keeps every settled answer, so nothing already received is lost.
    """

    def __init__(self, report: Report):
        super().__init__("coordinator interrupted; results preserved in report")
        self.report = report


def coordinate(
    jobs: Iterable[Job],
    *,
    max_workers: int,
    check_control: Callable[[], str | None],
    prepare: Callable[[Job], Prepared],
    dispatch: Callable[[Prepared], Result],
    accept: Callable[[Outcome[Job, Prepared, Result]], None],
) -> Report[Job, Prepared, Result]:
    """Run bounded calls, accepting responses on the calling thread.

    No more than ``max_workers`` dispatches are in flight; a new job is only
    prepared after a slot frees up and ``check_control`` still allows work.
    ``accept`` must validate and persist the response on the coordinator
    thread; raise from it only on a real save failure - the outcome, result
    included, stays in the report. There is no automatic retry anywhere: on
    the first blocker the remaining jobs stay ``UNSTARTED`` and every
    in-flight dispatch is awaited and settled.
    """
    if max_workers < 1:
        raise ValueError("max_workers must be at least 1")
    indexed = list(enumerate(jobs))
    outcomes: dict[int, Outcome[Job, Prepared, Result]] = {}
    blocker: Blocker | None = None

    def stop(phase: str, index: int | None, cause: BaseException | str) -> None:
        nonlocal blocker
        if blocker is None:
            blocker = Blocker(phase, index, cause)

    def settle(entry: tuple[int, Job, Prepared], future: Future) -> None:
        index, job, prepared = entry
        try:
            result = future.result()
        except BaseException as exc:  # worker failure must become data, not a lost call
            outcomes[index] = Outcome(index, job, FAILED, prepared=prepared, error=exc)
            stop("dispatch", index, exc)
            return
        outcome = Outcome(index, job, DONE, prepared=prepared, result=result)
        try:
            accept(outcome)
        except BaseException as exc:
            outcome = replace(outcome, accept_error=exc)
            stop("accept", index, exc)
        outcomes[index] = outcome

    def settle_batch(
        pending: dict[Future, tuple[int, Job, Prepared]], drain: bool
    ) -> None:
        while pending:
            done, _ = wait(pending, return_when=FIRST_COMPLETED)
            for future in sorted(done, key=lambda item: pending[item][0]):
                settle(pending.pop(future), future)
            if not drain:
                break

    def build_report() -> Report[Job, Prepared, Result]:
        return Report(
            tuple(
                outcomes[index] if index in outcomes else Outcome(index, job, UNSTARTED)
                for index, job in indexed
            ),
            blocker,
        )

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        pending: dict[Future, tuple[int, Job, Prepared]] = {}
        next_position = 0
        try:
            while pending or (blocker is None and next_position < len(indexed)):
                while (
                    blocker is None
                    and len(pending) < max_workers
                    and next_position < len(indexed)
                ):
                    index, job = indexed[next_position]
                    try:
                        signal = check_control()
                    except BaseException as exc:
                        stop("control", index, exc)
                        break
                    if signal is not None:
                        stop(str(signal), index, str(signal))
                        break
                    try:
                        prepared = prepare(job)
                    except BaseException as exc:
                        outcomes[index] = Outcome(index, job, FAILED, error=exc)
                        stop("prepare", index, exc)
                        break
                    try:
                        future = pool.submit(dispatch, prepared)
                    except BaseException as exc:
                        outcomes[index] = Outcome(
                            index, job, PREPARED, prepared=prepared, error=exc
                        )
                        stop("dispatch", index, exc)
                        break
                    pending[future] = (index, job, prepared)
                    next_position += 1
                settle_batch(pending, drain=False)
        except BaseException as exc:
            # Unknown delivery must not lose answers: drain, settle, then re-raise.
            settle_batch(pending, drain=True)
            stop("interrupt", None, exc)
            raise CoordinatorInterrupted(build_report()) from exc
    return build_report()
