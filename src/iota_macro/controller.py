from contextlib import AbstractContextManager
from typing import Protocol

from .held import Held
from .results import PressResult
from .time import Duration, ms
from .types import Button, Pair


class Controller(Protocol):
    """Operations that can be performed live or recorded offline."""

    def press(
        self,
        *buttons: Button,
        duration: Duration = ms(100),
        left_stick: Pair | None = None,
        right_stick: Pair | None = None,
        touch: Pair | None = None,
    ) -> PressResult | None: ...
    def hold(
        self,
        *buttons: Button,
        left_stick: Pair | None = None,
        right_stick: Pair | None = None,
        touch: Pair | None = None,
    ) -> AbstractContextManager[Held]: ...
    def wait(self, duration: Duration) -> None: ...
