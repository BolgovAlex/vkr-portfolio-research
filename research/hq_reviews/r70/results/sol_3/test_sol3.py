"""Авторские проверки статических срезов и условий идентификации"""

from collections import defaultdict
from decimal import Decimal as D
from pathlib import Path
import sys
import unittest


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from claims import Close, MODELS, annual_claims, daily_bounds, gross_cases, lower_flows, synthetic_worlds
from comparison import compare_2020, pair_rows
from run import R70, analyze, read_rows, summary, verify_inputs


ROOT = HERE.parents[4]


def close(day, rights="0", count=0, nav="100"):
    balance = D(rights)
    return Close(day, D(nav), D(nav) - balance, D(0), balance, D(0), count)


class ClaimTests(unittest.TestCase):
    def test_exact_floors(self):
        self.assertEqual(lower_flows(D("8.001")), (D("8.001"), D(0)))
        self.assertEqual(lower_flows(D("-3.999")), (D(0), D("3.999")))
        self.assertEqual(lower_flows(D("0")), (D(0), D(0)))

    def test_gross_identity_with_nonzero_opening_and_two_meanings(self):
        accrued, paid = gross_cases(2020, "B", D("11"), D("10"), D("8"))
        self.assertEqual((accrued["conditional_accruals_usd"], accrued["conditional_payments_usd"],
                          accrued["overlap_total_usd"]), (D(11), D(9), D(1)))
        self.assertEqual((paid["conditional_accruals_usd"], paid["conditional_payments_usd"],
                          paid["overlap_total_usd"]), (D(13), D(11), D(3)))
        accrued, paid = gross_cases(2020, "B", D("8"), D("10"), D("8"))
        self.assertEqual(accrued["conditional_status"], "STOP")
        self.assertIsNone(accrued["conditional_payments_usd"])
        self.assertEqual(paid["daily_aggregate_flows_identified"], "YES_IF_ASSUMPTIONS_HOLD")
        self.assertEqual(paid["actual_credit_status"], "UNKNOWN")
        self.assertTrue(all(r["conditional_status"] == "UNKNOWN" for r in gross_cases(2020, "B", None, D(10), D(8))))

    def test_zero_sum_with_positive_count_and_opening_exclusion(self):
        book = dict(status="complete", accounting_gross_distributions_usd="25", accounting_released_dividend_claims="2")
        closes = [close("2019-12-31", "10", 1), close("2020-01-02", "0", 1), close("2020-01-03", "3", 2)]
        daily = daily_bounds(2020, "B", closes)
        stats = annual_claims(2020, "B", closes, book, daily)
        self.assertEqual(stats["days_positive_count_zero_sum"], 1)
        self.assertEqual(stats["positive_count_zero_sum_dates"], "2020-01-02")
        self.assertEqual((stats["closes_excluding_start"], stats["days_positive_amount"], stats["mean_rights_usd"]),
                         (2, 1, D("1.5")))
        self.assertEqual((stats["accrual_lower_usd"], stats["payment_lower_usd"]), (D(3), D(10)))
        self.assertEqual((stats["opened_count_lower"], stats["released_count_lower"], stats["hypothetical_opened_if_releases_count"]),
                         (1, 0, 3))

    def test_same_stocks_and_year_totals_distinct_payment_dates(self):
        grouped = defaultdict(list)
        for r in synthetic_worlds():
            grouped[r["world"]].append(r)
        for rows in grouped.values():
            self.assertEqual([(r["open_usd"], r["open_count"]) for r in rows],
                             [(0, 0), (10, 1), (10, 1), (10, 1), (0, 0)])
        early, late, none = (grouped[w] for w in ("EARLY_SWAP", "LATE_SWAP", "NO_SWAP"))
        self.assertEqual([[r["close"] for r in w if r["paid_usd"]] for w in (early, late, none)], [[2, 4], [3, 4], [4]])
        for field in ("accrued_usd", "paid_usd"):
            self.assertEqual([sum(r[field] for r in w) for w in (early, late, none)], [20, 20, 10])


class ComparisonTests(unittest.TestCase):
    def test_pair_reversal_and_tie_are_separate(self):
        d = "2020-12-31"
        ends = {"B": close(d, "4", 1, "103"), "H": close(d, "1", 1), "M": close(d, "0", 0, "101")}
        bm, bh, hm = pair_rows(2020, "SYNTHETIC_ONLY", ends)
        self.assertEqual((bm["nav_gap_usd"], bm["gap_without_end_rights_usd"], bm["sign_reversal"]), (2, -2, True))
        self.assertEqual((bh["gap_without_end_rights_usd"], bh["tie_changed"], bh["sign_reversal"]), (0, True, False))
        self.assertEqual((hm["sign_with_rights"], hm["sign_without_rights"]), (-1, -1))

    def test_calendar_mismatch_cannot_drop_a_date(self):
        old = [close(d) for d in ("2019-12-31", "2020-01-02", "2020-12-30", "2020-12-31")]
        new = [close(d) for d in ("2019-12-31", "2020-01-03", "2020-12-30")]
        with self.assertRaisesRegex(ValueError, "exact dates"):
            compare_2020({(2020, m): old for m in MODELS}, {m: new for m in MODELS})


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_inputs(ROOT)
        cls.tables = analyze(ROOT)

    def test_nine_separate_books_and_exact_summary(self):
        rows = self.tables["claims"]
        self.assertEqual(len(rows), 9)
        self.assertEqual([(r["year"], r["closes_excluding_start"]) for r in rows],
                         [(2019, 252)] * 3 + [(2020, 253)] * 3 + [(2021, 252)] * 3)
        self.assertTrue(all(r["start_rights_usd"] == 0 and r["end_rights_usd"] == r["accounting_terminal_rights_usd"]
                            and r["days_positive_count_zero_sum"] == 0 for r in rows))
        self.assertEqual([r["source_status"] for r in rows[3:6]], ["ABSENT"] * 3)
        self.assertEqual((rows[1]["max_rights_usd"], rows[3]["mean_rights_usd"], rows[8]["days_positive_amount"]),
                         (D("459.62750"), D("115.912569"), 247))

    def test_signed_changes_against_saved_closes(self):
        raw = read_rows(ROOT / R70 / "archive/daily.csv")
        values = {(int(r["year"]), r["model"], r["date"]): (D(r["dividend_receivables_usd"]), int(r["receivable_count"]))
                  for r in raw}
        floors = defaultdict(lambda: [D(0), D(0)])
        for row in self.tables["daily_bounds"]:
            key = row["year"], row["model"]
            a, count_a = values[(*key, row["previous_date"])]
            b, count_b = values[(*key, row["date"])]
            if b >= a:
                floors[key][0] += b - a
            else:
                floors[key][1] += a - b
            self.assertEqual(row["receivable_count_delta"], count_b - count_a)
            self.assertEqual(row["accrual_lower_usd"] - row["payment_lower_usd"], b - a)
        for row in self.tables["claims"]:
            self.assertEqual(floors[row["year"], row["model"]], [row["accrual_lower_usd"], row["payment_lower_usd"]])

    def test_gross_hypotheses_and_statuses(self):
        report = summary(ROOT, self.tables)
        self.assertEqual(report["archive_closings_after_start"], 2271)
        self.assertEqual(report["gross_hypothetical_accruals_stop"], 5)
        self.assertEqual(report["gross_hypothetical_payments_compatible"], 9)
        self.assertEqual((report["gross_field_meaning"], report["actual_credit"], report["actual_spendability"]),
                         ("UNKNOWN", "UNKNOWN", "UNKNOWN"))
        sample = next(r for r in self.tables["gross_scenarios"] if (r["year"], r["model"], r["assumed_gross_meaning"])
                      == (2020, "B", "PAYMENTS"))
        self.assertEqual((sample["overlap_total_usd"], sample["conditional_accruals_usd"], sample["conditional_payments_usd"]),
                         (0, D("1459.91"), D("1419.96")))

    def test_december_comparison_and_own_tails(self):
        matched = self.tables["comparison_2020_summary"]
        self.assertEqual([(r["matched_dates"], r["different_rights_dates"]) for r in matched], [(253, 168), (253, 27), (253, 146)])
        self.assertEqual([r["archive_minus_r68_rights_end_common_usd"] for r in matched], [D("0.65"), 0, 0])
        tails = self.tables["archive_2020_tail"]
        self.assertEqual([r["rights_delta_usd"] for r in tails], [D("-18.05"), D("39.95"), D("-24.565")])
        self.assertEqual([r["count_delta"] for r in tails], [0, 1, 0])
        self.assertTrue(all(r["r68_2020_12_31_status"] == "OUTSIDE_CALENDAR" for r in tails))
        self.assertTrue(all(r["date"] <= "2020-12-30" for r in self.tables["comparison_2020"]))

    def test_pair_signs_and_archival_bm_gaps(self):
        full = [r for r in self.tables["pairs"] if r["version"] == "ARCHIVE_FULL"]
        self.assertEqual(len(full), 9)
        self.assertFalse(any(r["sign_reversal"] or r["tie_changed"] for r in full))
        self.assertEqual([r["gap_without_end_rights_usd"] for r in full if r["pair"] == "B-M"],
                         [D("-1926.534133"), D("3646.540276"), D("-2460.984391")])
        gaps = [r["nav_gap_usd"] for r in self.tables["pairs"] if r["pair"] == "B-M" and r["date"] == "2020-12-30"]
        self.assertEqual(gaps, [D("4086.725276"), D("4088.865711")])


if __name__ == "__main__":
    unittest.main()
