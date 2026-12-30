import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from api import exchange
from report import CBE, MBNA, SEARS, UNOCAL
from run import BASE, TERMS, calculation, write_result
from study import read_terms


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]


class ExchangeTest(unittest.TestCase):
    def test_exact_conditional_claim_and_types(self):
        answer = exchange({"kind": "CONVERSION", "ratio": "2.25"}, 3)
        self.assertEqual(answer, {"whole": 6, "fraction": Fraction(3, 4), "block": 4})
        self.assertIs(type(answer["whole"]), int)
        self.assertIs(type(answer["fraction"]), Fraction)
        self.assertIs(type(answer["block"]), int)

    def test_known_zero_ratio_and_missing_ratio_differ(self):
        zero = {"kind": "CONVERSION", "ratio": "0"}
        missing = dict(zero, ratio="")
        self.assertEqual(exchange(zero, None), {"whole": 0, "fraction": Fraction(0), "block": None})
        self.assertEqual(exchange(missing, 1), {"whole": None, "fraction": None, "block": None})
        self.assertEqual(exchange(missing, 0), {"whole": 0, "fraction": Fraction(0), "block": None})

    def test_known_block_with_unknown_quantity(self):
        fractional = {"kind": "CONVERSION", "ratio": "0.44"}
        integral = {"kind": "CONVERSION", "ratio": "2"}
        self.assertEqual(exchange(fractional, None), {"whole": None, "fraction": None, "block": 25})
        self.assertEqual(exchange(fractional, 0), {"whole": 0, "fraction": Fraction(0), "block": 25})
        self.assertEqual(exchange(integral, None), {"whole": None, "fraction": Fraction(0), "block": 1})

    def test_venue_does_not_establish_a_conversion(self):
        row = {"kind": "VENUE", "ratio": "", "successor": "отдельная котировка"}
        self.assertEqual(exchange(row, 4), {"whole": None, "fraction": None, "block": None})

    def test_rejects_bad_types_and_rates(self):
        for value in (True, -1, "1", Fraction(1)):
            with self.subTest(quantity=value), self.assertRaises(ValueError):
                exchange({"kind": "CONVERSION", "ratio": "0.5"}, value)
        for row in (
            None, {"kind": "OTHER", "ratio": "0"}, {"kind": "CONVERSION"},
            {"kind": "CONVERSION", "ratio": "1/0"}, {"kind": "CONVERSION", "ratio": "-0.2"},
            {"kind": "CONVERSION", "ratio": "NaN"}, {"kind": "CONVERSION", "ratio": 0},
        ):
            with self.subTest(row=row), self.assertRaises(ValueError):
                exchange(row, 1)


class RegistryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.receipt = calculation(ROOT)
        cls.source = {(r["event_id"], r["branch"]): r for r in read_terms(ROOT / BASE / TERMS)}
        cls.branches = {(r["event_id"], r["branch"]): r for r in cls.receipt["branches"]}
        cls.events = {r["event_id"]: r for r in cls.receipt["events"]}

    def test_every_registry_branch_is_processed_by_series(self):
        self.assertEqual(self.branches.keys(), self.source.keys())
        self.assertEqual(self.receipt["by_series"], {
            "GAP": dict(branches=13, events=13, positive_rates=7, zero_rates=3, unknown_rates=3,
                        unknown_packages=3, neighbor_checks=42),
            "TERMS": dict(branches=13, events=9, positive_rates=6, zero_rates=6, unknown_rates=1,
                          unknown_packages=1, neighbor_checks=45),
        })

    def test_cbe_and_mbna_exact_counts_at_neighbors(self):
        scenarios = (
            (CBE, 100000, 77479, 79881, Fraction(22521, 100000), Fraction(77479, 100000)),
            (MBNA, 10000, 5009, 6111, Fraction(4991, 10000), Fraction(5009, 10000)),
        )
        for event, block, whole, first, left, right in scenarios:
            with self.subTest(event=event):
                source = self.source[event, "ordinary"]
                branch = self.branches[event, "ordinary"]
                self.assertEqual(branch["block"], block)
                self.assertEqual(branch["first_max_quantity"], first)
                self.assertEqual(exchange(source, block - 1)["fraction"], left)
                self.assertEqual(exchange(source, block), {"whole": whole, "fraction": Fraction(0), "block": block})
                self.assertEqual(exchange(source, block + 1)["fraction"], right)

    def test_unocal_common_block_and_branch_alternatives(self):
        branches = ("default_or_mixed", "valid_cash_election", "valid_stock_election")
        self.assertEqual([self.branches[UNOCAL, b]["block"] for b in branches], [500, 100000000, 100])
        self.assertEqual([self.branches[UNOCAL, b]["first_max_quantity"] for b in branches], [411, 88714071, 33])
        needed = self.events[UNOCAL]["minimum_all_branches"]
        self.assertEqual(needed, 100000000)
        self.assertEqual(self.events[UNOCAL]["owner_choice"], "UNKNOWN")
        at_packet = [exchange(self.source[UNOCAL, b], needed) for b in branches]
        self.assertEqual([p["whole"] for p in at_packet], [61800000, 58582169, 103000000])
        self.assertTrue(all(p["fraction"] == 0 for p in at_packet))
        for amount in (needed - 1, needed + 1):
            self.assertTrue(all(exchange(self.source[UNOCAL, b], amount)["fraction"] > 0 for b in branches))

    def test_sears_unconfirmed_stock_and_observed_zero(self):
        event = self.events[SEARS]
        self.assertIsNone(event["known_positive_lcm"])
        self.assertEqual(event["minimum_known_branches"], 1)
        self.assertIsNone(event["minimum_all_branches"])
        self.assertEqual(event["unknown_branch_names"], ("valid_stock_election",))
        self.assertEqual(event["status"], "UNKNOWN")
        for branch in ("no_valid_election", "valid_cash_election"):
            self.assertEqual(self.branches[SEARS, branch]["fraction_per_old_share"], 0)
        self.assertIsNone(self.branches[SEARS, "valid_stock_election"]["fraction_per_old_share"])

    def test_maximum_and_first_witness_in_every_known_branch(self):
        for key, row in self.branches.items():
            rate, maximum = row["ratio"], row["max_fraction"]
            if rate is None:
                self.assertIsNone(maximum)
                continue
            with self.subTest(key=key):
                den, first = rate.denominator, row["first_max_quantity"]
                self.assertEqual(maximum, Fraction(den - 1, den))
                self.assertLess(first, den)
                exact = first * rate
                self.assertEqual(exact % 1, maximum)
                self.assertEqual(exchange(self.source[key], first)["fraction"], maximum)
                if den > 1:
                    self.assertLess(exchange(self.source[key], first - 1)["fraction"], maximum)
                    self.assertLess(exchange(self.source[key], first + 1)["fraction"], maximum)

    def test_duplicate_or_conflicting_branch_raises(self):
        row = self.source[CBE, "ordinary"]
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "terms.csv"
            for other in (row, dict(row, ratio="0.5", source_line="999")):
                with path.open("w", encoding="utf-8", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=row)
                    writer.writeheader()
                    writer.writerows((row, other))
                with self.assertRaisesRegex(ValueError, "STOP: повтор"):
                    read_terms(path)


class PublicationTest(unittest.TestCase):
    def test_api_import_by_path(self):
        before = sys.path[:]
        spec = importlib.util.spec_from_file_location("r115_sol1_api", HERE / "api.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(sys.path, before)
        self.assertTrue(callable(module.exchange))

    def test_csv_distinguishes_zero_unknown_and_unneeded_cash_rate(self):
        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp)
            self.assertEqual(write_result(ROOT, output), "OK")
            with (output / "branches.csv").open(encoding="utf-8", newline="") as stream:
                rows = {(r["event_id"], r["branch"]): r for r in csv.DictReader(stream)}
            cbe, cash, stock = (rows[key] for key in ((CBE, "ordinary"), (SEARS, "valid_cash_election"),
                                                     (SEARS, "valid_stock_election")))
            self.assertEqual((cbe["fraction_per_old_share"], cbe["cash_in_lieu_per_old_share"]),
                             ("77479/100000", "UNKNOWN"))
            self.assertEqual((cash["ratio"], cash["block"], cash["cash_in_lieu_per_old_share"]), ("0", "UNKNOWN", "0"))
            self.assertEqual((stock["ratio"], stock["whole_per_old_share"]), ("UNKNOWN", "UNKNOWN"))
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            event = next(r for r in summary["events"] if r["event_id"] == SEARS)
            self.assertEqual(event["minimum_all_branches"], "UNKNOWN")

    def test_result_persists_stop_and_unknown(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            output = root / "output"
            self.assertEqual(write_result(root, output), "UNKNOWN")
            (root / BASE).mkdir(parents=True)
            (root / BASE / "sol_1.sha256").write_text("bad\n", encoding="utf-8")
            self.assertEqual(write_result(root, output), "STOP")
            summary = json.loads((output / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["scope"]["holder_eligibility"], "UNKNOWN")
            self.assertFalse((output / "branches.csv").exists())


if __name__ == "__main__":
    unittest.main()
