"""Авторские проверки общего префикса, разности и кассовой границы"""

from bisect import bisect_right
from copy import deepcopy
from functools import lru_cache
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from archived import archive_histories, calendars, position_changes
from capital_gap import HistoryError, compare_history
from driver import MODELS, Rejected, calendar_grid, compare, drive, kit, load_code, rights_map
from isolated_case import cash_boundary, isolated_cash
from run import AUTHOR_TESTS, SPEC, run


ROOT = Path(__file__).resolve().parents[5]
CALENDARS = calendars(ROOT)
CASES = {year: json.loads((ROOT / SPEC / f"shared/control_{year}.json").read_text(encoding="utf-8"))
         for year in CALENDARS}
KEEP = "CUSIP.ZZ0000002"
EXIT = "CUSIP.ZZ0000001"


def trim(case, through, physical=False):
    if not physical:
        return dict(case, through=through)
    return dict(case, through=through,
                sessions={day: row for day, row in case["sessions"].items() if day <= through},
                signals={day: row for day, row in case["signals"].items() if row["next_session"] <= through})


class DatedMapping(dict):
    def __init__(self, value, through):
        super().__init__(value)
        self.through = through

    def __getitem__(self, key):
        if key > self.through:
            raise AssertionError(f"Доступ за границу {key}")
        return super().__getitem__(key)


class Tape:
    """Двойники отдельных операций, цели заданы только для тестов"""

    def __init__(self, year, model, opening=10, *, code=KEEP, next_qty=10, fail_exit=False):
        self.calendar = CALENDARS[year]
        self.start = self.calendar[0]["date"]
        self.trading = [r["date"] for r in self.calendar if r["trading"] == "1"]
        self.settlement = [r["date"] for r in self.calendar if r["settlement"] == "1"]
        self.model = model
        self.opening = opening
        self.code = code
        self.next_qty = next_qty
        self.fail_exit = fail_exit
        self.trace = []
        self.day = day_adapter()

    def decide(self, request):
        kit.check_snapshot(request)
        assert not ({"sessions", "signals", "prices_cents", "events"} & request.keys())
        method = kit.METHOD[self.model]
        assert list(request["forecast"]["forecasts"]) == [method]
        stock = request["account"]["stock"]
        target = dict.fromkeys([*request["active"], *stock], 0)
        if self.code in request["active"]:
            target[self.code] = self.opening if request["date"] == self.start else self.next_qty
        return dict(status="OK", request_sha256=kit.digest(request),
                    targets={code: dict(shares=q, rule="CELL") for code, q in target.items()},
                    proof={"label": "TEST_DOUBLE"})

    def packet(self, request):
        stock = request["account"]["stock"]
        orders = []
        for code, row in request["targets"].items():
            held = stock.get(code, 0)
            change = row["shares"] - held
            mandatory = code not in request["active"]
            if change:
                limit = 1200 if change > 0 or mandatory and self.fail_exit else 800
                orders.append(dict(security_id=code, held=held, change=change, limit_cents=limit, required_exit=mandatory))
        reserve = sum(max(order["change"], 0) * order["limit_cents"] * 10003 for order in orders)
        return dict(status="OK", orders=orders, reserve_micro=reserve)

    @staticmethod
    def rights(request):
        return dict(status="OK", rights=request["account"]["rights"], earned=[], paid=[], earned_micro=0, paid_micro=0)

    def close(self, request):
        orders, prices = request["orders"], request["prices_cents"]
        necessary = request["account"]["stock"].keys() | {o["security_id"] for o in orders}
        if needed := necessary - prices.keys():
            return dict(status="UNKNOWN", issues=[{"key": min(needed), "reason": "Нет нужного Close"}])
        fills = []
        for order in orders:
            code, change = order["security_id"], order["change"]
            price = prices[code]
            qty = change if (price - order["limit_cents"]) * change <= 0 else 0
            release = None
            if qty < 0:
                due = self.settlement[bisect_right(self.settlement, request["date"]) + 1]
                release = self.trading[bisect_right(self.trading, due)]
            fills.append(dict(security_id=code, change=change, filled=qty, price_cents=price,
                              fee_micro=3 * abs(qty) * price, required_exit=order["required_exit"], release=release))
        return dict(status="OK", prices_cents=prices, fills=fills)

    def __call__(self, request):
        self.trace.append(request)
        assert request["model"] == self.model
        return self.day(request) if request["op"] == "day" else getattr(self, request["op"])(request)


@lru_cache(maxsize=1)
def day_adapter():
    path = ROOT / "research/hq_reviews/r83/results/sol_2/adapter.py"
    return load_code("_r93_sol2_test_r83_day", path,
                     "1f27e8154d6421ff2d569f24e5b017433a376f457c202ac5086f9fef6b71ffc7").process


class TestDriver(unittest.TestCase):
    def make_path(self, year, model, length, **kwargs):
        trading, _ = calendar_grid(CALENDARS[year], year)
        tape = Tape(year, model, **kwargs)
        return drive(trim(CASES[year], trading[length]), CALENDARS[year], model, tape)

    def test_pinned_forecast_and_physical_prefix_on_both_calendars(self):
        for year in CASES:
            with self.subTest(year=year):
                case, calendar = CASES[year], CALENDARS[year]
                trading, _ = calendar_grid(calendar, year)
                first, second = trading[1:3]
                guarded = dict(trim(case, second), sessions=DatedMapping(case["sessions"], second),
                               signals=DatedMapping(case["signals"], trading[0]))
                calls = Tape(year, "B")
                actual = drive(guarded, calendar, "B", calls)
                shorter = drive(trim(case, second, True), calendar, "B", Tape(year, "B"))
                self.assertEqual(actual, shorter)
                self.assertEqual((actual["status"], [row["date"] for row in actual["days"]]), ("OK", [first, second]))
                self.assertEqual([x["op"] for x in calls.trace],
                                 ["decide", "packet", "rights", "close", "day", "rights", "close", "day"])
                requested = calls.trace[0]
                self.assertEqual(list(requested["forecast"]["forecasts"]), ["boosted_market"])
                self.assertEqual(requested["forecast"]["forecasts"]["boosted_market"],
                                 case["signals"][trading[0]]["forecasts"]["boosted_market"])

    def test_next_signal_uses_separate_accounts_even_with_same_method(self):
        year = "2019"
        case, calendar = CASES[year], CALENDARS[year]
        second = sorted(case["signals"])[1]
        through = case["signals"][second]["next_session"]
        h = Tape(year, "H", opening=10)
        m = Tape(year, "M", opening=15)
        a = drive(trim(case, through), calendar, "H", h)
        b = drive(trim(case, through), calendar, "M", m)
        self.assertEqual((a["status"], b["status"]), ("OK", "OK"))
        ah, am = [next(call for call in tape.trace if call["op"] == "decide" and call["date"] == second)
                  for tape in (h, m)]
        self.assertEqual(ah["forecast"], am["forecast"])
        self.assertEqual((ah["account"]["stock"][KEEP], am["account"]["stock"][KEEP]), (10, 15))
        self.assertNotEqual(kit.digest(ah), kit.digest(am))
        after_h, after_m = (path["days"][-1]["day"]["account"] for path in (a, b))
        self.assertEqual(after_h["stock"], after_m["stock"])
        self.assertNotEqual(after_h["cash_micro"], after_m["cash_micro"])
        self.assertNotEqual(after_h["nav_micro"], after_m["nav_micro"])

    def test_digest_conflict_before_packet(self):
        year = "2019"
        tape = Tape(year, "H")

        def crossed(request):
            return dict(tape(request), request_sha256="0" * 64)

        path = drive(trim(CASES[year], "2019-01-02"), CALENDARS[year], "H", crossed)
        self.assertEqual((path["status"], path["stop_op"], path["days"]), ("STOP", "decide", []))
        self.assertEqual([call["op"] for call in tape.trace], ["decide"])

    def test_failed_mandatory_sale_retains_the_last_day_and_blocks_next_decision(self):
        year = "2019"
        case, calendar = CASES[year], CALENDARS[year]
        first, second, third = sorted(case["signals"])[:3]
        through = case["signals"][third]["next_session"]
        tape = Tape(year, "H", code=EXIT, fail_exit=True)
        path = drive(trim(case, through), calendar, "H", tape)
        self.assertEqual((path["status"], path["stop_op"], path["stop_date"]), ("STOP", "decide", third))
        self.assertEqual([r["date"] for r in tape.trace if r["op"] == "decide"], [first, second])
        first_after_change = case["signals"][second]["next_session"]
        day = next(row["day"] for row in path["days"] if row["date"] == first_after_change)
        self.assertEqual((day["fees_micro"], day["failed_exits"], day["account"]["stock"][EXIT]), (0, [EXIT], 10))
        self.assertEqual(path["days"][-1]["date"], third)

    def test_quote_gap_preserves_the_preceding_confirmed_close(self):
        year = "2021"
        trading, _ = calendar_grid(CALENDARS[year], year)
        case = deepcopy(trim(CASES[year], trading[2], True))
        del case["sessions"][trading[2]]["prices_cents"][KEEP]
        result = drive(case, CALENDARS[year], "H", Tape(year, "H"))
        self.assertEqual((result["status"], result["stop_date"], result["stop_op"]),
                         ("UNKNOWN", trading[2], "close"))
        self.assertEqual(result["days"], self.make_path(year, "H", 1)["days"])

    def test_initial_zero_is_not_a_comparison(self):
        paths = {model: self.make_path("2019", model, 0) for model in MODELS}
        result = compare(paths)
        self.assertEqual((result["status"], result["transitions"], result["pairs"]), ("UNKNOWN", 0, {}))
        self.assertEqual(result["initial_nav_differences_micro"], {"H-M": 0, "H-B": 0, "B-M": 0})
        paths["H"]["initial"]["cash_micro"] -= 1
        self.assertEqual(compare(paths)["status"], "STOP")

    def test_common_prefix_ignores_later_amounts_and_preserves_partial_book(self):
        year = "2021"
        paths = {model: self.make_path(year, model, 3 if model != "B" else 2, opening=amount)
                 for model, amount in (("H", 15), ("B", 8), ("M", 15))}
        paths["B"].update(status="UNKNOWN", issues=[{"key": "close", "reason": "Авторская граница"}],
                          stop_op="close", stop_date=paths["H"]["days"][2]["date"])
        paths["H"]["days"][2]["day"]["account"]["nav_micro"] = "LATER"
        result = compare(paths)
        self.assertEqual((result["status"], result["transitions"]), ("OK", 2))
        self.assertEqual(result["limits"]["B"]["status"], "UNKNOWN")
        self.assertEqual(result["pairs"]["H-M"]["log_diff_bp"], 0)
        pair = result["pairs"]["H-B"]["history"]
        self.assertEqual(pair["through"], result["last_date"])
        self.assertEqual(pair["checkpoints"]["before_second_signal"]["status"], "UNKNOWN")
        self.assertEqual(pair["first_difference"]["targets"]["date"], "2020-12-31")
        self.assertEqual(pair["first_difference"]["targets"]["confirmed_close"], "2021-01-04")
        self.assertEqual(pair["totals"]["nav_diff_micro"], result["pairs"]["H-B"]["nav_diff_micro"])
        self.assertTrue(all(row["residual_micro"] == 0 for row in pair["rows"]))

    def test_signal_and_prior_close_must_agree_on_intersection(self):
        year = "2019"
        orig = CASES[year]
        second = sorted(orig["signals"])[1]
        case = deepcopy(trim(orig, orig["signals"][second]["next_session"], True))
        case["signals"][second]["marks_cents"][KEEP] += 1
        tape = Tape(year, "H")
        path = drive(case, CALENDARS[year], "H", tape)
        self.assertEqual((path["status"], path["stop_op"], path["stop_date"]), ("STOP", "decide", second))
        self.assertIn("marks_cents", path["issues"][0]["key"])
        self.assertEqual(len([r for r in tape.trace if r["op"] == "decide"]), 1)


def micro_rows(gaps):
    out = []
    previous = 0
    for idx, gap in enumerate(gaps, 1):
        day = f"2000-01-{idx + 1:02d}"
        out.append(dict(date=day, signal="2000-01-01", targets={KEEP: 1} if idx == 1 else None,
                        orders={KEEP: 1} if idx == 1 else {}, stock={KEEP: 1},
                        rights=(0, 0, 0), free_cash_micro=50 + gap, nav_micro=100 + gap,
                        price_move_micro=gap - previous, earned_micro=0, negative_fees_micro=0))
        previous = gap
    return out


def micro_compare(left, right):
    return compare_history("2000", "H-M", left, right, initial_date="2000-01-01",
                           first_close="2000-01-02", second_signal="2000-01-04")


class TestHistory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.reports = {(row["year"], row["pair"]): row for row in archive_histories(ROOT, CALENDARS)}

    def test_reconvergence_returns_to_zero_and_leader_switches(self):
        left = micro_rows([10, 0, -5, 0, -7, 7])
        right = micro_rows([0] * len(left))
        right[0]["stock"] = {EXIT: 1}
        right[0]["targets"] = {EXIT: 1}
        right[0]["orders"] = {EXIT: 1}
        got = micro_compare(left, right)
        self.assertEqual(got["counts"]["equal_count_different_composition"], 1)
        self.assertEqual(got["counts"]["equal_quantities_different_nav"], 3)
        self.assertEqual(got["first_quantities_reunited"]["date"], "2000-01-03")
        self.assertEqual(got["first_quantities_reunited"]["nav_diff_micro"], 0)
        self.assertEqual(got["zero_returns"], ["2000-01-03", "2000-01-05"])
        self.assertEqual([r["leader"] for r in got["leader_changes"]], ["M", "H"])
        self.assertEqual(got["first_difference"]["rights"]["status"], "NOT_OBSERVED")

    def test_same_total_rights_with_different_keys_are_distinct(self):
        template = dict(origin="2000-01-02", planned="OUTSIDE", amount_micro=25)
        left_right = dict(template, security_id=KEEP)
        right_right = dict(template, security_id=EXIT)
        actions = dict(earned=[], paid=[])
        left = micro_rows([0])
        right = micro_rows([0])
        left[0]["rights"] = rights_map(dict(rights=[left_right]), actions, "left")
        right[0]["rights"] = rights_map(dict(rights=[right_right]), actions, "right")
        result = micro_compare(left, right)
        self.assertEqual(result["first_difference"]["rights"]["date"], "2000-01-02")
        self.assertEqual(result["counts"]["nav_differences"], 0)

    def test_reject_inconsistent_accounting_or_dates(self):
        right = micro_rows([0, 0])
        left = micro_rows([1, 2])
        with self.assertRaises(HistoryError):
            micro_compare(left[:-1], right)
        left[1]["price_move_micro"] = 2
        with self.assertRaisesRegex(HistoryError, "дневными статьями"):
            micro_compare(left, right)

    def test_archived_equal_and_distinct_pairs(self):
        self.assertEqual(len(self.reports), 6)
        for year in CALENDARS:
            hm, hb, bm = (self.reports[year, pair] for pair in ("H-M", "H-B", "B-M"))
            self.assertEqual((hm["transitions"], hb["transitions"], bm["transitions"]), (252, 252, 252))
            self.assertEqual(hm["counts"]["nav_differences"], 0)
            self.assertEqual(hm["counts"]["orders_differences"], 0)
            self.assertEqual(hb["counts"]["equal_count_different_composition"], 252)
            self.assertEqual(hb["counts"]["later_target_differences"], 11)
            self.assertEqual(hb["counts"]["rights_differences"], 65)
            self.assertEqual(hb["rights_scope"], "PUBLISHED_TOTALS")
            self.assertEqual(hb["totals"]["nav_diff_micro"], -bm["totals"]["nav_diff_micro"])
            self.assertTrue(all(row["residual_micro"] == 0 for row in hb["rows"] + hm["rows"] + bm["rows"]))

    def test_archived_checkpoints_and_signs(self):
        report = self.reports["2019", "H-B"]
        self.assertEqual(report["checkpoints"]["first_close"]["nav_diff_micro"], -9069)
        signal = report["checkpoints"]["before_second_signal"]
        self.assertEqual(signal["date"], "2019-01-31")
        self.assertEqual((signal["nav_diff_micro"], signal["cumulative_earned_diff_micro"]),
                         (204_530_931, 230_500_000))
        self.assertEqual(report["totals"]["nav_diff_micro"], 4_647_721_314)
        self.assertEqual(self.reports["2021", "H-B"]["totals"]["nav_diff_micro"], 4_582_033_307)
        self.assertEqual([r["date"] for r in report["leader_changes"]],
                         ["2019-01-03", "2019-01-30", "2019-01-31"])

    def test_archived_per_issue_tampering_is_rejected(self):
        row = dict(opening_qty="1", closing_qty="1", filled_qty="0", previous_mark_cents="900",
                   close_cents="901", account_mark_cents="901", price_move_micro="0",
                   trade_at_close_micro="0", equity_change_micro="10000", fee_micro="0")
        with self.assertRaises(Rejected) as caught:
            position_changes({KEEP: row}, {KEEP: 1}, {KEEP: 900}, "test")
        self.assertEqual(caught.exception.status, "STOP")

    def test_equal_quantities_keep_different_cash_boundaries(self):
        rows, evidence = isolated_cash(ROOT, CALENDARS["2019"])
        self.assertEqual([row["closing_shares"] for row in rows], [11, 11])
        self.assertEqual([row["fundable_shares"] for row in rows], [2, 1])
        self.assertEqual([row["full_reserve_gap_micro"] for row in rows], [6503, -500])
        self.assertEqual(evidence["nav_diff_micro"], 7003)
        self.assertEqual(evidence["free_cash_diff_micro"], 7003)
        self.assertFalse(evidence["order_sent"])
        self.assertEqual(cash_boundary(2, 1000, 20_006_000)["fundable_shares"], 2)
        self.assertEqual(cash_boundary(2, 1000, 20_005_999)["fundable_shares"], 1)

    def test_reproducible_outputs_and_probe_statuses(self):
        with TemporaryDirectory() as work:
            folder = Path(work) / "output"
            run(ROOT, folder)
            summary = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
            with (folder / "archive_daily.csv").open(newline="", encoding="utf-8") as file:
                rows = list(csv.DictReader(file))
            self.assertEqual(len(rows), 1512)
            self.assertEqual(len({(r["year"], r["pair"], r["date"]) for r in rows}), 1512)
            self.assertEqual({row["status"] for row in summary["probes"].values()}, {"STOP", "UNKNOWN"})
            self.assertIn("0,007003 USD", (folder / "section.md").read_text(encoding="utf-8"))
        count = sum(len(unittest.defaultTestLoader.getTestCaseNames(cls)) for cls in (TestDriver, TestHistory))
        self.assertEqual(count, AUTHOR_TESTS)
