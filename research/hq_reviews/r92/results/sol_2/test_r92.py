"""Авторские проверки изоляции, непрерывности и денежной сверки R92"""

import csv
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from driver import Rejected, calendar_grid, compare, drive, kit, revalue
from examples import ZZ, accepted_day, actions_for, close_for, demonstrations, fixture, reserve_for
from isolated import load_inputs, load_probe, measure
from run import AUTHOR_TESTS, number, run, usd


ROOT = Path(__file__).resolve().parents[5]
CASES, CALENDARS = load_inputs(ROOT)


def refusal(status, key):
    return dict(status=status, issues=[dict(key=key, reason="Авторская проба")])


def prefix(case, through, *, physical=False):
    if not physical:
        return dict(case, through=through)
    return dict(case, through=through,
                sessions={day: row for day, row in case["sessions"].items() if day <= through},
                signals={day: row for day, row in case["signals"].items() if row["next_session"] <= through})


class DatedMapping(dict):
    """Тестовая лента отказывает при попытке прочитать будущий объект"""

    def __init__(self, rows, last_day):
        super().__init__(rows)
        self.last_day = last_day

    def __getitem__(self, day):
        if day > self.last_day:
            raise AssertionError(f"Доступ к будущему закрытию {day}")
        return super().__getitem__(day)


class Calls:
    """Двойник отдельных операций, результаты не относятся к политикам H, B или M"""

    def __init__(self, year, model, lot=1000, fail_exit=False):
        self.calendar = CALENDARS[year]
        self.start = self.calendar[0]["date"]
        self.model = model
        self.lot = lot
        self.fail_exit = fail_exit
        self.trace = []

    def __call__(self, request):
        self.trace.append(request)
        kind = request["op"]
        assert request["model"] == self.model and request["synthetic"] is True
        if kind == "decide":
            kit.check_snapshot(request)
            assert not ({"sessions", "prices_cents", "events"} & request.keys())
            live = request["active"]
            held = request["account"]["stock"]
            targets = dict.fromkeys([*live, *held], 0)
            if request["date"] == self.start:
                targets[ZZ] = self.lot
            return dict(status="OK", request_sha256=kit.digest(request),
                        targets={key: dict(shares=qty, rule="CELL") for key, qty in targets.items()},
                        proof=dict(label="TEST_DOUBLE"))
        if kind == "packet":
            stock = request["account"]["stock"]
            orders = []
            for code, target in request["targets"].items():
                qty = stock.get(code, 0)
                change = target["shares"] - qty
                if change:
                    orders.append(dict(security_id=code, held=qty, change=change, required_exit=code not in request["active"],
                                       limit_cents=1100 if change > 0 else (1100 if self.fail_exit else 800)))
            return dict(status="OK", orders=orders, reserve_micro=reserve_for(orders))
        if kind == "rights":
            return actions_for()
        if kind == "close":
            prices = request["prices_cents"]
            needed = set(request["account"]["stock"]) | {order["security_id"] for order in request["orders"]}
            if needed - prices.keys():
                return refusal("UNKNOWN", f"prices_cents/{min(needed - prices.keys())}")
            return close_for(self.calendar, request["date"], request["orders"], prices)
        if kind == "day":
            return accepted_day(ROOT)(request)
        raise AssertionError(kind)


class TestDriver(unittest.TestCase):
    def one_path(self, year, model, idx=2, lot=1000):
        case, calendar = CASES[year], CALENDARS[year]
        trading, _ = calendar_grid(calendar, year)
        return drive(prefix(case, trading[idx]), calendar, model, Calls(year, model, lot))

    def test_explicit_and_physical_prefix_on_both_calendars(self):
        for year in CASES:
            with self.subTest(year=year):
                case, calendar = CASES[year], CALENDARS[year]
                trading, _ = calendar_grid(calendar, year)
                first, second = trading[1:3]
                bounded = dict(prefix(case, second), sessions=DatedMapping(case["sessions"], second),
                               signals=DatedMapping(case["signals"], trading[0]))
                calls = Calls(year, "H")
                actual = drive(bounded, calendar, "H", calls)
                physical = drive(prefix(case, second, physical=True), calendar, "H", Calls(year, "H"))
                self.assertEqual(actual, physical)
                self.assertEqual(actual["status"], "OK")
                self.assertEqual([row["date"] for row in actual["days"]], [first, second])
                self.assertEqual([r["op"] for r in calls.trace],
                                 ["decide", "packet", "rights", "close", "day", "rights", "close", "day"])
                self.assertEqual(calls.trace[0]["next_session"], first)
                self.assertIsNone(actual["days"][1]["decision"])
                self.assertEqual(actual["initial"]["stock"], {})

    def test_initial_only_prefix_and_no_common_transitions(self):
        year = "2019"
        calendar, case = CALENDARS[year], CASES[year]
        calls = Calls(year, "H")
        zero = drive(prefix(case, calendar[0]["date"], physical=True), calendar, "H", calls)
        self.assertEqual(zero["status"], "OK")
        self.assertEqual(calls.trace, [])
        result = compare(dict(H=zero, B=self.one_path(year, "B"), M=self.one_path(year, "M")))
        self.assertEqual((result["status"], result["last_date"], result["transitions"]),
                         ("UNKNOWN", calendar[0]["date"], 0))
        self.assertEqual(result["books"], {})
        self.assertEqual(result["pairs"], {})

    def test_unannounced_short_input_stops_at_first_absence(self):
        year = "2019"
        case, calendar = CASES[year], CALENDARS[year]
        trading, _ = calendar_grid(calendar, year)
        explicit = prefix(case, trading[1], physical=True)
        explicit.pop("through")
        path = drive(explicit, calendar, "H", Calls(year, "H"))
        self.assertEqual(path["status"], "UNKNOWN")
        self.assertEqual((path["stop_date"], path["stop_op"]), (trading[2], "observation"))
        self.assertEqual([row["date"] for row in path["days"]], [trading[1]])

    def test_missing_needed_close_is_unknown_without_committing_the_bad_day(self):
        year = "2021"
        case, calendar = CASES[year], CALENDARS[year]
        trading, _ = calendar_grid(calendar, year)
        expected = self.one_path(year, "H", idx=1)["days"]
        for quote in ("ABSENT", None, "", "UNKNOWN"):
            with self.subTest(quote=quote):
                broken = deepcopy(prefix(case, trading[2], physical=True))
                prices = broken["sessions"][trading[2]]["prices_cents"]
                if quote == "ABSENT":
                    del prices[ZZ]
                else:
                    prices[ZZ] = quote
                calls = Calls(year, "H")
                path = drive(broken, calendar, "H", calls)
                self.assertEqual((path["status"], path["stop_date"], path["stop_op"]),
                                 ("UNKNOWN", trading[2], "close"))
                self.assertEqual(path["days"], expected)
                self.assertEqual(calls.trace[-1]["op"], "close")

    def test_crossed_request_hash_is_rejected_before_packet(self):
        year = "2019"
        tail = "2019-01-02"
        calls = Calls(year, "H")

        def altered(request):
            return dict(calls(request), request_sha256="0" * 64)

        path = drive(prefix(CASES[year], tail), CALENDARS[year], "H", altered)
        self.assertEqual((path["status"], path["stop_op"], path["days"]), ("STOP", "decide", []))
        self.assertEqual([r["op"] for r in calls.trace], ["decide"])

    def test_required_exit_refusal_blocks_the_following_signal(self):
        year = "2019"
        case, calendar = CASES[year], CALENDARS[year]
        calls = Calls(year, "H", fail_exit=True)
        start, first_change, next_signal = sorted(case["signals"])[:3]
        through = case["signals"][next_signal]["next_session"]
        path = drive(prefix(case, through), calendar, "H", calls)
        self.assertEqual((path["status"], path["stop_date"], path["stop_op"]),
                         ("STOP", next_signal, "decide"))
        self.assertEqual([request["date"] for request in calls.trace if request["op"] == "decide"],
                         [start, first_change])
        failed = next(row["day"] for row in path["days"] if row["date"] == case["signals"][first_change]["next_session"])
        self.assertEqual((failed["failed_exits"], failed["fees_micro"]), ([ZZ], 0))
        self.assertEqual(path["days"][-1]["date"], next_signal)
        self.assertEqual(path["days"][-1]["day"]["account"]["stock"][ZZ], 1000)
        self.assertTrue(all(row["date"] <= next_signal for row in calls.trace))

    def test_common_prefix_metrics_and_per_issue_attribution(self):
        year = "2021"
        paths = {model: self.one_path(year, model, idx, lot)
                 for model, idx, lot in (("H", 2, 1000), ("B", 3, 500), ("M", 2, 1000))}
        self.assertTrue(all(path["status"] == "OK" for path in paths.values()))
        paths["B"]["days"][-1]["day"]["account"]["nav_micro"] = "LATER_VALUE"
        result = compare(paths)
        self.assertEqual((result["status"], result["transitions"]), ("OK", 2))
        h = result["books"]["H"]
        for key in ("growth_micro", "log_growth_bp", "max_drawdown_bp", "price_audit"):
            self.assertIn(key, h)
        verified = h["daily"][-1]["revaluation"]
        self.assertEqual(verified["residual_micro"], 0)
        self.assertEqual(verified["by_security"][0]["opening_qty"], 1000)
        self.assertNotEqual(verified["price_move_micro"], 0)
        self.assertEqual(h["price_audit"]["by_security_micro"], {ZZ: verified["price_move_micro"]})
        self.assertEqual(result["pairs"]["H-M"]["price_move_diff_micro"], 0)
        self.assertEqual(result["pairs"]["H-M"]["log_diff_bp"], 0)

    def test_discontinuous_path_is_rejected_even_beyond_common_boundary(self):
        year = "2019"
        paths = {model: self.one_path(year, model, idx)
                 for model, idx in (("H", 2), ("B", 3), ("M", 2))}
        paths["B"]["days"][-1]["date"] = paths["B"]["days"][-2]["date"]
        self.assertEqual(compare(paths)["status"], "STOP")

    def test_sum_preserving_swapped_end_marks_are_detected_by_security(self):
        year = "2019"
        case, calendar = CASES[year], CALENDARS[year]
        request, obs, _ = fixture(case, calendar, 1, "FULL_SELL")
        old, when = request["account"], request["date"]
        codes = [ZZ, "CUSIP.ZZ0000002"]
        old["stock"] = dict.fromkeys(codes, 1000)
        old["marks_cents"] = {code: case["signals"][old["date"]]["marks_cents"][code] for code in codes}
        old["cash_micro"] = old["nav_micro"] - sum(old["marks_cents"].values()) * 1000 * 10000
        quotes = {code: obs["prices_cents"][code] for code in codes}
        request.update(orders=[], reserve_micro=0, close=close_for(calendar, when, [], quotes))
        accepted = accepted_day(ROOT)(request)
        self.assertEqual(accepted["status"], "OK")
        step = dict(date=when, observation=obs, day=accepted, orders=[], actions=request["actions"],
                    close=request["close"])
        self.assertEqual(revalue(old, step)["residual_micro"], 0)
        marks = accepted["account"]["marks_cents"]
        marks[codes[0]], marks[codes[1]] = marks[codes[1]], marks[codes[0]]
        with self.assertRaises(Rejected) as conflict:
            revalue(old, step)
        self.assertEqual(conflict.exception.status, "STOP")
        self.assertIn("marks_cents", conflict.exception.issues[0]["key"])

    def test_unverified_price_conflict_stops_even_when_totals_were_accepted(self):
        _, status = demonstrations(ROOT, CASES, CALENDARS)
        self.assertEqual(status["MISSING_CLOSE"]["status"], "UNKNOWN")
        self.assertEqual(status["CLOSE_CONFLICT"]["status"], "STOP")


class TestIsolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.probe = staticmethod(load_probe(ROOT))
        cls.data = {year: measure(CASES[year], CALENDARS[year], cls.probe) for year in CASES}

    def test_all_dates_and_both_telescoping_checks(self):
        for year, data in self.data.items():
            self.assertEqual(len(data["fixed_daily"]), 252)
            self.assertEqual(len(data["fixed_windows"]), 12)
            self.assertEqual(len(data["fixed_endpoints"]), 176)
            self.assertTrue(all(row["residual_micro"] == 0 for row in data["fixed_windows"] + data["fixed_endpoints"]))
            self.assertEqual(data["fixed_daily"][0]["price_move_micro"], 0)
            self.assertEqual(data["fixed_daily"][0]["previous_date"], data["fixed_daily"][0]["signal"])
            self.assertEqual(data["fixed_daily"][1]["previous_date"], data["fixed_daily"][0]["date"])
            self.assertEqual(max(abs(row["price_move_micro"]) for row in data["fixed_daily"]), 6_430_000)

    def test_missing_close_is_never_carried_and_endpoint_remains_available(self):
        year, when, then = "2019", "2019-02-05", "2019-02-06"
        case = deepcopy(CASES[year])
        del case["sessions"][when]["prices_cents"][ZZ]
        data = measure(case, CALENDARS[year], self.probe)
        broken_days = [row for row in data["fixed_daily"] if row["status"] == "UNKNOWN"]
        self.assertEqual([row["date"] for row in broken_days], [when, then])
        self.assertTrue(all(row["price_move_micro"] is None and row["missing"] == ZZ for row in broken_days))
        measured = next(row for row in data["fixed_windows"] if row["signal"] == "2019-01-31")
        self.assertEqual(measured["status"], "UNKNOWN")
        self.assertIsNone(measured["daily_sum_micro"])
        self.assertIsInstance(measured["endpoints_micro"], int)

    def test_opposite_directions_have_a_small_net_and_large_cancellation(self):
        data = self.data["2019"]
        when = max(data["fixed_daily"], key=lambda row: row["cancellation_micro"])
        self.assertEqual((when["date"], when["price_move_micro"], when["cancellation_micro"]),
                         ("2019-08-30", 210_000, 18_960_000))
        rows = [r for r in data["fixed_by_security"] if r["date"] == when["date"]]
        self.assertEqual(sum(abs(r["price_move_micro"]) for r in rows), 19_170_000)
        self.assertTrue(any(row["price_move_micro"] < 0 for row in rows))

    def test_distinct_buy_full_sale_and_accrual_examples(self):
        rows, _ = demonstrations(ROOT, CASES, CALENDARS)
        buy, sale, award, unfilled = rows
        self.assertEqual((buy["opening_qty"], buy["price_move_micro"], buy["wrong_minus_actual_micro"]),
                         (0, 0, 10_000_000))
        self.assertEqual((sale["closing_qty"], sale["price_move_micro"], sale["closing_qty_move_micro"]),
                         (0, -10_000_000, 0))
        self.assertEqual((award["earned_micro"], award["paid_micro"], award["nav_change_micro"]),
                         (25_000_000, 25_000_000, 12_228_000))
        self.assertEqual((unfilled["commission_micro"], unfilled["failed_exits"], unfilled["closing_qty"]),
                         (0, ZZ, 1000))

    def test_output_format_and_statuses(self):
        self.assertEqual((number(100), usd(-10_000_000), usd(34_800_000)), ("100", "-10", "34,8"))
        with TemporaryDirectory() as work:
            folder = Path(work) / "output"
            run(ROOT, folder)
            with (folder / "fixed_daily.csv").open(newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 504)
            self.assertEqual(len({(row["year"], row["date"]) for row in rows}), 504)
            report = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual({row["status"] for row in report["probes"].values()}, {"STOP", "UNKNOWN"})
            text = (folder / "section.md").read_text(encoding="utf-8")
            self.assertIn("завышает объясненный прирост на 10 USD", text)
        count = sum(len(unittest.defaultTestLoader.getTestCaseNames(cls))
                    for cls in (TestDriver, TestIsolation))
        self.assertEqual(count, AUTHOR_TESTS)
