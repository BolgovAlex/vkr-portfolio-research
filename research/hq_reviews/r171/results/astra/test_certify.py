"""Вымышленные сигналы с заданными порядками, без поиска пути"""

import sys
import unittest
from fractions import Fraction as Q
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r171 import feed
from r171.results.astra import api
from r171.results.astra.run import _primary

Z = Q(0)
HOLD = Q(".08")
HEDGE = (Q("-.5"), Q(".5"), Q("-.5"))
RISKY = (Q("-.5"), Q("-.5"), Q(".5"))


def leg(status, order, bad=None):
    return dict(status=status, order=order, first_bad=bad, extra=0)


def signal(book, h, b, first, second, omit) -> dict:
    book.update(status="PROP", chosen=book["prop"])
    book["route"] = dict(
        status=feed.resolve([first["status"], second["status"]]),
        legs=[first, second], omit=omit,
    )
    return dict(ready=True, paths=dict(H=h, B=b), books=dict.fromkeys(feed.BOOKS, book))


def split(h=HEDGE, b=HEDGE, first=None, omit=True):
    # Две равные покупки, крупнейшей считается индекс 1, второй этап требует выручки
    e = 1 - HOLD - Q(".06") * (1 + feed.F)
    book = feed.previous.frame((HOLD, Z, Z), e, (HOLD, Q(".04"), Q(".04")))
    return signal(book, (h,), (b,), first or leg("BASE", [1, 2]), leg("BASE", [1, 2]), omit)


class Certificates(unittest.TestCase):
    def test_subgroup_and_payments(self):
        base = split()
        route = split(RISKY, RISKY, leg("ROUTE", [2, 1], 1), False)
        stop = split(HEDGE, RISKY, leg("STOP", None, 1))
        rows = [dict(ready=False, books={}, paths={}), base, route, stop]
        counts = api.certify(rows)["H"]
        self.assertEqual(counts, dict(
            active=3, base=1, route=1, stop=1, unknown=0, certified=2,
            simple_nodes=18, simple_unsafe=2, missed_separate=0,
            omitted_breach=2, subgroup=2, subgroup_ok=1, subgroup_stop=1, subgroup_unknown=0,
        ))
        _primary(rows, counts)
        book = base["books"]["H"]
        self.assertEqual(feed.previous.partial(book, book["chosen"])["cash"], 0)
        final: dict[str, Any] = feed.previous.partial(book, book["d"])
        self.assertLess(final["cash"], 0)
        self.assertGreater(final["cash"] + final["due"], 0)

    def test_unconfirmed_leg_remains_unknown(self):
        # Только проверка обработки переданного статуса, без вывода об исчерпании поиска
        row = split(HEDGE, RISKY, leg("UNKNOWN", None, 1))
        stats = api.certify([row])["M"]
        self.assertEqual((stats["certified"], stats["stop"], stats["subgroup_unknown"]), (0, 0, 1))

    def test_common_threshold_matters(self):
        book = feed.previous.frame((HOLD, Z), Z, (HOLD, Q(".04")))
        h = ((Q("-.5"), 1),) * 40
        b = ((-1, 1),) + ((0, 1),) * 39
        row = signal(book, h, b, leg("STOP", None, 0), leg("BASE", []), True)
        counts = api.certify([row])["H"]
        self.assertEqual(counts["simple_nodes"], 3)
        self.assertEqual(counts["simple_unsafe"], 1)
        self.assertEqual(counts["missed_separate"], 1)
        self.assertEqual((counts["omitted_breach"], counts["subgroup"]), (1, 0))
        self.assertEqual(feed.previous.risk(row["paths"], book["h"]), Q(58, 975))

    def test_inclusive_atom_and_fractional_tail(self):
        self.assertEqual(api._interval((5,) + (0,) * 19, 5), (0, 5))
        self.assertIsNone(api._interval((6,) + (0,) * 19, 5))
        self.assertEqual(api._interval((6, 3) + (0,) * 28, 5), (3, 3))
        self.assertIsNone(api._interval((6, 4) + (0,) * 28, 5))
        self.assertEqual(api._risks(((5,), (5,)), 5), (True, True))

    def test_empty_legs_are_two_nodes(self):
        book = feed.previous.frame((HOLD,), Z, (HOLD,))
        row = signal(book, ((0,),), ((0,),), leg("BASE", []), leg("BASE", []), None)
        counts = api.certify([row])["B"]
        self.assertEqual((counts["simple_nodes"], counts["certified"], counts["omitted_breach"]),
                         (2, 1, 0))

    def test_fractional_fill_on_certified_edges(self):
        row = split(RISKY, RISKY, leg("ROUTE", [2, 1], 1), False)
        book = row["books"]["H"]
        for j, plan in enumerate(book["route"]["legs"]):
            base, change = feed.parts(book, j)
            u = list(base)
            for i in plan["order"]:
                for fraction in (Q(1, 17), Q(1, 2), Q(1)):
                    trial = u.copy()
                    trial[i] += fraction * change[i]
                    state: dict[str, Any] = feed.previous.partial(book, trial)
                    self.assertGreaterEqual(state["cash"] + (state["due"] if j else Z), 0)
                    self.assertLessEqual(feed.previous.risk(row["paths"], state["y"]) + state["fee"],
                                         feed.BUDGET)
                u[i] += change[i]

    def test_reject_unsafe_confirmed_route(self):
        row = split(HEDGE, RISKY, leg("ROUTE", [2, 1], 1))
        with self.assertRaisesRegex(ValueError, "небезопасный узел"):
            api.certify([row])

    def test_wrong_tie_break_rejected(self):
        with self.assertRaisesRegex(ValueError, "пропуск крупнейшей"):
            api.certify([split(omit=False)])


if __name__ == "__main__":
    unittest.main()
