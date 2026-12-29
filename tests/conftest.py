import json
from pathlib import Path

import httpx
import pytest

from iota_macro import Timestamp, s, time


class Server:
    client: httpx.Client

    def __init__(self):
        self.status = json.loads((Path(__file__).parent / "status.json").read_text())
        self.calls = []
        self.handlers = {}

    def respond(self, request):
        path = request.url.path.removeprefix("/api/v1/")
        body = json.loads(request.content)
        self.calls.append((path, body))
        if path.startswith("input/"):
            assert "instance_id" in body
            if body["instance_id"] != self.status["instance_id"]:
                return httpx.Response(
                    409,
                    json={
                        "status": 409,
                        "code": "instance_mismatch",
                        "type": "about:blank",
                        "title": "stale instance",
                        "detail": "IOTA restarted",
                    },
                )
        if path in self.handlers:
            return self.handlers[path](body)
        if path == "status":
            return httpx.Response(200, json=self.status)
        if path == "input/stop":
            return httpx.Response(
                200, json={"instance_id": self.status["instance_id"], "cancelled": 0}
            )
        raise AssertionError(path)


@pytest.fixture
def server(monkeypatch):
    server = Server()
    client = httpx.Client

    def make(**kw):
        server.client = client(**kw, transport=httpx.MockTransport(server.respond))
        return server.client

    monkeypatch.setattr(httpx, "Client", make)
    return server


@pytest.fixture
def clock(monkeypatch):
    class Clock:
        current = Timestamp(5_000_000)

        def advance(self, seconds):
            self.current += s(seconds)

        sleep = advance

    fake = Clock()
    monkeypatch.setattr(time, "now", lambda: fake.current)
    monkeypatch.setattr(time, "time", fake)
    return fake


@pytest.fixture
def device(server, clock):
    def act(body):
        start = body.get("start_us", clock.current.us)
        rows = body["commands"]
        times = [start + row["offset_us"] for row in rows]
        clock.current = max(clock.current, Timestamp(times[-1]))
        return httpx.Response(
            200,
            json={
                "instance_id": server.status["instance_id"],
                "request_id": "r",
                "status": "completed",
                "sent_us": times,
                "start_us": start,
                "total": len(rows),
                "sent": len(rows),
                "reason": None,
            },
        )

    def observe(body):
        return httpx.Response(
            200,
            content=bytes(range(6)),
            headers={
                "X-Iota-Generation": "g",
                "X-Iota-Width": "2",
                "X-Iota-Height": "1",
                "X-Iota-At-Us": str(clock.current.us + 1),
            },
        )

    server.handlers.update({"input/act": act, "video/observe": observe})
    return server
