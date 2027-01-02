from unittest import TestCase
from unittest.mock import patch

from api import costs, feed, study


def example(scheme, ready=None, net=None, drag=None):
    n, copies = feed.SCHEMES[scheme]
    zeros = (0,) * feed.WINDOWS
    books = {name: {"log": zeros, "drag": zeros} for name in feed.BOOKS}
    books["B"] = {"log": net if net is not None else zeros, "drag": drag if drag is not None else zeros}
    return {
        "id": scheme,
        "n": n,
        "copies": copies,
        "sets": feed.design(scheme),
        "books": books,
        "ready": ready if ready is not None else (feed.WIDTH,) * feed.WINDOWS,
    }


class CostsTests(TestCase):
    def test_one_month_without_choice(self):
        omitted = 30
        mixed = tuple(start <= omitted < start + feed.WIDTH for start in range(feed.WINDOWS))
        ready = tuple(feed.WIDTH - int(flag) for flag in mixed)
        net = tuple(-10000 if flag else 300 for flag in mixed)
        drag = tuple(10000 if flag else 0 for flag in mixed)
        records = [example(scheme, ready, net, drag) for scheme in feed.SCHEMES]

        with patch.object(feed, "cases", return_value=records):
            report = study()
        self.assertEqual(set(report), {"cases", "summary", "panel"})
        self.assertEqual(tuple(report["cases"]), ("EVEN", "RUN"))
        self.assertEqual(len(report["panel"]["rows"]), 12)
        self.assertTrue(all(len(row) == len(report["panel"]["columns"]) == 6 for row in report["panel"]["rows"]))

        for scheme, (n, copies) in feed.SCHEMES.items():
            with self.subTest(scheme=scheme):
                case = report["cases"][scheme]
                affected = feed.WIDTH * copies
                self.assertEqual(case["n"], n)
                bm = case["pairs"]["B-M"]
                self.assertEqual(bm["net"], {"negative": affected, "zero": 0, "positive": n - affected})
                self.assertEqual(bm["gross"], {"negative": 0, "zero": 0, "positive": n})
                self.assertEqual(bm["full_ready"]["positive"], n)
                self.assertEqual(bm["cash_rule"]["negative"], affected)
                self.assertEqual((bm["strict_flips"], bm["threshold_flips"], bm["ready_flips"]),
                                 (affected, 0, affected))
                expected = dict.fromkeys(map(str, range(feed.SIZE + 1)), 0)
                expected[str(feed.SIZE - 1)] = affected
                expected[str(feed.SIZE)] = n - affected
                self.assertEqual(case["full_ready_counts"], expected)

    def test_tolerance_is_inclusive_at_zero_and_threshold(self):
        n = feed.SCHEMES["EVEN"][0]
        for center, field in ((0, "strict_flips"), (feed.DELTA, "threshold_flips")):
            with self.subTest(center=center):
                net = (center - feed.TOL - 1,) * feed.WINDOWS
                edge = (2 * feed.TOL + 1,) * feed.WINDOWS
                beyond = (2 * feed.TOL + 2,) * feed.WINDOWS
                self.assertEqual(costs(example("EVEN", net=net, drag=edge))["pairs"]["B-M"][field], 0)
                self.assertEqual(costs(example("EVEN", net=net, drag=beyond))["pairs"]["B-M"][field], n)

    def test_missing_series_keeps_calendar_and_conflict_stops(self):
        c = example("EVEN")
        del c["books"]["B"]["drag"]
        result = costs(c)
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["full_ready_counts"][str(feed.SIZE)], c["n"])
        self.assertEqual(result["pairs"], {})

        first, *rest = c["sets"]
        c["sets"] = ((first[0], first[0], *first[2:]), *rest)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            costs(c)
