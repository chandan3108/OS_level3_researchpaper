import argparse
import csv
import gzip
import hashlib
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from .release_study import (
    ARMS, BLOCKS_PER_SESSION, DECISION_MARGIN_PP, DESIGN, PLAN, RULES,
    SESSIONS_PER_DAY, WORKLOADS, speech_trace, treatment_order,
)
from .protocol import make_trace
from .scheduler import fingerprint


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT = ROOT / "results" / "m4" / "release"
DRAW_COUNT = 60_000
PRIMARY_COVERAGE = .975
LABELS = dict(ewma="EWMA", batch5="Batch 5", batch20="Batch 20", rolling20="Rolling 20",
              rolling_step20="Rolling 20 / apply 20", always_high="Always initiated")


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def check_job(job, index):
    due, enqueued, start, finish = (job[field] for field in ("due_ns", "enqueue_ns", "start_ns", "finish_ns"))
    if job["index"] != index or due >= job["deadline_ns"] or due < 0:
        raise ValueError(f"Invalid job identity or deadline: {job}")
    chain = [due, enqueued, start, finish]
    for previous, value in zip(chain, chain[1:]):
        if value is not None and (previous is None or value < previous):
            raise ValueError(f"Out-of-order job timestamps: {job}")
    if job["missed"] != (finish is None or finish > job["deadline_ns"]):
        raise ValueError(f"Wrong deadline outcome: {job}")
    if (finish is None) != (job["digest"] is None):
        raise ValueError(f"Missing or unexpected output digest: {job}")


def per_trial(row):
    jobs = row["jobs"]
    late = sum(job["missed"] for job in jobs)
    stats = {key: row[key] for key in ("day", "session", "block", "seed", "slot", "workload", "arm", "policy",
                                      "peak_thermal", "trace_sha256", "qos_switches", "updates")}
    n = len(jobs)
    stats.update(
        jobs=n,
        missed=late,
        miss_pp=100 * late / n,
        unfinished=sum(job["finish_ns"] is None for job in jobs),
        enqueued=sum(job["enqueue_ns"] is not None for job in jobs),
        started=sum(job["start_ns"] is not None for job in jobs),
        already_late_at_start=sum(job["start_ns"] is None or job["start_ns"] > job["deadline_ns"] for job in jobs),
        late_at_enqueue=sum(job["enqueue_ns"] is None or job["enqueue_ns"] > job["deadline_ns"] for job in jobs),
        mean_cpu_ms=sum(job["cpu_ns"] for job in jobs) / (n * 1_000_000),
        early_phase_miss_pp=100 * np.mean([job["missed"] for job in jobs if job["due_ns"] < 480_000_000]),
        busy_phase_miss_pp=100 * np.mean([job["missed"] for job in jobs if job["due_ns"] >= 480_000_000]),
        background_start_pct=100 * sum(job["first_mode"] == "background" for job in jobs) / n,
    )
    phases = dict(release=("due_ns", "enqueue_ns"), queue=("enqueue_ns", "start_ns"),
                  service=("start_ns", "finish_ns"), total=("due_ns", "finish_ns"))
    for label, (first, last) in phases.items():
        data = [(job[last] - job[first]) / 1_000_000 for job in jobs if job[last] is not None]
        stats[f"{label}_p50_ms"] = float(np.median(data)) if data else None
        stats[f"{label}_p95_ms"] = float(np.quantile(data, .95)) if data else None
    ratios = [(job["observed_s"] / job["estimate_s"]) for job in jobs if job["finish_ns"] is not None]
    if not ratios:
        stats.update(ratio_p10=None, ratio_p50=None, ratio_p90=None)
    else:
        for quantile, value in zip((10, 50, 90), np.percentile(ratios, (10, 50, 90)), strict=True):
            stats[f"ratio_p{quantile}"] = float(value)
    return stats


def read_sessions(raw_dir):
    calibration = raw_dir / "calibration.json"
    fit = json.loads(calibration.read_text())
    fit_hash = file_hash(calibration)
    plan_hash = file_hash(PLAN)
    manifests = []
    trials = []
    source_hashes = None
    pcm_index = SimpleNamespace(pcm_hashes=fit["pcm"], frame=lambda *_: None)
    for path in sorted(raw_dir.glob("day*_session*.json")):
        metadata = json.loads(path.read_text())
        raw = path.with_suffix(".jsonl.gz")
        day, session = metadata["day"], metadata["session"]
        if not metadata["complete"] or metadata["pilot"]:
            raise ValueError(f"Expected completed acquisition: {path}")
        if metadata["design"] != DESIGN or metadata["plan_sha256"] != plan_hash or metadata["fit_sha256"] != fit_hash:
            raise ValueError(f"Protocol or calibration mismatch: {path}")
        if datetime.fromisoformat(fit["end_utc"]) >= datetime.fromisoformat(metadata["start_utc"]):
            raise ValueError(f"Calibration completed after the evaluation started: {path}")
        if file_hash(raw) != metadata["sha256"]:
            raise ValueError(f"Recorded raw-data checksum mismatch: {raw}")
        if source_hashes is None:
            source_hashes = metadata["sources"]
        if metadata["sources"] != source_hashes:
            raise ValueError(f"Acquisition source changed between cohorts: {path}")

        blocks = {}
        positions = defaultdict(set)
        with gzip.open(raw, "rt") as stream:
            for line in stream:
                row = json.loads(line)
                workload, block = row["workload"], row["block"]
                key = (workload, block)
                if row["design"] != DESIGN or (row["day"], row["session"]) != (day, session):
                    raise ValueError(f"Mislabelled trial in {path}")
                expected = treatment_order(day, session, block, workload)[row["slot"]]
                if (row["arm"], row["policy"]) != expected or row["slot"] in positions[key]:
                    raise ValueError(f"Trial ordering or pairing mismatch in {path}, {key}")
                positions[key].add(row["slot"])
                if row["seed"] != 8000 + day * 1000 + session * 100 + block:
                    raise ValueError(f"Wrong matched seed for {key}")
                expected_count = 85 if workload == "kernel" else 48 * (1 + fit["speech_busy_streams"])
                if row["peak_thermal"] >= 2 or len(row["jobs"]) != expected_count:
                    raise ValueError(f"Thermal guard or wrong job count for {key}")
                jobs = row["jobs"]
                for index, job in enumerate(jobs):
                    check_job(job, index)
                template = [(job["family"], job["due_ns"], job["deadline_ns"], job["estimate_s"]) for job in jobs]
                if key not in blocks:
                    if workload == "speech":
                        trace, _, expected_trace = speech_trace(row["seed"], pcm_index, fit)
                    else:
                        trace = make_trace(row["seed"], "shift", fit["unit_s"])
                        expected_trace = fingerprint(trace)
                    planned = [(j.family, round(j.arrival_s * 1e9), round(j.deadline_s * 1e9), j.estimate_s)
                               for j in trace.jobs]
                    blocks[key] = planned, expected_trace, {}
                same, expected_trace, outputs = blocks[key]
                if same != template or expected_trace != row["trace_sha256"]:
                    raise ValueError(f"Nonidentical jobs or trace fingerprints in {key}")
                for job in jobs:
                    if job["digest"] is not None and outputs.setdefault(job["index"], job["digest"]) != job["digest"]:
                        raise ValueError(f"Different completed outputs in {key}, job {job['index']}")
                trials.append(per_trial(row))
        slots = set(range(len(ARMS) * len(RULES)))
        if any(positions[workload, block] != slots for workload in WORKLOADS for block in range(BLOCKS_PER_SESSION)):
            raise ValueError(f"Missing or incomplete block in {path}")
        if len(positions) != len(WORKLOADS) * BLOCKS_PER_SESSION:
            raise ValueError(f"Unexpected block in {path}")
        manifests.append(metadata)
    if not manifests:
        raise ValueError("No completed matched release study sessions found")
    for name, expected in source_hashes.items():
        if file_hash(PLAN.parent / name) != expected:
            raise ValueError(f"Released source differs from the instrument that recorded the results: {name}")
    dates = {}
    for day in sorted({row["day"] for row in manifests}):
        recordings = [row for row in manifests if row["day"] == day]
        if {row["session"] for row in recordings} != set(range(1, SESSIONS_PER_DAY + 1)):
            raise ValueError(f"Day {day} is incomplete. A stated daily estimate requires four recorded sessions.")
        unique_dates = {row["local_date"] for row in recordings}
        if len(unique_dates) != 1:
            raise ValueError(f"Sessions labelled day {day} must share a calendar date")
        dates[day] = unique_dates.pop()
    if len(dates) > 1 and dates[2] <= dates[1]:
        raise ValueError("The replication must occur on a later local calendar date")
    return fit, manifests, trials, dates


def stratified_interval(groups, coverage, seed):
    draws = np.zeros(DRAW_COUNT)
    random = np.random.default_rng(seed)
    n = 0
    for group in groups:
        values = np.asarray(group)
        draws += values[random.integers(0, len(values), size=(DRAW_COUNT, len(values)))].sum(axis=1)
        n += len(values)
    tail = (1 - coverage) / 2
    return [float(value) for value in np.quantile(draws / n, (tail, 1 - tail))]


def verdict(interval, span, variable=True):
    low, high = interval
    if not variable:
        return "constant in observed blocks"
    if high < -span:
        return "producer favors EWMA by a meaningful amount"
    if low > span:
        return "producer favors Batch 20 by a meaningful amount"
    if low > -span and high < span:
        return "within the practical margin"
    return "practical change unresolved"


def make_contrast(trials, name, terms, coverage=.95):
    values = {(r["session"], r["block"], r["arm"], r["policy"]): r["miss_pp"] for r in trials}
    by_session = defaultdict(list)
    for session, block in sorted({key[:2] for key in values}):
        effect = sum(sign * values[session, block, arm, policy] for sign, arm, policy in terms)
        by_session[session].append(effect)
    groups = list(by_session.values())
    deltas = [x for group in groups for x in group]
    seed = int.from_bytes(hashlib.sha256(name.encode()).digest()[:8], "big")
    interval = stratified_interval(groups, coverage, seed)
    detail = dict(effect_pp=float(np.mean(deltas)), interval_pp=interval, coverage=coverage,
                  n=len(deltas), negative=sum(x < -1e-9 for x in deltas), positive=sum(x > 1e-9 for x in deltas),
                  session_means_pp={k: float(np.mean(v)) for k, v in by_session.items()},
                  leave_one_session_out_pp=[float(np.mean([x for key, group in by_session.items() if key != omitted
                                                          for x in group])) for omitted in by_session])
    detail["ties"] = detail["n"] - detail["negative"] - detail["positive"]
    if coverage == PRIMARY_COVERAGE:
        detail["verdict"] = verdict(interval, DECISION_MARGIN_PP, max(deltas) - min(deltas) > 1e-9)
    return detail


def describe(trials, day, workload):
    rows = [r for r in trials if r["day"] == day and r["workload"] == workload]
    prefix = f"{day}-{workload}"
    policy_tables = []
    for arm in ARMS:
        for policy in RULES:
            group = [r for r in rows if r["policy"] == policy and r["arm"] == arm]
            totals = {key: sum(r[key] for r in group) for key in ("jobs", "missed", "unfinished", "enqueued",
                                                                   "started", "already_late_at_start", "late_at_enqueue")}
            averages = {}
            for key in ("miss_pp", "release_p95_ms", "queue_p95_ms", "service_p95_ms", "total_p95_ms", "mean_cpu_ms",
                        "early_phase_miss_pp", "busy_phase_miss_pp", "background_start_pct", "ratio_p10", "ratio_p50",
                        "ratio_p90"):
                numbers = [r[key] for r in group if r[key] is not None]
                averages[key] = float(np.mean(numbers)) if numbers else None
            policy_tables.append(dict(arm=arm, policy=policy, n=len(group),
                                      zero_miss_runs=sum(r["missed"] == 0 for r in group), **totals, **averages))
    pairs = (("ewma", "batch20"), ("ewma", "batch5"), ("rolling20", "rolling_step20"))
    interactions, gaps = {}, {}
    for target, comp in pairs:
        key = f"{target}_vs_{comp}"
        inside_self = ((1, "self", target), (-1, "self", comp))
        inside_producer = ((1, "producer", target), (-1, "producer", comp))
        interaction = inside_producer + tuple((-sign, arm, policy) for sign, arm, policy in inside_self)
        coverage = PRIMARY_COVERAGE if (target, comp) == pairs[0] else .95
        interactions[key] = make_contrast(rows, f"{prefix}-{key}-interaction", interaction, coverage)
        gaps[key] = dict(self=make_contrast(rows, f"{prefix}-{key}-self", inside_self),
                         producer=make_contrast(rows, f"{prefix}-{key}-producer", inside_producer))
    release_changes = {p: make_contrast(rows, f"{prefix}-{p}-release", ((1, "producer", p), (-1, "self", p)))
                       for p in RULES}
    return dict(policies=policy_tables, interactions=interactions, gaps=gaps, release_changes=release_changes)


def csv_write(path, rows):
    with path.open("w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(description="Validate and summarize the matched M4 release experiments.")
    parser.add_argument("--raw", type=Path, default=DEFAULT_OUT / "raw")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    fit, manifests, trials, dates = read_sessions(args.raw)
    args.out.mkdir(parents=True, exist_ok=True)
    counts = {day: {workload: describe(trials, day, workload) for workload in WORKLOADS} for day in dates}
    result = dict(design=DESIGN, plan_sha256=manifests[0]["plan_sha256"], margin_pp=DECISION_MARGIN_PP,
                  dates=dates, manifests=manifests, total_trials=len(trials), total_jobs=sum(r["jobs"] for r in trials),
                  total_unfinished=sum(r["unfinished"] for r in trials), fits={k: fit[k] for k in (
                      "low_rate", "speech_low_rate", "speech_busy_streams", "median_frame_cpu_s", "inputs", "pcm", "decoder"
                  )}, outcomes=counts)
    csv_write(args.out / "trials.csv", trials)
    rows = [dict(day=day, workload=workload, **cell) for day, workloads in counts.items()
            for workload, data in workloads.items() for cell in data["policies"]]
    csv_write(args.out / "policy_summary.csv", rows)
    (args.out / "summary.json").write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(f"Verified {len(trials)} matched native trials and {result['total_jobs']} job records on {len(dates)} date(s).")


if __name__ == "__main__":
    main()
