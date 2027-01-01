"""Авторские проверки общих вершин, точной ничьей и пропуска"""

from copy import deepcopy
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r192 import feed
from r192.results.sol_3.api import _haircut, money, study


class MoneyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = study()

    def test_published_bounds_and_one_law_decomposition(self):
        r = self.result
        self.assertEqual(r["status"], "PASS")
        bh = r["B-H"]
        self.assertEqual((bh["net"]["low_id"], bh["net"]["high_id"]), (85, 10))
        self.assertEqual(D(bh["net"]["low"]).quantize(D("0.000000000001")), D("1723.181406611111"))
        self.assertEqual(D(bh["without_claims"]["low"]).quantize(D("0.000000000001")), D("1852.716962166667"))
        self.assertEqual(r["K-B"]["claims"]["low_id"], 0)
        self.assertEqual(r["K-B"]["claims"]["high_id"], 0)
        self.assertEqual(r["K-B"]["net"], r["K-B"]["without_claims"])
        for pair in ("B-H", "K-B", "K-H"):
            result = r["haircut"][pair]
            self.assertIsNone(result["zero_witness"])
            interval, = result["intervals"]
            self.assertEqual((D(interval["low"]), D(interval["high"]), interval["signs"]),
                             (0, 1, ["POSITIVE"]))
            self.assertTrue(interval["low_inclusive"] and interval["high_inclusive"])
            for edge in ("low", "high"):
                witness = r["witnesses"][pair][edge]
                self.assertEqual(witness["id"], r[pair]["net"][f"{edge}_id"])
                self.assertEqual(witness["pairs"][pair]["net"], r[pair]["net"][edge])
                with localcontext() as ctx:
                    ctx.prec = 64
                    for row in witness["pairs"].values():
                        net = D(row["other_pre_fee"]) + D(row["claims"]) - D(row["fees"])
                        self.assertLess(abs(net - D(row["net"])), D("1e-58"))
                    margins = witness["pairs"]
                    net = D(margins["B-H"]["net"]) + D(margins["K-B"]["net"])
                    self.assertLess(abs(net - D(margins["K-H"]["net"])), D("1e-58"))

    def test_exact_crossing_and_full_haircut_tie(self):
        r = _haircut((F(1),), (F(3),))
        intervals = r["intervals"]
        self.assertEqual([(i["low"], i["high"], i["signs"]) for i in intervals], [
            (F(0), F(1, 3), ["POSITIVE"]),
            (F(1, 3), F(1, 3), ["ZERO"]),
            (F(1, 3), F(1), ["NEGATIVE"]),
        ])
        self.assertEqual([(i["low_inclusive"], i["high_inclusive"]) for i in intervals],
                         [(True, False), (True, True), (False, True)])
        self.assertEqual(r["zero_witness"]["haircut"], F(1, 3))
        full = _haircut((F(2),), (F(2),))
        self.assertEqual(full["zero_witness"]["haircut"], 1)
        self.assertEqual(full["intervals"][-1]["signs"], ["ZERO"])

    def test_zero_on_a_mixture_with_equal_claims(self):
        r = _haircut((F(-1), F(2)), (F(0), F(0)))
        interval, = r["intervals"]
        self.assertEqual(interval["signs"], ["NEGATIVE", "ZERO", "POSITIVE"])
        self.assertTrue(interval["low_inclusive"] and interval["high_inclusive"])
        mix = r["zero_witness"]["mix"]
        self.assertEqual([(row["id"], row["weight"]) for row in mix], [(0, F(2, 3)), (1, F(1, 3))])
        self.assertEqual(sum(row["weight"] * (-1, 2)[row["id"]] for row in mix), 0)

    def test_missing_claim_does_not_replace_it_by_zero(self):
        cells, vertices, bench = feed.cells(), feed.vertices(), feed.benchmarks()
        cells[0]["B"]["receivable"] = None
        saved = deepcopy(cells)
        r = money(cells, vertices, bench)
        self.assertEqual(r["status"], "UNKNOWN")
        self.assertEqual(r["B-H"]["net"], self.result["B-H"]["net"])
        self.assertIsNone(r["B-H"]["claims"]["low"])
        self.assertIsNone(r["B-H"]["without_claims"]["low"])
        self.assertEqual(r["K-H"]["status"], "PASS")
        self.assertEqual(cells, saved)
        with self.assertRaisesRegex(ValueError, "^STOP cells"):
            money(cells[::-1], vertices, bench)


if __name__ == "__main__":
    unittest.main()
