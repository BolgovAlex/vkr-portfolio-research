"""Авторские проверки на фиксированных искусственных состояниях"""

import copy
import json
import math
import sys
import unittest
from decimal import Decimal, localcontext
from fractions import Fraction as Q
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import analyze
from run import LEVEL, examples, levels, row


def field(answer, obj, metric):
    return next(r for r in answer["rows"] if (r["object"], r["metric"]) == (obj, metric))


def bound(answer, obj, metric):
    r = field(answer, obj, metric)
    return r["lo"], r["hi"], r["lo_closed"], r["hi_closed"]


def fixed(loss, alpha=LEVEL):
    rows = [row(k, w, loss[k], 0) for k, w in zip("ABC", ("1/9", "4/9", "4/9"))]
    return analyze(rows, alpha)


def empirical(sizes, weights, a):
    """Независимый эталон через равновесные копии и интеграл квантиля"""
    n = math.lcm(*(w.denominator for w in weights.values()))
    ordered = sorted(x for k, x in sizes.items() for _ in range(int(weights[k] * n)))
    integral = sum(x * max(0, Q(j + 1, n) - max(a, Q(j, n)))
                   for j, x in enumerate(ordered))
    return dict(VAR_USD=ordered[math.ceil(a * n) - 1], ES_USD=integral / (1 - a),
                P10=Q(sum(x > 10_000 for x in ordered), n),
                P25=Q(sum(x > 25_000 for x in ordered), n))


class Contract(unittest.TestCase):
    def test_bad_rows(self):
        rows = examples()["frequency"]["rows"]
        for patch in ({"x_low": None}, {"x_high": None}, {"y_low": None},
                      {"y_high": None}, {"x_low": 0}, {"x_low": -1},
                      {"y_high": 1}, {"x_low": True}, {"x_low": 1.0},
                      {"weight": "1/0"}, {"weight": "0"}, {"weight": "1/8"},
                      {"weight": "-1/9"}, {"weight": 1/9}, {"scenario": "B"},
                      {"scenario": " "}, {"scenario": 42}):
            ans = analyze([rows[0] | patch, *rows[1:]], LEVEL)
            self.assertEqual(ans["status"], "STOP", patch)
            first = "rows[1]" if patch.get("scenario") == "B" else "rows[0]"
            self.assertIn("weight" if "weight" in patch else first, ans["issues"][0])
            self.assertEqual(ans["rows"], [])
        for bad in (None, {}, [], [None], [{}], rows[:1], [rows[1], rows[1]]):
            self.assertEqual(analyze(bad, LEVEL)["status"], "STOP")

    def test_level(self):
        rows = examples()["frequency"]["rows"]
        for a in ("1", "-1/2", "0", "11/10", "nan", "0/0", True, 0.95):
            self.assertEqual(analyze(rows, a)["status"], "STOP")
        self.assertEqual(analyze(rows, "0.95"), analyze(rows, LEVEL))

    def test_shape_and_keys(self):
        original = examples()["mixed"]["rows"]
        rows = copy.deepcopy(original)
        ans = analyze(rows, LEVEL)
        self.assertEqual(original, rows)
        self.assertEqual(ans, analyze(rows[::-1], LEVEL))
        self.assertEqual(ans, json.loads(json.dumps(ans)))
        expected = {(o, m) for o in ("X", "Y", "X_MINUS_Y", "PAIRED")
                    for m in ("VAR_USD", "ES_USD", "P10", "P25", "MEAN_LOG_BP")
                    if (o, m) != ("PAIRED", "MEAN_LOG_BP")}
        self.assertEqual(len(ans["rows"]), 19)
        self.assertEqual({(r["object"], r["metric"]) for r in ans["rows"]}, expected)
        for r in ans["rows"]:
            self.assertEqual(set(r), {"object", "metric", "lo", "hi", "lo_closed", "hi_closed"})
            for end in ("lo", "hi"):
                self.assertIsInstance(r[end], str)
                self.assertIsInstance(r[end + "_closed"], bool)


class Atoms(unittest.TestCase):
    def test_entire_partition(self):
        summary = {}
        for region in levels():
            order = region["order"]
            losses = {k: -5000 + 17_000 * i for i, g in enumerate(order.split("<"))
                      for k in g.split("=")}
            left, right = Q(region["alpha_left"]), Q(region["alpha_right"])
            self.assertEqual(summary.get(order, 0), left)
            self.assertFalse(region["left_closed"])
            self.assertEqual(region["right_closed"], right < 1)
            summary[order] = right
            for a in [(left + right) / 2] + ([right] if right < 1 else []):
                ans = fixed(losses, str(a))
                var = Q(field(ans, "X", "VAR_USD")["lo"])
                es = Q(field(ans, "X", "ES_USD")["lo"])
                self.assertEqual(var, losses[region["var"][0]])
                total = sum(region["c_" + k] * losses[k] for k in "ABC")
                self.assertEqual(es, (total - a * var) / (1 - a))
                p = Q(sum(w for k, w in zip("ABC", (1, 4, 4))
                          if losses[k] == max(losses.values())), 9)
                self.assertEqual(p, region["max_mass"])
                self.assertEqual(var == es, p > 1 - a)
                self.assertEqual(var == es, region["var_equals_es"])
                self.assertEqual(es == max(losses.values()), p >= 1 - a)
        self.assertEqual(len(summary), 13)
        self.assertEqual(set(summary.values()), {1})

    def test_tail_exactly_worst_mass(self):
        ans = fixed(dict(A=30_000, B=26_000, C=0), "8/9")
        self.assertEqual(bound(ans, "X", "VAR_USD"), ("26000", "26000", True, True))
        self.assertEqual(field(ans, "X", "ES_USD")["lo"], "30000")
        self.assertEqual(ans["profiles"]["X_HIGH_Y_LOW"]["tail"]["X"]["fraction_at_var"], "0")
        adjacent = fixed(dict(A=30_000, B=26_000, C=0), "8000000000000000001/9000000000000000000")
        self.assertEqual(field(adjacent, "X", "VAR_USD")["lo"], "30000")

    def test_tied_cutoff(self):
        ans = analyze(examples()["tie"]["rows"], "2/3")
        tail = ans["profiles"]["X_LOW_Y_HIGH"]["tail"]["X"]
        self.assertEqual(tail["fraction_at_var"], "3/5")
        self.assertEqual(tail["selected"], dict(A="1/15", B="4/15", C="0"))
        self.assertEqual(field(ans, "X", "P25")["hi"], "0")
        self.assertEqual(field(ans, "X", "P10")["hi"], "5/9")
        self.assertEqual(ans["mass"]["X"]["unknown"], "0")

    def test_threshold_one_micro(self):
        x = row("A", "1", 10_000, 25_000)
        x["x_low"] -= 1
        x["y_low"] -= 1
        ans = analyze([x], LEVEL)
        self.assertEqual(bound(ans, "X", "P10"), ("0", "1", True, True))
        self.assertEqual(bound(ans, "Y", "P25"), ("0", "1", True, True))
        self.assertEqual(field(ans, "X", "ES_USD")["hi"], "10000000001/1000000")

    def test_pairing_changes_sign(self):
        rows = examples()["pairing"]["rows"]
        r = analyze(rows, LEVEL)
        self.assertEqual(field(r, "X_MINUS_Y", "ES_USD")["lo"], "-10000")
        self.assertEqual(field(r, "PAIRED", "ES_USD")["lo"], "20000")
        self.assertEqual(field(r, "X_MINUS_Y", "P10")["lo"], "-1/3")
        self.assertEqual(field(r, "PAIRED", "P10")["lo"], "1/9")
        # Одинаковые маргинальные потери при разном соответствии ключей
        same = analyze([row("A", "1/2", 12_000, 12_000), row("B", "1/2", 0, 0)], LEVEL)
        crossed = analyze([row("A", "1/2", 12_000, 0), row("B", "1/2", 0, 12_000)], LEVEL)
        self.assertEqual(same["rows"][:15], crossed["rows"][:15])
        self.assertNotEqual(field(same, "PAIRED", "ES_USD"), field(crossed, "PAIRED", "ES_USD"))


class Uncertainty(unittest.TestCase):
    def test_equal_and_unequal_unknown_mass(self):
        for case, var, low, high in [
            ("1_40", ("0", "0", True, True), "0", "50000"),
            ("1_20", ("0", "0", True, True), "0", "100000"),
            ("1_10", ("0", "100000", True, False), "0", "100000"),
            ("19_20", ("-INF", "100000", False, False), "0", "100000"),
            ("39_40", ("-INF", "100000", False, False), "-INF", "100000")]:
            ans = analyze(examples()["missing_" + case]["rows"], LEVEL)
            self.assertEqual(bound(ans, "X", "VAR_USD"), var)
            self.assertEqual(bound(ans, "X", "ES_USD"), (low, high, low == "0", False))
            self.assertEqual(bound(ans, "X", "MEAN_LOG_BP"), ("-INF", "+INF", False, False))
            self.assertEqual(ans["mass"]["X"]["unknown"], case.replace("_", "/"))
            self.assertEqual(ans["mass"]["Y"]["unknown"], "0")

    def test_two_unknowns_and_union(self):
        ans = analyze(examples()["both_missing"]["rows"], LEVEL)
        for obj in ("PAIRED", "X_MINUS_Y"):
            self.assertEqual(ans["mass"][obj]["unknown"], "1")
            self.assertEqual(bound(ans, obj, "VAR_USD"), ("-INF", "+INF", False, False))
        self.assertEqual(bound(ans, "PAIRED", "P10"), ("0", "1", True, True))
        self.assertEqual(bound(ans, "X_MINUS_Y", "P10"), ("-1", "1", True, True))
        mix = analyze(examples()["mixed"]["rows"], LEVEL)
        self.assertEqual(mix["mass"]["PAIRED"], dict(known="9/10", interval="1/20",
                                                    unrestricted="1/20", unknown="1/10"))
        self.assertEqual(bound(mix, "X_MINUS_Y", "ES_USD"), ("-45000", "62500", False, False))
        self.assertEqual(bound(mix, "PAIRED", "ES_USD"), ("10000", "+INF", True, False))

    def test_strict_at_open_limit(self):
        # 25 000 - NAV_X строго меньше порога, 25 000 лишь предел
        ans = analyze([row("A", "1", None, 75_000)], LEVEL)
        self.assertEqual(bound(ans, "PAIRED", "P25"), ("0", "0", True, True))
        self.assertEqual(bound(ans, "PAIRED", "VAR_USD"), ("-INF", "25000", False, False))
        # У Y нет потолка капитала, но его потеря строго меньше 100 000 USD
        ans = analyze([row("A", "1", 0, None)], LEVEL)
        self.assertEqual(bound(ans, "X_MINUS_Y", "VAR_USD"), ("-100000", "+INF", False, False))

    def test_status_uses_identification(self):
        ans = analyze(examples()["missing_1_20"]["rows"], LEVEL)
        flags = {(r["object"], r["metric"]): r["exact_status"] for r in ans["details"]}
        self.assertEqual(flags["X", "VAR_USD"], "OK")
        self.assertEqual(flags["X", "ES_USD"], "UNKNOWN")
        self.assertTrue(all(r["bounds_status"] == "OK" for r in ans["details"]))
        # Малый вес меняет точное среднее, но для печати оба конца округлятся до нуля
        w = Q(1, 10**50)
        ans = analyze([row("A", str(w), (0, 1), 0), row("B", str(1-w), 0, 0)], LEVEL)
        growth = next(r for r in ans["details"] if r["object"] == "X" and r["metric"] == "MEAN_LOG_BP")
        self.assertEqual(growth["exact_status"], "UNKNOWN")

    def test_large_money_and_positive_minimum(self):
        record = row("A", "1", 0, 0)
        record.update(x_low=1, x_high=1, y_low=10**36, y_high=10**36)
        ans = analyze([record], "99/100")
        self.assertEqual(field(ans, "X", "VAR_USD")["hi"], "99999999999/1000000")
        self.assertEqual(Q(field(ans, "PAIRED", "ES_USD")["lo"]), Q(10**36 - 1, 10**6))
        self.assertTrue(all(r["exact_status"] == "OK" for r in ans["details"]))


def log_check(nav, weights):
    with localcontext() as ctx:
        ctx.prec = 100
        return Q(sum(Decimal(weights[k].numerator * 10_000) / weights[k].denominator *
                     (Decimal(v.numerator) / v.denominator / 100_000).ln()
                     for k, v in nav.items()))


class Witnesses(unittest.TestCase):
    def test_analytic_profiles(self):
        for case, spec in examples().items():
            for a in spec["levels"]:
                ans = analyze(spec["rows"], a)
                for name, profile in ans["profiles"].items():
                    with self.subTest(case=case, alpha=a, profile=name):
                        self.check_fill(ans, profile, name, spec["rows"], Q(a))

    def check_fill(self, ans, profile, name, rows, a):
        fill, t = profile["fill"], profile["t"]
        w = {r["scenario"]: Q(r["weight"]) for r in rows}
        self.assertEqual(w, {k: Q(v["weight"]) for k, v in fill.items()})
        x = {k: Q(v["x_usd"]) for k, v in fill.items()}
        y = {k: Q(v["y_usd"]) for k, v in fill.items()}
        for r in rows:
            for tag, nav in (("x", x), ("y", y)):
                amount = nav[r["scenario"]] * 10**6
                self.assertGreater(amount, 0)
                if r[tag + "_low"] is not None:
                    self.assertLessEqual(r[tag + "_low"], amount)
                    self.assertLessEqual(amount, r[tag + "_high"])
        loss = dict(X={k: 100_000-x[k] for k in w}, Y={k: 100_000-y[k] for k in w},
                    PAIRED={k: y[k]-x[k] for k in w})
        ref = {o: empirical(z, w, a) for o, z in loss.items()}
        ref["X_MINUS_Y"] = {m: v-ref["Y"][m] for m, v in ref["X"].items()}
        gx, gy = log_check(x, w), log_check(y, w)
        logs = dict(X=gx, Y=gy, X_MINUS_Y=gx-gy)
        for obj, tail in profile["tail"].items():
            selected = {k: Q(v) for k, v in tail["selected"].items()}
            self.assertEqual(sum(selected.values()), 1 - a)
            self.assertEqual(sum(selected[k] * loss[obj][k] for k in w), ref[obj]["ES_USD"] * (1-a))
            for k, size in loss[obj].items():
                fraction = Q(tail["fraction_at_var"])
                cut = ref[obj]["VAR_USD"]
                self.assertEqual(selected[k] / w[k], fraction if size == cut else int(size > cut))
                self.assertTrue(0 <= selected[k] <= w[k])
        for r in ans["rows"]:
            obj, metric = r["object"], r["metric"]
            low = obj == "Y" if name == "X_LOW_Y_HIGH" else obj != "Y"
            if metric == "MEAN_LOG_BP":
                side = "hi" if low else "lo"
                if ans["mass"][obj]["unrestricted"] == "0":
                    self.assertLessEqual(abs(logs[obj] - Q(r[side])), Q(1, 10**22))
                    self.assertTrue(r[side + "_closed"])
                else:
                    self.assertEqual(r[side], "+INF" if low else "-INF")
                    self.assertFalse(r[side + "_closed"])
                continue
            side = "lo" if low else "hi"
            u, b, c = map(Q, profile["coefficients"][obj][metric])
            value = ref[obj][metric]
            self.assertEqual(value, u*t + b + c/t)
            closed = r[side + "_closed"]
            if u:
                self.assertEqual(r[side], "-INF" if low else "+INF")
                self.assertFalse(closed)
            else:
                self.assertEqual(Q(r[side]), b)
                self.assertEqual(value == b, closed)
                self.assertGreaterEqual(value - b if low else b - value, 0)


if __name__ == "__main__":
    unittest.main()
