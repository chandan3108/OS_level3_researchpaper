import random
from dataclasses import dataclass

RELEASE_S = 0.96
HORIZON_S = 1.24
SHIFT_S = 0.48
MARGIN = 0.10
QUANTUM_HIGH_S = 0.001
NATIVE_BLOCKS = 12
PUBLIC_BLOCKS = 20
SCENARIOS = ("steady", "shift", "noise", "opposing")
POLICIES = ("frozen", "ewma", "batch5", "batch20", "rolling20", "family5", "always_high")
FAMILIES = ("integer", "memory")
MODES = ("background", "initiated")
DESIGN_VERSION = 2


@dataclass(frozen=True)
class Job:
    index: int
    arrival_s: float
    deadline_s: float
    family: str
    estimate_s: float


@dataclass(frozen=True)
class Trace:
    jobs: tuple
    units: tuple
    history: tuple
    seed: int
    scenario: str


def make_trace(seed, scenario, unit_s):
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown error scenario: {scenario}")
    stream = random.Random(seed)
    errors = random.Random(seed + 120000)
    past = random.Random(seed + 230000)

    def bias(rng):
        return rng.lognormvariate(-0.25**2 / 2, 0.25)

    history = []
    for index in range(20):
        work = past.uniform(0.003, 0.007)
        ratio = bias(past) if scenario == "noise" else 1.3
        history.append({"observed_work": work, "estimate": work * ratio})

    index = 0
    release_ms = 0
    jobs, sizes = [], []
    while release_ms < RELEASE_S * 1000:
        family = stream.choice(FAMILIES)
        release = release_ms / 1000
        relative_deadline = stream.choice((0.020, 0.025, 0.030))
        units = max(1, round(stream.uniform(0.003, 0.007) / unit_s[family]))
        work = units * unit_s[family]
        ratio = 1.3
        if scenario == "noise":
            ratio = bias(errors)
        elif release >= SHIFT_S and (scenario == "shift" or
                (scenario == "opposing" and family == "memory")):
            ratio = 0.7
        jobs.append(Job(index, release, release + relative_deadline, family, work * ratio))
        sizes.append(units)
        index += 1
        release_ms += 18 if (release_ms // 120) % 2 == 0 else 8
    return Trace(tuple(jobs), tuple(sizes), tuple(history), seed, scenario)

