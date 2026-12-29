"""Executable specification for Phase A's finite alphabet. No SDK code is loaded."""

from collections import Counter
from dataclasses import dataclass

from analysis.phase_a.model import World


class Fault(Exception):
    """A simulated outcome, including a simulated interrupt. Never catch harness bugs."""


def require(condition, reason):
    if not condition:
        raise Fault(reason)


class Lab(World):
    """Observable server effects. Injection addresses survive reordered HTTP calls."""

    def __init__(self, faults, delay=0, guard=True):
        super().__init__(faults)
        self.delay = delay
        self.guard = guard
        self.count = Counter()
        self.backlog = []
        self.device_fail = False

    def advance(self, us):
        super().advance(us)
        if self.device_fail and any(job.end == "failed" for job in self.jobs.values()):
            # Dedicated single-job controls. A successful recovery frame, then disconnect.
            assert len(self.jobs) == 1
            self.pad = {}
            self.peer = False
            self.disconnected = True
            self.device_fail = False

    def call(self, path, **body):
        self.count[self.step, path] += 1
        site = f"{self.step}/{path}/{self.count[self.step, path]}"
        fault = self.faults.get(site, "")
        if self.step == "exit":
            self.advance(self.delay)
        if fault == "restart":
            self.reboot()
        e = {
            "site": site,
            "fault": fault,
            "path": path,
            "step": self.step,
            "body": body,
            "before": self.state(),
            "applied": False,
        }
        self.log.append(e)
        assert len(self.log) < 80
        self.outage |= fault == "offline"
        if fault == "proven_unsent":
            raise Fault("not_sent")
        require(not self.outage and fault != "before", "transport")
        if fault == "defer":
            self.backlog.append((path, body))
            raise Fault("transport")
        if fault == "reject":
            raise Fault("refused")
        if path not in ("status", "observe"):
            assert "instance_id" in body
            if self.guard and body["instance_id"] != str(self.epoch):
                e["reject"] = "instance_mismatch"
                raise Fault("mismatch")
        if fault in ("device0", "device1"):
            assert path == "dispatch"
            self.device_fail = True
            fault = "fail" + fault[-1]
        e["disconnected"] = self.disconnected
        if path == "stop" and self.disconnected:
            # No device frame when disconnected. Keep the last physical state unknown.
            data = {"cancelled": 0}
        else:
            response = self.reply(path, body, fault)
            if response.status_code != 200:
                if fault in ("lost", "broken", "interrupt"):
                    raise Fault("interrupt" if fault == "interrupt" else "transport")
                raise Fault("history" if response.status_code == 404 else "refused")
            data = response.json()
        e["applied"] = True
        data["instance_id"] = str(self.epoch)
        if path != "status":
            e["result"] = dict(data)
        if fault == "late":
            self.advance(1_500_000)
        if fault in ("lost", "broken", "accepted", "interrupt"):
            raise Fault("interrupt" if fault == "interrupt" else "transport")
        if fault == "wrong":
            data["instance_id"] = "other"
        if fault == "missing":
            del data["instance_id"]
        e["received"] = True
        return data


def active(pad):
    # Independent of the world's neutral() used by the oracle.
    return bool(
        pad.get("buttons")
        or pad.get("touch")
        or any(any(pad.get(k, ())) for k in ("left", "right"))
    )


def commands(kind, holds=()):
    def state(keys):
        return {"buttons": sorted(set(keys))} if keys else {}

    if kind == "center":
        mid = {"left": [0, 0]}
        pairs = [(0, mid), (0, dict(mid, buttons=["A"])), (100000, mid), (1000000, {})]
    elif kind == "hold":
        pairs = [(0, state(holds))]
    elif kind == "local":
        pairs = []
    elif kind == "touch":
        pairs = [(0, {"touch": [0, 0]}), (100000, {})]
    else:
        pairs = [(0, state([*holds, "X" if kind == "press" else "A"])), (100000, state(holds))]
    return [{"offset_us": t, "replace": p} for t, p in pairs]


@dataclass
class Record:
    epoch: str
    key: str | None
    rows: list
    start: int
    result: dict
    reported: bool = False
    cut: bool = False
    live: bool = True

    @property
    def pending(self):
        return self.result["status"] in ("pending", "running")

    @property
    def pressed(self):
        sent = self.result["sent"]
        return bool(sent and active(self.rows[sent - 1]["replace"]))

    @property
    def end(self):
        return self.start + 1_000_000

    def tail(self, t):
        return self.result["status"] == "completed" and not self.cut and t < self.end

    def snapshot(self):
        return ("cancelled" if self.cut else self.result["status"], tuple(self.result["sent_us"]))


class Decisions:
    """Only inputs are the clock, public actions and responses. No server state reads."""

    def __init__(self, port, mutant=""):
        self.port = port
        self.mutant = mutant
        self.epoch = None
        self.holds = []
        self.stack = 0
        self.risk = set()
        self.op = None
        self.tracked = False
        self.closed = False
        self.expired = False
        self.notes = []
        self.saved = None
        self.notice = None

    @property
    def now(self):
        return self.port.us

    def expire(self):
        self.expired = True
        if self.holds or (self.tracked and (self.op.pending or self.op.pressed)) or self.risk:
            self.risk.add("old")
        self.holds = []
        if self.op:
            self.op.live = False

    def ask(self, path, **body):
        epoch = self.op.epoch if path in ("poll", "cancel") else self.epoch
        try:
            reply = self.port.call(path, instance_id=epoch, **body)
        except Fault as exc:
            if str(exc) == "mismatch":
                self.expire()
            raise
        if reply.get("instance_id") != epoch:
            self.risk.add("bad_id")
            self.expire()
            raise Fault("protocol")
        return reply

    def query(self, action, budget=0):
        op = self.op
        if not op.pending:
            return
        require(op.live, "expired")
        args = {"request_id": op.key}
        if action == "poll":
            args["wait_us"] = budget
        r = self.ask(action, **args)
        assert (r["request_id"], r["start_us"], r["total"]) == (op.key, op.start, len(op.rows))
        assert r["sent"] == len(r["sent_us"]) <= r["total"]
        op.result = r

    def read(self, mode):
        op = self.op
        assert op
        if mode == "cancel":
            self.query("cancel")
            op.cut |= op.tail(self.now)
        elif mode in ("poll", "done"):
            self.query("poll")
        else:
            limit = {"wait0": 0, "wait10": 10000}.get(mode)
            deadline = self.now + limit if limit is not None else None
            if op.pending:
                require(limit != 0, "timeout")
                self.query("poll", limit or 30_000_000)
                require(deadline is None or self.now <= deadline, "timeout")
                require(not op.pending, "timeout")
            if op.tail(self.now) and self.mutant != "early":
                target = min(op.end, deadline) if deadline is not None else op.end
                self.port.advance(target - self.now)
                require(self.now >= op.end, "timeout")
        if op.result["status"] == "failed":
            seen = op.reported
            if mode != "done" and mode != "internal":
                op.reported = True
            if mode not in ("poll", "cancel", "done") and (mode != "internal" or not seen):
                op.reported = True

                raise Fault("execution")
        return op.snapshot()

    def check_notice(self):
        if self.notice and not self.notice.reported:
            self.notice.reported = True
            raise Fault("execution")

    def ready(self):
        self.check_notice()
        require(not self.risk, "release")
        require(not self.expired, "expired")
        if self.tracked:
            self.query("poll")
            require(not self.op.pending and not self.op.tail(self.now), "busy")
            self.read("internal")
            require(not self.op.pressed, "release")
            self.tracked = False

    def submit(self, kind, new=None):
        self.ready()
        sync = kind in ("hold", "press", "act")
        require(sync or not self.holds, "busy")
        if new is not None and set(new) == set(self.holds):
            self.holds = new
            return
        rows = commands(kind, new if new is not None else self.holds)
        if not rows:
            self.op = Record(
                self.epoch, None, [], self.now, {"status": "completed", "sent": 0, "sent_us": []}
            )
            self.tracked = True
            return
        args = {"commands": rows}
        if kind == "future":
            args["start_us"] = self.now + 500000
        try:
            r = self.ask("act" if sync else "dispatch", **args)
        except Fault as exc:
            if str(exc) not in ("refused", "mismatch", "protocol", "not_sent"):
                self.risk.add("unknown")
            raise
        if not sync:
            self.op = Record(
                self.epoch,
                r["request_id"],
                rows,
                r["start_us"],
                {"status": "pending", "sent": 0, "sent_us": []},
            )
            self.tracked = True
            return
        if r["status"] != "completed":
            if r["sent"] and active(rows[r["sent"] - 1]["replace"]):
                self.risk.add("pressed")
            if r["status"] == "failed" or kind != "act":
                raise Fault("execution")
        elif new is not None:
            self.holds = new
        elif kind == "act":
            self.port.advance(max(0, r["start_us"] + 1000000 - self.now))

    def stop(self):
        require(not self.expired, "expired")
        self.holds = []
        op = self.op if self.tracked else None
        self.tracked = False
        self.risk.add("stop")
        try:
            self.ask("stop")
        except Fault:
            if op:
                op.live = False
            raise
        self.risk.difference_update(("stop", "pressed", "restore"))
        if op:
            at = self.now
            try:
                self.query("poll")
                op.cut |= op.tail(at)
            except Fault as exc:
                self.notes.append("result:" + str(exc))
            op.live = False
            if self.mutant == "retain" and op.result["status"] == "failed" and not op.reported:
                self.notice = op

    def abort(self):
        if self.expired or "stop" in self.risk:
            return
        need = bool(self.holds or self.risk)
        if self.tracked:
            op = self.op
            try:
                if self.mutant != "blind":
                    self.query("poll")
                if op.pending and not op.pressed and self.mutant != "blind":
                    self.query("cancel")
                need |= op.pending or op.pressed
                if not need:
                    op.cut |= op.tail(self.now)
            except Fault as exc:
                self.notes.append("probe:" + str(exc))
                need = True
        if need and not self.expired:
            self.stop()

    def finish(self):
        self.check_notice()
        require(not self.risk, "release")
        if self.tracked:
            self.read("internal")
            require(not self.op.pressed, "release")
            self.tracked = False
        if self.holds:
            self.submit("hold", [])

    def close(self, cause=None):
        if self.closed:
            return cause
        normal = True
        if cause is None:
            try:
                self.finish()
            except Fault as exc:
                cause = exc
                normal = str(exc) != "release"
        if cause is not None and normal:
            try:
                self.abort()
            except Fault as exc:
                self.notes.append("cleanup:" + str(exc))
        if self.risk or self.holds or (self.tracked and (self.op.pending or self.op.pressed)):
            self.notes.append("release_unconfirmed")
        self.closed = True
        self.holds = []
        if self.op:
            self.op.live = False
        return cause

    def unwind(self, cause):
        while self.stack:
            self.stack -= 1
            if self.holds:
                try:
                    self.submit("hold", self.holds[:-1])
                except Fault as exc:
                    if self.holds:
                        self.holds.pop()
                    self.risk.add("restore")
                    if cause is None or self.mutant == "mask":
                        cause = exc
                    else:
                        self.notes.append("restore:" + str(exc))
        return self.close(cause)

    def action(self, key):
        if key in ("open", "refresh"):
            epoch = self.port.call("status")["instance_id"]
            if self.epoch is not None and epoch != self.epoch:
                self.expire()
            if not self.risk and not (self.expired and self.stack):
                self.epoch = epoch
                self.expired = False
        elif key.startswith("hold"):
            self.submit("hold", self.holds + [key[-1]])
            self.stack += 1
        elif key in ("probe", "set"):
            require(bool(self.holds), "invalid_handle")
            self.submit("hold", self.holds[:-1] + ["X" if key == "probe" else "R"])
        elif key in ("tap", "future", "center", "local", "touch", "press", "act", "retry_input"):
            self.submit("press" if key == "retry_input" else key)
        elif key in ("wait", "wait0", "wait10", "cancel", "poll", "done", "verify"):
            if key == "verify" and self.saved is None:
                return
            result = self.read(key)
            if key.startswith("wait") and result[0] == "completed":
                self.saved = result
            if key == "done":
                return not self.op.pending and not self.op.tail(self.now)
            return result
        elif key == "observe":
            self.port.call("observe")
        elif key == "stop":
            self.stop()
        elif key == "close":
            error = self.close()
            if error:
                raise error
        elif key in ("abort", "ctrl_c"):
            raise Fault(key)
        else:
            raise AssertionError(key)
