"""Проверки совместной достижимости и полного объема на трех задержках"""

from collections import Counter, defaultdict
from itertools import combinations_with_replacement
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r201 import feed
from r201.results.astra import api


def prefix(runs, n):
    result = []
    for u, size in runs:
        if not n:
            break
        take = min(n, size)
        result.append([u, take])
        n -= take
    return result


def last_tick(rows, c):
    """Наибольший последний тик через остаток суммы после минимума прочих"""
    points = [(0, 0)] + sorted({(x["n"], x["ticks"]) for x in rows if x["n"]})
    if not c["n"]:
        return 0
    j = points.index((c["n"], c["ticks"]))
    n, total = points[j]
    prev, paid = points[j - 1]
    floor = 1
    if prev:
        before, earlier = points[j - 2]
        floor = -((earlier - paid) // (prev - before))
    ceiling = rows[-1]["width"] - int(rows[-1]["tail"])
    if j + 1 < len(points):
        nxt, later = points[j + 1]
        ceiling = (later - total) // (nxt - n)
    return min(ceiling, total - paid - (n - prev - 1) * floor)


class Joint(unittest.TestCase):
    def test_full_and_witnesses(self):
        data = api.study()
        cases = data["cases"]
        self.assertEqual(len(cases), 864)
        safe = Counter()
        for _, rows in feed.groups():
            longest = cases[rows[-1]["id"]]
            edge = rows[-1]["width"] - int(rows[-1]["tail"])
            for side in ("lo", "hi"):
                runs = longest["witness_" + side]
                self.assertEqual(sum(m for u, m in runs), rows[-1]["n"])
                self.assertEqual([u for u, m in runs], sorted({u for u, m in runs}))
                self.assertTrue(all(1 <= u <= edge and m > 0 for u, m in runs))
                for c in rows:
                    r = cases[c["id"]]
                    seq = prefix(runs, c["n"])
                    self.assertEqual(seq, r["witness_" + side])
                    self.assertEqual(sum(u * m for u, m in seq), c["ticks"])
                    passed = sum(m for u, m in seq if u <= c["cap"])
                    self.assertEqual(c["q0"] + passed, r["visible_" + side])
            for c in rows:
                enough = c["q10"] == c["shares"] and last_tick(rows, c) <= c["cap"]
                self.assertEqual(cases[c["id"]]["full"] == feed.PASS, enough)
                safe[c["signal_id"], c["shares"]] += enough
        summary = data["summary"]
        self.assertEqual(sum(k == 3 for k in safe.values()), 210)
        self.assertEqual(summary["overall"]["narrowed"], 177)
        self.assertEqual(summary["shared_edge_only"], {
            "narrowed_vs_single": 9, "changed_full_vs_single": 0, "further_narrowed": 177,
        })
        tasks = summary["all_delays"]
        self.assertEqual(tasks["overall"]["single_full"]["PASS"], 200)
        self.assertEqual(tasks["overall"]["full"], {"PASS": 210, "FAIL": 57, "UNKNOWN": 21})
        self.assertEqual(tasks["unknown_sources"], {"visible_only": 12, "tail_only": 7, "both": 2})

    def test_small_integers(self):
        # Только на вымышленных цепочках перебираем цены поштучно
        for ends in ((0, 2, 4, 6), (1, 3, 3, 6), (1, 2, 4, 6), (2, 4, 6, 8)):
            families = defaultdict(list)
            for seq in combinations_with_replacement(range(1, 5), ends[-1]):
                families[tuple((n, sum(seq[:n])) for n in ends)].append(seq)
            for points, alternatives in families.items():
                for cap in range(5):
                    result = api._solve(points, cap, 4)
                    for n in ends:
                        counts = [sum(u <= cap for u in a[:n]) for a in alternatives]
                        self.assertEqual(result[n][:2], (min(counts), max(counts)))
                    for value, witness in zip(result[ends[-1]][:2], result[ends[-1]][2:]):
                        got = tuple(u for u, size in witness for _ in range(size))
                        self.assertIn(got, alternatives)
                        self.assertEqual(sum(u <= cap for u in got), value)

    def test_conflicting_prefixes(self):
        # Одинаковые средние 3/2 требуют конца >= 2 и следующего начала <= 1
        for points in ([(2, 3), (4, 6)], [(2, 3), (2, 4)], [(2, 3), (3, 7)]):
            with self.assertRaisesRegex(ValueError, "^STOP"):
                api._solve(points, 1, 3)

    def test_tail_is_not_a_fill(self):
        rows = next(rs for key, rs in feed.groups() if key == "AMZN-37800-BUY-0")
        results = api.joint(rows)
        small, large = (results[c["id"]] for c in rows[1:3])
        self.assertEqual((small["single_lo"], small["visible_lo"]), (490, 500))
        self.assertEqual((large["visible_hi"], large["outer_hi"]), (1446, 2000))
        self.assertEqual(large["full"], feed.UNKNOWN)
        other = dict(rows[-1], delay_ms=100, arrival_ns=rows[-1]["signal_ns"] + 100_000_000)
        with self.assertRaisesRegex(ValueError, "^STOP"):
            api.joint(rows[:-1] + [other])
