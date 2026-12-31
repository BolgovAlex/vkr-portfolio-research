import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.resolve()))
import joint as j


class Cross(unittest.TestCase):
    def setUp(self):
        self.end = "2019-12-31"
        self.t = "2020-01-31"
        self.at = "2020-01-31T19:00:00+00:00"

        def example(v):
            return {
                "full": True,
                "identified": True,
                "eight": True,
                "leaving": v is None,
                "versions": {k: v if k == "snapshot" else None for k in j.feed.NAMES},
            }

        self.ex = {"one": example(0.1), "out": example(None)}
        self.s02 = {
            k: {"value": -0.1, "label_end_date": self.end, "available_at_utc": self.at}
            for k in self.ex
        }
        self.units = {
            "quantity_ok": True,
            "value_ok": True,
            "old_full_price_path": True,
            "old_holder_multiplier": 1,
        }
        self.claims = {
            "old_quantity": 1,
            "basis": "OK",
            "cash_terms_unresolved": [],
            "events": [
                {
                    "ownership": "OLD_HOLDER",
                    "kind": "dividend",
                    "amount_usd": 0,
                    "payable_on": "2020-02-01",
                }
            ],
        }

    def test_conflict(self):
        c = j.stats(self.ex, self.s02)
        self.assertEqual(c["gain_exits"], 1)
        self.assertEqual([j.sample(c, m).known for m in j.MODES], [1, 2, 1])
        self.assertEqual(j.sample(c, "all").conflict, 1)
        with self.assertRaises(ValueError):
            j.stats(self.ex, {})

    def test_late(self):
        self.s02["one"]["available_at_utc"] = "2020-01-31T19:00:01+00:00"
        p = self.ex, self.s02, self.s02["one"], j.stats(self.ex, self.s02)
        x = j.cutoff(p, self.t, self.at)
        self.assertEqual(x["gain"], 1)
        self.assertEqual(x["all_conflict"], 0)
        self.assertEqual(j.cutoff(p, self.t, None)["sources"], 0)
        self.assertEqual(
            j.cutoff(p, self.end, "2019-12-31T21:00:00+00:00")["sources"], 0
        )

    def test_transfer(self):
        def status(complete=True):
            return j.joint_status(self.units, self.claims, complete)

        self.assertEqual(status(), (True, True, True))
        self.assertEqual(status(False), (False, False, False))
        self.claims["events"][0]["amount_usd"] = None
        self.assertEqual(status(), (True, True, False))
        self.units["value_ok"] = False
        self.assertEqual(status(), (True, False, False))
        self.claims["old_quantity"] = 2
        self.assertEqual(status(), (False, False, False))

    def test_old_position_without_new_anchor(self):
        self.units.update(quantity_ok=None, value_ok=None)
        self.claims["cash_terms_unresolved"] = [self.t]
        self.assertEqual(j.holder(self.units, self.claims, True), "same")
        self.assertEqual(
            j.joint_status(self.units, self.claims, True), (False, False, False)
        )
        self.assertEqual(j.holder(self.units, self.claims, False), "calendar_gap")
        self.claims["old_quantity"] = 3
        self.assertEqual(j.holder(self.units, self.claims, True), "conflict")
        self.units["old_holder_multiplier"] = None
        self.assertEqual(j.holder(self.units, self.claims, True), "rights_only")

    def test_constant_members(self):
        ages, n = j.advance({}, set(range(8)))
        self.assertEqual(n, 1)
        ages, n = j.advance(ages, set(range(1, 10)))
        self.assertEqual(n, 1)
        ages, n = j.advance(ages, set(range(1, 9)))
        self.assertEqual(n, 2)
        self.assertEqual(j.advance(ages, set()), ({}, 0))

    def test_boundary(self):
        f = {
            "start": "2020-01-31",
            "day": "2020-02-28",
            "nominal": [],
            "actions": [],
            "span": ["2020-01-31", "2020-02-03", "2020-02-28"],
        }
        later = {
            "start": f["day"],
            "span": [f["day"], "2020-03-02", "2020-03-03"],
            "nominal": [],
            "actions": [{"day": "2020-03-02"}, {"day": "2020-03-03"}],
        }
        self.assertEqual(j.segment(f, later)[-1], [{"day": "2020-03-02"}])
        with self.assertRaises(ValueError):
            j.segment(f, None)
