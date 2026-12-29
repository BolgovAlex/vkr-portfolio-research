import unittest
from collections import Counter
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

from data import POSITIONS, Key, Period, Position, Trade, load, read_csv
from pricing import Mark, batch, boundary, compare_trade, reverse_mark, value
from run import calculate, summary


def make_trade(side="BUY", q=2, price=F(11), nominal=F(22), status="FILLED", record="PRESENT"):
    return Trade("2020-01-31", "2020-02-03", "SYN.001", 0, side, q, q, price, nominal, F(1),
                 status, record, "OWN_MODEL_EXECUTION_PRICE", "NOT_APPLICABLE", "UNKNOWN")


def make_period(k, start, end, optional_price):
    key = Key("2020", k, "2019-12-31", start, end)
    position = Position("SYN.001", (0, 0, 0), optional_price, optional_price, "CONDITIONAL", "")
    return Period(key, {position.security: position}, {}, {})


class PricingTests(unittest.TestCase):
    def test_exact_neighbor_and_conflict(self):
        old = make_period(1, "2020-01-02", "2020-02-03", F(10))
        new = make_period(2, "2020-02-03", "2020-03-02", F(10))
        self.assertEqual(boundary(old, new)["SYN.001"].source, "X_AND_E")
        empty = make_period(1, "2020-01-02", "2020-02-03", None)
        self.assertEqual(boundary(empty, new)["SYN.001"].source, "E_ONLY")
        bad = make_period(2, "2020-02-03", "2020-03-02", F(11))
        mark = boundary(old, bad)["SYN.001"]
        self.assertEqual(mark.source, "CONFLICT")
        self.assertIsNone(mark.value)
        self.assertEqual(compare_trade(make_trade(), mark).status, "STOP")

    def test_nonadjacent_date_cannot_supply_price(self):
        old = make_period(1, "2020-01-02", "2020-02-03", F(10))
        later = make_period(2, "2020-02-04", "2020-03-02", F(20))
        with self.assertRaisesRegex(ValueError, "одной сессии"):
            boundary(old, later)

    def test_missing_price_and_proven_zero(self):
        unknown = value({"SYN.001": 2, "SYN.002": 0}, {})
        self.assertIsNone(unknown.total)
        self.assertEqual(unknown.missing, ("SYN.001",))
        self.assertEqual(value({"SYN.001": 0}, {}).total, 0)
        self.assertEqual(value({"SYN.001": 2}, {"SYN.001": F(10)}, {"SYN.001"}).status, "STOP")

    def test_nominal_reversal_and_missing_batch(self):
        self.assertEqual(reverse_mark(F(100), F(30), F(10)), F(80))
        self.assertIsNone(reverse_mark(F(100), None, F(10)))
        missing = batch(None, {})
        self.assertIsNone(missing.gross("BUY"))
        self.assertIsNone(missing.contributions_total)
        self.assertEqual(missing.comparison_status, "UNKNOWN_NO_BATCH")

    def test_signed_contribution_on_each_side(self):
        mark = Mark(F(10), F(10), True, True)
        buy = compare_trade(make_trade(), mark)
        sell = compare_trade(make_trade(side="SELL", q=-2, price=F(9), nominal=F(18)), mark)
        self.assertEqual((buy.contribution, sell.contribution), (F(-2), F(-2)))
        self.assertEqual((buy.difference, sell.difference), (F(1), F(-1)))

    def test_cancellation_does_not_confirm_prices(self):
        first = make_trade()
        second = replace(first, ordinal=1, security="SYN.002", price=F(9), nominal=F(18))
        marks = {s: Mark(F(10), None, True, False) for s in ("SYN.001", "SYN.002")}
        check = batch((first, second), marks)
        self.assertEqual(check.contributions_total, 0)
        self.assertEqual([row.status for row in check.rows], ["DIFFERENT", "DIFFERENT"])
        self.assertEqual(check.comparison_status, "DIFFERENT")
        self.assertEqual(reverse_mark(F(40), check.gross("BUY"), check.gross("SELL")), 0)

    def test_absence_does_not_confirm_execution(self):
        absence = make_trade(q=None, price=None, nominal=None, status="UNKNOWN", record="ABSENT")
        check = compare_trade(absence, Mark(F(10), None, True, False))
        self.assertEqual((check.status, check.reason), ("UNKNOWN", "ARCHIVE_FILL_ABSENT"))
        self.assertIsNone(check.contribution)
        self.assertEqual(batch((absence,), {}).comparison_status, "UNKNOWN_NO_FILL")

    def test_price_absence_separate_from_nominal(self):
        trade = make_trade(price=None, nominal=F(20))
        mark = Mark(None, F(10), False, True)
        check = batch((trade,), {trade.security: mark})
        self.assertEqual(check.gross("BUY"), F(20))
        self.assertEqual(check.rows[0].reason, "ARCHIVE_PRICE_MISSING")
        self.assertIsNone(check.contributions_total)


class ArchiveTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[5]

    @classmethod
    def setUpClass(cls):
        cls.inputs = load(cls.ROOT)
        cls.tables = calculate(cls.inputs)
        cls.stats = summary(cls.ROOT, cls.tables)

    def test_all_99_valuation_pairs_and_example(self):
        rows = self.tables["prices"]
        self.assertEqual(len(rows), 99)
        self.assertTrue(all((row["entry_gap_usd"], row["exit_gap_usd"], row["exit_fee_gap_usd"]) ==
                            ("0", "0", "0") for row in rows))
        first = rows[0]
        self.assertEqual((F(first["start_value_usd"]), F(first["end_value_usd"])), (F("78458.46"), F("83900.78")))
        self.assertEqual(F(first["archive_exit_after_usd"])
                         - F(first["exit_buy_nominal_usd"]) + F(first["exit_sell_nominal_usd"]),
                         F(first["end_value_usd"]))
        self.assertEqual(Counter(row["exit_quantity_check"] for row in rows),
                         {"MATCH_NEXT": 90, "MATCH_COUNT_ONLY": 9})

    def test_unknown_path_still_has_price_change(self):
        rows = self.tables["held_unknown"]
        self.assertEqual(len(rows), 28)
        self.assertEqual(self.stats["unknown_path_account_intervals"], 24)
        first = rows[0]
        self.assertEqual((first["path_status"], first["security_id"], first["quantity"]),
                         ("UNKNOWN", "CUSIP.29364G103", 116))
        self.assertEqual(F(first["price_change_usd"]), F("512.72"))
        self.assertTrue(all(row["price_status"] == "KNOWN" for row in rows))

    def test_neighbors_and_new_or_leaving_executions(self):
        self.assertEqual(self.stats["neighbor_statuses"], {"X_AND_E": 324, "X_ONLY": 156, "E_ONLY": 156})
        new = [row for row in self.tables["executions"] if row["phase"] == "EXIT"
               and row["side"] == "BUY" and not row["in_old_panel"] and row["in_new_panel"]
               and row["status"] == "MATCH"]
        self.assertTrue(new)
        self.assertTrue(all(row["mark_source"] == "E_ONLY" and row["q_before"] == "0" for row in new))
        leaving = [row for row in self.tables["executions"] if row["phase"] == "EXIT"
                   and row["side"] == "SELL" and row["in_old_panel"] and not row["in_new_panel"] and row["q_after"] == "0"]
        self.assertTrue(leaving)
        self.assertTrue(all(row["mark_source"] == "X_ONLY" for row in leaving))

    def test_terminal_totals_do_not_fill_missing_marks(self):
        self.assertEqual(self.stats["unique_archived_orders"], 1412)
        self.assertEqual(self.stats["unique_accepted_status_counts"], {"MATCH": 1363, "UNKNOWN": 24})
        self.assertEqual(self.stats["unique_absent_fills"], 25)
        prices = self.tables["prices"]
        terminal = [row for row in prices if row["exit_price_check"] == "PARTIAL"]
        self.assertEqual(len(terminal), 9)
        self.assertTrue(all(row["exit_gap_usd"] == "0" and row["exit_observed_trade_effect_usd"] == "0"
                            and row["exit_full_trade_effect_usd"] == "" for row in terminal))
        groups = [row for row in self.tables["outside"] if row["post_mark_unpriced_positions"]]
        self.assertEqual(sum(row["post_mark_unpriced_positions"] for row in groups), 24)
        self.assertEqual(F(groups[0]["archive_mark_of_unpriced_block_usd"]), F("29293.78"))
        self.assertTrue(all(row["mark_minus_nominal_of_unpriced_block_usd"] == "0" for row in groups))

    def test_missing_tape_batch_does_not_turn_into_zero(self):
        tape = self.inputs.tape.copy()
        del tape["2019", "H", "2019-02-01"]
        alternative = calculate(replace(self.inputs, tape=tape))
        row = next(r for r in alternative["prices"] if (r["year"], r["period"], r["model"]) == ("2019", 1, "H"))
        self.assertEqual(row["entry_gap_usd"], "0")
        self.assertEqual((row["exit_gap_status"], row["exit_gap_usd"], row["exit_buy_nominal_usd"]),
                         ("UNKNOWN", "", ""))
        self.assertEqual(row["exit_price_check"], "UNKNOWN_NO_BATCH")

    def test_missing_positive_execution_detected(self):
        tape = self.inputs.tape.copy()
        key = ("2019", "H", "2019-02-01")
        rows = list(tape[key])
        rows.pop(next(i for i, row in enumerate(rows) if row.present))
        tape[key] = tuple(rows)
        with self.assertRaisesRegex(ValueError, "Выходная партия|Выходная комиссия"):
            calculate(replace(self.inputs, tape=tape))

    def test_missing_position_record_is_stop_not_zero(self):
        shorter = read_csv(self.ROOT, POSITIONS)[1:]
        with patch("data.read_csv", side_effect=lambda root, path: shorter if path == POSITIONS else read_csv(root, path)):
            with self.assertRaisesRegex(ValueError, "Неполный счет или состав"):
                load(self.ROOT)


if __name__ == "__main__":
    unittest.main()
