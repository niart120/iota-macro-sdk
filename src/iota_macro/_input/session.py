from collections.abc import Generator
from contextlib import contextmanager
from typing import Literal

from .. import time
from .._iota.client import IotaClient
from .._iota.errors import instance_lost, not_accepted
from ..errors import (
    InputBusyError,
    InputExecutionError,
    InputReleaseError,
    IotaError,
    TransportError,
)
from ..held import Held
from ..operation import Operation
from ..results import InputResult, PressResult, SequenceResult, _sequence
from ..status import GameStatus
from ..time import Duration, Timestamp, _delay, us
from ..timeline import Timeline
from . import commands
from .state import EMPTY, ControlState, merge


class InputSession:
    """Input owned by one Game. Never infer ownership from global pending counts."""

    def __init__(self, client: IotaClient, status: GameStatus):
        self.client = client
        self.status = status
        self._op: Operation | None = None
        self._holds: dict[object, ControlState] = {}
        self._notice: Operation | None = None
        self._risks: set[Literal["act", "dispatch", "pressed", "restore", "stop", "expired"]] = (
            set()
        )
        self._expired = False
        self._closed = False
        self._scopes = 0

    def _expire(self) -> None:
        self._expired = True
        op = self._op
        if (
            self._risks
            or not merge(*self._holds.values()).neutral
            or (op and (op._in_flight or op._pressed))
        ):
            self._risks.add("expired")
        self._holds.clear()
        if op:
            op._invalidate()

    def _check_target(self) -> None:
        if self._closed:
            raise RuntimeError("Game is closed")
        if self._op and self._op._lost_target:
            self._expire()
        if self._expired:
            if self._risks:
                raise InputReleaseError("old instance has unresolved input")
            raise RuntimeError("IOTA instance changed; refresh status()")

    def _check_notice(self) -> None:
        if self._notice:
            self._notice._report_failure()
            self._notice = None
        if self._op:
            self._op._report_failure()

    def _ensure_idle(self) -> None:
        self._check_notice()
        self._check_target()
        if self._risks:
            raise InputReleaseError(f"unresolved input: {sorted(self._risks)}")
        if self._op:
            if not self._op.done():
                raise InputBusyError("timeline still running")
            self._op._report_failure()
            if self._op._pressed:
                raise InputReleaseError("operation may have left input active; call stop()")
            self._op = None

    @contextmanager
    def _submission(self, kind: Literal["act", "dispatch"]) -> Generator[None]:
        # Keep the risk through interrupts, parsing and local adoption of a receipt.
        self._risks.add(kind)
        try:
            yield
        except IotaError as exc:
            if not_accepted(exc):
                self._risks.discard(kind)
            if instance_lost(exc):
                self._expire()
            raise
        else:
            self._risks.discard(kind)

    def _execute(
        self,
        events: list[tuple[int, ControlState]],
        duration: Duration,
        at: Timestamp | None = None,
    ) -> SequenceResult:
        self._ensure_idle()
        request = commands.request(events, self.status, at)
        with self._submission("act"):
            raw = self.client.act(request)
            result = _sequence(raw, duration, len(events))
            if result.status in ("pending", "running"):
                raise TransportError("act returned a nonterminal result")
            if (
                result.status != "completed"
                and result.sent
                and not events[result.sent - 1][1].neutral
            ):
                self._risks.add("pressed")
        if result.status == "failed":
            raise InputExecutionError(result)
        return result

    def press(self, state: ControlState, duration: Duration, at: Timestamp | None) -> PressResult:
        if state == EMPTY:
            raise ValueError("expected at least one input")
        base = merge(*self._holds.values())
        result = self._execute(
            [(0, merge(base, state)), (_delay(duration, positive=True), base)], duration, at
        )
        if result.status != "completed":
            raise InputExecutionError(result)
        assert result.request_id is not None
        return PressResult(result.request_id, result.start_at, *result.sent_at)

    def _change(self, holds: dict[object, ControlState]) -> InputResult | None:
        self._ensure_idle()
        state = merge(*holds.values())
        result = None
        if state != merge(*self._holds.values()):
            sent = self._execute([(0, state)], us(0))
            if sent.status != "completed":
                raise InputExecutionError(sent)
            assert sent.request_id is not None
            result = InputResult(sent.request_id, sent.start_at, sent.sent_at[0])
        self._holds = holds
        return result

    @contextmanager
    def hold(self, state: ControlState) -> Generator[Held]:
        key = object()
        self._change({**self._holds, key: state})

        def update(value: ControlState) -> InputResult | None:
            if key not in self._holds:
                raise RuntimeError("hold no longer active")
            return self._change({**self._holds, key: value})

        self._scopes += 1
        error = None
        try:
            yield Held(update)
        except BaseException as exc:
            error = exc
            raise
        finally:
            self._scopes -= 1
            if key in self._holds:
                remaining = self._holds.copy()
                del remaining[key]
                try:
                    self._change(remaining)
                except BaseException as cleanup:
                    self._holds.pop(key, None)
                    self._risks.add("restore")
                    if error is None:
                        raise
                    error.add_note(f"Hold release unconfirmed: {cleanup}")

    def update_status(self, status: GameStatus) -> None:
        if status.instance_id != self.status.instance_id or (self._op and self._op._lost_target):
            self._expire()
        if self._expired:
            if self._risks or self._scopes or status.instance_id == self.status.instance_id:
                return
            self._expired = False
        self.status = status

    def stop(self, *, cause: BaseException | None = None) -> None:
        self._check_target()
        # Never let a finally block restore an outer hold after a stop attempt.
        self._holds.clear()
        op, self._op = self._op, None
        if op and op._unreported:
            self._notice = op
        self._risks.add("stop")
        try:
            self.client.stop(self.status.instance_id)
        except BaseException as exc:
            if op:
                op._invalidate("stop was not confirmed")
            if isinstance(exc, IotaError) and instance_lost(exc):
                self._expire()
            raise

        # An unacknowledged act/dispatch could still arrive after this stop.
        self._risks.difference_update(("stop", "restore", "pressed"))
        if op:
            try:
                op._on_stop()
            except IotaError as exc:
                if op._lost_target:
                    self._expire()
                    raise
                if cause is not None:
                    cause.add_note(f"Stopped but operation result unavailable: {exc}")
            finally:
                if op._unreported:
                    self._notice = op

    def finish(self) -> None:
        self._check_notice()
        if self._op and self._op._lost_target:
            self._expire()
        if self._risks:
            raise InputReleaseError(f"unresolved input: {sorted(self._risks)}")
        if self._op:
            self._op._wait()
            self._op._report_failure()
            if self._op._pressed:
                raise InputReleaseError("operation may have left input active")
            self._op = None
        if self._holds:
            self._change({})

    def _needs_stop(self, cause: BaseException) -> bool:
        op = self._op
        if op and op._lost_target:
            self._expire()
        if self._expired or "stop" in self._risks:
            return False
        if self._risks or not merge(*self._holds.values()).neutral:
            return True
        if op is None:
            return False
        try:
            op._refresh()
            # Don't cancel a scheduled release while the last sent state is active.
            if op._in_flight and not op._pressed:
                op._refresh(cancel=True)
            return op._pressed
        except BaseException as exc:  # noqa: BLE001 - retain the original exception
            cause.add_note(f"Reservation cleanup failed: {exc}")
            if op._lost_target:
                self._expire()
                return False
            return True

    def abort(self, cause: BaseException) -> None:
        try:
            if self._needs_stop(cause):
                self.stop(cause=cause)
        except BaseException as exc:  # noqa: BLE001 - even cleanup interrupts are secondary
            if "stop" in self._risks:
                cause.add_note(f"Input stop unconfirmed: {exc}")
            else:
                cause.add_note(f"Stopped but operation result unavailable: {exc}")
        finally:
            op = self._op
            if op:
                try:
                    op._cut_tail("abort", time.now())
                except BaseException as exc:  # noqa: BLE001 - preserve the primary exception
                    cause.add_note(f"Ending local wait failed: {exc}")
            if self._risks or (op and (op._pressed or op._in_flight)):
                cause.add_note(f"Input release unconfirmed: {sorted(self._risks)}")
            for pending in (self._notice, op):
                if pending and (failure := pending._take_failure()):
                    cause.add_note(f"Unreported execution failure: {failure}")

    def close(self) -> None:
        self._closed = True
        self._holds.clear()
        if self._op:
            self._op._invalidate("Game is closed")

    def dispatch(self, timeline: Timeline, at: Timestamp | None) -> Operation:
        self._ensure_idle()
        if self._holds:
            raise InputBusyError("cannot dispatch inside a Game hold")
        events = timeline._snapshot()
        neutral = tuple(state.neutral for _, state in events)
        if events:
            req = commands.request(events, self.status, at)
            with self._submission("dispatch"):
                receipt = self.client.dispatch(req)
                self._op = Operation(
                    self.client,
                    receipt.instance_id,
                    receipt.request_id,
                    Timestamp(receipt.start_us),
                    timeline.duration,
                    self.status.limits.max_wait,
                    neutral,
                )
        else:
            if at is not None:
                time._timestamp(at)
            self._op = Operation(
                self.client,
                self.status.instance_id,
                None,
                at if at is not None else time.now(),
                timeline.duration,
                self.status.limits.max_wait,
                neutral,
            )
        return self._op

    def act(self, timeline: Timeline, at: Timestamp | None) -> SequenceResult:
        self._ensure_idle()
        events = timeline._snapshot(merge(*self._holds.values()))
        if events:
            result = self._execute(events, timeline.duration, at)
        else:
            if at is not None:
                time._timestamp(at)
            start = at if at is not None else time.now()
            result = SequenceResult(
                None, start, start + timeline.duration, (), "completed", 0, 0, None
            )
        if result.status == "completed":
            time._wait_until(result.ends_at)
        return result
