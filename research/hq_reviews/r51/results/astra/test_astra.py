"""Авторские проверки из исходных лотов, включая знаки внутри узких интервалов"""

import csv
import hashlib
import json
import sys
import unittest
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from mixture import Q, bracket, certified, log_bounds, ranking
from scores import TARGETS, bp, factors, sign
from source import BOOKS, FORECASTS, METHODS, PAIRS, SCOPE, holdings, read, scenarios

OUT = HERE / "output"


def rows(table):
    with (OUT / (table+".csv")).open(encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def decimal(x):
    return D(x.numerator)/x.denominator


def reference(tables):
    # Отдельный путь из лотов, комиссий и binary64 через сумму построчных логарифмов
    levels, changes = {}, {}
    ids = tables["forecast"]["ids"]
    for method in METHODS:
        for code, forecast in zip(("H", "B"), FORECASTS, strict=True):
            mat = tables[code][method]["rows"]
            for m in BOOKS:
                items = [r for r in tables["positions"] if r["model"] == m]
                nav = next(int(r["nav_micro"]) for r in tables["panel"]
                           if r["model"] == m and r["date"] == "2020-02-03")
                v = nav + sum(int(r["commission_micro"]) for r in tables["trades"]
                              if r["model"] == m and r["execution"] == "2020-02-03")
                result = []
                for key in ("before", "after"):
                    fee = sum(int(r["fee_micro"]) for r in items if key == "after" or r["active"] == "0")
                    lots = {ids.index(r["security_id"]): int(r[key])*int(r["close_0203_cents"])*10000
                            for r in items if r["active"] == "1" and int(r[key])}
                    gains = [sum((q*D.from_float(row[j]) for j, q in lots.items()), D(0))-fee for row in mat]
                    result.append([(D(1)+g/v).ln() for g in gains])
                levels[method, forecast, m] = [sum(z)/60 for z in result]
                changes[method, forecast, m] = [(b-a)*10000 for a, b in zip(*result, strict=True)]
            for p in PAIRS:
                changes[method, forecast, p] = [x-y for x, y in zip(changes[method, forecast, p[0]],
                                                                   changes[method, forecast, p[2]], strict=True)]
    return levels, changes


class TestAstra(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = read(HERE.parents[4])
        with localcontext() as ctx:
            ctx.prec = 110
            cls.levels, cls.changes = reference(cls.tables)
            cls.mean = {k: sum(v, D(0))/60 for k, v in cls.changes.items()}

    def setUp(self):
        self.enterContext(localcontext()).prec = 110

    def test_pins_and_join(self):
        ids, _, _ = scenarios(self.tables)
        shuffled = dict(self.tables, positions=self.tables["positions"][::-1])
        self.assertEqual(holdings(self.tables, ids), holdings(shuffled, ids))
        self.assertEqual(len(ids), 16)
        for m, r in zip(BOOKS, rows("books"), strict=True):
            b = holdings(self.tables, ids)[m]
            self.assertEqual((r["model"], int(r["v_micro"]), int(r["exit_fee_micro"]),
                              int(r["full_fee_micro"])), (m, b.value, b.exit_fee, b.full_fee))
        for field in ("column_index0", "after", "close_0203_cents", "fee_micro"):
            bad = [dict(r) for r in self.tables["positions"]]
            bad[0][field] = "91"
            with self.assertRaisesRegex(ValueError, "STOP"):
                holdings(dict(self.tables, positions=bad), ids)
        bad = [dict(r) for r in self.tables["panel"]]
        next(r for r in bad if r["date"] == "2020-02-28")["nav_micro"] = "0"
        with self.assertRaisesRegex(ValueError, "STOP"):
            holdings(dict(self.tables, panel=bad), ids)

    def test_binary64_and_stop(self):
        _, _, matrices = scenarios(self.tables)
        x = self.tables["H"]["once"]["rows"][0][0]
        self.assertEqual(matrices["once", "history"][0][0], F(*x.as_integer_ratio()))
        self.assertNotEqual(F(str(x)), F(x))
        h = dict(self.tables["H"], once={"rows": self.tables["H"]["once"]["rows"][:-1]})
        with self.assertRaisesRegex(ValueError, "STOP"):
            scenarios(dict(self.tables, H=h))
        for z in (-1, -2):
            with self.assertRaisesRegex(ValueError, "STOP"):
                factors(10, 0, (10,), [(F(z),)])
        x = 1+F(1, 10**17)
        self.assertEqual((bp(x), sign(x), sign(1/x)), ("0.000000", 1, -1))

    def test_scores_and_pairs(self):
        for r in rows("scores")+rows("pairs"):
            key = r["method"], r["forecast"], r.get("model", r.get("pair"))
            if key[2] in BOOKS:
                for name, value in zip(("exit", "full"), self.levels[key], strict=True):
                    self.assertEqual(r[name+"_mean_log"], format(value, ".6f"))
                    self.assertEqual(r[name+"_bp"], format(value*10000, ".6f"))
            xs = self.changes[key]
            self.assertEqual(r.get("gain_bp", r.get("gap_bp")), format(self.mean[key], ".6f"))
            self.assertEqual(int(r["sign"]), (sum(xs)>0)-(sum(xs)<0))
            for col, value in (("positive", 1), ("negative", -1), ("equal", 0)):
                self.assertEqual(int(r[col]), sum((x>0)-(x<0) == value for x in xs))
            for label, pick in (("worst", min), ("best", max)):
                self.assertEqual(int(r[label+"_index0"]), xs.index(pick(xs)))
                self.assertEqual(r[label+"_bp"], format(pick(xs), ".6f"))

    def test_contrasts(self):
        for r in rows("contrasts"):
            fixed, key = r["fixed"], r["target"]
            left, right = ([(fixed, f, key) for f in FORECASTS] if r["axis"] == "forecast"
                           else [(m, fixed, key) for m in METHODS])
            delta = self.mean[right]-self.mean[left]
            self.assertEqual(r["shift_bp_scientific"], format(delta, ".6E"))
            self.assertEqual(int(r["sign"]), (delta>0)-(delta<0))
            group = BOOKS if key in BOOKS else PAIRS
            largest = max(abs(self.mean[*right[:2], k]-self.mean[*left[:2], k]) for k in group)
            self.assertEqual(int(r["largest_in_group"]), abs(delta) == largest)
            shifts = [(y-x)/60 for x, y in zip(self.changes[left], self.changes[right], strict=True)]
            self.assertEqual(int(r["largest_abs_index0"]), shifts.index(max(shifts, key=abs)))
            self.assertEqual(int(r["equal"]), shifts.count(D(0)))
        for r in rows("contributions"):
            m, t = r["method"], int(r["index0"])
            self.assertEqual([r["signal"], r["start"], r["end"]], self.tables["forecast"]["intervals"][t])
            for k in TARGETS:
                a, b = [self.changes[m, f, k][t] for f in FORECASTS]
                self.assertEqual(r[k.replace("-", "").lower()+"_bp"], format((b-a)/60, ".6f"))

    def test_log_bounds(self):
        for x in [F(1), F(2), F(1, 2), F(10**45+1, 10**45), F(3, 10**90), F(10**60, 7)]:
            lo, hi = log_bounds(x)
            self.assertLessEqual(lo, decimal(x).ln()*Q)
            self.assertGreaterEqual(hi, decimal(x).ln()*Q)
        self.assertEqual(log_bounds(F(1)), (0, 0))
        h, b = log_bounds(F(2)), log_bounds(F(1, 2))
        edge = bracket("half", h, b)
        self.assertLess(edge.left, F(1, 2))
        self.assertGreater(edge.right, F(1, 2))
        self.assertEqual(ranking({p: 0 for p in PAIRS}), "H=B=M")

    def test_six_certificates(self):
        roots = {}
        for r in rows("roots"):
            key = r["model"] or r["pair"]
            logs = [self.mean[r["method"], f, key]*60/10000 for f in FORECASTS]
            h, b = [(int(r[s+"_lo"]), int(r[s+"_hi"])) for s in ("h", "b")]
            for x, (lo, hi) in zip(logs, (h, b), strict=True):
                self.assertTrue(lo <= x*int(r["log_scale"]) <= hi)
            if r["lower"]:
                a, z = F(r["lower"]), F(r["upper"])
                self.assertTrue(decimal(a) < logs[0]/(logs[0]-logs[1]) < decimal(z))
                self.assertLessEqual(z-a, F(4, 10**32))
                self.assertEqual(certified(h, b, a)*certified(h, b, z), -1)
                roots[r["zero"]] = a, z
            else:
                self.assertGreater(logs[0]*logs[1], 0)
        self.assertEqual(len(roots), 6)
        for key in ("B", "BM", "BH"):
            self.assertLess(roots["separate_"+key][1], roots["once_"+key][0])

    def test_common_partition(self):
        pts = {"0": D(0), "1": D(1)}
        for r in rows("roots"):
            if r["lower"]:
                h, b = [self.mean[r["method"], f, r["model"] or r["pair"]] for f in FORECASTS]
                pts[r["zero"]] = h/(h-b)
        order = sorted(pts, key=pts.__getitem__)
        expected = ["{"+k+"}" for k in order]
        expected[1:] = [s for a, b in zip(order, order[1:]) for s in (f"({a},{b})", "{"+b+"}")]
        for method in METHODS:
            data = [r for r in rows("mixture") if r["method"] == method]
            self.assertEqual([r["domain"] for r in data], expected)
            for r in data:
                if r["domain"].startswith("("):
                    u = decimal(F(r["witness"]))
                    a, b = r["domain"][1:-1].split(",")
                    self.assertTrue(pts[a] < u < pts[b])
                else:
                    u = pts[r["witness"]]
                groups = [part.split("=") for part in r["ranking"].split(">")]
                place = {book: i for i, group in enumerate(groups) for book in group}
                for k in TARGETS:
                    h, b = [self.mean[method, f, k] for f in FORECASTS]
                    v = h*(1-u)+b*u
                    s = 0 if abs(v) < D("1e-95") else (v>0)-(v<0)
                    self.assertEqual(int(r[k.replace("-", "").lower()+"_sign"]), s)
                    if k in PAIRS:
                        a, z = place[k[0]], place[k[2]]
                        self.assertEqual((z>a)-(z<a), s)

    def test_examples(self):
        for r in rows("examples"):
            u = decimal(F(r["u"]))
            for k in TARGETS:
                h, b = [self.mean[r["method"], f, k] for f in FORECASTS]
                value = h*(1-u)+b*u
                self.assertEqual(r[k.replace("-", "").lower()+"_bp"], format(value, ".6f"))
            self.assertEqual(r["ranking"], "H>M>B")

    def test_artifacts(self):
        info = json.loads((OUT/"result.json").read_text())
        self.assertEqual((info["transition"], info["forecast_accuracy"]), ("STOP", "UNKNOWN"))
        self.assertEqual(info["rows"], dict(books=3, scores=12, pairs=12, contrasts=24,
                                            contributions=120, roots=12, mixture=30, examples=4))
        for k, n in info["rows"].items():
            data = rows(k)
            self.assertEqual(len(data), n)
            self.assertTrue(all(r["scope"] == SCOPE for r in data))
        ElementTree.parse(OUT/"mixture.svg")
        for line in (OUT/"sha256.txt").read_text().splitlines():
            digest, file = line.split()
            self.assertEqual(hashlib.sha256((OUT/file).read_bytes()).hexdigest(), digest)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        OUT = Path(sys.argv.pop(1))
    unittest.main(verbosity=2)
