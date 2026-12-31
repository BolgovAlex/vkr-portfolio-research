"""Проверки денежного края, порога и границы публикации"""

import sys
import unittest
from math import log1p
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r136 import feed
from r136.results.sol_2 import run, study
from r136.results.sol_2.api import outcome


class StudyTests(unittest.TestCase):
    def test_missing_outcome_of_a_positive_position_is_not_canceled(self):
        baseline = (0.06, 0.03, 0.00)
        other = (0.04, 0.05, 0.00)
        s = dict(c=(0.07, 0.02, 0.00), e=0.1, t=feed.BASE, ready=True, dh=0.02, db=-0.01, P=0.01, N=0.01,
                 end=feed.STRICT_END, weights={name: baseline if name == "full" else other for name in feed.RULES})
        missing = outcome(s, (None, 0.05, None), "full")
        self.assertEqual(set(missing), {"turnover", "fee", "multiplier", "growth"})
        self.assertIsNone(missing["multiplier"])
        self.assertIsNone(missing["growth"])
        self.assertAlmostEqual(missing["turnover"], 0.12)
        self.assertAlmostEqual(missing["fee"], 0.00012)
        result = study.measure(s, study.plan(s), (-0.10, 0.05, None)).contrasts["full"]
        self.assertAlmostEqual(result["fee_saved"], -0.00004)
        self.assertAlmostEqual(result["price"], 0.003)
        self.assertAlmostEqual(result["multiplier"], 0.00296)
        self.assertAlmostEqual(result["growth"], log1p(0.00296 / 0.99538))
        unknown = study.measure(s, study.plan(s), (None, 0.05, None))
        self.assertIsNone(unknown.contrasts["history"]["growth"])
        self.assertEqual(unknown.contrasts["history"]["turnover"], 0)

    def test_empty_package_keeps_mandatory_sale_fee(self):
        s = dict(c=(), e=0.4, t=feed.BASE, ready=False, dh=0, db=0, P=0, N=0, end="2021-12-31",
                 weights=dict.fromkeys(feed.RULES, ()))
        r = outcome(s, (), "robust")
        self.assertAlmostEqual(r["growth"], log1p(-0.0004))
        row = study.measure(s, study.plan(s), ())
        self.assertTrue(row.comparable())
        self.assertFalse(row.active)
        self.assertTrue(all(v["growth"] == 0 for v in row.contrasts.values()))
        report = run.build([row], "CALENDAR_COUNT")
        self.assertEqual(report["status"], "STOP")
        self.assertEqual(report["decision"]["advance"], "UNKNOWN")
        self.assertTrue(all(set(r) == {"period", "control", "metric", "comparable_pairs", "unavailable_pairs",
                                       "nonzero", "sign"} for r in report["late"]))

    def test_tail_uses_exact_five_percent(self):
        values = [i / 100 for i in range(-10, 17)]
        tail = study.tail_vector(values)
        self.assertAlmostEqual(sum(tail), (-0.10 + 0.35 * -0.09) / 1.35)
        self.assertEqual(sum(v != 0 for v in tail), 2)

    def test_disclosure_rejects_small_differences_of_broad_totals(self):
        vectors = dict(full=[0.0001] * 8, half=[0.0001] * 7 + [0.0002], floor=[0.0] * 8)
        self.assertEqual(study.safe_names(vectors), {"full"})
        main = dict(control="full", metric="growth", group="ALL", nonzero=8, common_pairs=20, mean_bps=1, status="OK")
        active = dict(main, group="ACTIVE", common_pairs=10, mean_bps=None, status="WITHHELD")
        minority = dict(active, group="DISAGREE", nonzero=7)
        study.repeat_known_totals([main, active, minority])
        self.assertEqual(active["mean_bps"], 2)
        self.assertIsNone(minority["mean_bps"])

    def test_threshold_uses_strict_lower_bound_and_both_controls(self):
        row = SimpleNamespace(contrasts={
            name: dict(growth=study.DELTA, turnover=-0.01) for name in study.CONTROLS
        })
        cis = [
            dict(control=name, metric="growth", block_months=6,
                 _lower=-study.DELTA if name == "full" else 0 if name == "half" else 0.0001)
            for name in study.CONTROLS
        ]
        decision = study.verdict([row], cis, True)
        self.assertEqual(decision, dict(advance="REJECT", ml_vs_history="PASS", ml_vs_half="REJECT", ml="REJECT"))
        cis[0]["_lower"] = -study.DELTA + 1e-12
        self.assertEqual(study.verdict([row], cis, True)["advance"], "PASS")
        self.assertEqual(study.verdict([row], cis, False)["advance"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
