import json
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r133 import feed
from r133.results.astra import api, coverage


def example() -> tuple[dict, dict, list]:
    job = dict(day="1996-12-31", end="1997-01-31", ready=True, size=8, good=36, common=36,
               keys=tuple(f"MOCK{i}" for i in range(8)),
               dates=["1991-12-31"] + [api.ym(api.month("1996-12-31")-i)+"-15"
                                       for i in range(35, 1, -1)] + ["1996-11-29"],
               features=[[.01, .1, 0., .1] for _ in range(8)],
               history=[[(k-1)/100 for k in range(8)] for _ in range(36)])
    a = 1/(1+.8*.0003)
    orders = {book: dict(x=[.1*a]*8, fee=1-a, prior="STRICT") for book in feed.BOOKS}
    nodes = [[(i-1)/100]*9 for i in range(8)]
    return job, orders, nodes


def denied(size=6, good=30, common=39) -> tuple[dict, dict, None]:
    job = dict(day="1997-01-31", end="1997-02-28", size=size, common=common, good=good,
               ready=False, keys=(), dates=(), history=(), features=())
    return job, {book:dict(x=(), prior="STRICT") for book in feed.BOOKS}, None


class DescribeTests(unittest.TestCase):
    def test_equal_knots_and_nominal_limits(self):
        job, orders, nodes = example()
        for book in feed.BOOKS:
            result = api.describe(job, orders[book], nodes, book)
            json.dumps(result, allow_nan=False)
            pub, local = result["public"], result["private"]
            self.assertEqual(set(pub), {"ready", "size", "good", "common", "eligible",
                                        "positive", "method", "reason"})
            self.assertEqual(pub["positive"], 8)
            self.assertNotIn("MOCK", json.dumps(pub))
            self.assertEqual(local["window"]["first_start_month"], "1991-11")
            self.assertEqual(local["window"]["last_end_month"], "1996-11")
            self.assertEqual(len(local["items"]), 8)
            if book == "E":
                self.assertEqual(local["forecast"]["source"], "NONE")
            else:
                self.assertEqual(local["items"][3]["scenarios"], [.02]*36)
                self.assertEqual(local["items"][3]["raw_nodes"], [.02]*9)

    def test_direct_boundary(self):
        job, orders, nodes = example()
        self.assertTrue(api.describe(job, orders["H"], nodes, "H")["public"]["ready"])
        for index, day in ((0,"1991-11-29"),(-1,job["day"]),(-1,"1997-01-31"),(1,job["dates"][0])):
            wrong = deepcopy(job)
            wrong["dates"][index] = day
            with self.assertRaisesRegex(ValueError, "PAST_WINDOW"):
                api.describe(wrong, orders["B"], nodes, "B")

    def test_b_only_changes_b(self):
        job, orders, nodes = example()
        ref = {b:api.describe(job, orders[b], nodes, b) for b in feed.BOOKS}
        nodes[0] = [.4, .25, .20, .1, .0, -.1, -.2, -.25, -.4]
        for b in feed.BOOKS:
            result = api.describe(job, orders[b], nodes, b)
            if b != "B":
                self.assertEqual(result, ref[b])
            else:
                self.assertEqual(result["private"]["items"][0]["raw_nodes"], nodes[0])
                self.assertEqual(result["private"]["items"][0]["scenarios"], [0.]*36)
                self.assertNotEqual(result, ref[b])
                self.assertEqual(result["public"], ref[b]["public"])

    def test_no_matrix_without_admission(self):
        with patch.object(feed, "historical", side_effect=AssertionError), patch.object(
                feed, "scenarios", side_effect=AssertionError):
            for size, good, common, cause in ((0,36,0,"J16_ONLY"), (8,35,36,"B_ONLY"),
                                             (8,36,35,"J16_ONLY"), (7,35,0,"BOTH")):
                job, orders, _ = denied(size,good,common)
                for key in ("dates","history","features"):
                    del job[key]
                public, detail = coverage.inspect_day(job, orders, object(), feed.BOOKS)
                self.assertEqual(detail["reason"], cause)
                self.assertEqual(sum(r["positive"] for r in public), 0)
                why = api.describe(job, orders["B"], None, "B")["public"]["reason"]
                self.assertEqual("для B" in why, good < 36)
                self.assertEqual("общих месяцев" in why, size > 0 and common < 36)

    def test_order_and_strict_positivity(self):
        job, orders, nodes = example()
        orders["B"]["x"] = [0.,1e-30]+[0.]*6
        res = api.describe(job, orders["B"], nodes, "B")
        self.assertEqual(res["public"]["positive"], 1)
        self.assertEqual([r["key"] for r in res["private"]["items"]], list(job["keys"]))
        self.assertEqual(res["private"]["items"][1]["x"], 1e-30)

    def test_signal_isolation(self):
        job, orders, nodes = example()
        previous = deepcopy((job, orders, nodes))
        later = deepcopy(previous)
        with patch.object(feed, "outcomes", side_effect=AssertionError), patch.object(
                feed, "actual", side_effect=AssertionError):
            before = api.describe(job, orders["B"], nodes, "B")
            self.assertEqual((job, orders, nodes), previous)
            later[0].update(day="1997-01-31", end="1997-02-28")
            later[0]["dates"][0] = "1992-01-31"
            later[0]["history"][2][0] = .8
            later[2][1][5] = .71
            api.describe(later[0], later[1]["B"], later[2], "B")
            job.pop("end")
            after = api.describe(job, orders["B"], nodes, "B")
            self.assertEqual(before, after)
            nodes[0][0] = 100
            job["features"][0][0] = 2
            self.assertEqual(before["private"]["items"][0]["raw_nodes"][0], -.01)
            self.assertEqual(before["private"]["items"][0]["inputs_b"]["momentum_21"], .01)

    def test_bad_packet_is_not_cash(self):
        job, orders, nodes = example()
        nodes[0][0] = float("nan")
        with self.assertRaises(ValueError):
            api.describe(job, orders["B"], nodes, "B")
        job["ready"] = False
        with self.assertRaisesRegex(ValueError, "ADMISSION"):
            api.describe(job, orders["B"], nodes, "B")

    def test_distinct_year_and_reasons(self):
        active = coverage.inspect_day(*example(), feed.BOOKS)[1]
        rows = [coverage.inspect_day(*x, feed.BOOKS)[1]
                for x in (denied(), denied(8,30), denied(7,36))]
        group = [active, rows[0], rows[1], active, rows[2]]
        self.assertEqual([r["months"] for r in coverage.runs(group)], [2,1])
        self.assertEqual(len(list(coverage.runs(group, True))), 3)
        year, = coverage.years(group)
        self.assertEqual(year["year"], 1997)
        self.assertEqual(year["first_ready"], "1996-12-31")
        self.assertEqual(year["feature_lookback_ym"], "1990-11")
        self.assertEqual((year["both"], year["b_only"], year["j16_only"]), (1,1,1))
        empty, = coverage.years(rows)
        self.assertIsNone(empty["common_min"])
        self.assertEqual(empty["first_ready"], "NONE")
