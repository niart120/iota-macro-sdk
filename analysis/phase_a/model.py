"""Small deterministic IOTA substitute. No SDK internals are used to advance jobs."""

import json
from dataclasses import dataclass, field
from pathlib import Path

import httpx

STATUS = json.loads((Path(__file__).resolve().parents[2] / "tests/status.json").read_text())
ZERO = STATUS["input"]["state"]
START = 5_000_000


def neutral(state):
    return all(state.get(k, default) == default for k, default in ZERO.items())


def problem(status, code):
    return httpx.Response(
        status,
        json={"status": status, "code": code, "type": "about:blank", "title": code, "detail": code},
    )


@dataclass
class Job:
    key: str
    start: int
    rows: list
    fault: str
    sent: list = field(default_factory=list)
    end: str | None = None

    @property
    def due(self):
        return self.start + self.rows[len(self.sent)]["offset_us"]

    def result(self):
        status = self.end or ("running" if self.sent else "pending")
        reason = {"code": "write_failed", "detail": "injected"} if status == "failed" else None
        return {
            "request_id": self.key,
            "start_us": self.start,
            "sent_us": self.sent.copy(),
            "sent": len(self.sent),
            "total": len(self.rows),
            "reason": reason,
            "status": status,
        }


class World:
    def __init__(self, faults):
        self.faults = faults  # 1-based HTTP call number -> fault
        self.us = START
        self.epoch = 0
        self.jobs = {}
        self.pad = {}
        self.peer = False
        self.log = []
        self.sent = []
        self.step = "open"
        self.outage = False
        self.disconnected = False

    def reboot(self):
        self.epoch += 1
        self.jobs.clear()
        self.pad = {}
        self.peer = self.disconnected = False

    def advance(self, us):
        assert us >= 0
        self.us += us
        while True:
            job = min(
                (j for j in self.jobs.values() if not j.end), key=lambda j: j.due, default=None
            )
            if job is None or job.due > self.us:
                return
            if job.fault in (f"fail{len(job.sent)}", f"cancel{len(job.sent)}"):
                job.end = "failed" if job.fault.startswith("fail") else "cancelled"
                continue
            self.pad = job.rows[len(job.sent)]["replace"]
            self.sent.append({"t": job.due - START, "key": job.key, "pad": self.pad})
            job.sent.append(job.due)
            if len(job.sent) == len(job.rows):
                job.end = "completed"

    def sleep(self, seconds):
        self.advance(round(seconds * 1_000_000))

    @property
    def pending(self):
        return sum(len(j.rows) - len(j.sent) for j in self.jobs.values() if not j.end)

    def state(self):
        return {
            "t": self.us - START,
            "epoch": self.epoch,
            "pad": self.pad,
            "pending": self.pending,
            "peer": self.peer,
            "jobs": {k: j.result()["status"] for k, j in self.jobs.items()},
        }

    def reply(self, path, body, fault):
        if path == "status":
            inp = dict(
                STATUS["input"],
                state={**ZERO, **self.pad},
                pending_commands=self.pending + int(self.peer),
            )
            if self.disconnected:
                inp.update(status="disconnected", target=None, state=None, capabilities=None)
            return httpx.Response(200, json=dict(STATUS, instance_id=str(self.epoch), input=inp))
        if path == "observe":
            return problem(409, "disconnected")
        if path == "stop":
            count = int(self.peer)
            for job in self.jobs.values():
                if not job.end:
                    count += 1
                    job.end = "cancelled"
            self.peer = False
            self.pad = {}
            return httpx.Response(200, json={"cancelled": count})
        if path in ("act", "dispatch"):
            if self.disconnected:
                return problem(409, "disconnected")
            key = f"{self.epoch}.{len(self.log)}"
            job = Job(key, body.get("start_us", self.us), body["commands"], fault)
            self.jobs[key] = job
            self.advance(0)
            if path == "dispatch":
                return httpx.Response(200, json={"request_id": key, "start_us": job.start})
            # A dropped connection right after acceptance need not cancel future rows.
            if fault != "accepted" and not job.end:
                self.advance(job.start + job.rows[-1]["offset_us"] - self.us)
        else:
            assert path in ("poll", "cancel")
            job = self.jobs.get(body["request_id"])
            if not job:
                return problem(404, "request_not_found")
            if not job.end:
                if path == "cancel":
                    job.end = "cancelled"
                else:
                    self.advance(
                        min(body["wait_us"], job.start + job.rows[-1]["offset_us"] - self.us)
                    )
        return httpx.Response(200, json=job.result())

    def handle(self, req):
        n = len(self.log) + 1
        assert n < 60, "HTTP loop"
        path = req.url.path.rsplit("/", 1)[1]
        body = json.loads(req.content)
        fault = self.faults.get(n, "")
        if fault == "restart":
            self.reboot()
        event = {
            "n": n,
            "step": self.step,
            "path": path,
            "fault": fault,
            "body": body,
            "before": self.state(),
        }
        self.log.append(event)
        if fault == "offline":
            self.outage = True
        if fault == "before" or self.outage:
            raise httpx.ConnectError("not delivered")
        if fault == "reject":
            return problem(409, "disconnected")
        response = self.reply(path, body, fault)
        event["reply"] = response.json()
        if fault == "late":
            self.advance(1_500_000)
        if fault in ("lost", "accepted"):
            raise httpx.ReadError("reply lost")
        if fault == "interrupt":
            raise KeyboardInterrupt("during HTTP")
        if fault == "broken":
            return httpx.Response(200, content=b"{")
        return response
