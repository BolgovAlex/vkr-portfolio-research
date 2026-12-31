import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))

from r139.results.sol_4.app import request_data
from r140 import feed
from r140.results.sol_4.api import release
from r140.results.sol_4.app import evaluate, file_result, read_json
from r140.results.sol_4.run import window_counts

EXAMPLES = HERE.parents[2] / "r139/results/sol_4/examples"


def single(c, w, e="0"):
    return {
        "capital_usd": 100000, "e": e,
        "positions": [{"label": "X", "c": c, "w": w, "price": "20"}],
    }


def mixed():
    s = feed.previous.candidate(
        ("0", "0.105", "0.08", "0"), 0,
        ("0.07", "0.105", "0.02", "0.02"), (10, 1, 20, 20),
    )
    return feed.prepare(s)


class ReleaseTest(unittest.TestCase):
    def test_application_edge_at_the_last_share(self):
        partial = EXAMPLES / "partial.json"
        wait = file_result(partial, HERE / "examples/wait.json")
        self.assertEqual(wait["status"], "WAIT")
        self.assertEqual(wait["reasons"], ["SALE_GOAL_LIMIT"])
        self.assertNotIn("buys", wait)
        self.assertEqual(wait["remaining_sales"], [{"label": "Продажа B", "remaining": 1}])
        self.assertEqual(wait["additional_confirmation"], {
            "sales": [{"label": "Продажа B", "additional": 1}],
        })
        result = file_result(partial, HERE / "examples/release.json")
        self.assertEqual((result["status"], result["buys"], result["remaining_sales"]), (
            "RELEASE", [{"label": "Покупка A", "quantity": 700}], [],
        ))
        _, _, s = request_data(read_json(partial))
        t = feed.prepare(s)
        self.assertTrue(feed.permit(t, (1,), "risk"))
        self.assertEqual(release(t, (299,)), {"status": "WAIT", "buys": ()})
        self.assertEqual(release(t, (300,)), {"status": "RELEASE", "buys": ((0, 700),)})

    def test_partial_release_and_index_order(self):
        t = mixed()
        self.assertEqual(t["sell"], (1, 2))
        self.assertEqual(t["amounts"], (506, 300))
        self.assertEqual(release(t, (503, 300))["status"], "WAIT")
        self.assertEqual(release(t, (504, 300)), {"status": "RELEASE", "buys": ((0, 700), (3, 100))})
        for bad in ((504,), (504, 301), (504, -1), (504.0, 300), (True, 300), [504, 300]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                release(t, bad)

    def test_missing_is_distinct_from_zero(self):
        p = read_json(EXAMPLES / "partial.json")
        missing = evaluate(p, {"e_confirmed": True, "sales": []})
        zero = evaluate(p, {"e_confirmed": True, "sales": [{"label": "Продажа B", "confirmed": 0}]})
        self.assertEqual((missing["status"], missing["missing_sales"]), ("UNKNOWN", ["Продажа B"]))
        self.assertEqual((zero["status"], zero["remaining_sales"][0]["remaining"]), ("WAIT", 300))
        self.assertNotIn("buys", zero)

    def test_invalid_confirmation_rows(self):
        p = read_json(EXAMPLES / "partial.json")
        valid = {"label": "Продажа B", "confirmed": 0}
        for sales, code in (
            ([valid, valid], "DUPLICATE_LABEL"),
            ([{"label": "X", "confirmed": 0}], "UNKNOWN_LABEL"),
            ([{"label": "Покупка A", "confirmed": 0}], "LABEL_WITHOUT_SALE"),
            ([valid | {"confirmed": 301}], "EXCESS_QUANTITY"),
            ([valid | {"confirmed": 1.5}], "INVALID_QUANTITY"),
            ([valid | {"confirmed": True}], "INVALID_QUANTITY"),
        ):
            with self.subTest(code=code):
                result = evaluate(p, {"e_confirmed": True, "sales": sales})
                self.assertEqual((result["status"], result["reasons"]), ("STOP", [code]))
                self.assertNotIn("buys", result)

    def test_e_and_one_sided_packages(self):
        buyer = single("0", "0.04", "0.02")
        self.assertEqual(evaluate(buyer, {})["reasons"], ["MISSING_E_CONFIRMATION"])
        waiting = evaluate(buyer, {"e_confirmed": False})
        self.assertEqual(waiting["status"], "WAIT")
        self.assertEqual(waiting["additional_confirmation"], {"e_confirmed": True})
        self.assertNotIn("buys", waiting)
        result = evaluate(buyer, {"e_confirmed": True})
        self.assertEqual((result["status"], result["buys"]), ("RELEASE", [{"label": "X", "quantity": 200}]))
        seller = evaluate(single("0.05", "0.02"), {"sales": [{"label": "X", "confirmed": 0}]})
        self.assertEqual((seller["status"], seller["remaining_sales"]), (
            "NO_BUYS", [{"label": "X", "remaining": 150}],
        ))
        self.assertEqual(evaluate(single("0", "0"), {})["status"], "NO_BUYS")
        self.assertEqual(evaluate(read_json(EXAMPLES / "refusal.json"), {})["status"], "STOP")

    def test_counter_counts_buy_rows_and_keeps_probes_separate(self):
        t = mixed()
        t["state"].update(day="2019-05-31", end="2019-06-28")
        calendar = [("2019-05-31", "2019-06-28")]
        summary, packages, phases = window_counts(iter((t,)), calendar)
        self.assertEqual(summary["scope"], dict(signals=1, strict_signals=1, strict_mixed=1, late_mixed=0))
        self.assertEqual(summary["strict_partial"], dict(dates=1, buy_rows=None))
        self.assertEqual(packages[0]["buy_rows_after_full"], 2)
        strict = {r["phase"]: r["dates"] for r in phases if r["window"] == "strict"}
        self.assertEqual(strict, dict(NOW=0, PARTIAL=1, FULL=0, FIRST_SHARE_OPENS=0, LAST_SHARE_BLOCKS=1))


if __name__ == "__main__":
    unittest.main()
