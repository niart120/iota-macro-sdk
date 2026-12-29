"""Generate fault sites from live SDK runs. No previous traces are needed."""

import argparse
import csv
import gzip
import json
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from itertools import product

from analysis.lifecycle.replay import DIST, replay
from analysis.phase_a.explore import plans
from analysis.phase_a.model import neutral

OUT = DIST / "phase-a-current"
FIRST = ("before", "lost", "broken", "interrupt", "restart", "offline")
SECOND = ("lost", "restart", "interrupt")
CLEANUP = ("exit", "close")


def inputs():
    """Phase A plan families, including its four directed regressions."""
    work = defaultdict(list)
    for group, line in plans():
        work[" ".join(line.split())].append((group, None, ()))
    for start in ("holdB holdA", "future", "tap", "local"):
        probe = " probe" if start.startswith("hold") else ""
        line = f"{start} stop?{probe} retry_input stop press"
        work[line].append(("recover", "stop", FIRST[:4]))
    for prefix in ("tap wait", "tap wait press"):
        work[f"{prefix} stop? stop verify"].append(("confirmed", "stop", FIRST[:4]))
    for start, end in product(
        ("tap wait?", "tap poll", "tap wait? press?", "act?", "press?"), ("", "abort", "stop")
    ):
        work[f"{start} {end}".strip()].append(
            ("terminal", "submit", ("fail0", "fail1", "cancel0", "cancel1"))
        )
    for start in ("tap", "future", "holdB", "press", "act"):
        extra = ("accepted",) if start in ("press", "act") else ()
        work[start + "?"].append(("caught", "submit", FIRST[:4] + extra))
    return work


def faults(event, extended):
    yield from FIRST
    path = event["path"]
    if extended and path not in ("status", "observe"):
        yield from ("missing", "wrong")
    if path in ("act", "dispatch"):
        if extended:
            yield "defer"
        yield from ("reject", "fail0", "cancel0")
        if len(event["body"]["commands"]) > 1:
            if path == "act":
                yield "accepted"
            yield from ("fail1", "cancel1")
    if path == "poll":
        yield "late"


def explore(item):
    plan, rules = item
    seen = {}

    def execute(schedule, suite, family):
        key = tuple(schedule.items())
        if key not in seen:
            row = replay(plan, schedule)
            actual = {e["site"]: e["fault"] for e in row["http"] if e["fault"]}
            assert not row["missing"] and actual == schedule, (plan, schedule, actual)
            row["groups"] = {}
            seen[key] = row
        row = seen[key]
        if suite:
            row["groups"].setdefault(suite, family)
        return row

    # retry_input is meaningful only after a failed stop. Discover its site
    # from the successful prefix, then run the full recovery script with a fault.
    if "retry_input" in plan:
        base = replay(plan.split("stop?")[0] + "stop", {})
        base["groups"] = {}
    else:
        base = execute({}, None, None)
    for group, target, kinds in rules:
        if target is None:
            execute({}, "A", group)
            continue
        paths = ("act", "dispatch") if target == "submit" else (target,)
        site = next(e["site"] for e in base["http"] if e["path"] in paths)
        for kind in kinds:
            execute({site: kind}, "A", group)

    seed = any(group == "seeds" for group, _, _ in rules)
    for i, e in enumerate(base["http"]):
        suites = ["A", "D"] if seed else []
        if e["step"] in CLEANUP and base["groups"]:
            suites.append("cleanup")
        for suite in suites:
            for kind in faults(e, suite != "A"):
                first = {e["site"]: kind}
                one = execute(first, suite, "single")
                if suite == "A" and kind not in ("before", "lost", "interrupt", "accepted"):
                    continue
                # A persistent outage prevents any later server-side injection.
                if suite == "cleanup" and kind == "offline":
                    continue
                for q in one["http"][i + 1 :]:
                    if q["step"] not in (("exit",) if suite == "A" else CLEANUP):
                        continue
                    second = SECOND if suite == "A" else (*SECOND, "before")
                    for failure in second:
                        execute({**first, q["site"]: failure}, suite, "double")
    return [r for r in seen.values() if r["groups"]]


def count(stats, row, family):
    stats["families"][family] += 1
    stats["totals"]["cases"] += 1
    stats["totals"]["flagged"] += bool(row["flags"])
    stats["totals"]["other"] += bool(set(row["flags"]) - {"idle_stop", "peer_cancelled"})
    stats["depth"][str(len(row["faults"]))] += 1
    stats["totals"]["missing"] += bool(row["missing"])
    stats["flags"].update(row["flags"])
    stats["checks"].update(row["checks"])
    stats["paths"].update(e["path"] for e in row["http"])
    stats["injected"].update(e["site"].rsplit("/", 1)[0] for e in row["http"] if e["fault"])
    stats["exits"][row["exit"]] += 1
    if row["idle_reason"]:
        stats["idle"][row["idle_reason"]] += 1
    if not neutral(row["after"]["pad"]) or row["after"]["pending"]:
        stats["residue"][row["exit"]] += 1


def main(workers):
    OUT.mkdir(exist_ok=True, parents=True)
    stats = defaultdict(lambda: defaultdict(Counter))
    with (
        ProcessPoolExecutor(max_workers=workers) as pool,
        gzip.GzipFile(str(OUT / "traces.jsonl.gz"), "wb", compresslevel=3, mtime=0) as stream,
        (OUT / "index.csv").open("w", newline="", encoding="utf-8-sig") as f,
    ):
        table = csv.writer(f, lineterminator="\n")
        table.writerow(
            ["id", "suites", "plan", "faults", "flags", "exit", "notes", "http", "after"]
        )
        for n, rows in enumerate(pool.map(explore, inputs().items()), 1):
            for row in rows:
                suites = row["groups"]
                for suite, family in suites.items():
                    count(stats[suite], row, family)
                count(stats["unique"], row, "+".join(suites))
                row["id"] = stats["unique"]["totals"]["cases"]
                table.writerow(
                    [
                        row["id"],
                        "+".join(suites),
                        row["plan"],
                        json.dumps(row["faults"]),
                        " ".join(row["flags"]),
                        row["exit"],
                        " ".join(row["notes"]),
                        " ".join(e["site"] for e in row["http"]),
                        json.dumps(row["after"]),
                    ]
                )
                stream.write((json.dumps(row, separators=(",", ":")) + "\n").encode())
            if n % 200 == 0:
                print(n, stats["unique"]["totals"], flush=True)
    report = json.dumps(stats, indent=2, sort_keys=True)
    (OUT / "summary.json").write_text(report + "\n")
    for key, values in stats.items():
        print(key, values["totals"], values["flags"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", type=int, default=4)
    main(parser.parse_args().workers)
