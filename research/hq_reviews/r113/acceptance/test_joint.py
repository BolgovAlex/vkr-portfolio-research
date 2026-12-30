import importlib.util
import json
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "joint", Path(__file__).with_name("joint.py")
)
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


class Joint(unittest.TestCase):
    def setUp(self):
        self.state = {
            "step": 71,
            "cash": 100000000000,
            "marks": {},
            "old": {},
            "claims": {},
        }

    def test_decision_is_prior(self):
        with patch.object(m.app._engine().tape, "outcome", side_effect=AssertionError):
            ticket = m.app.decide(72, "H", self.state)
        self.assertEqual(len(ticket["initial"]), 8)
        self.assertEqual(ticket["target"]["T322"], 707)
        self.assertEqual(ticket["allowed"]["T322"], 130)
        self.assertEqual(ticket["reserve"], 51847279519)
        self.assertNotIn("next_state", ticket)

    def test_state(self):
        state = json.loads(
            (m.ROLES / "sol_2/output/alternative_state.json").read_text()
        )
        for data in (
            {**state, "step": 302},
            {**state, "marks": {"T002": 961}},
            {**state, "claims": {"302/D/T002": 12500000}},
        ):
            with self.assertRaises(ValueError):
                m.app.decide(302, "H", data)

    def test_order_changes(self):
        rows = list(m.rows("shared/orders.csv.gz"))
        orders = [r for r in rows if r["model"] == "H" and r["step"] == "72"]
        row = next(
            r
            for r in m.rows("shared/ledger.csv.gz")
            if r["model"] == "H" and r["step"] == "72"
        )
        self.assertEqual(m.execution.costs(orders)[2], 15536769)
        self.assertEqual(m.money.check_step(row, orders)[-1], 100693863231)
        with self.assertRaises(ValueError):
            m.money.check_step({**row, "claims": "1"}, orders)
        with self.assertRaises(ValueError):
            m.execution.costs([*orders, orders[0]])

    def test_block_continuity(self):
        part = [
            r
            for r in m.rows("shared/ledger.csv.gz")
            if r["model"] == "H" and int(r["step"]) < 84
        ]
        self.assertEqual(m.blocks.block(part)[0], 100000000000)
        part[1]["nav"] = "100000000000"
        with self.assertRaises(ValueError):
            m.blocks.block(part)

    def test_selection_before_observation(self):
        batch = [
            {"key": f"T{i:03}", "step": "72", "h_sum": "1", "b": "3/5"}
            for i in reversed(range(500))
        ]
        expected = [f"T{i:03}" for i in range(8)]
        self.assertEqual(m.rank.top(batch), (expected, expected))
        batch[-1]["key"] = "T001"
        with self.assertRaises(ValueError):
            m.rank.top(batch)
