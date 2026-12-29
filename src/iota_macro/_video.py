import numpy as np

from ._iota import _generated as wire
from ._iota.client import IotaClient
from .errors import ObservationError
from .frame import Frame
from .time import Duration, Timestamp, _delay, _timestamp


def observe(
    client: IotaClient,
    limit: Duration,
    after: Timestamp | None,
    timeout: Duration | None,
    max_width: int | None,
    max_height: int | None,
) -> Frame:
    for n in (max_width, max_height):
        if n is not None and (type(n) is not int or n <= 0):
            raise ValueError("invalid dimension")
    wait = None if timeout is None else _delay(timeout)
    if wait is not None and wait > limit.us:
        raise ValueError("timeout exceeds IOTA limit")
    request = wire.Observe.model_validate(
        {
            "format": "raw",
            "after_us": None if after is None else _timestamp(after),
            "wait_us": wait,
            "max_width": max_width,
            "max_height": max_height,
        }
    )
    response = client.observe(request, limit.s)
    try:
        headers = response.headers
        w, h = int(headers["X-Iota-Width"]), int(headers["X-Iota-Height"])
        generation = headers["X-Iota-Generation"]
        captured = Timestamp(int(headers["X-Iota-At-Us"]))
        if not generation or w <= 0 or h <= 0 or len(response.content) != w * h * 3:
            raise ValueError("invalid BGR frame")
        if after is not None and captured <= after:
            raise ValueError("stale frame")
        image = np.frombuffer(response.content, dtype=np.uint8).reshape(h, w, 3)
    except (KeyError, ValueError) as exc:
        raise ObservationError("invalid IOTA frame") from exc
    return Frame(image, captured, generation)
