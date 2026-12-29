"""Авторские проверки точной сверки, покрытия и отсечки по датам"""

import csv
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
import unittest

from ledger import Balance, Book, Holding, Refusal, compare_pair, movement, project
from run import AUTHOR_TESTS, limits_from, probes, reproduce
from study import ACCOUNTS, ARCHIVE, POSITIONS, DATA, R90, study


ROOT = Path(__file__).resolve().parents[5]
CUTS = {"2019": "2019-06-03", "2020": "2020-07-02", "2021": "2021-08-31"}
DATE_FIELDS = {"daily.csv": "date", "accounts.csv": "end", "positions.csv": "end", "outside.csv": "end"}


def copy_projection(target, cuts, *, poison=False):
    """Физически удалить поздние строки или испортить в них только числовое поле"""
    manifest = R90 / "sol_2.sha256"
    files = [line.split(maxsplit=1)[1] for line in (ROOT / manifest).read_text(encoding="utf-8").splitlines()]
    for path in [*map(Path, files), manifest]:
        dest = target / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        if path.as_posix() not in DATA:
            copyfile(ROOT / path, dest)
            continue
        with (ROOT / path).open(newline="", encoding="utf-8") as source, dest.open(
            "w", newline="", encoding="utf-8"
        ) as sink:
            reader = csv.DictReader(source)
            writer = csv.DictWriter(sink, reader.fieldnames, lineterminator="\n")
            writer.writeheader()
            for row in reader:
                if row[DATE_FIELDS[path.name]] <= cuts[row["year"]]:
                    writer.writerow(row)
                elif poison:
                    row[reader.fieldnames[-1]] = "LATER_VALUE"
                    writer.writerow(row)


def change_csv(path, transform):
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        rows = list(reader)
        fields = reader.fieldnames
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(map(transform, rows))


class TestStudy(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.full = study(ROOT)
        cls.accounts = {(r["year"], r["period"], r["model"]): r for r in cls.full["accounts"]}
        cls.pairs = {(r["year"], r["period"], r["pair"]): r for r in cls.full["pairs"]}
        cls.selection = {(r["scope"], r["pair"], r["sample"]): r for r in cls.full["selection"]}

    def test_full_archive_and_exact_residuals(self):
        self.assertEqual(self.full["audit"], {"rows": 2280, "transitions": 2271})
        self.assertEqual(len(self.full["daily_movements"]), 2076)
        self.assertEqual(len(self.full["unknowns"]), 14)
        self.assertEqual(len(self.accounts), 99)
        self.assertEqual(len(self.pairs), 99)
        self.assertEqual(list(self.accounts)[:3], [("2019", 1, model) for model in ("H", "B", "M")])
        self.assertEqual(list(self.pairs)[-3:], [("2021", 11, pair) for pair in ("B-H", "H-M", "B-M")])
        self.assertEqual([row["residual_usd"] for row in self.accounts.values()
                          if row["projected_status"] == "OK"], [0] * 75)
        self.assertEqual([row["residual"] for row in self.pairs.values()
                          if row["projection_status"] == "OK"], [0] * 70)
        self.assertTrue(all(row["nav_status"] == "OK" for row in self.accounts.values()))

    def test_money_example_and_sign_of_exit_fee(self):
        h = self.accounts["2019", 1, "H"]
        self.assertEqual(h["nav_start_usd"], Fraction("99976.462462"))
        self.assertEqual(h["nav_end_usd"], Fraction("105409.081206"))
        self.assertEqual(h["change_usd"], Fraction("5432.618744"))
        self.assertEqual(h["observed_return"], h["change_usd"] / h["nav_start_usd"])
        self.assertEqual(h["projected_usd"], Fraction("5442.32"))
        self.assertEqual(h["fee_contribution_usd"], Fraction("-9.701256"))
        row = next(r for r in self.full["daily_movements"]
                   if r["year"] == "2019" and r["model"] == "B" and r["date"] == "2019-02-06")
        self.assertEqual(row["delta_settled_cash_usd"], Fraction("62072.042799"))
        self.assertEqual(row["delta_unsettled_sales_usd"], -row["delta_settled_cash_usd"])
        self.assertEqual(row["delta_nav_usd"], Fraction("-38.07"))
        self.assertEqual(row["delta_nav_usd"], row["delta_marked_positions_usd"])
        self.assertEqual(row["delta_money_usd"], 0)

    def test_first_unknown_and_observed_archive_survive(self):
        b = self.accounts["2019", 2, "B"]
        bh = self.pairs["2019", 2, "B-H"]
        hm = self.pairs["2019", 2, "H-M"]
        self.assertIsNone(b["projected_usd"])
        self.assertIsNone(b["residual_usd"])
        self.assertNotEqual(b["change_usd"], 0)
        self.assertEqual(bh["observed_status"], "OK")
        self.assertEqual(bh["projection_status"], "UNKNOWN")
        self.assertEqual(bh["unknown_security_ids"], "CUSIP.29364G103")
        self.assertLess(bh["observed_log_bp"], 0)
        self.assertIsNone(bh["residual"])
        self.assertEqual(hm["canceled_security_ids"], bh["unknown_security_ids"])
        self.assertEqual(hm["projection_status"], "OK")
        self.assertEqual(hm["residual"], 0)

    def test_pure_money_reclassification_preserves_nav(self):
        a = Balance("2020-01-02", Fraction(135), (100, 10, 20, 5), 1)
        b = Balance("2020-01-03", Fraction(135), (100, 30, 0, 5), 1)
        step = movement(a, b, "SYN")
        self.assertEqual(step["delta_nav_usd"], 0)
        self.assertEqual(step["delta_money_usd"], 0)
        self.assertEqual(step["money_offset_usd"], 20)

    def test_common_unknown_cancels_at_equal_positive_weight(self):
        a = Book(Fraction(200), Fraction(204), Fraction(3), 1, 1)
        b = Book(Fraction(100), Fraction(103), Fraction(1), 1, 1)
        row = Holding("SYN.1", {"B": 8, "H": 4}, None, "UNKNOWN", "право")
        result = compare_pair("B", "H", a, b, [row])
        self.assertIsNone(project([row], {"B": 1})["value"])
        self.assertIsNone(project([row], {"H": 1})["value"])
        self.assertEqual(result["projected_diff"], 0)
        self.assertEqual(result["residual"], Fraction("-0.005"))
        self.assertEqual(result["canceled"], ["SYN.1"])

    def test_small_nonzero_coefficient_keeps_unknown(self):
        n = Fraction(10**18)
        a = Book(n, n + 4, Fraction(0), 1, 1)
        b = Book(n + 1, n + 8, Fraction(0), 1, 1)
        row = Holding("SYN.1", {"B": 1, "H": 1}, None, "UNKNOWN", "право")
        result = compare_pair("B", "H", a, b, [row])
        self.assertIsNone(result["projected_diff"])
        self.assertIsNone(result["residual"])
        self.assertEqual(result["unknown"], ["SYN.1"])
        self.assertEqual(result["observed_diff"], 4 / n - 7 / (n + 1))

    def test_full_pair_and_common_denominators_and_signs(self):
        for pair, available in (("B-H", 22), ("H-M", 26), ("B-M", 22)):
            with self.subTest(pair=pair):
                total = self.selection["ALL", pair, "ALL"]
                own = self.selection["ALL", pair, "PAIR"]
                joint = self.selection["ALL", pair, "COMMON"]
                self.assertEqual((total["selected"], own["selected"], joint["selected"]), (33, available, 22))
                self.assertEqual(own["sign"], "POSITIVE")
                self.assertEqual(joint["sign"], "POSITIVE")
                self.assertEqual(total["sign"], "POSITIVE" if pair == "H-M" else "NEGATIVE")
        self.assertEqual(self.selection["2019", "H-M", "ALL"]["sign"], "POSITIVE")
        self.assertEqual(self.selection["2019", "H-M", "PAIR"]["sign"], "NEGATIVE")

    def test_omitted_contributions_account_for_the_shift(self):
        with localcontext() as context:
            context.prec = 75
            for key, result in self.selection.items():
                if not result["omitted"]:
                    continue
                with self.subTest(key=key):
                    parts = [
                        row["contribution_to_all_minus_selected_bp"] for row in self.full["omitted"]
                        if (row["scope"], row["pair"], row["sample"]) == key
                    ]
                    self.assertEqual(len(parts), result["omitted"])
                    exact_share = Decimal(result["omitted"]) / result["periods"]
                    expected = exact_share * (result["omitted_mean_log_bp"] - result["mean_log_bp"])
                    self.assertLess(abs(sum(parts) - result["all_minus_selected_bp"]), Decimal("1e-68"))
                    self.assertLess(abs(expected - result["all_minus_selected_bp"]), Decimal("1e-68"))
        self.assertIn("OTHER_PAIR_UNKNOWN", {row["reason"] for row in self.full["omitted"]})

    def test_prefix_preserves_completed_periods(self):
        prefix = study(ROOT, CUTS)
        for table in ("accounts", "pairs", "daily_movements", "unknowns"):
            with self.subTest(table=table):
                expected = [row for row in self.full[table] if row["end"] <= CUTS[row["year"]]]
                self.assertEqual(prefix[table], expected)
        for year in CUTS:
            self.assertGreater(self.selection[year, "H-M", "ALL"]["selected"],
                               next(r["selected"] for r in prefix["selection"]
                                    if (r["scope"], r["pair"], r["sample"]) == (year, "H-M", "ALL")))

    def test_physical_prefix_and_poisoned_later_fields(self):
        expected = study(ROOT, CUTS)
        for poison in (False, True):
            with self.subTest(poison=poison), TemporaryDirectory() as work:
                root = Path(work)
                copy_projection(root, CUTS, poison=poison)
                self.assertEqual(study(root, CUTS), expected)

    def test_missing_whole_period_fails_instead_of_shortening_prefix(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            copy_projection(root, CUTS)
            for path in (ACCOUNTS, POSITIONS):
                with (root / path).open(newline="", encoding="utf-8") as file:
                    reader = csv.DictReader(file)
                    rows = [row for row in reader if (row["year"], row["period"]) != ("2019", "1")]
                    fields = reader.fieldnames
                with (root / path).open("w", newline="", encoding="utf-8") as file:
                    writer = csv.DictWriter(file, fields, lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(rows)
            with self.assertRaises(Refusal) as failure:
                study(root, CUTS)
        self.assertEqual(failure.exception.status, "STOP")
        self.assertIn("2019/1/", failure.exception.issue["key"])

    def test_endpoint_conflict_even_when_daily_balance_still_sums(self):
        def change(row):
            if (row["year"], row["model"], row["date"]) == ("2019", "H", "2019-02-01"):
                for field in ("nav_usd", "settled_cash_usd"):
                    row[field] = str(Fraction(row[field]) + 1)
            return row

        with TemporaryDirectory() as work:
            root = Path(work)
            copy_projection(root, CUTS)
            change_csv(root / ARCHIVE, change)
            with self.assertRaises(Refusal) as failure:
                study(root, CUTS)
        self.assertEqual(failure.exception.status, "STOP")
        self.assertIn("сохраненным счетом", failure.exception.issue["reason"])

    def test_empty_prefix_and_probe_statuses(self):
        cuts = limits_from(["2018-12-31"])
        self.assertEqual(cuts, dict.fromkeys(CUTS, "2018-12-31"))
        self.assertEqual(limits_from(["2019=2019-06-03"]), {"2019": "2019-06-03"})
        with self.assertRaises(Refusal):
            limits_from(["2019=2020-06-03"])
        data = study(ROOT, cuts)
        self.assertEqual(data["accounts"], [])
        self.assertEqual(data["pairs"], [])
        self.assertTrue(all(row["status"] == "UNKNOWN" for row in data["selection"]))
        with TemporaryDirectory() as work:
            output = Path(work) / "prefix"
            reproduce(ROOT, output, cuts)
            self.assertEqual(len((output / "pairs.csv").read_text(encoding="utf-8").splitlines()), 1)
        self.assertEqual({row["status"] for row in probes()}, {"OK", "STOP", "UNKNOWN"})
        self.assertEqual(len(unittest.defaultTestLoader.getTestCaseNames(type(self))), AUTHOR_TESTS)
