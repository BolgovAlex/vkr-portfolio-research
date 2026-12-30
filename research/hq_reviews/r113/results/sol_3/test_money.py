import importlib.util
from pathlib import Path
import unittest

from money import check_step
from run import block_rows, cash_gaps, final_claims, order_detail, reconcile_chain_state, track_exits


def order(key, **overrides):
    fields = {
        "model": "H", "budget": "1", "step": "72", "key": key,
        "active": "1", "selected": "0", "old": "5", "target": "0",
        "initial": "-5", "conditional": "-5", "sent": "-5", "filled": "-5", "after": "0",
        "limit": "100", "price": "100", "required": "1",
        "mark": "100", "close": "100", "units": "2000", "dividend": "10000", "sale": "4998500",
    }
    return {**fields, **{name: str(value) for name, value in overrides.items()}}


def buy(**overrides):
    fields = {
        "selected": 1, "old": 0, "target": 3, "initial": 3, "conditional": 3,
        "sent": 3, "filled": 3, "after": 3, "price": 99, "required": 0,
        "close": 105, "units": 42000, "dividend": 0, "sale": 0,
    }
    return order("T002", **{**fields, **overrides})


def ledger(**overrides):
    fields = {
        "model": "H", "budget": "1", "step": 72, "action": "FULL", "gate": "ADMITTED",
        "opening": 100_000_000, "nav": 105_000_000, "reserve": 3_000_900,
        "paid": 2_970_891, "sales": 4_998_500, "earned": 10_000, "cash": 97_029_109,
        "claims": 5_008_500, "nav_after": 105_187_609, "orders": 2, "fills": 2,
        "gross": 7_970_000, "mark_value": 8_000_000, "fee": 2_391,
        "slippage": -30_000, "revaluation": 150_000, "required": 1, "confirmed": 1,
    }
    return {name: str(value) for name, value in {**fields, **overrides}.items()}


class StepTests(unittest.TestCase):
    def test_exact_purchase_sale_rights_and_nav(self):
        actual = check_step(ledger(), [order("T001"), buy()])
        self.assertEqual(actual, (2_970_891, 4_998_500, 10_000, 97_029_109, 5_008_500, 105_187_609))
        self.assertTrue(all(type(value) is int for value in actual))

    def test_required_sale_refusal_preserves_right_and_blocks_buy(self):
        row = ledger(
            gate="SALE_FAILED", reserve=0, paid=0, sales=0, cash=100_000_000, claims=10_000,
            nav_after=105_010_000, orders=1, fills=0, gross=0, mark_value=0,
            fee=0, slippage=0, revaluation=0, confirmed=0,
        )
        refused = order("T001", price=99, filled=0, after=5, sale=0)
        cancelled = buy(sent=0, filled=0, after=0, price="")
        self.assertEqual(check_step(row, [refused, cancelled]), (0, 0, 10_000, 100_000_000, 10_000, 105_010_000))

    def test_stop_continues_sales_and_carries_claims(self):
        row = ledger(
            action="STOP", gate="NO_GUARANTEE", reserve=0, paid=0, cash=100_000_000,
            nav_after=105_008_500, orders=1, fills=1, gross=5_000_000, mark_value=5_000_000,
            fee=1_500, slippage=0, revaluation=0, required="", confirmed="",
        )
        cancelled = buy(sent=0, filled=0, after=0, price="", required="")
        sale = order("T001", required="")
        self.assertEqual(check_step(row, [sale, cancelled]), (0, 4_998_500, 10_000, 100_000_000, 5_008_500, 105_008_500))

    def test_refused_buy_still_uses_reserve(self):
        refused = buy(price=101, filled=0, after=0)
        row = ledger(
            paid=0, cash=100_000_000, nav_after=105_008_500, orders=2, fills=1,
            gross=5_000_000, mark_value=5_000_000, fee=1_500, slippage=0, revaluation=0,
        )
        self.assertEqual(check_step(row, [order("T001"), refused])[0], 0)
        with self.assertRaisesRegex(ValueError, "не сходится reserve"):
            check_step({**row, "reserve": "0"}, [order("T001"), refused])

    def test_wrong_nominal_right_or_sale_is_detected(self):
        for changes, cause in (
            ({"dividend": 0}, "прежним количеством"),
            ({"sale": 5_000_000}, "чистая выручка"),
            ({"after": 1}, "конечный остаток"),
            ({"price": 99}, "исполнение"),
        ):
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(ValueError, cause):
                    check_step(ledger(), [order("T001", **changes), buy()])

    def test_no_same_step_cash_credit(self):
        with self.assertRaisesRegex(ValueError, "не сходится cash"):
            check_step(ledger(cash=102_027_609), [order("T001"), buy()])

    def test_duplicate_and_wrong_step(self):
        with self.assertRaisesRegex(ValueError, "повтор выпуска"):
            check_step(ledger(), [order("T001"), order("T001"), buy()])
        with self.assertRaisesRegex(ValueError, "другого счета или шага"):
            check_step(ledger(), [order("T001", step=73), buy()])

    def test_missing_not_zero_and_no_implicit_numeric_conversion(self):
        for value in ("", None, True, 2_970_891):
            with self.subTest(value=value):
                row = {**ledger(), "paid": value}
                with self.assertRaisesRegex(ValueError, "paid"):
                    check_step(row, [order("T001"), buy()])

    def test_import_by_full_path(self):
        spec = importlib.util.spec_from_file_location("r113_money_test", Path(__file__).with_name("money.py").resolve())
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertEqual(module.check_step(ledger(), [order("T001"), buy()])[2], 10_000)


class CarryTests(unittest.TestCase):
    def test_joint_exclusion_only_and_equal_cash(self):
        gaps = cash_gaps(150, 100, 20, 40)
        self.assertEqual(gaps["deficit_case"], "JOINT_EXCLUSION_ONLY")
        self.assertEqual(gaps["deficit_without_both_micro"], 10)
        self.assertEqual(gaps["deficit_without_sales_micro"], 0)
        self.assertEqual(cash_gaps(150, 100, 10, 40)["deficit_case"], "NONE")

    def test_intersection_and_zeros(self):
        gaps = cash_gaps(100, 90, 15, 20)
        self.assertEqual(gaps["deficit_case"], "BOTH_INDIVIDUALLY")
        self.assertEqual((gaps["deficit_without_dividends_micro"], gaps["deficit_without_sales_micro"]), (5, 10))
        self.assertEqual(cash_gaps(0, 0, 0, 0)["deficit_without_both_micro"], 0)

    def test_block_uses_mean_opening_nav_for_turnover(self):
        rows = [
            {"model": "H", "block": 0, "step": step, "reserve_micro": 0,
             "nav_before_micro": nav_before, "nav_after_micro": nav_after, "gross_micro": gross,
             **cash_gaps(0, 0, 0, 0)}
            for step, nav_before, nav_after, gross in [(72, 1000, 1100, 100), (73, 1100, 900, 200)]
        ]
        block = list(block_rows(rows))[0]
        self.assertEqual((block["opening_nav_micro"], block["closing_nav_micro"]), (1000, 900))
        self.assertEqual(block["loss_ratio"], 0.1)
        self.assertEqual(block["turnover_ratio"], float(2 / 7))

    def test_settlement_and_holdings_match_on_next_open(self):
        previous = {"cash": 97_029_109, "earned": 10_000, "sales": 4_998_500, "nav_after": 105_187_609}
        carry = {"T002": (3, 105)}
        nxt = ledger(step=73, opening=102_037_609, nav=105_187_609)
        held = order("T002", old=3, after=3, mark=105, close=106, initial=0, sent=0, filled=0)
        actual = reconcile_chain_state(73, "H", nxt, [held], (previous, carry))
        self.assertEqual(actual, (97_029_109, 10_000, 4_998_500, {"T002": (3, 106)}))
        with self.assertRaisesRegex(ValueError, "зачисление"):
            reconcile_chain_state(73, "H", {**nxt, "opening": "102027609"}, [held], (previous, carry))

    def test_final_accruals_do_not_record_release(self):
        claims = list(final_claims("H", [order("T001", step=599)]))
        self.assertEqual([(r["claim_id"], r["amount_micro"]) for r in claims],
                         [("599/D/T001", 10_000), ("599/S/T001", 4_998_500)])
        self.assertTrue(all(r["released_step"] is None and r["due_step"] == 600 for r in claims))


class RightsTests(unittest.TestCase):
    def test_retry_after_refusal_and_exit_episode(self):
        pending = {}
        attempts = [
            order("T001", active=0, filled=0, after=5, price=99, sale=0),
            order("T001", active=0),
        ]
        rows = [order_detail("H", 72 + i, row, pending) for i, row in enumerate(attempts)]
        self.assertEqual(rows[1]["retry_after_step"], 72)
        self.assertEqual(rows[0]["missed_if_after_micro"], 0)
        self.assertEqual(rows[1]["missed_if_after_micro"], 10_000)
        self.assertEqual(pending, {})
        exit_row = list(track_exits(rows))[0]
        self.assertEqual((exit_row["steps"], exit_row["status"], exit_row["earned_micro"]), (2, "SOLD", 20_000))

    def test_purchase_changes_counterfactual_right_only(self):
        item = order_detail("H", 72, buy(), {})
        self.assertEqual(item["dividend_micro"], 0)
        self.assertEqual(item["extra_if_after_micro"], 126_000)


if __name__ == "__main__":
    unittest.main()
