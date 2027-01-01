"""Авторские проверки точной границы и обратного порога"""

from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r206.results.sol_1 import api


def _case(key, start, rows, book="H"):
    orders, fills = {}, {}
    for name, sent, m, limit, q, price in rows:
        orders[name] = dict(sent=sent, m=m, limit=limit)
        fee = abs(q) * price * 3 if price is not None else (None if q else 0)
        fills[name] = dict(q=q, price=price, fee=fee)
    return dict(id=key, start=start, book=book, orders=orders, fills=fills)


class FrontierTest(unittest.TestCase):
    def test_equal_cost_dominance_and_partial_reply_weight(self):
        plan = _case("H/A", 20_000_000, [
            ("A", 4, 100, 101, 1, 101),
            ("B", 4, 100, 101, 3, 101),
            ("FREE", -4, 100, 100, -2, 101),
            ("REFUSED", 1, 100, 101, 0, None),
        ])
        result = api.frontier(plan)
        self.assertEqual(result["points"], [[0, 2_000_000], [41_212, 5_000_000], [82_424, 6_000_000]])
        self.assertEqual(result["rejected"], 1)
        self.assertEqual(result["at_25"]["selected"], ["B", "FREE"])

    def test_simultaneous_rational_jump(self):
        a = _case("H/A", 4_000_000, [("X", 1, 100, 101, 1, 101)])
        b = _case("H/B", 8_000_000, [("Y", 2, 100, 101, 1, 101)])
        result = api.inverse([b, a])
        self.assertEqual((result["min_bp"], result["min_integer_bp"]), ("10303/400", 26))
        self.assertEqual((result["compatible_before"], result["compatible"]), (0, 2_000_000))
        self.assertEqual([x["id"] for x in result["transitions"]], ["H/A", "H/B"])
        self.assertEqual(result["witness"]["H/B"]["used"], 20_606)

    def test_exact_book_target_with_uncovered_date(self):
        a = _case("H/A", 10_000_000, [("X", 1, 1900, 1900, 1, 1900)])
        b = _case("H/B", 10_000_000, [("Y", 1, 100, 102, 1, 102)])
        result = api.inverse([a, b])
        self.assertEqual((result["min_bp"], result["share"]), ("57/10", "19/20"))
        self.assertEqual(result["witness"]["H/B"]["compatible"], 0)

    def test_free_only_and_missing_price(self):
        a = _case("H/A", 4_000_000, [("FREE", 1, 100, 100, 1, 99)])
        result = api.inverse([a])
        self.assertEqual(result["min_bp"], "0")
        self.assertIsNone(result["compatible_before"])

        b = _case("H/B", 4_000_000, [("MISSING", 1, 100, 101, 1, None)])
        self.assertEqual(api.inverse([a, b])["status"], "UNKNOWN")
        self.assertIsNone(api.frontier(b)["weight"])
        refused = _case("H/C", 4_000_000, [("REFUSED", 1, 100, 101, 0, None)])
        self.assertEqual(api.frontier(refused)["weight"], 0)
        self.assertIsNone(api.inverse([refused])["min_bp"])

    def test_main_joint_threshold_and_stress_of_removing_a_date(self):
        result = api.study()
        summary = result["summary"]
        self.assertEqual((len(result["cases"]), summary["orders"]), (36, 431))
        self.assertEqual(summary["joint"]["min_bp"], "797887136000/19261796921")
        self.assertEqual(summary["joint"]["min_integer_bp"], 42)
        self.assertEqual(summary["joint"]["binding_books"], ["M"])
        m = summary["by_book"]["M"]
        self.assertEqual((m["weight"], m["compatible_before"], m["compatible"]),
                         (632_991_350_000, 599_411_800_000, 602_130_180_000))
        h = summary["by_book"]["H"]["without_largest_jump"]
        self.assertEqual(h["removed"]["id"], "H/2020-08-31")
        self.assertEqual(h["min_integer_bp"], 37)
        self.assertFalse(any(book["at_25"]["meets_95"] for book in summary["by_book"].values()))


if __name__ == "__main__":
    unittest.main()
