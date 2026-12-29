from .._iota import _generated as wire
from ..errors import InputUnavailableError
from ..status import GameStatus
from ..time import Timestamp, _timestamp
from .state import DIRECTIONS, ControlState


def encode_state(state: ControlState) -> dict:
    body = {}
    if buttons := sorted(state.buttons.difference(DIRECTIONS)):
        body["buttons"] = buttons
    if direction := "_".join(d for d in DIRECTIONS if d in state.buttons):
        body["dpad"] = direction
    for key, value in (
        ("left", state.left_stick),
        ("right", state.right_stick),
        ("touch", state.touch),
    ):
        if value is not None:
            body[key] = list(value)
    return body


def request(
    events: list[tuple[int, ControlState]], status: GameStatus, at: Timestamp | None = None
) -> wire.Sequence:
    if len(events) > min(status.limits.max_commands, status.limits.max_pending_commands):
        raise ValueError("command limit exceeded")
    caps = status.input.capabilities
    if not status.input.connected or caps is None:
        raise InputUnavailableError("input is disconnected")
    rows = []
    for offset, state in events:
        state.check(caps)
        rows.append({"offset_us": offset, "replace": encode_state(state)})
    return wire.Sequence.model_validate(
        {
            "instance_id": status.instance_id,
            "commands": rows,
            "start_us": None if at is None else _timestamp(at),
        }
    )
