from collections import Counter
import csv
from fractions import Fraction
from pathlib import Path
import unittest

from thresholds import gap_key, keys_at, make_gap, threshold_tables


ROOT = Path(__file__).resolve().parents[5] / "research/hq_reviews"


def read_rows(relative):
    with (ROOT / relative).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def limit(signal, day, cohort, price, buy, sell):
    return {
        "security_id": "SYN.A", "signal": signal, "execution": day, "cohort": cohort,
        "execution_cents": str(price), "buy_limit_cents": str(buy), "sell_limit_cents": str(sell),
        "buy_status": "PASS" if price <= buy else "LIMIT_FAIL",
        "sell_status": "PASS" if price >= sell else "LIMIT_FAIL",
    }


def gap(signal, day, cohort):
    return {
        "signal": signal, "date": day, "security_id": "SYN.A", "cohort": cohort, "status": "UNKNOWN",
    }


def guide(rows, gaps, index, candidate):
    return make_gap(candidate, rows, index, gaps, {}, {
        left["signal"]: right["signal"] for left, right in zip(rows, rows[1:])
    })


class ThresholdTests(unittest.TestCase):
    def test_inclusive_entry_and_strict_exit(self):
        rows = [
            limit("2020-01-31", "2020-02-03", "ACTIVE", 100, 105, 95),
            limit("2020-02-28", "2020-03-02", "OLD", 100, 105, 97),
        ]
        hole = gap("2020-02-28", "2020-03-13", "OLD")
        g = guide(rows, [hole], 1, hole)
        self.assertEqual(keys_at([g], "SELL_ONLY", 3, "cents"), set())
        self.assertEqual(keys_at([g], "SELL_ONLY", 4, "cents"), {gap_key(hole)})
        self.assertEqual(keys_at([g], "EQUAL", 5, "cents"), {gap_key(hole)})
        self.assertEqual(keys_at([g], "EQUAL", 6, "cents"), set())
        self.assertEqual(keys_at([g], "EQUAL", 300, "bp"), set())
        self.assertEqual(keys_at([g], "EQUAL", Fraction(601, 2), "bp"), {gap_key(hole)})

    def test_refused_exit_prevents_following_old_decision(self):
        rows = [
            limit("2020-01-31", "2020-02-03", "ACTIVE", 100, 105, 95),
            limit("2020-02-28", "2020-03-02", "OLD", 100, 105, 97),
            limit("2020-03-31", "2020-04-01", "OLD", 100, 105, 96),
        ]
        hole = gap("2020-03-31", "2020-04-08", "OLD")
        g = guide(rows, [hole], 2, hole)
        self.assertEqual(g.kind, "AFTER_FIRST_EXIT_WINDOW")
        self.assertEqual(g.successor_stop_signal, "2020-03-31")
        self.assertEqual(keys_at([g], "SELL_ONLY", 20, "cents"), set())
        self.assertEqual([x.margin("cents") for x in g.past_exits], [3, 4])

    def test_reentry_uses_new_spell_and_can_avoid_an_earlier_price_gap(self):
        rows = [
            limit("2020-01-31", "2020-02-03", "ACTIVE", 100, 120, 95),
            limit("2020-02-28", "2020-03-02", "OLD", 100, 105, 97),
            limit("2020-03-31", "2020-04-01", "ACTIVE", 100, 110, 97),
            limit("2020-04-30", "2020-05-01", "ACTIVE", 100, 103, 97),
        ]
        first = gap("2020-03-31", "2020-04-08", "ACTIVE")
        later = gap("2020-04-30", "2020-05-06", "ACTIVE")
        g = guide(rows, [first, later], 3, later)
        conditional = g.buy_limit("cents", clean=False)
        clean = g.buy_limit("cents")
        assert conditional is not None and clean is not None
        self.assertEqual(conditional.margin("cents"), 10)
        self.assertEqual(clean.margin("cents"), 3)
        self.assertEqual(g.first_earlier_source, "2020-04-08")
        self.assertEqual(keys_at([g], "BUY_ONLY", 3, "cents"), {gap_key(later)})
        self.assertEqual(keys_at([g], "BUY_ONLY", 4, "cents"), set())

    def test_missing_source_at_the_first_sale_precedes_price_test(self):
        rows = [
            limit("2020-01-31", "2020-02-03", "ACTIVE", 100, 105, 95),
            {**limit("2020-02-28", "2020-03-02", "OLD", 100, 105, 97),
             "execution_cents": "", "sell_status": "UNKNOWN"},
        ]
        hole = gap("2020-02-28", "2020-03-02", "OLD")
        g = guide(rows, [hole], 1, hole)
        self.assertEqual(g.kind, "PRICE_NEEDED_TO_CHECK_FIRST_EXIT")
        self.assertIsNone(g.first_exit)
        self.assertEqual(keys_at([g], "SELL_ONLY", 0, "cents"), {gap_key(hole)})

    def test_forced_sell_cannot_use_nonpositive_price(self):
        rows = [
            limit("2020-01-31", "2020-02-03", "ACTIVE", 1, 2, 1),
            limit("2020-02-28", "2020-03-02", "OLD", 1, 2, 1),
        ]
        hole = gap("2020-02-28", "2020-03-13", "OLD")
        g = guide(rows, [hole], 1, hole)
        self.assertEqual(keys_at([g], "SELL_ONLY", 1, "cents"), set())
        self.assertEqual(keys_at([g], "SELL_ONLY", 1, "bp"), {gap_key(hole)})
        result = threshold_tables(rows, [hole], [hole], {})
        self.assertEqual(result["gap_thresholds.csv"][0]["first_exit_refusal_whole_cents"], "")
        boundary = next(row for row in result["threshold_regimes.csv"]
                        if row["axis"] == "SELL_ONLY" and row["unit"] == "cents" and row["threshold"] == 1)
        self.assertEqual((boundary["gap_count_immediately_below"], boundary["gap_count_at_equality"],
                          boundary["gap_count_immediately_above"]), (1, 0, 0))
        self.assertEqual(boundary["nonpositive_sale_keys_at_equality"], "2020-02-28/2020-03-13/SYN.A")

    def test_pinned_numbers_and_compare_axes(self):
        limits = read_rows("r58/results/sol_4/output/limits.csv")
        gaps = read_rows("r58/results/sol_4/output/gaps.csv")
        baseline = read_rows("r59/results/sol_4/output/gap_reachability.csv")
        settlement = {row["sale_date"]: row for row in read_rows("r25/results/terra_b/final/settlements.csv")}
        tables = threshold_tables(limits, gaps, baseline, settlement)
        thresholds = tables["gap_thresholds.csv"]
        self.assertEqual(Counter(row["condition"] for row in thresholds), {
            "AFTER_FIRST_EXIT_WINDOW": 34, "NO_ADMISSIBLE_ENTRY": 5,
            "ACTIVE_IF_ADMITTED_ENTRY": 3, "FIRST_EXIT_WINDOW_IF_SALE_REFUSED": 1,
        })
        dte = next(row for row in thresholds if row["date"] == "2020-03-13")
        self.assertEqual(dte["first_exit_refused_above_bp"], Fraction(659375, 729))
        self.assertEqual(dte["buy_max_inclusive_bp"], Fraction(2730000, 6689))
        self.assertEqual(dte["stop_at_next_signal_if_first_exit_refused"], "2020-03-31")
        pfe = next(row for row in thresholds if row["date"] == "2020-11-17")
        self.assertEqual(pfe["first_exit_refused_above_bp"], Fraction(1335000, 1687))
        self.assertEqual(pfe["stop_at_next_signal_if_first_exit_refused"], "2020-07-31")
        new = [row for row in tables["threshold_regimes.csv"] if row["new_gaps_immediately_above"]]
        self.assertEqual([(row["axis"], row["unit"], row["first_whole_above"]) for row in new],
                         [("SELL_ONLY", "cents", 1056), ("SELL_ONLY", "bp", 905)])


if __name__ == "__main__":
    unittest.main()
