import unittest
from collections import Counter
from fractions import Fraction
from pathlib import Path

from cta import parse_header, r87_accepts, select_pair
from examples import BANNER, DATE, LEGACY, MODERN, new_row, old_row, parser_checks
from run import RECEIPTS, headers_table, read_csv, refusals_table, sales_tables
from sale import Sale, Threshold


class SaleTests(unittest.TestCase):
    def test_exact_cent_boundary(self):
        sale = Sale(Fraction(10_000), Fraction(10_000), Fraction("1.0297"))
        self.assertEqual(sale.threshold(), Threshold("OK", Fraction("0.01"), 100, 101))
        self.assertEqual(sale.change(Fraction("0.01")), 0)
        self.assertEqual(sale.change(Fraction("0.0101")), Fraction("-0.9997"))

    def test_equality_allows_zero_cent(self):
        sale = Sale(Fraction(10_000), Fraction(10_000), Fraction("0.03"))
        self.assertEqual(sale.threshold(), Threshold("EQUAL", Fraction(0), 0, 1))
        self.assertEqual(sale.change(), 0)

    def test_loss_and_unknown_are_distinct(self):
        loss = Sale(Fraction(10_000), Fraction(10_000), Fraction(0))
        unknown = Sale(Fraction(10_000), Fraction(10_000), None)
        self.assertEqual(loss.change(), -3)
        self.assertEqual(loss.threshold(), Threshold("LOSS_AT_ZERO"))
        self.assertIsNone(unknown.change())
        self.assertEqual(unknown.threshold(), Threshold("UNKNOWN"))

    def test_keep_only_positive_prices(self):
        sale = Sale(Fraction(100), Fraction(100), Fraction(1))
        self.assertEqual(sale.threshold(), Threshold("ALL_POSITIVE_PRICES", last_cent=99))
        change = sale.change(Fraction("0.99"))
        self.assertTrue(change is not None and change > 0)
        with self.assertRaises(ValueError):
            sale.change(Fraction(1))
        with self.assertRaises(ValueError):
            Sale(Fraction(100), Fraction(0), Fraction(1))


class HeaderTests(unittest.TestCase):
    def test_all_synthetic_exercises(self):
        rows = parser_checks()
        self.assertEqual(len(rows), 14)
        statuses = {row["case"]: (row["status"], row["reason"]) for row in rows}
        self.assertEqual(statuses["wrong_date"], ("STOP", "HEADER_DATE"))
        self.assertEqual(statuses["numeric_sequence"], ("OK", ""))
        self.assertEqual(statuses["mismatched_suffix"], ("UNKNOWN", "SUFFIX"))
        self.assertEqual(statuses["carried_close"], ("UNKNOWN", "CARRIED_CLOSE"))
        self.assertEqual(statuses["short_row"], ("STOP", "ROW_WIDTH"))
        self.assertEqual(statuses["long_row"], ("STOP", "ROW_WIDTH"))

    def test_date_locale_and_duplicate_date(self):
        with_comma = "Wed Jan 2, 20:47:54.009 EST 2019 prod"
        self.assertEqual(parse_header(DATE, with_comma, LEGACY).status, "OK")
        self.assertFalse(r87_accepts(DATE, BANNER + " Jan 2 2019", LEGACY))
        self.assertEqual(parse_header(DATE, "Wed Feb 30 2019 prod", LEGACY).reason, "HEADER_DATE")
        self.assertEqual(parse_header(DATE, BANNER, LEGACY + ",Имя").reason, "HEADER_NOT_ASCII")

    def test_names_and_not_positions(self):
        header = parse_header(DATE, BANNER, ",".join(reversed(MODERN.split(","))))
        cons = ",".join(reversed(new_row("ConsEOD").split(",")))
        part = ",".join(reversed(new_row("PartEOD").split(",")))
        self.assertEqual(select_pair(header, "SYN", [cons, part]).status, "OK")

    def test_time_and_line_are_used(self):
        header = parse_header(DATE, BANNER, LEGACY)
        cons = old_row("Con_EOD", clock="_16:15:12.090", seq="_99.1", price="115")
        latest = old_row("Con_EOD", clock="_16:15:12.1", seq="_1.1")
        prior_line = old_row("Con_EOD", clock="_16:15:12.100", seq="_1.1", price="110")
        result = select_pair(header, "SYN", [cons, prior_line, latest, old_row("Part_EOD")])
        self.assertEqual((result.status, result.cons_line, result.part_line, result.price_usd),
                         ("OK", 5, 6, 100))

    def test_late_primary_and_competing_participant(self):
        header = parse_header(DATE, BANNER, MODERN)
        cons, part = new_row("ConsEOD"), new_row("PartEOD", volume="100")
        competitor = new_row("PartEOD", party="Q", price="110", seq="_20.2")
        self.assertEqual(select_pair(header, "SYN", [cons, part, competitor]).part_line, 4)
        later = new_row("ConsEOD", primary="Q", seq="_20.2")
        result = select_pair(header, "SYN", [cons, part, later])
        self.assertEqual((result.status, result.reason, result.cons_line), ("UNKNOWN", "PRIMARY", 5))

    def test_volume_prices_and_missing_stream(self):
        header = parse_header(DATE, BANNER, LEGACY)
        cons = old_row("Con_EOD")
        fractional = select_pair(header, "SYN", [cons, old_row("Part_EOD", volume="389.5")])
        self.assertEqual(fractional.status, "OK")
        for reason, part in (
            ("PRICE", old_row("Part_EOD", price="0")),
            ("PRICE", old_row("Part_EOD", price="99.99")),
            ("VOLUME", old_row("Part_EOD", volume="")),
            ("VOLUME", old_row("Part_EOD", volume="0")),
            ("VOLUME", old_row("Part_EOD", volume="391")),
            ("MISSING_STREAM", old_row("Part_EOD", party="Q")),
        ):
            with self.subTest(reason=reason, row=part):
                result = select_pair(header, "SYN", [cons, part])
                self.assertEqual((result.status, result.reason), ("UNKNOWN", reason))

    def test_bad_version_stops(self):
        header = parse_header(DATE, BANNER, MODERN)
        result = select_pair(header, "SYN", [new_row("ConsEOD", seq="_20.x"), new_row("PartEOD")])
        self.assertEqual((result.status, result.reason), ("STOP", "ROW_VERSION"))


class ProjectionTests(unittest.TestCase):
    ROOT = Path(__file__).resolve().parents[5]

    def test_header_layouts_and_old_refusals(self):
        headers = headers_table(self.ROOT)
        receipts = read_csv(self.ROOT, RECEIPTS)
        refusals = refusals_table(receipts)
        self.assertEqual(Counter(row["layout"] for row in headers),
                         {"LEGACY": 3, "PILLAR_WITH_TICK": 9, "PILLAR_WITHOUT_TICK": 12})
        self.assertTrue(all(row["r87_accept"] == 1 and row["status"] == "OK" for row in headers))
        self.assertFalse({row["date"] for row in headers} & {row["date"] for row in receipts})
        self.assertEqual(len(refusals), 12)
        self.assertTrue(all((row["status"], row["cause_status"]) == ("STOP", "UNKNOWN")
                            for row in refusals))

    def test_known_boundaries_and_nee(self):
        thresholds, grid = sales_tables(self.ROOT)
        counts = Counter(row["status"] for row in thresholds)
        self.assertEqual(counts, {"OK": 10, "LOSS_AT_ZERO": 7, "UNKNOWN": 3})
        self.assertEqual(sum(bool(row["cta_cents"]) for row in thresholds), 7)
        self.assertEqual(len(grid), 100)
        row = next(item for item in thresholds if item["symbol"] == "NEE" and item["date"] == "2019-05-31")
        self.assertEqual(Fraction(row["change_after_fee_usd"]), Fraction("46.0537"))
        self.assertEqual(Fraction(row["r87_secondary_change_after_fee_usd"]), Fraction("-47.6963"))
        self.assertEqual(Fraction(row["threshold_bp_exact"]), Fraction(460_537 * 10_000, 198_150_537))
        self.assertEqual((row["last_cent"], row["first_bad_cent"]), (46, 47))
        for item in thresholds:
            if item["status"] == "OK":
                self.assertIn(item["sign_at_last_cent"], {"POSITIVE", "ZERO"})
                self.assertEqual(item["sign_at_first_bad_cent"], "NEGATIVE")
            else:
                self.assertEqual((item["last_cent"], item["first_bad_cent"]), (None, None))

    def test_sign_counts_and_exact_basis_point_grid(self):
        _, grid = sales_tables(self.ROOT)
        high = [row for row in grid if row["scenario"] == "BP_100"]
        self.assertEqual(Counter(row["sign"] for row in high), {"POSITIVE": 3, "NEGATIVE": 14, "UNKNOWN": 3})
        self.assertEqual(Counter(row["sign"] for row in high if row["cta_pair"]),
                         {"POSITIVE": 1, "NEGATIVE": 6})
        grid_dte = {row["scenario"]: row for row in grid if row["date"] == "2019-09-13"}
        self.assertEqual(Fraction(grid_dte["BP_010"]["shift_cent"]), Fraction("12.843"))
        self.assertEqual(Fraction(grid_dte["BP_010"]["change_after_fee_usd"]), Fraction("-2.1920471"))
        self.assertEqual(Fraction(grid_dte["BP_000"]["change_after_fee_usd"])
                         - Fraction(grid_dte["CENT_1"]["change_after_fee_usd"]), Fraction("0.9997"))


if __name__ == "__main__":
    unittest.main()
