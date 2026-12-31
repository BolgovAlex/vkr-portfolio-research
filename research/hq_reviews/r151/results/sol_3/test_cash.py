"""Авторские проверки на вымышленных состояниях"""

from fractions import Fraction as Q
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r151 import feed
from api import cash, scored
from run import audit_cash, summarize, unfrozen_flows, write


def synthetic(z, m, n, frozen, e=Q(0), *, status=None):
    total = sum(frozen)
    opened = sum(q * p for q, p in zip(m, z, strict=True) if p is not None)
    if status is None:
        status = "UNKNOWN" if total else "FULL"
    return dict(
        book="H", day="TEST", z=z, m=m, frozen=frozen, C=total, e=e,
        free0=1 - total - e - opened, due=Q(7, 10), past=Q(7, 10), remaining=feed.KEEP,
        plans={arm: dict(status=status, n=n) for arm in feed.ARMS},
    )


def false_accept_example():
    return synthetic(
        (Q(1, 50),) * 37 + (Q(1, 250), None),
        (1,) * 37 + (0, 0), (1,) * 38 + (0,),
        (Q(0),) * 38 + (Q(1, 25),), e=Q(215996, 1000000),
    )


def false_reject_example():
    return synthetic((Q(3, 50),) * 12 + (None, None), (1,) * 12 + (0, 0),
                     (1,) * 12 + (0, 0), (Q(0),) * 12 + (Q(1, 50), Q(1, 50)))


class CashTests(unittest.TestCase):
    def test_exact_cash_and_false_accept_at_full_radius(self):
        row = false_accept_example()
        result = cash(row, "K", Q(1))
        self.assertEqual(row["free0"], Q(4004, 1000000))
        self.assertEqual(result["free"], Q(0))
        self.assertEqual(result["current"], -Q(6777996, 10**9))
        self.assertEqual(result["fixed"], Q(8237004, 10**9))
        reserves = scored(row, "K", Q(1))
        self.assertGreaterEqual(min(v for k, v in reserves.items() if k != "current"), 0)
        self.assertEqual(cash(row, "K", Q(0))["free"], result["free"])

        extra_buy = (1,) * 37 + (2, 0)
        after = cash(row, "K", Q(1), n=extra_buy)
        self.assertEqual(after["free"], -row["free0"])
        self.assertGreater(after["free"] + row["C"], 0)
        self.assertGreater(after["free"] + (1 - feed.F) * row["e"], 0)

    def test_fixed_threshold_can_also_reject_a_valid_package(self):
        row = false_reject_example()
        result = cash(row, "J", Q(1))
        self.assertEqual(result["current"], Q(14445, 10**6))
        self.assertEqual(result["fixed"], -Q(15495, 10**6))
        self.assertGreaterEqual(min(v for k, v in scored(row, "J", Q(1)).items() if k != "fixed"), 0)

    def test_settlement_and_old_deadlines_with_one_unfilled_share(self):
        row = synthetic((Q(1, 50), Q(1, 50), None), (4, 0, 0), (2, 1, 0),
                        (Q(0), Q(0), Q(1, 20)), e=Q(12, 100))
        flows = unfrozen_flows(feed, row, row["plans"]["K"]["n"])
        free, settled, paid_fee, _ = flows
        self.assertEqual(free, Q(72998, 100000))
        self.assertEqual(settled, Q(86984, 100000))
        self.assertEqual(paid_fee, Q(16, 100000))
        for d in feed.RADII:
            audit_cash(feed, row, flows, d, scored(row, "K", d))
        self.assertEqual(cash(row, "K", Q(0))["current"], cash(row, "K", Q(0))["fixed"])

    def test_bridge_and_both_directions_on_counts_only_export(self):
        known = synthetic((Q(1, 20),), (1,), (1,), (Q(0),))
        rows = [dict(**{**row, "book": book, "day": day})
                for book in feed.BOOKS for day, row in enumerate((false_accept_example(), false_reject_example(), known))]
        result = summarize(rows, feed, (0, 1, 2))
        end = [r for r in result["protection"] if r["scope"] == "UNKNOWN" and r["radius_pct"] == 100]
        self.assertEqual(result["checks"]["r150_bridge"], 6)
        self.assertTrue(all(r["cases"] == 2 and r["overall_false_accept"] == r["overall_false_reject"] == 1 for r in end))
        self.assertTrue(all(r["active_false_accept"] == 1 and r["active_false_reject"] == 0 for r in end))
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            write(out, result)
            saved = json.loads((out / "summary.json").read_text())
            self.assertEqual(saved["publication"], "COUNTS_ONLY")
            for key, labels in (("scope", ("book", "arm")), ("protection", ("book", "arm", "scope"))):
                for record in saved[key]:
                    self.assertTrue(all(type(v) is int and v >= 0 for k, v in record.items() if k not in labels))


if __name__ == "__main__":
    unittest.main()
