from fractions import Fraction as Q
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r171 import feed
from api import _stage_batches, batches


def scenario(old, goal, returns, first, second, status="BASE"):
    paths = dict.fromkeys(feed.LAWS, (tuple(map(Q, returns)),))
    book = feed.previous.frame(tuple(map(Q, old)), Q(0), tuple(map(Q, goal)))
    feed.previous.decide(book, paths, lambda *_: None)
    book["route"] = {"status": status, "legs": [{"order": first}, {"order": second}]}
    return {"ready": True, "paths": paths, "books": dict.fromkeys(feed.BOOKS, book)}


class BatchesTest(unittest.TestCase):
    def test_booking_boundary_separates_two_three_ticket_stages(self):
        row = scenario((0, 0, 0, "0.9"), ("0.06", "0.06", "0.06", 0), (0, 0, 0, 0),
                       [0, 1, 2], [0, 1, 2])
        result = batches([row, {"ready": False}])["H"]
        self.assertEqual(result, {
            "active": 1, "base": 1, "route": 0, "stop": 0, "unknown": 0,
            "tickets": 6, "batches2": 4, "batches4": 2, "saved": 1, "improved4": 1,
            "unsafe_block": 0,
        })

    def test_route_order_is_preserved_and_joint_send_fails(self):
        row = scenario((0, 0), ("0.08", "0.08"), (-1, "0.5"), [1, 0], [], "ROUTE")
        stage = feed.Stage(row["books"]["H"], row["paths"], 0)
        self.assertEqual(stage.order, (0, 1))
        self.assertTrue(all(stage.safe(m) for m in (0, 2, 3)))
        self.assertFalse(stage.safe(1))
        self.assertEqual(_stage_batches(stage, [1, 0]), (2, 2, 2, True))
        with self.assertRaises(ValueError):
            _stage_batches(stage, [0, 1])

    def test_two_risky_fills_fail_even_when_all_single_fills_pass(self):
        row = scenario((0, 0, 0), ("0.06", "0.03", "0.03"), ("0.5", -1, -1), [0, 1, 2], [])
        stage = feed.Stage(row["books"]["H"], row["paths"], 0)
        self.assertTrue(all(stage.safe(m) for m in (0, 1, 2, 4, 7)))
        self.assertFalse(stage.safe(6))
        self.assertEqual(_stage_batches(stage, [0, 1, 2]), (3, 2, 2, True))

    def test_empty_plan_and_refused_packages_do_not_send(self):
        row = scenario((0,), (0,), (0,), [], [])
        refused = {
            "ready": True,
            "books": {key: {"route": {"status": state}} for key, state in
                      (("H", "STOP"), ("M", "UNKNOWN"), ("B", "STOP"))},
        }
        result = batches([row, refused])
        for book in feed.BOOKS:
            self.assertEqual(result[book]["tickets"], 0)
            self.assertEqual(result[book]["batches4"], 0)
        self.assertEqual(result["H"]["stop"], 1)
        self.assertEqual(result["M"]["unknown"], 1)


if __name__ == "__main__":
    unittest.main()
