"""Авторские проверки границы и корректировок R47"""

import csv
import sys
import unittest
from collections import defaultdict
from fractions import Fraction as F
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from capital import pieces
from run import calculate
from sensitivity import assignments, balances
from source import METRICS, MODELS, PAIRS, SCOPE, START, micro, prepare, read

OUT = HERE / "output"


def contains(row, x):
    low, high = F(row["x_left"]), F(row["x_right"])
    return ((low < x or (low == x and int(row["left_closed"])))
            and (high > x or (high == x and int(row["right_closed"]))))


class Capital(unittest.TestCase):
    def test_coincident_thresholds_and_ties(self):
        # При x = 1/2 совпадают пакеты H, граница денег и максимум двух книг
        s = {"K": {"H": ((START, 0), (START - 1, 2)),
                   "B": ((START - 2, 0), (START - 2, 4)),
                   "M": ((1, 0), (2, 0))}}
        result = list(pieces(s, "G", max))
        self.assertEqual(len(result), 3)
        self.assertEqual([r["relation"] for r in result], ["EQ", "EQ", "GT"])
        self.assertEqual(result[1]["witnesses"], "K:B2|K:H1|K:H2")
        self.assertEqual([bool(contains(r, F(1, 2))) for r in result], [False, True, False])
        self.assertEqual(result[2]["witnesses"], "K:B2")

    def test_shared_assignment_not_independent(self):
        s = {"K": {"B": ((4, 0), (6, 0)), "H": ((5, 0), (7, 0))},
             "D": {"B": ((4, 0), (9, 0)), "H": ((5, 0), (10, 0))}}
        for pick in (min, max):
            row, = pieces(s, "B-H", pick)
            self.assertEqual(micro(row["intercept_usd"]), -1)
            self.assertEqual(row["witnesses"], "K:B2-H2|D:B2-H2")


class ArchiveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = read(Path.cwd())
        cls.a = prepare(cls.raw)
        cls.tables = {}
        for file in OUT.glob("*.csv"):
            with file.open(encoding="utf-8", newline="") as stream:
                cls.tables[file.stem] = list(csv.DictReader(stream))

    def test_input_order_and_output(self):
        reversed_input = {k: list(reversed(v)) for k, v in self.raw.items()}
        expected = calculate(prepare(reversed_input))
        self.assertEqual(expected.keys(), self.tables.keys())
        for name, rows in expected.items():
            normalized = [dict({k: str(v) for k, v in row.items()}, scope=SCOPE) for row in rows]
            self.assertEqual(normalized, self.tables[name])

    def test_anchors_and_funding(self):
        self.assertEqual(len(self.tables["guarantee"]), 8)
        for row in self.tables["guarantee"]:
            arch = row["price"] == "ARCHIVE"
            base = "99637.448412" if arch else "103990.443919"
            expected = micro(base) + (micro("20.48") if int(row["budget"]) else 0)
            self.assertEqual(micro(row["minimum_usd"]), expected)
            self.assertEqual(micro(row["buffer_usd"]), START - expected)
        for m, c in self.a.funding.items():
            self.assertEqual(c.debit, START - self.a.daily["2020-01-02", m][2])
            self.assertLess(c.first, c.debit + c.second - micro("20.48"))
            self.assertLess(c.debit + c.second, START)

    def test_exact_pieces_and_all_witnesses(self):
        all_codes = ["".join(s) + "KK" for s in product("KD", repeat=3)]
        for k in range(4):
            codes = [s for s in all_codes if s.count("D") <= k]
            root = F(342071588 if k else 362551588, 4352995507)
            for curve in ("G", *PAIRS):
                for bound in (["MAX"] if curve == "G" else ["MIN", "MAX"]):
                    rows = [r for r in self.tables["pieces"] if r["curve"] == curve
                            and r["bound"] == bound and int(r["budget"]) == k]
                    self.assertEqual(len(rows), 3 if curve == "G" else 1)
                    for x in (0, root / 2, root, (1 + root) / 2, 1):
                        row, = (r for r in rows if contains(r, x))
                        values = {}
                        for s in codes:
                            p = micro("20.48") if s[1] == "K" else 0
                            req = {m: max(c.first, c.second + (1 - x)*c.debit + x*c.first - p)
                                   for m, c in self.a.funding.items()}
                            if curve == "G":
                                values.update({s + ":" + m + "2": v for m, v in req.items()})
                            else:
                                i, j = curve.split("-")
                                values[s + ":" + i + "2-" + j + "2"] = req[i] - req[j]
                        target = (min if bound == "MIN" else max)(values.values())
                        self.assertEqual(micro(row["intercept_usd"]) + x*micro(row["slope_usd"]), target)
                        self.assertCountEqual(row["witnesses"].split("|"),
                                              [s for s, v in values.items() if v == target])
                        ref = START if curve == "G" else 0
                        self.assertEqual(row["relation"], "EQ" if target == ref else
                                         "GT" if target > ref else "LT")

    def test_states_and_timing(self):
        codes = assignments(self.a.events)
        self.assertEqual(len(set(codes)), 108)
        self.assertEqual([sum(5 - s.count("K") <= k for s in codes) for k in range(6)],
                         [1, 9, 34, 72, 100, 108])
        for day in self.a.days:
            base = balances(self.a, day, "KKKKK")
            for s in codes:
                current = balances(self.a, day, s)
                for m, (nav, rights, cash) in current.items():
                    n, r, c = base[m]
                    self.assertEqual(nav - n, rights - r + cash - c)
                    if "O" not in s:
                        self.assertEqual(nav, n)
                    if day < "2020-01-21":
                        self.assertEqual(cash, c)
        final = self.a.days[-1]
        normal, delayed, omitted = [balances(self.a, final, s)["H"]
                                    for s in ("KKKKK", "KKDKK", "KKOKK")]
        self.assertEqual(normal[2] - delayed[2], micro("78.72"))
        self.assertEqual(delayed[2], omitted[2])
        self.assertEqual(normal[0] - omitted[0], micro("78.72"))
        self.assertEqual(delayed[1] - normal[1], micro("78.72"))

    def test_daily_bounds_and_orders(self):
        # Во всех парах сокращаются события 1, 2 и 4. Остаются шесть вариантов
        events = [("2020-01-09", "2020-02-03", dict(B=0, H=7872, M=7995)),
                  ("2020-01-31", "", dict(B=7254, H=7192, M=7254))]
        simplified = ["KK" + u + "K" + v for u, v in product("KDO", "KO")]
        orders = defaultdict(dict)
        for r in self.tables["orders"]:
            key = r["date"], r["metric"], int(r["budget"])
            orders[key][r["ranking"]] = r["code"]
        self.assertEqual(len(orders), 22 * 3 * 6)
        self.assertEqual(len(self.tables["sensitivity"]), 22 * 3 * 6 * 3)
        for (day, metric, k), ranks in orders.items():
            scenarios = {}
            for code in simplified:
                if 5 - code.count("K") > k:
                    continue
                values = {m: self.a.daily[day, m][METRICS.index(metric)] for m in MODELS}
                for action, (ex, pay, cents) in zip(code[2::2], events, strict=True):
                    if day < ex:
                        continue
                    missing = int(action == "O")
                    unpaid = int(bool(pay and day >= pay and action != "K"))
                    factor = dict(nav=-missing, settled=-unpaid, rights=unpaid-missing)[metric]
                    for m in MODELS:
                        values[m] += cents[m] * 10000 * factor
                scenarios[code] = values
            patterns = {}
            for code, values in scenarios.items():
                pattern = ">".join("=".join(sorted(m for m in MODELS if values[m] == x))
                                   for x in sorted(set(values.values()), reverse=True))
                patterns[code] = pattern
            self.assertEqual(set(ranks), set(patterns.values()))
            for pattern, code in ranks.items():
                self.assertEqual(patterns[code], pattern)
            rows = [r for r in self.tables["sensitivity"]
                    if (r["date"], r["metric"], int(r["budget"])) == (day, metric, k)]
            self.assertCountEqual([r["pair"] for r in rows], PAIRS)
            for row in rows:
                a, b = row["pair"].split("-")
                d = {s: v[a] - v[b] for s, v in scenarios.items()}
                self.assertEqual(micro(row["base_usd"]), d["KKKKK"])
                for pick in (min, max):
                    end = pick(d.values())
                    self.assertEqual(micro(row[pick.__name__ + "_usd"]), end)
                    self.assertEqual(d[row[pick.__name__ + "_code"]], end)
                for label, sign in (("negative", -1), ("zero", 0), ("positive", 1)):
                    possible = {s for s, v in d.items() if (v > 0) - (v < 0) == sign}
                    self.assertEqual(bool(row[label]), bool(possible))
                    if possible:
                        self.assertIn(row[label], possible)


if __name__ == "__main__":
    if len(sys.argv) > 1:
        OUT = Path(sys.argv.pop(1))
    unittest.main(verbosity=2)
