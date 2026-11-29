import argparse
import json
import random
import time
from datetime import datetime, timezone
from pathlib import Path

from .acquire import Native, add, fit_rates
from .hardware import Hardware, environment
from .protocol import MODES, make_trace
from .scheduler import execute

POLICIES = ("ewma", "batch5", "batch20", "always_high")
ARMS = ("ordinary", "initiated_idle")


class InitiatedIdle(Native):
    def __init__(self, hardware, start):
        super().__init__(hardware, start)
        self.mode = "initiated"
        self.idle_hint_calls = 0

    def switch(self, mode, family):
        super().switch(mode, family)
        self.mode = mode

    def idle(self, duration):
        if self.mode == "background" and duration > 1e-5:
            self.hardware.set_mode("initiated")
            try:
                super().idle(duration)
            finally:
                self.hardware.set_mode("background")
            self.idle_hint_calls += 2
        else:
            super().idle(duration)


def measure_sleep(hardware, stream):
    for pair in range(16):
        durations = (0.008, 0.018) if pair % 2 == 0 else (0.018, 0.008)
        for duration in durations:
            for mode in (MODES if pair % 2 == 0 else MODES[::-1]):
                hardware.check_thermal()
                hardware.set_mode(mode)
                start = time.perf_counter_ns()
                time.sleep(duration)
                actual = (time.perf_counter_ns() - start) / 1e9
                hardware.set_mode("initiated")
                add(stream, dict(kind="sleep", pair=pair, mode=mode,
                                 requested_s=duration, actual_s=actual))


def measure_scheduling(hardware, stream, unit_s, low):
    for block in range(8):
        order = [(policy, arm) for policy in POLICIES for arm in ARMS]
        random.Random(54004).shuffle(order)
        order = order[block:] + order[:block]
        trace = make_trace(4500 + block, "shift", unit_s)
        for position, (policy, arm) in enumerate(order):
            hardware.set_mode("initiated")
            time.sleep(.25)

            def run(start):
                backend = (InitiatedIdle if arm == "initiated_idle" else Native)(hardware, start)
                result = execute(trace, policy, unit_s, low, backend, keep_jobs=True)
                result["idle_hint_calls"] = getattr(backend, "idle_hint_calls", 0)
                result["peak_thermal_state"] = max(backend.states)
                return result

            data, timing = hardware.measure(run)
            add(stream, dict(kind="scheduler", arm=arm, position=position, **data, **timing))
        print(f"Wakeup check: block {block+1}/8", flush=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--fit", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    with args.fit.open() as source:
        rows = [json.loads(line) for line in source]
    unit_s, low = fit_rates(r for r in rows if r["kind"] == "characterization" and r["stage"] == "fit")
    args.out.mkdir(parents=True, exist_ok=True)
    metadata = dict(environment=environment(), start_utc=datetime.now(timezone.utc).isoformat())
    with (args.out/"wakeup_environment.json").open("x") as metadata_stream:
        json.dump(metadata, metadata_stream, indent=2)
    hardware = Hardware(args.out/".build", 11292029)
    try:
        with (args.out/"wakeup.jsonl").open("x") as stream:
            measure_sleep(hardware, stream)
            measure_scheduling(hardware, stream, unit_s, low)
    finally:
        hardware.close()
    metadata.update(complete=True, end_utc=datetime.now(timezone.utc).isoformat())
    (args.out/"wakeup_environment.json").write_text(json.dumps(metadata, indent=2)+"\n")


if __name__ == "__main__":
    main()
