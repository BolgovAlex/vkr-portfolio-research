import unittest
from copy import deepcopy

from adapter import process

BUY = "CUSIP.000000001"
SELL = "CUSIP.000000002"
REFUSED = "CUSIP.000000003"
HELD = "CUSIP.000000004"
UNUSED = "CUSIP.000000005"
SIGNAL = "2020-03-31"
SESSION = "2020-04-01"
DAYS = [
    "2020-03-27", "2020-03-30", SIGNAL, SESSION,
    "2020-04-02", "2020-04-03", "2020-04-06", "2020-04-07",
]


def quote(security_id, cents, *, date=SESSION):
    usd = "" if cents is None else f"{cents // 100}.{cents % 100:02d}"
    return {
        "signal": SIGNAL,
        "date": date,
        "security_id": security_id,
        "source_rows": "0" if cents is None else "1",
        "source_status": "" if cents is None else "conditional_nominal_vendor_close",
        "source_close_usd": usd,
        "share_factor_from_anchor": "" if cents is None else "1.0",
        "cash_failure": "" if cents is None else "false",
        "basis_failure": "" if cents is None else "false",
        "unit": "USD",
        "unit_evidence": "" if cents is None else "nominal_close_candidate_usd",
        "admissible": "UNKNOWN" if cents is None else "OK",
        "admissible_close_usd": usd,
        "reason": "SOURCE_MISSING" if cents is None else "",
    }


def order(security_id, held, change, limit, *, required_exit=False):
    return {
        "security_id": security_id,
        "held": held,
        "change": change,
        "limit_cents": limit,
        "required_exit": required_exit,
    }


def settle(*, release="2020-04-06"):
    return {
        "sale_date": SESSION,
        "settlement_t_plus_2": "2020-04-03",
        "first_open_on_or_after": "2020-04-03",
        "first_open_strictly_after": release,
        "actual_cash_available": "UNKNOWN",
        "r22_short_queue": "NOT_APPLICABLE",
    }


def account(*, date=SIGNAL, cash=32_009_600, rights=(), unsettled=()):
    stock = {SELL: 3, HELD: 1}
    marks = {SELL: 1_000, HELD: 1_600}
    equity = sum(stock[security_id] * cents * 10_000 for security_id, cents in marks.items())
    queue = list(unsettled)
    open_rights = list(rights)
    return {
        "model": "H",
        "date": date,
        "stock": stock,
        "marks_cents": marks,
        "cash_micro": cash,
        "rights": open_rights,
        "unsettled": queue,
        "nav_micro": cash + equity + sum(row["amount_micro"] for row in queue + open_rights),
    }


def request():
    return {
        "op": "close",
        "model": "H",
        "date": SESSION,
        "signal": SIGNAL,
        "days": list(DAYS),
        "account": account(),
        "orders": [
            order(BUY, 0, 2, 1_000),
            order(SELL, 3, -2, 950),
            order(REFUSED, 0, 1, 1_200),
        ],
        "closes": [quote(BUY, 1_000), quote(SELL, 950), quote(REFUSED, 1_201), quote(HELD, 1_610)],
        "execution": [quote(BUY, 1_000), quote(SELL, 950), quote(REFUSED, 1_201)],
        "settlement": [settle()],
    }


class CloseAdapterTest(unittest.TestCase):
    def assert_problem(self, response, status):
        self.assertEqual(response["status"], status, response)
        self.assertTrue(response["issues"])
        for issue in response["issues"]:
            self.assertIsInstance(issue["key"], str)
            self.assertIsInstance(issue["reason"], str)
            self.assertTrue(issue["key"])
            self.assertTrue(issue["reason"])
        self.assertFalse(response.get("fills"))
        self.assertFalse(response.get("prices_cents"))

    def test_limit_equality_and_row_refusal_with_exact_buy_reserve(self):
        plan = request()
        original = deepcopy(plan)

        result = process(plan)

        self.assertEqual(plan, original)
        self.assertEqual(result["status"], "OK", result)
        self.assertEqual(result["prices_cents"], {BUY: 1_000, SELL: 950, REFUSED: 1_201, HELD: 1_610})
        expected = {
            BUY: (2, 2, 1_000, 6_000, False, None),
            SELL: (-2, -2, 950, 5_700, False, "2020-04-06"),
            REFUSED: (1, 0, 1_201, 0, False, None),
        }
        fields = ("change", "filled", "price_cents", "fee_micro", "required_exit", "release")
        self.assertEqual([row["security_id"] for row in result["fills"]], list(expected))
        for fill in result["fills"]:
            self.assertEqual(tuple(fill[field] for field in fields), expected[fill["security_id"]])

    def test_missing_execution_price_cannot_be_reported_as_refusal(self):
        known = [quote(BUY, 1_000), quote(SELL, 950)]
        for execution in (known, [*known, quote(REFUSED, None)]):
            with self.subTest(execution=execution[-1]["security_id"]):
                plan = request()
                plan["execution"] = execution
                response = process(plan)
                self.assert_problem(response, "UNKNOWN")
                self.assertTrue(any(REFUSED in issue["key"] for issue in response["issues"]), response)

    def test_valuation_needs_separate_close_for_order_and_held_shares(self):
        for missing in (BUY, HELD):
            with self.subTest(missing=missing):
                plan = request()
                plan["closes"] = [row for row in plan["closes"] if row["security_id"] != missing]
                response = process(plan)
                self.assert_problem(response, "UNKNOWN")
                self.assertTrue(any(missing in issue["key"] for issue in response["issues"]), response)

    def test_contradictory_source_duplicate_order_and_future_row_are_stops(self):
        modifications = (
            ("execution", [quote(BUY, 999), quote(SELL, 950), quote(REFUSED, 1_201)]),
            ("execution", request()["execution"] + [quote(REFUSED, 1_201)]),
            ("orders", request()["orders"] + [order(REFUSED, 0, 1, 1_200)]),
            ("closes", request()["closes"] + [quote(UNUSED, None, date="2020-04-02")]),
        )
        for field, value in modifications:
            with self.subTest(field=field, rows=len(value)):
                plan = request()
                plan[field] = value
                self.assert_problem(process(plan), "STOP")

    def test_oversell_and_changed_position_version_are_stops(self):
        for held, change in ((3, -4), (2, -2)):
            with self.subTest(held=held, change=change):
                plan = request()
                plan["orders"][1] = order(SELL, held, change, 950)
                self.assert_problem(process(plan), "STOP")

    def test_reserve_cannot_use_proceeds_rights_or_already_unsettled_money(self):
        plan = request()
        plan["account"] = account(
            cash=32_009_599,
            rights=({"security_id": HELD, "origin": "2020-03-30", "planned": SESSION, "amount_micro": 2_000_000},),
            unsettled=({"security_id": HELD, "origin": "2020-03-27", "release": SESSION, "amount_micro": 2_000_000},),
        )

        self.assert_problem(process(plan), "STOP")

    def test_missing_release_stops_only_a_filled_sale(self):
        plan = request()
        plan["settlement"] = [settle(release="UNKNOWN")]
        self.assert_problem(process(plan), "UNKNOWN")

        plan["orders"][1] = order(SELL, 3, -3, 951, required_exit=True)
        result = process(plan)
        self.assertEqual(result["status"], "OK", result)
        rejected_sale = next(row for row in result["fills"] if row["security_id"] == SELL)
        self.assertEqual(rejected_sale["change"], -3)
        self.assertEqual(rejected_sale["filled"], 0)
        self.assertEqual(rejected_sale["fee_micro"], 0)
        self.assertEqual(rejected_sale["price_cents"], 950)
        self.assertTrue(rejected_sale["required_exit"])
        self.assertIsNone(rejected_sale["release"])

        plan["orders"].pop(1)
        plan["execution"].pop(1)
        plan["settlement"] = []
        result = process(plan)
        self.assertEqual(result["status"], "OK", result)
        self.assertEqual(set(result["prices_cents"]), {BUY, SELL, REFUSED, HELD})

    def test_market_without_orders_keeps_local_missing_price_in_diagnostics(self):
        plan = request()
        next_day = "2020-04-02"
        plan.update(
            date=next_day,
            account=account(date=SESSION),
            orders=[],
            execution=[],
            settlement=[],
            closes=[quote(SELL, 945, date=next_day), quote(HELD, 1_700, date=next_day), quote(UNUSED, None, date=next_day)],
        )

        result = process(plan)

        self.assertEqual(result["status"], "OK", result)
        self.assertEqual(result["prices_cents"], {SELL: 945, HELD: 1_700})
        self.assertEqual(result["fills"], [])
        self.assertTrue(any(UNUSED in issue["key"] for issue in result["diagnostics"]), result)

        plan["orders"] = [order(BUY, 0, 1, 1_000)]
        self.assert_problem(process(plan), "STOP")


if __name__ == "__main__":
    unittest.main()
