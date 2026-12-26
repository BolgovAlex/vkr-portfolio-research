import unittest
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from figure import write_figure
from frontier import continuous_february, continuous_january, fixed_segments, required_sales_share
from run import (
    END, HERE, JAN, MODELS, START, delay_outcome, delay_profiles, delay_tables,
    fund_tables, funding_inputs, load_tables,
)

ROOT = HERE.parents[4]


class R55Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.snapshots, cls.releases = funding_inputs(load_tables(ROOT))
        cls.jan = tuple(cls.snapshots[m, JAN] for m in MODELS)
        cls.feb = tuple(cls.snapshots[m, END] for m in MODELS)

    def test_fee_bridge_for_cash_reserve_and_nav(self):
        funds, next_pack, coeffs = fund_tables(self.snapshots, self.releases)
        self.assertEqual((len(funds), len(next_pack), len(coeffs)), (36, 18, 9))
        january = {(r["model"], r["fee_bp"]): r for r in funds if r["signal"] == JAN}
        end = {(r["model"], r["fee_bp"]): r for r in next_pack}
        self.assertEqual(january["H", 3]["free_micro"], 410_095_847)
        self.assertEqual(january["H", 10]["free_micro"], 340_389_490)
        self.assertEqual(january["H", 50]["prefix_status"], "PRO_FORMA")
        self.assertEqual(january["B", 50]["prefix_status"], "FIXED")
        b = end["B", 10]
        self.assertEqual((b["released_micro"], b["paid_micro"], b["free_micro"]), (52_151_566_230, 93_020_000, 271_825_290))
        self.assertEqual((b["purchase_fee_delta_from_3_micro"], b["released_sales_fee_delta_from_3_micro"],
                          b["reserve_fee_delta_from_3_micro"]), (68_793_319, 36_542_639, 37_481_339))
        self.assertEqual((b["nav_delta_from_3_micro"], b["free_delta_from_3_micro"]), (-105_335_958, -142_817_297))
        self.assertEqual(end["B", 25]["reserve_status"], "SHORT")
        self.assertEqual((end["B", 25]["prefix_status"], end["B", 25]["submission"]), ("FIXED", "STOP"))
        self.assertEqual({case.release_units for case in self.jan}, {0})
        self.assertEqual(self.releases, dict(B="2020-02-06", H="2020-02-06", M="2020-02-06"))

    def test_january_continuous_and_zero_released_sales(self):
        rows = continuous_january(self.jan)
        first = Fraction(419_490_000, 9_958_051)
        last = Fraction(439_970_000, 9_958_051)
        self.assertEqual([(r["fee_bp_lo"], r["fee_bp_hi"]) for r in rows], [(0, first), (first, last), (last, 50)])
        self.assertEqual((rows[1]["binding_book"], rows[1]["payment_share_lo"], rows[1]["payment_share_hi"]), ("H", 0, 1))
        self.assertEqual(rows[2]["status"], "IMPOSSIBLE")
        self.assertFalse(rows[2]["includes_lo"])
        self.assertEqual(required_sales_share(self.jan, 10, 0), (0, "ZERO_FLOOR"))
        self.assertEqual(required_sales_share(self.jan, 50, 1), (None, "H M"))
        mid = (first+last)/2
        self.assertEqual(required_sales_share(self.jan, mid, Fraction(1, 2)), (0, "ZERO_FLOOR"))
        self.assertEqual(required_sales_share(self.jan, mid, Fraction(499, 1000)), (None, "H"))

    def test_exact_february_segments_at_10(self):
        rows = fixed_segments(self.feb, 10)
        left, right = rows
        switch = Fraction(23_385_285_900_843, 54_022_121_327_000)
        self.assertEqual((left["payment_share_lo"], left["payment_share_hi"], left["binding_book"]), (0, switch, "M"))
        self.assertEqual((right["payment_share_lo"], right["payment_share_hi"], right["binding_book"]), (switch, 1, "B"))
        threshold = right["sales_share_lo"]
        self.assertEqual(left["sales_share_hi"], threshold)
        self.assertEqual(self.snapshots["M", END].free(10, switch, threshold), 0)
        self.assertEqual(self.snapshots["B", END].free(10, switch, threshold), 0)
        self.assertGreater(self.snapshots["H", END].free(10, switch, threshold), 0)
        self.assertEqual(required_sales_share(self.feb, 10, 0)[0], Fraction(3_886_894_021, 3_895_771_329))
        self.assertEqual(required_sales_share(self.feb, 10, 1)[0], Fraction(576_441_566, 579_461_847))
        self.assertEqual(fixed_segments(self.feb, 25)[0]["status"], "IMPOSSIBLE")

    def test_february_polygon_frontier_covers_exact_feasible_domain(self):
        regions = continuous_february(self.feb)
        polygons = {
            model: [(r["fee_bp"], r["payment_share"]) for r in regions
                    if r["binding_book"] == model and r["status"] == "FEASIBLE"]
            for model in MODELS
        }
        self.assertFalse(polygons["H"])
        self.assertEqual(tuple(len(polygons[m]) for m in ("B", "M")), (4, 4))
        for row in regions:
            if row["status"] == "FEASIBLE":
                b, x, y = row["fee_bp"], row["payment_share"], row["min_sales_share"]
                self.assertEqual(self.snapshots[row["binding_book"], END].free(b, x, y), 0)
                self.assertTrue(all(c.free(b, x, y) >= 0 for c in self.feb))

        def contains(poly, b, x):
            return bool(poly) and all(
                (p[0]-q[0])*(x-q[1])-(p[1]-q[1])*(b-q[0]) >= 0
                for q, p in zip(poly, (*poly[1:], poly[0]))
            )

        for b in range(51):
            for x in (Fraction(0), Fraction(1, 4), Fraction(1, 2), Fraction(3, 4), Fraction(1)):
                expected = all(c.free(b, x, 1) >= 0 for c in self.feb)
                self.assertEqual(any(contains(poly, b, x) for poly in polygons.values()), expected, (b, x))
        exact = Fraction(475_850_000, 20_402_471)
        self.assertEqual(required_sales_share(self.feb, exact, 1)[0], 1)
        self.assertGreater(required_sales_share(self.feb, exact+Fraction(1, 10**6), 1)[0], 1)

    def test_delay_masks_share_dates_and_deficit_is_strict(self):
        cases = delay_profiles(self.feb)
        self.assertEqual(len(cases), 8)
        self.assertEqual(len(delay_profiles(self.jan)), 2)
        feb3 = next(r for r in cases if r.dates == ("2020-02-03",))
        self.assertEqual(feb3.withheld, (0, 78_720_000, 79_950_000))
        threshold = Fraction(403_310_000, 20_402_471)
        self.assertEqual(delay_outcome(cases, threshold)[1:3], (2, 3))
        status, count, number, item = delay_outcome(cases, 20)
        self.assertEqual((status, count, number, item.dates),
                         ("DELAY_CAN_CAUSE_DEFICIT", 1, 1, ("2020-02-20",)))
        self.assertEqual(tuple(c.free(20)-lost for c, lost in zip(self.feb, item.withheld)),
                         (-4_739_420, 63_337_480, 11_476_160))
        self.assertEqual(delay_outcome(cases, 10)[0], "IMPOSSIBLE")
        self.assertEqual(delay_outcome(cases, 25)[0], "ALREADY_DEFICIT")

    def test_delay_intervals_preserve_endpoint_results(self):
        _, intervals, _ = delay_tables(self.snapshots)
        for signal in (START, JAN, END):
            cases = tuple(self.snapshots[m, signal] for m in MODELS)
            profiles = delay_profiles(cases)
            selected = [r for r in intervals if r["signal"] == signal]
            self.assertEqual(selected[0]["fee_bp_lo"], 0)
            self.assertEqual(selected[-1]["fee_bp_hi"], 50)
            for i, row in enumerate(selected):
                lo, hi = row["fee_bp_lo"], row["fee_bp_hi"]
                if i:
                    self.assertEqual(lo, selected[i-1]["fee_bp_hi"])
                    self.assertFalse(row["includes_lo"])
                for fee in ((lo+hi)/2, hi):
                    actual = delay_outcome(profiles, fee)
                    self.assertEqual(actual[:3], (row["status"], row["min_delay_days"], row["number_minimal_masks"]))

    def test_figure_has_two_labeled_scales_and_is_reproducible(self):
        with TemporaryDirectory() as directory:
            first, second = (Path(directory) / f"{n}.svg" for n in ("first", "second"))
            for path in (first, second):
                write_figure(path, self.jan, self.feb)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            svg = ElementTree.parse(first).getroot()
            text = " ".join(svg.itertext())
            for value in ("31.01", "28.02", "3 б.п.", "10 б.п.", "42,126", "44,182"):
                self.assertIn(value, text)


if __name__ == "__main__":
    unittest.main()
