import unittest

from settlement import EvidenceError, analyze, cash_gaps

START = 100_000_000_000
CHAIN = (("H", "0"),)


def order(step, key, *, old, sent, filled, active=1, units=0, sale=0):
    return {
        "model": "H", "budget": "0", "step": str(step), "key": key,
        "old": str(old), "sent": str(sent), "filled": str(filled), "after": str(old + filled),
        "active": str(active), "units": str(units), "dividend": str(old * units), "sale": str(sale),
        "mark": "100", "close": "100", "price": "100" if sent else "", "limit": "100" if sent else "",
    }


def ledger(step, *, opening, paid, earned, sales, old, after, gate="ADMITTED"):
    opening += START
    cash = opening - paid
    claims = earned + sales
    fields = {
        "step": step, "opening": opening, "reserve": paid, "paid": paid, "cash": cash,
        "earned": earned, "sales": sales, "claims": claims,
        "nav": opening + 1_000_000 * old, "nav_after": cash + claims + 1_000_000 * after,
    }
    return {
        "model": "H", "budget": "0", "gate": gate,
        "action": "STOP" if gate == "NO_GUARANTEE" else "FULL",
        **{name: str(number) for name, number in fields.items()},
    }


def sample():
    orders = [
        order(0, "T001", old=0, sent=10, filled=10, units=10),
        order(1, "T001", old=10, sent=-4, filled=-4, units=2_000, sale=3_998_800),
        order(2, "T001", old=6, sent=-6, filled=0, units=3_000, active=0),
        order(3, "T001", old=6, sent=-6, filled=-6, units=4_000, sale=5_998_200, active=0),
        order(4, "T002", old=0, sent=0, filled=0),
    ]
    snapshots = [
        ledger(0, opening=0, paid=10_003_000, earned=0, sales=0, old=0, after=10),
        ledger(1, opening=-10_003_000, paid=0, earned=20_000, sales=3_998_800, old=10, after=6),
        ledger(2, opening=-5_984_200, paid=0, earned=18_000, sales=0, old=6, after=6, gate="SALE_FAILED"),
        ledger(3, opening=-5_966_200, paid=0, earned=24_000, sales=5_998_200, old=6, after=0, gate="NO_GUARANTEE"),
        ledger(4, opening=56_000, paid=0, earned=0, sales=0, old=0, after=0),
    ]
    return snapshots, orders


class CashTests(unittest.TestCase):
    def test_only_both_exclusions_create_deficit(self):
        gaps = cash_gaps(150, 100, 20, 40)
        self.assertEqual(gaps["slack_without_dividends_micro"], 30)
        self.assertEqual(gaps["slack_without_sales_micro"], 10)
        self.assertEqual(gaps["deficit_both_micro"], 10)
        self.assertEqual(gaps["both_only"], 1)

    def test_equality_and_zero_reserve_are_feasible(self):
        for inputs in [(150, 100, 10, 40), (60, 0, 20, 40), (0, 0, 0, 0)]:
            with self.subTest(inputs=inputs):
                gaps = cash_gaps(*inputs)
                self.assertEqual(gaps["slack_without_both_micro"], 0)
                self.assertEqual(gaps["both_only"], 0)

    def test_dividends_alone_can_be_critical(self):
        gaps = cash_gaps(150, 140, 20, 5)
        self.assertEqual(gaps["deficit_dividends_micro"], 10)
        self.assertEqual(gaps["deficit_sales_micro"], 0)
        self.assertEqual(gaps["deficit_both_micro"], 15)
        self.assertEqual(gaps["both_only"], 0)

    def test_reserve_cannot_exceed_opening(self):
        with self.assertRaisesRegex(EvidenceError, "несогласованные суммы"):
            cash_gaps(20, 21, 0, 0)


class SettlementTests(unittest.TestCase):
    def test_ends_open_and_does_not_spend_proceeds_on_same_step(self):
        snapshots, orders = sample()
        result = analyze(reversed(snapshots[:4]), reversed(orders[:4]), chains=CHAIN, step_count=4)
        self.assertEqual(result.claims, [{
            "model": "H", "budget": "0", "steps": 4,
            "dividends": 62_000, "sales": 9_997_000,
            "released_dividends": 38_000, "released_sales": 3_998_800,
            "end_dividends": 24_000, "end_sales": 5_998_200,
        }])
        self.assertEqual(result.states[1]["cash"], START - 10_003_000)
        self.assertEqual(result.states[2]["opening"], START - 5_984_200)
        final = result.details[-1]
        self.assertEqual((final["old"], final["after"], final["dividend_micro"]), (6, 0, 24_000))
        self.assertEqual((final["due_step"], final["release_step"], final["status"]), (4, None, "OPEN_AT_END"))

    def test_receipt_survives_absence_of_source_key(self):
        result = analyze(*sample(), chains=CHAIN, step_count=5)
        final = result.states[-1]
        self.assertEqual((final["released_dividends_micro"], final["released_sales_micro"]), (24_000, 5_998_200))
        self.assertEqual((final["earned"], final["sales"]), (0, 0))
        sale = result.details[-1]
        self.assertEqual((sale["key"], sale["release_step"], sale["status"]), ("T001", 4, "RELEASED"))
        self.assertEqual((result.claims[0]["end_dividends"], result.claims[0]["end_sales"]), (0, 0))

    def test_positive_negative_and_rejected_sale(self):
        result = analyze(*sample(), chains=CHAIN, step_count=5)
        cases = {row["case"]: row for row in result.rights_cases}
        for case, funded, bias in [
            ("FIRST_PURCHASE", 0, 100),
            ("PARTIAL_SALE", 20_000, -8_000),
            ("FULL_SALE", 24_000, -24_000),
            ("SALE_REJECTED", 18_000, 0),
        ]:
            with self.subTest(case=case):
                self.assertEqual(cases[case]["dividend_micro"], funded)
                self.assertEqual(cases[case]["closing_net_micro"], bias)
        self.assertEqual(sum(row["closing_abs_micro"] for row in result.states), 32_100)
        self.assertEqual(sum(row["closing_net_micro"] for row in result.states), -31_900)
        refusal = result.details[2]
        self.assertEqual((refusal["case"], refusal["active"], refusal["sale_micro"]), ("SALE_REJECTED", 0, 0))
        self.assertEqual(cases["SALE_REJECTED"]["inactive_retained_entitled_rows"], 1)

    def test_reentry_does_not_get_entitlement_on_new_shares(self):
        snapshots, orders = sample()
        orders[4] = order(4, "T001", old=0, sent=1, filled=1, units=99)
        snapshots[4] = ledger(4, opening=56_000, paid=1_000_300, earned=0, sales=0, old=0, after=1)
        result = analyze(snapshots, orders, chains=CHAIN, step_count=5)
        purchase = result.details[-1]
        self.assertEqual((purchase["case"], purchase["status"]), ("REPURCHASE", "NO_CLAIM"))
        self.assertEqual((purchase["dividend_micro"], purchase["closing_bias_micro"]), (0, 99))

    def test_refused_buy_reserves_cash_without_payment(self):
        offer = order(0, "T001", old=0, sent=2, filled=0, units=2_000)
        offer["price"] = "101"
        account = ledger(0, opening=0, paid=0, earned=0, sales=0, old=0, after=0)
        account["reserve"] = "2000600"
        result = analyze([account], [offer], chains=CHAIN, step_count=1)
        state = result.states[0]
        self.assertEqual((state["reserve"], state["paid"], state["cash"]), (2_000_600, 0, START))
        self.assertEqual((state["first_purchase_rows"], state["earned"]), (0, 0))

    def test_opening_must_agree_with_preceding_cash_and_releases(self):
        snapshots, orders = sample()
        snapshots[2]["opening"] = str(START - 10_003_000 + 3_998_800)
        with self.assertRaisesRegex(EvidenceError, "погашение на открытии") as failure:
            analyze(snapshots, orders, chains=CHAIN, step_count=5)
        self.assertEqual(failure.exception.status, "STOP")

    def test_opening_position_and_amounts_must_agree(self):
        for field, value, reason in [
            ("sale", "3998801", "чистая выручка"),
            ("dividend", "12000", "прежним количеством"),
        ]:
            with self.subTest(field=field):
                snapshots, orders = sample()
                orders[1][field] = value
                with self.assertRaisesRegex(EvidenceError, reason):
                    analyze(snapshots, orders, chains=CHAIN, step_count=5)

    def test_missing_value_remains_unknown_and_duplicate_stops(self):
        snapshots, orders = sample()
        orders[1]["units"] = ""
        with self.assertRaisesRegex(EvidenceError, "пустое поле units") as failure:
            analyze(snapshots, orders, chains=CHAIN, step_count=5)
        self.assertEqual(failure.exception.status, "UNKNOWN")
        snapshots, orders = sample()
        with self.assertRaisesRegex(EvidenceError, "повтор строки выпуска") as failure:
            analyze(snapshots, [*orders, orders[0]], chains=CHAIN, step_count=5)
        self.assertEqual(failure.exception.status, "STOP")
        orders[2] = order(2, "T999", old=0, sent=0, filled=0)
        with self.assertRaisesRegex(EvidenceError, "нет прежней позиции T001") as failure:
            analyze(snapshots, orders, chains=CHAIN, step_count=5)
        self.assertEqual(failure.exception.status, "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
