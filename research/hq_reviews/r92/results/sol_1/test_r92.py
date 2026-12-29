from copy import deepcopy
from fractions import Fraction
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

import decision
from analysis_cash import (CENT_MICRO, FEE_PER_CENT, Order, bid_ask_limit, buy_costs, cash_boundary,
                           cash_cut, measure, reserve)
from experiments import case_requests, evaluate, packet_adapter, packet_request, refusal_examples
from r92_sol1_inputs import ROOT
from report import all_tables, summary
from run import run


class DecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        requests, cls.hashes, cls.failures = case_requests(ROOT)
        cls.cases = [evaluate(request) for request in requests]
        cls.first = cls.cases[0]
        cls.change = next(case for case in cls.cases if case.request["signal"] == "2019-01-31")

    def test_grid_proves_all_four_cells(self):
        self.assertEqual(self.failures, [])
        self.assertEqual(len(self.hashes), 2)
        self.assertEqual(len(self.cases), 24)
        for year in ("2019", "2021"):
            self.assertEqual(sum(case.request["year"] == year for case in self.cases), 12)
        for case in self.cases:
            with self.subTest(signal=case.request["signal"]):
                self.assertEqual(case.status, "OK")
                self.assertEqual(case.verification, {"status": "OK"})
                self.assertEqual(case.answer["request_sha256"], decision.kit.digest(case.request))
                self.assertEqual(set(case.answer["proof"]), set(decision.CASES))
                self.assertEqual(set(case.answer["targets"]), set(case.request["active"]) | case.request["account"]["stock"].keys())
                for proof in case.answer["proof"].values():
                    for sid, target in case.answer["targets"].items():
                        count = target["shares"]
                        self.assertEqual(target["rule"], "CELL")
                        self.assertEqual(proof["positions"][sid]["floor"], count)
                        self.assertGreaterEqual(Fraction(proof["positions"][sid]["lot"]), count)
                        self.assertLess(Fraction(proof["positions"][sid]["lot"]), count + 1)

    def test_stale_price_and_forecast_hash_are_rejected(self):
        request = deepcopy(self.first.request)
        sid = request["active"][0]
        request["marks_cents"][sid] += 1
        self.assertEqual(decision.process(request)["status"], "STOP")
        self.assertEqual(decision.verify(request, self.first.answer)["status"], "STOP")
        request = deepcopy(self.first.request)
        request["matrix_sha256"]["once"] = "0" * 64
        self.assertEqual(decision.process(request)["status"], "STOP")

    def test_required_mark_missing_or_wrong(self):
        sid = "CUSIP.ZZ0000001"
        request = deepcopy(self.change.request)
        request["marks_cents"].pop(sid)
        self.assertEqual(decision.process(request)["status"], "UNKNOWN")
        self.assertEqual(decision.verify(request, self.change.answer)["status"], "UNKNOWN")
        request = deepcopy(self.change.request)
        request["account"]["marks_cents"][sid] += 1
        self.assertEqual(decision.process(request)["status"], "STOP")
        request = deepcopy(self.first.request)
        request["marks_cents"][request["active"][0]] = None
        self.assertEqual(decision.process(request)["status"], "UNKNOWN")

    def test_wrong_book_date_and_non_synthetic(self):
        for field, value in (("model", "H"), ("date", "2019-01-02"), ("synthetic", False)):
            with self.subTest(field=field):
                request = self.first.request | {field: value}
                self.assertEqual(decision.process(request)["status"], "STOP")
        request = deepcopy(self.change.request)
        request["account"]["date"] = self.first.request["signal"]
        self.assertEqual(decision.process(request)["status"], "STOP")

    def test_nav_must_match_own_account(self):
        request = deepcopy(self.change.request)
        request["account"]["cash_micro"] -= 1
        self.assertEqual(decision.process(request)["status"], "STOP")
        request["account"]["nav_micro"] -= 1
        self.assertEqual(decision.verify(request, self.change.answer)["status"], "STOP")
        request = deepcopy(self.first.request)
        for field in ("cash_micro", "nav_micro"):
            request["account"][field] -= 1
        self.assertEqual(decision.process(request)["status"], "STOP")

    def test_proof_cannot_move_to_another_signal_or_claim_another_target(self):
        self.assertEqual(decision.verify(self.change.request, self.first.answer)["status"], "STOP")
        answer = deepcopy(self.change.answer)
        answer["targets"]["CUSIP.ZZ0000001"]["shares"] = 1
        self.assertEqual(decision.verify(self.change.request, answer)["status"], "STOP")
        answer = deepcopy(self.change.answer)
        answer["proof"]["separate/exact"]["positions"]["CUSIP.ZZ0000001"]["subgradient"] = "0"
        self.assertEqual(decision.verify(self.change.request, answer)["status"], "STOP")

    def test_statuses_of_incomplete_and_conflicting_evidence(self):
        reported = {name: response["status"] for name, response in refusal_examples(self.first).items()}
        self.assertEqual(reported, {"changed_mark": "STOP", "missing_mark": "UNKNOWN",
                                   "changed_multiplier": "STOP", "missing_representation": "UNKNOWN",
                                   "ambiguous_integer": "UNKNOWN"})

    def test_full_exit_preserves_held_and_uses_its_own_mark(self):
        change = self.change
        sid = "CUSIP.ZZ0000001"
        self.assertNotIn(sid, change.request["active"])
        self.assertEqual(change.answer["targets"][sid], {"shares": 0, "rule": "CELL"})
        recorded = next(order for order in change.measurements.sent if order.required_exit)
        self.assertEqual(recorded, Order(sid, 47, -47, 877, True))
        self.assertEqual(sum(order.required_exit for case in self.cases for order in case.measurements.sent), 22)

    def test_exact_reserve_and_one_micro_below(self):
        measure = self.change.measurements
        self.assertEqual(measure.desired_costs.at_signal_micro, 38_258_700_000)
        self.assertEqual(measure.desired_costs.premium_micro, 1_891_340_000)
        self.assertEqual(measure.desired_costs.fees_micro, 12_045_012)
        before = decision.kit.digest(self.change.request)
        (full, at), (lower, reduced) = cash_boundary(measure.desired)
        self.assertEqual((full, lower), (40_162_085_012, 40_162_085_011))
        self.assertEqual([row.change for row in at if row.change > 0], [1022, 1010, 981, 901])
        self.assertEqual([row.change for row in reduced if row.change > 0], [1021, 1009, 980, 900])
        sales = [row for row in at if row.change < 0]
        self.assertEqual(len(sales), 13)
        self.assertEqual([row for row in reduced if row.change < 0], sales)
        self.assertEqual(sales[-1].change, -47)
        self.assertEqual(reserve(reduced), 40_120_892_658)
        self.assertEqual(decision.kit.digest(self.change.request), before)

    def test_available_cash_ignores_sale_and_unsettled_receivable(self):
        request = deepcopy(self.change.request)
        cash = request["account"]["cash_micro"]
        source = request["account"]
        source["cash_micro"] = 0
        source["unsettled"] = [dict(security_id="CUSIP.ZZ0000001", origin="2019-01-30",
                                    release="2019-02-01", amount_micro=cash)]
        answer = decision.process(request)
        self.assertEqual(answer["status"], "OK")
        self.assertEqual(decision.verify(request, answer), {"status": "OK"})
        packet = packet_adapter.process(packet_request(request, answer["targets"]))
        measured = measure(request, answer, packet)
        self.assertGreater(measured.desired_costs.reserve_micro, 0)
        self.assertEqual(measured.sent_costs.reserve_micro, 0)
        self.assertTrue(any(row.required_exit for row in measured.sent))
        self.assertTrue(all(row.change < 0 for row in measured.sent))

    def test_output_tables_preserve_units_counts_and_scope(self):
        sizes = {}
        for name, columns, rows in all_tables(self.cases):
            rows = list(rows)
            self.assertTrue(all(len(row) == len(columns) for row in rows))
            sizes[name] = len(rows)
        self.assertEqual(sizes, {"packets": 24, "lots": 406, "cash_boundary": 48})
        result = summary(self.cases, self.hashes, {})
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["market_use"], "STOP")
        self.assertEqual(result["full_isolated_packets"], 24)
        self.assertEqual(result["one_micro_below_changes"], 24)
        self.assertEqual(result["extrema"]["rounding_loss_micro"]["max"]["signal"], "2019-11-29")

    def test_import_never_loads_search_or_stage(self):
        prohibited = {"solver.search", "solver.stage"}
        self.assertTrue(prohibited.isdisjoint(sys.modules))
        self.assertFalse(any(name.startswith("_r92_sol1_search_") or name.startswith("_r92_sol1_stage_")
                             for name in sys.modules))


class ArithmeticTests(unittest.TestCase):
    def test_cap_solution_at_breakpoint_and_both_signs(self):
        current = {"buy": Fraction(1, 100), "sell": Fraction(1, 5), "flat": Fraction(1, 10), "exit": Fraction(1, 50)}
        active = set(current) - {"exit"}
        capital, signs = decision.cap_solution(current, active)
        upper = capital * decision.CAP
        turnover = current["exit"] + sum(abs(upper - current[sid]) for sid in active)
        self.assertEqual(capital, 1 - decision.FEE * turnover)
        self.assertEqual(signs, {"buy": 1, "sell": -1, "flat": -1})
        self.assertEqual(decision.cap_solution({"flat": Fraction(1, 10)}, {"flat"}), (1, {"flat": 0}))

    def test_cent_rounding_reserve_and_zero_budget(self):
        orders = (Order("one", 0, 1, bid_ask_limit(929, 1), False),
                  Order("two", 0, 2, bid_ask_limit(1109, 2), False),
                  Order("out", 47, -47, bid_ask_limit(923, -47), True))
        self.assertEqual([order.limit_cents for order in orders], [975, 1164, 877])
        costs = buy_costs(orders, {"one": 929, "two": 1109, "out": 923})
        self.assertEqual(costs.fees_micro, (975 + 2 * 1164) * FEE_PER_CENT)
        self.assertEqual(costs.premium_micro, (975 - 929 + 2 * (1164 - 1109)) * CENT_MICRO)
        self.assertEqual(reserve(orders), costs.reserve_micro)
        self.assertEqual(cash_cut(orders, costs.reserve_micro), orders)
        self.assertEqual([order.change for order in cash_cut(orders, costs.reserve_micro - 1)], [1, -47])
        self.assertEqual(cash_cut(orders, 0), orders[-1:])
        self.assertEqual(cash_boundary(orders[-1:]), ((0, orders[-1:]),))

    def test_missing_manifest_records_stop(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            output = root / "output"
            self.assertEqual(run(root, output), 1)
            self.assertIn('"status": "STOP"', (output / "summary.json").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
