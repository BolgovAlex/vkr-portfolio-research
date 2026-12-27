from copy import deepcopy
from fractions import Fraction as F
import json
from math import ceil, floor
from pathlib import Path
import sys
import unittest


sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import decide
from cases import ACTIVE, CENT_MICRO, MICRO, request, synthetic_cases
from run import build


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.cases = synthetic_cases()

    def accepted(self, name):
        response = decide(self.cases[name])
        self.assertEqual(response["status"], "OK")
        return response

    def test_exact_equation_cell_membership_and_independent_reserve(self):
        for name, request_value in self.cases.items():
            with self.subTest(case=name):
                before = deepcopy(request_value)
                answer = decide(request_value)
                self.assertEqual(request_value, before)
                self.assertEqual(json.loads(json.dumps(answer)), answer)
                if answer["status"] != "OK":
                    continue
                account, marks = request_value["account"], request_value["marks_cents"]
                nav, active = account["nav_micro"], set(request_value["active"])
                evidence = answer["evidence"]
                capital = F(evidence["capital_ratio"])
                weight = F(0) if request_value["model"] == "C" else capital / 20
                current = {sid: F(account["stock"].get(sid, 0) * cent * CENT_MICRO, nav)
                           for sid, cent in marks.items()}
                turnover = sum(abs(old - (weight if sid in active else 0)) for sid, old in current.items())
                self.assertEqual(F(evidence["turnover_ratio"]), turnover)
                self.assertEqual(capital + F(3, 10_000) * turnover, 1)
                self.assertGreater(capital, 0)
                self.assertLessEqual(capital, 1)
                raw = {}
                for sid, target in answer["targets"].items():
                    exact = weight * nav / (marks[sid] * CENT_MICRO) if sid in active else 0
                    self.assertEqual(F(evidence["target_cells_shares"][sid]), exact)
                    self.assertLessEqual(target["shares"], exact)
                    self.assertLess(exact, target["shares"] + 1)
                    raw[sid] = target["shares"] - account["stock"].get(sid, 0)
                expected_limits = {sid: floor(F(105, 100) * marks[sid]) if quantity > 0
                                   else ceil(F(95, 100) * marks[sid])
                                   for sid, quantity in raw.items() if quantity}
                total = sum(quantity * expected_limits[sid] * 10003 for sid, quantity in raw.items() if quantity > 0)
                self.assertEqual(total, evidence["reserve_before_cash_cut_micro"])
                expected_scale = min(F(1), F(account["cash_micro"], total)) if total else F(1)
                self.assertEqual(F(evidence["buy_cash_factor"]), expected_scale)
                sent = {row["security_id"]: row for row in answer["orders"]}
                self.assertEqual(list(sent), sorted(sent))
                for sid, quantity in raw.items():
                    expected = quantity if quantity < 0 else floor(quantity * expected_scale)
                    if not expected:
                        self.assertNotIn(sid, sent)
                        continue
                    self.assertEqual(sent[sid], dict(security_id=sid, held=account["stock"].get(sid, 0),
                                                     change=expected, limit_cents=expected_limits[sid],
                                                     required_exit=sid not in active))
                reserve = sum(F(order["change"] * order["limit_cents"] * CENT_MICRO) * F(10003, 10000)
                              for order in sent.values() if order["change"] > 0)
                self.assertEqual(reserve, answer["reserve_micro"])
                self.assertLessEqual(reserve, account["cash_micro"])

    def test_first_signal_and_one_micro_on_either_side_of_exact_lot(self):
        first = self.accepted("initial_e")
        self.assertEqual(F(first["evidence"]["capital_ratio"]), F(12500, 12503))
        self.assertEqual({row["shares"] for row in first["targets"].values()}, {49})
        examples = [self.accepted(key) for key in ("lot_below", "lot_exact", "lot_above")]
        self.assertEqual([row["targets"]["S01"]["shares"] for row in examples], [49, 50, 50])
        self.assertEqual(examples[1]["evidence"]["target_cells_shares"]["S01"], "50")
        self.assertEqual(examples[1]["targets"]["S01"]["rule"], "CELL")

    def test_four_equal_breakpoints_buy_trim_and_exit(self):
        answer = self.accepted("four_touches")
        evidence = answer["evidence"]
        self.assertEqual((evidence["touches_continuous"], evidence["trims_continuous"], evidence["buys_continuous"]), (4, 1, 11))
        self.assertEqual(F(evidence["capital_ratio"]), F(100_000 * MICRO, 100_016_650_000))
        self.assertEqual(F(evidence["turnover_ratio"]), F(55_500 * MICRO, 100_016_650_000))
        self.assertTrue(all(answer["targets"][sid] == {"shares": 50, "rule": "HOLD"} for sid in ACTIVE[:4]))
        orders = {row["security_id"]: row for row in answer["orders"]}
        self.assertEqual(orders["EXIT"], dict(security_id="EXIT", held=15, change=-15, limit_cents=9500, required_exit=True))

    def test_zero_turnover_existing_equal_allocation(self):
        own = request("E", 20_000 * MICRO, stock=dict.fromkeys(ACTIVE, 50))
        answer = decide(own)
        self.assertEqual(answer["status"], "OK")
        self.assertEqual((answer["evidence"]["capital_ratio"], answer["evidence"]["turnover_ratio"]), ("1", "0"))
        self.assertEqual((answer["orders"], answer["reserve_micro"]), ([], 0))

    def test_all_above_target_at_high_existing_equity(self):
        own = request("E", 0, stock=dict.fromkeys(ACTIVE, 50))
        answer = decide(own)
        self.assertEqual(answer["status"], "OK")
        self.assertEqual(answer["evidence"]["trims_continuous"], 16)
        self.assertEqual(F(answer["evidence"]["capital_ratio"]), (1 - F(3, 10_000)) / (1 - F(12, 50_000)))
        self.assertEqual({row["change"] for row in answer["orders"]}, {-11})
        self.assertEqual(answer["reserve_micro"], 0)

    def test_c_cash_and_exit_without_purchases(self):
        cash = self.accepted("initial_c")
        self.assertEqual((cash["orders"], cash["reserve_micro"], cash["evidence"]["capital_ratio"]), ([], 0, "1"))
        liquidation = self.accepted("liquidate_c")
        self.assertTrue(all(row["shares"] == 0 for row in liquidation["targets"].values()))
        self.assertTrue(all(row["change"] == -row["held"] for row in liquidation["orders"]))
        self.assertEqual(liquidation["reserve_micro"], 0)
        self.assertEqual(liquidation["evidence"]["turnover_ratio"], str(F(26_901_650_000, 71_801_650_000)))

    def test_payables_and_sales_do_not_fund_purchases(self):
        scarce, zero = self.accepted("scarce_cash"), self.accepted("zero_cash")
        self.assertGreater(scarce["evidence"]["reserve_before_cash_cut_micro"], 4_700 * MICRO)
        self.assertEqual(scarce["reserve_micro"], 3_965_739_365)
        self.assertEqual(scarce["evidence"]["unsettled_micro"], 42_000 * MICRO)
        self.assertEqual(scarce["evidence"]["rights_micro"], 2_900 * MICRO)
        self.assertEqual(zero["reserve_micro"], 0)
        self.assertTrue(all(row["change"] < 0 for row in zero["orders"]))
        exit_order = next(row for row in zero["orders"] if row["security_id"] == "EXIT")
        self.assertEqual((exit_order["change"], exit_order["required_exit"]), (-90, True))

    def test_quote_boundaries_after_cash_cut(self):
        orders = {row["security_id"]: row for row in self.accepted("scarce_cash")["orders"]}
        self.assertLess(orders["S01"]["change"], 0)
        self.assertGreater(orders["S02"]["change"], 0)
        self.assertEqual(orders["S01"]["limit_cents"], 9503)
        self.assertEqual(orders["S02"]["limit_cents"], 24587)

    def test_order_and_evidence_independent_of_active_and_marks_order(self):
        value = deepcopy(self.cases["scarce_cash"])
        value["active"].reverse()
        value["marks_cents"] = dict(reversed(list(value["marks_cents"].items())))
        self.assertEqual(decide(value), self.accepted("scarce_cash"))

    def test_account_metadata_is_ignored_and_request_shape_is_exact(self):
        value = deepcopy(self.cases["scarce_cash"])
        value["account"]["source"] = "SYNTHETIC"
        value["account"]["rights"][0]["source"] = "SYNTHETIC"
        self.assertEqual(decide(value), self.accepted("scarce_cash"))
        value["source"] = "SYNTHETIC"
        self.assertEqual(decide(value)["status"], "STOP")

    def test_missing_and_contradictory_inputs(self):
        for case, status, key in (("bad_nav", "STOP", "request/account/nav_micro"),
                                  ("missing_mark", "UNKNOWN", "request/marks_cents/S16")):
            answer = decide(self.cases[case])
            self.assertEqual((answer["status"], answer["issues"][0]["key"]), (status, key))
            self.assertNotIn("orders", answer)
        own = deepcopy(self.cases["scarce_cash"])
        own["account"]["model"] = "H"
        self.assertEqual(decide(own)["status"], "STOP")
        own = deepcopy(self.cases["scarce_cash"])
        own["account"]["marks_cents"]["S01"] += 1
        self.assertEqual(decide(own)["issues"][0]["key"], "request/account/marks_cents/S01")
        own = deepcopy(self.cases["scarce_cash"])
        own["account"]["unsettled"][0]["amount_micro"] = "UNKNOWN"
        self.assertEqual(decide(own)["status"], "UNKNOWN")

    def test_future_or_duplicate_right_produces_stop(self):
        value = deepcopy(self.cases["scarce_cash"])
        row = value["account"]["rights"][0]
        row["origin"] = "2020-03-02"
        self.assertEqual(decide(value)["status"], "STOP")
        value = deepcopy(self.cases["scarce_cash"])
        queue = value["account"]["rights"]
        queue.append(deepcopy(queue[0]))
        self.assertEqual(decide(value)["status"], "STOP")

    def test_bad_shape_and_zero_nav(self):
        case = deepcopy(self.cases["initial_e"])
        case["active"][-1] = case["active"][0]
        self.assertEqual(decide(case)["status"], "STOP")
        case = deepcopy(self.cases["initial_e"])
        case["marks_cents"]["S01"] = True
        self.assertEqual(decide(case)["status"], "STOP")
        self.assertEqual(decide(request("C", 0))["issues"][0]["key"], "request/account/nav_micro")
        self.assertEqual(decide({"op": "decide"})["status"], "STOP")

    def test_published_comparison_uses_same_states_and_exact_mark_denominator(self):
        fixture, rows, _ = build()
        self.assertEqual({pair["response"]["status"] for pair in fixture}, {"OK", "STOP", "UNKNOWN"})
        for pair in json.loads(json.dumps(fixture)):
            self.assertEqual(decide(pair["request"]), pair["response"])
        by_case = {(row["case"], row["policy"]): row for row in rows}
        after = by_case["initial_e", "E_AFTER_FEE"]
        before = by_case["initial_e", "E_BEFORE_FEE"]
        for row, purchase in ((after, 78_400 * MICRO), (before, 80_000 * MICRO)):
            self.assertEqual(row["cash_cut_mark_fee_micro"], purchase * 3 // 10_000)
            self.assertEqual(F(row["cash_cut_risky_total_bp"]),
                             F(10_000 * purchase, 100_000 * MICRO - purchase * 3 // 10_000))
        self.assertLess(F(after["cash_cut_risky_total_bp"]), 8000)
        self.assertGreater(F(before["cash_cut_risky_total_bp"]), 8000)
        scarce = by_case["scarce_cash", "E_AFTER_FEE"]
        self.assertLess(F(scarce["rounded_active_spread_bp"]), 29)
        self.assertGreater(F(scarce["cash_cut_active_spread_bp"]), 471)


if __name__ == "__main__":
    unittest.main()
