"""Проверки реальных условий R115 и точной арифметики на границах"""

from fractions import Fraction as F
import importlib.util
from itertools import combinations
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("astra_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
api = run.load("api")
geo = run.load("geometry")
D, C, S = api.MIXED, api.CASH, api.STOCK
A, B, G = F(215563400, 3217831), F(2975563400, 44417831), F(6900, 103)


class Events(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.groups = run.inputs(ROOT, api)

    def test_exact_unit_terms(self):
        for rows in self.groups.values():
            expected = {r["branch"]: tuple(F(r[k]) if r[k] != "" else None for k in ("cash", "ratio"))
                        for r in rows}
            result = api.alternatives(reversed(rows), 1)
            self.assertEqual(result["pairs"], expected)
            complete = all(None not in v for v in expected.values())
            self.assertIs(result["complete"], complete)
            self.assertIs(result["unique"], complete and len(set(expected.values())) == 1)
            for pair in result["pairs"].values():
                self.assertIsInstance(pair, tuple)
                self.assertTrue(all(x is None or type(x) in (F, int) for x in pair))

    def test_sears_unresolved_branch(self):
        rows = self.groups[api.SEARS]
        result = api.alternatives(rows, 1)
        self.assertEqual(result["pairs"], {api.NO_CHOICE: (50, 0), C: (50, 0), S: (None, None)})
        self.assertFalse(result["complete"])
        self.assertFalse(result["unique"])
        self.assertEqual(result, api.alternatives([dict(r, note="") for r in rows], 1))
        known = run.sears(api, rows, result)
        self.assertEqual(known["shld_per_stock_allocated_unit"], F(1, 2))
        self.assertEqual(known["cash_per_share_equivalence"], 100)

    def test_unocal_complete_not_unique(self):
        result = api.alternatives(self.groups[api.UNOCAL], 1)
        self.assertEqual(result["pairs"], {D: (F(138,5), F(309,500)),
                         C: (F(14877817,500000), F(58582169,10**8)), S: (0, F(103,100))})
        self.assertTrue(result["complete"])
        self.assertFalse(result["unique"])

    def test_retains_labels_for_equal_pairs(self):
        rows = [dict(r, cash="27.60", ratio="0.618") for r in self.groups[api.UNOCAL]]
        result = api.alternatives(rows, 1)
        self.assertTrue(result["unique"])
        self.assertEqual(set(result["pairs"]), {D, C, S})
        self.assertEqual(len(set(result["pairs"].values())), 1)

    def test_missing_branch_including_unknown_one(self):
        for key in (api.SEARS, api.UNOCAL):
            rows = self.groups[key]
            for size in (0, 1, 2):
                for part in combinations(rows, size):
                    with self.assertRaises(ValueError):
                        api.alternatives(list(part), 1)
            for branch in ("ordinary", "", "unexpected"):
                with self.assertRaises(ValueError):
                    api.alternatives([*rows[:-1], dict(rows[-1], branch=branch)], 0)

    def test_conflict_or_duplicate(self):
        rows = self.groups[api.UNOCAL]
        for extra in (rows[0], dict(rows[0], cash="1"), self.groups[api.SEARS][0]):
            with self.assertRaises(ValueError):
                api.alternatives(rows+[extra], 1)
        for edit in (dict(series="GAP"), dict(successor="SHLD"),
                     dict(effective="2005-08-11"), dict(issue="bad"), dict(kind="VENUE")):
            with self.assertRaises(ValueError):
                api.alternatives([dict(rows[0], **edit), *rows[1:]], 1)

    def test_unknown_quantity_and_zero(self):
        for rows in self.groups.values():
            result = api.alternatives(rows, 0)
            self.assertTrue(result["complete"] and result["unique"])
            self.assertEqual(set(result["pairs"].values()), {(0, 0)})
            unknown = api.alternatives(rows, None)
            self.assertFalse(unknown["complete"] or unknown["unique"])
        self.assertEqual(api.alternatives(self.groups[api.UNOCAL], None)["pairs"],
                         {D: (None, None), C: (None, None), S: (0, None)})

    def test_no_special_or_settlement_in_pair(self):
        cmx, = [rows for rows in self.groups.values() if rows[0]["issue"] == "CMX-200703"]
        result = api.alternatives(cmx, 1)
        self.assertEqual(result["pairs"]["ordinary"], (None, F(167, 100)))
        changed = dict(cmx[0], record="", special="999", note="", announced_payment="")
        self.assertEqual(result, api.alternatives([changed], 1))
        unocal = self.groups[api.UNOCAL]
        self.assertEqual(api.alternatives(unocal, 1),
                         api.alternatives([dict(r, announced_payment="", note="") for r in unocal], 1))

    def test_venue_not_conversion(self):
        venues = [rows for rows in self.groups.values() if rows[0]["kind"] == "VENUE"]
        self.assertEqual(len(venues), 3)
        for rows in venues:
            self.assertEqual(api.alternatives(rows, 1)["pairs"]["ordinary"], (None, None))
            with self.assertRaises(ValueError):
                api.alternatives([dict(rows[0], ratio="1")], 1)

    def test_bad_arguments(self):
        rows = self.groups[api.UNOCAL]
        for bad in (-1, True, False, "1", F(1), F(1, 2)):
            with self.assertRaises(ValueError):
                api.alternatives(rows, bad)
        for bad_rows in (None, rows[0], [{}], [None], "bad", [dict(rows[0], event_id="bad")]):
            with self.assertRaises(ValueError):
                api.alternatives(bad_rows, 1)
        for invalid in ("-1", "nan", "1.1.1", " ", None, 1):
            with self.assertRaises(ValueError):
                api.alternatives([dict(rows[0], cash=invalid), *rows[1:]], 1)

    def test_series_and_disk_unknown(self):
        tables, s = run.analyze(ROOT)
        self.assertEqual([(v["events"], v["complete_events"], v["unique_events"])
                          for v in s["series"].values()], [(13, 9, 9), (9, 8, 7)])
        for row in tables["pairs"]:
            if row["shares"] is not None:
                self.assertEqual(row["whole"]+row["remainder"], row["shares"])
                self.assertTrue(0 <= row["remainder"] < 1)
        with TemporaryDirectory() as work:
            folder = Path(work)
            run.main(ROOT, folder)
            payload = json.loads((folder/"summary.json").read_text(encoding="utf-8"))
            self.assertEqual(payload["cmx"]["conversion"], ["UNKNOWN", "167/100"])
            self.assertEqual(payload["sears"]["stock_election_pair"], ["UNKNOWN", "UNKNOWN"])
            self.assertEqual(payload["unocal"]["pairs"][S][0], "0")


class Envelope(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = run.inputs(ROOT, api)[api.UNOCAL]
        cls.pairs = api.alternatives(cls.rows, 1)["pairs"]
        cls.points, cls.parts = geo.boundaries(cls.pairs)

    def test_crossings_and_ties(self):
        self.assertEqual([v["x"] for v in self.points], [A, B, G])
        self.assertEqual([v["tie_at"] for v in self.points], ["MAX", "MIN", "MAX"])
        self.assertEqual([v["spread"] for v in self.points],
                         [F(74,16089155), F(74,222089155), F(37,103000000)])
        self.assertEqual(G-A, F(3700,331436593))
        self.assertTrue(0 < G-B < F(1, 10**6))
        self.assertEqual(geo.order_at(self.pairs, A), [(S,), (D,C)])
        self.assertEqual(geo.order_at(self.pairs, B), [(C,S), (D,)])
        self.assertEqual(geo.order_at(self.pairs, G), [(C,), (D,S)])

    def test_endpoints_and_order(self):
        expected = [(0,A,1,0), (A,A,1,1), (A,B,0,0), (B,B,1,1), (B,G,0,0), (G,G,1,1), (G,"+INF",0,0)]
        self.assertEqual([(r["start"],r["end"],r["include_start"],r["include_end"])
                          for r in self.parts], expected)
        for r, x in zip(self.parts, (A/2, A, (A+B)/2, B, (B+G)/2, G, G+1), strict=True):
            values = {k: cash+shares*x for k,(cash,shares) in self.pairs.items()}
            for field, op in (("lower", min), ("upper", max)):
                names = {k for k, v in values.items() if v == op(values.values())}
                self.assertEqual(set(r[field].split("=")), names)
        self.assertEqual(geo.order_at(self.pairs, 0), [(S,), (D,), (C,)])
        with self.assertRaises(ValueError):
            geo.order_at(self.pairs, -1)

    def test_scale_before_fractional_settlement(self):
        doubled = api.alternatives(self.rows, 2)["pairs"]
        self.assertEqual(doubled, {k: (2*c,2*r) for k,(c,r) in self.pairs.items()})
        self.assertEqual(doubled[D][1]//1, 1)
        self.assertEqual(doubled[D][1] % 1, F(59,250))
        points, regions = geo.boundaries(doubled)
        self.assertEqual(regions, self.parts)
        for unit, scaled in zip(self.points, points, strict=True):
            self.assertEqual(2*unit["spread"], scaled["spread"])

    def test_joint_extremes(self):
        grid = geo.compatibility(self.pairs)
        self.assertEqual(len(grid), 9)
        self.assertEqual(sum(r["possible"] for r in grid), 3)
        corners = {(r["cash_limit"],r["share_limit"]): r["branches"] for r in grid
                   if "INTERIOR" not in (r["cash_limit"],r["share_limit"])}
        self.assertEqual(corners, {("MIN","MIN"): "IMPOSSIBLE", ("MAX","MAX"): "IMPOSSIBLE",
                                   ("MAX","MIN"): C, ("MIN","MAX"): S})
