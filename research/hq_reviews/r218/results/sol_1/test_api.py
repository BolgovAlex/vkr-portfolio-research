"""Авторские проверки равных средних, полосы и смены длины на синтетике"""

from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r218 import feed
from r218.results.sol_1.api import growth


def _case(name, logs, turns=None):
    n, copies = feed.SCHEMES[name]
    return dict(
        id=name, n=n, copies=copies, sets=feed.design(name),
        books={
            book: dict(
                log=logs if book == "H" else [0] * feed.WINDOWS,
                turn=turns if book == "H" and turns is not None else [0] * feed.WINDOWS,
            )
            for book in feed.BOOKS
        },
    )


class TestGrowth(unittest.TestCase):
    def test_equal_coverage_does_not_transfer_every_set_from_22(self):
        scale = 10**9
        months = [50] * 12 + [-1] * 258
        logs = [sum(months[i:i + 12]) * scale for i in range(feed.WINDOWS)]

        # Любой набор из 22 окон оставит хотя бы шесть положительных переходов
        minimum_22 = 6 * 50 - 258
        self.assertGreater(minimum_22, 0)
        self.assertEqual(sum(logs[i] for i in range(6, feed.WINDOWS, 12)), minimum_22 * scale)

        for name, n in (("EVEN", 37), ("RUN", 259)):
            row = growth(_case(name, logs))["pairs"]["H-M"]
            self.assertEqual(sum(row["net"].values()), n)
            self.assertGreater(row["net"]["negative"], 0)
            self.assertGreater(row["net"]["positive"], 0)
            self.assertEqual(row["mean_sign"], 1)
            self.assertEqual(row["mean_threshold_sign"], -1)
        self.assertEqual(sum(logs), 870 * scale)

    def test_band_edges_and_joint_condition(self):
        for offset in (0, feed.TOL, feed.TOL + 1):
            for name, n in (("EVEN", 37), ("RUN", 259)):
                c = _case(name, [feed.DELTA + offset] * feed.WINDOWS,
                          [feed.LIMIT - offset] * feed.WINDOWS)
                hm = growth(c)["pairs"]["H-M"]
                inside = offset <= feed.TOL
                self.assertEqual(hm["joint"], 0 if inside else n)
                self.assertEqual(hm["boundary"], n if inside else 0)
                self.assertEqual(hm["growth"]["zero"], n if inside else 0)
                self.assertEqual(hm["turn"]["zero"], n if inside else 0)
                self.assertEqual(hm["mean_threshold_sign"], 0 if inside else 1)

    def test_missing_book_keeps_other_comparisons(self):
        c = _case("EVEN", [0] * feed.WINDOWS)
        del c["books"]["E"]
        result = growth(c)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["pairs"]["H-E"]["status"], "UNKNOWN")
        self.assertEqual(result["pairs"]["H-M"]["net"]["zero"], 37)


if __name__ == "__main__":
    unittest.main()
