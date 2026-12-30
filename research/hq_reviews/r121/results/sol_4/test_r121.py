import csv
import sys
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit
from api import FIELDS, OUTCOMES, SUBMITTED, transfers
from run import CYCLE, run

ROOT = Path(__file__).resolve().parents[5]
SHARED = ROOT / CYCLE / "shared"
SIGNAL = "2020-06-30"
EXECUTION = "2020-07-01"
RELEASE = "2020-07-06"


def order(**changes):
    return {
        "model": "H", "signal": SIGNAL, "execution": EXECUTION, "issue": "1",
        "held": "0", "sent": "3", "limit_cents": "101", "required_exit": "False",
    } | changes


def outcome(**changes):
    return {
        "model": "H", "signal": SIGNAL, "execution": EXECUTION, "issue": "1",
        "filled": "2", "close_cents": "101", "fee_micro": "606", "release": "",
    } | changes


class TransferTests(unittest.TestCase):
    def test_partial_buy_at_limit_is_exact_and_pure(self):
        submitted = [order()]
        outcomes = [outcome()]
        before = deepcopy((submitted, outcomes))
        rows = transfers(submitted, outcomes, EXECUTION)
        self.assertEqual(list(rows[0]), list(FIELDS))
        self.assertEqual(rows, [{
            "model": "H", "date": EXECUTION, "issue": "1", "filled": "2",
            "buy_micro": "2020606", "sale_micro": "0", "fee_micro": "606", "release": "",
        }])
        self.assertEqual((submitted, outcomes), before)

    def test_sale_at_limit_uses_net_and_input_release(self):
        result = transfers(
            [order(held="2", sent="-2", required_exit="True")],
            [outcome(filled="-2", release=RELEASE)],
        )
        self.assertEqual(result, [{
            "model": "H", "date": EXECUTION, "issue": "1", "filled": "-2",
            "buy_micro": "0", "sale_micro": "2019394", "fee_micro": "606", "release": RELEASE,
        }])

    def test_explicit_refusal_preserved_with_inside_or_unknown_quote(self):
        for close in ("99", "UNKNOWN", ""):
            with self.subTest(close=close):
                row, = transfers([order()], [outcome(filled="0", close_cents=close, fee_micro="0")])
                self.assertEqual(tuple(row[f] for f in ("filled", "buy_micro", "sale_micro", "fee_micro", "release")),
                                 ("0", "0", "0", "0", ""))

    def test_physical_cutoff_and_due_missing_are_distinct(self):
        self.assertEqual(transfers([order()], [], SIGNAL), [])
        self.assertEqual(len(transfers([order()], [outcome()], EXECUTION)), 1)
        for asof in (EXECUTION, "2020-07-02", None):
            with self.subTest(asof=asof), self.assertRaisesRegex(ValueError, "отсутствует ожидаемый исход"):
                transfers([order()], [], asof)
        with self.assertRaisesRegex(ValueError, "исход за срезом"):
            transfers([order()], [outcome()], SIGNAL)
        with self.assertRaisesRegex(ValueError, "сигнал за срезом"):
            transfers([order()], [], "2020-06-29")

    def test_identity_calendar_and_shape_conflicts(self):
        invalid = (
            ([order(), order()], [outcome()], "submitted: неоднозначный ключ"),
            ([order()], [outcome(), outcome()], "outcomes: чужой или повторный ключ"),
            ([order()], [outcome(model="B")], "outcomes: чужой или повторный ключ"),
            ([order()], [outcome(issue="2")], "outcomes: чужой или повторный ключ"),
            ([order()], [outcome(execution=RELEASE)], "outcomes: дата отличается"),
            ([order(filled="0")], [], "submitted: поля результата"),
            ([order()], [{k: v for k, v in outcome().items() if k != "release"}], "outcomes: отсутствует"),
            ([order()], [outcome(filled=2)], "outcomes: отсутствует"),
        )
        for sent, observed, message in invalid:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                transfers(sent, observed)

    def test_lot_limit_and_fee_conflicts(self):
        sale = order(held="5", sent="-3")
        invalid = (
            (order(), outcome(filled="-2", release=RELEASE), "цена, знак или размер"),
            (order(), outcome(filled="4", fee_micro="1212"), "цена, знак или размер"),
            (order(), outcome(close_cents="UNKNOWN"), "цена, знак или размер"),
            (order(), outcome(close_cents="102", fee_micro="612"), "нарушает лимит"),
            (sale, outcome(filled="-2", close_cents="100", fee_micro="600", release=RELEASE), "нарушает лимит"),
            (order(), outcome(fee_micro="605"), "отличается от 3 б.п."),
            (order(held="2", sent="-3"), outcome(filled="-2", release=RELEASE), "знак, остаток"),
            (order(held="5", sent="-3", required_exit="True"), outcome(filled="-2", release=RELEASE),
             "выхода не равна остатку"),
        )
        for sent, observed, message in invalid:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                transfers([sent], [observed])

    def test_wrong_release_and_refusal_charges(self):
        sale = order(held="3", sent="-3")
        for release in ("", EXECUTION, SIGNAL):
            with self.subTest(release=release), self.assertRaisesRegex(ValueError, "расчет продажи"):
                transfers([sale], [outcome(filled="-2", release=release)])
        with self.assertRaisesRegex(ValueError, "у покупки задан release"):
            transfers([order()], [outcome(release=RELEASE)])
        for observed in (outcome(filled="0"), outcome(filled="0", fee_micro="0", release=RELEASE)):
            with self.subTest(observed=observed), self.assertRaisesRegex(ValueError, "отказ с комиссией или расчетом"):
                transfers([order()], [observed])


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.archive = audit.build(SHARED)

    def test_all_published_transfers_and_batch_reserves(self):
        rows = self.archive["transfers"]
        counts = tuple(sum(int(row["filled"]) * sign > 0 for row in rows) for sign in (1, -1))
        self.assertEqual((len(rows), *counts, len(rows) - sum(counts)), (431, 251, 158, 22))
        self.assertEqual(len(self.archive["batch_checks"]), 36)
        self.assertTrue(all(row["reserve_difference_micro"] == 0 for row in self.archive["batch_checks"]))
        self.assertTrue(all(
            (int(row["buy_micro"]) + int(row["sale_micro"]) -
             (1 if int(row["filled"]) > 0 else -1) * int(row["fee_micro"])) * 3 == int(row["fee_micro"]) * 10_000
            for row in rows
        ))

    def test_ht_refusal_and_b_largest_sale(self):
        t, b = self.archive["focus"]
        self.assertEqual((t["model"], t["issue"], t["execution"], t["sent"], t["filled"]),
                         ("H", "3", "2020-03-02", 224, 0))
        self.assertEqual(t["close_minus_limit_usd_per_share"], Fraction(1, 5))
        self.assertEqual(t["requested_nominal_at_limit_usd"], Fraction(828_352, 100))
        self.assertEqual(t["executed_nominal_usd"], 0)
        self.assertEqual((t["fee_usd"], t["buy_debit_usd"], t["release"]), (0, 0, ""))
        self.assertIsNone(t["fee_share_of_executed_nominal"])
        self.assertEqual((b["model"], b["issue"], b["execution"], b["filled"], b["release"]),
                         ("B", "300", "2020-12-01", -84, "2020-12-04"))
        self.assertEqual(b["executed_nominal_usd"], Fraction(1_226_988, 100))
        self.assertEqual(b["fee_usd"], Fraction(3_680_964, 1_000_000))
        self.assertEqual(b["sale_receivable_usd"], Fraction(12_266_199_036, 1_000_000))
        self.assertEqual(b["sale_share_of_executed_nominal"], Fraction(9997, 10_000))

    def test_opening_settlement_and_early_cash_error(self):
        rows = {r["date"]: r for r in self.archive["cash_effects"] if r["model"] == "B"}
        nominal = 66_713_310_000
        net = 66_693_296_007
        trade = rows["2020-12-01"]
        self.assertEqual(trade["released_at_open_micro"], 0)
        self.assertEqual(trade["new_sale_gross_micro"], nominal)
        self.assertEqual(trade["cash_delta_from_trades_micro"], -trade["buy_debit_micro"])
        for day in ("2020-12-01", "2020-12-02", "2020-12-03"):
            with self.subTest(day=day):
                self.assertEqual(rows[day]["early_cash_overstatement_at_close_micro"], net)
                self.assertEqual(rows[day]["overstatement_share_of_pending_gross"], Fraction(9997, 10_000))
        self.assertEqual(rows["2020-12-04"]["released_at_open_micro"], net)
        self.assertEqual(rows["2020-12-04"]["early_cash_overstatement_at_open_micro"], 0)
        self.assertEqual(rows["2020-12-04"]["early_cash_overstatement_at_close_micro"], 0)
        self.assertIsNone(rows["2020-12-04"]["overstatement_share_of_pending_gross"])

    def test_both_real_cutoffs_and_removal_of_due_archive_outcome(self):
        all_orders = audit.read(SHARED / "submitted.csv")
        all_outcomes = audit.read(SHARED / "outcomes.csv")
        for cutoff, size, last, pending in (("2020-10-30", 363, "2020-10-01", 37),
                                             ("2020-11-30", 400, "2020-11-02", 31)):
            with self.subTest(cutoff=cutoff), TemporaryDirectory() as temp:
                root = Path(temp)
                audit._write_slice(root / "orders.csv", SUBMITTED, all_orders, "signal", cutoff)
                audit._write_slice(root / "outcomes.csv", OUTCOMES, all_outcomes, "execution", cutoff)
                orders = audit.read(root / "orders.csv")
                outcomes = audit.read(root / "outcomes.csv")
                self.assertEqual(len(orders), size + pending)
                self.assertEqual(len(outcomes), size)
                self.assertTrue(all(tuple(row) == SUBMITTED for row in orders))
                self.assertEqual(max(row["execution"] for row in outcomes), last)
                self.assertEqual(len(transfers(orders, outcomes, cutoff)), size)
                self.assertEqual(sum(r["not_due_rows"] for r in self.archive["asof_checks"] if r["asof"] == cutoff), pending)
                with self.assertRaisesRegex(ValueError, "отсутствует ожидаемый исход"):
                    transfers(orders, outcomes[:-1], cutoff)

    def test_reproducible_outputs_and_contract_header(self):
        with TemporaryDirectory() as temp:
            first = Path(temp) / "first"
            second = Path(temp) / "second"
            run(ROOT, first)
            run(ROOT, second)
            names = {path.name for path in first.iterdir()}
            self.assertEqual(names, {path.name for path in second.iterdir()})
            self.assertEqual(len(names), 8)
            for name in sorted(names):
                self.assertEqual((first / name).read_bytes(), (second / name).read_bytes(), name)
            with (first / "transfers.csv").open(newline="", encoding="utf-8") as stream:
                self.assertEqual(next(csv.reader(stream)), list(FIELDS))


if __name__ == "__main__":
    unittest.main()
