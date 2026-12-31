"""Вымышленные планы и точные границы без загрузки истории"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r148 import feed
from r148.results.astra.api import certificate
from r148.results.astra.run import SIGNAL, inspect


def sample(e, a=("0.09", "0.06", "0.03"), c=("0.08", "0", "0")) -> dict:
    return dict(a=tuple(map(Q, a)), c=tuple(map(Q, c)), e=Q(e),
                due=Q("0.75"), remaining=Q("0.75"), plans={})


def given(row, pct, best, clip=None, ray=None) -> dict:
    variants = (best, best if clip is None else clip, best if ray is None else ray)
    group = {k: feed.point(row, tuple(map(Q, q)), pct)
             for k, q in zip(("best", "clip", "ray"), variants, strict=True)}
    row["plans"][pct] = group
    return group


class TestCash(unittest.TestCase):
    def test_strict_improvement_and_plateau(self):
        row = sample("0.88997")
        group = given(row, 0, (".08", ".02", ".01"), (".015",) * 3, (".03", ".02", ".01"))
        self.assertEqual(certificate(row, 0), dict(status="OK", capacity=Q(".17"),
                         retained=Q(".08"), spendable=Q(".11")))
        self.assertEqual([group[k]["stock"] for k in ("clip", "ray", "best")],
                         [Q(".045"), Q(".06"), Q(".11")])
        self.assertTrue(all(min(*p["margins"], p["free"]) == 0 for p in group.values()))
        self.assertTrue(inspect(row, 0)["feasible_flat"])
        for h, y in ((".079", ".109"), (".08", ".11"), (".09", ".11")):
            signal = dict(row, plans={0: dict(best=dict(high=Q(h)))})
            self.assertEqual(certificate(signal, 0)["spendable"], Q(y))

    def test_dry_without_buying_and_stop(self):
        row = sample(".92")
        given(row, 0, (".08", "0", "0"))
        self.assertTrue(inspect(row, 0)["dry_hold"])
        row = sample("1", ("0.05",), ("0",))
        row["remaining"] = Q(".999")
        given(row, 0, ("0",))
        answer = inspect(row, 0)
        self.assertTrue(answer["dry_exit"] and answer["plateau"])
        self.assertFalse(answer["feasible_flat"])
        row["remaining"] += Q(1, 10**18)
        row["plans"][0] = None
        self.assertEqual(inspect(row, 0), dict(status="STOP", capacity=None,
                                              retained=None, spendable=None))

    def test_both_deadlines_and_cash(self):
        row = sample(".89998", (".09", ".05"), (".08", "0"))
        row.update(due=Q(".93406002"), remaining=Q(".93404502"))
        given(row, 0, (".06", ".02"))
        answer = inspect(row, 0)
        self.assertEqual(answer["binding"], "D1+D2+CASH")
        self.assertFalse(answer["plateau"])

    def test_switch_and_first_saturation(self):
        row = sample(".86995")
        # При h = 0,025 одновременно исчерпаны обе ветви, дальше еще растет удержание
        h = Q(1, 40)
        signal = dict(row, plans={0: dict(best=dict(high=h))})
        calc = certificate(signal, 0)
        self.assertEqual(calc["capacity"], calc["spendable"])
        self.assertEqual(calc["capacity"], Q(".075"))
        self.assertEqual(calc["retained"], h)
        given(row, 0, (h, h, h))
        with self.assertRaisesRegex(ValueError, "Не доказан максимум"):
            inspect(row, 0)
        row["due"] = Q(".96152505")
        given(row, 0, (h, h, h))
        answer = inspect(row, 0)
        self.assertEqual(answer["branch"], "BOTH")
        self.assertEqual(answer["binding"], "D1+CASH")
        self.assertFalse(answer["plateau"])

    def test_plateau_after_last_retention_knot(self):
        row = sample(".95997", (".06", ".05"), (".01", "0"))
        # Удержание насыщено при 1%, но деньги исчерпаны только при h = 2%
        given(row, 0, (".02", ".02"))
        first = inspect(row, 0)
        self.assertTrue(first["plateau"])
        self.assertEqual(first["branch"], "BOTH")
        given(row, 0, (".025", ".015"))
        with self.assertRaisesRegex(ValueError, "Выбран не первый потолок"):
            inspect(row, 0)

    def test_partial_and_immediate_proceeds(self):
        row = sample("1", (".08", ".08"), ("0", "0"))
        for pct in (50, 100):
            given(row, pct, row["a"])
            row["clip"] = dict(q=row["a"])
            self.assertTrue(inspect(row, pct)["full"])
        row = sample("1", (".08",) * 8, ("0",) * 8)
        row["plans"][50] = dict(best=dict(high=Q(".08")))
        self.assertEqual(certificate(row, 50)["spendable"], Q(999, 2002))
        self.assertNotIn("r", SIGNAL)
        with self.assertRaises(ValueError):
            certificate(row, False)


if __name__ == "__main__":
    unittest.main()
