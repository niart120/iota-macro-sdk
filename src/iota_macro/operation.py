"""Asynchronous IOTA input and the local trailing wait."""

from dataclasses import replace

from . import time
from ._iota.client import IotaClient
from ._iota.errors import instance_lost
from .errors import InputExecutionError, IotaError, TransportError
from .results import OperationProgress, SequenceResult, _sequence
from .time import Duration, Timestamp, us


class Operation:
    def __init__(
        self,
        client: IotaClient,
        instance_id: str,
        request_id: str | None,
        start: Timestamp,
        duration: Duration,
        max_wait: Duration,
        neutral: tuple[bool, ...],
    ):
        self._client = client
        self._instance_id = instance_id
        self._lost_target = False
        self._reported = False
        self._cut: str | None = None
        self._max_wait = max_wait
        self._neutral = neutral
        self._invalid_reason: str | None = None
        self._latest = SequenceResult(
            request_id,
            start,
            start + duration,
            (),
            "pending" if request_id else "completed",
            0,
            len(neutral),
            None,
        )

    @property
    def request_id(self) -> str | None:
        return self._latest.request_id

    @property
    def start_at(self) -> Timestamp:
        return self._latest.start_at

    @property
    def ends_at(self) -> Timestamp:
        return self._latest.ends_at

    @property
    def duration(self) -> Duration:
        return self.ends_at - self.start_at

    @property
    def _in_flight(self) -> bool:
        return self._latest.status in ("pending", "running")

    @property
    def _pressed(self) -> bool:
        sent = self._latest.sent
        return sent > 0 and not self._neutral[sent - 1]

    @property
    def _unreported(self) -> bool:
        return self._latest.status == "failed" and not self._reported

    def _take_failure(self) -> InputExecutionError | None:
        if not self._unreported:
            return None
        self._reported = True
        return InputExecutionError(self._latest)

    def _report_failure(self) -> None:
        if failure := self._take_failure():
            raise failure

    def _invalidate(self, reason: str = "operation belongs to an expired session") -> None:
        # Losing permission to query cannot revoke a result we already have.
        if self._in_flight:
            self._invalid_reason = reason

    def _refresh(
        self, budget: int = 0, *, deadline: Timestamp | None = None, cancel: bool = False
    ) -> None:
        if self._invalid_reason:
            raise RuntimeError(self._invalid_reason)
        if not self._in_flight or self.request_id is None:
            return
        try:
            if cancel:
                raw = self._client.cancel(self._instance_id, self.request_id)
            else:
                raw = self._client.poll(
                    self._instance_id, self.request_id, budget, deadline=deadline
                )
        except IotaError as exc:
            if instance_lost(exc):
                self._lost_target = True
                self._invalidate()
            raise
        if raw.request_id != self.request_id or raw.start_us != self.start_at.us:
            raise TransportError("result belongs to a different operation")
        result = _sequence(raw, self.duration, len(self._neutral))
        if result.sent_at[: self._latest.sent] != self._latest.sent_at:
            raise TransportError("inconsistent input progress")
        self._latest = result
        if cancel and self._in_flight:
            raise TransportError("cancellation was not confirmed")

    def _state(self) -> str:
        if self._cut:
            return "cancelled"
        if self._latest.status == "completed" and time.now() < self.ends_at:
            return "pending" if time.now() < self.start_at else "running"
        return self._latest.status

    def _result(self) -> SequenceResult:
        if self._cut:
            return replace(self._latest, status="cancelled", reason=self._cut)
        return self._latest

    def poll(self) -> OperationProgress:
        self._refresh()
        if self._unreported:
            self._reported = True
        return OperationProgress(self._state(), self._latest.sent, self._latest.total)

    def done(self) -> bool:
        self._refresh()
        return self._state() in ("completed", "failed", "cancelled")

    def wait(self, timeout: Duration | None = None) -> SequenceResult:
        self._wait(timeout)
        if self._latest.status == "failed":
            self._reported = True
            raise InputExecutionError(self._latest)
        return self._result()

    def _wait(self, timeout: Duration | None = None) -> None:
        if self._invalid_reason:
            raise RuntimeError(self._invalid_reason)
        deadline = None if timeout is None else time.now() + us(time._delay(timeout))
        while self._in_flight and self.request_id:
            budget = self._max_wait.us
            if deadline is not None:
                remaining = (deadline - time.now()).us
                if remaining <= 0:
                    raise TimeoutError("input still running")
                budget = min(budget, remaining)
            self._refresh(budget, deadline=deadline)
            # A late terminal reply still belongs to this request. Keep it for the next wait.
            if deadline is not None and time.now() > deadline:
                raise TimeoutError("input result arrived after deadline")
            if self._in_flight and budget == 0:
                target = time.now() + us(1000)
                time._wait_until(min(target, deadline) if deadline else target)
        if self._latest.status == "completed" and not self._cut:
            if deadline is not None and deadline < self.ends_at:
                time._wait_until(deadline)
                raise TimeoutError("timeline still running")
            time._wait_until(self.ends_at)
            if deadline is not None and time.now() > deadline and timeout != us(0):
                raise TimeoutError("timeline finished after deadline")

    def _cut_tail(self, reason: str, at: Timestamp) -> None:
        if not self._cut and self._latest.status == "completed" and at < self.ends_at:
            self._cut = reason

    def _on_stop(self) -> None:
        # A global count says nothing about this particular request.
        try:
            at = time.now()
            self._refresh()
            if self._in_flight:
                raise TransportError("request still running after stop")
        except BaseException as exc:
            self._invalidate(f"input stopped but result unavailable: {exc}")
            raise
        self._cut_tail("stop", at)

    def cancel(self) -> SequenceResult:
        self._refresh(cancel=True)
        self._cut_tail("cancel", time.now())
        if self._unreported:
            self._reported = True
        return self._result()
