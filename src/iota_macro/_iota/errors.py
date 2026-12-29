import httpx
from pydantic import ValidationError

from ..errors import InputUnavailableError, IotaError, ObservationError, TransportError
from ._generated import Problem


def check_response(response: httpx.Response) -> None:
    if response.is_success:
        return
    status = response.status_code
    try:
        problem = Problem.model_validate_json(response.content)
    except ValidationError as exc:
        raise TransportError(f"Invalid HTTP {status} error response", status=status) from exc
    if problem.status != status:
        raise TransportError("inconsistent HTTP problem status", status=status)
    if problem.code == "frame_not_ready" and response.request.url.path.endswith("/video/observe"):
        raise TimeoutError(problem.detail)
    cls = IotaError
    if response.request.url.path.endswith("/video/observe"):
        cls = ObservationError
    elif problem.code == "disconnected":
        cls = InputUnavailableError
    raise cls(problem.detail, code=problem.code, status=status)


class NotSent(TransportError):
    """The connection failed before the HTTP request could be sent."""


class InvalidInstance(TransportError):
    """A success response cannot be attributed to the requested instance."""


def instance_lost(exc: IotaError) -> bool:
    return isinstance(exc, InvalidInstance) or (exc.status, exc.code) == (409, "instance_mismatch")


def not_accepted(exc: IotaError) -> bool:
    # Only documented pre-admission failures of act/dispatch count.
    return isinstance(exc, NotSent) or (exc.status, exc.code) in {
        (400, "invalid_argument"),
        (400, "command_limit_exceeded"),
        (403, "forbidden"),
        (405, "method_not_allowed"),
        (409, "instance_mismatch"),
        (409, "unsupported_input"),
        (409, "disconnected"),
        (409, "queue_full"),
        (413, "payload_too_large"),
        (415, "unsupported_media_type"),
        (503, "shutting_down"),
    }
