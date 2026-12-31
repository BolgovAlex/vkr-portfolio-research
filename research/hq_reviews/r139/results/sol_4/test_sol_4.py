import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from r139 import feed
from r139.results.sol_4.api import ticket
from r139.results.sol_4.app import evaluate, file_result, request_data
from r139.results.sol_4.run import cap_effect, study


def read_example(name):
    with (HERE / "examples" / f"{name}.json").open(encoding="utf-8") as stream:
        return json.load(stream, parse_float=Decimal)


class OrdersTest(unittest.TestCase):
    def test_partial_and_one_share_at_frozen_limit(self):
        partial = read_example("partial")
        _, _, s = request_data(partial)
        self.assertEqual(ticket(s, "lock"), {
            "status": "ORDERS", "delta": (700, -300, 0, 0), "buys": 1, "sells": 1,
        })
        self.assertEqual(cap_effect(s), (True, True, False))
        self.assertTrue(all(feed.checks(s).values()))
        target = (s["target"][0] + 1, *s["target"][1:])
        self.assertEqual(
            [key for key, passed in feed.checks(dict(s, target=target)).items() if not passed],
            ["individual"],
        )

        result = evaluate(partial)
        self.assertEqual(result["rows"][2], {
            "label": "Прежняя без цены", "state": "FROZEN", "price_usd": None,
            "before": None, "target": None, "signed_order": 0,
        })
        self.assertEqual(result["rows"][3]["target"], 0)
        self.assertEqual(result["cash"], {
            "opening_low_usd": "80003", "opening_high_usd": "90000", "paid_usd": "7014.007",
            "free_low_usd": "72988.993", "free_high_usd": "82985.993",
            "pending_usd": "7984.008", "nav_usd": "99970.001",
        })

    def test_refusal_hides_candidate(self):
        refusal = read_example("refusal")
        _, _, s = request_data(refusal)
        self.assertTrue(any(s["delta"]))
        self.assertEqual(ticket(s, "lock"), {"status": "STOP", "delta": None, "buys": 0, "sells": 0})
        r = file_result(HERE / "examples" / "refusal.json")
        self.assertEqual(set(r), {"mode", "status", "reasons", "restrictions"})
        self.assertEqual(r["status"], "STOP")
        self.assertEqual(r["reasons"], ["FROZEN_ABOVE_GOAL"])

    def test_skipped_buy_and_e_do_not_count_as_orders(self):
        s = feed.candidate([0], "1/20", ["1/10"], [None])
        empty = dict(status="EMPTY", delta=(0,), buys=0, sells=0)
        self.assertEqual(ticket(s, "skip"), empty)
        self.assertEqual(ticket(s, "lock"), empty)
        self.assertEqual(ticket(s, "complete")["status"], "STOP")

    def test_windows_and_incomplete_calendar(self):
        _, _, old = request_data(read_example("partial"))
        s = dict(old, day="2019-05-31", end="2019-06-28", ready=True)
        s2 = dict(old, day=s["end"], end="2019-07-31", ready=False)
        days = [(q["day"], q["end"]) for q in (s, s2)]
        summary, rows, caps = study(iter((s, s2)), days)
        self.assertEqual(summary["scope"], dict(signals=2, ready=1, strict_signals=1, strict_ready=1))
        self.assertEqual(summary["strict_old"], dict(signals=1, additional_active_lock=1))
        lock = next(r for r in rows if (r["window"], r["group"], r["mode"]) == ("late", "old", "lock"))
        self.assertEqual(
            tuple(lock[k] for k in ("orders", "buys", "sells", "skipped_buys", "frozen_old")),
            (1, 1, 1, 1, 1),
        )
        self.assertEqual([r["limited_with_orders"] for r in caps], [1, 1])
        summary, _, _ = study(iter((s,)), days)
        self.assertEqual(summary["status"], "STOP")
        self.assertEqual(summary["scope"]["signals"], 1)


if __name__ == "__main__":
    unittest.main()
