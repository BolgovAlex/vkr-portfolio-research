import csv
from fractions import Fraction
from itertools import product
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from analysis import influence, make_pairs
from archive import DAYS, MONTHS, PACKETS, PAIRS, YEARS, Table, build_books, drawdown, load_inputs
from bounds import RADII, TURNOVER_LIMIT, Difference
from report import PANEL, attaining_rows, panel_rows, summary, tables, threshold_rows
from run import run


ROOT = Path(__file__).resolve().parents[5]
F = Fraction


class BoundTests(unittest.TestCase):
    def test_independent_extremes_attained_at_opposite_corners(self):
        diff = Difference(F(3, 10), F(7, 5), F(9, 10))
        for e in RADII:
            with self.subTest(e=e):
                result = diff.band(e)
                corners = [diff.at(a, b) for a, b in product((-e, e), repeat=2)]
                self.assertEqual((result.low, result.high), (min(corners), max(corners)))
                self.assertEqual(result.low_errors, (e, -e))
                self.assertEqual(result.high_errors, (-e, e))
        self.assertGreater(diff.band(RADII[2]).low, diff.band(RADII[3]).low)
        self.assertLess(diff.band(RADII[2]).high, diff.band(RADII[3]).high)

    def test_common_extremes_use_sign_of_uncertain_difference(self):
        e = F(1, 4)
        for left, right, expected in ((2, 1, e), (1, 2, -e), (2, 2, 0)):
            diff = Difference(F(1, 10), F(left), F(right))
            band = diff.band(e, common=True)
            self.assertEqual(band.low_errors, (expected, expected))
            extremes = [diff.at(v, v) for v in (-e, e)]
            self.assertEqual((band.low, band.high), (min(extremes), max(extremes)))
            independent = diff.band(e)
            self.assertLessEqual(independent.low, band.low)
            self.assertGreaterEqual(independent.high, band.high)

    def test_exact_internal_crossings_include_equality(self):
        attain = Difference(F(1, 4), F(3, 5), F(1, 5))
        guarantee = Difference(F(1, 4), F(1, 5), F(3, 5))
        root = F(1, 2)
        test = attain.possible()
        self.assertEqual((test.kind, test.root.exact), ("CLOSED_FROM", root))
        self.assertEqual(attain.band(root).low, TURNOVER_LIMIT)
        self.assertGreater(attain.band(F(49, 100)).low, TURNOVER_LIMIT)
        self.assertLess(attain.band(F(51, 100)).low, TURNOVER_LIMIT)
        test = guarantee.guarantee()
        self.assertEqual((test.kind, test.root.exact), ("CLOSED_THROUGH", root))
        self.assertEqual(guarantee.band(root).high, TURNOVER_LIMIT)
        self.assertLess(guarantee.band(F(49, 100)).high, TURNOVER_LIMIT)
        self.assertGreater(guarantee.band(F(51, 100)).high, TURNOVER_LIMIT)

    def test_irrational_roots_have_outward_rational_enclosures(self):
        a = Difference(F(1, 10), F(1), F(1, 2))
        g = Difference(F(1, 10), F(1, 5), F(7, 10))
        for model, result, direction in ((a, a.possible(), "low"), (g, g.guarantee(), "high")):
            with self.subTest(direction=direction):
                root = result.root
                self.assertIsNone(root.exact)
                self.assertLess(root.low, root.high)
                self.assertLessEqual(root.high - root.low, F(1, 10**10))
                before, after = getattr(model.band(root.low), direction), getattr(model.band(root.high), direction)
                self.assertTrue(min(before, after) <= TURNOVER_LIMIT <= max(before, after))
                self.assertEqual(root.discriminant, root.slope**2 - 4 * root.quadratic * root.gap)

    def test_excluded_end_and_touches_at_zero(self):
        lower = Difference(F(0), F(1, 2), F(0))
        upper = Difference(F(1, 2), F(0), F(1, 2))
        self.assertEqual(lower.possible().kind, "TOUCH_AT_OPEN_ONE")
        self.assertEqual(lower.limits_at_one()[0], TURNOVER_LIMIT)
        self.assertGreater(lower.band(F(9999, 10000)).low, TURNOVER_LIMIT)
        self.assertEqual(upper.guarantee().kind, "OPEN_AT_ONE")
        self.assertEqual(upper.limits_at_one()[1], TURNOVER_LIMIT)
        with self.assertRaises(ValueError):
            lower.band(F(1))
        with self.assertRaises(ValueError):
            upper.band(F(-1, 100))
        equal = Difference(TURNOVER_LIMIT, F(1), F(1))
        self.assertEqual(equal.possible().root.exact, 0)
        self.assertEqual(equal.guarantee().root.exact, 0)
        self.assertEqual(equal.band(F(0)).high, TURNOVER_LIMIT)
        self.assertGreater(equal.band(F(1, 100)).high, TURNOVER_LIMIT)
        self.assertEqual(equal.guarantee(common=True).kind, "OPEN_AT_ONE")

    def test_zero_turnover_and_single_side_never_crossing(self):
        zero = Difference(F(0), F(0), F(0))
        self.assertEqual(zero.band(F(9, 10)).low, 0)
        self.assertEqual(zero.possible().root.exact, 0)
        self.assertEqual(zero.guarantee().kind, "OPEN_AT_ONE")
        fixed_above = Difference(F(3, 10), F(0), F(0))
        self.assertEqual((fixed_above.possible().kind, fixed_above.guarantee().kind), ("NONE", "NONE"))
        left_only = Difference(F(0), F(3, 4), F(0))
        self.assertEqual(left_only.possible().kind, "NONE")
        self.assertEqual(left_only.band(F(99, 100)).low, F(75, 199))

    def test_drawdown_uses_running_peak_and_keeps_earliest_tie(self):
        nav = {f"2020-01-0{i}": F(v) for i, v in enumerate([100, 120, 120, 90, 90, 130, 110], 1)}
        risk = drawdown(nav)
        self.assertEqual((risk.value, risk.peak_date, risk.trough_date), (F(1, 4), "2020-01-02", "2020-01-04"))


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sources, cls.hashes = load_inputs(ROOT)
        cls.books = build_books(cls.sources)
        cls.pairs = make_pairs(cls.books)
        cls.lookup = {(pair.year, pair.name): pair for pair in cls.pairs}

    def test_full_month_grid_and_exact_first_bases(self):
        self.assertEqual(len(self.hashes), 3)
        self.assertEqual((len(self.sources[MONTHS].rows), len(self.sources[PACKETS].rows), len(self.sources[DAYS].rows)),
                         (108, 108, 2280))
        for book in self.books.values():
            self.assertFalse(book.issues)
            self.assertEqual(len(book.batches), 12)
            self.assertEqual(book.batches[0].proxy, 100000)
            self.assertEqual([batch.fixed for batch in book.batches], [True] + [False] * 11)
            self.assertEqual(book.strict_status, "UNKNOWN")
        book = self.books["2020", "B"]
        self.assertEqual(book.growth, F("1.19590087005"))
        self.assertIn(("2020", "B", "2020-12-31"), self.sources[DAYS].rows)

    def test_split_turnover_and_side_changes_remain_exact(self):
        for book in self.books.values():
            start_total, proxy_total = book.start_turn(), book.proxy_turn()
            self.assertEqual(book.split()[0], book.batches[0].gross / 100000)
            self.assertEqual(sum(book.split()), proxy_total)
            self.assertEqual(start_total, sum(batch.buy + batch.sell for batch in book.batches) / 100000)
            self.assertEqual(proxy_total, sum((batch.buy + batch.sell) / (batch.after + batch.fees) for batch in book.batches))
            self.assertEqual(proxy_total - start_total,
                             sum(book.proxy_turn(side) - book.start_turn(side) for side in ("buy", "sell")))
        b2020 = self.books["2020", "B"]
        self.assertEqual(b2020.start_turn(), F("8.9147665"))
        self.assertEqual(self.lookup["2020", "B-M"].start_diff, F("2.5259908"))

    def test_panel_contract_and_signed_drawdown_limit(self):
        self.assertEqual(PANEL[:4], ("year", "pair", "status", "reason"))
        panel = list(panel_rows(self.pairs))
        self.assertEqual([(row["year"], row["pair"]) for row in panel], [(y, f"{a}-{b}") for y in YEARS for a, b in PAIRS])
        for row in panel:
            self.assertEqual((row["status"], row["strict_turnover_status"], row["dd_within_5"]), ("OK", "UNKNOWN", 1))
            self.assertEqual(row["proxy_within_25"], int(row["pair"] == "H-M"))
            self.assertEqual(row["turnover_shift_diff_q"], row["buy_shift_diff_q"] + row["sell_shift_diff_q"])
            self.assertEqual(len(row["growth_diff_bp"].split(".")[1]), 12)
        bm = self.lookup["2020", "B-M"]
        self.assertEqual(bm.dd_diff, F(5055668588, 52041558009) - F(11396540644, 103652890785))
        self.assertEqual(bm.right.dd.trough_date, "2020-03-23")

    def test_yearly_positive_thresholds_and_common_error(self):
        expected = {"2019": F("0.20738261000749"), "2020": F("0.15543406388752"), "2021": F("0.08270159325242")}
        for year in YEARS:
            model = self.lookup[year, "B-M"].model
            root = model.possible().root
            self.assertLessEqual(root.low, expected[year])
            self.assertGreaterEqual(root.high, expected[year])
            self.assertEqual(model.possible(common=True).kind, "NONE")
            self.assertEqual(model.guarantee().kind, "NONE")
            self.assertGreater(model.limits_at_one(common=True)[0], TURNOVER_LIMIT)
            hm = self.lookup[year, "H-M"].model
            self.assertEqual(hm.guarantee(common=True).kind, "OPEN_AT_ONE")
            self.assertEqual(hm.guarantee().kind, "CLOSED_THROUGH")
            self.assertIsNone(hm.guarantee().root.exact)
        self.assertEqual(len(list(threshold_rows(self.pairs))), 18)

    def test_all_attaining_settings_rebuild_bounds_batch_by_batch(self):
        rows = list(attaining_rows(self.pairs))
        self.assertEqual(len(rows), 90)
        for row in rows:
            pair = self.lookup[row["year"], row["pair"]]
            for name in ("lower", "upper"):
                ldelta, rdelta = (row[f"{name}_{side}_unknown_error_q"] for side in ("left", "right"))
                l, r = (sum(batch.gross / (batch.proxy * (1 if batch.fixed else 1 + delta)) for batch in book.batches)
                        for book, delta in ((pair.left, ldelta), (pair.right, rdelta)))
                self.assertEqual(l - r, row[f"turnover_{name}_q"])
            if row["dependence"] == "COMMON":
                self.assertEqual(row["lower_left_unknown_error_q"], row["lower_right_unknown_error_q"])
                self.assertEqual(row["upper_left_unknown_error_q"], row["upper_right_unknown_error_q"])

    def test_2020_influential_batches_and_cut_direction(self):
        bm = self.lookup["2020", "B-M"]
        rows = list(influence(bm))
        self.assertEqual(len(rows), 24)
        leaders = {row["model"]: row for row in rows if row["largest_in_book"]}
        self.assertEqual(leaders["B"]["execution"], "2020-07-01")
        self.assertEqual(leaders["M"]["execution"], "2020-04-01")
        self.assertEqual(leaders["M"]["gross_usd"], F("72517.58"))
        self.assertEqual(leaders["M"]["largest_at_possible_radius"], 1)
        self.assertEqual(leaders["B"]["largest_at_possible_radius"], 0)
        radius = F(1, 20)
        self.assertEqual(sum(row["lower_drop_q"] for row in rows), bm.model.proxy - bm.model.band(radius).low)
        self.assertEqual(sum(row["upper_gain_q"] for row in rows), bm.model.band(radius).high - bm.model.proxy)

    def test_missing_batch_keeps_drawdown_and_unaffected_pair(self):
        rows = dict(self.sources[PACKETS].rows)
        del rows["2020", "B", 7]
        books = build_books(self.sources | {PACKETS: Table(rows, set())})
        panel = {(row["year"], row["pair"]): row for row in panel_rows(make_pairs(books))}
        affected = panel["2020", "B-M"]
        self.assertEqual(affected["status"], "UNKNOWN")
        self.assertIsNone(affected["turnover_proxy_diff_q"])
        self.assertEqual(affected["dd_within_5"], 1)
        self.assertEqual(panel["2020", "H-M"]["status"], "OK")

    def test_proxy_wrong_keeps_constant_base_and_drawdown(self):
        rows = dict(self.sources[PACKETS].rows)
        key = ("2020", "B", 7)
        rows[key] = rows[key] | {"pre_proxy_usd": "110000"}
        books = build_books(self.sources | {PACKETS: Table(rows, set())})
        pairs = {(pair.year, pair.name): pair for pair in make_pairs(books)}
        pair = pairs["2020", "B-M"]
        self.assertEqual(pair.status, "STOP")
        self.assertEqual(pair.strict_status, "STOP")
        self.assertIsNone(pair.model)
        self.assertIsNone(pair.proxy_diff)
        self.assertEqual(pair.start_diff, F("2.5259908"))
        self.assertTrue(pair.dd_pass)

    def test_complete_calendar_required_and_other_book_values_retained(self):
        rows = dict(self.sources[DAYS].rows)
        del rows["2020", "M", "2020-12-31"]
        books = build_books(self.sources | {DAYS: Table(rows, set())})
        self.assertIsNone(books["2020", "M"].dd)
        self.assertIsNotNone(books["2020", "M"].proxy_turn())
        self.assertIsNotNone(books["2020", "B"].dd)
        self.assertEqual(books["2021", "M"].dd, self.books["2021", "M"].dd)

    def test_summary_retains_missing_without_adding_nominal(self):
        result = summary(self.books, self.pairs, self.hashes)
        self.assertEqual((result["status"], result["s01"], result["proven_denominators"]), ("OK", "UNKNOWN", 9))
        self.assertEqual((result["submitted_count"], result["recorded_count"], result["missing_count"]), (1412, 1387, 25))
        self.assertEqual(result["panel_rows"], result["panel_ok"])
        for name, columns, rows in tables(self.books, self.pairs):
            with self.subTest(table=name):
                self.assertTrue(all(row.keys() <= set(columns) for row in rows))

    def test_runner_preserves_nine_rows_for_unknown_and_stop(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            for rel in (MONTHS, PACKETS):
                target = root / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((ROOT / rel).read_bytes())
            unknown = root / "unknown"
            self.assertEqual(run(root, unknown), 0)
            with (unknown / "panel.csv").open(newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 9)
            self.assertTrue(all(row["status"] == "UNKNOWN" and row["turnover_proxy_diff_q"] and not row["dd_diff_q"] for row in rows))
            (root / PACKETS).write_bytes(b"corrupted")
            stop = root / "stop"
            self.assertEqual(run(root, stop), 1)
            result = json.loads((stop / "summary.json").read_bytes())
            self.assertEqual((result["status"], result["panel_rows"], result["panel_ok"]), ("STOP", 9, 0))


if __name__ == "__main__":
    unittest.main()
