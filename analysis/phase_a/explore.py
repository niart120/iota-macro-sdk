"""Phase A: bounded public-API traces on the unmodified SDK. Run via uv run."""

import argparse
import csv
import gzip
import json
from collections import Counter
from contextlib import ExitStack
from itertools import product
from pathlib import Path
from unittest.mock import patch

import httpx

from iota_macro import (
    Game,
    InputExecutionError,
    InputReleaseError,
    IotaError,
    Timeline,
    Timestamp,
    ms,
    time,
)

if __package__:
    from .model import World, neutral
else:
    from model import World, neutral

CLIENT = httpx.Client
ERRORS = (IotaError, RuntimeError, TimeoutError, KeyboardInterrupt)


def sequence(kind):
    seq = Timeline()
    if kind == "center":
        with seq.hold(left_stick=(0, 0)):
            seq.press("A")
            seq.wait(ms(900))
    elif kind == "local":
        seq.wait(ms(1000))
    else:
        seq.press("A")
        seq.wait(ms(900))
    return seq


def describe(exc):
    return {"error": type(exc).__name__, "detail": str(exc), "notes": getattr(exc, "__notes__", [])}


def run(plan, faults, *, world=None):
    w = World(faults) if world is None else world
    flags = set()
    steps = []
    g = op = held = confirmed = first = escaped = None
    hold_epoch = None
    known_epoch = None
    stopped = failed_stop = handled_failure = False
    tests = set()

    def snapshot(step, **details):
        local: dict[str, object] = {"closed": g.closed} if g else {}
        # Diagnostic only. No assertion below reads private SDK fields.
        if g:
            session = g._input
            local.update(
                epoch=session.status.instance_id,
                holds=len(session._holds),
                unconfirmed=sorted(session._risks)
                if hasattr(session, "_risks")
                else session._unconfirmed,
                tracked=session._op is not None,
            )
        if op:
            local.update(cache=op._latest.status, invalid=op._invalid_reason)
        steps.append(dict(step=step, sdk=local, world=w.state(), **details))

    def action(name):
        nonlocal op, held, confirmed, hold_epoch, stopped, failed_stop
        nonlocal known_epoch
        assert g is not None
        if name.startswith("+"):
            w.advance(int(name[1:]) * 1000)
        elif name == "restart":
            w.reboot()
        elif name == "peer":
            w.peer = True  # another client's pending reservation, never owned by this Game
        elif name == "evict":
            w.jobs = {k: j for k, j in w.jobs.items() if not j.end}
        elif name == "disconnect":
            w.disconnected = True
            for job in w.jobs.values():
                if not job.end:
                    job.end = "cancelled"
        elif name == "refresh":
            epoch = g.status().instance_id
            if epoch != known_epoch:
                hold_epoch = None
            known_epoch = epoch
        elif name == "observe":
            g.observe()
        elif name.startswith("hold"):
            held = stack.enter_context(g.hold(name[-1]))
            if hold_epoch is None:
                hold_epoch = w.epoch
        elif name == "set":
            assert held is not None
            held.set("R")
        elif name == "probe":
            assert held is not None
            tests.add("stale_handle")
            try:
                held.set("X")
            except RuntimeError:
                return
            flags.add("stale_handle")
        elif name == "press":
            if op is not None and w.pending:
                tests.add("overlap")
                g.press("X")
                flags.add("overlap")
            else:
                g.press("X")
        elif name == "act":
            g.act(sequence("tap"))
        elif name in ("tap", "center", "local", "future"):
            at = time.now() + ms(500) if name == "future" else None
            op = g.dispatch(sequence(name), at=at)
        elif name in ("poll", "cancel", "wait", "wait10", "wait0"):
            assert op is not None
            before = w.us
            if name == "poll":
                result = op.poll()
            elif name == "cancel":
                result = op.cancel()
            else:
                timeout = {"wait": None, "wait10": ms(10), "wait0": ms(0)}[name]
                if timeout is not None:
                    tests.add("late_success")
                result = op.wait(timeout)
                if timeout is not None and w.us > before + timeout.us:
                    flags.add("late_success")
                if result.status == "completed":
                    confirmed = result
            return f"{result.status} {result.sent}/{result.total}"
        elif name == "done":
            return op.done()
        elif name == "verify":
            if confirmed is None:
                return "no completed result"
            assert op is not None
            tests.add("lost_result")
            try:
                if op.wait() != confirmed:
                    flags.add("lost_result")
            except RuntimeError:
                flags.add("lost_result")
        elif name == "stop":
            stopped = True
            try:
                g.stop()
            except ERRORS:
                failed_stop = True
                raise
            failed_stop = False
        elif name == "retry_input":
            assert failed_stop
            tests.add("unsafe_retry")
            try:
                g.press("X")
            except InputReleaseError:
                return
            flags.add("unsafe_retry")
        elif name == "close":
            g.close()
        elif name == "abort":
            raise ValueError("macro")
        elif name == "ctrl_c":
            raise KeyboardInterrupt("macro")
        else:
            raise AssertionError(name)

    with (
        patch.object(
            httpx, "Client", lambda **kw: CLIENT(**kw, transport=httpx.MockTransport(w.handle))
        ),
        patch.object(time, "now", lambda: Timestamp(w.us)),
        patch.object(time, "time", w),
    ):
        try:
            with ExitStack() as stack:
                g = stack.enter_context(Game())
                known_epoch = str(w.epoch)
                snapshot("open")
                try:
                    for token in plan:
                        name = w.step = token.rstrip("?")
                        try:
                            outcome = action(name)
                            snapshot(token, result=outcome)
                        except ERRORS as exc:
                            snapshot(token, **describe(exc))
                            if not token.endswith("?"):
                                raise
                            if isinstance(exc, InputExecutionError):
                                handled_failure = True
                except (ValueError, *ERRORS) as exc:
                    first = exc
                    raise
                finally:
                    w.step = "exit"
        except (ValueError, *ERRORS) as exc:
            escaped = exc
        snapshot("exit", **(describe(escaped) if escaped else {}))

    if g:
        tests.add("open_client")
        if not g.closed:
            flags.add("open_client")
    if first is not None:
        tests.add("masked")
        if first is not escaped:
            flags.add("masked")
    if handled_failure:
        tests.add("rethrow")
        if isinstance(escaped, InputExecutionError) and first is None:
            flags.add("rethrow")
    if stopped and held:
        tests.add("restore_after_stop")
    if held and not stopped:
        tests.add("foreign_restore")
    if not escaped:
        tests.update(("silent_pad", "silent_queue"))
        if not neutral(w.pad):
            flags.add("silent_pad")
        if w.pending:
            flags.add("silent_queue")
        if op and op.request_id in w.jobs and not stopped and "cancel" not in plan:
            job = w.jobs[op.request_id]
            if job.end == "completed":
                tests.add("early_tail")
                if w.us < op.ends_at.us:
                    flags.add("early_tail")
    elif first is not None and not isinstance(escaped, InputReleaseError) and not w.disconnected:
        tests.add("residue_no_note")
        if (w.pending or not neutral(w.pad)) and not getattr(escaped, "__notes__", []):
            flags.add("residue_no_note")
    # In these plans B only originates from the first hold. Check its generation
    # at send time, independently of later status refreshes and handle invalidation.
    b_epoch = None
    for event in w.log:
        if event["path"] == "act" and event.get("reply", {}).get("sent", 0) > 0:
            if event["step"] == "holdB":
                b_epoch = event["before"]["epoch"]
            elif b_epoch is not None and event["step"] in ("holdA", "press", "act"):
                tests.add("stale_merge")
                sent = event["body"]["commands"][: event["reply"]["sent"]]
                if b_epoch != event["before"]["epoch"] and any(
                    "B" in row["replace"].get("buttons", []) for row in sent
                ):
                    flags.add("stale_merge")
        if event["step"] not in ("exit", "close") or "reply" not in event:
            continue
        state = event["before"]
        if event["path"] == "act" and event["reply"].get("sent", 0) > 0:
            if stopped and held:
                flags.add("restore_after_stop")
            if held and not stopped and hold_epoch is not None and hold_epoch != state["epoch"]:
                flags.add("foreign_restore")
        if event["path"] == "stop":
            tests.update(("foreign_stop", "idle_stop"))
            if state["epoch"] != 0 and event["fault"] == "restart":
                flags.add("foreign_stop")
            elif neutral(state["pad"]) and not state["pending"]:
                flags.add("idle_stop")
                if state["peer"]:
                    flags.add("peer_cancelled")
    for index, event in enumerate(w.log):
        if event["path"] in ("dispatch", "act") and event["fault"] in (
            "accepted",
            "lost",
            "broken",
            "interrupt",
        ):
            tests.add("auto_replay")
            if any(
                other["path"] == event["path"]
                and other["body"] == event["body"]
                and other["step"] in ("exit", "close")
                for other in w.log[index + 1 :]
            ):
                flags.add("auto_replay")
    if w.pending and not w.disconnected:
        # Inspect what the server will execute after the SDK has returned.
        w.advance(2_000_000)
        snapshot("after+2000")
    if "peer" in plan:
        tests.add("peer_cancelled")
    assert flags <= tests
    return {
        "plan": " ".join(plan),
        "faults": faults,
        "flags": sorted(flags),
        "checks": sorted(tests),
        "steps": steps,
        "http": w.log,
        "sent": w.sent,
    }


def plans():
    # Complete cross products within each family. No random sampling.
    for holds, change, end in product(
        ("holdB", "holdB holdA", "holdB holdB", "holdB set"),
        ("", "restart", "restart refresh", "disconnect refresh", "stop probe"),
        ("", "abort", "ctrl_c", "observe", "close"),
    ):
        yield "holds", f"{holds} {change} {end}"
    for start, delay, query, end in product(
        ("tap", "future", "local", "center"),
        (0, 99, 100, 101, 499, 500, 600, 999, 1000, 1500),
        ("", "poll", "cancel", "wait0?", "wait10?", "wait", "press?"),
        ("", "abort", "peer abort", "stop", "close"),
    ):
        yield "times", f"{start} +{delay} {query} {end}"
    for work, change, end in product(
        ("holdB", "holdB holdA", "future", "tap", "tap +200", "tap +1000", "local"),
        ("restart", "restart refresh", "disconnect refresh", "refresh"),
        ("", "abort", "close", "press?", "observe"),
    ):
        yield "change", f"{work} {change} {end}"
    for work, change, end in product(
        ("holdB", "holdB holdA", "tap", "future", "tap +200", "act"),
        ("", "refresh", "poll", "refresh press?"),
        ("", "abort", "close"),
    ):
        if change != "poll" or work.startswith(("tap", "future")):
            yield "new_first", f"restart {work} {change} {end}"
    for start, query, end in product(
        ("tap +1000", "tap +1000 poll", "tap cancel"),
        ("poll", "cancel", "wait"),
        ("", "abort", "stop"),
    ):
        yield "history", f"{start} evict {query}? {end}"
    for start, command, end in product(
        ("tap", "future", "tap +1000"), ("poll", "wait", "cancel"), ("", "abort", "refresh")
    ):
        yield "old_id", f"{start} restart {command} {end}"
    for refresh, work, end in product(
        ("", "refresh"), ("press", "act", "holdA"), ("", "abort", "refresh", "refresh abort")
    ):
        yield "mixed", f"holdB restart {refresh} {work} {end}"
    for initial, steps in product(("tap", "tap +100", "tap +1000"), range(4)):
        for ops in product(("poll", "cancel", "wait10?", "stop", "+100"), repeat=steps):
            yield "words", " ".join((initial, *ops))
    for case in (
        "",
        "abort",
        "observe",
        "press",
        "act",
        "holdB set press",
        "holdB act",
        "holdB tap",
        "tap wait verify",
        "tap wait press stop verify",
        "tap wait stop verify",
        "tap wait refresh verify",
        "tap wait10? wait",
        "tap poll +1000 wait0?",
        "tap stop poll",
        "future cancel press",
        "holdB holdA stop probe",
        "future stop",
        "local abort",
        "local stop",
        "holdB holdA abort",
        "holdB holdA",
        "holdB holdA observe",
        "tap abort",
        "tap +200 abort",
        "future abort",
        "tap +200 poll abort",
        "tap +1000 stop",
        "future refresh abort",
        "tap +1000 poll wait",
        "tap wait",
        "tap wait10?",
        "holdB stop",
        "tap cancel",
        "tap poll",
        "tap +200 cancel",
        "tap close",
    ):
        yield "seeds", case


def cases():
    for group, line in plans():
        plan = line.split()
        base = run(plan, {})
        yield group, base
        if group != "seeds":
            continue
        # Inject one fault at every reached baseline HTTP boundary, including shutdown.
        for event in base["http"]:
            n, path = event["n"], event["path"]
            kinds = ["before", "lost", "broken", "interrupt", "restart", "offline"]
            if path in ("act", "dispatch"):
                kinds += ["reject", "fail0", "cancel0"]
                if path == "act" and len(event["body"]["commands"]) > 1:
                    kinds.append("accepted")
                if len(event["body"]["commands"]) > 1:
                    kinds += ["fail1", "cancel1"]
            if path == "poll":
                kinds.append("late")
            for kind in kinds:
                trace = run(plan, {n: kind})
                assert trace["http"][n - 1]["path"] == path
                yield "single", trace
                # Additional fault on an actual cleanup request caused by the first.
                if kind in ("lost", "before", "interrupt", "accepted"):
                    for after in trace["http"][n:]:
                        if after["step"] == "exit":
                            for second in ("lost", "restart", "interrupt"):
                                yield "double", run(plan, {n: kind, after["n"]: second})
    for start, fault in product(
        ("holdB holdA", "future", "tap", "local"), ("before", "lost", "broken", "interrupt")
    ):
        prefix = start.split()
        target = next(e["n"] for e in run(prefix + ["stop"], {})["http"] if e["path"] == "stop")
        suffix = (
            "stop? probe retry_input stop press"
            if start.startswith("hold")
            else "stop? retry_input stop press"
        )
        yield "recover", run(prefix + suffix.split(), {target: fault})
    for mid, fault in product(("", "press"), ("before", "lost", "broken", "interrupt")):
        plan = f"tap wait {mid} stop? stop verify".split()
        yield "confirmed", run(plan, {4 + bool(mid): fault})
    for work, fault, end in product(
        ("tap wait?", "tap poll", "tap wait? press?", "act?", "press?"),
        ("fail0", "fail1", "cancel0", "cancel1"),
        ("", "abort", "stop"),
    ):
        yield "terminal", run((work + " " + end).split(), {2: fault})
    for start, fault in product(
        ("tap", "future", "holdB", "press", "act"),
        ("before", "lost", "accepted", "interrupt", "broken"),
    ):
        if fault != "accepted" or start in ("press", "act"):
            yield "caught", run([start + "?"], {2: fault})


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--case", type=int, help="re-execute a numbered case from the stored traces"
    )
    parser.add_argument("--out", type=Path, default=Path("dist/phase-a"))
    parser.add_argument(
        "--replay", help="space-separated action tokens, e.g. 'restart tap refresh'"
    )
    parser.add_argument("--fault", action="append", default=[], help="e.g. 2:lost")
    args = parser.parse_args()
    if args.case is not None:
        with gzip.open(args.out / "traces.jsonl.gz", "rt", encoding="utf-8") as stream:
            for line in stream:
                saved = json.loads(line)
                if saved["id"] == args.case:
                    replay = run(
                        saved["plan"].split(), {int(k): v for k, v in saved["faults"].items()}
                    )
                    print(json.dumps(replay, indent=2))
                    return
        parser.error("unknown case number")
    if args.replay is not None:
        faults = {int(n): k for n, k in (v.split(":") for v in args.fault)}
        print(json.dumps(run(args.replay.split(), faults), indent=2))
        return

    args.out.mkdir(parents=True, exist_ok=True)
    groups, counts, checks, matrix, calls = (Counter() for _ in range(5))
    unique = set()
    examples = {}
    flagged = 0
    with (
        gzip.GzipFile(filename=str(args.out / "traces.jsonl.gz"), mode="wb", mtime=0) as out,
        (args.out / "index.csv").open("w", newline="", encoding="utf-8-sig") as sheet,
    ):
        table = csv.writer(sheet)
        table.writerow(
            [
                "id",
                "group",
                "plan",
                "faults",
                "flags",
                "exit",
                "exit_us",
                "epoch",
                "pad",
                "pending",
                "http",
            ]
        )
        for group, row in cases():
            key = row["plan"], tuple(sorted(row["faults"].items()))
            if key in unique:
                continue
            assert all(row["http"][n - 1]["fault"] == kind for n, kind in key[1])
            unique.add(key)
            groups[group] += 1
            counts.update(row["flags"])
            checks.update(row["checks"])
            row.update(id=len(unique), group=group)
            end = next(item for item in row["steps"] if item["step"] == "exit")
            world = end["world"]
            table.writerow(
                [
                    row["id"],
                    group,
                    row["plan"],
                    " ".join(f"{n}:{v}" for n, v in key[1]),
                    " ".join(row["flags"]),
                    end.get("error", "ok"),
                    world["t"],
                    world["epoch"],
                    json.dumps(world["pad"]),
                    world["pending"],
                    " ".join(e["path"] for e in row["http"]),
                ]
            )
            flagged += bool(row["flags"])
            for e in row["http"]:
                calls[e["path"]] += 1
                if e["fault"]:
                    matrix[e["path"] + "/" + e["fault"]] += 1
            for flag in row["flags"]:
                score = (len(row["faults"]), len(row["plan"].split()), len(row["http"]))
                if flag not in examples or score < examples[flag][0]:
                    examples[flag] = score, row
            out.write((json.dumps(row, separators=(",", ":")) + "\n").encode())
    report = {
        "cases": len(unique),
        "flagged": flagged,
        "groups": groups,
        "calls": calls,
        "injections": matrix,
        "checks": checks,
        "hits": counts,
        "examples": {
            k: {"id": v["id"], "plan": v["plan"], "faults": v["faults"]}
            for k, (_, v) in examples.items()
        },
    }
    result = json.dumps(report, indent=2, sort_keys=True)
    (args.out / "summary.json").write_text(result + "\n", encoding="utf-8")
    print(result)


if __name__ == "__main__":
    main()
