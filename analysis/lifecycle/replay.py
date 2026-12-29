"""Run the actual SDK against the Phase D server, not its SDK decision model."""

import csv
import gzip
import json
from collections import Counter
from pathlib import Path

import httpx

from analysis.phase_a.explore import run
from analysis.phase_a.model import neutral, problem
from analysis.phase_d.check import schedule
from analysis.phase_d.machine import Fault, Lab

DIST = Path(__file__).resolve().parents[2] / "dist"
OUT = DIST / "lifecycle"


class Server(Lab):
    def handle(self, request):
        path = request.url.path.rsplit("/", 1)[1]
        try:
            data = self.call(path, **json.loads(request.content))
        except Fault as exc:
            event = self.log[-1]
            kind = str(exc)
            if kind == "mismatch":
                return problem(409, "instance_mismatch")
            if kind == "refused":
                return problem(409, "disconnected")
            if kind == "history":
                return problem(404, "request_not_found")
            if kind == "interrupt":
                raise KeyboardInterrupt("interrupted after acceptance") from exc
            if self.outage or event["fault"] == "before":
                raise httpx.ConnectError("connection not established") from exc
            if event["fault"] == "broken":
                return httpx.Response(200, content=b"{")
            assert kind == "transport"
            raise httpx.ReadError("no response") from exc
        finally:
            # Phase A checks commands applied by the server, even on response loss.
            if self.log and "result" in self.log[-1]:
                self.log[-1]["reply"] = self.log[-1]["result"]
        return httpx.Response(200, json=data)


def replay(plan, faults, delay=0):
    server = Server(faults, delay)
    row = run(plan.split(), faults, world=server)
    exit_step = next(s for s in row["steps"] if s["step"] == "exit")
    end = exit_step["world"]
    notes = exit_step.get("notes", [])
    error = exit_step.get("error")
    missing = sorted(set(faults) - {e["site"] for e in server.log})
    issues = set(row["flags"])
    # Additional checks are based on the HTTP log and the public outcomes.
    observed = any(
        s.get("error") == "InputExecutionError" or str(s.get("result", "")).startswith("failed ")
        for s in row["steps"]
    ) or any("execution failure" in n or "Input failed:" in n for n in notes)
    for e in server.log:
        if e["path"] in ("observe", "status"):
            continue
        if e["applied"] and e["body"]["instance_id"] != str(e["before"]["epoch"]):
            issues.add("wrong_generation")
        if (
            e.get("received")
            and e["fault"] not in ("wrong", "missing")
            and e["result"].get("status") == "failed"
            and not observed
        ):
            issues.add("failure_not_reported")
        if (
            e["path"] in ("act", "dispatch")
            and e["fault"]
            in (
                "defer",
                "accepted",
                "lost",
                "broken",
                "interrupt",
                "wrong",
                "missing",
            )
            and (
                not error
                or (error != "InputReleaseError" and not any("unconfirmed" in n for n in notes))
            )
        ):
            issues.add("unknown_silent")
    stops = [e for e in server.log if e["step"] in ("exit", "close") and e["path"] == "stop"]
    # A restore may be the first call to a restarted server while the SDK
    # still owns a hold on the previous instance. Inspect the whole history.
    submissions = [e for e in server.log if e["path"] in ("act", "dispatch")]
    if (
        stops
        and any(e["fault"] == "before" for e in submissions)
        and not any(e["applied"] for e in submissions)
    ):
        issues.add("unsent_stop")
    if "idle_stop" in issues:
        if any(e["fault"] == "defer" for e in submissions):
            idle_reason = "deferred"
        elif any(e["fault"] in ("lost", "interrupt", "broken", "accepted") for e in submissions):
            idle_reason = "unknown_submission"
        elif "evict" in plan:
            idle_reason = "history"
        elif any(e["path"] in ("poll", "cancel") and e["fault"] for e in server.log):
            idle_reason = "unknown_progress"
        else:
            idle_reason = "race_or_other"
    else:
        idle_reason = None
    # Phase A already advances the clock for a live queue. Deliver a withheld request
    # only after observing the public exit, without replacing the original snapshot.
    for path, body in server.backlog:
        if body["instance_id"] == str(server.epoch):
            server.reply(path, body, "accepted")
    if server.backlog:
        server.advance(2_000_000)
    row.update(
        idle_reason=idle_reason,
        delay_us=delay,
        missing=missing,
        flags=sorted(issues),
        exit=error or "ok",
        notes=notes,
        end=end,
        after=server.state(),
        stops=len(stops),
    )
    return row


def traces(name):
    with gzip.open(DIST / name, "rt") as f:
        for line in f:
            yield json.loads(line)


def batch(name, source):
    counts, flags, checks, missed, exits = (Counter() for _ in range(5))
    idle = Counter()
    failures = []
    with (
        gzip.GzipFile(filename=str(OUT / (name + ".jsonl.gz")), mode="wb", mtime=0) as trace,
        (OUT / (name + ".csv")).open("w", newline="", encoding="utf-8-sig") as f,
    ):
        table = csv.writer(f, lineterminator="\n")
        table.writerow(
            [
                "id",
                "plan",
                "faults",
                "missing",
                "flags",
                "exit",
                "notes",
                "pending",
                "neutral",
                "peer",
                "stops",
                "http",
            ]
        )
        for i, old in enumerate(source, 1):
            faults = schedule(old) if name == "baseline" else old["faults"]
            r = replay(old["plan"], faults)
            r["id"] = i
            counts["cases"] += 1
            if r["missing"]:
                counts["incomplete"] += 1
                missed.update(r["missing"])
            else:
                counts["comparable"] += 1
                flags.update(r["flags"])
                if r["idle_reason"]:
                    idle[r["idle_reason"]] += 1
                checks.update(r["checks"])
                exits[r["exit"]] += 1
            if set(r["flags"]) - {"idle_stop"}:
                failures.append(i)
            end = r["end"]
            table.writerow(
                [
                    i,
                    r["plan"],
                    json.dumps(faults),
                    " ".join(r["missing"]),
                    " ".join(r["flags"]),
                    r["exit"],
                    " ".join(r["notes"]),
                    end["pending"],
                    neutral(end["pad"]),
                    end["peer"],
                    r["stops"],
                    " ".join(e["site"] for e in r["http"]),
                ]
            )
            trace.write((json.dumps(r, separators=(",", ":")) + "\n").encode())
    return {
        **counts,
        "idle": idle,
        "flags": flags,
        "missing": missed,
        "checks": checks,
        "exits": exits,
        "failures": failures,
    }


def delays(trace):
    result = {}
    with (DIST.parent / "docs/history/phase-c-cleanup.csv").open(encoding="utf-8-sig") as f:
        plans = list(csv.DictReader(f))
    assert len(plans) == 280
    for delay in (0, 1, 499, 500, 600, 999, 1000, 10000):
        counts = Counter(stop=0, idle=0, stuck=0)
        for old in plans:
            plan = old["plan"]
            r = replay(plan, {}, delay)
            lost = replay(plan, {"exit/stop/1": "before"}, delay)
            for row in (r, lost):
                trace.write((json.dumps(row, separators=(",", ":")) + "\n").encode())
            counts["stop"] += not r["end"]["peer"]
            counts["idle"] += "peer_cancelled" in r["flags"]
            counts["stuck"] += not neutral(lost["after"]["pad"])
            if not neutral(lost["after"]["pad"]):
                assert any("unconfirmed" in note for note in lost["notes"])
            assert (
                r["exit"] == "ValueError" and neutral(r["end"]["pad"]) and not r["end"]["pending"]
            )
            if not delay:
                paths = []
                for e in r["http"]:
                    if e["step"] == "exit":
                        paths.append(e["path"])
                        if e["path"] == "stop":
                            break
                assert (" ".join(paths) or "-") == old["P2"]
        result[str(delay)] = counts
    return result


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    report = {
        "baseline": batch("baseline", traces("phase-a/traces.jsonl.gz")),
        "additional": batch("additional", traces("phase-d/additional.jsonl.gz")),
    }
    with gzip.GzipFile(filename=str(OUT / "delays.jsonl.gz"), mode="wb", mtime=0) as trace:
        report["delays"] = delays(trace)
    text = json.dumps(report, indent=2, sort_keys=True)
    (OUT / "summary.json").write_text(text + "\n")
    print(text)
    assert report["baseline"]["cases"] == 4581 and report["additional"]["cases"] == 3928
    assert (
        report["delays"]
        == json.loads((DIST / "phase-d/summary.json").read_text())["experiments"]["peer_delay_us"]
    )
    assert not report["baseline"]["failures"] and not report["additional"]["failures"]
