import csv
from fractions import Fraction
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import unittest

from inputs import InputIssue, price_losses, read_problem, read_table, settlement_release


HQ = Path(__file__).resolve().parents[3]
FOLDER = HQ / "r65/analysis"
FIXED = HQ / "r63/fixed"
PACKAGES = HQ / "r63/results/sol_3/output/packages.csv"
SETTLEMENTS = HQ / "r25/results/terra_b/final/settlements.csv"


class CashInputsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.problem = read_problem(FOLDER, FIXED, PACKAGES, SETTLEMENTS)
        cls.checks = {row["id"]: row for row in cls.problem["checks"]}

    def test_confirmed_positions_reserves_and_nav(self):
        result = self.problem
        self.assertEqual((result["status"], result["issues"]), ("OK", []))
        summary = result["summary"]
        self.assertEqual((summary["signal_rows"], summary["submissions"], summary["filled_orders"],
                          summary["refused_orders"], summary["daily_cash_checks"]), (224, 142, 122, 20, 252))
        self.assertEqual((len(result["groups"]), len(self.checks)), (60, 24))
        self.assertEqual(result["nav"], {"B": 110622789166, "H": 105027519272, "M": 105164937863})
        self.assertEqual(summary["uniform_limit_upper_bp"], Fraction(264000, 4051))
        self.assertEqual(summary["uniform_cash_upper_bp"], Fraction(103660646750, 3762344043))
        first = self.checks["B/2020-02-28/submit"]
        cash_rate = sum(first["rates"].values())
        self.assertEqual(cash_rate, Fraction(3762344043, 250))
        self.assertGreater(first["slack_micro"] - 27 * cash_rate, 0)
        self.assertEqual(first["slack_micro"] - 28 * cash_rate, Fraction(-842493227, 125))

    def test_book_coefficients_do_not_use_current_or_future_sale_before_release(self):
        buy = "2020-01-02/CUSIP.025537101/buy"
        sale = "2020-02-03/CUSIP.025537101/sell"
        future_sale = "2020-03-02/CUSIP.713448108/sell"
        self.assertNotIn(buy, self.checks["B/2019-12-31/submit"]["rates"])
        self.assertIn(buy, self.checks["B/2020-01-02/debit"]["rates"])
        self.assertNotIn(sale, self.checks["B/2020-02-03/debit"]["rates"])
        self.assertIn(sale, self.checks["B/2020-02-28/submit"]["rates"])
        self.assertNotIn(future_sale, self.checks["M/2020-03-02/debit"]["rates"])
        self.assertIn(future_sale, self.checks["M/2020-03-31/submit"]["rates"])
        self.assertEqual(self.checks["H/2020-02-03/debit"]["slack_micro"], 1_355_939_515)

    def test_missing_execution_price_reports_required_key(self):
        with TemporaryDirectory() as working:
            folder = Path(working)
            copyfile(FOLDER / "before.csv", folder / "before.csv")
            with (FOLDER / "after.csv").open(newline="", encoding="utf-8") as source:
                reader = csv.DictReader(source)
                keys = reader.fieldnames or []
                rows = [row for row in reader if (row["signal"], row["security_id"], row["point"])
                        != ("2019-12-31", "CUSIP.025537101", "execution")]
            with (folder / "after.csv").open("w", newline="", encoding="utf-8") as target:
                writer = csv.DictWriter(target, keys)
                writer.writeheader()
                writer.writerows(rows)
            result = read_problem(folder, FIXED, PACKAGES, SETTLEMENTS)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["issues"], [{"key": "after.csv/2019-12-31/CUSIP.025537101/execution",
                                             "reason": "MISSING_EXECUTION_CLOSE"}])
        self.assertEqual((result["groups"], result["checks"], result["nav"]), ({}, [], {}))

    def test_unavailable_auxiliary_package_does_not_authorize_calculation(self):
        with TemporaryDirectory() as working:
            missing = Path(working) / "packages.csv"
            result = read_problem(FOLDER, FIXED, missing, SETTLEMENTS)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["issues"], [{"key": "packages.csv", "reason": "SOURCE_UNAVAILABLE"}])
        self.assertFalse(result["checks"])

    def test_duplicate_keys_are_a_conflict(self):
        with TemporaryDirectory() as working:
            path = Path(working) / "synthetic.csv"
            path.write_text("model,signal,value\nB,2020-01-02,1\nB,2020-01-02,2\n", encoding="utf-8")
            with self.assertRaises(InputIssue) as hit:
                read_table(path, ("value",), ("model", "signal"))
        self.assertEqual((hit.exception.status, hit.exception.key, hit.exception.reason),
                         ("STOP", "synthetic.csv/B/2020-01-02", "DUPLICATE_KEY"))

    def test_opening_release_is_included_on_the_release_date(self):
        dated = [("2020-01-02", "buy", "buy", 10_003_000), ("2020-01-07", "sell", "sell", 9_997_000)]
        self.assertEqual(price_losses(dated, "2020-01-06"), {"buy": Fraction(10003, 10)})
        self.assertEqual(price_losses(dated, "2020-01-07"),
                         {"buy": Fraction(10003, 10), "sell": Fraction(9997, 10)})
        dates = ["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"]
        self.assertEqual(settlement_release({"settlement_t_plus_2": "2020-01-06",
                                             "first_open_strictly_after": "2020-01-07"}, dates[0], dates), dates[-1])
        with self.assertRaises(InputIssue) as hit:
            settlement_release({"settlement_t_plus_2": "2020-01-06",
                                "first_open_strictly_after": "2020-01-06"}, dates[0], dates)
        self.assertEqual((hit.exception.status, hit.exception.key, hit.exception.reason),
                         ("STOP", "settlements.csv/2020-01-02", "INVALID_SETTLEMENT_ORDER"))


if __name__ == "__main__":
    unittest.main()
