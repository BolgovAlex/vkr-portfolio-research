import copy
import importlib.util
import json
import sys
import tempfile
import unittest
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from adapter import GAMMA, cap_bounds, continuous_target, process, two_moments
from experiments import BASE_CASH, CAPITAL, RIGHT, direct_score, joint_cash_intervals, packet_request, target_request
from run import calculate, write


ROOT = ROLE.parents[4]


class TargetTests(unittest.TestCase):
    def test_exact_common_example(self):
        self.assertEqual(two_moments(606, -594), (F(3, 5000), F(9, 2500)))
        self.assertEqual(process(target_request(3)), dict(status="OK", x="1/36", shares=27, boundary="INNER"))
        self.assertEqual(process(target_request(10)), dict(status="OK", x="0", shares=0, boundary="ZERO"))

    def test_equality_on_zero_and_both_caps(self):
        fee, var = F(3, 10_000), F(9, 2500)
        total, cap = cap_bounds(fee)
        self.assertEqual(total, F(4, 5)*(1-fee*total))
        self.assertEqual(cap, F(1, 10)*(1-fee*cap))
        self.assertLess(cap, total)
        self.assertEqual(continuous_target(fee, var, fee), (F(0), "ZERO"))
        self.assertEqual(continuous_target(fee+GAMMA*var*cap, var, fee), (cap, "CAP"))
        under = continuous_target(fee+GAMMA*var*cap-F(1, 10**12), var, fee)
        self.assertEqual(under[1], "INNER")
        for rate in (3, 10):
            self.assertEqual(process(target_request(rate, rate+600, rate-600))["boundary"], "ZERO")
            self.assertEqual(process(target_request(rate, 700, -500))["shares"], 99)

    def test_adjacent_lots_from_two_net_outcomes(self):
        self.assertLess(direct_score(3, 26)[2], direct_score(3, 27)[2])
        self.assertEqual(direct_score(3, 28)[2] - direct_score(3, 27)[2], F(3, 10**9))
        self.assertGreater(direct_score(10, 0)[2], direct_score(10, 1)[2])

    def test_one_lot_can_be_beyond_only_the_new_cap(self):
        # 9 999 центов на 999,95 USD дают шаг между двумя пределами
        args = dict(capital_micro=999_950_000, price_cents=9999)
        a = process(dict(target_request(3, 700, -500), **args))
        b = process(dict(target_request(10, 700, -500), **args))
        self.assertEqual((a["boundary"], b["boundary"]), ("CAP", "CAP"))
        self.assertEqual((a["shares"], b["shares"]), (1, 0))


class PacketTests(unittest.TestCase):
    def test_exact_reserve_and_one_micro_neighbors(self):
        for rate, cost in ((3, 105_031_500), (10, 105_105_000)):
            with self.subTest(rate=rate):
                boundary = 10 * cost
                answers = [process(packet_request(rate, boundary+x)) for x in (-1, 0, 1)]
                self.assertEqual([ans["sent"] for ans in answers], [9, 10, 10])
                self.assertEqual([ans["reserve_micro"] for ans in answers], [9*cost, boundary, boundary])
                self.assertEqual(answers[1]["limit_cents"], 10_500)
        self.assertEqual(process(packet_request(3, 0, desired=10, mark=10001)),
                         dict(status="OK", limit_cents=10501, sent=0, reserve_micro=0))

    def test_entire_joint_cash_partition(self):
        rows = joint_cash_intervals()
        self.assertEqual(len(rows), 21)
        self.assertEqual(rows[0]["cash_min_micro"], 0)
        self.assertIsNone(rows[-1]["cash_max_micro"])
        for i, row in enumerate(rows):
            left, right = row["cash_min_micro"], row["cash_max_micro"]
            if right is not None:
                self.assertEqual(right+1, rows[i+1]["cash_min_micro"])
            for cash in (left, right if right is not None else left+1):
                for rate in (3, 10):
                    self.assertEqual(process(packet_request(rate, cash))["sent"], row[f"sent_{rate}"])
        diff = [r for r in rows if r["sent_3"] > r["sent_10"]]
        self.assertEqual(len(diff), 10)
        self.assertEqual((diff[-1]["cash_min_micro"], diff[-1]["cash_max_micro"]), (1_050_315_000, 1_051_049_999))

    def test_unknown_invalid_and_unchanged_request(self):
        request = packet_request(10, BASE_CASH)
        before = copy.deepcopy(request)
        self.assertEqual(process(request)["sent"], 9)
        self.assertEqual(request, before)
        self.assertEqual(process(dict(request, cash_micro=None))["status"], "UNKNOWN")
        for key, value in (("bp", 7), ("cash_micro", True), ("desired", -1), ("mark_cents", 0)):
            out = process(dict(request, **{key: value}))
            self.assertEqual(out["status"], "STOP")
            self.assertTrue(out["reason"])
        self.assertEqual(process(dict(target_request(3), down_bp=-10_000))["status"], "STOP")
        self.assertEqual(process(dict(target_request(3), up_bp=-594))["status"], "STOP")

    def test_absolute_import_has_no_input_access(self):
        spec = importlib.util.spec_from_file_location("r73_sol1_integration", ROLE / "adapter.py")
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        q = target_request(3)
        with patch("builtins.open", side_effect=AssertionError("data read")), patch("io.open", side_effect=AssertionError("data read")):
            spec.loader.exec_module(module)
            actual = module.process(q)
        self.assertEqual(actual, json.loads(json.dumps(process(q))))


class AssemblyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.receipt, cls.output = calculate(ROOT)

    def test_verified_builds_and_mixed_rate_refusal(self):
        r = self.receipt
        self.assertEqual(r["status"], "OK")
        self.assertEqual([r["verified_builds"][bp]["verified_files"] for bp in (3, 10)], [28, 28])
        self.assertEqual(len(r["changed_source_files"]), 8)
        self.assertEqual((r["solver_calls"], r["trade_paths"]), (0, 0))
        self.assertEqual(self.output["checks"]["mixed_reserve"]["verification"], {"3": "STOP", "10": "STOP"})
        for target in self.output["target"]:
            self.assertEqual(target["gamma"], 3)
            self.assertEqual((target["r59_below_integer_boundary"], target["r59_on_integer_boundary"]), (27, 28))
            self.assertEqual(target["r59_conflicting_cells"], "UNKNOWN")

    def test_shared_cash_right_and_separate_stages(self):
        cash = {(r["case"], r["bp"]): r for r in self.output["cash"]}
        for b in (3, 10):
            self.assertEqual(cash["base", b]["sent"], cash["right_open", b]["sent"])
            self.assertEqual(cash["base", b]["sent"], cash["right_paid_locked", b]["sent"])
            self.assertEqual(cash["right_available", b]["cash_micro"], BASE_CASH + RIGHT)
            self.assertEqual(cash["right_available", b]["sent"], 10)
        assert_10 = cash["right_available", 10]
        self.assertEqual(assert_10["cash_micro"], assert_10["reserve_micro"])
        self.assertEqual(assert_10["reserve_over_initial"], F(1_051_050_000, CAPITAL))
        layers = {(r["case"], r["bp"]): r for r in self.output["layers"]}
        self.assertEqual(layers["analytic_target", 3]["round_residual_shares"], F(-7, 9))
        self.assertEqual(layers["analytic_target", 3]["cash_clipped_shares"], 0)
        self.assertEqual(layers["fixed_desired", 10]["cash_clipped_shares"], 1)

    def test_multi_buy_floors_and_sell_does_not_fund_them(self):
        rows = self.output["multi_orders"]
        grouped = {b: [r for r in rows if r["bp"] == b] for b in (3, 10)}
        self.assertEqual([r["sent"] for r in grouped[3]], [4, 3, -5])
        self.assertEqual([r["sent"] for r in grouped[10]], [3, 3, -5])
        for group in grouped.values():
            self.assertTrue(group[-1]["required_exit"])
            self.assertEqual(group[-1]["limit_cents"], 9501)
            self.assertEqual(group[-1]["reserve_micro"], 0)
            for buy in group[:2]:
                self.assertLess(buy["sent"], buy["before_floor_shares"])
                self.assertLess(buy["before_floor_shares"], buy["desired_change"])
        expect = [(3, 36_228_379, 708_286_708, 826_334_492), (10, 140_872_940, 620_184_565, 708_782_359)]
        got = [(r["bp"], r["remaining_cash_micro"], r["cash_min_micro"], r["cash_max_micro"]) for r in self.output["multi"]]
        self.assertEqual(got, expect)
        self.assertTrue(all(r["boundary_controls"] == "MATCH" for r in self.output["multi"]))

    def test_after_submission_fee_counterexample(self):
        checks = self.output["checks"]
        self.assertEqual((checks["mean_lot_lower_bp"], checks["mean_lot_upper_bp"]), (F("3.108"), F("10.108")))
        ex = checks["counterexample"]
        self.assertEqual((ex["old_sent"], ex["correct_sent_10"], ex["reserve_shortfall_micro"]), (10, 9, 550_000))
        self.assertLessEqual(ex["hypothetical_total_at_mark_micro"], ex["cash_micro"])
        self.assertLess(ex["cash_micro"], ex["new_reserve_if_kept_micro"])


class CustodyTests(unittest.TestCase):
    def test_missing_and_changed_hash_are_distinct(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            receipt, output = calculate(root)
            self.assertEqual(receipt["status"], "UNKNOWN")
            write(root / "out", receipt, output)
            self.assertEqual(json.loads((root / "out/receipt.json").read_text())["status"], "UNKNOWN")
            path = root / receipt["issues"][0]["key"]
            path.parent.mkdir(parents=True)
            path.write_text("changed\n")
            receipt, _ = calculate(root)
            self.assertEqual(receipt["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
