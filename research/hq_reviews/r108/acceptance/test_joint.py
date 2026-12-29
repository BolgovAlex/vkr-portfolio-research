"""Проверка очередности, ничьих, пропусков и ограничений на одном пакете"""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import unittest

s = spec_from_file_location("r108_joint", Path(__file__).with_name("joint.py"))
j = module_from_spec(s)
s.loader.exec_module(j)


class Joint(unittest.TestCase):
    def test_select_small(self):
        p = j.d.example("H", 52)
        cases, buy, rank = j.envelopes(p)
        for k, chosen, q in [(1, ("T104",), 166), (2, ("T101", "T104"), 335)]:
            answer = j.app.decide(p, k)
            self.assertEqual(chosen, j.winner(cases, k))
            self.assertEqual(answer["action"]["keep"], q)
            self.assertEqual(
                answer["guarantee"], j.verify(p, answer["action"], chosen, cases, buy)
            )
            self.assertNotIn(tuple(sorted(rank[:k])), cases)
            self.assertEqual(j.app.rules.baseline(p, k)["status"], "STOP")

    def test_tied(self):
        rows = {
            k: dict(
                old=1,
                mark=900,
                sent=-1 if k in "AB" else 0,
                limit=900 if k in "AB" else None,
            )
            for k in "ABCDEFGH"
        }
        rows["X"] = dict(old=0, mark=900, sent=1, limit=900)
        p = dict(nav=100000000, opening=28000000, rows=rows)
        a = j.app.decide(p, 2)
        self.assertEqual(a["action"]["required"], ("A",))
        self.assertEqual(j.winner(j.envelopes(p)[0], 2), ("A",))
        self.assertEqual(j.app.decide(p, 0)["action"]["keep"], 0)

    def test_zero_margin(self):
        p = dict(
            nav=99_991_044,
            opening=80_291_044,
            rows={
                "A": dict(old=0, mark=50, sent=1, limit=249),
                "B": dict(old=0, mark=100, sent=9, limit=100),
                "S_BIG": dict(old=1, mark=980, sent=-1, limit=980),
                "S_SMALL": dict(old=10, mark=99, sent=-1, limit=99),
            },
        )
        report = j.app.decide(p, 1)
        self.assertEqual(report["action"]["buys"], {"A": 1})
        self.assertEqual(report["guarantee"]["s10"], 0)
        self.assertEqual(j.app.rules.baseline(p, 1)["buys"], {"B": 9})
        candidates, buy, rank = j.envelopes(p)
        with self.assertRaisesRegex(ValueError, "граница очереди"):
            j.verify(
                p, j.app.rules.baseline(p, 1), j.winner(candidates, 1), candidates, buy
            )

    def test_custom(self):
        p = dict(
            nav=100000000,
            opening=89000000,
            rows={
                "A": dict(old=2, mark=500, sent=-1, limit=495),
                "B": dict(old=1, mark=100, sent=-1, limit=100),
                "C": dict(old=0, mark=250, sent=5, limit=251),
            },
        )
        self.assertEqual(j.app.decide(p, 0)["action"]["status"], "STOP")
        r = j.app.decide(p, 1)
        self.assertEqual(r["action"]["buys"], {"C": 3})
        self.assertEqual(r["action"]["required"], ("A",))
        self.assertEqual(j.app.decide(p, 999), r)

    def test_unknown(self):
        p = j.d.example("B", 1)
        p["rows"][min(p["rows"])]["mark"] = None
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            j.app.decide(p, 1)

    def test_stop(self):
        with self.assertRaisesRegex(ValueError, "STOP"):
            j.app.decide(j.d.example("M", 1), True)
        with self.assertRaisesRegex(ValueError, "STOP"):
            j.app.decide(j.d.example("M", 1), -1)

    def test_tail(self):
        self.assertEqual(j.run_length([3000, 2999, 3010, 3000], 3000), 2)
        self.assertEqual(j.run_length([2999], 3000), 0)
        self.assertEqual(j.run_length([3000] * 60, 3000), 60)
