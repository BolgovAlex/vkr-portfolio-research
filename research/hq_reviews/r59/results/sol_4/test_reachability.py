"""Авторские проверки зависимости цены от позиции"""

from csv import DictReader
from fractions import Fraction
from pathlib import Path
import unittest

from reachability import reachability_tables


REPO = Path(__file__).resolve().parents[5]


def limit(signal, execution, cohort, price, buy_limit=11000, sell_limit=9000, security="A"):
    row = {
        "signal": signal, "execution": execution, "security_id": security, "symbol": security,
        "cohort": cohort, "mark_cents": "10000", "execution_cents": str(price),
        "buy_limit_cents": str(buy_limit), "sell_limit_cents": str(sell_limit),
        "buy_status": "PASS" if price <= buy_limit else "LIMIT_FAIL",
        "sell_status": "PASS" if price >= sell_limit else "LIMIT_FAIL",
        "sell_margin_cents": str(price - sell_limit),
    }
    return row


def cash_gap(signal, date, cohort, security="A"):
    return {
        "signal": signal, "date": date, "security_id": security, "cohort": cohort,
        "status": "UNKNOWN", "first_source": "CLOSE", "first_possible_date": date,
        "close_issue": "CASH_FAILURE", "required_repairs": "RESOLVE_CASH_EVENT|ADMIT_NOMINAL_CLOSE",
    }


def settlement(day, t_plus_2, release):
    return day, {"settlement_t_plus_2": t_plus_2, "first_open_strictly_after": release}


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as source:
        return list(DictReader(source))


class ReachabilityTests(unittest.TestCase):
    def test_equal_limit_is_sale_and_one_bp_restores_dependency(self):
        before = limit("2020-01-31", "2020-02-03", "ACTIVE", 10000)
        equal = limit("2020-02-28", "2020-03-02", "OLD", 10000, sell_limit=10000)
        missing = cash_gap("2020-02-28", "2020-03-13", "OLD")

        tables = reachability_tables(
            [before, equal], [missing], dict([settlement("2020-03-02", "2020-03-04", "2020-03-05")]),
        )
        proof, = tables["exit_proofs.csv"]
        self.assertEqual(proof["max_adverse_cents_inclusive"], 0)
        self.assertEqual(proof["max_adverse_bp_inclusive"], Fraction(0))
        self.assertEqual(proof["first_failing_whole_cent"], 1)
        self.assertEqual(proof["first_failing_whole_bp"], 1)
        self.assertEqual(tables["gap_reachability.csv"][0]["applicability"], "ZERO_AFTER_EXIT")
        self.assertEqual(tables["stress_summary.csv"][1]["new_dependency_keys"], "2020-02-28/2020-03-13/A")

    def test_failed_buy_leaves_zero_until_admitted_reentry(self):
        no_buy = limit("2020-01-31", "2020-02-03", "ACTIVE", 12000)
        old = limit("2020-02-28", "2020-03-02", "OLD", 10000)
        reentry = limit("2020-03-31", "2020-04-01", "ACTIVE", 10000)
        gaps = [
            cash_gap("2020-02-28", "2020-03-13", "OLD"),
            cash_gap("2020-03-31", "2020-04-08", "ACTIVE"),
        ]

        a, b = reachability_tables([no_buy, old, reentry], gaps, {})["gap_reachability.csv"]
        self.assertEqual((a["applicability"], a["witness_rule"]), ("ZERO_WITHOUT_ENTRY", "ENTRY_OUTSIDE_LIMIT"))
        self.assertEqual((b["applicability"], b["witness_session"]), ("NEEDED_IF_HELD", "2020-04-01"))

    def test_known_refusal_preserves_window_dependency_and_later_exit_is_conditional(self):
        bought = limit("2020-02-28", "2020-03-02", "ACTIVE", 10000)
        refused = limit("2020-03-31", "2020-04-01", "OLD", 8000)
        admitted = limit("2020-04-30", "2020-05-01", "OLD", 10000)
        gaps = [
            cash_gap("2020-03-31", "2020-04-08", "OLD"),
            cash_gap("2020-03-31", "2020-04-09", "OLD"),
            cash_gap("2020-04-30", "2020-05-06", "OLD"),
        ]

        result = reachability_tables(
            [bought, refused, admitted], gaps, dict([settlement("2020-05-01", "2020-05-05", "2020-05-06")]),
        )
        a, b, c = result["gap_reachability.csv"]
        self.assertEqual(a["applicability"], "NEEDED_IF_HELD")
        self.assertEqual(b["applicability"], "AFTER_EARLIER_UNKNOWN")
        self.assertEqual(c["applicability"], "ZERO_AFTER_EXIT")
        proof, = result["exit_proofs.csv"]
        self.assertEqual((proof["status"], proof["previous_gate_status"]), ("CONDITIONAL_AFTER_GATE", "STOP"))
        self.assertEqual(proof["previous_gate_date"], "2020-04-01")
        self.assertEqual(result["stress_summary.csv"][0]["required_exit_limit_fails"], 1)

    def test_unknown_release_halts_only_a_possible_positive_position(self):
        prior = limit("2020-01-31", "2020-02-03", "ACTIVE", 10000)
        old = limit("2020-02-28", "2020-03-02", "OLD", 10000)
        missing = cash_gap("2020-02-28", "2020-03-13", "OLD")
        tables = reachability_tables([prior, old], [missing], {})

        gap, = tables["gap_reachability.csv"]
        self.assertEqual(gap["applicability"], "AFTER_EARLIER_UNKNOWN")
        self.assertEqual(gap["previous_gate_reason"], "T_PLUS_2_RELEASE_UNKNOWN")
        self.assertEqual(tables["exit_proofs.csv"], [])
        self.assertEqual(reachability_tables([old], [missing], {})["gap_reachability.csv"][0]["applicability"],
                         "ZERO_WITHOUT_ENTRY")

    def test_missing_valuation_stops_only_first_required_contact_of_same_branch(self):
        bought = limit("2020-02-28", "2020-03-02", "ACTIVE", 10000)
        gaps = [
            cash_gap("2020-02-28", "2020-03-13", "ACTIVE"),
            cash_gap("2020-02-28", "2020-03-16", "ACTIVE"),
        ]
        outcome = reachability_tables([bought], gaps, {})
        a, b = outcome["gap_reachability.csv"]
        self.assertEqual(a["applicability"], "NEEDED_IF_HELD")
        self.assertEqual(b["applicability"], "AFTER_EARLIER_UNKNOWN")
        self.assertEqual(b["previous_gate_date"], "2020-03-13")
        self.assertEqual([row["date"] for row in outcome["source_queue.csv"]], ["2020-03-13"])

    def test_first_active_mark_dependency_survives_later_admitted_entry(self):
        missing = limit("2020-01-31", "2020-02-03", "ACTIVE", 10000)
        missing.update(buy_status="UNKNOWN", sell_status="UNKNOWN", mark_issue="MISSING_MARK")
        first = cash_gap("2020-01-31", "2020-02-03", "ACTIVE")
        first.update(first_source="SIGNAL_MARK", first_possible_date="2020-01-31", signal_mark_issue="MISSING_MARK")
        later = limit("2020-02-28", "2020-03-02", "ACTIVE", 10000)
        second = cash_gap("2020-02-28", "2020-03-13", "ACTIVE")

        result = reachability_tables([missing, later], [first, second], {})
        a, b = result["gap_reachability.csv"]
        self.assertEqual(a["applicability"], "NEEDED_FOR_ACTIVE_MARK")
        self.assertEqual(a["requires_active_mark"], "YES")
        self.assertEqual(b["applicability"], "AFTER_EARLIER_UNKNOWN")
        self.assertEqual(b["previous_gate_date"], "2020-01-31")

    def test_pinned_static_inputs(self):
        admitted = REPO / "research/hq_reviews/r58/results/sol_4/output"
        raw = REPO / "research/hq_reviews/r25/results/terra_b/final/settlements.csv"
        result = reachability_tables(
            read_csv(admitted / "limits.csv"), read_csv(admitted / "gaps.csv"),
            {row["sale_date"]: row for row in read_csv(raw)},
        )
        self.assertEqual(len(result["exit_trace.csv"]), 490)
        self.assertEqual(len(result["gap_reachability.csv"]), 43)
        pfizer = [row for row in result["gap_reachability.csv"] if row["symbol"] == "PFE"]
        self.assertEqual(len(pfizer), 30)
        self.assertTrue(all(row["witness_session"] == "2020-07-01" for row in pfizer))
        self.assertTrue(all(row["applicability"] == "ZERO_AFTER_EXIT" for row in pfizer))
        self.assertEqual(
            [(row["date"], row["symbol"]) for row in result["source_queue.csv"]],
            [("2020-06-12", "MRK"), ("2020-10-08", "T"), ("2020-12-14", "MRK")],
        )
        for summary in result["stress_summary.csv"]:
            self.assertEqual(summary["zero_after_exit_gaps"], 35)
            self.assertEqual(summary["zero_without_entry_gaps"], 5)
            self.assertEqual(summary["new_dependency_keys"], "")
            self.assertEqual(summary["full_exits_proved"], 47)
        first = min(result["exit_proofs.csv"], key=lambda row: row["max_adverse_bp_inclusive"])
        self.assertEqual(first["symbol"], "WM")
        self.assertEqual(first["max_adverse_bp_inclusive"], Fraction(490000, 8843))
        self.assertEqual(first["first_failing_whole_bp"], 56)


if __name__ == "__main__":
    unittest.main()
