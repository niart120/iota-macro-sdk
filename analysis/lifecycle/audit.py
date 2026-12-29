"""Check fresh traces independently, optionally accounting for the previous missing sites."""

import argparse
import csv
import gzip
import json
from collections import Counter, defaultdict

from analysis.lifecycle.explore import OUT
from analysis.lifecycle.replay import OUT as OLD
from analysis.phase_a.model import START, neutral


def key(r):
    return r["plan"], tuple(sorted(r["faults"].items()))


def read(path):
    with gzip.open(path, "rt") as f:
        for line in f:
            yield json.loads(line)


def interference(r):
    """An HTTP call was reached, but the requested effect can be masked by another fault."""
    offline = False
    for e in r["http"]:
        fault = e["fault"]
        if not fault:
            continue
        if offline:
            return "prior_offline"
        offline = fault == "offline"
        if e.get("reject") and fault not in ("restart", "before"):
            return "instance_mismatch"
        if fault in ("late", "wrong", "missing") and not e["applied"]:
            return "no_success_response"
        if fault.startswith(("fail", "cancel")) and e["path"] == "dispatch":
            # Was the designated command actually reached before cancellation or stop?
            job = e["result"]["request_id"]
            due = (
                e["result"]["start_us"] - START + e["body"]["commands"][int(fault[-1])]["offset_us"]
            )
            states = [h["before"] for h in r["http"]] + [step["world"] for step in r["steps"]]
            expected = "failed" if fault.startswith("fail") else "cancelled"
            first = min((w["t"] for w in states if w["jobs"].get(job) == expected), default=-1)
            if first < due:
                return "command_preempted"
    return None


def classify(r):
    # Last session interaction before the automatic stop, excluding the query after stop.
    events = r["http"]
    i = next(
        i
        for i, e in enumerate(events)
        if e["path"] == "stop" and e["step"] in ("close", "exit") and e["applied"]
    )
    e = events[i - 1]
    if e["path"] in ("poll", "cancel"):
        if e["fault"] == "late" and e.get("received"):
            return "stale_snapshot"
        if "evict" in r["plan"] and not e["applied"]:
            return "history"
        if not e.get("received"):
            return "unknown_" + e["path"]
    return r["idle_reason"]


def verify(compare):
    ids = {}
    suites = defaultdict(set)
    report = defaultdict(lambda: defaultdict(Counter))
    examples = {}
    followups = {}
    injected = defaultdict(set)
    unobstructed = defaultdict(set)
    for r in read(OUT / "traces.jsonl.gz"):
        k = key(r)
        assert k not in ids and not r["missing"]
        ids[k] = r["id"]
        shadow = interference(r)
        if compare:
            faults = list(r["faults"].items())
            if faults:
                site, kind = faults[-1]
                address = (r["plan"], tuple(faults[:-1])), site
                injected[address].add(kind)
                if not shadow:
                    unobstructed[address].add(kind)
            if len(faults) <= 1:
                sites = [e["site"] for e in r["http"]]
                start = sites.index(faults[0][0]) + 1 if faults else 0
                followups[k] = [s for s in sites[start:] if s.startswith(("exit/", "close/"))]
        flags = set(r["flags"])
        residue = not neutral(r["after"]["pad"]) or r["after"]["pending"] > 0
        reason = classify(r) if "idle_stop" in flags else None
        for group in [*r["groups"], "unique"]:
            suites[group].add(k)
            data = report[group]
            if shadow:
                data["masked_injection"][shadow] += 1
            else:
                data["effective"]["cases"] += 1
                data["effective"]["flagged"] += bool(flags)
                data["effective"]["peer"] += "peer_cancelled" in flags
            if residue:
                data["residue"]["total"] += 1
                data["residue"]["normal"] += r["exit"] == "ok"
                data["residue"]["no_note"] += r["exit"] != "InputReleaseError" and not r["notes"]
                if r["exit"] != "InputReleaseError" and not r["notes"]:
                    disconnected = any(
                        e["path"] == "stop" and e["applied"] and e["disconnected"]
                        for e in r["http"]
                    )
                    data["residue"]["no_note_disconnected_stop"] += disconnected
            if reason:
                data["idle"][reason] += 1
                if "peer_cancelled" in flags:
                    data["peer"][reason] += 1
                    examples.setdefault(reason, r["id"])
            if flags - {"idle_stop", "peer_cancelled"}:
                data["other_flags"].update(flags - {"idle_stop", "peer_cancelled"})
    if compare:
        covered = set()
        all_prefixes = set()
        with (OUT / "old-missing.csv").open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(
                [
                    "source",
                    "old_id",
                    "plan",
                    "missing",
                    "faults",
                    "current_prefix_id",
                    "current_cleanup_sites",
                ]
            )
            for name, group in (("baseline", "A"), ("additional", "D")):
                counts = report[group]["comparison"]
                old = set()
                prefixes = set()
                for r in read(OLD / (name + ".jsonl.gz")):
                    if not r["missing"]:
                        old.add(key(r))
                        continue
                    counts["old_missing"] += 1
                    prefix = (
                        r["plan"],
                        tuple(
                            sorted(
                                (site, kind)
                                for site, kind in r["faults"].items()
                                if site not in r["missing"]
                            )
                        ),
                    )
                    prefixes.add(prefix)
                    writer.writerow(
                        [
                            name,
                            r["id"],
                            r["plan"],
                            " ".join(r["missing"]),
                            json.dumps(r["faults"]),
                            ids.get(prefix),
                            " ".join(followups.get(prefix, [])),
                        ]
                    )
                counts.update(
                    old_matched=len(old & suites[group]),
                    old_not_regenerated=len(old - suites[group]),
                    fresh_only=len(suites[group] - old),
                    prefixes=len(prefixes),
                    prefixes_absent=len(prefixes - set(ids)),
                )
                covered.update(old)
                all_prefixes.update(prefixes)
        sites = report["unique"]["followups"]
        for prefix in all_prefixes:
            if prefix not in followups:
                continue
            sites["prefixes_without_cleanup"] += not followups[prefix]
            for site in followups[prefix]:
                sites[site.split("/")[1]] += 1
                required = {"lost", "restart", "interrupt", "before"}
                sites["missing_variant"] += not required.issubset(injected[prefix, site])
                sites["no_unobstructed_variant"] += not unobstructed[prefix, site]
        report["unique"]["comparison"].update(
            prefixes=len(all_prefixes),
            prefixes_absent=len(all_prefixes - set(ids)),
            old_unique=len(covered),
            fresh_only=len(set(ids) - covered),
            old_not_regenerated=len(covered - set(ids)),
        )
    text = json.dumps({"suites": report, "peer_examples": examples}, indent=2, sort_keys=True)
    (OUT / "audit.json").write_text(text + "\n")
    print(text)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--compare", action="store_true")
    verify(parser.parse_args().compare)
