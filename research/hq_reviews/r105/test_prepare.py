"""Контроль причинной границы, переходов состава и ленты TEST"""

import importlib.util
import unittest
from pathlib import Path


def load(name):
    spec = importlib.util.spec_from_file_location(
        name, Path(__file__).with_name(name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


archive = load("prepare")
test = load("fixture")


class Preparation(unittest.TestCase):
    def test_cutoff(self):
        universe = {("A", "one"), ("B", "one")}
        self.assertEqual(
            archive.eligible(universe, [universe] * 60, [universe] * 60), (None, None)
        )
        spells = [universe] * 61
        complete = [universe] * 60 + [set()]
        self.assertEqual(
            archive.eligible(universe, spells, complete), (universe, universe)
        )
        masked = [universe] * 59 + [set(), universe]
        self.assertEqual(archive.eligible(universe, spells, masked), (universe, set()))
        with self.assertRaisesRegex(ValueError, "spell"):
            archive.eligible(universe, spells[:-1] + [set()], complete)

    def test_lost(self):
        state = ("t", set("abcd"), set("bd"), set("a"))
        row = archive.transition(state, set("bcdx"), set("cdx"), set("dx"))
        self.assertEqual(
            tuple(row[k] for k in ("exit", "lost_p", "lost_h", "kept", "incoming")),
            (1, 1, 1, 1, 1),
        )
        self.assertEqual((row["kept_no_close"], row["lost_p_no_close"]), (1, 1))
        self.assertEqual(archive.transition(state, None, None, None)["kept"], "")
        with self.assertRaisesRegex(ValueError, "end mask"):
            archive.transition(state, set("abcd"), set("abcd"), set("d"))

    def test_calendar(self):
        for t in (0, 1, 299, 300, 598):
            current = test.signal(t)
            later = test.outcome(t)
            following = test.signal(t + 1)
            self.assertEqual(len(set(current["active"])), 500)
            self.assertEqual(len(set(current["h"]) & set(current["b"])), 6)
            self.assertEqual(len(set(current["active"]) - set(following["active"])), 2)
            self.assertEqual(later["close"], following["marks"])
        self.assertEqual(test.outcome(0)["prices"]["T000"], 700)
        self.assertEqual(test.outcome(0)["units"]["T000"], 50000)
        with self.assertRaisesRegex(ValueError, "STOP"):
            test.outcome(600)

    def test_isolation(self):
        test.signal(0)["marks"].clear()
        self.assertEqual(len(test.signal(0)["marks"]), 600)
        self.assertEqual(test.signal(599)["h"][:3], ("T598", "T599", "T000"))
        self.assertEqual(test.initial()["cash"], 100_000_000_000)
