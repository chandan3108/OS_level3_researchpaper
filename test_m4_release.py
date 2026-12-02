from collections import Counter
import unittest

from m4study.release_analysis import check_job, make_contrast, verdict
from m4study.release_study import ARMS, RULES, ReleaseEstimator, treatment_order


class ReleaseDesignTests(unittest.TestCase):
    def test_order_balances_positions_and_immediate_predecessors(self):
        orders = [treatment_order(1, 2, block, "speech") for block in range(12)]
        all_treatments = set((arm, policy) for arm in ARMS for policy in RULES)
        for position in zip(*orders, strict=True):
            self.assertEqual(set(position), all_treatments)
        predecessors = Counter(pair for order in orders for pair in zip(order, order[1:]))
        self.assertEqual(len(predecessors), 12 * 11)
        self.assertEqual(set(predecessors.values()), {1})

    def test_rolling_cadence_preserves_the_mean_calculation(self):
        history = [dict(observed_work=1.0, estimate=1.0) for _ in range(20)]
        immediate = ReleaseEstimator("rolling20", history)
        delayed = ReleaseEstimator("rolling_step20", history)
        for observation in range(1, 41):
            value = 1.4 if observation <= 27 else .8
            self.assertTrue(immediate.observe("speech", value, 1.0))
            self.assertEqual(delayed.observe("speech", value, 1.0), observation % 20 == 0)
            self.assertEqual(immediate.rule("speech").gain, delayed.rule("speech").gain)
            if observation % 20 == 0:
                self.assertEqual(immediate.gain("speech"), delayed.gain("speech"))
            elif observation < 20:
                self.assertEqual(delayed.gain("speech"), 1.0)

    def test_partial_timestamps_count_as_misses_and_keep_order(self):
        row = dict(index=0, due_ns=0, enqueue_ns=19, start_ns=None, finish_ns=None,
                   deadline_ns=15, missed=True, digest=None)
        check_job(row, 0)
        with self.assertRaises(ValueError):
            check_job(dict(row, start_ns=10), 0)
        with self.assertRaises(ValueError):
            check_job(dict(row, missed=False), 0)

    def test_interaction_sign_and_practical_verdict(self):
        trials = []
        misses = {("self", "ewma"): 50., ("self", "batch20"): 40.,
                  ("producer", "ewma"): 20., ("producer", "batch20"): 30.}
        for session in (1, 2):
            for block in range(3):
                for (arm, policy), rate in misses.items():
                    trials.append(dict(session=session, block=block, arm=arm, policy=policy, miss_pp=rate))
        estimate = make_contrast(trials, "example", ((1, "producer", "ewma"), (-1, "producer", "batch20"),
                                                      (-1, "self", "ewma"), (1, "self", "batch20")))
        self.assertEqual(estimate["effect_pp"], -20.)
        self.assertEqual(estimate["interval_pp"], [-20., -20.])
        self.assertEqual(verdict([-4., 4.], 5.), "within the practical margin")
        self.assertEqual(verdict([-5., 4.], 5.), "practical change unresolved")


if __name__ == "__main__":
    unittest.main()
