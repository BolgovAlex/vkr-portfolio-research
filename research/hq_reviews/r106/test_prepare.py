"""Проверки разделения входов и неодинаковых знаменателей"""

import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

spec = spec_from_file_location("prepare", Path(__file__).with_name("prepare.py"))
q = module_from_spec(spec)
spec.loader.exec_module(q)


class Slices(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = q.read(q.PREV / "shared/funnel.csv")
        cls.reference = q.read(q.HERE / "reference/counts.csv")
        cls.flow = q.read(q.HERE / "reference/changes.csv")
        outputs = q.PREV / "acceptance/output"
        cls.ledger = q.read(outputs / "ledger.csv")[:1]
        cls.details = [
            s
            for s in q.read(outputs / "orders.csv.gz")
            if (s["mode"], s["model"], s["step"]) == ("NEXT", "H", "0")
        ]

    def test_early(self):
        rows = q.coverage(self.base, self.reference)
        self.assertEqual((rows[0]["h60"], rows[0]["x60"]), ("", "0"))
        self.assertEqual(q.coverage(self.base[:39], self.reference[:39]), rows[:39])
        with self.assertRaisesRegex(ValueError, "missing"):
            q.coverage([self.base[0] | {"h60": "0"}], self.reference[:1])

    def test_excess(self):
        with self.assertRaisesRegex(ValueError, "extra"):
            q.coverage(
                self.base[:39],
                self.reference[:38] + [self.reference[38] | {"extra_both": "999"}],
            )

    def test_final(self):
        h = q.coverage(self.base, self.reference)
        changes = q.transitions(h, self.flow)
        self.assertEqual(
            (len(changes), changes[-1]["next_signal"]), (599, h[-1]["signal"])
        )
        with self.assertRaisesRegex(ValueError, "change"):
            q.transitions(h, self.flow[:-1] + [self.flow[-1] | {"arrivals": "10000"}])

    def test_outcome(self):
        baseline = q.packages(self.ledger, self.details)
        changed = q.packages(
            [
                r | {"cash": "0", "nav_after": "-1", "trade80": "-2"}
                for r in self.ledger
            ],
            [
                r | {"filled": "999", "price": "7", "close": "", "after": "999"}
                for r in self.details
            ],
        )
        self.assertEqual(baseline, changed)
        self.assertFalse(
            {"filled", "price", "close", "after", "earned"} & baseline[1][0].keys()
        )

    def test_unfunded(self):
        with self.assertRaisesRegex(ValueError, "balance"):
            q.packages([self.ledger[0] | {"opening": "1"}], self.details)

    def test_keys(self):
        with self.assertRaisesRegex(ValueError, "keys"):
            q.packages(self.ledger, self.details + self.details[:1])
