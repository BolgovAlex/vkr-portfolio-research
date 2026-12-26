"""Кассовое тождество, пороги и сверка сохраненных строк"""
from fractions import Fraction
import json
from pathlib import Path
import sys
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r26.results.astra.intake import Packet
from research.hq_reviews.r35.results.sol_1 import feasibility as f
from research.hq_reviews.r35.results.sol_1.test_sol_1 import january_report, make_input
from research.hq_reviews.r36.results.sol_1 import run
from research.hq_reviews.r36.results.sol_1.breakdown import breakdown


EPS = Fraction(1, 1_000_000)
UNIT = Fraction("105.0315")


def example(cash, first=3, second=2):
    slot, bound = make_input(cash)
    report = january_report(bound, first=first, second=second)
    return breakdown(slot, bound, report, lock_sha256=report["packet_lock_sha256"],
                     targets_sha256=report["targets_sha256"])


class RoundingTests(unittest.TestCase):
    def test_without_buys_scale_is_one_and_all_cash_is_surplus(self):
        result = example(25, first=0, second=0)
        self.assertEqual((result["status"], result["scale"]), ("PASS", "1"))
        self.assertEqual((result["required_full_cash_usd"], result["reserve_usd"]), ("0", "0"))
        self.assertEqual((result["discarded_buy_usd"], result["surplus_usd"], result["unused_usd"]), ("0", "25", "25"))
        self.assertEqual([row["action"] for row in result["rows"]], ["UNCHANGED", "UNCHANGED", "EXIT"])
        self.assertEqual(result["rows"][-1]["cash_limited_signed"], -5)
        self.assertTrue(all(row["one_more_affordable"] is None for row in result["rows"]))

    def test_exact_full_reserve_and_one_micro_below(self):
        full = UNIT * 5
        exact = example(full)
        below = example(full - EPS)
        above = example(full + EPS)
        self.assertEqual(Fraction(exact["scale"]), 1)
        self.assertEqual(Fraction(exact["reserve_usd"]), full)
        self.assertEqual(exact["unused_usd"], "0")
        self.assertEqual(exact["discarded_buy_usd"], "0")
        self.assertEqual([row["cash_limited_signed"] for row in exact["rows"]], [3, 2, -5])
        self.assertEqual([row["one_more_affordable"] for row in exact["rows"]], [None, None, None])
        self.assertEqual([row["cash_limited_signed"] for row in below["rows"]], [2, 1, -5])
        self.assertEqual(Fraction(below["discarded_buy_usd"]), 2 * UNIT - EPS)
        self.assertEqual(below["discarded_buy_usd"], below["unused_usd"])
        self.assertEqual(below["surplus_usd"], "0")
        self.assertEqual([row["cash_limited_signed"] for row in above["rows"]], [3, 2, -5])
        self.assertEqual(Fraction(above["surplus_usd"]), EPS)
        self.assertEqual(above["discarded_buy_usd"], "0")

    def test_two_buys_cross_same_threshold(self):
        threshold = 3 * UNIT
        below, exact, above = [example(cash, first=2, second=4)
                               for cash in (threshold - EPS, threshold, threshold + EPS)]
        vectors = [[row["cash_limited_signed"] for row in result["rows"]] for result in (below, exact, above)]
        self.assertEqual(vectors, [[0, 1, -5], [1, 2, -5], [1, 2, -5]])
        self.assertEqual(Fraction(exact["scale"]), Fraction(1, 2))
        self.assertEqual([Fraction(result["discarded_buy_usd"]) for result in (below, exact, above)],
                         [2 * UNIT - EPS, 0, EPS])
        self.assertEqual([row["one_more_affordable"] for row in exact["rows"]], [False, False, None])

    def test_one_more_share_is_affordable_at_equality_in_isolation(self):
        result = example(2 * UNIT)
        self.assertEqual([row["cash_limited_signed"] for row in result["rows"]], [1, 0, -5])
        self.assertEqual(Fraction(result["unused_usd"]), UNIT)
        self.assertEqual([row["one_more_affordable"] for row in result["rows"]], [True, True, None])
        self.assertEqual([Fraction(row["scaled_buy_shares"]) for row in result["rows"][:2]],
                         [Fraction(6, 5), Fraction(4, 5)])

    def test_preparation_refusals_do_not_emit_quantities(self):
        slot, bound = make_input(25, signal=f.FEB)
        packet = bound.packet
        assert isinstance(packet, Packet)
        lock = run.digest(packet.lock)
        report = dict(model="H", signal=f.FEB, scope=f.PREPARATION, authorization=f.AUTHORIZATION,
                      step="EVIDENCE", reason="искусственный отказ")
        for status in ("STOP", "UNKNOWN"):
            with self.subTest(status=status):
                result = breakdown(slot, bound, dict(report, status=status), lock_sha256=lock, targets_sha256=None)
                self.assertEqual((result["status"], result["step"], result["reason"], result["submission"]),
                                 (status, "EVIDENCE", report["reason"], "STOP"))
                self.assertFalse({"rows", "targets", "scale"} & result.keys())
        wrong = breakdown(slot, bound, dict(report, status="PASS"), lock_sha256=lock, targets_sha256=None)
        self.assertEqual((wrong["status"], wrong["submission"]), ("STOP", "STOP"))
        self.assertNotIn("rows", wrong)

    def test_wrong_target_bytes_refuse_before_breakdown(self):
        slot, bound = make_input(25)
        report = january_report(bound)
        raw = report["targets"]
        assert isinstance(raw, bytes)
        wrong = dict(report, targets=raw + b"\n")
        result = breakdown(slot, bound, wrong, lock_sha256=report["packet_lock_sha256"],
                           targets_sha256=report["targets_sha256"])
        self.assertEqual((result["status"], result["step"], result["submission"]), ("STOP", "targets", "STOP"))
        self.assertNotIn("rows", result)


class SavedChecks(unittest.TestCase):
    def test_pins(self):
        run.verify_manifest(ROOT)

    def test_every_archive_quantity_and_rounding_reconciles(self):
        pilot = ROOT / run.ORDERS.parents[1]
        fields = "model", "signal", "security_id"
        truth = run.index((row for row in run.read_table(ROOT / run.ORDERS) if row["signal"] == f.JAN), *fields)
        inputs = run.index((row for row in run.read_table(pilot / "prefix/holdings.csv")
                            if row["signal"] == f.JAN), *fields)
        universe = run.index((row for row in run.read_table(ROOT / run.HQ / "r25/inputs/universe.csv")
                              if row["signal"] == f.JAN), "security_id")
        diagnostics = run.index(run.read_table(HERE / "output/breakdown.csv"), *fields)
        expected = run.index(run.read_table(ROOT / run.CASH), "model", "signal")
        summary = run.index(run.read_table(HERE / "output/summary.csv"), "model", "signal")
        self.assertEqual((len(inputs), len(diagnostics)), (58, 58))
        self.assertEqual(inputs.keys(), diagnostics.keys())
        for key, book in summary.items():
            reference = expected[key]
            cash = Fraction(reference["cash_usd"])
            full = Fraction(reference["before_scaling_usd"])
            unused = Fraction(reference["unused_usd"])
            scale = cash / full
            self.assertEqual(Fraction(book["scale"]), scale)
            self.assertEqual(Fraction(book["surplus_usd"]), 0)
            goal_path = pilot / "decisions" / f"{key[0]}_{key[1]}" / "targets.csv"
            goals = run.index(run.read_table(goal_path), *fields)
            discarded = Fraction()
            for issue, goal in goals.items():
                with self.subTest(issue=issue):
                    row = diagnostics[issue]
                    signed = int(goal["target_shares"]) - int(inputs[issue]["held_shares"])
                    self.assertEqual(int(row["raw_signed"]), signed)
                    if signed > 0:
                        mark = Fraction(inputs[issue]["mark_usd"])
                        unit = int(105 * mark) * Fraction(10003, 1_000_000)
                        scaled = signed * scale
                        whole = int(row["cash_limited_signed"])
                        self.assertEqual(row["action"], "BUY")
                        self.assertEqual(Fraction(row["unit_with_fee_usd"]), unit)
                        self.assertEqual(Fraction(row["scaled_buy_shares"]), scaled)
                        self.assertLessEqual(whole, scaled)
                        self.assertLess(scaled, whole + 1)
                        self.assertEqual(Fraction(row["discarded_buy_shares"]), scaled - whole)
                        self.assertEqual(Fraction(row["discarded_buy_usd"]), (scaled - whole) * unit)
                        self.assertEqual(int(row["missing_buy_shares"]), signed - whole)
                        self.assertEqual(row["one_more_affordable"], str(unused >= unit))
                        discarded += (scaled - whole) * unit
                    else:
                        active = universe[issue[-1],]["active"] == "1"
                        category = "EXIT" if not active else "SELL" if signed < 0 else (
                            "HOLD" if goal["rule_status"] == "HOLD" else "UNCHANGED"
                        )
                        self.assertEqual(row["action"], category)
                        self.assertEqual(int(row["cash_limited_signed"]), signed)
                        self.assertEqual(row["discarded_buy_usd"], "0")
                        self.assertEqual(row["one_more_affordable"], "")
            self.assertEqual(discarded, unused)
            self.assertEqual(Fraction(book["discarded_buy_usd"]), unused)

        actual = {key: int(row["cash_limited_signed"]) for key, row in diagnostics.items()
                  if int(row["cash_limited_signed"])}
        self.assertEqual(len(actual), 34)
        self.assertEqual(actual, {key: int(row["signed_order"]) for key, row in truth.items()})

    def test_all_february_cases_match_and_keep_zero_budget(self):
        expected = run.index(run.read_table(ROOT / run.FEBRUARY), "model", "signal", "input_case")
        refusals = run.read_table(HERE / "output/refusals.csv")
        actual = run.index((dict(row, input_case=row["case"]) for row in refusals if row["signal"] == f.FEB),
                           "model", "signal", "input_case")
        self.assertEqual(expected.keys(), actual.keys())
        self.assertEqual(len(refusals), 9)
        for key, row in actual.items():
            source = expected[key]
            self.assertEqual((row["status"], row["step"], row["submission"], row["authorization"]), (
                source["consumer"], source["step"], source["submission"], source["authorization"],
            ))
        report = json.loads((HERE / "output/report.json").read_bytes())
        prior = json.loads((ROOT / run.R35_REPORT).read_bytes())
        self.assertEqual(report["source_limits"], prior["source_limits"])
        self.assertEqual((report["new_searches"], report["new_trades"], report["annual"]), (0, 0, "NOT_RUN"))
        self.assertEqual(report["february"]["quantities_issued"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
