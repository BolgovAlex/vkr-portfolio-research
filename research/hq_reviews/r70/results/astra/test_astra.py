"""Авторские проверки на вымышленных суммах и календарях"""

import unittest
import sys
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from archive import METHODS, boundaries, decompose, first_fills
from metrics import REF, YEARS, flags, log_bp, segment, statistics
from run import compute


class Ratios(unittest.TestCase):
    def test_denominators(self):
        nav = {"B": {0: 100, 1: 150}, "M": {0: 200, 1: 250}}
        result = segment(nav, "B-M", 0, 1)
        self.assertEqual(result["ratio"], Q(6, 5))
        self.assertEqual(result["gap_change_usd"], "0")
        self.assertNotEqual(result["ratio"], Q(150, 250))
        self.assertEqual(segment(nav, "M-B", 0, 1)["ratio"], Q(5, 6))

    def test_threshold_exact(self):
        for n in (1, 2, 3):
            self.assertTrue(flags(REF**n, n)["ge_ref"])
            self.assertFalse(flags(REF**n - Q(1, 10**45), n)["ge_ref"])
            self.assertTrue(flags(1/REF**n, n)["le_negative_ref"])
            self.assertEqual(flags(Q(1), n)["sign"], 0)
            self.assertFalse(flags(Q(1), n)["abs_ge_ref"])

    def test_rounding_does_not_determine_sign(self):
        x = Q(1) - Q(1, 10**40)
        self.assertEqual(Q(log_bp(x)), 0)
        self.assertEqual(flags(x)["sign"], -1)

    def test_log_error(self):
        with localcontext() as ctx:
            ctx.prec = 100
            for r in (Q(1), Q(3, 5), Q(2, 7)**38, Q(206525132107, 206525132106)):
                expected = (Decimal(r.numerator)/r.denominator).ln() * 10_000 / 3
                self.assertLessEqual(abs(Q(log_bp(r, 3))-Q(expected)), Q(1, 10**15))
        with self.assertRaises(ValueError):
            log_bp(Q(0))

    def test_equal_annual_weights_and_jensen(self):
        values = {y: dict(x_factor=r, y_factor=Q(1), ratio=r)
                  for y, r in zip(YEARS, (Q(1, 2), Q(2), Q(1)))}
        rows = statistics(values, "B-M")
        self.assertEqual(rows[0]["sign"], 0)
        self.assertEqual(rows[0]["mean_ratio"], Q(7, 6))
        self.assertEqual(rows[0]["jensen_gap_bp"], log_bp(Q(7, 6)))
        for r, sign in zip(rows[1:], (1, -1, 0)):
            self.assertEqual(r["sign"], sign)
            self.assertEqual(r["weight"], "1/2")
            self.assertNotIn(r["omitted"], r["included"])
        same = dict.fromkeys(YEARS, values["2019"])
        self.assertTrue(all(Q(r["jensen_gap_bp"]) == 0 for r in statistics(same, "B-M")))
        self.assertEqual(statistics({}, "B-M")[0]["status"], "UNKNOWN")


def synthetic_boundaries():
    dates = list(range(26))
    signals = list(range(0, 24, 2))
    packets = [dict(date=s, lines=2) for s in signals]
    fills = [dict(date=s+1, field_3=1) for s in signals]
    return dates, signals, packets, fills


class Cuts(unittest.TestCase):
    def test_first_observed_fill(self):
        dates, s, batches, fills = synthetic_boundaries()
        result = first_fills(dates, s, batches, fills[::-1] + [fills[4]])
        self.assertEqual(result[4]["first_fill"], 9)
        self.assertEqual(result[4]["fills"], 2)

    def test_missing_is_not_next_session(self):
        dates, s, batches, fills = synthetic_boundaries()
        a = first_fills(dates, s, batches, fills[1:])
        b = first_fills(dates, s, batches, fills)
        self.assertEqual(a[0]["first_fill"], "")
        self.assertEqual(a[0]["next_session"], 1)
        matches = boundaries(dict(B=a, M=b), "B-M")
        self.assertIn("NO_FILL", matches[0]["reason"])
        self.assertEqual(matches[0]["status"], "UNKNOWN")
        nav = dict.fromkeys(("B", "M"), dict.fromkeys(dates, 100))
        year, parts = decompose(nav, "B-M", matches)
        self.assertEqual(year["first_bad_packet"], 1)
        self.assertEqual(year["split_status"], "UNKNOWN")
        self.assertEqual(year["ratio"], 1)
        self.assertFalse(parts)

    def test_late_or_multiple_dates(self):
        dates, s, batches, fills = synthetic_boundaries()
        late = fills[-1] | dict(date=24)
        a = first_fills(dates, s, batches, fills[:-1] + [late])
        b = first_fills(dates, s, batches, fills)
        match = boundaries(dict(B=a, M=b), "B-M")[-1]
        self.assertEqual(match["x_first"], 24)
        self.assertEqual(match["y_first"], 23)
        self.assertIn("FILL_DATE_MISMATCH", match["reason"])
        self.assertEqual(first_fills(dates, s, batches, fills + [late])[-1]["reason"], "MULTIPLE_DATES")

    def test_edges_can_reverse_sign(self):
        dates, s, batches, fills = synthetic_boundaries()
        found = first_fills(dates, s, batches, fills)
        matches = boundaries(dict(B=found, M=found), "B-M")
        nav = dict(B=dict.fromkeys(dates, 100), M=dict.fromkeys(dates, 100))
        nav["B"][1], nav["B"][23], nav["B"][25] = 90, 110, 95
        year, parts = decompose(nav, "B-M", matches)
        self.assertTrue(year["edges_change_sign"])
        self.assertEqual(len(parts), 13)
        self.assertEqual(sum(r["sessions"] for r in parts), 25)
        self.assertEqual(year["inner_ratio"], Q(11, 9))
        self.assertEqual(year["ratio"], Q(19, 20))

    def test_outside_year(self):
        dates, s, batches, fills = synthetic_boundaries()
        with self.assertRaisesRegex(ValueError, "FILL_WINDOW"):
            first_fills(dates, s, batches, fills + [dict(date=26, field_3=1)])


def fake():
    data = {k: [] for k in ("daily", "signals", "packets", "fills", "fields", "books")}
    current = []
    for year in YEARS:
        start = str(int(year)-1) + "-12-31"
        closes = [start]
        for m in range(1, 13):
            closes.extend(f"{year}-{m:02d}-{d:02d}" for d in range(1, 21))
            if m == 12 and year == "2020":
                closes.append("2020-12-30")
            closes.append(f"{year}-{m:02d}-" + ("31" if m == 12 else "25"))
        status = "ABSENT" if year == "2020" else "complete"
        for model, (method, forecast) in METHODS.items():
            key = dict(year=year, model=model)
            end = 101_000 if model == "B" else 100_000
            for d in closes:
                value = end if d == closes[-1] else 100_000
                data["daily"].append(dict(key, date=d, nav_usd=str(value)))
                if year == "2020" and d != closes[-1]:
                    current.append(dict(model=model, date=d, nav_micro=str(value * 10**6)))
            for i in range(12):
                data["signals"].append(dict(key, signal=closes[i*21], nav_usd="100000"))
                data["packets"].append(dict(key, date=closes[i*21], lines=1))
                data["fills"].append(dict(key, date=closes[i*21+1], field_3=1))
            data["books"].append(dict(key, method=method, forecast=forecast, order_policy="standard",
                status=status, summary_terminal_nav_usd=end, accounting_terminal_nav_usd=end,
                summary_sessions=len(closes), accounting_independent_daily_nav_marks=len(closes),
                accounting_independent_signal_batches=12, summary_filled_lines=12,
                summary_log_growth=Q(log_bp(Q(end, 100_000)))/10_000))
            data["fields"].append(dict(key, first=start, last=closes[-1], source_status=status,
                signals=12, dates=len(closes), fills=12, paired_fields="MATCH", admission_new_version="NOT_GRANTED"))
    return data, current


class Isolation(unittest.TestCase):
    def test_annual_resets_and_cut(self):
        tables = compute(*fake())
        self.assertEqual(len(tables["years"]), 9)
        self.assertEqual(len(tables["segments"]), 117)
        self.assertEqual(tables["years"][3]["source_status"], "ABSENT")
        self.assertTrue(all(r["x_start_usd"] == "100000" for r in tables["years"]))
        r = tables["comparison_2020"][0]
        self.assertEqual(Q(r["current_minus_archive_bp"]), 0)
        self.assertEqual(r["archive_dec31_usd"], "1000")
        self.assertEqual(r["removing_dec31_usd"], "-1000")
        self.assertTrue(r["removal_changes_sign"])

    def test_partial_year_no_selection(self):
        data, current = fake()
        data["daily"].pop(3)
        tables = compute(data, current)
        self.assertEqual(tables["years"][0]["status"], "STOP")
        self.assertEqual(tables["years"][3]["status"], "OK")
        self.assertTrue(all(r["status"] == "UNKNOWN" for r in tables["sensitivity"]))

    def test_book_without_fill_on_one_packet(self):
        data, current = fake()
        data["fills"].pop(0)
        data["books"][0]["summary_filled_lines"] = 11
        data["fields"][0]["fills"] = 11
        tables = compute(data, current)
        first = tables["years"][0]
        self.assertEqual(first["status"], "OK")
        self.assertEqual(first["split_status"], "UNKNOWN")
        self.assertIn("B_NO_FILL", first["split_reason"])
        self.assertEqual(first["first_bad_packet"], 1)
        self.assertEqual(tables["years"][2]["split_status"], "OK")

    def test_same_size_but_different_dates(self):
        data, current = fake()
        data["daily"][3]["date"] = "2019-01-21"
        tables = compute(data, current)
        self.assertEqual(tables["years"][0]["reason"], "DIFFERENT_DAILY_DATES")
        self.assertEqual(tables["sensitivity"][0]["status"], "UNKNOWN")

    def test_wrong_version_calendar(self):
        data, current = fake()
        current.pop(50)
        tables = compute(data, current)
        self.assertTrue(all(r["status"] == "UNKNOWN" for r in tables["comparison_2020"]))
        self.assertTrue(all(r["status"] == "OK" for r in tables["years"]))

    def test_policy_substitution(self):
        data, current = fake()
        data["books"][-1]["order_policy"] = "other"
        tables = compute(data, current)
        self.assertEqual(tables["years"][-1]["status"], "STOP")
        self.assertIn("POLICY", tables["years"][-1]["reason"])


if __name__ == "__main__":
    unittest.main()
