import json
import unittest
from copy import deepcopy
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

from adapter import FIRST_SESSIONS, TOTALS, process
from run import example_rows, price_weight_grid, quote, request_for, status_examples, verify_inputs
from shock import shock_analysis


REPO = next(path for path in Path(__file__).resolve().parents if (path / "research/hq_reviews/r76").is_dir())


class ExecutionTests(unittest.TestCase):
    def test_exact_costs_and_breakdown_by_side(self):
        request = request_for(example_rows())
        snapshot = deepcopy(request)
        result = process(request)
        self.assertEqual(result["status"], "OK")
        expected = {"submitted": 5, "fills": 3, "rejected": 2, "gross_micro": 2_047_750_000,
                    "fee_micro": 614_325, "base_micro": 2_050_450_000, "drift_micro": 300_000,
                    "rejected_signal_micro": 40_000_000, "drift_bp": "60000/41009", "cost_bp": "36573/400000"}
        self.assertEqual({key: result[key] for key in expected}, expected)
        buy, sell = (result["by_side"][side] for side in ("buy", "sell"))
        self.assertEqual((buy["drift_micro"], buy["fee_micro"], buy["drift_bp"]), (-1_200_000, 605_640, "-600/101"))
        self.assertEqual((sell["drift_micro"], sell["fee_micro"], sell["drift_bp"]), (1_500_000, 8685, "100000/203"))
        for field in TOTALS:
            self.assertEqual(buy[field] + sell[field], result[field])
        self.assertEqual(Fraction(buy["cost_bp"]) + Fraction(sell["cost_bp"]), Fraction(result["cost_bp"]))
        self.assertEqual(sum(Fraction(row["drift_bp"]) * row["base_micro"] for row in (buy, sell)),
                         Fraction(result["drift_bp"]) * result["base_micro"])
        self.assertEqual(request, snapshot)
        self.assertEqual(process(request_for(list(reversed(request["rows"])))), result)
        self.assertEqual(json.loads(json.dumps(result, allow_nan=False)), result)

    def test_buy_and_sell_touch_given_limits_and_next_tick_refuses(self):
        rows = [quote("SYNTHETIC_01", 1, 1, 100, 103, 103),
                quote("SYNTHETIC_02", 1, 0, 100, 104, 103),
                quote("SYNTHETIC_03", -2, -2, 100, 97, 97),
                quote("SYNTHETIC_04", -2, 0, 100, 96, 97)]
        result = process(request_for(rows))
        self.assertEqual((result["fills"], result["rejected"], result["drift_micro"], result["fee_micro"]),
                         (2, 2, 90_000, 891))
        for row in rows:
            with self.subTest(id=row["security_id"]):
                wrong_fill = 0 if row["filled"] else row["change"]
                wrong = dict(row, filled=wrong_fill, fee_micro=3 * abs(wrong_fill) * row["price_cents"])
                self.assertEqual(process(request_for([wrong]))["reason"], "FILL_CONTRADICTS_LIMIT_TEST")

    def test_whole_signed_quantity_and_fee(self):
        buy, _, sell, refusal, _ = example_rows()
        for initial in (buy, sell):
            for change in (-initial["filled"], initial["filled"] // 2, initial["filled"] * 2):
                with self.subTest(filled=change):
                    request = request_for([dict(initial, filled=change)])
                    self.assertEqual(process(request)["reason"], "NOT_FULL_SIZE_IN_ORDER_DIRECTION")
        self.assertEqual(process(request_for([dict(buy, change=0)]))["reason"], "ZERO_ORDER_CHANGE")
        for row in (buy, sell, refusal):
            with self.subTest(fee=row["fee_micro"]):
                bad_fee = dict(row, fee_micro=row["fee_micro"] + 1)
                self.assertEqual(process(request_for([bad_fee]))["reason"], "FEE_CONTRADICTS_3_BP")
        penny = quote("SYNTHETIC_01", 1, 1, 1, 1, 1)
        self.assertEqual(process(request_for([penny]))["fee_micro"], 3)

    def test_calendar_reconciles_every_signal_and_rejects_wrong_keys(self):
        self.assertEqual(verify_inputs(REPO), 252)
        known = [quote("SYNTHETIC_01", 1, 1, 101, 101, 105, signal=signal) for signal in FIRST_SESSIONS]
        self.assertEqual(process(request_for(known))["fills"], 12)
        friday = known[1]
        self.assertEqual(friday["date"], "2020-02-03")
        for day in ("2020-02-01", "2020-02-04", "2020-2-03"):
            self.assertEqual(process(request_for([dict(friday, date=day)]))["reason"], "NOT_FIRST_SESSION_OF_SIGNAL")
        unknown_signal = dict(friday, signal="2020-02-01")
        self.assertEqual(process(request_for([unknown_signal]))["reason"], "NOT_FIRST_SESSION_OF_SIGNAL")
        duplicate = dict(friday, change=-1, filled=-1, limit_cents=99)
        self.assertEqual(process(request_for([friday, duplicate]))["reason"], "DUPLICATE_SIGNAL_SECURITY")

    def test_empty_and_refusals_have_zero_cost_but_no_drift_ratio(self):
        for rows, signal_value in (([], 0), (example_rows()[-2:], 40_000_000)):
            with self.subTest(rows=len(rows)):
                result = process(request_for(rows))
                self.assertEqual((result["status"], result["submitted"], result["rejected"],
                                  result["rejected_signal_micro"]), ("OK", len(rows), len(rows), signal_value))
                self.assertEqual((result["drift_bp"], result["cost_bp"]), (None, "0"))
                for field in ("fills", "gross_micro", "base_micro", "drift_micro", "fee_micro"):
                    self.assertEqual(result[field], 0)

    def test_unknown_does_not_expose_a_partial_annual_indicator(self):
        row = example_rows()[0]
        requests = [request_for([row], complete=False), request_for([row, dict(example_rows()[1], price_cents=None)]),
                    {"op": "execution_cost", "model": "H", "regime": "0", "complete": True},
                    request_for([dict(row, date=None)]), request_for([dict(row, fee_micro=None)])]
        for request in requests:
            with self.subTest(request=request):
                result = process(request)
                self.assertEqual(result["status"], "UNKNOWN")
                self.assertTrue(result["reason"] and result["key"])
                self.assertFalse(set(TOTALS).intersection(result))

    def test_wrong_types_and_nonpositive_prices_stop(self):
        row = example_rows()[0]
        for field in ("change", "filled", "fee_micro", "mark_cents", "price_cents", "limit_cents"):
            for value in (True, 1.0, "1"):
                with self.subTest(field=field, value=value):
                    self.assertEqual(process(request_for([dict(row, **{field: value})]))["status"], "STOP")
        for field in ("mark_cents", "price_cents", "limit_cents"):
            self.assertEqual(process(request_for([dict(row, **{field: 0})]))["status"], "STOP")
        for request in (None, [], request_for({}), request_for([True]), dict(request_for([]), complete=1),
                        dict(request_for([]), regime=0), dict(request_for([]), model="E"),
                        dict(request_for([]), op="close")):
            self.assertEqual(process(request)["status"], "STOP")

    def test_adapter_loads_as_an_isolated_file_and_returns_examples(self):
        spec = spec_from_file_location("r76_isolated_execution", Path(__file__).with_name("adapter.py"))
        assert spec is not None and spec.loader is not None
        module = module_from_spec(spec)
        spec.loader.exec_module(module)
        for name, case in status_examples(example_rows()).items():
            with self.subTest(name=name):
                self.assertEqual(module.process(case["request"]), case["response"])


class NumericalExamplesTests(unittest.TestCase):
    def test_grid_sign_and_exact_quantity_weights(self):
        rows = price_weight_grid()
        self.assertEqual(len(rows), 60)
        self.assertEqual(sum(row["opposite_sign_vs_row_bp"] for row in rows), 20)
        self.assertEqual(sum(row["opposite_sign_vs_row_cents"] for row in rows), 10)
        for row in rows:
            cheap = 10 * 200
            costly = row["costly_shares"] * 20_000
            expected = (cheap * Fraction(row["cheap_drift_bp"]) + costly * Fraction(row["costly_drift_bp"])) / (cheap + costly)
            self.assertEqual(Fraction(row["weighted_drift_bp"]), expected)
        witnesses = {row["costly_shares"]: row for row in rows
                     if (row["cheap_price_move_cents"], row["costly_price_move_cents"]) == (8, -20)}
        self.assertEqual((witnesses[1]["weighted_drift_bp"], witnesses[10]["weighted_drift_bp"],
                          witnesses[10]["row_mean_bp"], witnesses[1]["row_mean_cents"]),
                         ("300/11", "-600/101", "195", "-6"))

    def test_shock_summaries_match_the_published_log_interface(self):
        data = shock_analysis()["rows"]
        for expected in data["shock_grid.csv"]:
            level = expected["shock_bp"]
            with self.subTest(shock=level):
                rows = [dict(quote(row["security_id"], row["change"], row["filled"], row["mark_cents"],
                                   row["shifted_close_cents"], row["limit_cents"]), fee_micro=row["fee_micro"])
                        for row in data["shock_detail.csv"] if row["shock_bp"] == level]
                observed = process(request_for(rows))
                self.assertEqual(observed["status"], "OK")
                for field in (*TOTALS, "cost_bp"):
                    self.assertEqual(observed[field], expected[field])


if __name__ == "__main__":
    unittest.main()
