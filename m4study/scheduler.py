import math
from dataclasses import asdict, dataclass
import hashlib
import json

from periodic_study import Correction
from .protocol import FAMILIES, HORIZON_S, MARGIN, POLICIES, QUANTUM_HIGH_S

SCHEDULES = {
    "ewma": "calibrated_feedback",
    "batch5": "periodic_5",
    "batch20": "periodic_20",
    "rolling20": "rolling_20",
}


def clip(gain):
    return min(2.0, max(0.5, gain))


class Estimator:
    def __init__(self, policy, history):
        self.policy = policy
        self.initial = clip(sum(r["observed_work"] / r["estimate"] for r in history) / len(history))
        if policy == "family5":
            self.rules = {
                family: Correction("periodic_5", self.initial, history) for family in FAMILIES
            }
        elif policy in SCHEDULES:
            self.rules = {"shared": Correction(SCHEDULES[policy], self.initial, history)}
        else:
            self.rules = {}

    def rule(self, family):
        return self.rules.get(family if self.policy == "family5" else "shared")

    def gain(self, family):
        rule = self.rule(family)
        return rule.gain if rule else self.initial

    def observe(self, family, work, estimate):
        rule = self.rule(family)
        if rule is None:
            return False
        rule.observe_completion(work, estimate, 0.20, 2.0)
        return rule.last_applied


@dataclass
class Ready:
    job: object
    delivered_s: float = 0.0
    native_cpu_s: float = 0.0
    started_s: float | None = None


def choose_mode(queue, clock, estimator, low_rate):
    if estimator.policy == "always_high":
        return "initiated"
    prefix_s = 0.0
    for item in queue:
        budget = item.job.deadline_s - clock
        left = estimator.gain(item.job.family) * item.job.estimate_s - item.delivered_s
        if budget <= 0 or left <= 1e-12:
            return "initiated"
        prefix_s += left / low_rate[item.job.family]
        if prefix_s * (1 + MARGIN) > budget:
            return "initiated"
    return "background"


def fingerprint(trace):
    value = dict(jobs=[asdict(j) for j in trace.jobs], units=trace.units, history=trace.history)
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def execute(trace, policy, unit_s, low_rate, backend, keep_jobs=False):
    if policy not in POLICIES:
        raise ValueError(f"Unknown policy: {policy}")
    correction = Estimator(policy, trace.history)
    active = []
    pending = 0
    remaining = list(trace.units)
    states = [j.index + 1007 for j in trace.jobs]
    quanta = {family: max(1, round(QUANTUM_HIGH_S / unit_s[family])) for family in FAMILIES}
    deadline_misses = updates = switches = decisions = 0
    dispatch_ns = update_ns = qos_ns = 0
    low_work = total_work = 0.0
    job_log = []
    mode = None
    last_finish = 0.0
    clock = backend.now()
    while clock < HORIZON_S:
        backend.check(clock)
        while pending < len(trace.jobs) and trace.jobs[pending].arrival_s <= clock + 1e-12:
            active.append(Ready(trace.jobs[pending]))
            pending += 1
        if not active:
            next_arrival = trace.jobs[pending].arrival_s if pending < len(trace.jobs) else HORIZON_S
            backend.idle(min(HORIZON_S, next_arrival) - clock)
            clock = backend.now()
            continue

        measured = backend.cpu_ns()
        active.sort(key=lambda item: (item.job.deadline_s, item.job.index))
        item = active[0]
        requested = choose_mode(active, clock, correction, low_rate)
        dispatch_ns += backend.cpu_ns() - measured
        backend.charge("decision", requested, item.job.family)
        decisions += 1
        if requested != mode:
            measured = backend.cpu_ns()
            backend.switch(requested, item.job.family)
            qos_ns += backend.cpu_ns() - measured
            switches += 1
            mode = requested

        if item.started_s is None:
            item.started_s = backend.now()
        index = item.job.index
        units = min(quanta[item.job.family], remaining[index])
        work_s = units * unit_s[item.job.family]
        state, cpu = backend.work(item.job.family, states[index], units, work_s, mode)
        states[index] = state
        item.native_cpu_s += cpu
        remaining[index] -= units
        item.delivered_s += work_s
        total_work += work_s
        low_work += work_s if mode == "background" else 0
        clock = backend.now()

        if remaining[index] == 0 and clock <= HORIZON_S:
            finish = clock
            last_finish = finish
            late = finish > item.job.deadline_s + 1e-9
            deadline_misses += late
            active.pop(0)
            measured = backend.cpu_ns()
            applied = correction.observe(item.job.family, item.delivered_s, item.job.estimate_s)
            observer = correction.rule(item.job.family)
            if observer is not None:
                update_ns += backend.cpu_ns() - measured
                backend.charge("update" if applied else "observation", mode, item.job.family)
                updates += applied
            job_log.append({
                "job": index,
                "family": item.job.family,
                "arrival_s": item.job.arrival_s,
                "deadline_s": item.job.deadline_s,
                "begin_s": item.started_s,
                "finish_s": finish,
                "estimate_s": item.job.estimate_s,
                "delivered_s": item.delivered_s,
                "kernel_cpu_s": item.native_cpu_s,
                "late": late,
                "gain_after": correction.gain(item.job.family),
                "applied": applied,
                "digest": states[index],
            })
            clock = backend.now()
    backend.check(clock)

    completed = len(job_log)
    unfinished = len(trace.jobs) - completed
    latencies = sorted(j["finish_s"] - j["arrival_s"] for j in job_log)
    data = {
        "trace_sha256": fingerprint(trace),
        "seed": trace.seed,
        "scenario": trace.scenario,
        "policy": policy,
        "admitted": len(trace.jobs),
        "completed": completed,
        "unfinished": unfinished,
        "misses": deadline_misses + unfinished,
        "p95_ms": latencies[math.ceil(0.95 * completed) - 1] * 1000 if completed else None,
        "last_finish_s": last_finish,
        "background_work_fraction": low_work / total_work if total_work else 0,
        "updates": updates,
        "switches": switches,
        "dispatches": decisions,
        "decision_cpu_ns": dispatch_ns,
        "update_cpu_ns": update_ns,
        "qos_cpu_ns": qos_ns,
        "kernel_cpu_s": sum(j["kernel_cpu_s"] for j in job_log),
    }
    if keep_jobs:
        data["jobs"] = job_log
    return data

