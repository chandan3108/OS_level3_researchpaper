import argparse
import csv
import gzip
import json
import math
import statistics as stat
from bisect import bisect_right
from collections import defaultdict
from dataclasses import asdict
from pathlib import Path

import numpy as np

from .model import LEGACY_COST, PUBLIC_UNIT_S, ZERO_COST, Profile, model_run, public_profiles
from .protocol import FAMILIES, HORIZON_S, MODES, NATIVE_BLOCKS, POLICIES, PUBLIC_BLOCKS, SCENARIOS, make_trace
from .scheduler import fingerprint

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "results" / "m4"
NATIVE = RESULTS / "raw"
BOOTSTRAP_REPLICATES = 10000
COMPARE = (("ewma", "batch5"), ("ewma", "batch20"), ("family5", "batch5"))
ENERGY = "energy_mj_per_job"
MISSES = "miss_pct"


def open_read(path):
    return gzip.open(path, "rt", newline="") if path.suffix == ".gz" else path.open(newline="")


def read_raw(directory, name):
    direct = directory / name
    return open_read(direct if direct.exists() else direct.with_suffix(direct.suffix + ".gz"))


def json_file(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def csv_file(path, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def mean(s):
    return float(stat.mean(s))


def spread(s):
    return [float(x) for x in np.quantile(s, [0.25, 0.5, 0.75])]


class PowerTrace:
    def __init__(self, rows):
        cumulative = 0
        offsets, ends = [], []
        for index, row in enumerate(rows, 1):
            if int(row["sample"]) != index:
                raise ValueError("Power sample sequence has a missing frame")
            cumulative += int(row["elapsed_ns"])
            ends.append(cumulative)
            offsets.append(int(row["received_unix_ns"]) - cumulative)
        anchor = int(stat.median(offsets))
        self.ends = [anchor + end for end in ends]
        self.start = self.ends[0] - int(rows[0]["elapsed_ns"])
        self.watts = [float(row["cpu_mw"]) / 1000 for row in rows]
        self.cluster = {name: [float(row[name]) if row[name] else None for row in rows]
                        for name in ("e_active_cores", "p_active_cores", "e_freq_hz", "p_freq_hz")}
        impossible = sum(not -0.5 <= end / 1e9 - int(row["timestamp_unix_s"]) <= 1.5
                         for end, row in zip(self.ends, rows))
        self.diagnostics = dict(
            samples=len(rows),
            elapsed_ms=spread([int(row["elapsed_ns"]) * 1e-6 for row in rows]),
            abs_alignment_residual_ms_p95=float(np.quantile([abs(x-anchor)*1e-6
                                                             for x in offsets], .95)),
            abs_alignment_residual_ms_max=max(abs(x-anchor) for x in offsets) * 1e-6,
            incompatible_coarse_timestamps=impossible,
            pressures=sorted(set(r["thermal"] for r in rows)),
            cpu_mw_range=[float(min(self.watts) * 1000), float(max(self.watts) * 1000)],
        )
        if impossible or self.diagnostics["abs_alignment_residual_ms_p95"] > 60 or max(self.watts) <= 0:
            raise ValueError(f"Power sampling alignment or CPU domain failed: {self.diagnostics}")

    def average_for(self, start, end, shift=0):
        duration = end - start
        start -= shift
        end -= shift
        if duration <= 0 or start < self.start or end > self.ends[-1]:
            raise ValueError("Power trace does not cover a full trial")
        power = 0.0
        fields = dict.fromkeys(self.cluster, 0.0)
        for index in range(bisect_right(self.ends, start), len(self.ends)):
            limit = self.ends[index]
            left = self.start if index == 0 else self.ends[index - 1]
            share = (min(limit, end) - max(left, start)) / duration
            power += share * self.watts[index]
            for name, values in self.cluster.items():
                value = values[index]
                fields[name] = (None if fields[name] is None or value is None
                                else fields[name] + share * value)
            if limit >= end:
                break
        return power, fields


def decorate(row, power):
    start = row["start_unix_ns"]
    end = row.get("window_end_unix_ns", row["end_unix_ns"])
    mean_w, cluster = power.average_for(start, end)
    duration_ms = (end - start) * 1e-6
    energies = {f"energy_{label}_mj": power.average_for(start, end, offset)[0] * duration_ms
                for label, offset in (("earlier", -20000000), ("later", 20000000))}
    row.update(cpu_w=mean_w, energy_mj=mean_w * duration_ms, **cluster, **energies)
    if row["kind"] == "scheduler":
        row.update(miss_pct=100 * row["misses"] / row["admitted"])
        for name in ("energy_mj", *energies):
            row[name.replace("_mj", "_mj_per_job")] = row[name] / row["admitted"]
    return row


def aggregate(rows):
    return {
        "n": len(rows),
        "energy": mean(r[ENERGY] for r in rows), "miss": mean(r[MISSES] for r in rows),
        "energy_sd": stat.stdev(r[ENERGY] for r in rows) if len(rows) > 1 else 0.0,
        "p95_ms": mean(r["p95_ms"] for r in rows),
        "zero_miss": sum(r["misses"] == 0 for r in rows),
        "background_work_pct": mean(100 * r["background_work_fraction"] for r in rows),
        "updates": mean(r["updates"] for r in rows),
        "switches": mean(r["switches"] for r in rows),
        "decision_us": mean(r["decision_cpu_ns"] / (1000 * r["dispatches"]) for r in rows),
        "update_us_per_job": mean(r["update_cpu_ns"] / (1000 * r["completed"]) for r in rows),
        "qos_us_per_call": mean(r["qos_cpu_ns"] / (1000 * r["switches"]) for r in rows),
        "completed": sum(r["completed"] for r in rows),
        "admitted": sum(r["admitted"] for r in rows),
        "unfinished": sum(r["unfinished"] for r in rows),
    }


def grouped(rows, keys):
    result = defaultdict(list)
    for row in rows:
        result[tuple(row[k] for k in keys)].append(row)
    return result


def aggregates(rows, keys):
    return [dict(zip(keys, key), **aggregate(group))
            for key, group in sorted(grouped(rows, keys).items())]


def fit_profile(rows):
    fit = [r for r in rows if r.get("stage") == "fit"]
    idle = [r for r in fit if r["kind"] == "idle"]
    idle_w = stat.median(r["cpu_w"] for r in idle)
    idle_paired = {(r["pair"], r["family"]): r["cpu_w"] for r in idle}
    stats = {}
    for family in FAMILIES:
        stats[family] = {}
        for mode in MODES:
            group = [r for r in fit if r["kind"] == "characterization"
                     and r["family"] == family and r["mode"] == mode]
            times = [r["kernel_cpu_s"] / r["units"] for r in group]
            raw_increment = stat.median(r["cpu_w"] - idle_paired[r["pair"], family] for r in group)
            stats[family][mode] = dict(seconds_per_unit=stat.median(times),
                                       increment_w=max(raw_increment, 0),
                                       raw_increment_w=raw_increment,
                                       cpu_w=spread([r["cpu_w"] for r in group]),
                                       e_active_cores=spread([r["e_active_cores"] for r in group]),
                                       p_active_cores=spread([r["p_active_cores"] for r in group]))
    rate = {family: {mode: stats[family]["initiated"]["seconds_per_unit"] /
                     stats[family][mode]["seconds_per_unit"] for mode in MODES} for family in FAMILIES}
    unit_s = {family: stats[family]["initiated"]["seconds_per_unit"] for family in FAMILIES}
    profile = Profile("local", "M4 Air isolated fit", rate,
                      {f: {m: stats[f][m]["increment_w"] for m in MODES} for f in FAMILIES}, idle_w)
    return unit_s, profile, stats


def heldout_windows(rows, unit_s, profile):
    results = []
    for row in rows:
        if row.get("stage") != "check" or row["kind"] != "characterization":
            continue
        family, mode = row["family"], row["mode"]
        predicted_s = row["units"] * unit_s[family] / profile.rate[family][mode]
        predicted_mj = 1000 * (profile.idle_w * row["wall_s"] +
                              profile.incremental_w[family][mode] * predicted_s)
        results.append(dict(
            family=family, mode=mode, pair=row["pair"], predicted_s=predicted_s,
            cpu_s=row["kernel_cpu_s"], wall_s=row["wall_s"], predicted_mj=predicted_mj,
            cpu_mj=row["energy_mj"],
            cpu_abs_pct=100*abs(predicted_s/row["kernel_cpu_s"]-1),
            wall_abs_pct=100*abs(predicted_s/row["wall_s"]-1),
            energy_abs_pct=100*abs(predicted_mj/row["energy_mj"]-1),
        ))
    return results


def bootstrap(delta):
    x = np.asarray(delta)
    if np.ptp(x) <= 1e-12:
        return None, None
    generator = np.random.default_rng(51429)
    samples = x[generator.integers(len(x), size=(BOOTSTRAP_REPLICATES, len(x)))].mean(axis=1)
    return [float(v) for v in np.quantile(samples, [0.025, 0.975])]


def subtract(left, right, metric):
    return left[metric] - right[metric]


def contrast(target, baseline, metric, by):
    a = {r[by]: r for r in target}
    b = {r[by]: r for r in baseline}
    if len(a) != len(target) or len(b) != len(baseline) or set(a) != set(b):
        raise ValueError("The contrast must use matched inputs")
    for key in a:
        if a[key]["trace_sha256"] != b[key]["trace_sha256"]:
            raise ValueError("A comparison changed the workload")
    delta = [subtract(a[k], b[k], metric) for k in sorted(a)]
    neg = sum(x < -1e-10 for x in delta)
    pos = sum(x > 1e-10 for x in delta)
    n = neg + pos
    p = sum(math.comb(n, j) for j in range(neg, n + 1)) / (2**n)
    lo, hi = bootstrap(delta)
    data = dict(target=target[0]["policy"], baseline=baseline[0]["policy"], metric=metric,
                n=len(delta), delta=mean(delta), ci_low=lo, ci_high=hi, neg=neg, pos=pos,
                tied=len(delta)-n, p_lower=p, baseline_mean=mean(r[metric] for r in baseline))
    if "session" in target[0]:
        data["session_means"] = {str(session): mean(subtract(a[k], b[k], metric) for k in a
                                                  if a[k]["session"] == session)
                                 for session in sorted({r["session"] for r in target})}
        if metric == ENERGY:
            data["alignment_earlier"] = mean(subtract(a[k], b[k], "energy_earlier_mj_per_job") for k in a)
            data["alignment_later"] = mean(subtract(a[k], b[k], "energy_later_mj_per_job") for k in a)
    return data


def contrasts(rows, keys):
    output = []
    for key, group in sorted(grouped(rows, keys).items()):
        by_policy = {code[0]: values for code, values in grouped(group, ("policy",)).items()}
        for target, baseline in COMPARE:
            for metric in (ENERGY, MISSES):
                output.append(dict(zip(keys, key), **contrast(by_policy[target], by_policy[baseline],
                                                              metric, "seed")))
    return output


def native_forecasts(rows, unit_s, profile):
    forecasts = []
    for seed, scenario in grouped(rows, ("seed", "scenario")):
        trace = make_trace(seed, scenario, unit_s)
        for label, costs in (("zero", ZERO_COST), ("historical", LEGACY_COST)):
            for policy in POLICIES:
                forecasts.append(dict(cost=label, **model_run(trace, policy, unit_s, profile, costs)))
    return forecasts


def verify_native(rows, unit_s):
    expected_blocks = NATIVE_BLOCKS * len(SCENARIOS)
    groups = grouped(rows, ("seed", "scenario"))
    if len(groups) != expected_blocks or len(rows) != expected_blocks * len(POLICIES):
        raise ValueError("The native trial matrix is incomplete")
    for (seed, scenario), group in groups.items():
        if set(r["policy"] for r in group) != set(POLICIES):
            raise ValueError("A native block is missing a policy")
        trace = make_trace(seed, scenario, unit_s)
        digests = {}
        for row in group:
            if (row["trace_sha256"] != fingerprint(trace) or
                    row["peak_thermal_state"] >= 2 or row["thermal_after"] >= 2):
                raise ValueError("A native run violated the recorded input or thermal bounds")
            if row["misses"] != row["unfinished"] + sum(j["late"] for j in row["jobs"]):
                raise ValueError("Job telemetry disagrees with deadlines")
            for job in row["jobs"]:
                if job["digest"] != digests.setdefault(job["job"], job["digest"]):
                    raise ValueError("Policies executed different kernel payloads")


def public_sweep():
    for name, profile in public_profiles().items():
        for cost, rates in (("zero", ZERO_COST), ("historical", LEGACY_COST)):
            for scenario in SCENARIOS:
                for seed in range(5000, 5000 + PUBLIC_BLOCKS):
                    trace = make_trace(seed, scenario, PUBLIC_UNIT_S)
                    for policy in POLICIES:
                        yield dict(profile=name, cost=cost,
                                   **model_run(trace, policy, PUBLIC_UNIT_S, profile, rates))


def surface():
    rows = []
    for ratio in np.linspace(.12, 1.0, 45):
        profile = Profile("grid", "Common background rate", {
            family: dict(background=float(ratio), initiated=1.0) for family in FAMILIES
        }, {family: dict(background=1.0, initiated=1.0) for family in FAMILIES}, 0.5)
        effects = {baseline: [] for baseline in ("batch5", "batch20")}
        for seed in range(5000, 5000 + PUBLIC_BLOCKS):
            trace = make_trace(seed, "shift", PUBLIC_UNIT_S)
            online = model_run(trace, "ewma", PUBLIC_UNIT_S, profile)
            for baseline in effects:
                batch = model_run(trace, baseline, PUBLIC_UNIT_S, profile)
                effects[baseline].append({
                    "low": (online["background_extra_mj"] - batch["background_extra_mj"])/online["admitted"],
                    "high": (online["initiated_extra_mj"] - batch["initiated_extra_mj"])/online["admitted"],
                    "miss_delta": online[MISSES] - batch[MISSES],
                })
        for baseline, values in effects.items():
            low = mean(v["low"] for v in values)
            high = mean(v["high"] for v in values)
            rows.append(dict(baseline=baseline, background_rate=float(ratio),
                             delta_low_per_w=low, delta_high=high, miss_delta=mean(v["miss_delta"] for v in values)))
    return rows


def native_prediction_error(epochs, forecasts):
    index = {(r["scenario"], r["policy"], r["seed"]): r for r in epochs}
    results = []
    for r in forecasts:
        actual = index[r["scenario"], r["policy"], r["seed"]]
        results.append(dict(cost=r["cost"], scenario=r["scenario"], policy=r["policy"], seed=r["seed"],
                            actual_mj_per_job=actual[ENERGY], predicted_mj_per_job=r[ENERGY],
                            actual_miss=actual[MISSES], predicted_miss=r[MISSES],
                            energy_offset=r[ENERGY]-actual[ENERGY],
                            miss_offset=r[MISSES]-actual[MISSES]))
    return results


def paired_summaries(epochs, forecasts):
    main = contrasts(epochs, ("scenario",))
    primary = sorted([r for r in main if r["scenario"] == "shift" and r["target"] == "ewma"],
                     key=lambda r: r["p_lower"])
    max_p = 0
    for index, row in enumerate(primary):
        max_p = max(max_p, min(1.0, (len(primary) - index) * row["p_lower"]))
        row["holm"] = max_p
    simulated = contrasts(forecasts, ("cost", "scenario"))
    indexed = {(r["scenario"], r["target"], r["baseline"], r["metric"]): r["delta"]
               for r in simulated if r["cost"] == "zero"}
    for r in main:
        k = tuple(r[field] for field in ("scenario", "target", "baseline", "metric"))
        r["predicted_delta"] = indexed[k]
    return main, simulated


def summarize_wakeup(directory, unit_s):
    meta = json.loads((directory/"wakeup_environment.json").read_text())
    if not meta.get("complete"):
        raise ValueError("The wakeup timing check did not finish")
    with read_raw(directory, "wakeup.jsonl") as stream:
        rows = [json.loads(line) for line in stream]
    probes = [r for r in rows if r["kind"] == "sleep"]
    sched = [r for r in rows if r["kind"] == "scheduler"]
    if len(probes) != 64 or len(sched) != 64:
        raise ValueError("Incomplete wakeup timing check")
    waits = []
    for (requested, mode), group in sorted(grouped(probes, ("requested_s", "mode")).items()):
        delays = [(r["actual_s"]-requested)*1000 for r in group]
        waits.append(dict(request_ms=1000*requested, mode=mode, n=len(delays),
                          excess_ms=spread(delays), p95_ms=float(np.quantile(delays,.95))))
    effects = []
    for (policy,), group in sorted(grouped(sched, ("policy",)).items()):
        left = {r["seed"]:r for r in group if r["arm"] == "initiated_idle"}
        right = {r["seed"]:r for r in group if r["arm"] == "ordinary"}
        if set(left) != set(range(4500,4508)) or set(left) != set(right):
            raise ValueError("A wakeup cell is missing its counterpart")
        diff = []
        for seed in sorted(left):
            a, b = left[seed], right[seed]
            trace = make_trace(seed, "shift", unit_s)
            if a["trace_sha256"] != fingerprint(trace) or a["trace_sha256"] != b["trace_sha256"]:
                raise ValueError("Wakeup comparison changed inputs")
            first = {j["job"]:j["digest"] for j in a["jobs"]}
            for j in b["jobs"]:
                if j["job"] in first and first[j["job"]] != j["digest"]:
                    raise ValueError("Wakeup comparison changed the kernel work")
            diff.append(100*(a["misses"]-b["misses"])/a["admitted"])
        lo, hi = bootstrap(diff)
        effects.append(dict(policy=policy, n=len(left), miss_delta=mean(diff), lo=lo, hi=hi,
                            fewer=sum(x<0 for x in diff), more=sum(x>0 for x in diff),
                            ties=sum(x==0 for x in diff),
                            extra_hint_calls=mean(r["idle_hint_calls"] for r in left.values())))
    return dict(environment=meta, sleep=waits, timing=effects)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", type=Path, default=NATIVE)
    ap.add_argument("--out", type=Path, default=RESULTS)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    meta = json.loads((args.raw / "environment.json").read_text())
    if not meta.get("complete"):
        raise ValueError("The recorded native acquisition did not finish")
    with read_raw(args.raw, "power_samples.csv") as f:
        source = PowerTrace(list(csv.DictReader(f)))
    with read_raw(args.raw, "native.jsonl") as f:
        rows = [decorate(json.loads(line), source) for line in f]
    unit_s, local, fit = fit_profile(rows)
    native = [r for r in rows if r["kind"] == "scheduler"]
    verify_native(native, unit_s)

    checks = heldout_windows(rows, unit_s, local)
    check_summary = [{**dict(zip(("family", "mode"), k)), "n": len(g),
                      **{f: mean(r[f] for r in g) for f in ("cpu_abs_pct", "wall_abs_pct", "energy_abs_pct")}}
                     for k, g in sorted(grouped(checks, ("family", "mode")).items())]
    forecasts = native_forecasts(native, unit_s, local)
    prediction = native_prediction_error(native, forecasts)
    main, forecast_deltas = paired_summaries(native, forecasts)

    synthetic = list(public_sweep())
    grid = surface()
    wakeup = summarize_wakeup(args.raw, unit_s)
    idle = [r["cpu_w"] for r in rows if r["kind"] == "idle" and "scenario" in r]
    out = {
        "experiment": meta,
        "wakeup": wakeup,
        "power": source.diagnostics,
        "native_idle_w_quartiles": spread(idle),
        "native_idle_w_range": [min(idle), max(idle)],
        "idle_return_overshoot_ms": spread([max(0,1000*(r["wall_s"]-HORIZON_S)) for r in native]),
        "native_window_overrun_ms_max": 1000*(max(r["wall_s"] for r in native)-HORIZON_S),
        "native_thermal_states": sorted(set(r["peak_thermal_state"] for r in native)),
        "local_profile": asdict(local),
        "fit_details": fit,
        "heldout": check_summary,
        "active_native_trials": len(native),
        "native_characterization_windows": sum(r["kind"] == "characterization" for r in rows),
        "native_idle_windows": sum(r["kind"] == "idle" for r in rows),
        "native_rows": aggregates(native, ("scenario", "policy")),
        "native_effects": main,
        "forecast_effects": forecast_deltas,
        "forecast_rows": aggregates(forecasts, ("cost", "scenario", "policy")),
        "forecast_errors": {
            cost: {key: mean(abs(r[key]) for r in prediction if r["cost"] == cost)
                   for key in ("energy_offset", "miss_offset")}
            for cost in ("zero", "historical")
        },
        "public_evaluations": len(synthetic),
        "public_profiles": {name: asdict(p) for name, p in public_profiles().items()},
        "public_rows": aggregates(synthetic, ("profile", "cost", "scenario", "policy")),
        "public_effects": contrasts(synthetic, ("profile", "cost", "scenario")),
    }
    csv_file(args.out/"native_trials.csv", [{k:v for k,v in r.items() if k != "jobs"} for r in native])
    csv_file(args.out/"heldout_windows.csv", checks)
    csv_file(args.out/"matched_forecasts.csv", prediction)
    csv_file(args.out/"public_simulation_trials.csv", synthetic)
    csv_file(args.out/"sensitivity_surface.csv", grid)
    json_file(args.out/"summary.json", out)
    print(f'Validated {len(native)} native trials and {len(synthetic)} public-profile simulations.')


if __name__ == "__main__":
    main()
