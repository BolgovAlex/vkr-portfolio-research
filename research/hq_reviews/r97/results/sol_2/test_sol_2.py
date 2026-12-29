"""Авторские проверки изолированных свидетельств и датированной передачи"""

from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

import day
import driver
import run
from r97_sol_2_checks import REVIEWS, ledger
from r97_sol_2_examples import CODE, OTHER, account, calendars, empty_actions, examples


ROOT = REVIEWS.parents[1]
CALENDARS = calendars(ROOT)


def projection(year):
    source = REVIEWS / "r93/shared" / f"control_{year}.json"
    return json.loads(source.read_text(encoding="utf-8"))


class DayTest(unittest.TestCase):
    def assert_rejection(self, request, status, key):
        result = day.process(request)
        self.assertEqual(result["status"], status, result)
        self.assertIn(key, result["issues"][0]["key"])
        self.assertNotIn("account", result)

    def test_purchase_at_limit_uses_trade_for_cash_and_close_for_mark(self):
        for year in ledger.YEARS:
            with self.subTest(year=year):
                request = examples(year, CALENDARS[year])["buy"]
                before = deepcopy(request)
                result = day.process(request)
                self.assertEqual(request, before)
                self.assertEqual(result["status"], "OK", result)
                self.assertEqual(result["account"]["stock"], {CODE: 100})
                self.assertEqual(result["account"]["marks_cents"], {CODE: 1000})
                self.assertEqual(result["account"]["cash_micro"], 98_998_699_700)
                self.assertEqual(result["account"]["nav_micro"], 99_998_699_700)
                self.assertEqual(result["fees_micro"], 300_300)
                self.assertEqual(result["slip_micro"], 1_000_000)
                self.assertEqual(result["decomposition"]["buy_with_fee_micro"], request["reserve_micro"])

    def test_sale_and_payment_leave_independent_receivables(self):
        for year, release in (("2019", "2019-02-06"), ("2021", "2021-02-04")):
            with self.subTest(year=year):
                request = examples(year, CALENDARS[year])["sell_and_payment"]
                result = day.process(request)
                self.assertEqual(result["status"], "OK", result)
                account_after = result["account"]
                self.assertEqual(account_after["stock"], {})
                self.assertEqual(account_after["nav_micro"], 100_016_700_000)
                self.assertEqual(account_after["cash_micro"], 99_012_000_000)
                self.assertEqual(account_after["unsettled"],
                                 [dict(security_id=CODE, origin=request["date"], release=release,
                                       amount_micro=999_700_000)])
                self.assertEqual(account_after["rights"], request["actions"]["earned"])
                self.assertEqual(account_after["paid_at_close"], request["actions"]["paid"])
                self.assertEqual(result["fees_micro"], 300_000)
                self.assertEqual(result["slip_micro"], 2_000_000)
                self.assertEqual(result["decomposition"]["price_move_micro"], 2_000_000)
                self.assertEqual(result["decomposition"]["earned_micro"], 5_000_000)

    def test_free_cash_timing_and_release_do_not_change_nav(self):
        inputs = examples("2019", CALENDARS["2019"])
        paid = day.process(inputs["payment_at_signal"])
        self.assertEqual(paid["status"], "OK", paid)
        self.assertEqual(paid["decision_account"]["cash_micro"], 99_000_000_000)
        self.assertEqual(paid["account"]["cash_micro"], 99_012_000_000)
        self.assertEqual(paid["decision_account"]["rights"], inputs["payment_at_signal"]["actions"]["paid"])
        self.assertEqual(paid["decision_account"]["nav_micro"], paid["account"]["nav_micro"])
        released = day.process(inputs["release"])
        self.assertEqual(released["status"], "OK", released)
        self.assertEqual(released["released_micro"], 999_700_000)
        self.assertEqual(released["account"]["nav_micro"], inputs["release"]["account"]["nav_micro"])
        self.assertEqual(released["account"]["unsettled"], [])
        self.assertEqual(released["account"]["cash_micro"], 100_011_700_000)

    def test_failed_required_sale_records_the_day_and_rights(self):
        request = examples("2019", CALENDARS["2019"])["refused_required_sale"]
        result = day.process(request)
        self.assertEqual(result["status"], "OK", result)
        self.assertEqual(result["failed_exits"], [CODE])
        self.assertEqual(result["account"]["marks_cents"], {CODE: 1002})
        self.assertEqual(result["account"]["unsettled"], [])
        self.assertEqual(result["account"]["rights"][0]["amount_micro"], 5_000_000)
        self.assertEqual(result["account"]["nav_micro"], 100_019_000_000)
        self.assertEqual(result["slip_micro"], 0)

    def test_unknown_price_and_inconsistent_prices_have_distinct_statuses(self):
        base = examples("2019", CALENDARS["2019"])["buy"]
        for value in (None, "", "UNKNOWN", 0, -1, 1000, 1002):
            for price_type in ("C", "P"):
                # Для C=1000 запись остается настоящим контролем
                if price_type == "C" and value == 1000:
                    continue
                with self.subTest(price_type=price_type, value=value):
                    request = deepcopy(base)
                    if price_type == "C":
                        request["close"]["prices_cents"][CODE] = value
                    else:
                        request["close"]["fills"][0]["price_cents"] = value
                    status = "UNKNOWN" if value in (None, "", "UNKNOWN") else "STOP"
                    self.assert_rejection(request, status, "close/")
        absent = deepcopy(base)
        absent["close"]["prices_cents"].clear()
        self.assert_rejection(absent, "UNKNOWN", "close/prices_cents")
        del base["close"]["fills"][0]["price_cents"]
        self.assert_rejection(base, "UNKNOWN", "price_cents")

    def test_sign_limit_fee_and_reply_completeness(self):
        base = examples("2019", CALENDARS["2019"])
        self.assert_rejection(base["fee_at_mark_instead_of_trade"], "STOP", "fee_micro")
        variants = [
            ("fills", [], "close/fills"),
            ("fills", [base["buy"]["close"]["fills"][0]] * 2, "close/fills"),
            ("filled", -100, "filled"),
            ("filled", 99, "filled"),
            ("filled", 0, "filled"),
            ("change", -100, "close/fills"),
            ("required_exit", True, "close/fills"),
        ]
        for key, value, issue in variants:
            with self.subTest(key=key, value=value):
                request = deepcopy(base["buy"])
                target = request["close"] if key == "fills" else request["close"]["fills"][0]
                target[key] = value
                self.assert_rejection(request, "STOP", issue)
        beyond = base["buy"]
        beyond["orders"][0]["limit_cents"] = 1000
        beyond["reserve_micro"] = 1_000_300_000
        self.assert_rejection(beyond, "STOP", "filled")

    def test_unsettled_sale_and_right_cannot_fund_same_session(self):
        request = examples("2019", CALENDARS["2019"])["sell_and_payment"]
        old_rights = request["account"]["rights"]
        request["account"] = account(request["signal"], 500_000_000, {CODE: 100}, rights=old_rights)
        purchase = examples("2019", CALENDARS["2019"])["buy"]
        request["orders"].append(dict(purchase["orders"][0], security_id=OTHER))
        request["close"]["fills"].append(dict(purchase["close"]["fills"][0], security_id=OTHER))
        request["close"]["prices_cents"][OTHER] = 1000
        request["reserve_micro"] = purchase["reserve_micro"]
        self.assert_rejection(request, "STOP", "reserve_micro")

    def test_wrong_release_wrong_nav_and_new_right_after_buy_are_rejected(self):
        base = examples("2019", CALENDARS["2019"])
        wrong_release = deepcopy(base["sell_and_payment"])
        wrong_release["close"]["fills"][0]["release"] = wrong_release["date"]
        self.assert_rejection(wrong_release, "STOP", "release")
        wrong_nav = deepcopy(base["buy"])
        wrong_nav["account"]["nav_micro"] += 1
        self.assert_rejection(wrong_nav, "STOP", "nav_micro")
        purchase = base["buy"]
        new_right = dict(security_id=CODE, origin=purchase["date"], planned="OUTSIDE", amount_micro=10_000_000)
        purchase["actions"].update(earned=[new_right], earned_micro=10_000_000, rights=[new_right])
        self.assert_rejection(purchase, "STOP", "actions/earned")

    def test_strict_scope_and_upstream_status(self):
        request = examples("2019", CALENDARS["2019"])["buy"]
        self.assert_rejection(dict(request, synthetic=False), "STOP", "synthetic")
        extra = deepcopy(request)
        extra["close"]["prices_cents"]["CUSIP.123456789"] = 1000
        self.assert_rejection(extra, "STOP", "security_id")
        for op in ("actions", "close"):
            for status in ("STOP", "UNKNOWN"):
                with self.subTest(op=op, status=status):
                    answer = {"status": status, "issues": [{"key": "probe", "reason": "Проверяемый отказ"}]}
                    self.assert_rejection(dict(request, **{op: answer}), status, op + "/probe")


class ScriptedCalls:
    """Фиксированные ответы для теста передачи, без решения или движка"""

    def __init__(self, year, calendar):
        self.year = year
        self.grid = ledger.Calendar(year, calendar)
        self.inputs = examples(year, calendar)
        self.calls = []
        self.alter = None

    def __call__(self, request):
        self.calls.append(deepcopy(request))
        operation, when = request["op"], request["date"]
        first = self.grid.signals[0]
        if operation == "decide":
            answer = dict(status="OK", targets={CODE: 100 if when == first else 0}, proof={},
                          request_sha256=driver.kit.digest(request))
        elif operation == "packet":
            example = self.inputs["buy" if when == first else "refused_required_sale"]
            answer = dict(status="OK", orders=example["orders"], reserve_micro=example["reserve_micro"])
        elif operation == "rights":
            answer = empty_actions()
        elif operation == "close":
            fills = []
            if request["orders"]:
                example = self.inputs["buy" if request["signal"] == first else "refused_required_sale"]
                fills = example["close"]["fills"]
            answer = dict(status="OK", prices_cents=request["prices_cents"], fills=fills)
        elif operation == "day":
            answer = day.process(request)
        else:
            raise AssertionError(operation)
        if self.alter:
            return self.alter(request, deepcopy(answer))
        return answer


def control_prefix(year, through_index=1):
    """Только календарная и сигнальная привязки R93, ответы сделок заданы явно"""
    case = projection(year)
    grid = ledger.Calendar(year, CALENDARS[year])
    through = grid.trading[through_index]
    next_sessions = {grid.trading[grid.trading.index(signal) + 1]: signal for signal in grid.signals}
    for when in grid.trading[1:through_index + 1]:
        # Обычный день с искусственной ценой, на сигнале используется закрепленная отметка
        signal, price = grid.owner(when), 1000
        if when in next_sessions and signal != grid.start:
            price = 1002
        if when in case["signals"]:
            price = case["signals"][when]["marks_cents"][CODE]
        case["sessions"][when] = dict(ids=[CODE], prices_cents={CODE: price}, events=[], signal=signal)
    case["through"] = through
    return case


class DriverTest(unittest.TestCase):
    def test_explicit_prefix_and_digest_both_years(self):
        for year in ledger.YEARS:
            with self.subTest(year=year):
                case = control_prefix(year)
                first, start = case["through"], f"{int(year) - 1}-12-31"
                call = ScriptedCalls(year, CALENDARS[year])
                full = driver.drive(case, CALENDARS[year], "H", call)
                cut = dict(case, sessions={first: case["sessions"][first]}, signals={start: case["signals"][start]})
                trimmed = driver.drive(cut, CALENDARS[year], "H", ScriptedCalls(year, CALENDARS[year]))
                self.assertEqual(full["status"], "OK", full.get("issues"))
                self.assertEqual(full, trimmed)
                self.assertEqual(len(full["days"]), 1)
                self.assertEqual(full["days"][0]["day"]["slip_micro"], 1_000_000)
                self.assertEqual([q["op"] for q in call.calls], ["decide", "packet", "rights", "close", "day"])
                decision = call.calls[0]
                self.assertEqual(decision["account"], full["initial"])
                self.assertFalse({"sessions", "signals", "calendar", "close", "fills"} & decision.keys())
                self.assertEqual(list(decision["forecast"]["forecasts"]), ["history"])

    def test_zero_through_vs_first_missing_date(self):
        year = "2019"
        case = control_prefix(year)
        case["sessions"] = {case["through"]: case["sessions"][case["through"]]}
        del case["through"]
        result = driver.drive(case, CALENDARS[year], "H", ScriptedCalls(year, CALENDARS[year]))
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(len(result["days"]), 1)
        self.assertEqual(result["stop_date"], "2019-01-03")
        call = ScriptedCalls(year, CALENDARS[year])
        initial = driver.drive(dict(case, through="2018-12-31"), CALENDARS[year], "H", call)
        self.assertEqual(initial["status"], "OK")
        self.assertEqual(initial["days"], [])
        self.assertEqual(call.calls, [])

    def test_bad_reply_for_day_and_digest_do_not_append(self):
        year = "2019"
        case = control_prefix(year)
        for op, key, value in (("day", "slip_micro", 0), ("decide", "request_sha256", "bad")):
            with self.subTest(op=op):
                call = ScriptedCalls(year, CALENDARS[year])
                call.alter = lambda req, res: dict(res, **{key: value}) if req["op"] == op else res
                result = driver.drive(case, CALENDARS[year], "H", call)
                self.assertEqual(result["status"], "STOP")
                self.assertEqual(result["stop_op"], op)
                self.assertEqual(result["days"], [])
                self.assertEqual(call.calls[-1]["op"], op)

    def test_driver_rejects_consistent_execution_with_replaced_close_mark(self):
        year = "2019"
        case = control_prefix(year)
        call = ScriptedCalls(year, CALENDARS[year])

        def replace_mark(request, reply):
            if request["op"] == "close":
                reply["prices_cents"][CODE] = 999
                reply["fills"][0].update(price_cents=1000, fee_micro=300_000)
            return reply

        call.alter = replace_mark
        result = driver.drive(case, CALENDARS[year], "H", call)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["stop_op"], "day")
        self.assertEqual(result["issues"][0]["key"], "H/2019-01-02/close/prices_cents")
        self.assertEqual(result["days"], [])

    def test_non_synthetic_metadata_cannot_reach_the_callback(self):
        year = "2019"
        case = control_prefix(year)
        call = ScriptedCalls(year, CALENDARS[year])
        result = driver.drive(dict(case, synthetic=False), CALENDARS[year], "H", call)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(call.calls, [])

    def test_failed_close_retains_independent_prefix_and_blocks_next_decision(self):
        year = "2019"
        call = ScriptedCalls(year, CALENDARS[year])
        signal = call.grid.signals[2]
        case = control_prefix(year, call.grid.trading.index(signal) + 1)
        result = driver.drive(case, CALENDARS[year], "H", call)
        self.assertEqual(result["status"], "STOP", result["issues"])
        self.assertEqual(result["stop_op"], "decide")
        self.assertEqual(result["stop_date"], signal)
        self.assertEqual(result["days"][-1]["date"], signal)
        self.assertEqual(result["days"][-1]["day"]["account"]["stock"], {CODE: 100})
        self.assertEqual([q["date"] for q in call.calls if q["op"] == "decide"], list(call.grid.signals[:2]))
        self.assertEqual(call.calls[-1]["date"], signal)
        failed = next(step for step in result["days"] if step["day"]["failed_exits"])
        self.assertEqual(failed["date"], "2019-02-01")
        self.assertEqual(failed["day"]["slip_micro"], 0)
        second_decision = [q for q in call.calls if q["op"] == "decide"][1]
        previous = next(step for step in result["days"] if step["date"] == second_decision["date"])
        self.assertEqual(second_decision["account"], previous["day"]["decision_account"])


class ArchiveTest(unittest.TestCase):
    def test_archived_accounting_gaps_and_statuses(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "output"
            run.run(ROOT, output)
            result = json.loads((output / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual(result["archive_closes"], 1512)
        self.assertEqual(result["adaptive"]["status"], "UNKNOWN")
        self.assertEqual(result["market"]["status"], "STOP")
        self.assertEqual(len(result["annual"]), 6)
        self.assertEqual({row["status"] for row in result["examples"]}, {"OK", "UNKNOWN", "STOP"})
        h2021 = next(r for r in result["annual"] if r["year"] == "2021" and r["model"] == "H")
        self.assertEqual(h2021["delta_nav_micro"], 4_441_639_972)
        self.assertEqual(h2021["max_gap_micro"], 21_243_416_310)
        self.assertEqual(h2021["max_signal_gap_micro"], 274_500_000)


if __name__ == "__main__":
    unittest.main()
