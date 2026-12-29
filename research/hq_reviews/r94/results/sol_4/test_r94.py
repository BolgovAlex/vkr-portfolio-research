"""Авторские проверки формул и сверки входов Sol 4"""

import csv
import unittest
from collections import Counter
from dataclasses import replace
from fractions import Fraction as F
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from cost import AXES, PAIRS, Book, capital_upper, crossing, equality_line, leader_regimes
from data import SUBMISSIONS, WINDOW_ORDER, YEARS, Order, load, read_csv
from run import generate, run


ROOT = Path(__file__).resolve().parents[5]


class ExactCostTest(unittest.TestCase):
    def test_strict_switch_in_all_three_directions(self):
        left = Book(F(2), F(2), F(4))
        right = Book(F(1), F(0), F(0))
        for axis, rate in zip(AXES, (F(1, 6), F(1, 2), F(1, 4)), strict=True):
            with self.subTest(axis=axis):
                result = crossing(left, right, axis)
                self.assertEqual(result.case, "LEADER_SWITCH")
                self.assertEqual(result.crossing, rate)
                self.assertEqual(result.upper, 2 * rate)
                self.assertEqual(left.growth - left.slope(axis) * rate, right.growth)
                self.assertGreater(left.growth - left.slope(axis) * rate / 2, right.growth)
                self.assertLess(left.growth - left.slope(axis) * rate * F(3, 2), right.growth)

    def test_crossings_at_or_past_zero_capital_are_excluded(self):
        at = crossing(Book(F(2), F(2), F(0)), Book(F(1), F(1), F(0)))
        self.assertEqual((at.case, at.crossing, at.raw_crossing, at.upper),
                         ("AT_CAPITAL_LIMIT", None, F(1), F(1)))
        past = crossing(Book(F(2), F(3), F(0)), Book(F(1), F(2), F(0)))
        self.assertEqual((past.case, past.crossing, past.raw_crossing, past.upper),
                         ("ABOVE_CAPITAL_LIMIT", None, F(1), F(1, 2)))

    def test_parallel_coincident_negative_and_origin_tie(self):
        base = Book(F(1), F(0), F(0))
        cases = [
            (base, "COINCIDENT", None, None),
            (Book(F(2), F(0), F(0)), "PARALLEL_ORDER", None, None),
            (Book(F(1, 2), F(1), F(0)), "NEGATIVE_CROSSING", None, F(-1, 2)),
            (Book(F(1), F(1), F(0)), "TIE_AT_ZERO", F(0), F(0)),
            (Book(F(0), F(1), F(0)), "NO_POSITIVE_CAPITAL", None, None),
        ]
        for left, case, point, candidate in cases:
            with self.subTest(case=case):
                result = crossing(left, base)
                self.assertEqual((result.case, result.crossing, result.raw_crossing), (case, point, candidate))
        self.assertIsNone(capital_upper((base, base), "UNIFORM"))

    def test_two_rates_one_endpoint_excluded_and_zero_capital_excluded(self):
        left = Book(F(2), F(2), F(3))
        right = Book(F(1), F(1), F(1))
        kind, line, span = equality_line(left, right)
        assert line is not None and span is not None and span.high is not None
        self.assertEqual((kind, span.low_closed, span.high_closed), ("SEGMENT", True, False))
        self.assertEqual(line.point(span.low), (F(0), F(1, 2)))
        self.assertEqual(line.point(span.high), (F(1), F(0)))
        self.assertEqual(left.value(*line.point(span.low)), F(1, 2))
        self.assertEqual(left.value(*line.point(span.high)), F(0))
        absent = equality_line(Book(F(2), F(2), F(2)), right)
        self.assertEqual(absent[0], "NO_ADMISSIBLE_EQUALITY")
        self.assertIsNone(absent[2])

    def test_two_rates_vertical_ray_single_point_and_constant_order(self):
        base = Book(F(1), F(0), F(0))
        kind, line, span = equality_line(Book(F(2), F(2), F(0)), base)
        assert line is not None and span is not None
        self.assertEqual((kind, line.point(span.low), span.high), ("RAY", (F(1, 2), F(0)), None))
        kind, line, span = equality_line(Book(F(1), F(1), F(1)), base)
        assert line is not None and span is not None and span.high is not None
        self.assertEqual(kind, "POINT")
        self.assertEqual(line.point(span.low), (F(0), F(0)))
        self.assertEqual(line.point(span.high), (F(0), F(0)))
        self.assertEqual(equality_line(base, base), ("COINCIDENT_AREA", None, None))
        self.assertEqual(equality_line(Book(F(2), F(0), F(0)), base), ("PARALLEL_ORDER", None, None))

    def test_three_books_exclude_pair_tie_after_third_capital_limit(self):
        books = {"B": Book(F(2), F(2), F(0)),
                 "H": Book(F(1), F(0), F(0)),
                 "M": Book(F(1), F(3), F(0))}
        self.assertEqual(crossing(books["B"], books["H"]).crossing, F(1, 2))
        upper, regimes = leader_regimes(books)
        self.assertEqual(upper, F(1, 3))
        self.assertEqual([(r["kind"], r["leaders"]) for r in regimes], [("POINT", "B"), ("OPEN_INTERVAL", "B")])
        self.assertEqual(regimes[-1]["upper_closed"], 0)

    def test_permanent_and_triple_ties(self):
        books = {"B": Book(F(2), F(2), F(0)),
                 "H": Book(F(1), F(0), F(0)),
                 "M": Book(F(1), F(0), F(0))}
        _, regimes = leader_regimes(books)
        self.assertEqual(regimes[0]["lower_rank_ties"], "H-M")
        boundary = regimes[2]
        self.assertEqual(set(boundary["leaders"].split("=")), {"B", "H", "M"})
        self.assertEqual(boundary["leader_switch"], 1)
        self.assertEqual(set(boundary["top_ties"].split("|")), {"B-H", "H-M", "B-M"})


class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inputs = load(ROOT)
        cls.tables, cls.most = generate(cls.inputs)

    def year_case(self, pair, axis="UNIFORM"):
        return next(r for r in self.tables["axis_thresholds"]
                    if (r["year"], r["window"], r["pair"], r["axis"]) == ("2020", "YEAR", pair, axis))

    def test_panel_contract_and_order(self):
        fields = ("year", "window", "start", "end", "pair", "status")
        panel = self.tables["panel"]
        self.assertEqual(len(panel), 135)
        self.assertEqual(tuple(panel[0])[:6], fields)
        self.assertEqual([(r["year"], r["window"], r["pair"]) for r in panel],
                         [(y, w, "-".join(pair)) for w in WINDOW_ORDER for y in YEARS for pair in PAIRS])
        self.assertEqual({row["status"] for row in panel}, {"OK"})

    def test_first_execution_excluded_from_core_and_no_flows_in_tail(self):
        for year in YEARS:
            with self.subTest(year=year):
                sets = {w: set(self.inputs.events(year, "B", w)) for w in ("0", "CORE", "12", "YEAR")}
                self.assertTrue(sets["0"])
                self.assertEqual(sets["YEAR"], sets["0"] | sets["CORE"] | sets["12"])
                self.assertFalse(sets["0"] & sets["CORE"])
                self.assertFalse(sets["12"])
                self.assertEqual({r.date for r in sets["0"]}, {self.inputs.dates[year, "CORE"][0]})
                self.assertIn(self.inputs.dates[year, "CORE"][1], {r.date for r in sets["CORE"]})
                tail = self.inputs.audit(year, "B", "12")
                self.assertEqual((tail.total, tail.fees, tail.status), (F(0), F(0), "OK"))

    def test_year_sums_and_unknown_reasons(self):
        missing = self.tables["missing"]
        self.assertEqual(len(self.inputs.orders), 1412)
        self.assertEqual(sum(r.present for r in self.inputs.orders), 1387)
        self.assertEqual(Counter(r["year"] for r in missing), {"2019": 2, "2020": 23})
        self.assertEqual(Counter(r["side"] for r in missing), {"BUY": 22, "SELL": 3})
        self.assertEqual({r["reason"] for r in missing}, {"UNKNOWN"})
        self.assertEqual({r["market_outcome"] for r in missing}, {"UNKNOWN"})
        for year in YEARS:
            for book in ("B", "H", "M"):
                full = self.inputs.audit(year, book, "YEAR")
                pieces = [self.inputs.audit(year, book, str(i)) for i in range(13)]
                notionals, fees = [], []
                for audit in pieces:
                    assert audit.total is not None and audit.fees is not None
                    notionals.append(audit.total)
                    fees.append(audit.fees)
                self.assertEqual(full.total, sum(notionals))
                self.assertEqual(full.fees, sum(fees))
                self.assertEqual(full.window.recorded, sum(a.buy.recorded + a.sell.recorded for a in pieces))

    def test_bh_threshold_ties_exactly_and_split_expenses_reconcile(self):
        root = self.year_case("B-H")
        self.assertEqual(F(root["crossing_q"]), F(659107481, 55456730000))
        self.assertEqual(F(root["extra_expense_gap_at_crossing_usd_exact"]), F("3295.537405"))
        self.assertEqual(F(root["net_profit_gap_at_crossing_usd_exact"]), 0)
        buy, sell = (F(self.year_case("B-H", a)["crossing_q"]) for a in AXES[1:])
        self.assertEqual(buy, F("3295.537405") / F("116022.35"))
        self.assertEqual(sell, F("3295.537405") / F("161261.30"))
        self.assertLess(sell, buy)
        for key in ("sensitive_dates", "sensitive_securities", "sensitive_rows"):
            rows = self.tables[key]
            self.assertEqual(sum(F(r["extra_expense_gap_usd_exact"]) for r in rows), F("3295.537405"))
            self.assertEqual(sum(r["left_missing"] for r in rows), 8)
            self.assertEqual(sum(r["right_missing"] for r in rows), 7)

    def test_only_2020_has_switch_and_lower_tie_is_preserved(self):
        rows = [r for r in self.tables["leader_regimes"] if r["kind"] == "POINT" and F(r["lower_q"]) > 0]
        self.assertEqual([(r["year"], r["window"], r["leader_switch"], r["lower_rank_ties"]) for r in rows],
                         [("2020", "YEAR", 1, ""), ("2020", "YEAR", 0, "B-M"),
                          ("2020", "CORE", 1, ""), ("2020", "CORE", 0, "B-M")])
        self.assertEqual([(r["leaders_left"], r["leaders_right"]) for r in rows],
                         [("B", "H"), ("H", "H"), ("B", "H"), ("H", "H")])
        self.assertEqual(F(rows[1]["lower_q"]), F(886541319, 63149770000))
        core = next(r for r in self.tables["axis_thresholds"]
                    if (r["year"], r["window"], r["pair"], r["axis"]) == ("2020", "CORE", "B-H", "UNIFORM"))
        self.assertNotEqual(core["net_profit_gap_at_crossing_usd_exact"], "0")

    def test_missing_source_row_does_not_change_other_pair(self):
        target = next(r for r in self.inputs.orders if r.year == "2020" and r.model == "B" and r.present)
        partial = replace(self.inputs, orders=tuple(r for r in self.inputs.orders if r != target))
        observed = partial.audit("2020", "B", "YEAR")
        self.assertEqual((observed.status, observed.reason), ("UNKNOWN", "SUBMISSION_ROWS_MISSING"))
        table, _ = generate(partial)
        year = [r for r in table["panel"] if (r["year"], r["window"]) == ("2020", "YEAR")]
        self.assertEqual([(r["pair"], r["status"]) for r in year],
                         [("B-H", "UNKNOWN"), ("H-M", "OK"), ("B-M", "UNKNOWN")])
        self.assertEqual(year[0]["turnover_left_q"], "")
        self.assertEqual(year[0]["crossing_q"], "")

    def test_nominal_conflict_stops_only_dependent_rows(self):
        target = next(r for r in self.inputs.orders if r.year == "2020" and r.model == "B" and r.present)
        assert target.nominal is not None
        bad = replace(target, nominal=target.nominal + 1)
        edited = replace(self.inputs, orders=tuple(bad if r == target else r for r in self.inputs.orders))
        state = edited.audit("2020", "B", "YEAR")
        self.assertEqual((state.status, state.reason, state.book), ("STOP", "NOMINAL_CONFLICT", None))
        independent = edited.audit("2020", "H", "YEAR")
        self.assertEqual(independent.status, "OK")

    def test_no_amounts_are_invented_when_fee_missing(self):
        target = next(r for r in self.inputs.orders if r.present)
        edited = replace(self.inputs, orders=tuple(replace(r, fees=None) if r == target else r
                                                   for r in self.inputs.orders))
        state = edited.audit(target.year, target.model, "YEAR")
        self.assertEqual((state.status, state.reason, state.fees), ("UNKNOWN", "RECORDED_FEE_MISSING", None))
        self.assertIsNotNone(state.book)

    def test_loader_rejects_duplicate_and_false_recorded_flag(self):
        tape = read_csv(ROOT, SUBMISSIONS)
        first = tape[0]
        with self.assertRaisesRegex(ValueError, "Признак записанного исполнения"):
            Order.from_row({**first, "recorded": "0"})

        def repeated(root, path):
            return [*tape, first] if path == SUBMISSIONS else read_csv(root, path)

        with patch("data.read_csv", side_effect=repeated):
            with self.assertRaisesRegex(ValueError, "повторная подача"):
                load(ROOT)

    def test_output_header_rationals_and_currency(self):
        with TemporaryDirectory() as tmp:
            out = Path(tmp) / "result"
            run(ROOT, out)
            with (out / "panel.csv").open(newline="", encoding="utf-8") as file:
                table = csv.DictReader(file)
                fields = table.fieldnames or []
                self.assertEqual(fields[:6], ["year", "window", "start", "end", "pair", "status"])
                rows = list(table)
        for row in rows:
            for field in fields:
                if field.endswith("_q") and row[field]:
                    self.assertEqual(row[field], str(F(row[field])))
        self.assertEqual(rows[3]["baseline_profit_gap_usd_exact"], str(F("3295.537405")))


if __name__ == "__main__":
    unittest.main()
