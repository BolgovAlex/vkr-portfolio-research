import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import numpy as np
from r134.results.astra import aggregate as agg
from r134.results.astra.diagnosis import compare, rank_stats


def fake(day, end, values, mass):
    y = np.array(values,dtype=float)
    known = np.isfinite(y)
    n = len(y)
    forecast = np.repeat(np.array([0., .1, .05]), n*9).reshape(3,n,9)
    weights = {"EQUAL":np.ones(n)/n, "H":np.asarray(mass), "B":np.asarray(mass)[::-1]}
    scores = {w:compare(forecast,y,known,x) for w,x in weights.items()}
    checks = dict.fromkeys(("crossing_rows","crossing_pairs","below_floor"),0)
    return dict(n=n, observed=int(known.sum()), day=day, end=end, scores=scores,
                rank=rank_stats(np.stack([np.arange(n),-np.arange(n)]), y, known),
                nav={"B":100000.,"H":100000.}, log_gap=0., checks={"H":checks,"B":checks})


class Scores(unittest.TestCase):
    def setUp(self):
        self.rows = [
            fake("2019-05-31","2019-06-28",[0.,.2],[0.,.1]),
            fake("2019-06-28","2019-07-31",[.2,.2,.2,None],[0,0,0,.1]),
        ]

    def test_strict_boundary(self):
        scope = agg.scopes(self.rows)
        self.assertEqual(scope,dict(signals=2,ready=2,strict_signals=1,strict_ready=1,evaluated=1))
        output = agg.aggregate(self.rows)
        strict, late, full = output["ranks"]
        self.assertAlmostEqual(strict["H_rho"], 1.)
        self.assertAlmostEqual(strict["B_rho"], -1.)
        self.assertEqual(late["status"],"UNKNOWN")
        self.assertIsNone(late["B_rho"])
        self.assertEqual(full["incomplete"],1)
        self.assertEqual(full["paired"],1)

    def test_equal_months(self):
        # У первого месяца два ответа, у второго три
        equal = {v["level"]:v for v in agg.quality("ALL", self.rows, "EQUAL")}
        self.assertAlmostEqual(equal["50"]["H_bp"], (.05+.1)*5000)
        self.assertAlmostEqual(equal["50"]["H_hit"], .25)
        self.assertAlmostEqual(equal["50"]["H_error_pp"], -25.)
        self.assertAlmostEqual(equal["NINE"]["B_minus_H_bp"],
                               (equal["THREE"]["B_minus_H_bp"]+2*equal["OTHER_SIX"]["B_minus_H_bp"])/3)
        self.assertIsNone(equal["NINE"]["H_hit"])

    def test_unknown_weight_and_signs(self):
        mass = agg.mass_table("ALL", self.rows, "H")
        self.assertEqual(mass["unknown_dates"],1)
        self.assertEqual(mass["positive_unknown"],1)
        self.assertAlmostEqual(mass["mean_missing_share"],.5)
        score = list(agg.quality("LATE",self.rows[1:],"H"))[-1]
        self.assertEqual(score["status"],"UNKNOWN")
        self.assertIsNone(score["B_minus_H_bp"])
        comparison = agg.concordance("ALL",self.rows)
        row, = [v for v in comparison if v["weight"]=="H" and v["second"]=="GROWTH"]
        self.assertEqual(row["paired"],1)
        self.assertEqual(row["B_tie"],1)

    def test_constant_always_paired(self):
        rows = [fake("2019-07-31","2019-08-30",[.1,.1],[.1,0.])]
        stats = agg.ranking("TEST",rows)
        self.assertEqual(stats["actual_constant"],1)
        self.assertEqual(stats["paired"],0)
        self.assertEqual(stats["actual_sd_bp"],0)
        self.assertIsNone(stats["H_rho"])
