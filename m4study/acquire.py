import argparse
import hashlib
import json
import os
import random
import statistics
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from .hardware import Hardware, environment
from .protocol import (
    DESIGN_VERSION, FAMILIES, HORIZON_S, MODES, NATIVE_BLOCKS, POLICIES, SCENARIOS,
    make_trace,
)
from .scheduler import execute

FIT_CHUNK = {"integer": 6000000, "memory": 60000}
CHECK_CHUNK = {"integer": 3100000, "memory": 33000}
CHARACTERIZATION_S = 0.60
CHARACTERIZATION_PAIRS = 12
IDLE_S = 0.62


class Native:
    def __init__(self, hardware, start):
        self.hardware = hardware
        self.start = start
        self.next_thermal_s = 0
        self.states = []

    def now(self):
        return time.perf_counter() - self.start

    def idle(self, duration):
        if duration > 1e-5:
            time.sleep(min(duration, 0.10))

    def charge(self, event, mode, family):
        return None

    def switch(self, mode, family):
        self.hardware.set_mode(mode)

    def work(self, family, state, units, work_s, mode):
        before = time.thread_time_ns()
        state = self.hardware.work(family, state, units)
        return state, (time.thread_time_ns() - before) * 1e-9

    def check(self, clock):
        if clock >= self.next_thermal_s:
            self.states.append(self.hardware.check_thermal())
            self.next_thermal_s = clock + 0.10

    def cpu_ns(self):
        return time.thread_time_ns()


def add(stream, row):
    stream.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
    stream.flush()


def paired_idle(hardware, stream, metadata):
    hardware.set_mode("initiated")
    _, measurement = hardware.measure(lambda _: time.sleep(IDLE_S))
    add(stream, dict(metadata, kind="idle", **measurement))


def characterize(hardware, stream, stage):
    samples = []
    stages = {"fit": FIT_CHUNK, "check": CHECK_CHUNK}
    for pair in range(CHARACTERIZATION_PAIRS):
        families = list(FAMILIES)
        if pair % 2:
            families.reverse()
        for family in families:
            metadata = dict(stage=stage, pair=pair, family=family)
            paired_idle(hardware, stream, metadata)
            for mode in (MODES if (pair + FAMILIES.index(family)) % 2 == 0 else MODES[::-1]):
                hardware.set_mode(mode)
                time.sleep(.035)

                def run(start):
                    units = 0
                    state = 131 + 31 * pair
                    kernel_ns = 0
                    count = stages[stage][family]
                    peak = 0
                    while time.perf_counter() - start < CHARACTERIZATION_S:
                        peak = max(peak, hardware.check_thermal())
                        begin = time.thread_time_ns()
                        state = hardware.work(family, state, count)
                        kernel_ns += time.thread_time_ns() - begin
                        units += count
                    return dict(units=units, kernel_cpu_s=kernel_ns * 1e-9, digest=state,
                                peak_thermal_state=peak)

                values, measurement = hardware.measure(run)
                row = dict(metadata, kind="characterization", mode=mode, **values, **measurement)
                add(stream, row)
                samples.append(row)
                hardware.set_mode("initiated")
                time.sleep(.24)
        if pair % 4 == 3:
            print(f"{stage} characterization: {pair+1}/{CHARACTERIZATION_PAIRS} pairs per kernel",
                  flush=True)
    return samples


def fit_rates(rows):
    rates = defaultdict(list)
    for row in rows:
        rates[row["family"], row["mode"]].append(row["kernel_cpu_s"] / row["units"])
    unit_s = {family: statistics.median(rates[family, "initiated"]) for family in FAMILIES}
    low = {family: unit_s[family] / statistics.median(rates[family, "background"])
           for family in FAMILIES}
    if not all(0.05 < value < 1.5 for value in low.values()):
        raise RuntimeError("The fitted service rates are outside the protocol's supported range")
    return unit_s, low


def order(scenario, block):
    positions = list(POLICIES)
    random.Random(9231 + SCENARIOS.index(scenario)).shuffle(positions)
    rotation = block % len(positions)
    return positions[rotation:] + positions[:rotation]


def scheduling(hardware, stream, unit_s, low_rate):
    for block in range(NATIVE_BLOCKS):
        session = block // (NATIVE_BLOCKS // 2) + 1
        if block == NATIVE_BLOCKS // 2:
            print("Resting the system for 25 seconds before session 2.", flush=True)
            time.sleep(25)
        cases = list(SCENARIOS)
        random.Random(84430 + block).shuffle(cases)
        for scenario in cases:
            trace = make_trace(4000 + block, scenario, unit_s)
            metadata = dict(session=session, block=block, seed=trace.seed, scenario=scenario)
            paired_idle(hardware, stream, dict(metadata, edge="before"))
            for slot, policy in enumerate(order(scenario, block)):
                hardware.set_mode("initiated")
                hardware.check_thermal()
                time.sleep(0.25)

                def run(start):
                    backend = Native(hardware, start)
                    result = execute(trace, policy, unit_s, low_rate, backend, keep_jobs=True)
                    result["peak_thermal_state"] = max(backend.states)
                    return result

                row, measurement = hardware.measure(run)
                if measurement["wall_s"] < HORIZON_S - 0.005:
                    raise RuntimeError(f"Unexpected wall time in {scenario}, {policy}: {measurement}")
                window_end = measurement["start_unix_ns"] + round(HORIZON_S * 1e9)
                add(stream, {**metadata, **row, **measurement, "window_end_unix_ns": window_end,
                             "slot": slot, "kind": "scheduler"})
            paired_idle(hardware, stream, dict(metadata, edge="after"))
        print(f"Native scheduling: matched block {block + 1}/{NATIVE_BLOCKS} complete", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sampler", type=Path)
    parser.add_argument("--wait-for-sampler", type=int, default=90)
    args = parser.parse_args()
    if args.sampler is not None:
        expiration = time.monotonic() + args.wait_for_sampler
        print("Waiting for Apple power samples.", flush=True)
        while not args.sampler.is_file() or args.sampler.stat().st_size == 0:
            if time.monotonic() >= expiration:
                raise RuntimeError("No power file appeared during the wait")
            time.sleep(.25)
        time.sleep(0.5)
    args.out.mkdir(parents=True, exist_ok=True)

    sources = ("hardware.py", "kernels.m", "protocol.py", "scheduler.py", "acquire.py", "PROTOCOL.md")
    source_dir = Path(__file__).parent
    info = dict(
        environment=environment(),
        start_utc=datetime.now(timezone.utc).isoformat(),
        design_version=DESIGN_VERSION,
        characterization_pairs=CHARACTERIZATION_PAIRS,
        native_blocks=NATIVE_BLOCKS,
        idle_window_s=IDLE_S,
        fit_window_min_s=CHARACTERIZATION_S,
        kernel_hashes={name: hashlib.sha256((source_dir / name).read_bytes()).hexdigest()
                       for name in sources},
        source_loadavg=os.getloadavg(),
        sampler_requested=args.sampler is not None,
    )
    metadata_file = args.out / "environment.json"
    with metadata_file.open("x") as stream:
        json.dump(info, stream, indent=2)

    with (args.out / "native.jsonl").open("x", buffering=1) as stream:
        for stage, chain_seed in (("fit", 11292026), ("check", 11292027)):
            hardware = Hardware(args.out / ".build", chain_seed)
            try:
                records = characterize(hardware, stream, stage)
                if stage == "fit":
                    unit_s, low_rate = fit_rates(records)
                    print(f"Fitted rates at background QoS: {low_rate}", flush=True)
            finally:
                hardware.close()

        hardware = Hardware(args.out / ".build", 11292028)
        try:
            scheduling(hardware, stream, unit_s, low_rate)
        finally:
            hardware.close()
    info.update(
        end_utc=datetime.now(timezone.utc).isoformat(),
        end_loadavg=os.getloadavg(),
        complete=True,
        final_power_source=environment()["power_source"],
    )
    metadata_file.write_text(json.dumps(info, indent=2) + "\n")


if __name__ == "__main__":
    main()

