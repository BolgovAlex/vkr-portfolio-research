from fractions import Fraction as Q
from math import fsum, log
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r172 import feed
from r172.results.sol_2 import account, app
from r172.results.sol_2.api import _public, attribution


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self.capital, self.names, self.prices, self.pair = app.plan_from(app.SAMPLE)

    def test_exact_balance_and_full_calendar(self):
        p = self.pair
        dates = [f"{2100 + i // 12:04d}-{i % 12 + 1:02d}-01" for i in range(270)]
        moves = (Q("0.10"), Q("0.05"), Q("-0.09"))
        expected = feed.outcome(p, moves)
        g, terms = account.close(p, moves)
        self.assertEqual(p["amount"], Q("0.108"))
        self.assertEqual(p["fee"], Q("0.000108"))
        self.assertEqual(p["cash"], Q("0.891892"))
        self.assertEqual(g, (Q("1.003852"), Q("0.995212")))
        self.assertEqual(g, expected["g"])
        self.assertAlmostEqual(terms["total"], log(1.003852 / 0.995212))
        self.assertLess(terms["right_only"], 0)
        self.assertGreater(terms["common"], 0)
        self.assertAlmostEqual(fsum(terms[k] for k in account.FIELDS[:3]), terms["total"])
        flat_active = feed.empty() | {"v": ((Q(0),) * len(moves),) * 2}
        rows = [
            {"day": day, "ready": i < 6, "actual": moves if i < 6 else (),
             "pairs": {key: (p | expected if key == "BH" else flat_active)
                       if i < 6 else feed.empty() for key in feed.PAIRS}}
            for i, day in enumerate(dates)
        ]
        result = attribution(iter(rows))
        self.assertEqual(result["BH"]["total"], round(10000 * 6 * terms["total"] / 270, 6))
        self.assertEqual(result["BH"]["balance_ok"], 270)
        self.assertEqual(result["BH"]["invested"], 6)
        self.assertEqual(result["BM"]["invested"], 0)
        self.assertIsNone(result["BM"]["total"])

    def test_equal_valuations_and_required_marks(self):
        p = self.pair
        g, terms = account.close(p, (Q("0.10"),) * 3)
        self.assertEqual(g[0], g[1])
        self.assertEqual(terms["total"], 0)
        self.assertAlmostEqual(terms["left_only"], float(Q("0.0072") / g[0]))
        self.assertAlmostEqual(fsum(terms[k] for k in account.FIELDS[:3]), 0)
        with self.assertRaises(account.MissingOutcome):
            account.close(p, (Q(0), None, Q(0)))
        v = tuple(side + (Q(0),) for side in p["v"])
        self.assertEqual(account.close(p | {"v": v}, (Q("0.10"),) * 3 + (None,))[0], g)
        with self.assertRaises(ValueError):
            account.check_open(p | {"cash": p["cash"] + p["fee"]})

    def test_withholds_reconstructible_small_component(self):
        series = {pair: {key: [0.0] * 270 for key in account.FIELDS} for pair in feed.PAIRS}
        left = [0.003 + i / 100000 for i in range(270)]
        right = [-0.002 + i / 200000 for i in range(270)]
        common = [0.0007] * 4 + [1e-11] * 266
        series["BH"] = dict(left_only=left, right_only=right, common=common,
                            total=[fsum(v) for v in zip(left, right, common, strict=True)])
        public = _public(series)["BH"]
        self.assertIsNotNone(public["total"])
        self.assertIsNone(public["common"])
        self.assertTrue(public["left_only"] is None or public["right_only"] is None)

    def test_withholds_recovered_difference_between_pairs(self):
        series = {pair: {key: [0.0] * 270 for key in account.FIELDS} for pair in feed.PAIRS}
        bh = [0.003 + i / 100000 for i in range(270)]
        bm = [0.001 + i / 300000 for i in range(270)]
        hm = [x - y + (0.0008 if i < 4 else 0)
              for i, (x, y) in enumerate(zip(bh, bm, strict=True))]
        for key, values in zip(feed.PAIRS, (bh, bm, hm), strict=True):
            series[key]["left_only"] = series[key]["total"] = values
        public = _public(series)
        self.assertIsNotNone(public["BH"]["total"])
        self.assertIsNotNone(public["BM"]["total"])
        self.assertIsNone(public["HM"]["total"])
        self.assertIsNone(public["HM"]["left_only"])
