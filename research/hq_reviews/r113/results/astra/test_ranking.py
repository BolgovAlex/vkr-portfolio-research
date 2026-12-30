"""Проверки ранжирования и арифметики по выданным данным без обучения"""

from collections import defaultdict
from fractions import Fraction
import importlib.util
from itertools import groupby
from pathlib import Path
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
spec = importlib.util.spec_from_file_location("astra_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run.py")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
ranking = run.load("ranking")


class OnlySignal(dict):
    def __getitem__(self, field):
        if field not in ("step", "key", "h_sum", "b"):
            raise AssertionError(field)
        return super().__getitem__(field)


def fixture():
    return [dict(step="72", key=f"T{i:03}", h_sum="1", b="1/1") for i in reversed(range(500))]


class RankTests(unittest.TestCase):
    def test_ties_and_precision(self):
        rows = fixture()
        unit = 10**40
        rows[0]["h_sum"] = "2"
        rows[1]["b"] = f"{unit+1}/{unit}"
        rows[2]["b"] = "2/2"
        self.assertEqual(float(Fraction(rows[1]["b"])), 1.0)
        first_seven = [f"T{i:03}" for i in range(7)]
        expected = (["T499", *first_seven], ["T498", *first_seven])
        self.assertEqual(ranking.top(rows), expected)
        self.assertEqual(ranking.top(rows[::-1]), expected)
        self.assertEqual(rows[0]["key"], "T499")

    def test_forbidden_fields(self):
        rows = fixture()
        a = ranking.top(rows)
        changed = [OnlySignal(**v, close=str(j), y="missing", in_h="1", in_b="0", mark="-1")
                   for j, v in enumerate(rows)]
        self.assertEqual(ranking.top(changed), a)
        self.assertEqual(ranking.top([dict(v, close="1000000", in_h="0", in_b="1", y="9999")
                                      for v in rows]), a)

    def test_negative_scores(self):
        rows = fixture()
        for i, row in enumerate(rows):
            row.update(h_sum=str(-i), b=f"{i-501}/100")
        h, b = ranking.top(rows)
        self.assertEqual(h, [f"T{i:03}" for i in range(499, 491, -1)])
        self.assertEqual(b, [f"T{i:03}" for i in range(8)])

    def test_bad_structure(self):
        rows = fixture()
        for candidate in (None, {}, tuple(rows), rows[1:], rows+[rows[0]],
                          rows[:-1]+[rows[0]], [{}]+rows[1:]):
            with self.assertRaises(ValueError):
                ranking.top(candidate)
        for key, v in (("step", "73"), ("key", "T600"), ("key", "A002"), ("key", "T07"),
                       ("b", "1/0"), ("b", "NaN"), ("b", ""), ("b", 1.0),
                       ("h_sum", "1.5"), ("step", "??")):
            with self.assertRaises(ValueError):
                ranking.top([dict(rows[0], **{key: v})]+rows[1:])

    def test_leaves_include_equal_and_repeat(self):
        trees = [dict(round=str(j), start="1/3", lag="3", cut="100", left="15000",
                      a="2/5", b="-2/5") for j in range(1, 5)]
        rows = [dict(key=k, h_sum="7", x3=x) for k, x in (("L", "100"), ("R", "101"))]
        d, h, levels, leaves = run.reconstruct(rows, trees)
        self.assertEqual(Fraction(h["R"], d), Fraction(7, 60))
        for j, values in enumerate(levels):
            self.assertEqual(Fraction(values["L"], d), Fraction(1, 3)+Fraction(j, 5))
            self.assertEqual(Fraction(values["R"], d), Fraction(1, 3)-Fraction(j, 5))
        self.assertTrue(all(v[-1] == {"L"} for v in leaves))
        trees[-1]["a"] = "1"
        with self.assertRaises(ValueError):
            run.reconstruct(rows, trees)

    def test_negative_floor_and_missing(self):
        row = dict(key="T000", in_h="1", in_b="0", mark="3", close="2", y="-3334")
        self.assertEqual(run.outcomes([row], {"T000"}, set()), {"T000": -3334})
        for v in ("-3333", "0", ""):
            with self.assertRaises(ValueError):
                run.outcomes([dict(row, y=v)], {"T000"}, set())


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.info = run.analyze(ROOT)
        cls.folder = ROOT/run.REVIEW/"shared"

    def test_shapes_and_flags(self):
        self.assertEqual(self.info["rows"], 264000)
        self.assertEqual(self.info["trees"], 2112)
        self.assertEqual(len(self.tables["forecast"]), 1056)
        self.assertEqual(len(self.tables["ranks"]), 3168)
        self.assertEqual(len(self.tables["components"]), 8400)
        self.assertEqual(list(self.tables["forecast"][0]), "step model n mae mse selected_mean overlap".split())
        self.assertEqual(self.info["models"]["B"]["ties"], 503)
        self.assertEqual(self.info["models"]["H"]["ties"], 0)
        self.assertEqual(self.info["mse_reversals"], 139)
        self.assertEqual(self.info["overlap_histogram"], {0: 490, 1: 31, 2: 4, 3: 3})

    def test_direct_fractions(self):
        signals = {72, 98, 356, 430, 599}
        fits = defaultdict(list)
        for row in run.read(self.folder, "fit"):
            fits[int(row["step"])].append(row)
        for t, group in groupby(run.read(self.folder, "predict"), lambda v: int(v["step"])):
            if t not in signals:
                continue
            rows = list(group)
            for row in rows:
                prediction = Fraction(fits[t][0]["start"])
                for tree in fits[t]:
                    leaf = "a" if int(row["x"+tree["lag"]]) <= int(tree["cut"]) else "b"
                    prediction += Fraction(tree[leaf])/2
                self.assertEqual(prediction, Fraction(row["b"]))
            for model in run.MODELS:
                def score(v):
                    return Fraction(v["b"]) if model == "B" else Fraction(int(v["h_sum"]), 60)
                chosen = sorted(rows, key=lambda v: (-score(v), v["key"]))[:8]
                expected = next(v for v in self.tables["forecast"] if v["step"] == t and v["model"] == model)
                self.assertEqual(expected["selected_mean"], Fraction(sum(int(v["y"]) for v in chosen), 8))
                for scope, label in (("ALL", ""), ("H8", "in_h"), ("B8", "in_b")):
                    diff = [abs(score(v)-int(v["y"])) for v in rows if not label or v[label] == "1"]
                    line = next(r for r in self.tables["errors"] if r["step"] == t and r["scope"] == scope)
                    self.assertEqual(line["mae_"+model.lower()], sum(diff)/len(diff))
                    self.assertEqual(line["mse_"+model.lower()], sum(d*d for d in diff)/len(diff))

    def test_replacements_and_keys(self):
        by_step = defaultdict(list)
        for item in self.tables["components"]:
            by_step[item["step"]].append(item)
        for v, c in zip(self.tables["selection"], self.tables["boundary"], strict=True):
            keys = by_step[v["step"]]
            self.assertEqual(len(keys), 16-v["overlap"])
            self.assertEqual(sum(r["gap_contribution"] for r in keys), v["diff"])
            self.assertEqual(v["diff"], Fraction(v["b_only_sum"]-v["h_only_sum"], 8))
            self.assertEqual(v["diff"], c["score_groups_term"]+c["B_key_term"]-c["H_key_term"])
            self.assertEqual(c["H_key_term"], 0)
        self.assertEqual(self.info["opposite_key_term"], 37)
        self.assertEqual(self.info["overlap"], 48)

    def test_stage_changes(self):
        self.assertEqual(self.info["fourth_flips"]["mean_y"], [356, 430])
        self.assertEqual(len(self.info["fourth_flips"]["mae"]), 124)
        self.assertEqual(self.info["fourth_flips"]["mse"], [])
        self.assertEqual(self.info["stages"][4]["sets_changed"], 36)
        self.assertEqual(self.info["fourth_mse_down_y_down"], 15)
        ranks = {(v["step"], v["model"]): set(v["keys"].split()) for v in self.tables["ranks"]}
        for row in self.tables["stages"]:
            t, j = row["step"], row["round"]
            if j:
                self.assertEqual(len(ranks[t, f"B{j}"] ^ ranks[t, f"B{j-1}"]), 2*row["replacements"])
            else:
                self.assertIsNone(row["replacements"])
        for v in self.tables["leaves"]:
            if v["n"] == 0:
                self.assertIsNone(v["mean_y"])
                self.assertEqual(v["reason"], "NO_CURRENT_KEYS")
                self.assertEqual(v["delta_sse"], 0)

    def test_shared_features(self):
        for scope, count in (("ALL", 264000), ("H8", 4224), ("B8", 4224)):
            rows = [v for v in self.tables["regimes"] if v["scope"] == scope]
            self.assertEqual(sum(x["n"] for x in rows), count)
            self.assertTrue(all(x["negative"] == 0 for x in rows if x["x9_le_0"] or x["x3_gt_500"]))
        self.assertEqual(self.info["models"]["H"]["negative"], 124)
        self.assertEqual(self.info["models"]["B"]["negative"], 0)

    def test_blocks_are_not_restarted(self):
        rows = self.tables["blocks"]
        self.assertEqual(len(rows), 44)
        for m in run.MODELS:
            source = [x for x in run.read(self.folder, "ledger") if x["model"] == m]
            previous = 100000 * 10**6
            for i, block in enumerate(rows):
                subset = source[12*i:12*i+12]
                self.assertEqual(previous, block[m+"_start"])
                previous = int(subset[-1]["nav_after"])
                self.assertEqual(previous, block[m+"_end"])
                self.assertEqual(1-block[m+"_loss"], Fraction(previous, block[m+"_start"]))
                self.assertEqual(block[m+"_turnover"],
                                 Fraction(sum(int(x["gross"]) for x in subset)*12,
                                          sum(int(x["nav"]) for x in subset)))
        self.assertEqual(self.info["block_counts"]["opposite_growth"], 4)
        self.assertEqual(self.info["block_counts"]["opposite_change"], 7)
