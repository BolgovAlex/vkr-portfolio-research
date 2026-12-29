import unittest
from collections import Counter
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

from data import BATCHES, LABELS, MODELS, WINDOWS, YEARS, Order, load, period_at, read_csv
from metrics import concentration, detail_fields, flow, reconcile, usd
from run import SUBMISSION_FIELDS, calculate


def example_order():
    return Order("2020-01-31", "2020-02-03", "SYN.001", 0, "BUY", 2, 2, F(11), F(11),
                 F(22), F(33, 5000), "FILLED", "PRESENT", "OWN_MODEL_EXECUTION_PRICE",
                 "", "NOT_APPLICABLE", "UNKNOWN")


class MetricTests(unittest.TestCase):
    def test_exact_decimal_usd(self):
        self.assertEqual(usd(F(2051817, 100000)), "20.51817")
        self.assertEqual(usd(F(-16737, 100)), "-167.37")
        self.assertEqual(usd(F(0)), "0")
        self.assertEqual(usd(None), "")
        with self.assertRaises(ValueError):
            usd(F(1, 3))

    def test_both_statuses_are_required(self):
        confirmed = example_order()
        missing_record = replace(confirmed, fill_record="ABSENT")
        missing_outcome = replace(confirmed, outcome="UNKNOWN")
        self.assertTrue(confirmed.recorded)
        self.assertFalse(missing_record.recorded)
        self.assertFalse(missing_outcome.recorded)
        result = flow((confirmed, missing_record, missing_outcome))
        self.assertEqual((result.submitted, result.recorded, result.gross), (3, 1, F(22)))

    def test_no_submissions_and_undefined_denominators(self):
        result = detail_fields(flow(()))
        self.assertEqual([result[k] for k in ("submitted", "recorded", "missing")], [0, 0, 0])
        self.assertEqual([result[k] for k in ("buy_usd", "sell_usd", "fee_usd")], ["0", "0", "0"])
        self.assertEqual((result["recorded_pct"], result["recorded_pct_reason"]), ("", "NO_SUBMISSIONS"))
        self.assertEqual((result["fee_bp_of_nominal"], result["fee_bp_reason"]), ("", "NO_EXECUTED_NOMINAL"))

    def test_unavailable_price_and_available_nominal_are_separate(self):
        order = replace(example_order(), price=None)
        result = detail_fields(flow((order,)))
        self.assertTrue(order.recorded)
        self.assertIsNone(order.price)
        self.assertEqual((result["buy_usd"], result["buy_fee_bp"]), ("22", "3.000000000000"))
        incomplete = detail_fields(flow((replace(order, nominal=None),)))
        self.assertEqual((incomplete["recorded"], incomplete["buy_usd"]), (1, ""))
        self.assertEqual(incomplete["buy_fee_bp_reason"], "UNKNOWN_AMOUNT")

    def test_concentration_ties_and_exact_half(self):
        result = concentration([("2020-02-03", F(5)), ("2020-01-02", F(5))])
        self.assertEqual(result["hhi_exact"], "1/2")
        self.assertEqual(result["batches_to_half"], 1)
        self.assertEqual(result["reaching_dates"], "2020-01-02")
        self.assertEqual((result["before_half_usd"], result["at_half_usd"]), ("0", "5"))
        below = concentration([("a", F(4)), ("b", F(3)), ("c", F(3))])
        self.assertEqual((below["batches_to_half"], below["hhi_exact"]), (2, "17/50"))

    def test_concentration_requires_positive_complete_nominal(self):
        missing = concentration([("a", None), ("b", F(5))])
        zero = concentration([("a", F(0))])
        self.assertEqual((missing["status"], missing["batches_to_half"]), ("UNKNOWN", ""))
        self.assertEqual((zero["status"], zero["batches_to_half"]), ("NO_EXECUTED_NOMINAL", ""))


class ArchiveTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[5]

    @classmethod
    def setUpClass(cls):
        cls.inputs = load(cls.ROOT)
        cls.tables = calculate(cls.inputs)

    def test_exact_screen_columns_order_and_size(self):
        screen = self.tables["screen"]
        self.assertEqual(len(screen), 135)
        self.assertEqual(list(screen[0]), [
            "year", "window", "start", "end", "model", "submitted", "recorded", "missing",
            "buy_usd", "sell_usd", "fee_usd",
        ])
        self.assertEqual([(r["year"], r["window"], r["model"]) for r in screen],
                         [(y, w, m) for y in YEARS for w in LABELS for m in MODELS])
        self.assertEqual((screen[0]["start"], screen[0]["end"]), ("2018-12-31", "2019-12-31"))
        self.assertEqual((screen[3]["start"], screen[3]["end"]), ("2019-01-02", "2019-12-02"))

    def test_execution_assignment_is_open_left_closed_right(self):
        sequence = self.inputs.periods["2020", "H"]
        first, last = sequence[0], sequence[11]
        with self.assertRaises(ValueError):
            period_at(first.start, sequence)
        self.assertEqual(period_at(first.end, sequence).period, 0)
        self.assertEqual(period_at(last.end, sequence).period, 11)
        self.assertEqual(period_at(sequence[12].end, sequence).period, 12)

    def test_decomposition_and_tail_on_all_starts(self):
        rows = {(r["year"], r["model"], r["window"]): r for r in self.tables["window_details"]}
        for year in YEARS:
            for model in MODELS:
                full, inside, opening, tail = (rows[year, model, label] for label in ("YEAR", "CORE", "0", "12"))
                for field in ("gross_usd", "buy_usd", "sell_usd", "fee_usd", "submitted", "recorded", "missing"):
                    self.assertEqual(F(full[field]), F(inside[field]) + F(opening[field]) + F(tail[field]))
                self.assertEqual((tail["submitted"], tail["recorded_pct"], tail["fee_bp_of_nominal"]), (0, "", ""))
        self.assertEqual([rows[y, "H", "YEAR"]["transitions"] for y in YEARS], [252, 253, 252])

    def test_r78_amounts_and_fees_reconcile_on_every_batch(self):
        batches = self.tables["batches"]
        self.assertEqual(len(batches), 108)
        self.assertTrue(all(b["archive_amounts_check"] == "MATCH" for b in batches))
        self.assertTrue(all(b["fee_bp_of_nominal"] == "3.000000000000" for b in batches))
        for row in batches:
            self.assertEqual(F(row["buy_fee_usd"]) + F(row["sell_fee_usd"]), F(row["fee_usd"]))

    def test_missing_orders_keep_source_reason_and_price(self):
        orders, missing = self.tables["submissions"], self.tables["missing"]
        self.assertEqual(tuple(orders[0]), SUBMISSION_FIELDS)
        self.assertEqual(len(orders), 1412)
        self.assertEqual(sum(r["recorded"] for r in orders), 1387)
        self.assertEqual(len(missing), 25)
        self.assertEqual(Counter(r["reference_status"] for r in missing),
                         {"NO_PRICE_REFERENCE": 23, "OTHER_BOOK_CONTEXT_ONLY": 2})
        self.assertTrue(all(r["nonexecution_reason"] == "UNKNOWN" and r["model_price_usd"] == "" for r in missing))
        self.assertTrue(all(1 <= int(r["window"]) <= 11 for r in missing))

    def test_stable_ranking_and_concentration_change(self):
        ranks = self.tables["ranks"]
        self.assertTrue(all(r["year_rank"] == r["core_rank"] == "B>M>H" for r in ranks))
        first = next(r for r in ranks if r["year"] == "2019" and r["pair"] == "B-H")
        self.assertEqual(F(first["change_due_to_edges_usd"]), F("-10064.56"))
        result = {(r["year"], r["model"], r["window"]): r for r in self.tables["concentration"] if r["side"] == "GROSS"}
        self.assertEqual(len(result), 18)
        increases = 0
        for year in YEARS:
            for model in MODELS:
                full, core = (result[year, model, label] for label in ("YEAR", "CORE"))
                self.assertLess(F(full["hhi_exact"]), F(core["hhi_exact"]))
                for row in (full, core):
                    nominal = F(row["gross_for_basis_usd"])
                    self.assertLess(2 * F(row["before_half_usd"]), nominal)
                    self.assertGreaterEqual(2 * F(row["at_half_usd"]), nominal)
                increases += full["batches_to_half"] > core["batches_to_half"]
        self.assertEqual(increases, 5)

    def test_lost_recorded_execution_does_not_turn_into_zero(self):
        original = self.inputs.batches["2019", "H", 0]
        self.assertTrue(original.orders[0].recorded)
        with self.assertRaisesRegex(ValueError, "Суммы R70 и R78 расходятся"):
            reconcile(replace(original, orders=original.orders[1:]))

    def test_transition_conflict_between_books_is_stop(self):
        changed = read_csv(self.ROOT, WINDOWS)
        target = next(r for r in changed if (r["year"], r["model"], r["period"]) == ("2019", "H", "1"))
        target["transitions"] = str(int(target["transitions"]) + 1)
        with patch("data.read_csv", side_effect=lambda root, path: changed if path == WINDOWS else read_csv(root, path)):
            with self.assertRaisesRegex(ValueError, "Календари трех книг расходятся"):
                load(self.ROOT)

    def test_lost_batch_is_stop(self):
        shorter = read_csv(self.ROOT, BATCHES)[1:]
        with patch("data.read_csv", side_effect=lambda root, path: shorter if path == BATCHES else read_csv(root, path)):
            with self.assertRaisesRegex(ValueError, "Даты партий R78 не совпадают"):
                load(self.ROOT)


if __name__ == "__main__":
    unittest.main()
