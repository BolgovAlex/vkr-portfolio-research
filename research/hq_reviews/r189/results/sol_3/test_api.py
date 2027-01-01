"""Авторские проверки крайнего окна, стыка и учета комиссии"""

from copy import deepcopy
from decimal import Decimal as D
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r189.results.sol_3.api import account, study


def _row(day, point, cash, pending, rights, equity, gross, fee):
    cash, pending, rights, equity = map(D, (cash, pending, rights, equity))
    return {
        "book": "TEST", "date": day, "point": point, "phase": "MODEL",
        "cash_usd": cash, "pending_usd": pending, "rights_usd": rights, "equity_usd": equity,
        "nav_usd": cash + pending + rights + equity, "gross_usd": D(gross), "fee_usd": D(fee),
    }


class AccountTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = study()

    def test_calendar_counters_and_largest_gaps(self):
        r = self.result
        self.assertEqual((r["windows_analyzed"], r["opposite_count"]), (52, 10))
        expected = {
            "H": (5, 2, "19455.18392"),
            "M1": (5, 2, "19503.95392"),
            "M3": (0, 4, "-76566.45519"),
            "M10": (0, 6, "-74896.13831"),
        }
        for book, (count, w, gap) in expected.items():
            with self.subTest(book=book):
                stats = r["books"][book]
                self.assertEqual((stats["opposite_count"], stats["max_gap_window"]), (count, w))
                self.assertEqual(D(stats["windows"][w]["noncash_change_usd"]), D(gap))
                self.assertEqual([v["window"] for v in stats["windows"]], list(range(13)))
        example = r["opposite_example"]
        self.assertEqual((example["book"], example["window"]), ("H", 8))
        self.assertEqual(D(example["cash_change_usd"]), D("19107.40261"))
        self.assertEqual(D(example["nav_change_usd"]), D("-172.98407"))

    def test_full_path_includes_start_fee_and_shared_close_only_once(self):
        expected_fees = {
            "H": ("71.44420", "551.03629", "809.98409", "1432.46458", "46.81981"),
            "M1": ("71.43463", "550.46645", "810.60628", "1432.50736", "46.94633"),
            "M3": ("71.32572", "322.41000", "0", "393.73572", "0"),
            "M10": ("71.10993", "233.02241", "0", "304.13234", "0"),
        }
        for book, expected in expected_fees.items():
            with self.subTest(book=book):
                group = self.result["books"][book]
                boundary = group["boundary"]
                first, last = group["windows"][0], group["windows"][-1]
                self.assertEqual((first["end"], last["start"], boundary["join_date"]), ("2018-04-02",) * 3)
                self.assertEqual((first["steps"], last["steps"], boundary["full"]["steps"]), (250, 251, 502))
                actual = (
                    boundary["initial"]["fee_usd"], first["fee_usd"], last["fee_usd"],
                    boundary["full"]["fee_usd"], boundary["join_fee_usd"],
                )
                self.assertEqual(tuple(map(D, actual)), tuple(map(D, expected)))
                self.assertEqual(
                    D(first["nav_change_usd"]) + D(last["nav_change_usd"]),
                    D(boundary["after_initial"]["nav_change_usd"]),
                )
                self.assertEqual(
                    D(boundary["initial"]["nav_change_usd"]) + D(boundary["after_initial"]["nav_change_usd"]),
                    D(boundary["full"]["nav_change_usd"]),
                )

    def test_window_excludes_opening_flow_and_compares_signs_before_rounding(self):
        rows = [
            _row("2017-04-03", 0, 5, 4, 3, 88, 9000, 9),
            _row("2018-04-02", 12, 4, 0, 3, 93, 1000, 1),
            _row("2019-04-01", 24, 14, 0, 0, "85.999999999", 2000, 2),
        ]
        saved = deepcopy(rows)
        first, second = account(rows[:2]), account(rows[1:])
        self.assertEqual((first["window"], second["window"]), (0, 12))
        self.assertEqual(tuple(D(r["fee_usd"]) for r in (first, second)), (1, 2))
        self.assertEqual(tuple(D(r["gross_usd"]) for r in (first, second)), (1000, 2000))
        self.assertEqual(D(first["nav_change_usd"]), 0)
        self.assertFalse(first["opposite"])
        self.assertEqual(second["nav_change_usd"], "-0.000000001")
        self.assertTrue(second["opposite"])
        self.assertEqual(rows, saved)

    def test_bad_balances_or_calendar_stop(self):
        a = _row("2017-04-03", 0, 5, 4, 3, 88, 5000, 5)
        b = _row("2018-04-02", 12, 4, 0, 3, 93, 1000, 1)
        with self.assertRaisesRegex(ValueError, "^STOP date"):
            account([a, dict(b, date=a["date"])])
        with self.assertRaisesRegex(ValueError, "^STOP nav_usd"):
            account([dict(a, nav_usd=D(101)), b])


if __name__ == "__main__":
    unittest.main()
