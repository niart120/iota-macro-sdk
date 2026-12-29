from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager

from ._input.state import EMPTY, ControlState, make_state, merge
from .held import Held
from .time import Duration, _delay, ms, us
from .types import Button, Pair


class Timeline:
    """Reusable controller events with a relative cursor, independent of IOTA."""

    def __init__(self):
        self._events: list[tuple[int, ControlState]] = []
        self._duration = us(0)
        self._holds: dict[object, ControlState] = {}

    @property
    def duration(self) -> Duration:
        return self._duration

    def wait(self, duration: Duration) -> None:
        _delay(duration)
        self._duration += duration

    def wait_until(self, at: Duration) -> None:
        _delay(at)
        self._duration = max(self.duration, at)

    def press(
        self,
        *buttons: Button,
        duration: Duration = ms(100),
        left_stick: Pair | None = None,
        right_stick: Pair | None = None,
        touch: Pair | None = None,
    ) -> None:
        state = make_state(buttons, left_stick, right_stick, touch)
        if state == EMPTY:
            raise ValueError("expected at least one input")
        _delay(duration, positive=True)
        base = merge(*self._holds.values())
        self._events.append((self.duration.us, merge(base, state)))
        self._duration += duration
        self._events.append((self.duration.us, base))

    def _change(self, holds: dict[object, ControlState]) -> None:
        candidate = merge(*holds.values())
        if candidate != merge(*self._holds.values()):
            self._events.append((self.duration.us, candidate))
        self._holds = holds

    @contextmanager
    def hold(
        self,
        *buttons: Button,
        left_stick: Pair | None = None,
        right_stick: Pair | None = None,
        touch: Pair | None = None,
    ) -> Generator[Held]:
        key = object()
        self._change({**self._holds, key: make_state(buttons, left_stick, right_stick, touch)})

        def update(value: ControlState) -> None:
            if key not in self._holds:
                raise RuntimeError("hold no longer active")
            self._change({**self._holds, key: value})

        try:
            yield Held(update)
        finally:
            remaining = self._holds.copy()
            del remaining[key]
            self._change(remaining)

    def _snapshot(
        self, base: ControlState = EMPTY, offset: int = 0
    ) -> list[tuple[int, ControlState]]:
        if self._holds:
            raise RuntimeError("close all holds before using this timeline")
        return [(offset + tick, merge(base, state)) for tick, state in self._events]

    def extend(self, timeline: Timeline) -> None:
        if timeline is self:
            raise ValueError("cannot extend timeline with itself")
        events = timeline._snapshot(merge(*self._holds.values()), self.duration.us)
        self._events.extend(events)
        self._duration += timeline.duration
