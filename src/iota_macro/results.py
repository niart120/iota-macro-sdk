from dataclasses import dataclass
from itertools import pairwise

from ._iota import _generated as wire
from .errors import TransportError
from .time import Duration, Timestamp


@dataclass(frozen=True, slots=True)
class PressResult:
    request_id: str
    scheduled_at: Timestamp
    pressed_at: Timestamp
    released_at: Timestamp

    @property
    def elapsed(self) -> Duration:
        return self.released_at - self.pressed_at


@dataclass(frozen=True, slots=True)
class InputResult:
    request_id: str
    scheduled_at: Timestamp
    sent_at: Timestamp


@dataclass(frozen=True, slots=True)
class SequenceResult:
    request_id: str | None
    start_at: Timestamp
    ends_at: Timestamp
    sent_at: tuple[Timestamp, ...]
    status: str
    sent: int
    total: int
    reason: str | None


def _sequence(raw: wire.Result, duration: Duration, total: int) -> SequenceResult:
    if raw.sent != len(raw.sent_us) or raw.sent > raw.total or raw.total != total:
        raise TransportError("inconsistent input result")
    sent_at = tuple(Timestamp(t.root) for t in raw.sent_us)
    if any(later < earlier for earlier, later in pairwise(sent_at)):
        raise TransportError("out-of-order input timestamps")
    start = Timestamp(raw.start_us)
    status = raw.status.root
    if status == "completed" and raw.sent != total:
        status = "failed"
    return SequenceResult(
        raw.request_id,
        start,
        start + duration,
        sent_at,
        status,
        raw.sent,
        total,
        raw.reason.code if raw.reason else None,
    )


@dataclass(frozen=True, slots=True)
class OperationProgress:
    status: str
    sent: int
    total: int
