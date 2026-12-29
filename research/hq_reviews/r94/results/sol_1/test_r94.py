import csv
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from frontier import bands, comparison, dd_value, frontier, relation, select
from metrics import (KEYS, MODELS, PAIRS, ROUND, YEARS, Book, Drawdown, Table, build_books, drawdown,
                     index_csv, load_inputs, log_bp)
from report import PANEL, bridge_rows, panel_rows, summary, tables
from run import run


ROOT = Path(__file__).resolve().parents[5]


def example(model: str, growth: str, d: str, t: str) -> Book:
    start, end = "2019-12-31", "2020-12-31"
    risk = Drawdown(Fraction(d), start, end, Fraction(1), 1 - Fraction(d))
    return Book(model, start, end, growth=Fraction(growth), dd=risk, turnover=Fraction(t))


class ArithmeticTests(unittest.TestCase):
    def test_drawdown_resets_peak_and_uses_earliest_tie(self):
        days = [(f"2020-01-0{i}", Fraction(value)) for i, value in enumerate([100, 120, 120, 90, 90, 130, 110], 1)]
        dd = drawdown(days)
        self.assertEqual((dd.value, dd.peak_date, dd.trough_date), (Fraction(1, 4), "2020-01-02", "2020-01-04"))
        within = drawdown(days[3:])
        self.assertEqual((within.value, within.peak_date), (Fraction(2, 13), "2020-01-06"))
        self.assertEqual(drawdown(days[:1]).value, 0)

    def test_exact_tie_and_near_tie_compare_before_rounding(self):
        b, h = example("B", "1", "1/20", "2"), example("H", "1", "1/20", "2")
        self.assertEqual(relation(comparison(b, h)), "EQUAL")
        b = example("B", str(1 + Fraction(1, 10**55)), "1/20", "2")
        self.assertEqual(relation(comparison(b, h)), "LEFT")
        self.assertEqual(Decimal(log_bp(b.growth / h.growth)), 0)

    def test_dominated_book_can_tie_and_empty_cells_stay_empty(self):
        b = example("B", "11/10", "1/10", "2")
        h = example("H", "11/10", "1/5", "2")
        m = example("M", "6/5", "3/10", "3")
        curve = frontier([b, h, m])
        self.assertEqual(curve.nondominated, ("B", "M"))
        tied = next(w for w in curve.witnesses if w.model == "H")
        self.assertEqual(tied.dominators, ("B",))
        self.assertEqual(tied.corner.leaders, ("B", "H"))
        self.assertEqual(tied.blockers, ())
        self.assertTrue(tied.can_lead)
        self.assertEqual(curve.cells[0].joint.eligible, ())
        self.assertEqual(curve.cells[-1].joint.leaders, ("M",))

    def test_simultaneous_zero_thresholds_and_unbounded_tail(self):
        books = [example(code, "1", "0", "0") for code in MODELS]
        curve = frontier(books)
        self.assertEqual(len(curve.cells), 1)
        self.assertEqual(curve.cells[0].joint.leaders, MODELS)
        self.assertEqual((curve.cells[0].d.lower, curve.cells[0].t.lower), (0, 0))
        self.assertIsNone(curve.cells[0].d.upper)
        self.assertIsNone(curve.cells[0].t.upper)
        intervals = bands([Fraction(0), Fraction(2), Fraction(2), Fraction(5)])
        self.assertEqual([(band.lower, band.upper) for band in intervals], [(0, 2), (2, 5), (5, None)])

    def test_duplicate_day_key_is_preserved_as_a_contradiction(self):
        raw = b"year,model,date,nav_usd\n2020,B,2020-01-02,100\n2020,B,2020-01-02,101\n2020,M,2020-01-02,102\n"
        table = index_csv(raw, {"year", "model", "date", "nav_usd"},
                          lambda row: (row["year"], row["model"], row["date"]), "days")
        self.assertEqual(table.get(("2020", "B", "2020-01-02"), "days")[1].status, "STOP")
        self.assertEqual(table.get(("2020", "M", "2020-01-02"), "days")[0]["nav_usd"], "102")


class FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.windows, cls.days, cls.hashes = load_inputs(ROOT)
        cls.books = build_books(cls.windows, cls.days)
        cls.maps = {key: frontier(books) for key, books in cls.books.items()}
        cls.panel = panel_rows(cls.books)
        cls.bridge = bridge_rows(cls.books)

    def test_panel_contract_and_exact_signs(self):
        self.assertEqual((len(self.windows.rows), len(self.days.rows), len(self.hashes)), (135, 2280, 2))
        self.assertEqual(PANEL[:6], ("year", "window", "start", "end", "pair", "status"))
        keys = [(row["year"], row["window"], row["pair"]) for row in self.panel]
        self.assertEqual(keys, [(year, window, f"{a}-{b}") for year, window in KEYS for a, b in PAIRS])
        for row in self.panel:
            self.assertEqual((row["status"], row["reason"]), ("OK", ""))
            for name in (name for name in PANEL if name.endswith("_q")):
                self.assertEqual(row[name], str(Fraction(row[name])))
            a, b = Fraction(row["growth_left_q"]), Fraction(row["growth_right_q"])
            self.assertEqual(row["growth_sign"], "+" if a > b else "-" if a < b else "0")
            self.assertEqual(len(row["growth_diff_bp"].split(".")[1]), 12)

    def test_annual_metrics_from_exact_endpoints_and_turnover(self):
        b = self.books["2020", "YEAR"][0]
        self.assertEqual(b.model, "B")
        self.assertEqual(b.start_nav, 100000)
        self.assertEqual(b.growth, Fraction("119590.087005") / 100000)
        self.assertEqual(b.nominal, Fraction("891476.65"))
        self.assertEqual(b.turnover, Fraction("8.9147665"))
        self.assertEqual((b.dd.peak_date, b.dd.trough_date), ("2020-02-14", "2020-03-23"))
        self.assertEqual(b.dd.value, (b.dd.peak_usd - b.dd.trough_usd) / b.dd.peak_usd)
        self.assertEqual(b.missing, 8)

    def test_2020_joint_choice_and_two_criterion_failure(self):
        b, h, m = self.books["2020", "YEAR"]
        row = next(row for row in self.panel if (row["year"], row["window"], row["pair"]) == ("2020", "YEAR", "B-M"))
        self.assertEqual((row["dominance_GD"], row["dominance"], row["left_better_by"], row["right_better_by"]),
                         ("LEFT", "TRADEOFF", "G|D", "T"))
        curve = self.maps["2020", "YEAR"]
        self.assertEqual(curve.joint_only_leaders, ("M",))
        cell = next(cell for cell in curve.cells if cell.d.lower == m.dd.value and cell.t.lower == m.turnover)
        self.assertEqual((cell.d.upper, cell.t.upper), (h.dd.value, b.turnover))
        self.assertEqual((cell.joint.eligible, cell.d_only.leaders, cell.t_only.leaders), (("M",), ("B",), ("H",)))
        self.assertEqual(select([b, h, m], cell.d.upper, cell.t.lower).leaders, ("H",))
        self.assertEqual(select([b, h, m], cell.d.lower, cell.t.upper).leaders, ("B",))

    def test_2019_axes_and_2021_blockers(self):
        curve = self.maps["2019", "YEAR"]
        self.assertEqual([choice.leaders for _, choice in curve.d_axis], [(), ("B",), ("M",), ("H",)])
        self.assertEqual([choice.leaders for _, choice in curve.t_axis], [(), ("H",), ("H",), ("H",)])
        self.assertEqual(curve.joint_only_leaders, ())
        b, h, m = self.books["2019", "YEAR"]
        self.assertEqual(select([b, h, m], b.dd.value, h.turnover).eligible, ())
        curve = self.maps["2021", "YEAR"]
        self.assertEqual(curve.nondominated, ("H",))
        self.assertEqual({w.model: w.blockers for w in curve.witnesses}, {"B": ("H", "M"), "H": (), "M": ("H",)})

    def test_every_budget_cell_and_both_boundary_directions(self):
        self.assertEqual(len(self.maps), 45)
        self.assertEqual(sum(len(curve.cells) for curve in self.maps.values()), 684)
        for key, curve in self.maps.items():
            books = self.books[key]
            for axis in (curve.d_axis, curve.t_axis):
                self.assertEqual(axis[0][0].lower, 0)
                self.assertIsNone(axis[-1][0].upper)
                self.assertTrue(all(lo.upper == hi.lower for (lo, _), (hi, _) in zip(axis, axis[1:])))
            for cell in curve.cells:
                for d in (cell.d.lower, (cell.d.lower + cell.d.upper) / 2 if cell.d.upper is not None else cell.d.lower + 1):
                    for t in (cell.t.lower, (cell.t.lower + cell.t.upper) / 2 if cell.t.upper is not None else cell.t.lower + 1):
                        eligible = {book.model: book.growth for book in books if book.dd.value <= d and book.turnover <= t}
                        max_growth = max(eligible.values(), default=None)
                        self.assertEqual(cell.joint.eligible, tuple(eligible))
                        self.assertEqual(cell.joint.leaders, tuple(code for code in eligible if eligible[code] == max_growth))

    def test_all_witnesses_match_possible_leader_regions(self):
        for curve in self.maps.values():
            for w in curve.witnesses:
                lead_cells = [cell for cell in curve.cells if w.model in cell.joint.leaders]
                self.assertEqual(bool(lead_cells), w.can_lead)
                if lead_cells:
                    self.assertTrue(all(cell.d.lower >= w.own_d and cell.t.lower >= w.own_t for cell in lead_cells))
                    self.assertTrue(any(cell.d.lower == w.own_d and cell.t.lower == w.own_t for cell in lead_cells))
                else:
                    self.assertTrue(w.blockers)

    def test_core_turnover_change_is_exactly_partitioned(self):
        self.assertEqual(len(self.bridge), 9)
        for row in self.bridge:
            self.assertEqual(row["status"], "OK")
            nominal, denominator, delta = (Fraction(row[name]) for name in
                                           ("nominal_effect_q", "denominator_effect_q", "core_minus_year_q"))
            self.assertEqual(nominal + denominator, delta)
            self.assertLess(nominal, 0)
            self.assertGreater(denominator, 0)
            self.assertLess(denominator, Fraction(21, 10000))
        for year in YEARS:
            whole, core = self.books[year, "YEAR"], self.books[year, "CORE"]
            self.assertEqual([book.dd for book in whole], [book.dd for book in core])
            self.assertEqual(self.maps[year, "YEAR"].nondominated, self.maps[year, "CORE"].nondominated)

    def test_missing_one_day_preserves_growth_turnover_and_unaffected_pair(self):
        reduced = dict(self.days.rows)
        reduced.pop(("2020", "B", "2020-03-23"))
        books = build_books(self.windows, Table(reduced, set()))
        panel = {row["pair"]: row for row in panel_rows({("2020", "YEAR"): books["2020", "YEAR"]})}
        self.assertEqual(panel["H-M"]["status"], "OK")
        bm = panel["B-M"]
        self.assertEqual((bm["status"], bm["dd_left_q"], bm["dominance"]), ("UNKNOWN", "", ""))
        self.assertEqual(bm["growth_left_q"], str(Fraction("1.19590087005")))
        self.assertEqual(bm["turnover_left_q"], "17829533/2000000")
        self.assertEqual(frontier(books["2020", "YEAR"]).status, "UNKNOWN")

    def test_boundary_conflict_overrules_interior_gap(self):
        reduced = dict(self.days.rows)
        reduced.pop(("2020", "B", "2020-03-23"))
        boundary = ("2020", "B", "2019-12-31")
        reduced[boundary] = reduced[boundary] | {"nav_usd": "100001"}
        b = build_books(self.windows, Table(reduced, set()))["2020", "YEAR"][0]
        self.assertEqual(b.status, "STOP")
        self.assertIsNone(b.growth)
        self.assertIsNone(b.turnover)
        self.assertIsNone(b.dd)
        self.assertEqual({item.status for item in b.issues}, {"STOP", "UNKNOWN"})

    def test_missing_window_row_does_not_invent_zero(self):
        reduced = dict(self.windows.rows)
        del reduced["2021", "YEAR", "B"]
        books = build_books(Table(reduced, set()), self.days)
        rows = {r["pair"]: r for r in panel_rows({("2021", "YEAR"): books["2021", "YEAR"]})}
        self.assertEqual(rows["H-M"]["status"], "OK")
        self.assertEqual(rows["B-M"]["status"], "UNKNOWN")
        self.assertEqual(rows["B-M"]["turnover_left_q"], "")
        self.assertEqual(rows["B-M"]["start"], "2020-12-31")
        self.assertIsNone(rows["B-M"]["missing_left_count"])

    def test_summary_counts_only_year_and_all_columns_fit(self):
        result = summary(self.books, self.maps, self.panel, self.bridge, self.hashes)
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["year_only_submission_counts"], {"submitted": 1412, "recorded": 1387, "missing": 25})
        self.assertEqual(result["growth_drawdown_vs_all_BM"], 12)
        for name, columns, rows in tables(self.books, self.maps, self.panel, self.bridge):
            with self.subTest(table=name):
                self.assertTrue(all(row.keys() <= set(columns) for row in rows))

    def test_runner_writes_unknown_and_stop_without_losing_panel_grid(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            rel = ROUND / "shared/windows.csv"
            target = root / rel
            target.parent.mkdir(parents=True)
            target.write_bytes((ROOT / rel).read_bytes())
            unknown = root / "unknown"
            self.assertEqual(run(root, unknown), 0)
            with (unknown / "panel.csv").open(newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 135)
            self.assertTrue(all(row["status"] == "UNKNOWN" and row["reason"] and row["turnover_left_q"] for row in rows))
            target.write_bytes(b"corrupted")
            stop = root / "stop"
            self.assertEqual(run(root, stop), 1)
            result = json.loads((stop / "summary.json").read_bytes())
            self.assertEqual((result["status"], result["panel_rows"], result["panel_ok"]), ("STOP", 135, 0))


if __name__ == "__main__":
    unittest.main()
