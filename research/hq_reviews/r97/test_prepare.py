from copy import deepcopy
from unittest import TestCase

from prepare import build, check


class Projection(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.book = build("2019", "H")

    def reject(self, fn):
        sample = deepcopy(self.book)
        fn(sample)
        with self.assertRaises(ValueError):
            check(sample)

    def test_calendar(self):
        self.reject(lambda b: b["daily"].pop(0))

    def test_scope(self):
        self.reject(lambda b: b.update(synthetic=False))

    def test_same_mark_in_base(self):
        self.reject(lambda b: b["orders"][0].update(price_cents=2))

    def test_missing_order(self):
        self.reject(lambda b: b["orders"].pop())

    def test_earned_once(self):
        self.reject(lambda b: b["claims"][0].update(amount_micro=1))

    def test_known_zero(self):
        self.assertTrue(any(v["amount_micro"] == 0 for v in self.book["claims"]))
        check(self.book)
