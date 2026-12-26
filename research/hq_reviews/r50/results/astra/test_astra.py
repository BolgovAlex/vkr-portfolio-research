"""Авторские проверки опубликованных результатов R50 Astra"""

import csv
import hashlib
import json
import sys
import unittest
from fractions import Fraction as F
from math import comb, gcd, prod
from pathlib import Path
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from removal import arbitrary, blocks_all, ranking
from series import bp, divisors, sign
from source import MODELS, PAIRS, SCOPE, prepare, read

OUT = HERE / "output"


def rows(table):
    with (OUT / (table + ".csv")).open(encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def dynamic_limits(factors, cap):
    # У последнего шага два продолжения - оставить или удалить
    # Состояние хранит число удалений, число блоков и флаг открытого блока
    states = {(0, 0, False): (F(1), F(1))}
    for r in factors:
        nxt = {}

        def update(key, lo, hi):
            a, b = nxt.get(key, (lo, hi))
            nxt[key] = min(lo, a), max(hi, b)

        for (k, blocks, active), (lo, hi) in states.items():
            update((k, blocks, False), lo*r, hi*r)
            count = blocks + int(not active) if cap else 0
            if count <= cap:
                update((k+1, count, True), lo, hi)
        states = nxt
    for k in range(len(factors)):
        limits = [v for key, v in states.items() if key[0] == k]
        yield min(v[0] for v in limits), max(v[1] for v in limits)


class TestAstra(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = read(HERE.parents[4])
        cls.days, nav, _ = prepare(cls.tables)
        cls.growth = {m: [F(y, x) for x, y in zip(v, v[1:])] for m, v in nav.items()}
        cls.f = {p: [x/y for x, y in zip(cls.growth[p[0]], cls.growth[p[2]], strict=True)]
                 for p in PAIRS}

    def test_inputs(self):
        changed = {k: list(reversed(v)) for k, v in self.tables.items()}
        self.assertEqual(prepare(changed), prepare(self.tables))
        i = next(i for i, r in enumerate(changed["R33"]) if r["date"] == "2020-02-03")
        changed["R33"][i] = dict(changed["R33"][i], cash_model_usd="0")
        with self.assertRaisesRegex(ValueError, "STOP"):
            prepare(changed)
        with self.assertRaisesRegex(ValueError, "STOP"):
            prepare(dict(self.tables, panel=self.tables["panel"][:-1]))

    def test_daily_and_parts(self):
        for r in rows("daily"):
            t = int(r["step"])
            self.assertEqual((r["start"], r["end"]), (self.days[t-1], self.days[t]))
            self.assertEqual(int(r["execution"]), int(t in (1, 22)))
            self.assertEqual(F(r["ratio"]), self.f[r["pair"]][t-1])
            self.assertEqual(bp(F(r["ratio"])), r["gap_bp"])
        groups = {"WHOLE": range(40), "JAN": range(21), "FEB": range(21, 40),
                  "EXEC_1": [0], "EXEC_2": [21], "BOTH_EXEC": [0, 21],
                  "OTHER": set(range(40)) - {0, 21}}
        parts = {(r["pair"], r["part"]): F(r["ratio"]) for r in rows("parts")}
        for label, days in groups.items():
            for pair in PAIRS:
                self.assertEqual(parts[pair, label], prod(self.f[pair][t] for t in days))
            self.assertEqual(parts["B-H", label]*parts["H-M", label], parts["B-M", label])
        self.assertEqual(bp(parts["B-M", "WHOLE"]), "228.941049")

    def test_windows(self):
        for r in rows("windows"):
            n, f = int(r["length"]), self.f[r["pair"]]
            outcomes = [prod(f[a:a+n]) for a in range(41-n)]
            for name, check in (("positive", 1), ("negative", -1), ("equal", 0)):
                self.assertEqual(int(r[name]), sum(sign(x) == check for x in outcomes))
            for key, pick in (("worst", min), ("best", max)):
                x = pick(outcomes)
                a = outcomes.index(x)
                self.assertEqual((F(r[key+"_ratio"]), r[key+"_start"], r[key+"_end"]),
                                 (x, self.days[a], self.days[a+n]))
            self.assertEqual(int(r["stable_from"]), 22)
            if n >= 21:
                self.assertEqual(sum(sign(x) != sign(prod(f)) for x in outcomes), int(n == 21))

    def test_no_exact_ties(self):
        for p in PAIRS:
            w = {t: prod(self.f[p][:t]) for t in range(1, 41)}
            certificates = {int(r["step"]): r for r in rows("equality") if r["pair"] == p}
            self.assertEqual(set(certificates), set(w))
            for t, r in certificates.items():
                self.assertEqual(w[t], F(r["level_ratio"]))
                d = int(r["divisor"])
                self.assertGreater(d, 1)
                self.assertEqual({"NUM": w[t].numerator, "DEN": w[t].denominator}[r["side"]] % d, 0)
                for i, x in w.items():
                    if i != t:
                        self.assertEqual(gcd(d, x.numerator*x.denominator), 1)

    def test_exact_sign_and_tie_cases(self):
        x = 1 + F(1, 10**14)
        self.assertEqual((sign(x), bp(x)), (1, "0.000000"))
        for w, expected in (([F(1), F(2), F(1), F(3, 2)], ((2, 3),)),
                            ([F(1), F(2), F(2, 3)], None)):
            _, free = divisors("B-M", list(range(len(w))), w)
            item = arbitrary(w, free)[1]
            if item.low is None or item.high is None:
                self.fail("Нет границ")
            self.assertLess(item.low[0], 1)
            self.assertGreater(item.high[0], 1)
            self.assertEqual(item.tie, expected)
        self.assertEqual(ranking(F(1), F(1)), "B=H=M")
        levels = {"B-H": [F(1), F(2), F(1), F(3)], "H-M": [F(1), F(2), F(3), F(4)]}
        levels["B-M"] = [x*y for x, y in zip(*levels.values(), strict=True)]
        _, stats = blocks_all(levels)
        self.assertIn("B=H>M", stats["ONE"])

    def decode(self, text, k, scheme):
        blocks = text.split("|") if text else []
        if scheme in ("ONE", "EXACTLY_TWO"):
            self.assertEqual(len(blocks), (1 if scheme == "ONE" else 2) if k else 0)
        if scheme == "UP_TO_TWO":
            self.assertLessEqual(len(blocks), 2)
        removed = set()
        last = -1
        for block in blocks:
            dates = block.split("..")
            a, b = self.days.index(dates[0]), self.days.index(dates[-1])
            self.assertTrue(last+1 < a <= b)
            removed.update(range(a-1, b))
            last = b
        self.assertEqual(len(removed), k)
        return sorted(set(range(40)) - removed)

    def test_all_deletions(self):
        data = {(r["pair"], r["scheme"], int(r["k"])): r for r in rows("deletion")}
        for p in PAIRS:
            f = self.f[p]
            for scheme, cap in (("ANY", 0), ("ONE", 1), ("UP_TO_TWO", 2)):
                limits = list(dynamic_limits(f, cap))
                flips = [any(sign(x) != sign(prod(f)) for x in pair) for pair in limits]
                first = flips.index(True)
                for k, (lo, hi) in enumerate(limits):
                    r = data[p, scheme, k]
                    self.assertEqual((int(r["reversal"]), int(r["min_reversal_k"])), (flips[k], first))
                    self.assertEqual((r["equal"], r["min_equal_k"]), ("0", "IMPOSSIBLE"))
                    for side, x in (("min", lo), ("max", hi)):
                        kept = self.decode(r[side+"_removed"], k, scheme)
                        self.assertEqual(F(r[side+"_ratio"]), x)
                        self.assertEqual(prod(f[t] for t in kept), x)
                        self.assertEqual(r[side+"_bp"], bp(x))

    def test_common_orders(self):
        orders = rows("orders")
        for r in orders:
            kept = self.decode(r["removed"], int(r["min_k"]), r["scheme"])
            score = {m: prod(self.growth[m][t] for t in kept) for m in MODELS}
            self.assertEqual(len(set(score.values())), 3)
            self.assertEqual(">".join(sorted(score, key=score.__getitem__, reverse=True)), r["ranking"])
            for p in PAIRS:
                self.assertEqual(F(r[p.replace("-", "").lower()+"_ratio"]), score[p[0]]/score[p[2]])
        for s, total, n, k in (("ONE", comb(41, 2)-1, 3, 19), ("EXACTLY_TWO", comb(41, 4), 6, 8),
                               ("UP_TO_TWO", 102090, 6, 8)):
            sample = [r for r in orders if r["scheme"] == s]
            self.assertEqual(sum(int(r["sets"]) for r in sample), total)
            self.assertEqual(len({r["ranking"] for r in sample}), n)
            lost = [r for r in sample if r["ranking"][0] != "B"]
            self.assertEqual(min(int(r["min_k"]) for r in lost), k)
            goals = {r["goal"]: r for r in rows("leader") if r["scheme"] == s}
            self.assertEqual(goals["TOP_TIE"]["status"], "IMPOSSIBLE")
            self.assertEqual(int(goals["OVERTAKEN"]["min_k"]), k)
            self.assertEqual(int(goals["OVERTAKEN"]["sets"]), sum(int(r["sets"]) for r in lost))

    def test_output(self):
        info = json.loads((OUT / "result.json").read_text())
        self.assertEqual((info["scope"], info["transition"], info["superiority"]), (SCOPE, "STOP", "UNKNOWN"))
        for table, size in info["rows"].items():
            data = rows(table)
            self.assertEqual(len(data), size)
            self.assertTrue(all(r["scope"] == SCOPE for r in data))
        ElementTree.parse(OUT / "stability.svg")
        for line in (OUT / "sha256.txt").read_text().splitlines():
            digest, file = line.split()
            self.assertEqual(hashlib.sha256((OUT / file).read_bytes()).hexdigest(), digest)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        OUT = Path(sys.argv.pop(1))
    unittest.main(verbosity=2)
