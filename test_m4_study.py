import json
import math
import unittest
from dataclasses import replace
from pathlib import Path

from m4study.analyze import PowerTrace
from m4study.model import PUBLIC_UNIT_S, demo_case, model_run, public_profiles
from m4study.protocol import POLICIES, make_trace
from m4study.scheduler import Estimator, fingerprint

ROOT = Path(__file__).resolve().parent


class ModelTests(unittest.TestCase):
    def test_error_scenarios_share_inputs(self):
        steady = make_trace(100, "steady", PUBLIC_UNIT_S)
        shift = make_trace(100, "shift", PUBLIC_UNIT_S)
        self.assertEqual(steady.units, shift.units)
        for a, b in zip(steady.jobs, shift.jobs):
            self.assertEqual((a.arrival_s, a.deadline_s, a.family), (b.arrival_s, b.deadline_s, b.family))
        self.assertNotEqual(fingerprint(steady), fingerprint(shift))

    def test_shared_and_family_history(self):
        history = make_trace(100, "opposing", PUBLIC_UNIT_S).history
        pooled = Estimator("batch5", history)
        split = Estimator("family5", history)
        self.assertAlmostEqual(pooled.gain("memory"), split.gain("integer"))
        for _ in range(5):
            pooled.observe("memory", 1.0, 0.7)
            split.observe("memory", 1.0, 0.7)
        self.assertAlmostEqual(pooled.gain("integer"), 1/0.7)
        self.assertAlmostEqual(split.gain("memory"), 1/0.7)
        self.assertAlmostEqual(split.gain("integer"), 1/1.3)

    def test_public_simulation_repeats_exactly(self):
        rows = demo_case("spillover", "noise", 123)
        self.assertEqual(rows, demo_case("spillover", "noise", 123))
        self.assertEqual([r["policy"] for r in rows["rows"]], list(POLICIES))
        self.assertEqual(len({r["trace_sha256"] for r in rows["rows"]}), 1)

    def test_no_separation_controls_software_artifact(self):
        rows = demo_case("no_separation", "shift", 5000)["rows"]
        self.assertLess(max(r["energy_mj"] for r in rows) - min(r["energy_mj"] for r in rows), 1e-9)
        self.assertEqual({r["misses"] for r in rows}, {0})

    def test_power_changes_accounting_only(self):
        p = public_profiles()["background"]
        twice = {k: {m: 2*v for m,v in w.items()} for k,w in p.incremental_w.items()}
        p2 = replace(p, incremental_w=twice)
        trace = make_trace(100, "shift", PUBLIC_UNIT_S)
        a, b = (model_run(trace, "ewma", PUBLIC_UNIT_S, mode) for mode in (p,p2))
        self.assertEqual(a["misses"], b["misses"])
        self.assertEqual(a["last_finish_s"], b["last_finish_s"])
        self.assertAlmostEqual(2*(a["energy_mj"]-a["idle_mj"]), b["energy_mj"]-b["idle_mj"])


class PowerTests(unittest.TestCase):
    def rows(self):
        return [dict(sample=k+1, elapsed_ns=100000000,
                     received_unix_ns=10000000000+(k+1)*100000000,
                     timestamp_unix_s=10, cpu_mw=w, thermal="Nominal",
                     e_active_cores=.2, p_active_cores=.5, e_freq_hz=10, p_freq_hz=30)
                for k,w in enumerate((1000,3000,5000))]

    def test_overlap_weights_in_fixed_window(self):
        study = PowerTrace(self.rows())
        mean, clusters = study.average_for(10050000000, 10225000000)
        self.assertAlmostEqual(mean, (.05+3*.1+5*.025)/.175)
        self.assertAlmostEqual(clusters["p_active_cores"], .5)

    def test_trace_gaps_and_missing_tail_are_rejected(self):
        with self.assertRaises(ValueError):
            PowerTrace(self.rows()[1:])
        with self.assertRaises(ValueError):
            PowerTrace(self.rows()).average_for(10000000000, 10400000000)


class PublishedTests(unittest.TestCase):
    def test_current_snapshot_matches_summary(self):
        source = ROOT / "results/m4/summary.json"
        if not source.exists():
            self.skipTest("Run the analysis first")
        summary = json.loads(source.read_text())
        bundle = (ROOT / "website/assets/study-data.js").read_text()
        data = json.loads(bundle.removeprefix("window.M4_STUDY = ").strip().removesuffix(";"))
        self.assertEqual(data["native_rows"], summary["native_rows"])
        self.assertEqual(data["forecast_rows"], summary["forecast_rows"])
        self.assertEqual(summary["active_native_trials"], 336)
        self.assertEqual(summary["public_evaluations"], 6720)
        self.assertEqual(sum(r["n"] for r in summary["heldout"]), 48)
        for effect in summary["native_effects"]:
            self.assertTrue(math.isfinite(effect["delta"]))
            self.assertEqual(effect["neg"]+effect["pos"]+effect["tied"], effect["n"])


if __name__ == "__main__":
    unittest.main()

