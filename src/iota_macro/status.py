from __future__ import annotations

from dataclasses import dataclass

from ._iota import _generated as wire
from .time import Duration, us


@dataclass(frozen=True, slots=True)
class TouchSize:
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class InputCapabilities:
    buttons: frozenset[str]
    dpad: bool
    sticks: tuple[str, ...]
    touch: TouchSize | None


@dataclass(frozen=True, slots=True)
class InputTarget:
    device: str | None = None
    protocol: str | None = None
    port: str | None = None
    baud_rate: int | None = None


@dataclass(frozen=True, slots=True)
class InputState:
    buttons: frozenset[str]
    dpad: str
    left: tuple[int, int]
    right: tuple[int, int]
    touch: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class InputStatus:
    status: str
    capabilities: InputCapabilities | None
    state: InputState | None
    target: InputTarget | None
    pending_commands: int
    error: str | None

    @property
    def connected(self) -> bool:
        return self.status == "connected"


@dataclass(frozen=True, slots=True)
class VideoFormat:
    width: int
    height: int
    fps: float
    pixel_format: str
    generation: str


@dataclass(frozen=True, slots=True)
class VideoStatus:
    status: str
    device: str | None
    format: VideoFormat | None
    error: str | None

    @property
    def connected(self) -> bool:
        return self.status == "connected"


@dataclass(frozen=True, slots=True)
class Limits:
    max_commands: int
    max_pending_commands: int
    max_wait: Duration
    history: int


@dataclass(frozen=True, slots=True)
class GameStatus:
    version: str
    instance_id: str
    input: InputStatus
    video: VideoStatus
    limits: Limits


def _convert(raw: wire.Status) -> GameStatus:
    i, v, l = raw.input, raw.video, raw.limits
    c = i.capabilities
    caps = (
        InputCapabilities(
            frozenset(c.buttons),
            c.dpad,
            tuple(c.sticks),
            TouchSize(c.touch.width, c.touch.height) if c.touch else None,
        )
        if c
        else None
    )
    state = None
    if i.state:
        args = i.state.model_dump()
        state = InputState(
            frozenset(args["buttons"]),
            args["dpad"],
            tuple(args["left"]),
            tuple(args["right"]),
            tuple(args["touch"]) if args["touch"] else None,
        )
    target = InputTarget(**i.target.model_dump()) if i.target else None
    fmt = v.format
    video_format = (
        VideoFormat(fmt.width, fmt.height, fmt.fps, fmt.pixel_format, fmt.generation)
        if fmt
        else None
    )
    return GameStatus(
        raw.version,
        raw.instance_id,
        InputStatus(i.status.root, caps, state, target, i.pending_commands, i.error),
        VideoStatus(v.status.root, v.device, video_format, v.error),
        Limits(l.max_commands, l.max_pending_commands, us(l.max_wait_us), l.history),
    )
