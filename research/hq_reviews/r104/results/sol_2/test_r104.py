import copy
import csv
import inspect
import json
from pathlib import Path
import tempfile
import unittest

import account
import examples
import run


REPO = Path(__file__).resolve().parents[5]


def unexpected(*args):
    raise AssertionError(f"Лишний вызов с аргументами {args!r}")


class AccountTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.folder = Path(temp.name)
        cls.checkpoint = cls.folder / "checkpoint.json"
        cases, cls.wrong_fee = examples.build_examples(account, REPO, cls.checkpoint)
        cls.cases = {case["key"]: case for case in cases}

    def reject(self, expected, function, *args):
        with self.assertRaises(ValueError) as error:
            function(*args)
        self.assertEqual(str(error.exception), expected)

    def test_exact_interfaces_and_first_empty_account(self):
        self.assertEqual(list(inspect.signature(account.plan).parameters),
                         ["state", "signal", "model", "confirmed", "target", "release", "prepare"])
        self.assertEqual(list(inspect.signature(account.post).parameters), ["ticket", "later", "settle", "accrue"])
        state = dict(as_of="1996-12", cash=100_000_000_000, old=(0, 0), marks=(1000, 2000), claims={})
        signal = examples.read_month(REPO, "signal", "1997-01")
        for model, code in (("H", "UD"), ("M", "UD"), ("B", "DU")):
            with self.subTest(model=model):
                trace = []
                release = examples.stub("release", trace, (state["cash"], {}, ()), (state["cash"], {}))
                if model == "B":
                    wanted = (0, 500)
                    package = dict(submitted=(0, 500), limits=(0, 2002), reserve=10_013_003_000)
                else:
                    wanted = (1000, 0)
                    package = dict(submitted=(1000, 0), limits=(1001, 0), reserve=10_013_003_000)
                target = examples.stub("target", trace, (state["cash"], (0, 0), code, state["marks"]), wanted)
                prepare = examples.stub("prepare", trace, (state["old"], wanted, state["cash"], state["marks"]), package)
                ticket = account.plan(state, signal, model, (), target, release, prepare)
                self.assertEqual(trace, ["release", "target", "prepare"])
                self.assertEqual(set(ticket), set(account.TICKET_FIELDS))
                self.assertEqual(ticket["model"], model)
                self.assertEqual(ticket["package"], package)

    def test_plan_without_later_file(self):
        root = self.folder / "signal_only"
        shared = root / examples.SHARED
        shared.mkdir(parents=True)
        (shared / "signal.csv").write_bytes((REPO / examples.SHARED / "signal.csv").read_bytes())
        self.assertFalse((shared / "later.csv").exists())
        ticket, trace = examples.december_plan(account, root)
        self.assertEqual(trace, ["release", "target", "prepare"])
        self.assertEqual(ticket, self.cases["december"]["ticket"])

    def test_checkpoint_retains_year_boundary_and_external_values(self):
        december, january = self.cases["december"], self.cases["january"]
        state = account.load_state(self.checkpoint.read_text(encoding="utf-8"))
        self.assertEqual(state, january["before"])
        self.assertEqual(state, {
            "as_of": "2019-12", "cash": 11_650_000, "old": (2, 0), "marks": (1170, 2290),
            "claims": {"2019-11/S": 830_000_000, "2019-12/S": 46_326_098,
                       "2019-12/A": 500_000, "2019-12/B": 200_000},
        })
        self.assertEqual(december["detail"], {
            "status": "OK", "filled": (0, -2), "paid": 0, "sale": 46_326_098, "fee": 13_902,
            "earned": 700_000, "slippage": 40_000, "revaluation": -340_000, "nav_after": 912_076_098,
        })
        self.assertEqual(january["ticket"]["nav_before"], december["detail"]["nav_after"])
        self.assertEqual(january["state"], {
            "as_of": "2020-01", "cash": 108_533, "old": (7, 0), "marks": (1153, 2261),
            "claims": {"2019-11/S": 830_000_000},
        })
        self.assertEqual(january["detail"], {
            "status": "OK", "filled": (5, 0), "paid": 58_567_565, "sale": 0, "fee": 17_565,
            "earned": 0, "slippage": 50_000, "revaluation": -1_190_000, "nav_after": 910_818_533,
        })
        self.assertEqual(january["calls"], ["release", "target", "prepare", "settle", "accrue"])

    def test_limit_refusal_unknown_price_and_unknown_close_are_distinct(self):
        successful = self.cases["january"]
        refusal = self.cases["limit_refusal"]
        unknown_execution, unknown_close = self.cases["unknown_execution"], self.cases["unknown_close"]
        for case in (refusal, unknown_execution, unknown_close):
            self.assertEqual(case["ticket"], successful["ticket"])
        self.assertEqual(refusal["detail"]["filled"], (0, 0))
        self.assertEqual(refusal["detail"]["nav_after"], 911_736_098)
        self.assertEqual(refusal["state"]["cash"], 58_676_098)
        self.assertIsNone(unknown_execution["state"])
        self.assertIsNone(unknown_execution["detail"])
        self.assertEqual(unknown_execution["error"], "UNKNOWN later/price/A")
        self.assertEqual(unknown_execution["calls"], ["release", "target", "prepare"])
        self.assertEqual(unknown_close["state"]["marks"], (None, 2261))
        self.assertEqual(unknown_close["state"]["cash"], 108_533)
        self.assertEqual(unknown_close["state"]["old"], (7, 0))
        self.assertEqual(unknown_close["detail"], {**successful["detail"], "status": "UNKNOWN",
                                                   "revaluation": None, "nav_after": None})
        restored = account.load_state(account.save_state(unknown_close["state"]))
        next_signal = examples.read_month(REPO, "signal", "2020-02")
        self.reject("UNKNOWN state/marks/A", account.plan,
                    restored, next_signal, "H", (), unexpected, unexpected, unexpected)

    def test_flat_issue_needs_neither_execution_price_nor_close(self):
        case = self.cases["january"]
        later = {**case["later"], "price_b": None, "close_b": None}

        def reply(package, prices):
            self.assertEqual(prices, (1171, None))
            return examples.POSTS["january"][1]

        state, detail = account.post(case["ticket"], later, reply, lambda *args: {})
        self.assertEqual(detail, case["detail"])
        self.assertEqual(state, {**case["state"], "marks": (1153, None)})

    def test_delayed_right_changes_buy_size_with_same_nav_and_target(self):
        direct = self.cases["january"]
        delayed = self.cases["delayed_right"]
        self.assertEqual(delayed["ticket"]["nav_before"], direct["ticket"]["nav_before"])
        self.assertEqual(delayed["ticket"]["target"], direct["ticket"]["target"])
        self.assertEqual(delayed["ticket"]["opening"], direct["ticket"]["opening"] - 200_000)
        self.assertEqual(delayed["ticket"]["package"]["submitted"], (4, 0))
        self.assertEqual(delayed["state"]["claims"]["2019-12/B"], 200_000)
        counter = run.early_receipt(delayed, 200_000)
        self.assertEqual((counter["payable_quantity"], counter["fictitious_quantity"]), (4, 5))
        self.assertEqual(counter["shortfall_without_receipt"], 91_467)

    def test_current_sale_cannot_increase_current_reserve(self):
        case = self.cases["current_sale"]
        self.assertEqual(case["ticket"]["opening"], 12_350_000)
        self.assertEqual(case["ticket"]["package"]["submitted"], (1, -2))
        self.assertEqual(case["detail"]["sale"], 45_846_242)
        self.assertEqual(case["state"]["claims"]["2020-01/S"], 45_846_242)
        self.assertEqual(case["state"]["cash"], 636_487)
        counter = run.early_receipt(case, case["detail"]["sale"])
        self.assertEqual((counter["payable_quantity"], counter["fictitious_quantity"]), (1, 4))
        self.assertEqual(counter["shortfall_without_receipt"], 34_504_052)

    def test_plan_rejects_bad_month_marks_and_duplicate_confirmations(self):
        state = examples.start()
        original = copy.deepcopy(state)
        signal = examples.read_month(REPO, "signal", "2019-12")
        for key, changed, confirmed in (
            ("STOP signal/month", {**signal, "month": "2020-01"}, ()),
            ("STOP signal/marks", {**signal, "mark_b": 2320}, ()),
            ("UNKNOWN signal/marks/A", {**signal, "mark_a": None}, ()),
            ("STOP confirmed/2019-11/A", signal, ("2019-11/A", "2019-11/A")),
            ("STOP confirmed/2019-12/S", signal, ("2019-12/S",)),
        ):
            with self.subTest(key=key):
                self.reject(key, account.plan, state, changed, "H", confirmed, unexpected, unexpected, unexpected)
        self.assertEqual(state, original)

    def test_plan_rejects_inconsistent_release_order_limit_and_reserve(self):
        case = self.cases["current_sale"]
        state = copy.deepcopy(case["before"])
        signal = examples.read_month(REPO, "signal", "2020-01")
        result = case["ticket"]
        actual_release = (result["opening"], result["pending"])
        target = lambda *args: result["target"]
        for key, release, package in (
            ("STOP release/opening", (result["opening"] + 1, result["pending"]), result["package"]),
            ("STOP release/pending", (result["opening"], {}), result["package"]),
            ("STOP package/submitted/B", actual_release, {**result["package"], "submitted": (1, -1)}),
            ("STOP package/limits/A", actual_release, {**result["package"], "limits": (1172, 2288)}),
            ("STOP package/reserve", actual_release, {**result["package"], "reserve": 11_710_000}),
            ("STOP package/reserve", actual_release,
             {"submitted": (4, -2), "limits": (1171, 2288), "reserve": 46_854_052}),
        ):
            with self.subTest(key=key, package=package):
                self.reject(key, account.plan, state, signal, "H", case["confirmed"], target,
                            lambda *args: release, lambda *args: package)
        self.assertEqual(state, case["before"])

    def test_post_rejects_inconsistent_fills_money_and_month(self):
        case = self.cases["current_sale"]
        ticket = copy.deepcopy(case["ticket"])
        self.reject("STOP later/month", account.post, ticket,
                    {**case["later"], "month": "2020-02"}, unexpected, unexpected)
        self.reject("STOP later/price/A", account.post, ticket,
                    {**case["later"], "price_a": True}, unexpected, unexpected)
        self.reject("STOP ticket/nav_before", account.post, {**ticket, "nav_before": ticket["nav_before"] + 1},
                    case["later"], unexpected, unexpected)
        settled = examples.POSTS["current_sale"][1]
        for field, corrupt, key in (
            ("filled", (1, -1), "STOP settle/filled/B"),
            ("paid", settled["paid"] - 1, "STOP settle/paid"),
            ("sale", settled["sale"] + 1, "STOP settle/sale"),
            ("fee", 0, "STOP settle/fee"),
            ("fee", None, "UNKNOWN settle/fee"),
        ):
            with self.subTest(field=field, corrupt=corrupt):
                self.reject(key, account.post, ticket, case["later"],
                            lambda *args: {**settled, field: corrupt}, unexpected)
        self.assertEqual(ticket, case["ticket"])
        self.assertEqual(self.wrong_fee, "STOP settle/fee")

    def test_post_validates_accrual_for_old_quantities_and_no_key_collision(self):
        case = self.cases["december"]
        ticket = copy.deepcopy(case["ticket"])
        proper = examples.POSTS["december"][2]
        for key, changed in (
            ("STOP accrue/claims", {k: v for k, v in proper.items() if not k.endswith("/B")}),
            ("STOP accrue/2019-11/S", {**proper, "2019-11/S": 1}),
        ):
            with self.subTest(key=key):
                self.reject(key, account.post, ticket, case["later"],
                            lambda *args: examples.POSTS["december"][1], lambda *args: changed)
        self.assertEqual(ticket, case["ticket"])

    def test_price_improvement_is_negative_cost_and_separate_from_fee(self):
        case = self.cases["january"]
        later = {**case["later"], "price_a": 1169}
        settlement = dict(filled=(5, 0), paid=58_467_535, sale=0, fee=17_535)
        state, detail = account.post(case["ticket"], later, lambda *args: settlement, lambda *args: {})
        self.assertEqual((state["cash"], detail["slippage"], detail["fee"], detail["nav_after"]),
                         (208_563, -50_000, 17_535, 910_918_563))

    def test_checkpoint_rejects_invalid_serialized_state(self):
        self.reject("STOP checkpoint/duplicate", account.load_state, '{"cash":1,"cash":2}')
        self.reject("STOP checkpoint", account.load_state, "broken")
        state = json.loads(self.checkpoint.read_text(encoding="utf-8"))
        self.reject("STOP state/old/A", account.load_state, json.dumps({**state, "old": [True, 0]}))
        self.reject("STOP state/claims/2020-01/S", account.load_state,
                    json.dumps({**state, "claims": {"2020-01/S": 1}}))

    def test_generated_tables_keep_unknowns_and_refusals(self):
        out = self.folder / "generated"
        run.build(REPO, out)
        with (out / "transitions.csv").open(newline="", encoding="utf-8") as source:
            transitions = {row["case"]: row for row in csv.DictReader(source)}
        self.assertEqual(len(transitions), 8)
        row = transitions["unknown_execution"]
        self.assertEqual((row["status"], row["reason"], row["reserve"], row["cash_after"], row["nav_after"]),
                         ("UNKNOWN", "UNKNOWN later/price/A", "58567565", "", ""))
        row = transitions["unknown_close"]
        self.assertEqual((row["status"], row["reason"], row["cash_after"], row["nav_after"]),
                         ("UNKNOWN", "MISSING_CLOSE/A", "108533", ""))
        with (out / "orders.csv").open(newline="", encoding="utf-8") as source:
            orders = {(row["case"], row["issue"]): row for row in csv.DictReader(source)}
        self.assertEqual(len(orders), 16)
        known = orders["limit_refusal", "TEST_A"]
        missing = orders["unknown_execution", "TEST_A"]
        self.assertEqual((known["status"], known["filled"], missing["status"], missing["filled"]),
                         ("LIMIT_REFUSAL", "0", "UNKNOWN", ""))
        self.assertEqual(orders["january", "TEST_A"]["quote_adverse_bp"], "+8.55")
