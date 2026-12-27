"""Авторские проверки дневного счета и статической сетки."""

from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from adapter import START_NAV, process
from run import run
from samples import actions, demonstrate, examples, negative_probes, without_trade
from static import SCHEDULE, analyze, load


class DayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.hashes = {}
        cls.calendars, cls.schedule, cls.market, cls.events, cls.artificial = load(REPO, cls.hashes)
        cls.examples = examples(cls.calendars, cls.artificial)
        cls.demo = demonstrate(cls.examples, cls.calendars)

    def test_examples_follow_case_model_operation_order(self):
        actual = [(row["case"], row["model"], row["op"]) for row in self.examples]
        self.assertEqual(actual, [(case, model, "day") for case in (1, 2) for model in ("H", "B", "M")])
        self.assertTrue(all(row["request"]["synthetic"] is True and row["response"]["status"] == "OK"
                            for row in self.examples))

    def test_case_one_cash_and_nav_at_first_close(self):
        for row in self.examples[:3]:
            result = row["response"]
            account = result["account"]
            self.assertEqual(account["model"], row["model"])
            self.assertEqual(account["cash_micro"], 99_699_910_000)
            self.assertEqual(account["nav_micro"], 99_999_910_000)
            self.assertEqual(result["fees_micro"], 90_000)
            self.assertEqual(result["released_micro"], 0)

    def test_case_two_nav_reconciles_using_incoming_quantities(self):
        for row in self.examples[3:]:
            request, response = row["request"], row["response"]
            account = response["account"]
            self.assertEqual(request["reserve_micro"], 94_528_350)
            self.assertEqual(account["cash_micro"], 8_721_650)
            self.assertEqual(account["nav_micro"], 219_293_120)
            self.assertEqual(response["fees_micro"], 56_880)
            self.assertEqual(account["unsettled"][0]["amount_micro"], 95_071_470)
            recomposed = 8_721_650 + 95_071_470 + 11 * 1050 * 10_000
            movement = 2 * (1050 - 1000) * 10_000 + 10 * (951 - 1000) * 10_000
            self.assertEqual(account["nav_micro"], recomposed)
            self.assertEqual(account["nav_micro"], 222_000_000 + movement + 1_250_000 - 56_880)

    def test_right_on_sale_day_and_zero_payment_key(self):
        case = self.examples[3]
        grants, paid = case["request"]["actions"]["earned"], case["request"]["actions"]["paid"]
        self.assertEqual({row["amount_micro"] for row in grants}, {0, 1_250_000})
        self.assertEqual({row["amount_micro"] for row in paid}, {0, 1_250_000, 2_000_000})
        self.assertEqual(case["response"]["account"]["rights"], [])
        self.assertEqual(case["request"]["actions"]["paid_micro"], 3_250_000)

    def test_paid_and_earned_keep_full_keys_and_amounts(self):
        req = deepcopy(self.examples[3]["request"])
        req["actions"]["paid"][0]["amount_micro"] -= 1
        req["actions"]["paid_micro"] -= 1
        result = process(req)
        self.assertEqual(result["status"], "STOP")
        self.assertTrue(result["issues"][0]["key"].startswith("actions/paid/"))
        self.assertNotIn("account", result)
        req = deepcopy(self.examples[3]["request"])
        record = req["actions"]["earned"][1]
        record["security_id"] = "SYNTHETIC_99"
        result = process(req)
        self.assertEqual(result["status"], "STOP")
        self.assertIn("actions/earned/SYNTHETIC_99", result["issues"][0]["key"])

    def test_conserved_unsettled_releases_on_first_open_strictly_after_tplus2(self):
        trace = self.demo["release_trace"]
        self.assertEqual([row["released_micro"] for row in trace], [0, 0, 95_071_470])
        self.assertEqual([row["pending_micro"] for row in trace], [95_071_470, 95_071_470, 0])
        self.assertEqual([row["nav_micro"] for row in trace], [219_293_120] * 3)
        self.assertEqual(trace[-1]["date"], "2019-02-06")
        self.assertEqual(trace[-1]["close_cash_micro"], 103_793_120)

    def test_outside_money_and_right_are_kept_at_boundary(self):
        case = self.demo["year_end_pending"]
        answer = case["response"]
        self.assertEqual(answer["released_micro"], 0)
        self.assertEqual(answer["account"]["nav_micro"], 1_133_400)
        for key in ("unsettled", "rights"):
            self.assertEqual(case["request"]["account"][key], answer["account"][key])

    def test_known_required_exit_refusal_keeps_position_and_reports_key(self):
        case = self.demo["rejected_required_sale"]
        answer = case["response"]
        key = case["failed_exits"][0]
        self.assertEqual(answer["status"], "OK")
        self.assertEqual(answer["account"]["stock"][key], 10)
        self.assertEqual(answer["account"]["unsettled"], [])
        self.assertEqual(answer["account"]["marks_cents"][key], 949)
        self.assertEqual(answer["fees_micro"], 28_350)

    def test_omitting_executable_fill_and_fee_is_not_a_valid_transition(self):
        req = deepcopy(self.examples[3]["request"])
        req["close"]["fills"][0].update(filled=0, fee_micro=0)
        result = process(req)
        self.assertEqual(result["status"], "STOP")
        self.assertTrue(result["issues"][0]["key"].endswith("/filled"))
        self.assertEqual(set(result), {"status", "issues"})

    def test_no_funding_from_same_day_sale_or_rights(self):
        req = deepcopy(self.examples[3]["request"])
        for field in ("cash_micro", "nav_micro"):
            req["account"][field] -= 10_000_000
        result = process(req)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["key"], "reserve_micro")

    def test_reserve_and_incoming_nav_reject_boolean_and_consistent_alteration(self):
        for reserve in (True, 94_528_349):
            req = deepcopy(self.examples[3]["request"])
            req["reserve_micro"] = reserve
            result = process(req)
            self.assertEqual(result["status"], "STOP")
            self.assertEqual(result["issues"][0]["key"], "reserve_micro")
        req = deepcopy(self.examples[0]["request"])
        req["account"]["cash_micro"] -= 1
        req["account"]["nav_micro"] -= 1
        result = process(req)
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["key"], "account")

    def test_all_three_starts_allow_empty_first_close_on_own_calendar(self):
        for year, signal, when in (
            ("2019", "2018-12-31", "2019-01-02"),
            ("2020", "2019-12-31", "2020-01-02"),
            ("2021", "2020-12-31", "2021-01-04"),
        ):
            account = {
                "model": "B", "date": signal, "cash_micro": START_NAV, "stock": {},
                "marks_cents": {}, "nav_micro": START_NAV, "rights": [], "unsettled": [],
            }
            req = without_trade(account, self.calendars[year], year, signal, when)
            output = process(req)
            self.assertEqual(output["status"], "OK")
            self.assertEqual(output["account"], account | {"date": when})
            req["year"] = "2019" if year != "2019" else "2020"
            self.assertEqual(process(req)["status"], "STOP")

    def test_unknown_upstream_retains_scope_and_has_no_partial_account(self):
        req = deepcopy(self.examples[3]["request"])
        req["actions"] = {"status": "UNKNOWN", "issues": [{"key": "events/X", "reason": "Нет ставки"}]}
        result = process(req)
        self.assertEqual(result, {"status": "UNKNOWN", "issues": [{"key": "actions/events/X", "reason": "Нет ставки"}]})

    def test_future_right_and_nonfirst_session_order_are_refused(self):
        req = deepcopy(self.examples[3]["request"])
        req["actions"]["earned"][0]["origin"] = "2019-02-04"
        output = process(req)
        self.assertEqual(output["status"], "STOP")
        self.assertTrue(output["issues"][0]["key"].startswith("actions/earned/"))

        follow = deepcopy(self.examples[3]["request"])
        follow["account"] = self.examples[3]["response"]["account"]
        follow["date"] = "2019-02-04"
        self.assertEqual(process(follow)["issues"][0]["key"], "orders/signal")

    def test_isolated_import_and_io_free_day_with_same_payload(self):
        spec = importlib.util.spec_from_file_location("r81_local_adapter", ROLE / "adapter.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        row = self.examples[3]
        before = json.dumps(row["request"], sort_keys=True)
        with patch("builtins.open", side_effect=AssertionError("Дневной переход должен читать только запрос")):
            answer = module.process(row["request"], work=Path("/not-used"))
        self.assertEqual(answer, row["response"])
        self.assertEqual(json.dumps(row["request"], sort_keys=True), before)

    def test_removing_later_artificial_price_and_event_sets_preserves_day(self):
        request = deepcopy(self.examples[3]["request"])
        day = request["date"]
        tape = {
            day: {"actions": request.pop("actions"), "close": request.pop("close")},
            "2019-02-04": {"actions": {"status": "STOP"}, "close": {"status": "UNKNOWN"}},
        }
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            before, after = path / "both.json", path / "prefix.json"
            before.write_text(json.dumps(tape))
            after.write_text(json.dumps({key: value for key, value in tape.items() if key <= day}))
            full = process(request | json.loads(before.read_bytes())[day])
            prefix = process(request | json.loads(after.read_bytes())[day])
        self.assertEqual(full, prefix)
        self.assertEqual(prefix, self.examples[3]["response"])

    def test_static_intersection_of_conditions_uses_no_account_transition(self):
        with patch("adapter.process", side_effect=AssertionError("Статическая сетка не ведет счет")):
            cover, rows, dependencies = analyze(self.calendars, self.schedule, self.market, self.events)
        self.assertEqual(len(rows), 756)
        self.assertEqual([cover["years"][year]["all_ok"] for year in ("2019", "2020", "2021")], [241, 246, 242])
        all_ = cover["all"]
        self.assertEqual((all_["prices_ok"], all_["events_ok"], all_["release_ok"]), (737, 737, 747))
        self.assertEqual(all_["exact_reason_sets"], {"complete": 729, "price+events": 18,
                                                    "price+events+release": 1, "release": 8})
        self.assertEqual(len(dependencies), 49)

    def test_all_negative_probes_are_atomic(self):
        rows = negative_probes(self.examples[3]["request"])
        self.assertEqual(len(rows), 13)
        self.assertEqual(sum(row["status"] == "UNKNOWN" for row in rows), 1)
        self.assertEqual(sum(row["status"] == "STOP" for row in rows), 12)

    def test_pinned_input_repeat_and_missing_hash_abort(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            for relative in self.hashes:
                item = path / relative
                item.parent.mkdir(parents=True, exist_ok=True)
                item.write_bytes((REPO / relative).read_bytes())
            first, second = path / "first", path / "second"
            self.assertEqual(run(path, first), "OK")
            self.assertEqual(run(path, second), "OK")
            outputs = {p.name: p.read_bytes() for p in first.iterdir()}
            self.assertEqual(outputs, {p.name: p.read_bytes() for p in second.iterdir()})
            chapter = outputs["section.md"].decode()
            self.assertIn(r"\sum_j", chapter)
            self.assertFalse(any(ord(c) < 32 and c != "\n" for c in chapter))
            (path / SCHEDULE).write_bytes(b"corrupted")
            stopped = path / "stopped"
            self.assertEqual(run(path, stopped), "STOP")
            self.assertNotIn("examples.json", {p.name for p in stopped.iterdir()})
            self.assertEqual(json.loads((stopped / "summary.json").read_bytes())["issue"]["key"], SCHEDULE)


if __name__ == "__main__":
    unittest.main()
