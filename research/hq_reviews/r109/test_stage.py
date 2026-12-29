import unittest
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import patch

s = spec_from_file_location("r109", Path(__file__).with_name("stage.py"))
app = module_from_spec(s)
s.loader.exec_module(app)


class Phases(unittest.TestCase):
    def setUp(self):
        self.p = dict(
            nav=100000000,
            opening=89000000,
            rows={
                "A": dict(old=2, mark=500, sent=-1, limit=495),
                "B": dict(old=1, mark=100, sent=-1, limit=100),
                "C": dict(old=0, mark=250, sent=5, limit=251),
            },
        )
        self.plan = dict(
            problem=self.p,
            sell={"A": -1, "B": -1},
            allowed={"C": 3},
            required=("A",),
            reserve=7532250,
        )

    def test_exact_sale(self):
        sales, status = app.first_phase(self.plan, {"A": 495, "B": 99})
        self.assertEqual(status, "ADMITTED")
        self.assertEqual(sales["filled"], {"A": -1})

    def test_wrong_sale(self):
        sales, status = app.first_phase(self.plan, {"A": 494, "B": 100})
        self.assertEqual(status, "SALE_FAILED")
        self.assertEqual(sales["filled"], {"B": -1})

    def test_without_guarantee(self):
        plan = {**self.plan, "required": None, "allowed": {}}
        sales, status = app.first_phase(plan, {"A": 495, "B": 100})
        self.assertEqual(status, "NO_GUARANTEE")
        self.assertEqual(len(sales["filled"]), 2)

    def test_missing_sale(self):
        with self.assertRaisesRegex(ValueError, "UNKNOWN"):
            app.first_phase(self.plan, {"A": 495})

    def test_certified(self):
        reduced = app.choice.proposed(self.p, {"C": 3})
        proof = app.choice.certify(reduced, 1)
        app.test_limits(reduced, {"C": 3}, self.plan["sell"], ("A",), proof)
        with self.assertRaisesRegex(ValueError, "STOP"):
            app.test_limits(reduced, {"C": 3}, self.plan["sell"], ("B",), proof)

    def test_blocked_prices(self):
        later = {"step": 1, "prices": {"A": 494, "B": 100}, "units": {}, "close": {}}
        with patch.object(app, "combine", return_value=(None,) * 4):
            answer = app.execute({"step": 1}, self.plan, later, {})
        self.assertEqual(answer[-2], "SALE_FAILED")
        self.assertNotIn("C", answer[-1])

    def test_unknown_after_sale(self):
        known = {}
        with patch.object(app, "combine", side_effect=ValueError("UNKNOWN close")):
            with self.assertRaises(ValueError):
                app.execute(
                    {"step": 1},
                    self.plan,
                    dict(step=1, prices={"A": 495, "B": 100}, units={}, close={}),
                    known,
                )
        self.assertEqual(known["sales"]["filled"], self.plan["sell"])

    def test_failed_cap(self):
        p = dict(
            nav=100_000_000_000,
            opening=89_900_000_000,
            rows={"A": dict(old=1010, mark=1000, sent=-11, limit=999)},
        )
        self.assertEqual(app.choice.decide(p, 1)["action"]["required"], ("A",))
        self.assertLess(app.d.position(p, {}, {})["s10"], 0)
        self.assertGreaterEqual(app.d.position(p, {"A": -11}, {"A": 999})["s10"], 0)
