from math import factorial
import unittest

from api import _permutations, count_orders, feed


Q = feed.Q


def forecast(h, b=None):
    return {"H": (tuple(map(Q, h)),), "B": (tuple(map(Q, h if b is None else b)),)}


def state(z, c=None, status="BASE", first_bad=None):
    z = tuple(map(Q, z))
    c = (Q(0),) * len(z) if c is None else tuple(map(Q, c))
    book = feed.previous.frame(c, Q(0), z)
    book.update(status="PROP", chosen=book["prop"])
    book["route"] = {
        "status": status,
        "legs": (
            {"status": status, "first_bad": first_bad},
            {"status": "BASE", "first_bad": None},
        ),
    }
    return book


def active(book, paths):
    return {"ready": True, "books": dict.fromkeys(feed.BOOKS, book), "paths": paths}


class CountTests(unittest.TestCase):
    def test_dead_end_after_safe_largest_purchase(self):
        book = state((".09", ".08", ".08"), status="ROUTE", first_bad=2)
        paths = forecast(("-.5", "-.5", ".5"), ("-.5", ".5", "-.5"))
        stage = feed.Stage(book, paths, 0)
        self.assertTrue(stage.safe(0b001))
        self.assertFalse(stage.safe(0b011))
        self.assertFalse(stage.safe(0b101))
        self.assertTrue(stage.safe(0b110) and stage.safe(stage.full))
        self.assertEqual(_permutations(stage), 2)
        counts = count_orders((active(book, paths),))["H"]
        self.assertEqual(counts, dict(
            active=1, base=0, route=1, stop=0, unknown=0,
            small=2, large=0, none=0, some=1, all=1,
            unique=0, less_half=1, rescued=1, two_phase_ok=1,
        ))

    def test_one_of_two_is_unique_and_exactly_half(self):
        book = state((".08", ".08"))
        paths = forecast((".5", "-1"))
        stage = feed.Stage(book, paths, 0)
        self.assertEqual(_permutations(stage), 1)
        counts = count_orders((active(book, paths),))["H"]
        self.assertEqual((counts["some"], counts["unique"], counts["less_half"], counts["rescued"]), (1, 1, 0, 0))

    def test_stop_does_not_skip_second_leg(self):
        book = state((".08", ".08"), c=(".08", "0"), status="STOP", first_bad=0)
        paths = forecast(("-.75", ".5"))
        first, second = (feed.Stage(book, paths, index) for index in (0, 1))
        self.assertTrue(first.safe(first.full))
        self.assertEqual((_permutations(first), _permutations(second)), (0, 1))
        counts = count_orders((active(book, paths), {"ready": False}))["H"]
        self.assertEqual((counts["stop"], counts["small"], counts["none"], counts["all"], counts["two_phase_ok"]), (1, 2, 1, 1, 0))

    def test_empty_leg_requires_a_safe_start(self):
        book = state((".08",), c=(".08",))
        self.assertEqual(_permutations(feed.Stage(book, forecast(("-.625",)), 0)), 1)
        self.assertEqual(_permutations(feed.Stage(book, forecast(("-.75",)), 0)), 0)

    def test_twelve_orders_counted_and_thirteen_left_separate(self):
        small = state((".04",) * 12)
        paths = forecast(("0",) * 12)
        self.assertEqual(_permutations(feed.Stage(small, paths, 0)), factorial(12))
        large = state((".04",) * 13)
        counts = count_orders((active(large, forecast(("0",) * 13)),))["H"]
        self.assertEqual((counts["small"], counts["large"], counts["all"], counts["two_phase_ok"]), (1, 1, 1, 0))
