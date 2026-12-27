import csv
from copy import deepcopy
from pathlib import Path
import unittest

from price_coverage import price_coverage, requires_price


R25 = Path(__file__).resolve().parents[3] / "r25"
FILES = (
    "inputs/windows.csv", "inputs/sessions.csv", "inputs/universe.csv", "results/sol_1/output/marks.csv",
    "results/terra_a/closes.csv", "results/terra_a/execution.csv", "results/terra_b/final/settlements.csv",
)


def rows(path):
    with path.open(newline="", encoding="utf-8") as source:
        return list(csv.DictReader(source))


def toy_sources():
    group_days = [
        ["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"],
        ["2020-01-08", "2020-01-09", "2020-01-10", "2020-01-13"],
    ]
    signals = ["2019-12-31", "2020-01-07"]
    windows, sessions, universe, marks, closes, execution, settlements = ([] for _ in range(7))
    calendar = sum(group_days, [])
    for position, day in enumerate(calendar):
        settlement = calendar[position + 2] if position + 2 < len(calendar) else "UNKNOWN"
        release = calendar[position + 3] if position + 3 < len(calendar) else "UNKNOWN"
        settlements.append({"sale_date": day, "settlement_t_plus_2": settlement,
                            "first_open_strictly_after": release, "actual_cash_available": "UNKNOWN"})
    for n, (signal, days) in enumerate(zip(signals, group_days)):
        windows.append({"signal": signal, "execution": days[0], "end": days[-1], "sessions": "4",
                        "known": "2", "active": str(2 - n), "daily_keys": "8"})
        sessions.extend({"signal": signal, "date": day} for day in days)
        for issue in ("SYN.A", "SYN.B"):
            active = "0" if n and issue == "SYN.A" else "1"
            universe.append({"signal": signal, "security_id": issue, "active": active})
            marks.append({
                "signal": signal, "security_id": issue, "active": active, "next_session": days[0],
                "mark_usd": "41.00", "possible_prior_holding": str(n), "reentered": "0",
                "admission": "CONDITIONAL", "nominal_mark_admitted": "1", "mark_status": "conditional_nominal_close",
            })
            for day in days:
                row = {
                    "signal": signal, "date": day, "security_id": issue, "source_rows": "1", "unit": "USD",
                    "source_status": "conditional_nominal_vendor_close", "source_close_usd": "42.10",
                    "share_factor_from_anchor": "1.0", "cash_failure": "false", "basis_failure": "false",
                    "admissible": "OK", "admissible_close_usd": "42.10", "reason": "",
                }
                closes.append(row)
                if day == days[0]:
                    execution.append(row.copy())
    return windows, sessions, universe, marks, closes, execution, settlements


class StaticCoverageTest(unittest.TestCase):
    def test_pinned_calendar_quotes_and_old_issue_gaps(self):
        result = price_coverage(*(rows(R25 / file) for file in FILES))
        self.assertEqual((result["status"], result["issues"]), ("OK", []))
        totals = result["summary"]
        fields = ("sessions", "close_keys", "known", "missing", "close_missing_dates", "old_missing", "active_missing")
        self.assertEqual(tuple(totals[key] for key in fields), (252, 10319, 10276, 43, 40, 40, 3))
        self.assertEqual((totals["execution_keys"], totals["execution_admitted"], totals["settlement_rows"]), (490, 489, 12))
        first = [row for row in result["rows"]["prices.csv"] if row["settlement_rows"]]
        self.assertEqual(len(first), 12)
        self.assertTrue(all(row["first_session"] and row["settlement_rows"] == 1 for row in first))
        self.assertTrue(all(row["settlement_rows"] == 0 and row["execution_keys"] == 0
                            for row in result["rows"]["prices.csv"] if not row["first_session"]))
        gaps = [row for row in result["rows"]["price_gaps.csv"] if row["security_id"] == "CUSIP.717081103"]
        self.assertEqual(gaps[0]["date"], "2020-11-17")
        self.assertIn("BASIS_FAILURE", gaps[0]["reason"])
        mark, = (row for row in gaps if row["source"] == "marks")
        self.assertEqual((mark["date"], mark["required_if_position_held"], mark["required_for_active_e_target"]),
                         ("2020-11-30", True, False))
        self.assertTrue(all(row["structural_cash_control_dependency"] is False for row in gaps))

    def test_gaps_preserve_phase_active_membership_and_dependence(self):
        sources = toy_sources()
        closes, execution = sources[4:6]
        opening = next(row for row in closes if (row["date"], row["security_id"]) == ("2020-01-08", "SYN.A"))
        opening.update(admissible="UNKNOWN", admissible_close_usd="", reason="SOURCE_MISSING")
        closing = next(row for row in closes if (row["date"], row["security_id"]) == ("2020-01-09", "SYN.B"))
        closing.update(admissible="UNKNOWN", admissible_close_usd="", reason="CASH_FAILURE")
        execution[:] = [row for row in execution if (row["date"], row["security_id"]) != ("2020-01-08", "SYN.A")]
        before = deepcopy(sources)
        result = price_coverage(*sources)
        self.assertEqual(sources, before)
        self.assertEqual(result["status"], "OK")
        gaps = {(row["source"], row["date"], row["security_id"]): row for row in result["rows"]["price_gaps.csv"]}
        first = gaps["closes", "2020-01-08", "SYN.A"]
        self.assertEqual((first["stage"], first["cohort"]), ("OPENING_CLOSE", "OLD"))
        self.assertTrue(first["required_if_position_held"])
        self.assertTrue(first["required_if_order_submitted"])
        self.assertFalse(first["structural_cash_control_dependency"])
        trade = gaps["execution", "2020-01-08", "SYN.A"]
        self.assertEqual((trade["status"], trade["stage"]), ("UNKNOWN", "EXECUTION_PRICE"))
        self.assertFalse(trade["required_if_position_held"])
        self.assertTrue(trade["required_if_order_submitted"])
        later = gaps["closes", "2020-01-09", "SYN.B"]
        self.assertEqual((later["stage"], later["cohort"]), ("DURING_WINDOW_CLOSE", "ACTIVE"))
        self.assertTrue(later["required_if_position_held"])
        self.assertFalse(later["required_if_order_submitted"])
        self.assertFalse(later["required_for_active_e_target"])
        by_date = {row["date"]: row for row in result["rows"]["prices.csv"]}
        self.assertEqual((by_date["2020-01-08"]["execution_keys"], by_date["2020-01-08"]["execution_missing"]), (1, 1))
        self.assertEqual(by_date["2020-01-09"]["raw_settlement_rows"], 1)
        self.assertEqual(by_date["2020-01-09"]["settlement_rows"], 0)

    def test_structural_cash_control_and_sale_release_conditions(self):
        phases = ("SIGNAL_MARK", "EXECUTION_PRICE", "OPENING_CLOSE", "DURING_WINDOW_CLOSE", "SALE_RELEASE")
        self.assertTrue(all(not requires_price(phase) for phase in phases))
        self.assertTrue(requires_price("SIGNAL_MARK", active=True))
        self.assertTrue(requires_price("SIGNAL_MARK", held=True))
        self.assertTrue(requires_price("SALE_RELEASE", executed_sell=True))
        self.assertFalse(requires_price("SALE_RELEASE", submitted=True))

    def test_out_of_window_execution_and_duplicate_close_are_stop(self):
        sources = toy_sources()
        sources[5].append({**sources[5][0], "date": "2020-01-03"})
        result = price_coverage(*sources)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"], [{
            "key": "execution/2019-12-31/2020-01-03/SYN.A", "reason": "SOURCE_KEY_OUTSIDE_CALENDAR_OR_UNIVERSE",
        }])
        sources = toy_sources()
        sources[4].append(sources[4][0].copy())
        result = price_coverage(*sources)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["reason"], "DUPLICATE_SOURCE_KEY")

    def test_first_day_missing_settlement_remains_conditional(self):
        sources = toy_sources()
        sources[6][:] = [row for row in sources[6] if row["sale_date"] != "2020-01-08"]
        result = price_coverage(*sources)
        self.assertEqual(result["status"], "OK")
        rows_by_day = {row["date"]: row for row in result["rows"]["prices.csv"]}
        self.assertEqual(rows_by_day["2020-01-08"]["settlement_status"], "UNKNOWN")
        self.assertEqual(rows_by_day["2020-01-08"]["settlement_rows"], 0)
        gap, = result["rows"]["price_gaps.csv"]
        self.assertEqual((gap["source"], gap["reason"], gap["required_if_sell_executed"]),
                         ("settlements", "SETTLEMENT_SOURCE_MISSING", True))


if __name__ == "__main__":
    unittest.main()
