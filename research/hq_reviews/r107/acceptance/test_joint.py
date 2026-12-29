"""Содержательные проверки интеграции"""

import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

spec = spec_from_file_location("joint", Path(__file__).with_name("joint.py"))
j = module_from_spec(spec)
spec.loader.exec_module(j)


class Joint(unittest.TestCase):
    def test_examples(self):
        for model, t, status, required in [
            ("H", 0, "STOP", None),
            ("M", 1, "FREE", ()),
            ("M", 3, "CONDITIONAL", ("T004",)),
        ]:
            p = j.d.example(model, t)
            g = j.app.decide(p)["original"]
            self.assertEqual((g["status"], g["required"]), (status, required))
            self.assertEqual(g, j.exhaustive(p)[0])

    def test_continue(self):
        p = j.d.example("H", 6)
        g = j.app.decide(p)["II"]["action"]
        self.assertEqual(g["buys"], dict(T013=1, T015=1, T016=1, T017=240))
        self.assertEqual(j.check_queue(p, "II", g), 242)
        with self.assertRaisesRegex(ValueError, "лишняя доступная акция"):
            j.check_queue(p, "II", j.d.prefix(p, "II"))

    def test_drop_when_already_over(self):
        p = j.d.example("H", 1)
        self.assertIsNone(j.app.decide(p)["I"]["action"]["keep"])
        self.assertEqual(j.app.decide(p)["II"]["action"]["keep"], 2684)

    def test_own_sale(self):
        rows = dict(
            A=dict(old=1, mark=1000, sent=-1, limit=1000),
            B=dict(old=1, mark=500, sent=-1, limit=500),
            C=dict(old=0, mark=900, sent=1, limit=900),
        )
        p = dict(nav=100000000, opening=85000000, rows=rows)
        self.assertEqual(j.app.decide(p)["original"]["required"], ("A",))
        self.assertEqual(j.exhaustive(p)[0], j.app.confirmations(p))
        self.assertLess(j.d.position(p, {"B": -1}, {"B": 500})["s10"], 0)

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
        self.assertEqual(j.app.confirmations(p)["required"], ("A",))
        self.assertEqual(j.app.confirmations(p), j.exhaustive(p)[0])

    def test_counts(self):
        self.assertEqual(j.run_length([10, 8, 2, 7, 9], 7), 2)
        self.assertEqual(j.run_length([9, 9], 10), 0)
        self.assertEqual(j.run_length([10, 10], 10), 2)
