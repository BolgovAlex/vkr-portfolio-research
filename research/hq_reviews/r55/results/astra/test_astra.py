"""Авторские проверки на входах R55 и таблицах повтора"""

import csv
import json
import sys
import unittest
from decimal import Decimal as Dec, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from account import DATES, FEES, MODELS, PAIRS, PREP, SCOPE, inputs, load_books, status
from effects import PERIODS

ROOT = HERE.parents[4]
OUT = HERE / "output"
START = 100_000_000_000
TOL = Dec("2e-18")


def decimal(value):
    r = Q(value)
    return Dec(r.numerator) / Dec(r.denominator)


def by_model(rows, model):
    return [r for r in rows if r["model"] == model]


def direct(tables, model, date, b):
    """На трех границах нет ожидаемой выручки, берем отдельно деньги и открытые права"""
    days = [d for d in by_model(tables["days"], model) if d["date"] <= date]
    cash = START + sum(int(d["payments_micro"]) for d in days)
    rights = sum(int(d["grants_micro"]) - int(d["payments_micro"]) for d in days)
    equity = sum(int(p["shares"]) * int(p["cents"]) * 10000
                 for p in by_model(tables["positions"], model) if p["date"] == date)
    for t in by_model(tables["trades"], model):
        if t["execution"] <= date:
            n, p = int(t["signed_qty"]), int(t["price_cents"])
            cash -= n * p * 10000 + abs(n) * p * b
    return cash, cash + rights + equity


def effects(tables, pair, fee, control):
    with localcontext() as ctx:
        ctx.prec = 55
        gaps = [Dec(0), Dec(0)]
        for model, b, side in ((pair[0], fee, 1), (pair[2], control, -1)):
            start = START
            for i, date in enumerate(DATES[1:]):
                end = direct(tables, model, date, b)[1]
                gaps[i] += side * 10000 * (decimal(end) / decimal(start)).ln()
                start = end
        return gaps[0], gaps[1], (gaps[0] + gaps[1]) / 2


class TestAstra(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = inputs(ROOT)
        cls.books = load_books(ROOT)
        cls.delta = Dec("1.005").ln() * 10000 / 12
        cls.rows = {}
        for file in OUT.glob("*.csv"):
            with file.open(encoding="utf-8") as stream:
                cls.rows[file.stem] = list(csv.DictReader(stream))

    def test_hashes_scopes_and_stop(self):
        names = set()
        for line in (OUT / "sha256.txt").read_text().splitlines():
            checksum, name = line.split()
            self.assertEqual(sha256((OUT / name).read_bytes()).hexdigest(), checksum)
            names.add(name)
        self.assertEqual(names, {p.name for p in OUT.iterdir()} - {"sha256.txt"})
        for key, rows in self.rows.items():
            self.assertEqual({r["scope"] for r in rows}, {PREP if key == "preparation" else SCOPE})
        self.assertEqual({r["submission"] for r in self.rows["preparation"]}, {"STOP"})
        summary = json.loads((OUT / "summary.json").read_text())
        self.assertEqual(summary["market_execution"], "UNKNOWN")
        self.assertEqual(summary["submission"], "STOP")
        self.assertEqual(summary["bootstrap"], "NOT_RUN")
        content = "".join(ElementTree.parse(OUT / "threshold.svg").getroot().itertext())
        self.assertIn("11,305739", content)

    def test_mutated_input_is_rejected(self):
        read = Path.read_bytes
        with patch.object(Path, "read_bytes", lambda p: b"" if p.name == "days.csv" else read(p)):
            with self.assertRaisesRegex(ValueError, "STOP: .*days.csv"):
                inputs(ROOT)

    def test_levels_and_cash_without_fee_shift(self):
        self.assertEqual(len(self.rows["levels"]), 18)
        for row in self.rows["levels"]:
            for date, field in zip(DATES[1:], ("jan_micro", "feb_micro"), strict=True):
                value = direct(self.raw, row["model"], date, int(row["fee_bp"]))[1]
                self.assertEqual(value, int(row[field]))
        for row in self.rows["funding"] + self.rows["preparation"]:
            m, d, b = row["model"], row["signal"], int(row["fee_bp"])
            cash = direct(self.raw, m, d, b)[0]
            if d == DATES[2]:
                qty = [(int(t["quantity"]), int(t["limit_cents"])) for t in by_model(self.raw["next_buys"], m)]
            else:
                qty = [(int(t["signed_qty"]), int(t["limit_cents"])) for t in by_model(self.raw["trades"], m)
                       if t["signal"] == d]
            limit = sum(n * p for n, p in qty if n > 0)
            self.assertEqual(int(row["free_micro"]), cash - limit * (10000 + b))
            cap = Q(row["signal_cap_bp"])
            self.assertEqual(direct(self.raw, m, d, cap)[0], limit * (10000 + cap))
            self.assertEqual(row["covered"], "YES" if b <= cap else "NO")
            ok = b <= (cap if d == DATES[0] else self.books[m].cap)
            self.assertEqual(row["status"], "FIXED" if ok else "PRO_FORMA")

    def test_inclusive_funding_and_preparation(self):
        self.assertEqual(self.books["H"].cap, Q(439970000, 9958051))
        self.assertEqual(self.books["M"].cap, Q(479230000, 9954125))
        self.assertGreater(self.books["B"].cap, 50)
        for pair in PAIRS:
            cap = min(self.books[pair[0]].cap, self.books[pair[2]].cap)
            self.assertEqual(status(self.books, pair, cap), "FIXED")
            self.assertEqual(status(self.books, pair, cap + Q(1, 10**12)), "PRO_FORMA")
            self.assertEqual(status(self.books, pair, 25), "FIXED")
            self.assertEqual(status(self.books, pair, 50), "PRO_FORMA")
        self.assertEqual({r["model"] for r in self.rows["preparation"]
                          if r["fee_bp"] == "25" and r["covered"] == "NO"}, {"B", "M"})

    def test_growth_logs_and_contributions(self):
        self.assertEqual({(r["pair"], int(r["fee_bp"])) for r in self.rows["growth"]},
                         {(p, b) for p in PAIRS for b in FEES})
        for table in ("growth", "witnesses", "endpoints"):
            for r in self.rows[table]:
                b = Q(r["fee_bp"])
                c = Q(r.get("control_bp", r["fee_bp"]))
                v = effects(self.raw, r["pair"], b, c)
                for key, expected in zip(PERIODS, v, strict=True):
                    self.assertLess(abs(Dec(r[key + "_bp"]) - expected), TOL)
                self.assertEqual(status(self.books, r["pair"], b, c), r["status"])
                self.assertEqual(Q(r["jan_ratio"]) * Q(r["feb_ratio"]), Q(r["total_ratio"]))
                for tag, threshold in (("plus", self.delta), ("negative", -self.delta)):
                    margin = Dec(r["mean_minus_" + tag + "_bp"])
                    self.assertLess(abs(margin - (v[2] - threshold)), TOL)
                    self.assertLess(abs(Dec(r["jan_to_" + tag + "_bp"]) +
                                        Dec(r["feb_to_" + tag + "_bp"]) - margin), TOL)
        ranks = {"B": ("3", "1", "1"), "H": ("1", "3", "3"), "M": ("2", "2", "2")}
        for r in self.rows["orders"]:
            self.assertEqual(tuple(r[k + "_rank"] for k in PERIODS), ranks[r["model"]])

    def test_continuous_extrema(self):
        self.assertEqual(len(self.rows["extrema"]), 18)
        for r in self.rows["extrema"]:
            coeff = [Q(r[f"bernstein_{i}"]) for i in range(3)]
            increasing = r["direction"] == "INCREASING"
            self.assertTrue(all(x > 0 for x in coeff) if increasing else all(x < 0 for x in coeff))
            start = int(r["fee_bp"])
            self.assertEqual((int(r["min_fee_bp"]), int(r["max_fee_bp"])),
                             (start, 50) if increasing else (50, start))
            x, y = self.books[r["pair"][0]], self.books[r["pair"][2]]
            for z in (Q(0), Q(1, 3), Q(1)):
                b = start + z * (50 - start)
                c = 10 if r["mode"] == "FIRST_ONLY" else b
                scales, slopes = [], []
                for fx, fy in ((x.jan, y.jan), (x.feb, y.feb)):
                    scales.append(fx(b) * fy(c))
                    slopes.append(-Q(fx.u, fx(b)) + (Q(fy.u, fy(c)) if r["mode"] == "COMMON" else 0))
                nums = dict(jan=slopes[0] * scales[0], mean=slopes[1] * scales[1],
                            feb=(slopes[1] - slopes[0]) * scales[0] * scales[1])
                self.assertEqual(nums[r["period"]], coeff[0]*(1-z)**2 + 2*coeff[1]*z*(1-z) + coeff[2]*z**2)

    def test_strict_separation(self):
        groups = {}
        for r in self.rows["separation"]:
            group = r["pair"], r["period"], r["lower_pair"], r["lower_period"]
            l, u = Q(r["fee_bp"]), Q(r["end_bp"])
            groups.setdefault(group, []).append((l, u))
            self.assertGreater(Q(r["min_upper_ratio"]), Q(r["max_lower_ratio"]))
            for b in (l, u):
                upper = effects(self.raw, group[0], b, b)[PERIODS.index(group[1])]
                lower = effects(self.raw, group[2], b, b)[PERIODS.index(group[3])]
                self.assertGreater(upper, lower)
        self.assertEqual(len(groups), 8)
        for pieces in groups.values():
            self.assertEqual(pieces[0][0], 0)
            self.assertEqual(pieces[-1][1], 50)
            self.assertTrue(all(u == v for (_, u), (v, _) in zip(pieces, pieces[1:])))

    def test_thresholds_and_months(self):
        self.assertEqual(len(self.rows["thresholds"]), 54)
        mean_hits = []
        for r in self.rows["thresholds"]:
            period = r["period"]
            pair = r["pair"]
            control = r["mode"] == "FIRST_ONLY"
            s = {"+delta": 1, "0": 0, "-delta": -1}[r["target"]]
            def side(b):
                c = 10 if control else b
                x, y = pair[0], pair[2]
                j = Q(direct(self.raw, x, DATES[1], b)[1], direct(self.raw, y, DATES[1], c)[1])
                t = Q(direct(self.raw, x, DATES[2], b)[1], direct(self.raw, y, DATES[2], c)[1])
                powers = {"jan": j**12, "feb": (t/j)**12, "mean": t**6}
                gap = powers[period] - Q(201, 200)**s
                return (gap > 0) - (gap < 0)
            start, end = side(Q(r["fee_bp"])), side(50)
            self.assertEqual((start, end), (int(r["start_sign"]), int(r["end_sign"])))
            if r["result"] == "EQUALITY":
                lo, hi = Q(r["fee_lo_bp"]), Q(r["fee_hi_bp"])
                self.assertLessEqual(lo, hi)
                self.assertLessEqual(hi - lo, Q(1, 10**9))
                self.assertLessEqual(side(lo) * side(hi), 0)
                self.assertEqual(r["root_status"], "FIXED")
                self.assertLess(hi, Q(r["fixed_through_bp"]))
                if period == "mean":
                    mean_hits.append((pair, r["target"], control))
                    self.assertTrue(Q("1.3057392443") < lo - 10 <= hi - 10 < Q("1.3057392446"))
            else:
                self.assertEqual(start * end, 1)
                self.assertEqual(r["result"], "ABOVE_THROUGHOUT" if start > 0 else "BELOW_THROUGHOUT")
        self.assertEqual(mean_hits, [("H-M", "-delta", True)])

    def test_four_missing_months(self):
        self.assertEqual(len(self.rows["missing"]), 9)
        for r in self.rows["missing"]:
            need = Dec(r["needed_four_mean_bp"])
            mean = effects(self.raw, r["pair"], 10, 10)[2]
            self.assertLess(abs((2*mean + 4*need) / 6 - Dec(r["target_bp"])), TOL)
            self.assertLess(abs(decimal(r["exp_eight_needed"]).ln() * 1250 - need), TOL)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        OUT = Path(sys.argv.pop(1))
    unittest.main(verbosity=2)
