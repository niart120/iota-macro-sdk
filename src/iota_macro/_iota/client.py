import httpx
from pydantic import BaseModel, ValidationError

from .. import time
from ..errors import TransportError
from ..time import Timestamp
from . import _generated as wire
from .errors import InvalidInstance, NotSent, check_response


class IotaClient:
    def __init__(self, port: int):
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("invalid port")
        self._http = httpx.Client(base_url=f"http://127.0.0.1:{port}/api/v1/", trust_env=False)

    def close(self) -> None:
        self._http.close()

    def _post(
        self,
        path: str,
        request: BaseModel | None = None,
        *,
        read_timeout: float | None = 5,
        deadline: Timestamp | None = None,
    ) -> httpx.Response:
        payload = (
            {}
            if request is None
            else request.model_dump(mode="json", exclude_none=True, exclude_unset=True)
        )
        remaining = None if deadline is None else (deadline - time.now()).s
        if remaining is not None:
            if remaining <= 0:
                raise TimeoutError("input wait deadline reached")
            read_timeout = remaining if read_timeout is None else min(remaining, read_timeout)
        timeout = httpx.Timeout(5 if remaining is None else min(5, remaining), read=read_timeout)
        try:
            response = self._http.post(path, json=payload, timeout=timeout)
        except httpx.TimeoutException as exc:
            limit = timeout.read if isinstance(exc, httpx.ReadTimeout) else timeout.connect
            if deadline is not None and (time.now() >= deadline or remaining == limit):
                raise TimeoutError("input wait deadline reached") from exc
            if isinstance(exc, (httpx.ConnectTimeout, httpx.PoolTimeout)):
                raise NotSent(str(exc)) from exc
            raise TransportError(str(exc)) from exc
        except httpx.ConnectError as exc:
            raise NotSent(str(exc)) from exc
        except httpx.HTTPError as exc:
            raise TransportError(str(exc)) from exc
        check_response(response)
        return response

    @staticmethod
    def _parse[T: BaseModel](response: httpx.Response, model: type[T]) -> T:
        try:
            return model.model_validate_json(response.content)
        except ValidationError as exc:
            raise TransportError(f"Invalid {model.__name__} response") from exc

    def status(self) -> wire.Status:
        return self._parse(self._post("status"), wire.Status)

    def _input[T: (wire.Result, wire.Receipt, wire.Cancelled)](
        self,
        path: str,
        request: wire.Sequence | wire.Poll | wire.Cancel | wire.InputGuard,
        model: type[T],
        *,
        read_timeout: float | None = 5,
        deadline: Timestamp | None = None,
    ) -> T:
        if not request.instance_id:
            raise ValueError("input requires an instance ID")
        response = self._post(
            "input/" + path, request, read_timeout=read_timeout, deadline=deadline
        )
        try:
            data = response.json()
        except (ValueError, UnicodeError) as exc:
            raise TransportError(f"Invalid {path} response") from exc
        if not isinstance(data, dict) or data.get("instance_id") != request.instance_id:
            raise InvalidInstance(f"Missing or inconsistent instance ID in {path} response")
        try:
            return model.model_validate(data)
        except ValidationError as exc:
            raise TransportError(f"Invalid {path} response") from exc

    def act(self, request: wire.Sequence) -> wire.Result:
        return self._input("act", request, wire.Result, read_timeout=None)

    def stop(self, instance_id: str) -> None:
        self._input("stop", wire.InputGuard(instance_id=instance_id), wire.Cancelled)

    def observe(self, request: wire.Observe, limit: float) -> httpx.Response:
        return self._post("video/observe", request, read_timeout=limit + 5)

    def dispatch(self, request: wire.Sequence) -> wire.Receipt:
        return self._input("dispatch", request, wire.Receipt)

    def poll(
        self, instance_id: str, request_id: str, wait_us: int, *, deadline: Timestamp | None = None
    ) -> wire.Result:
        request = wire.Poll(instance_id=instance_id, request_id=request_id, wait_us=wait_us)
        return self._input(
            "poll", request, wire.Result, read_timeout=wait_us / 1_000_000 + 5, deadline=deadline
        )

    def cancel(self, instance_id: str, request_id: str) -> wire.Result:
        request = wire.Cancel(instance_id=instance_id, request_id=request_id)
        return self._input("cancel", request, wire.Result)
