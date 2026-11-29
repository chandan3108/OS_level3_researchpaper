import json
from dataclasses import dataclass
from pathlib import Path

from .protocol import FAMILIES, HORIZON_S, MODES, POLICIES, SCENARIOS, make_trace
from .scheduler import execute

ZERO_COST = dict(decision=0.0, switch=0.0, observation=0.0, update=0.0)
LEGACY_COST = dict(decision=50e-6, switch=300e-6, observation=10e-6, update=50e-6)
PUBLIC_UNIT_S = {"integer": 1e-9, "memory": 40e-9}


@dataclass(frozen=True)
class Profile:
    name: str
    label: str
    rate: dict
    incremental_w: dict
    idle_w: float


class Simulated:
    def __init__(self, profile, costs):
        self.profile = profile
        self.costs = costs
        self.clock = 0.0
        self.active = {(family, mode): 0.0 for family in FAMILIES for mode in MODES}

    def now(self):
        return self.clock

    def idle(self, duration):
        self.clock += max(0.0, duration)

    def check(self, clock):
        return None

    def cpu_ns(self):
        return 0

    def charge(self, event, mode, family):
        duration = self.costs[event]
        self.active[family, mode] += duration
        self.clock += duration

    def switch(self, mode, family):
        self.charge("switch", mode, family)

    def work(self, family, state, units, work_s, mode):
        seconds = work_s / self.profile.rate[family][mode]
        self.clock += seconds
        self.active[family, mode] += seconds
        return 0, seconds

    def energy(self):
        idle_energy = self.profile.idle_w * max(HORIZON_S, self.clock)
        low, high = (
            sum(self.active[family, mode] * self.profile.incremental_w[family][mode]
                for family in FAMILIES) for mode in MODES
        )
        return idle_energy, low, high


def lit_data():
    return json.loads(Path(__file__).with_name("source_data.json").read_text())


def public_profiles():
    public = lit_data()
    anchors = public["sources"]["oakley_power"]["workloads"]
    slow = public["sources"]["cpuperf"]["high_to_low_slowdown"]
    pairs = dict(zip(FAMILIES, ("scalar_fp", "neon")))
    normal_rates = {family: anchors[key]["p_time_s"] / anchors[key]["e_time_s"]
                    for family, key in pairs.items()}
    slow_rates = {family: 1 / slow[key]
                  for family, key in zip(FAMILIES, ("dependent_add", "stream"))}
    slope_power = {
        family: dict(background=anchors[key]["e_increment_w"],
                     initiated=anchors[key]["p_increment_w"])
        for family, key in pairs.items()
    }
    energy_power = {
        family: dict(background=anchors[key]["e_energy_j"] / anchors[key]["e_time_s"],
                     initiated=anchors[key]["p_energy_j"] / anchors[key]["p_time_s"])
        for family, key in pairs.items()
    }
    idle = public["public_defaults"]["idle_w"]
    legacy_low = public["public_defaults"]["legacy_low_rate"]

    def profile(name, label, rates, powers):
        return Profile(name, label,
                       {family: dict(background=rates[family], initiated=1.0) for family in FAMILIES},
                       powers, idle)

    return {
        p.name: p for p in (
            profile("legacy", "Original assumptions, two modes",
                    dict.fromkeys(FAMILIES, legacy_low),
                    {family: dict(background=.65 * (1 + 5 * legacy_low**3) - idle, initiated=6 - idle)
                     for family in FAMILIES}),
            profile("spillover", "M4 Pro spillover rates and marginal power",
                    normal_rates, slope_power),
            profile("spillover_energy", "M4 Pro spillover with energy-derived power",
                    normal_rates, energy_power),
            profile("background", "M4 Pro slower background rates",
                    slow_rates, slope_power),
            profile("background_energy", "Slower background with energy-derived power",
                    slow_rates, energy_power),
            profile("no_separation", "Similar performance and power under both hints",
                    dict.fromkeys(FAMILIES, 1.0),
                    {family: dict.fromkeys(MODES, slope_power[family]["initiated"])
                     for family in FAMILIES}),
        )
    }


def model_run(trace, policy, unit_s, profile, costs=ZERO_COST, policy_rate=None):
    if policy_rate is None:
        policy_rate = {family: profile.rate[family]["background"] for family in FAMILIES}
    simulation = Simulated(profile, costs)
    row = execute(trace, policy, unit_s, policy_rate, simulation)
    idle, low, high = simulation.energy()
    row.update(
        energy_mj=(idle + low + high) * 1000,
        energy_mj_per_job=(idle + low + high) * 1000 / row["admitted"],
        miss_pct=100 * row["misses"] / row["admitted"],
        idle_mj=idle * 1000,
        background_extra_mj=low * 1000,
        initiated_extra_mj=high * 1000,
    )
    return row


def demo_case(profile_name, scenario, seed, cost="zero"):
    profiles = public_profiles()
    if profile_name not in profiles or scenario not in SCENARIOS or not 0 <= seed <= 9999999:
        raise ValueError("Choose a published profile, one error scenario and a valid integer seed")
    costs = {"zero": ZERO_COST, "historical": LEGACY_COST}
    if cost not in costs:
        raise ValueError("Unknown cost setting")
    profile = profiles[profile_name]
    trace = make_trace(seed, scenario, PUBLIC_UNIT_S)
    rows = [model_run(trace, policy, PUBLIC_UNIT_S, profile, costs[cost]) for policy in POLICIES]
    return dict(profile=profile_name, scenario=scenario, seed=seed, cost=cost, rows=rows)
