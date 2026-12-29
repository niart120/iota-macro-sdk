from collections.abc import Callable

from ._input.state import ControlState, make_state
from .results import InputResult
from .types import Button, Pair


class Held:
    """A handle scoped to one active hold block."""

    def __init__(self, update: Callable[[ControlState], InputResult | None]):
        self._update = update

    def set(
        self,
        *buttons: Button,
        left_stick: Pair | None = None,
        right_stick: Pair | None = None,
        touch: Pair | None = None,
    ) -> InputResult | None:
        return self._update(make_state(buttons, left_stick, right_stick, touch))
