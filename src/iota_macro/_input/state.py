from dataclasses import dataclass
from typing import get_args

from ..status import InputCapabilities
from ..types import Button, Pair

DIRECTIONS = ("UP", "DOWN", "LEFT", "RIGHT")
_BUTTONS = frozenset(get_args(Button.__value__))


@dataclass(frozen=True, slots=True)
class ControlState:
    buttons: frozenset[Button] = frozenset()
    left_stick: Pair | None = None
    right_stick: Pair | None = None
    touch: Pair | None = None

    def __post_init__(self):
        if {"UP", "DOWN"} <= self.buttons or {"LEFT", "RIGHT"} <= self.buttons:
            raise ValueError("opposite directions")

    @property
    def neutral(self) -> bool:
        return (
            not self.buttons
            and self.touch is None
            and self.left_stick in (None, (0, 0))
            and self.right_stick in (None, (0, 0))
        )

    def check(self, caps: InputCapabilities) -> None:
        allowed = caps.buttons.union(DIRECTIONS if caps.dpad else ())
        if missing := self.buttons - allowed:
            raise ValueError(f"unsupported buttons: {sorted(missing)}")
        for name, stick in (("left", self.left_stick), ("right", self.right_stick)):
            if stick is not None and name not in caps.sticks:
                raise ValueError(f"unsupported {name} stick")
        if self.touch is not None and (
            not caps.touch
            or self.touch[0] >= caps.touch.width
            or self.touch[1] >= caps.touch.height
        ):
            raise ValueError("unsupported touch")


EMPTY = ControlState()


def make_state(
    buttons: tuple[Button, ...], left: Pair | None, right: Pair | None, touch: Pair | None
) -> ControlState:
    for button in buttons:
        if not isinstance(button, str) or button not in _BUTTONS:
            raise ValueError(f"unknown button {button!r}")
    if len(set(buttons)) != len(buttons):
        raise ValueError("repeated button")
    for pair in (left, right, touch):
        if pair is not None and (
            not isinstance(pair, tuple) or len(pair) != 2 or any(type(v) is not int for v in pair)
        ):
            raise TypeError("expected a pair of integers")
    for stick in (left, right):
        if stick and any(abs(v) > 100 for v in stick):
            raise ValueError("stick out of range")
    if touch and not (0 <= touch[0] < 320 and 0 <= touch[1] < 240):
        raise ValueError("touch out of range")
    return ControlState(frozenset(buttons), left, right, touch)


def merge(*states: ControlState) -> ControlState:
    def one(values: list[Pair | None]) -> Pair | None:
        provided = [v for v in values if v is not None]
        if len(provided) > 1:
            raise ValueError("stick or touch already in use")
        return provided[0] if provided else None

    return ControlState(
        frozenset(b for state in states for b in state.buttons),
        one([state.left_stick for state in states]),
        one([state.right_stick for state in states]),
        one([state.touch for state in states]),
    )
