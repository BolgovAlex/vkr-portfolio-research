from decimal import Decimal
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from control import Control, first_session_cut, refusal, remove_needed_price
from driver import MODELS, START_NAV, compare, drive, log_coefficient
from run import baseline, controls, load_inputs


ROOT = Path(__file__).resolve().parents[5]


class ReadTape(dict):
    def __init__(self, rows, trace, label, until=None):
        super().__init__(rows)
        self.trace = trace
        self.label = label
        self.until = until

    def __getitem__(self, key):
        if self.until is not None and key > self.until:
            raise AssertionError(f"Доступ к будущему: {key}")
        self.trace.append((self.label, key))
        return super().__getitem__(key)


class DriverTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        load_inputs(ROOT)
        cls.inputs = {year: (case, rows, dates, windows)
                      for year, case, rows, dates, windows in controls(ROOT)}
        cls.baselines = {year: baseline(ROOT, case, rows)
                         for year, (case, rows, _, _) in cls.inputs.items()}

    def test_full_paths_and_micro_balance(self):
        for year, paths in self.baselines.items():
            with self.subTest(year=year):
                result = compare(paths)
                self.assertEqual((result["status"], result["last_date"], result["transitions"]),
                                 ("OK", f"{year}-12-31", 252))
                expected = {
                    "H": (104_498_200_000, 4_650_000_000, -151_800_000, 506_000_000_000),
                    "B": (100_251_700_000, 300_000_000, -48_300_000, 161_000_000_000),
                    "M": (99_972_400_000, 0, -27_600_000, 92_000_000_000),
                }
                for model, (nav, earned, fees, gross) in expected.items():
                    book = result["books"][model]
                    path = paths[model]
                    self.assertEqual(len(path["days"]), 252)
                    self.assertEqual(sum(row["decision"] is not None for row in path["days"]), 12)
                    self.assertEqual(book["nav_micro"], nav)
                    self.assertEqual(book["accounting_micro"], dict(earned=earned, fees=fees, price_move=0))
                    self.assertEqual(book["executed_nominal_micro"], gross)
                    self.assertEqual(book["turnover_bp"], gross * 10_000 / START_NAV)
                    self.assertEqual(book["nav_micro"], START_NAV + earned + fees)
                    self.assertGreater(book["securities_micro"], 0)
                    self.assertEqual(book["nav_micro"], sum(book[key] for key in
                                     ("securities_micro", "cash_micro", "rights_micro", "unsettled_micro")))
                    self.assertEqual(len(book["daily"]), 252)
                    self.assertTrue(all(entry["price_move_micro"] == 0 for entry in book["daily"]))
                self.assertEqual(result["books"]["H"]["rights_micro"], 250_000_000)
                self.assertEqual(result["books"]["H"]["peak_date"], paths["H"]["initial"]["date"])
                self.assertEqual(result["books"]["H"]["max_drawdown_bp"], 0.66)
                self.assertEqual(result["books"]["M"]["max_drawdown_bp"], 2.76)

    def test_log_identity_and_initial_denominator(self):
        for paths in self.baselines.values():
            result = compare(paths)
            for pair, row in result["pairs"].items():
                left, right = pair.split("-")
                a, b = [result["books"][model]["nav_micro"] for model in (left, right)]
                self.assertAlmostEqual(row["log_diff_bp"], 10_000 * math.log(a / b), places=11)
                self.assertAlmostEqual(row["log_diff_bp"], sum(row["attribution_bp"].values()), places=11)
            pair = result["pairs"]["H-B"]
            self.assertEqual(pair["initial_linear_diff_bp"], 424.65)
            self.assertAlmostEqual(pair["log_diff_bp"], 414.8582272724793, places=11)
            self.assertNotEqual(pair["initial_linear_diff_bp"], pair["log_diff_bp"])
        a = 125
        self.assertEqual(log_coefficient(a, a), Decimal("0.008"))
        self.assertEqual(log_coefficient(a, a) * 7 - log_coefficient(a, a) * 7, 0)

    def test_order_of_reads_and_roster_change(self):
        for year, (source, rows, dates, windows) in self.inputs.items():
            with self.subTest(year=year):
                initial, boundary = list(windows)[:2]
                second = windows[boundary][0]
                log, requests = [], {}
                case = dict(source, through=second,
                            sessions=ReadTape(source["sessions"], log, "session", second),
                            signals=ReadTape(source["signals"], log, "signal", boundary))
                control = Control(ROOT, rows)

                def call(request):
                    key = (request["op"], request["date"])
                    log.append(key)
                    requests[key] = request
                    return control(request)

                path = drive(case, rows, "H", call)
                self.assertEqual(path["status"], "OK")
                self.assertTrue(path["prefix"])
                self.assertEqual(path["available_through"], second)
                self.assertEqual(len(path["days"]), dates.index(second))
                for signal in (initial, boundary):
                    opened = windows[signal][0]
                    self.assertLess(log.index(("decide", signal)), log.index(("packet", signal)))
                    self.assertLess(log.index(("packet", signal)), log.index(("session", opened)))
                    decision = requests["decide", signal]
                    self.assertEqual(decision["active"], source["signals"][signal]["active"])
                    self.assertEqual(set(decision["forecast"]["forecasts"]), {"history"})
                    self.assertTrue({"sessions", "signals", "calendar", "prices_cents", "events"}.isdisjoint(decision))
                self.assertLess(log.index(("day", boundary)), log.index(("signal", boundary)))
                self.assertEqual(requests["rights", boundary]["signal"], initial)
                self.assertEqual(requests["rights", second]["signal"], boundary)
                closing = requests["close", second]
                self.assertEqual(set(closing["prices_cents"]), set(closing["account"]["stock"]) |
                                 {order["security_id"] for order in closing["orders"]})
                right = requests["rights", second]
                self.assertEqual(right["coverage"], {code: sum(e["security_id"] == code for e in right["events"])
                                                     for code in right["ids"]})
                self.assertEqual(path["days"][-1]["observation"], source["sessions"][second])

    def test_same_close_payment_is_unavailable_for_decision(self):
        for year, (source, rows, _, windows) in self.inputs.items():
            with self.subTest(year=year):
                signal = list(windows)[1]
                following = windows[signal][0]
                old = source["sessions"][signal]
                changed = dict(old, events=[dict(event, scheduled=signal) for event in old["events"]])
                case = dict(source, through=following,
                            sessions=source["sessions"] | {signal: changed})
                received = {}
                control = Control(ROOT, rows)

                def call(request):
                    received[request["op"], request["date"]] = request["account"]
                    return control(request)

                path = drive(case, rows, "H", call)
                self.assertEqual(path["status"], "OK")
                last_of_window = path["days"][-2]["day"]
                self.assertEqual(last_of_window["account"]["date"], signal)
                decision = received["decide", signal]
                closing = received["rights", following]
                self.assertEqual(decision, received["packet", signal])
                self.assertEqual(closing, last_of_window["account"])
                self.assertEqual(decision["nav_micro"], closing["nav_micro"])
                self.assertEqual(closing["cash_micro"] - decision["cash_micro"], 250_000_000)
                self.assertEqual(decision["rights"], closing["paid_at_close"])

    def test_missing_first_price_preserves_only_initial(self):
        for year, (case, rows, dates, windows) in self.inputs.items():
            with self.subTest(year=year):
                stock = case["signals"][dates[0]]["active"][0]
                trial = remove_needed_price(case, dates[1], stock)
                control = Control(ROOT, rows)
                path = drive(trial, rows, "H", control)
                self.assertEqual((path["status"], path["stop_op"], path["stop_date"]),
                                 ("UNKNOWN", "close", dates[1]))
                self.assertEqual(path["days"], [])
                self.assertEqual(path["initial"]["nav_micro"], START_NAV)
                self.assertEqual([entry[0] for entry in control.trace], ["decide", "packet", "rights", "close"])
                outcome = compare(dict(self.baselines[year], H=path))
                self.assertEqual((outcome["status"], outcome["last_date"], outcome["transitions"]),
                                 ("UNKNOWN", dates[0], 0))

    def test_need_price_for_exit_without_recording_refusal(self):
        for year, (source, rows, dates, windows) in self.inputs.items():
            with self.subTest(year=year):
                first, second = list(windows)[:2]
                date = windows[second][0]
                code = source["signals"][first]["active"][0]
                control = Control(ROOT, rows)
                stopped = drive(remove_needed_price(source, date, code), rows, "H", control)
                self.assertEqual((stopped["status"], stopped["stop_op"], stopped["stop_date"]),
                                 ("UNKNOWN", "close", date))
                self.assertEqual(control.trace[-1], ("close", date, second))
                self.assertEqual(stopped["days"], self.baselines[year]["H"]["days"][:dates.index(second)])

    def test_failed_required_exit_keeps_stock_and_blocks_next_signal(self):
        for year, (case, rows, dates, windows) in self.inputs.items():
            with self.subTest(year=year):
                first, second, blocked = list(windows)[:3]
                code = case["signals"][first]["active"][0]
                control = Control(ROOT, rows, refuse_exit=code)
                stopped = drive(case, rows, "H", control)
                self.assertEqual((stopped["status"], stopped["stop_op"], stopped["stop_date"]),
                                 ("STOP", "decide", blocked))
                self.assertEqual(control.trace[-1], ("day", blocked, second))
                self.assertEqual(stopped["days"][-1]["day"]["account"]["stock"][code], 1200)
                exit_day = next(row for row in stopped["days"] if row["date"] == windows[second][0])
                self.assertEqual(exit_day["day"]["failed_exits"], [code])
                self.assertTrue(any(fill["required_exit"] and fill["filled"] == 0
                                    for fill in exit_day["close"]["fills"]))
                paths = dict(self.baselines[year], H=stopped)
                for model in ("B", "M"):
                    self.assertEqual(len(paths[model]["days"]), 252)
                common = compare(paths)
                self.assertEqual((common["status"], common["last_date"], common["transitions"]),
                                 ("OK", blocked, dates.index(blocked)))
                self.assertGreater(common["books"]["H"]["securities_micro"], 0)
                self.assertGreater(common["books"]["H"]["rights_micro"], 0)
                self.assertGreater(compare(dict(paths, H=self.baselines[year]["H"]))["transitions"],
                                   common["transitions"])

    def test_decision_hash_failure_precedes_day_read(self):
        for year, (source, rows, dates, _) in self.inputs.items():
            with self.subTest(year=year):
                trace = []
                case = dict(source, sessions=ReadTape(source["sessions"], trace, "session", dates[0]))

                def call(request):
                    trace.append((request["op"], request["date"]))
                    return {"status": "OK", "request_sha256": "stale", "targets": {}}

                path = drive(case, rows, "H", call)
                self.assertEqual(trace, [("decide", dates[0])])
                self.assertEqual((path["status"], path["stop_op"], path["stop_date"]),
                                 ("STOP", "decide", dates[0]))
                self.assertEqual(path["issues"][0]["key"], "decide/request_sha256")

    def test_unknown_decision_is_passed_through(self):
        case, rows, dates, _ = self.inputs["2019"]
        issue = refusal("UNKNOWN", "proof/separate/exact", "Не установлена ячейка")
        trace = []

        def call(request):
            trace.append(request["op"])
            return issue

        result = drive(case, rows, "M", call)
        self.assertEqual(trace, ["decide"])
        self.assertEqual((result["status"], result["stop_date"], result["issues"]),
                         ("UNKNOWN", dates[0], issue["issues"]))

    def test_day_refusal_is_atomic(self):
        case, rows, dates, _ = self.inputs["2021"]
        control = Control(ROOT, rows)
        trace = []

        def call(request):
            trace.append((request["op"], request["date"]))
            if (request["op"], request["date"]) == ("day", dates[2]):
                request["account"]["cash_micro"] = 1
                return refusal("STOP", "account/nav_micro", "Несходимость счета")
            return control(request)

        result = drive(case, rows, "B", call)
        self.assertEqual((result["status"], result["stop_date"], result["stop_op"]),
                         ("STOP", dates[2], "day"))
        self.assertEqual(trace[-1], ("day", dates[2]))
        self.assertEqual(result["days"], self.baselines["2021"]["B"]["days"][:1])

    def test_decided_quantity_and_submitted_quantity_stay_separate(self):
        source, rows, dates, _ = self.inputs["2021"]
        case = first_session_cut(source, dates)
        control = Control(ROOT, rows)

        def call(request):
            answer = control(request)
            if request["op"] == "packet":
                order = answer["orders"][0]
                order["change"] -= 1
                answer["reserve_micro"] -= order["limit_cents"] * 10_003
            return answer

        path = drive(case, rows, "H", call)
        self.assertEqual(path["status"], "OK")
        step = path["days"][0]
        order = step["orders"][0]
        code = order["security_id"]
        self.assertEqual(step["decision"]["targets"][code]["shares"], 1200)
        self.assertEqual(order["change"], 1199)
        self.assertEqual(step["day"]["account"]["stock"][code], 1199)

    def test_boundary_preserves_unsettled_sale_and_right(self):
        for year, (source, rows, _, windows) in self.inputs.items():
            with self.subTest(year=year):
                second = list(windows)[1]
                stop = windows[second][0]
                case = dict(source, through=stop)
                path = drive(case, rows, "H", Control(ROOT, rows))
                result = compare(dict(self.baselines[year], H=path))
                self.assertEqual(result["last_date"], stop)
                book = result["books"]["H"]
                self.assertEqual(book["unsettled_micro"], 21_993_400_000)
                self.assertEqual(book["rights_micro"], 150_000_000)
                self.assertEqual(book["paid_at_close_micro"], 250_000_000)
                self.assertEqual(book["free_cash_micro"] + book["paid_at_close_micro"], book["cash_micro"])

    def test_physical_prefix_and_no_finance_read_beyond_common_date(self):
        for year, (case, rows, dates, _) in self.inputs.items():
            with self.subTest(year=year):
                short = first_session_cut(case, dates)
                prefix = drive(short, rows, "H", Control(ROOT, rows))
                self.assertEqual((prefix["status"], prefix["prefix"], prefix["available_through"]),
                                 ("OK", True, dates[1]))
                paths = dict(self.baselines[year], H=prefix)
                expected = compare(paths)
                long = paths["B"]
                tail = long["days"][1]
                bad = dict(tail, day=dict(tail["day"], account=None))
                paths["B"] = dict(long, days=[long["days"][0], bad, *long["days"][2:]])
                self.assertEqual(compare(paths), expected)
                self.assertEqual((expected["last_date"], expected["transitions"]), (dates[1], 1))

    def test_explicit_through_limits_full_input(self):
        for year, (source, rows, dates, _) in self.inputs.items():
            with self.subTest(year=year):
                reads = []
                case = dict(source, through=dates[1],
                            sessions=ReadTape(source["sessions"], reads, "session", dates[1]),
                            signals=ReadTape(source["signals"], reads, "signal", dates[0]))
                callback = Control(ROOT, rows)
                result = drive(case, rows, "H", callback)
                self.assertEqual((result["status"], result["prefix"], result["available_through"]),
                                 ("OK", True, dates[1]))
                self.assertEqual(result["days"], self.baselines[year]["H"]["days"][:1])
                self.assertEqual(reads, [("signal", dates[0]), ("session", dates[1])])
                self.assertEqual(callback.trace[-1], ("day", dates[1], dates[0]))

    def test_initial_boundary_does_not_read_signals_or_sessions(self):
        for year, (source, rows, dates, _) in self.inputs.items():
            reads = []
            inputs = (
                dict(source, through=dates[0], sessions={}, signals={}),
                dict(source, through=dates[0],
                     sessions=ReadTape(source["sessions"], reads, "session", dates[0]),
                     signals=ReadTape(source["signals"], reads, "signal", dates[0])),
            )
            for case in inputs:
                with self.subTest(year=year, sessions=len(case["sessions"])):
                    callback = Control(ROOT, rows)
                    result = drive(case, rows, "H", callback)
                    self.assertEqual((result["status"], result["prefix"], result["available_through"]),
                                     ("OK", True, dates[0]))
                    self.assertEqual(result["initial"], self.baselines[year]["H"]["initial"])
                    self.assertEqual(result["days"], [])
                    self.assertEqual(callback.trace, [])
                    self.assertEqual(reads, [])
                    matched = compare(dict(self.baselines[year], H=result))
                    self.assertEqual((matched["status"], matched["last_date"], matched["transitions"]),
                                     ("UNKNOWN", dates[0], 0))

    def test_missing_last_session_or_tail_requires_stopping(self):
        for year, (source, rows, dates, windows) in self.inputs.items():
            openings = list(windows.values())
            first = (1, dates[1])
            month = (dates.index(openings[1][0]) - 1, openings[0][1])
            last = (251, dates[-2])
            for count, last_date in (first, month, last):
                with self.subTest(year=year, last_date=last_date):
                    sessions = {when: row for when, row in source["sessions"].items() if when <= last_date}
                    signals = {signal: row for signal, row in source["signals"].items()
                               if row["next_session"] <= last_date}
                    trial = dict(source, sessions=sessions, signals=signals)
                    callback = Control(ROOT, rows)
                    result = drive(trial, rows, "H", callback)
                    missing_date = dates[count + 1]
                    self.assertEqual((result["status"], result["stop_op"], result["stop_date"]),
                                     ("UNKNOWN", "observation", missing_date))
                    self.assertEqual(result["issues"][0]["key"], f"sessions/{missing_date}")
                    self.assertNotIn("prefix", result)
                    self.assertEqual(result["days"], self.baselines[year]["H"]["days"][:count])
                    self.assertEqual(callback.trace[-1][:2], ("day", last_date))
                    if count == 251:
                        matched = compare(dict(self.baselines[year], H=result))
                        self.assertEqual((matched["status"], matched["last_date"], matched["transitions"]),
                                         ("OK", last_date, count))

    def test_conflicting_boundary_is_rejected_before_callbacks(self):
        for year, (source, rows, dates, _) in self.inputs.items():
            for boundary, key in (
                ({"through": None}, "through"),
                ({"through": "2099-01-01"}, "through"),
                ({"through": dates[1], "prefix": False}, "prefix"),
                ({"through": dates[1], "available_through": dates[2]}, "available_through"),
                ({"prefix": True}, "through"),
                ({"available_through": dates[1]}, "through"),
            ):
                with self.subTest(year=year, boundary=boundary):
                    callback = Control(ROOT, rows)
                    result = drive(dict(source, **boundary), rows, "H", callback)
                    self.assertEqual(result["status"], "STOP")
                    self.assertEqual(result["issues"][0]["key"], key)
                    self.assertEqual(result["days"], [])
                    self.assertEqual(callback.trace, [])

    def test_common_gap_not_accepted(self):
        paths = {model: dict(path, days=path["days"][:1] + path["days"][2:])
                 for model, path in self.baselines["2019"].items()}
        self.assertEqual(compare(paths)["status"], "STOP")

    def test_observation_gap_not_treated_as_intentional_prefix(self):
        source, rows, dates, _ = self.inputs["2019"]
        trial = dict(source, sessions={key: row for key, row in source["sessions"].items() if key != dates[2]})
        control = Control(ROOT, rows)
        path = drive(trial, rows, "H", control)
        self.assertEqual((path["status"], path["stop_op"], path["stop_date"]),
                         ("UNKNOWN", "observation", dates[2]))
        self.assertEqual([step["date"] for step in path["days"]], [dates[1]])
        self.assertEqual(control.trace[-1], ("day", dates[1], dates[0]))

    def test_start_isolation(self):
        for year, paths in self.baselines.items():
            row_start = self.inputs[year][2][0]
            for model in MODELS:
                initial = paths[model]["initial"]
                self.assertEqual(initial, dict(model=model, date=row_start,
                                              nav_micro=START_NAV, cash_micro=START_NAV,
                                              stock={}, marks_cents={}, rights=[], unsettled=[]))
        mixed = dict(self.baselines["2019"], M=self.baselines["2021"]["M"])
        self.assertEqual(compare(mixed)["status"], "STOP")
        case, _, _, _ = self.inputs["2019"]
        callback = Control(ROOT, self.inputs["2021"][1])
        refused = drive(case, self.inputs["2021"][1], "H", callback)
        self.assertEqual(refused["status"], "STOP")
        self.assertEqual(callback.trace, [])
        self.assertEqual(refused["stop_op"], "calendar")

    def test_comparison_requires_balance_and_earned_values(self):
        paths = dict(self.baselines["2021"])
        original = paths["H"]
        first, *rest = original["days"]
        actions = {key: value for key, value in first["actions"].items() if key != "earned_micro"}
        paths["H"] = dict(original, days=[dict(first, actions=actions), *rest])
        self.assertEqual(compare(paths)["status"], "UNKNOWN")
        account = dict(first["day"]["account"], nav_micro=first["day"]["account"]["nav_micro"] + 1)
        paths["H"] = dict(original, days=[dict(first, day=dict(first["day"], account=account)), *rest])
        self.assertEqual(compare(paths)["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
