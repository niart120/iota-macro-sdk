"""Replay Phase A by semantic fault site. Run as python -m analysis.phase_d.check."""

import argparse
import csv
import gzip
import json
from collections import Counter
from pathlib import Path

from analysis.phase_a.model import START, neutral
from analysis.phase_d.machine import Decisions, Fault, Lab

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
OUT = ROOT / "dist/phase-d"
OLD = ROOT / "dist/phase-a/traces.jsonl.gz"


def schedule(trace):
    seen = Counter()
    faults = {}
    for e in trace["http"]:
        pair = e["step"], e["path"]
        seen[pair] += 1
        if e["fault"]:
            faults[f"{pair[0]}/{pair[1]}/{seen[pair]}"] = e["fault"]
    assert len(faults) == len(trace["faults"])
    return faults


def run(plan, faults=None, delay=0, mutant=""):
    w = Lab(faults or {}, delay, mutant != "unguarded")
    m = Decisions(w, mutant)
    flags = set()
    checks = set()
    events = []
    primary = None
    handled = False
    explicit = False
    held = False
    failed_stop = False

    def check(key, bad):
        checks.add(key)
        if bad:
            flags.add(key)

    for token in ["open", *plan.split()]:
        name = w.step = token.rstrip("?")
        before = w.state()
        output = None
        error = None
        saved = m.saved
        try:
            if name.startswith("+"):
                w.advance(int(name[1:]) * 1000)
            elif name == "restart":
                w.reboot()
            elif name == "peer":
                w.peer = True
            elif name == "evict":
                w.jobs = {k: j for k, j in w.jobs.items() if not j.end}
            elif name == "disconnect":
                w.disconnected = True
                for j in w.jobs.values():
                    if not j.end:
                        j.end = "cancelled"
            else:
                explicit |= name == "stop"
                output = m.action(name)
                held |= name.startswith("hold")
        except Fault as exc:
            error = str(exc)
            if not (
                token.endswith("?")
                or (name == "probe" and error == "invalid_handle")
                or (name == "retry_input" and error == "release")
            ):
                primary = exc
            else:
                handled |= error == "execution"
        if name == "stop":
            failed_stop = bool(error)
        if name == "probe":
            check("stale_handle", error is None)
        if name == "retry_input" and failed_stop:
            check("unsafe_retry", error is None)
        if name == "press" and before["pending"]:
            check("overlap", error is None)
        if name == "verify" and saved is not None:
            check("lost_result", output != saved)
        if name in ("wait0", "wait10"):
            check("late_success", not error and w.us - START - before["t"] > int(name[4:]) * 1000)
        events.append(
            {
                "action": token,
                "error": error,
                "out": output,
                "t": w.us - START,
                "risk": sorted(m.risk),
                "epoch": m.epoch,
            }
        )
        if primary:
            break
    w.step = "exit"
    escaped = m.unwind(primary)
    end = w.state()
    if primary is not None:
        check("masked", primary is not escaped)
    if handled:
        check("rethrow", primary is None and str(escaped) == "execution")
    if not events[0]["error"]:
        check("open_client", not m.closed)
    if not escaped:
        check("silent_pad", not neutral(w.pad))
        check("silent_queue", bool(w.pending))
        if m.op and not explicit and "cancel" not in plan:
            job = w.jobs.get(m.op.key)
            if m.op.key is None or (job and job.end == "completed"):
                check("early_tail", w.us < m.op.end)
    elif primary and str(escaped) != "release" and not w.disconnected:
        check(
            "residue_no_note",
            (w.pending or not neutral(w.pad)) and "release_unconfirmed" not in m.notes,
        )

    if held:
        checks.add("restore_after_stop" if explicit else "foreign_restore")
    if "peer" in plan:
        checks.add("peer_cancelled")
    hold_epoch = None
    for i, e in enumerate(w.log):
        state = e["before"]
        path = e["path"]
        cleanup = e["step"] in ("exit", "close")
        if path in ("act", "dispatch") and e["fault"] in (
            "accepted",
            "lost",
            "broken",
            "interrupt",
            "defer",
            "missing",
            "wrong",
        ):
            check(
                "auto_replay",
                any(
                    q["step"] in ("exit", "close") and q["body"] == e["body"] and q["path"] == path
                    for q in w.log[i + 1 :]
                ),
            )
        if path == "act" and e.get("result", {}).get("sent", 0):
            if e["step"] == "holdB" and hold_epoch is None:
                hold_epoch = state["epoch"]
            elif hold_epoch is not None and e["step"] in ("holdA", "press", "act"):
                check(
                    "stale_merge",
                    hold_epoch != state["epoch"]
                    and any(
                        "B" in c["replace"].get("buttons", [])
                        for c in e["body"]["commands"][: e["result"]["sent"]]
                    ),
                )
            if cleanup and held:
                if explicit:
                    flags.add("restore_after_stop")
                elif hold_epoch is not None and hold_epoch != state["epoch"]:
                    flags.add("foreign_restore")
        if path == "stop" and cleanup:
            foreign = e["body"]["instance_id"] != str(state["epoch"])
            check("foreign_stop", foreign and e["applied"])
            idle = e["applied"] and not foreign and neutral(state["pad"]) and not state["pending"]
            check("idle_stop", idle)
            if idle and state["peer"]:
                check("peer_cancelled", True)
    assert flags <= checks
    # Additional monitors use observations, not the decision model's risk bits.
    extra = []
    for e in w.log:
        if (
            e["path"] not in ("status", "observe")
            and e["applied"]
            and e["body"]["instance_id"] != str(e["before"]["epoch"])
        ):
            extra.append("wrong_generation")
        if (
            e["path"] in ("act", "dispatch")
            and e["fault"]
            in (
                "before",
                "offline",
                "accepted",
                "lost",
                "interrupt",
                "broken",
                "defer",
                "wrong",
                "missing",
            )
            and not (
                e.get("reject") or e.get("received") and e["fault"] not in ("wrong", "missing")
            )
            and (
                not escaped or ("release_unconfirmed" not in m.notes and str(escaped) != "release")
            )
        ):
            extra.append("unknown_silent")
    # A verified failure silently detached by stop() is invisible to Phase A's rethrow test.
    if (
        not escaped
        and any(e.get("received") and e.get("result", {}).get("status") == "failed" for e in w.log)
        and not any(
            e["error"] == "execution" or isinstance(e["out"], tuple) and e["out"][0] == "failed"
            for e in events
        )
    ):
        extra.append("failure_not_reported")
    if w.disconnected and not neutral(w.pad):
        extra.append("device_unknown")
    n = len(w.sent)
    for path, body in w.backlog:
        if body["instance_id"] == str(w.epoch):
            w.reply(path, body, "accepted")
    w.advance(2000000)
    if len(w.sent) > n:
        extra.append("later_send")
    if not w.disconnected and not neutral(w.pad):
        extra.append("residue_2s")
    return {
        "plan": plan,
        "faults": faults or {},
        "delay": delay,
        "missing": sorted(set(faults or {}) - {e["site"] for e in w.log}),
        "flags": sorted(flags),
        "checks": sorted(checks),
        "extra": sorted(set(extra)),
        "events": events,
        "http": w.log,
        "exit": str(escaped) if escaped else "ok",
        "notes": m.notes,
        "end": end,
        "after": w.state(),
        "sent": w.sent,
    }


def baseline():
    with gzip.open(OLD, "rt") as stream:
        for raw in stream:
            old = json.loads(raw)
            row = run(old["plan"], schedule(old))
            row.update(id=old["id"], group=old["group"], original=old["flags"])
            yield row


def explore(plans):
    seen = set()
    for plan in plans:
        for index, e in enumerate(run(plan)["http"]):
            kinds = ["before", "offline", "lost", "interrupt", "restart", "broken"]
            if e["path"] not in ("status", "observe"):
                kinds += ["missing", "wrong"]
            if e["path"] in ("act", "dispatch"):
                kinds += ["defer", "reject", "cancel0", "fail0"]
                if len(e["body"]["commands"]) > 1:
                    kinds += ["cancel1", "fail1"]
                    if e["path"] == "act":
                        kinds += ["accepted"]
            if e["path"] == "poll":
                kinds += ["late"]
            for fault in kinds:
                first = {e["site"]: fault}
                one = run(plan, first)
                assert not one["missing"]
                yield one
                for q in one["http"][index + 1 :]:
                    if q["step"] not in ("close", "exit"):
                        continue
                    for f in ("lost", "before", "restart", "interrupt"):
                        both = {**first, q["site"]: f}
                        code = (plan, *both.items())
                        if code in seen:
                            continue
                        seen.add(code)
                        two = run(plan, both)
                        assert not two["missing"]
                        yield two


def totals(rows):
    return {
        "count": len(rows),
        "flagged": sum(bool(r["flags"]) for r in rows),
        "hits": Counter(k for r in rows for k in r["flags"]),
        "checks": Counter(k for r in rows for k in r["checks"]),
        "extra": Counter(k for r in rows for k in r["extra"]),
        "exits": Counter(r["exit"] for r in rows),
        "applied_stop": sum(
            e["path"] == "stop" and e["applied"] and e["step"] in ("exit", "close")
            for r in rows
            for e in r["http"]
        ),
    }


def summarize(rows):
    old = json.loads((HERE.parent / "phase_a/summary.json").read_text())
    assert len(rows) == old["cases"]
    assert Counter(k for r in rows for k in r["original"]) == old["hits"]
    assert sum(bool(r["original"]) for r in rows) == old["flagged"]
    exact = [r for r in rows if not r["missing"]]
    hit = [r for r in rows if r["original"]]
    return {
        "all_schedules": totals(rows),
        "injected": totals(exact),
        "missing": Counter(k for r in rows for k in r["missing"]),
        "old_flagged": Counter(
            ("missing" if r["missing"] else "full") + ("_flagged" if r["flags"] else "_clear")
            for r in hit
        ),
        "newly_flagged": [r["id"] for r in exact if r["flags"] and not r["original"]],
        "by_flag": {
            k: {
                "old": old["hits"].get(k, 0),
                "full": sum(k in r["original"] for r in exact),
                "persists": sum(k in r["original"] and k in r["flags"] for r in exact),
                "new": sum(k not in r["original"] and k in r["flags"] for r in exact),
                "missing": sum(k in r["original"] and bool(r["missing"]) for r in hit),
            }
            for k in old["checks"]
        },
    }


def save(name, rows):
    with gzip.GzipFile(filename=str(OUT / (name + ".jsonl.gz")), mode="wb", mtime=0) as output:
        for r in rows:
            output.write((json.dumps(r, separators=(",", ":")) + "\n").encode())
    with (OUT / (name + ".csv")).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(
            [
                "id",
                "delay_us",
                "plan",
                "faults",
                "missing",
                "old",
                "flags",
                "exit",
                "notes",
                "extra",
                "pending",
                "neutral",
                "http",
            ]
        )
        for i, r in enumerate(rows, 1):
            writer.writerow(
                [
                    r.get("id", i),
                    r["delay"],
                    r["plan"],
                    " ".join(k + ":" + v for k, v in r["faults"].items()),
                    " ".join(r["missing"]),
                    " ".join(r.get("original", [])),
                    " ".join(r["flags"]),
                    r["exit"],
                    " ".join(r["notes"]),
                    " ".join(r["extra"]),
                    r["end"]["pending"],
                    neutral(r["end"]["pad"]),
                    " ".join(e["site"] for e in r["http"]),
                ]
            )


def experiments(rows):
    # Cross-check P2 against the independent Phase C spreadsheet.
    peers = {r["id"]: r for r in rows if "peer" in r["plan"].split()}
    with (ROOT / "docs/history/phase-c-cleanup.csv").open(encoding="utf-8-sig") as f:
        for old in csv.DictReader(f):
            r = peers[int(old["id"])]
            paths = []
            for e in r["http"]:
                if e["step"] == "exit":
                    paths.append(e["path"])
                    if e["path"] == "stop":
                        break
            assert (" ".join(paths) or "-") == old["P2"], (old, r)
            drop = run(r["plan"], {"exit/stop/1": "before"})
            assert int("residue_2s" in drop["extra"]) == int(
                old["P2_residue_if_stop_not_delivered"]
            )
    assert len(peers) == 280
    # Deliberately violate a rule. Confirm that the oracle catches a witness.
    negatives = {}
    for case, mutant, expected in [
        (3717, "unguarded", "foreign_stop"),
        (173, "blind", "peer_cancelled"),
        (3380, "mask", "masked"),
        (1736, "unguarded", "stale_merge"),
        (32, "unguarded", "foreign_restore"),
        (141, "early", "early_tail"),
    ]:
        source = rows[case - 1]
        r = run(source["plan"], source["faults"], mutant=mutant)
        assert expected in r["flags"] and expected not in source["flags"], (case, r)
        negatives[str(case)] = expected
    # Distinguish speculative improvements from the design under test.
    by_reason = Counter()
    counterfactual = []
    for r in rows:
        if r["missing"]:
            continue
        if "idle_stop" in r["flags"]:
            sites = [
                (k, v) for k, v in r["faults"].items() if k.split("/")[1] in ("act", "dispatch")
            ]
            if not sites:
                assert "evict" in r["plan"]
                by_reason["eviction"] += 1
            else:
                site, fault = sites[-1]
                reason = (
                    "not_sent"
                    if fault == "before"
                    else ("restore" if site.startswith("exit/") else "sync")
                )
                by_reason[reason] += 1
        altered = {
            k: ("proven_unsent" if v == "before" and k.split("/")[1] in ("act", "dispatch") else v)
            for k, v in r["faults"].items()
        }
        counterfactual.append(run(r["plan"], altered) if altered != r["faults"] else r)
    assert all(len(r["missing"]) == 0 or r["missing"] == ["exit/stop/1"] for r in counterfactual)
    # The same 280 initial states, with one delay per cleanup request.
    timing = {}
    for us in (0, 1, 499, 500, 600, 999, 1000, 10000):
        batch = [run(r["plan"], delay=us) for r in peers.values()]
        failed = [run(r["plan"], {"exit/stop/1": "before"}, us) for r in peers.values()]
        timing[str(us)] = {
            "stop": sum(not r["end"]["peer"] for r in batch),
            "idle": sum("peer_cancelled" in r["flags"] for r in batch),
            "stuck": sum("residue_2s" in r["extra"] for r in failed),
        }
    specific = [
        ("tap +99 peer abort", {}, 600, "peer_cancelled"),
        ("future +499 peer abort", {"exit/stop/1": "before"}, 600, "residue_2s"),
        ("holdB", {"holdB/act/1": "defer"}, 0, "later_send"),
        ("tap +1000 evict peer abort", {}, 0, "peer_cancelled"),
        ("peer press", {"press/act/1": "before"}, 0, "peer_cancelled"),
        ("tap +1000 peer abort", {"exit/poll/1": "lost"}, 0, "peer_cancelled"),
        ("tap done stop", {"tap/dispatch/1": "fail0"}, 0, "failure_not_reported"),
        ("holdB disconnect refresh abort", {}, 0, "device_unknown"),
    ]
    examples = []
    for plan, faults, delay, expect in specific:
        r = run(plan, faults, delay)
        assert not r["missing"] and expect in r["flags"] + r["extra"]
        examples.append(r)
    for failure in ("device0", "device1"):
        case = {"tap/dispatch/1": failure}
        plan = "tap +1000 stop"
        r = run(plan, case)
        assert r["http"][-2]["disconnected"] and r["http"][-1]["result"]["status"] == "failed"
        assert r["extra"] == ["failure_not_reported"]
        examples.append(r)
        assert run(plan, case, mutant="retain")["exit"] == "execution"
        assert run(plan + " wait?", case, mutant="retain")["exit"] == "ok"
        assert run(plan + " press", case, mutant="retain")["exit"] == "execution"
    save("witnesses", examples)
    # Controls for intended behavior, including paths missing from Phase A.
    assert run("touch cancel")["exit"] == "release"
    assert run("center +100 cancel")["exit"] == "ok"
    assert run("local restart refresh")["end"]["t"] == 1000000
    assert run("tap +100 poll restart refresh")["end"]["t"] == 1000000
    assert (
        run("tap wait stop? verify", {"stop/stop/1": "lost"})["events"][-1]["out"][0] == "completed"
    )
    assert run("tap done", {"tap/dispatch/1": "fail0"})["exit"] == "execution"
    assert run("tap poll", {"tap/dispatch/1": "fail0"})["exit"] == "ok"
    assert run("tap wait10? wait", {"wait10/poll/1": "late"})["events"][-2]["error"] == "timeout"
    assert run("tap wait10? wait", {"wait10/poll/1": "late"})["exit"] == "ok"
    for fault in ("missing", "wrong", "defer", "lost"):
        r = run("tap? press?", {"tap/dispatch/1": fault})
        assert r["events"][-1]["error"] == "release" and r["exit"] == "release"
    for op in ("holdB", "tap", "future"):
        for change in ("restart refresh", "restart"):
            r = run(f"{op} {change} press?")
            assert r["exit"] != "ok" and not r["flags"] and not r["extra"]
    return {
        "negative_controls": negatives,
        "peer_delay_us": timing,
        "idle_causes": by_reason,
        "proven_unsent_variant": totals(counterfactual),
        "retained_notice_variant": totals(
            [
                run(r["plan"], r["faults"], mutant="retain") if "stop" in r["plan"] else r
                for r in rows
                if not r["missing"]
            ]
        ),
        "proven_unsent_variant_missing_second": sum(bool(r["missing"]) for r in counterfactual),
        "unreported": [r["id"] for r in rows if "failure_not_reported" in r["extra"]],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", type=int)
    parser.add_argument("--quick", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    if args.case:
        print(json.dumps(next(r for r in baseline() if r["id"] == args.case), indent=2))
    else:
        rows = list(baseline())
        report = summarize(rows)
        save("replay", rows)
        if not args.quick:
            report["experiments"] = experiments(rows)
            plans = list(
                dict.fromkeys(r["plan"] for r in rows if r["group"] in ("seeds", "single"))
            )
            assert len(plans) == 37
            extra = list(explore(plans))
            save("additional", extra)
            report["additional"] = totals(extra)
        result = json.dumps(report, sort_keys=True, indent=2)
        (OUT / "summary.json").write_text(result + "\n")
        print(result)
