import argparse
import ctypes as ct
import gzip
import hashlib
import json
import os
import random
import statistics as stats
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .acquire import FIT_CHUNK, fit_rates
from .hardware import FAMILIES, MODES, Hardware, bind, environment
from .protocol import HORIZON_S, QUANTUM_HIGH_S, Job, Trace, make_trace
from .scheduler import Estimator, choose_mode, fingerprint
from .speech import CALIBRATION_CLIP, EVALUATION_CLIPS, INPUTS, Speech


NS = 1_000_000_000
DESIGN = 1
ARMS = ("self", "producer")
RULES = ("ewma", "batch5", "batch20", "rolling20", "rolling_step20", "always_high")
WORKLOADS = ("kernel", "speech")
BLOCKS_PER_SESSION = 12
SESSIONS_PER_DAY = 4
DECISION_MARGIN_PP = 5.0
SESSION_REST_S = 60
TRIAL_REST_S = .035
LEAD_NS = 20_000_000
PLAN = Path(__file__).with_name("release_protocol.md")


def check_error(code):
    if code:
        raise OSError(code, os.strerror(code))


class ReleaseClock:
    def __init__(self, build):
        target = build / "librelease.dylib"
        subprocess.run(
            ["/usr/bin/clang", "-O3", "-Wall", "-Wextra", "-Werror", "-dynamiclib",
             str(Path(__file__).with_name("release_clock.c")), "-o", str(target)],
            check=True,
        )
        lib = ct.CDLL(str(target.resolve()))
        ptr, u64, size, status = ct.c_void_p, ct.c_uint64, ct.c_size_t, ct.c_int
        times = ct.POINTER(u64)
        self.now = bind(lib, "release_clock_now", u64)
        self.sleep_until = bind(lib, "release_sleep_until", status, u64)
        self.open = bind(lib, "release_queue_open", ptr, times, size, u64, ct.POINTER(status))
        self.read = bind(lib, "release_queue_read", status, ptr, size, times, ct.POINTER(size))
        self.wait = bind(lib, "release_queue_wait", status, ptr, size, u64)
        self.close = bind(lib, "release_queue_close", status, ptr)


class ReleasePath:
    def __init__(self, clock, arrivals, start, arm):
        self.clock, self.arrivals, self.start, self.arm = clock, arrivals, start, arm
        self.times = (ct.c_uint64 * len(arrivals))()
        self.published = ct.c_size_t()
        self.queue = None

    def __enter__(self):
        if self.arm == "producer":
            error = ct.c_int()
            offsets = (ct.c_uint64 * len(self.arrivals))(*self.arrivals)
            self.queue = self.clock.open(offsets, len(offsets), self.start, ct.byref(error))
            check_error(error.value)
        return self

    def __exit__(self, exc_type, *_):
        if self.queue:
            error = self.clock.close(self.queue)
            if exc_type is None:
                check_error(error)

    def read(self, consumed, now):
        if self.queue:
            check_error(self.clock.read(self.queue, consumed, self.times, ct.byref(self.published)))
            return self.published.value
        published = consumed
        while published < len(self.arrivals) and self.start + self.arrivals[published] <= now:
            self.times[published] = now
            published += 1
        return published

    def idle(self, consumed, horizon):
        if self.queue:
            check_error(self.clock.wait(self.queue, consumed, horizon))
        else:
            check_error(self.clock.sleep_until(min(horizon, self.start + self.arrivals[consumed])))


class ReleaseEstimator(Estimator):
    def __init__(self, policy, history):
        self.every = 20 if policy == "rolling_step20" else 1
        super().__init__("rolling20" if policy == "rolling_step20" else policy, history)
        self.applied = self.initial

    def gain(self, family):
        return self.applied if self.policy == "rolling20" else super().gain(family)

    def observe(self, family, work, estimate):
        updated = super().observe(family, work, estimate)
        if self.policy != "rolling20":
            return updated
        rule = self.rule(family)
        if rule.completed % self.every:
            return False
        self.applied = rule.gain
        return True


@dataclass
class JobState:
    job: Job
    delivered_s: float = 0.0
    start_ns: int | None = None
    finish_ns: int | None = None
    kernel_cpu_ns: int = 0
    digest: int | None = None
    first_mode: str | None = None
    first_gain: float | None = None
    applied: bool = False


class KernelPayload:
    def __init__(self, hardware, trace, unit_s):
        self.hardware = hardware
        self.unit_s = unit_s
        self.remaining = list(trace.units)
        self.digests = [job.index + 1007 for job in trace.jobs]
        self.quanta = {f: max(1, round(QUANTUM_HIGH_S / unit_s[f])) for f in FAMILIES}

    def step(self, job, _):
        index, family = job.index, job.family
        units = min(self.quanta[family], self.remaining[index])
        before = time.thread_time_ns()
        digest = self.hardware.work(family, self.digests[index], units)
        cpu = time.thread_time_ns() - before
        self.digests[index] = digest
        self.remaining[index] -= units
        return self.remaining[index] == 0, units * self.unit_s[family], cpu, digest


class SpeechPayload:
    def __init__(self, worker, assignments, rate):
        self.worker, self.assignments, self.rate = worker, assignments, rate

    def step(self, job, mode):
        stream, frame = self.assignments[job.index]
        cpu = self.worker.infer(stream, frame)
        scale = self.rate if mode == "background" else 1.0
        return True, scale * cpu / NS, cpu, self.worker.digest()


def run_trial(clock, hardware, trace, policy, arm, low_rate, payload):
    arrivals = [round(job.arrival_s * NS) for job in trace.jobs]
    states = [JobState(job) for job in trace.jobs]
    observer = ReleaseEstimator(policy, trace.history)
    waiting = []
    consumed = updates = switches = 0
    mode = "initiated"
    hardware.set_mode(mode)
    before = hardware.check_thermal()
    peak = before
    start = clock.now() + LEAD_NS
    horizon = start + round(HORIZON_S * NS)
    next_thermal = start
    with ReleasePath(clock, arrivals, start, arm) as path:
        check_error(clock.sleep_until(start))
        while (now := clock.now()) < horizon:
            if now >= next_thermal:
                peak = max(peak, hardware.check_thermal())
                next_thermal = now + 100_000_000
            ready = path.read(consumed, clock.now())
            waiting.extend(states[consumed:ready])
            consumed = ready
            if not waiting:
                if consumed == len(states):
                    break
                path.idle(consumed, horizon)
                continue
            waiting.sort(key=lambda item: (item.job.deadline_s, item.job.index))
            item = waiting[0]
            decision = (clock.now() - start) / NS
            requested = choose_mode(waiting, decision, observer, low_rate)
            if requested != mode:
                hardware.set_mode(requested)
                mode = requested
                switches += 1
            dispatch = clock.now()
            if dispatch >= horizon:
                break
            if item.start_ns is None:
                item.start_ns = dispatch - start
                item.first_mode = mode
                item.first_gain = observer.gain(item.job.family)
            done, work, cpu, digest = payload.step(item.job, mode)
            item.kernel_cpu_ns += cpu
            item.delivered_s += work
            if done:
                item.finish_ns = clock.now() - start
                item.digest = digest
                waiting.pop(0)
                if item.finish_ns <= horizon - start:
                    item.applied = observer.observe(item.job.family, item.delivered_s, item.job.estimate_s)
                    updates += item.applied
        if path.queue:
            path.read(consumed, clock.now())
        enqueue = [stamp - start if stamp else None for stamp in path.times]
    hardware.set_mode("initiated")
    peak = max(peak, hardware.check_thermal())
    entries = []
    for item, due, queued in zip(states, arrivals, enqueue, strict=True):
        deadline = round(item.job.deadline_s * NS)
        entries.append(dict(index=item.job.index, family=item.job.family, due_ns=due, enqueue_ns=queued,
                            start_ns=item.start_ns, finish_ns=item.finish_ns, deadline_ns=deadline,
                            missed=item.finish_ns is None or item.finish_ns > deadline,
                            cpu_ns=item.kernel_cpu_ns, digest=item.digest, estimate_s=item.job.estimate_s,
                            observed_s=item.delivered_s, first_mode=item.first_mode,
                            first_gain=item.first_gain, applied=item.applied))
    return dict(jobs=entries, updates=updates, qos_switches=switches, thermal_before=before, peak_thermal=peak)


def calibrate(hardware, speech):
    kernels, audio = [], []
    fit_frames = tuple(speech.frame(CALIBRATION_CLIP, index) for index in range(360))
    for pair in range(8):
        for family in FAMILIES:
            for mode in (MODES if (pair + FAMILIES.index(family)) % 2 == 0 else MODES[::-1]):
                hardware.check_thermal()
                hardware.set_mode(mode)
                digest = pair + 107
                end = time.perf_counter() + .12
                cpu = units = 0
                while time.perf_counter() < end:
                    begin = time.thread_time_ns()
                    digest = hardware.work(family, digest, FIT_CHUNK[family])
                    cpu += time.thread_time_ns() - begin
                    units += FIT_CHUNK[family]
                kernels.append(dict(pair=pair, mode=mode, family=family, units=units, kernel_cpu_s=cpu / NS))
        for mode in (MODES if pair % 2 == 0 else MODES[::-1]):
            hardware.check_thermal()
            hardware.set_mode(mode)
            with speech.worker(1) as worker:
                offset = pair * 16
                timing = [worker.infer(0, frame) for frame in fit_frames[offset:offset + 220]]
            audio.append(dict(pair=pair, mode=mode, cpu_ns=timing[40:]))
    hardware.set_mode("initiated")
    unit_s, low_rate = fit_rates(kernels)
    med = {mode: stats.median(t for row in audio if row["mode"] == mode for t in row["cpu_ns"]) / NS
           for mode in MODES}
    if not 0.05 < med["initiated"] / med["background"] < 1.5:
        raise ValueError("Unexpected effective RNNoise service-rate ratio")
    busy_streams = min(16, max(2, round(.0065 / med["background"])))
    return dict(unit_s=unit_s, low_rate=low_rate, speech_s=med["initiated"],
                speech_low_rate=med["initiated"] / med["background"], speech_busy_streams=busy_streams,
                median_frame_cpu_s=med, kernel_fit=kernels, speech_fit=audio)


def speech_trace(seed, speech, fit):
    generator = random.Random(seed)
    count = fit["speech_busy_streams"]
    packets = []
    for stream in range(count):
        clip = EVALUATION_CLIPS[(generator.randrange(2) + stream) % 2]
        offset = generator.randrange(1800, 3400)
        phase_us = stream * 4500 // max(1, count - 1)
        first = 0 if stream == 0 else 48
        for tick in range(first, 96):
            due = (tick * 10000 + phase_us) / 1_000_000
            packets.append((due, stream, clip, offset + tick - first))
    packets.sort()
    estimate = fit["speech_s"]
    history = tuple(dict(observed_work=estimate, estimate=estimate) for _ in range(20))
    jobs = tuple(Job(index, due, due + .010, "speech", estimate)
                 for index, (due, _, _, _) in enumerate(packets))
    trace = Trace(jobs, (1,) * len(jobs), history, seed, "speech")
    assignments = tuple((stream, speech.frame(clip, offset)) for _, stream, clip, offset in packets)
    signature = hashlib.sha256(json.dumps([fingerprint(trace), packets, speech.pcm_hashes], sort_keys=True).encode())
    return trace, assignments, signature.hexdigest()


def treatment_order(day, session, block, workload):
    treatments = [(arm, policy) for arm in ARMS for policy in RULES]
    random.Random(260117 + day * 900 + session * 30 + WORKLOADS.index(workload)).shuffle(treatments)
    n = len(treatments)
    offsets = [0]
    for index in range(1, n):
        offsets.append((index + 1) // 2 if index % 2 else n - index // 2)
    return [treatments[(offset + block) % n] for offset in offsets]


def stamp():
    return datetime.now(timezone.utc).isoformat()


def acquire(session_file, hardware, clock, speech, fit, day, session, pilot=False):
    blocks = 2 if pilot else BLOCKS_PER_SESSION
    with session_file.open("xb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as stream:
        for block in range(blocks):
            seed = (3600 if pilot else 8000 + day * 1000 + session * 100) + block
            workloads = list(WORKLOADS)
            random.Random(seed).shuffle(workloads)
            for workload in workloads:
                if workload == "kernel":
                    trace = make_trace(seed, "shift", fit["unit_s"])
                    low_rate = fit["low_rate"]
                    signature = fingerprint(trace)
                else:
                    trace, assignments, signature = speech_trace(seed, speech, fit)
                    low_rate = {"speech": fit["speech_low_rate"]}
                for slot, (arm, policy) in enumerate(treatment_order(day, session, block, workload)):
                    time.sleep(TRIAL_REST_S)
                    if workload == "kernel":
                        payload = KernelPayload(hardware, trace, fit["unit_s"])
                        values = run_trial(clock, hardware, trace, policy, arm, low_rate, payload)
                    else:
                        with speech.worker(fit["speech_busy_streams"]) as worker:
                            payload = SpeechPayload(worker, assignments, fit["speech_low_rate"])
                            values = run_trial(clock, hardware, trace, policy, arm, low_rate, payload)
                    row = dict(design=DESIGN, day=day, session=session, block=block, seed=seed, slot=slot,
                               arm=arm, policy=policy, workload=workload, trace_sha256=signature, **values)
                    stream.write((json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n").encode())
                stream.flush()
            print(f"Native release study, {'pilot' if pilot else f'day {day} / session {session}'}, block {block + 1}/{blocks}",
                  flush=True)


def main():
    parser = argparse.ArgumentParser(description="Measure matched release paths on Apple Silicon using CPU jobs.")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, default=Path(".build/release_inputs"))
    parser.add_argument("--build", type=Path, default=Path(".build/release_native"))
    parser.add_argument("--calibration", type=Path, required=True)
    parser.add_argument("--fit", action="store_true")
    parser.add_argument("--pilot", action="store_true")
    parser.add_argument("--day", choices=(1, 2), default=1, type=int)
    parser.add_argument("--sessions", nargs="+", choices=range(1, SESSIONS_PER_DAY + 1), type=int)
    args = parser.parse_args()
    if sum((args.fit, args.pilot, bool(args.sessions))) != 1:
        parser.error("Select exactly one of --fit, --pilot or --sessions")
    if args.sessions and len(set(args.sessions)) != len(args.sessions):
        parser.error("Session IDs must be distinct")
    args.out.mkdir(parents=True, exist_ok=True)
    machine = environment()
    hardware = Hardware(args.build, 11292028)
    try:
        speech = Speech(args.inputs, args.build)
        if args.fit:
            fit_start = stamp()
            fit = calibrate(hardware, speech)
            fit.update(start_utc=fit_start, end_utc=stamp(), environment=machine,
                       inputs={name: pair[1] for name, pair in INPUTS.items()}, pcm=speech.pcm_hashes,
                       decoder=speech.decoder, design=DESIGN)
            with args.calibration.open("x") as calibration:
                json.dump(fit, calibration, indent=2)
            print(json.dumps({key: fit[key] for key in ('low_rate', 'median_frame_cpu_s', 'speech_busy_streams')}),
                  flush=True)
            return
        fit = json.loads(args.calibration.read_text())
        if fit["design"] != DESIGN or fit["pcm"] != speech.pcm_hashes:
            raise ValueError("Calibration and native inputs differ")
        if any(machine[key] != fit["environment"][key] for key in ("model", "chip", "build")):
            raise ValueError("Calibrate on the same hardware and OS build used for acquisition")
        clock = ReleaseClock(args.build)
        prior_day = sorted(args.out.glob("day1_session*.json"))
        if args.day == 2 and args.sessions:
            earlier_dates = {json.loads(path.read_text())["local_date"] for path in prior_day}
            today = datetime.now().astimezone().date().isoformat()
            if not earlier_dates or max(earlier_dates) >= today:
                raise ValueError("Day 2 must be recorded on a later local calendar date than day 1")
        for number, session in enumerate((0,) if args.pilot else args.sessions):
            if number:
                time.sleep(SESSION_REST_S)
            label = "pilot" if args.pilot else f"day{args.day}_session{session}"
            raw = args.out / f"{label}.jsonl.gz"
            info = args.out / f"{label}.json"
            metadata = dict(start_utc=stamp(), local_date=datetime.now().astimezone().date().isoformat(),
                            environment=environment(), design=DESIGN, complete=False, day=args.day,
                            session=session, pilot=args.pilot, load_start=os.getloadavg(),
                            plan_sha256=hashlib.sha256(PLAN.read_bytes()).hexdigest(),
                            fit_sha256=hashlib.sha256(args.calibration.read_bytes()).hexdigest(),
                            sources={source: hashlib.sha256(Path(__file__).with_name(source).read_bytes()).hexdigest()
                                     for source in ("release_study.py", "release_clock.c", "speech.py", "scheduler.py",
                                                    "protocol.py", "hardware.py", "kernels.m", "acquire.py")})
            with info.open("x") as file:
                json.dump(metadata, file, indent=2)
            acquire(raw, hardware, clock, speech, fit, args.day, session, args.pilot)
            metadata.update(complete=True, end_utc=stamp(), load_end=os.getloadavg(),
                            end_power_source=environment()["power_source"],
                            sha256=hashlib.sha256(raw.read_bytes()).hexdigest())
            info.write_text(json.dumps(metadata, indent=2) + "\n")
    finally:
        hardware.close()


if __name__ == "__main__":
    main()
