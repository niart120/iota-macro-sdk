from contextlib import AbstractContextManager
from types import TracebackType
from typing import Self

from . import _video, time
from ._input.session import InputSession
from ._input.state import make_state
from ._iota.client import IotaClient
from .errors import InputReleaseError
from .frame import Frame
from .held import Held
from .operation import Operation
from .results import PressResult, SequenceResult
from .status import GameStatus, _convert
from .time import Duration, Timestamp, ms
from .timeline import Timeline
from .types import Button, Pair


class Game:
    """Own a client connection to an already running local IOTA instance."""

    def __init__(self, *, port: int = 10740):
        self._client = IotaClient(port)
        self._closed = False
        try:
            self._status = _convert(self._client.status())
            self._input = InputSession(self._client, self._status)
        except BaseException as exc:
            self._close_client(exc)
            raise

    @property
    def closed(self) -> bool:
        return self._closed

    def _ensure_open(self) -> None:
        if self.closed:
            raise RuntimeError("Game is closed")

    def status(self) -> GameStatus:
        self._ensure_open()
        self._status = _convert(self._client.status())
        self._input.update_status(self._status)
        return self._status

    def __enter__(self) -> Self:
        self._ensure_open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self.closed:
            return
        if exc_value is None:
            self.close()
        else:
            try:
                self._input.abort(exc_value)
            finally:
                self._dispose(exc_value)

    def _close_client(self, cause: BaseException | None) -> None:
        try:
            self._client.close()
        except BaseException as exc:
            if cause is None:
                raise
            cause.add_note(f"HTTP close failed: {exc}")

    def _dispose(self, cause: BaseException | None) -> None:
        self._closed = True
        try:
            self._input.close()
        finally:
            self._close_client(cause)

    def close(self) -> None:
        if self.closed:
            return
        cause = None
        try:
            self._input.finish()
        except BaseException as exc:
            cause = exc
            if not isinstance(exc, InputReleaseError):
                self._input.abort(exc)
            raise
        finally:
            self._dispose(cause)

    def press(
        self,
        *buttons: Button,
        duration: Duration = ms(100),
        at: Timestamp | None = None,
        left_stick: Pair | None = None,
        right_stick: Pair | None = None,
        touch: Pair | None = None,
    ) -> PressResult:
        self._ensure_open()
        return self._input.press(make_state(buttons, left_stick, right_stick, touch), duration, at)

    def wait(self, duration: Duration) -> None:
        self._ensure_open()
        time._delay(duration)
        self.wait_until(time.now() + duration)

    def wait_until(self, at: Timestamp) -> None:
        self._ensure_open()
        time._wait_until(at)

    def stop(self) -> None:
        self._ensure_open()
        self._input.stop()

    def observe(
        self,
        *,
        after: Timestamp | None = None,
        timeout: Duration | None = None,
        max_width: int | None = None,
        max_height: int | None = None,
    ) -> Frame:
        self._ensure_open()
        return _video.observe(
            self._client, self._status.limits.max_wait, after, timeout, max_width, max_height
        )

    def hold(
        self,
        *buttons: Button,
        left_stick: Pair | None = None,
        right_stick: Pair | None = None,
        touch: Pair | None = None,
    ) -> AbstractContextManager[Held]:
        self._ensure_open()
        return self._input.hold(make_state(buttons, left_stick, right_stick, touch))

    def act(self, timeline: Timeline, *, at: Timestamp | None = None) -> SequenceResult:
        self._ensure_open()
        return self._input.act(timeline, at)

    def dispatch(self, timeline: Timeline, *, at: Timestamp | None = None) -> Operation:
        self._ensure_open()
        return self._input.dispatch(timeline, at)
