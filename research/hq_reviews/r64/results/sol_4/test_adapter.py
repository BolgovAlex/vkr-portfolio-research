from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import unittest

from adapter import process
from synthetic import run_examples


HERE = Path(__file__).resolve().parent


class CloseContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.example = run_examples()
        cls.cases = cls.example["cases"]

    def response(self, name):
        return self.cases[name]["response"]

    def test_limit_is_inclusive_for_buys_and_sells(self):
        for name, filled, fee, release in (
            ("buy_at_limit", 10, 179_970, None), ("buy_one_cent_outside", 0, 0, None),
            ("exit_at_limit", -10, 315_600, "2020-02-06"), ("exit_one_cent_outside", 0, 0, None),
        ):
            with self.subTest(case=name):
                response = self.response(name)
                self.assertEqual(response["status"], "OK")
                fill, = response["fills"]
                self.assertEqual((fill["filled"], fill["fee_micro"], fill["release"]), (filled, fee, release))
                self.assertEqual(fill["required_exit"], name.startswith("exit"))
                self.assertGreater(fill["price_cents"], 0)
                self.assertEqual(response["real_execution"], "UNKNOWN")
                self.assertEqual(response["observed_slippage"], "UNKNOWN")

    def test_missing_source_and_oversell_keep_distinct_diagnostics(self):
        for name in ("closes", "execution"):
            response = self.response(f"missing_required_{name}")
            self.assertEqual(response, {"status": "UNKNOWN", "issues": [{
                "key": f"{name}/2019-12-31/2020-01-02/SYN.000", "reason": "SOURCE_MISSING",
            }]})
        sale = self.response("missing_settlement_for_sale")
        self.assertEqual(sale, {"status": "UNKNOWN", "issues": [{
            "key": "settlement/2020-02-03", "reason": "SETTLEMENT_SOURCE_MISSING",
        }]})
        sale = self.response("sell_more_than_held")
        self.assertEqual(sale, {"status": "STOP", "issues": [{
            "key": "orders/SYN.015", "reason": "ZERO_ORDER_OR_SELL_ABOVE_HOLDING",
        }]})

    def test_separate_cash_and_accounts(self):
        response = self.response("cash_control_empty")
        self.assertEqual((response["status"], response["fills"], response["prices_cents"]), ("OK", [], {}))
        self.assertEqual(self.response("wrong_account_owner"), {"status": "STOP", "issues": [{
            "key": "account", "reason": "EXPECTED_PREVIOUS_CLOSE",
        }]})
        price_call = deepcopy(self.cases["buy_at_limit"]["request"])
        del price_call["execution"]
        self.assertEqual(process(price_call), {"status": "UNKNOWN", "issues": [{
            "key": "execution", "reason": "MISSING_FIELD",
        }]})
        response = process({**price_call, "op": "rights", "income": {}})
        self.assertEqual(response, {"status": "STOP", "issues": [{"key": "income", "reason": "UNEXPECTED_FIELD"}]})
        for operation, model, issue in (("rights", "E", "EXPECTED_CLOSE"), ("close", "H", "EXPECTED_E_OR_C")):
            response = process({**self.cases["buy_at_limit"]["request"], "op": operation, "model": model})
            self.assertEqual(response["status"], "STOP")
            self.assertEqual(response["issues"][0]["reason"], issue)

    def test_payout_before_sale_release_and_no_duplicate_capital(self):
        sale, transition, payout, release = self.example["rights_sale_chain"]
        refused = self.example["rights_when_exit_refused"]
        self.assertEqual(sale["rights"]["response"], refused["rights"]["response"])
        self.assertEqual(refused["advance"]["response"]["unfilled_exits"], ["SYN.015"])
        self.assertEqual(refused["advance"]["response"]["account"]["stock"], {"SYN.015": 10})
        self.assertEqual(refused["advance"]["response"]["account"]["unsettled"], [])
        sale_account = sale["advance"]["response"]["account"]
        payout_account = payout["advance"]["response"]["account"]
        release_account = release["advance"]["response"]["account"]
        self.assertEqual(transition["advance"]["response"]["paid_micro"], 0)
        self.assertEqual(payout["advance"]["response"]["paid_micro"], 5_000_000)
        self.assertEqual(payout["date"], "2020-02-05")
        self.assertEqual(payout_account["cash_micro"] - sale_account["cash_micro"], 5_000_000)
        self.assertEqual(payout_account["unsettled"], sale_account["unsettled"])
        self.assertEqual(payout_account["rights"], [])
        self.assertEqual(release_account["unsettled"], [])
        self.assertEqual(release_account["cash_micro"] - payout_account["cash_micro"], 1_051_684_400)
        self.assertEqual(release_account["nav_micro"], sale_account["nav_micro"])

    def test_standalone_import_and_reproducibility(self):
        spec = spec_from_file_location("hq_r64_sol_4", HERE / "adapter.py")
        if spec is None or spec.loader is None:
            self.fail("missing role adapter")
        imported = module_from_spec(spec)
        spec.loader.exec_module(imported)
        for case in self.cases.values():
            request = deepcopy(case["request"])
            self.assertEqual(imported.process(request), case["response"])
            self.assertEqual(request, case["request"])


if __name__ == "__main__":
    unittest.main()
