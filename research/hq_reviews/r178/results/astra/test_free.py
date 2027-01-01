import io
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from fractions import Fraction as Q
from itertools import combinations
from math import prod
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r178 import feed
from r178.results.astra import api, run


def synthetic(*ratios, half=False):
    periods = []
    value = Q(1)
    for i, ratio in enumerate(ratios, 1):
        year = 2000 + i
        n = 6 if half and i == len(ratios) else 12
        start = f"{year - 1}-12-31"
        end = f"{year}-06-30" if n == 6 else f"{year}-12-31"
        a = feed.Leg("H", start, end, n, value, value * ratio,
                     n, n, 0, None, None, "STRICT")
        b = replace(a, book="M", opening=Q(1), closing=Q(1))
        periods.append(feed.Period(a, b))
        value = a.closing
    return tuple(periods)


def retained(series, years):
    """Перемножаем факторы оставшихся лет отдельно по каждому счету"""
    kept = [p for p in series if p.year not in years]
    return prod(p.left.factor for p in kept) / prod(p.right.factor for p in kept)


class TestFree(unittest.TestCase):
    def test_tie_before_reversal(self):
        for factors, sign in (((2, 2, Q(1, 2)), 1), ((Q(1, 2), Q(1, 2), 2), -1)):
            seq = synthetic(*factors)
            r = api.free(seq)
            self.assertEqual((r["sign"], r["loss_k"], r["reverse_k"]), (sign, 1, 2))
            f = r["frontier"]
            self.assertEqual([x["years"] for x in f], [[], [2001], [2001, 2002]])
            self.assertEqual(f[1]["ratio"], (1, 1))
            self.assertEqual(feed.sign(Q(*f[2]["ratio"])), -sign)
            self.assertEqual(f[2]["months"], 12)

    def test_nonempty_and_partial(self):
        r = api.free(synthetic(2, 1))
        self.assertEqual((r["loss_k"], r["reverse_k"]), (1, None))
        self.assertEqual(len(r["frontier"]), 2)
        r = api.free(synthetic(2, Q(3, 4), half=True))
        self.assertEqual((r["reverse_k"], r["frontier"][1]["months"]), (1, 6))
        self.assertEqual(r["frontier"][1]["ratio"], (3, 4))
        r = api.free(synthetic(2, Q(1, 2)))
        self.assertEqual((r["sign"], r["loss_k"], r["reverse_k"]), (0, None, None))
        self.assertEqual(len(r["frontier"]), 1)

    def test_rounding_cannot_decide(self):
        tiny = Q(10**18 + 1, 10**18)
        r = api.free(synthetic(2, tiny))
        self.assertEqual(r["frontier"][1]["bp"], "0.00000000")
        self.assertEqual(r["frontier"][1]["ratio"], feed.exact(tiny))
        self.assertIsNone(r["loss_k"])

    def test_bad_input(self):
        a, b, c = synthetic(2, 3, 4)
        for seq in ((), (a, a), (a, c), (a, replace(b, right=a.right)),
                    (replace(a, left=replace(a.left, opening=Q(0))),),
                    (a, replace(b, left=replace(b.left, opening=Q(3))))):
            with self.assertRaises(ValueError):
                api.free(seq)

    def test_all_horizons(self):
        expected = {270: [2, 3, 2, 3, 1, 3], 264: [2, 3, 2, 3, 2, 3],
                    300: [3, 3, 3, 5, 1, 4]}
        report = api.study()
        for row, (pair, n, seq) in zip(report["cases"], feed.cases(), strict=True):
            self.assertEqual((row["pair"], row["horizon"]), (pair, n))
            r = row["result"]
            k = expected[n][feed.PAIRS.index(pair)]
            self.assertEqual((r["loss_k"], r["reverse_k"]), (k, k))
            self.assertEqual(r["base"], feed.exact(seq[-1].left.closing / seq[-1].right.closing))
            self.assertEqual(len(r["frontier"]), (n - 1) // 12 + 1)
            for i, f in enumerate(r["frontier"]):
                years = f["years"]
                self.assertEqual((f["k"], f["months"], len(years)), (i, n - 12 * i, i))
                self.assertEqual(years, sorted(set(years)))
                ratio = retained(seq, years)
                self.assertEqual(f["ratio"], feed.exact(ratio))
                self.assertEqual(f["bp"], feed.log_bp(ratio))
            if n == 270:
                self.assertEqual(r["frontier"][-1]["ratio"], feed.exact(seq[-1].ratio))
                if pair in ("H-M", "B-H"):
                    self.check_minimum(seq, r, report["minimal_sets_270"][pair], pair, k)

    def check_minimum(self, seq, r, witnesses, pair, k):
        # Независимый перебор с прямым накоплением без деления на удаленный вклад
        for i in range(1, k + 1):
            values = {years: retained(seq, years)
                      for years in combinations(range(1997, 2019), i)}
            worst = min(values.values()) if pair == "H-M" else max(values.values())
            self.assertEqual(feed.exact(worst), r["frontier"][i]["ratio"])
            lost = [list(ys) for ys, v in values.items() if feed.sign(v) * r["sign"] <= 0]
            if i < k:
                self.assertFalse(lost)
            else:
                self.assertEqual(witnesses, dict(possible=len(values), years=lost))
                self.assertEqual(len(lost), 5 if pair == "H-M" else 9)
                common = set.intersection(*(set(ys) for ys in lost))
                self.assertEqual(common, {2009} if pair == "H-M" else set())

    def test_cli_stop(self):
        with TemporaryDirectory() as tmp:
            stream = io.StringIO()
            with redirect_stdout(stream), redirect_stderr(stream):
                self.assertEqual(run.cli([Path(__file__).resolve().parents[5], tmp]), 1)
            self.assertEqual(stream.getvalue(), "STOP\n")
            self.assertFalse(any(Path(tmp).iterdir()))
