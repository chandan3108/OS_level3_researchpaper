import argparse
import csv
import math
import os
import plistlib
import subprocess
import sys
import tempfile
import time
from datetime import timezone
from pathlib import Path

APPLE_SCRIPT = '''
on run argv
    set outPath to quoted form of item 1 of argv
    do shell script "/usr/bin/powermetrics -i 100 -n 7600 -a 0 -b 1 -s cpu_power,thermal -f plist -o " & outPath with administrator privileges
end run
'''
POWER_COLUMNS = (
    "sample", "received_unix_ns", "timestamp_unix_s", "elapsed_ns",
    "cpu_mw", "cpu_mj_rounded", "gpu_mw", "ane_mw", "thermal",
    "e_active_cores", "p_active_cores", "e_freq_hz", "p_freq_hz",
)


def decode(raw, number, received):
    frame = plistlib.loads(raw)
    processor = frame["processor"]
    sample = dict(
        sample=number,
        received_unix_ns=received,
        timestamp_unix_s=int(frame["timestamp"].replace(tzinfo=timezone.utc).timestamp()),
        elapsed_ns=frame["elapsed_ns"],
        cpu_mw=processor["cpu_power"],
        cpu_mj_rounded=processor["cpu_energy"],
        gpu_mw=processor.get("gpu_power"),
        ane_mw=processor.get("ane_power"),
        thermal=frame.get("thermal_pressure"),
    )
    for label in ("e", "p"):
        clusters = [c for c in processor.get("clusters", []) if c["name"].lower().startswith(label)]
        if clusters:
            active = [1 - cpu["idle_ratio"] for c in clusters for cpu in c["cpus"]]
            if not all(-.001 <= value <= 1.001 for value in active):
                raise ValueError("Unexpected core residency unit from powermetrics")
            sample[f"{label}_active_cores"] = sum(active)
            sample[f"{label}_freq_hz"] = clusters[0]["freq_hz"]
    if not math.isfinite(sample["cpu_mw"]) or sample["elapsed_ns"] <= 0 or sample["cpu_mw"] < 0:
        raise ValueError("Invalid CPU sample from powermetrics")
    return sample


def run(out):
    out.mkdir(parents=True, exist_ok=True)
    if any((out / file).exists() for file in ("native.jsonl", "power_samples.csv", "environment.json")):
        raise ValueError("Use a fresh output directory for a new acquisition")
    temp = tempfile.TemporaryDirectory(prefix="m4-powermetrics-")
    stage = Path(temp.name)
    source = stage / "samples.plist"
    os.mkfifo(source, 0o600)
    reader_fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK)
    diagnostic = stage / "sampler_error.txt"
    ready = stage / "started"
    with diagnostic.open("w") as error_file:
        sampler = subprocess.Popen(
            ["/usr/bin/osascript", "-e", APPLE_SCRIPT, str(source)],
            stdout=subprocess.DEVNULL, stderr=error_file,
        )
    worker = None
    count, unfinished = 0, b""
    try:
        with os.fdopen(reader_fd, "rb", buffering=0) as reader, (out / "power_samples.csv").open(
            "x", newline="", buffering=1
        ) as output:
            writer = csv.DictWriter(output, fieldnames=POWER_COLUMNS)
            writer.writeheader()
            began = time.monotonic()
            print("Waiting for macOS authorization and the first power samples.", flush=True)
            while True:
                packet = reader.read(1 << 20)
                if packet:
                    received = time.time_ns()
                    *frames, unfinished = (unfinished + packet).split(b"\x00")
                    for raw in frames:
                        if raw.strip():
                            count += 1
                            writer.writerow(decode(raw, count, received))
                    if count >= 12 and worker is None:
                        ready.write_text(str(count))
                        worker = subprocess.Popen(
                            [sys.executable, "-m", "m4study.acquire", "--out", str(out),
                             "--sampler", str(ready)]
                        )
                state = worker.poll() if worker is not None else None
                sampler_state = sampler.poll()
                if sampler_state is not None and state is None:
                    raise RuntimeError("Apple power sampling ended early. " + diagnostic.read_text().strip())
                if worker is None and time.monotonic() - began > 110:
                    raise RuntimeError("The macOS power sampler did not start within 110 seconds")
                if state is not None:
                    if state:
                        raise RuntimeError(f"Native experiment exited with status {state}")
                    break
                time.sleep(0.012)
        print(f"Recorded {count} CPU power samples with the native trials.", flush=True)
    finally:
        if worker is not None and worker.poll() is None:
            worker.terminate()
            worker.wait(timeout=5)
        try:
            sampler.wait(timeout=3)
        except subprocess.TimeoutExpired:
            sampler.terminate()
            sampler.wait(timeout=3)
        temp.cleanup()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.out.resolve())


if __name__ == "__main__":
    main()
