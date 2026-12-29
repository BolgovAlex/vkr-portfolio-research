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
FIXTURE = run.load(REPO / run.TASK / "fixture.py")


def unexpected(*args):
    raise AssertionError(f"Лишний вызов с аргументами {args!r}")


def zero_target(nav, old, marks, selected):
    return dict.fromkeys(selected, 0)


def empty_package(*args):
    return dict(orders={}, reserve=0)


class AccountTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cases = examples.first_steps(account, FIXTURE) + examples.at_wrap(account, FIXTURE)
        cap_case, cls.exposures = examples.concentration(account, FIXTURE)
        cls.cases = {case["case"]: case for case in [*cases, cap_case]}

    def reject(self, expected, function, *args):
        with self.assertRaises(ValueError) as error:
            function(*args)
        self.assertEqual(str(error.exception), expected)

    def test_exact_interfaces_and_policy_selection_without_outcome(self):
        self.assertEqual(list(inspect.signature(account.plan).parameters),
                         ["state", "signal", "model", "mode", "target", "release", "prepare"])
        self.assertEqual(list(inspect.signature(account.post).parameters), ["ticket", "later", "settle", "accrue"])
        self.assertEqual(list(inspect.signature(account.exposure).parameters), ["state"])
        initial, signal = FIXTURE.initial(), FIXTURE.signal(0)
        for model, column in (("H", "h"), ("M", "h"), ("B", "b")):
            with self.subTest(model=model):
                calls = []

                def release(step, cash, claims, mode):
                    self.assertEqual((step, cash, claims, mode), (0, 100_000_000_000, {}, "NEXT"))
                    calls.append("release")
                    return cash, claims

                def target(nav, old, marks, chosen):
                    self.assertEqual((nav, old, marks, chosen), (initial["cash"], {}, signal["marks"], signal[column]))
                    calls.append("target")
                    return dict.fromkeys(chosen, 0)

                def prepare(old, wanted, cash, marks):
                    self.assertEqual((old, cash, marks), ({}, initial["cash"], signal["marks"]))
                    self.assertEqual(wanted, dict.fromkeys(signal[column], 0))
                    calls.append("prepare")
                    return empty_package()

                ticket = account.plan(initial, signal, model, "NEXT", target, release, prepare)
                self.assertEqual(calls, ["release", "target", "prepare"])
                self.assertEqual(set(ticket), set(account.TICKET_FIELDS))
                self.assertEqual(ticket["selected"], signal[column])
                self.assertEqual(len(ticket["marks"]), 600)

    def test_sorted_permanent_keys_across_wrap(self):
        signal = FIXTURE.signal(299)
        state = dict(step=298, cash=80_000_000, old={}, marks={}, claims={})
        self.assertEqual(signal["h"][:3], ("T598", "T599", "T000"))

        def wanted(nav, old, marks, selected):
            return {key: 2 if key == "T000" else int(key == "T598") for key in selected}

        def release(step, cash, claims, mode):
            return cash, claims

        correct = dict(orders={"T000": (2, 773)}, reserve=15_464_638)
        ticket = account.plan(state, signal, "H", "NEXT", wanted, release, lambda *args: correct)
        self.assertEqual(ticket["package"], correct)
        wrong = dict(orders={"T598": (1, 7037), "T000": (1, 773)}, reserve=78_123_430)
        self.reject("STOP package/priority/T000", account.plan,
                    state, signal, "H", "NEXT", wanted, release, lambda *args: wrong)

    def test_checked_maximality_reserve_and_separation_of_sale(self):
        result = examples.priority(account, FIXTURE)
        self.assertEqual(result["opening"], 17_100_000)
        self.assertEqual(result["ending_unreserved"], 74_894)
        self.assertEqual(result["package"], {
            "orders": {"T000": (-40, 719), "T002": (2, 851)}, "reserve": 17_025_106,
        })
        self.assertEqual(result["negative_checks"], {
            "priority": "STOP package/priority/T002", "maximality": "STOP package/priority/T002",
            "reserve": "STOP package/reserve", "current_sale_cash": "STOP package/cash/T002",
        })

    def test_next_and_even_payment_due_without_changing_nav(self):
        signal = FIXTURE.signal(1)
        claims = {"000/S/T000": 7_000_000, "000/D/T000": 2_000_000, "000/D/T001": 1_000_000}
        state = dict(step=0, cash=100_000_000, old={}, marks={}, claims=claims)
        snapshots = {}
        for mode, opening, pending in (("NEXT", 110_000_000, {}), ("EVEN", 108_000_000, {"000/D/T000": 2_000_000})):
            with self.subTest(mode=mode):
                snapshots[mode] = account.plan(state, signal, "H", mode, zero_target,
                                                lambda *args: (opening, pending), empty_package)
                self.assertEqual(snapshots[mode]["nav_before"], 110_000_000)
                self.assertEqual(snapshots[mode]["opening"], opening)
        self.reject("STOP release/pending/000/D/T000", account.plan, state, signal, "H", "EVEN",
                    zero_target, lambda *args: (110_000_000, {}), empty_package)
        self.reject("STOP release/pending/000/D/T001", account.plan, state, signal, "H", "EVEN",
                    zero_target, lambda *args: (107_000_000, {"000/D/T000": 2_000_000, "000/D/T001": 1_000_000}),
                    empty_package)
        self.assertEqual(state["claims"], claims)

    def test_exit_and_retry_keep_position_and_unpaid_right(self):
        start, exit_case, refusal, retry = (self.cases[key] for key in ("start", "exit", "refusal", "retry"))
        self.assertEqual(start["detail"]["earned"], 2_000_000)
        self.assertEqual(start["detail"]["slippage"], -20_000)
        self.assertNotIn("T000", FIXTURE.signal(1)["active"])
        self.assertNotIn("T000", exit_case["ticket"]["target"])
        self.assertEqual(exit_case["ticket"], refusal["ticket"])
        self.assertEqual(exit_case["detail"], {
            "status": "OK", "filled": {"T000": -40, "T005": 3}, "paid": 31_509_450,
            "sales": {"T000": 287_513_720}, "fee": 95_730, "earned": 350_000,
            "slippage": 30_000, "revaluation": 3_420_000, "nav_after": 100_016_096_012,
        })
        self.assertNotIn("T000", exit_case["state"]["old"])
        for branch in (exit_case, refusal):
            self.assertEqual(branch["state"]["claims"]["000/D/T000"], 2_000_000)
            self.assertEqual(branch["state"]["cash"], 99_550_492_292)
        self.assertEqual(refusal["state"]["old"]["T000"], 40)
        self.assertEqual(refusal["state"]["marks"]["T000"], 738)
        self.assertEqual(account.exposure(refusal["state"])["nav"], 100_023_782_292)
        self.assertEqual(retry["ticket"]["opening"] - refusal["state"]["cash"], 2_000_000)
        self.assertEqual(retry["ticket"]["package"]["orders"]["T000"], (-40, 738))
        self.assertNotIn("T000", retry["state"]["old"])
        self.assertEqual(retry["state"]["claims"]["002/S/T000"], 295_511_320)

    def test_unknown_execution_and_unknown_close_preserve_different_evidence(self):
        price, close = (self.cases[key] for key in ("unknown_execution", "unknown_close"))
        self.assertEqual(price["ticket"], close["ticket"])
        self.assertEqual(price["error"], "UNKNOWN later/prices/T000")
        self.assertIsNone(price["state"])
        self.assertEqual(price["calls"], ["release", "target", "prepare"])
        self.assertEqual(close["state"]["old"]["T000"], 40)
        self.assertIsNone(close["state"]["marks"]["T000"])
        self.assertEqual(close["state"]["cash"], 99_550_492_292)
        self.assertEqual(close["detail"]["filled"], {"T005": 3})
        self.assertEqual(close["detail"]["status"], "UNKNOWN")
        self.assertIsNone(close["detail"]["revaluation"])
        self.assertIsNone(close["detail"]["nav_after"])
        self.reject("UNKNOWN state/marks/T000", account.exposure, close["state"])
        self.reject("UNKNOWN state/marks/T000", account.plan, close["state"], FIXTURE.signal(2), "H", "EVEN",
                    unexpected, unexpected, unexpected)

    def test_zero_target_refusal_keeps_position_inside_active(self):
        signal = FIXTURE.signal(0)
        state = examples.separately_funded(signal, {"T004": 2})
        package = dict(orders={"T004": (-2, 964)}, reserve=0)
        ticket = account.plan(state, signal, "H", "NEXT", zero_target,
                              lambda step, cash, claims, mode: (cash, claims), lambda *args: package)
        self.assertEqual(ticket["target"]["T004"], 0)
        later = FIXTURE.outcome(0)
        self.assertEqual(later["prices"]["T004"], 963)
        settled = dict(filled={}, paid=0, sales={}, fee=0)
        end, detail = account.post(ticket, later, lambda *args: settled, lambda *args: {})
        self.assertEqual(end["old"], {"T004": 2})
        self.assertEqual(detail["status"], "OK")

    def test_sale_accrues_right_on_old_and_flat_close_may_be_absent(self):
        signal = FIXTURE.signal(0)
        state = examples.separately_funded(signal, {"T000": 40})
        package = dict(orders={"T000": (-40, 700)}, reserve=0)
        ticket = account.plan(state, signal, "H", "NEXT", zero_target,
                              lambda step, cash, claims, mode: (cash, claims), lambda *args: package)
        later = {**FIXTURE.outcome(0), "close": {}, "units": {"T000": 50_000}, "prices": {"T000": 700, "T599": None}}
        settled = dict(filled={"T000": -40}, paid=0, sales={"T000": 279_916_000}, fee=84_000)
        posted = {"000/S/T000": 279_916_000, "000/D/T000": 2_000_000}

        def accrue(step, old, units, sales):
            self.assertEqual((old, units), ({"T000": 40}, {"T000": 50_000}))
            return posted

        end, detail = account.post(ticket, later, lambda *args: settled, accrue)
        self.assertEqual(end["old"], {})
        self.assertEqual(end["marks"], {})
        self.assertEqual(end["claims"], posted)
        self.assertEqual(detail["status"], "OK")
        self.assertEqual(detail["nav_after"], 100_001_916_000)

    def test_bad_signal_and_state_stop_before_decisions(self):
        state = self.cases["start"]["state"]
        signal = FIXTURE.signal(1)
        for changed, expected in (
            ({**signal, "step": 2}, "STOP signal/step"),
            ({**signal, "step": True}, "STOP signal/step"),
            ({**signal, "marks": {**signal["marks"], "T000": 720}}, "STOP signal/marks/T000"),
            ({**signal, "marks": {**signal["marks"], "T000": None}}, "UNKNOWN signal/marks/T000"),
            ({**signal, "active": (*signal["active"], "T002")}, "STOP signal/active/T002"),
            ({**signal, "h": ("T000", *signal["h"][1:])}, "STOP signal/h/T000"),
            ({**signal, "h": (*signal["h"][:-1], "T002")}, "STOP signal/h/T002"),
        ):
            with self.subTest(expected=expected):
                self.reject(expected, account.plan, state, changed, "H", "EVEN", unexpected, unexpected, unexpected)
        for quantity in (True, 40.0, 0):
            changed = {**state, "old": {**state["old"], "T000": quantity}}
            self.reject("STOP state/old/T000", account.exposure, changed)

    def test_target_missing_zero_and_invalid_sale_package_stop(self):
        case = self.cases["exit"]
        state, signal = case["before"], FIXTURE.signal(1)
        ticket = case["ticket"]

        def release(*args):
            return ticket["opening"], ticket["pending"]

        def target(*args):
            return ticket["target"]

        incomplete = dict(ticket["target"])
        incomplete.pop("T009")
        self.reject("UNKNOWN target/T009", account.plan, state, signal, "H", "EVEN",
                    lambda *args: incomplete, release, unexpected)
        old_package = ticket["package"]
        for orders, key in (
            ({"T005": (3, 1050)}, "STOP package/quantity/T000"),
            ({"T000": (-39, 719), "T005": (3, 1050)}, "STOP package/quantity/T000"),
            ({"T000": (-40, 718), "T005": (3, 1050)}, "STOP package/limit/T000"),
            ({"T000": (-40, 719), "T005": (True, 1050)}, "STOP package/quantity/T005"),
        ):
            with self.subTest(key=key):
                self.reject(key, account.plan, state, signal, "H", "EVEN", target, release,
                            lambda *args: {**old_package, "orders": orders})

    def test_post_rejects_bad_cash_claims_and_partial_fills(self):
        case = self.cases["exit"]
        ticket = copy.deepcopy(case["ticket"])
        original = copy.deepcopy(ticket)
        later = case["later"]
        filled, paid, sales, fee, earned = examples.POSTS["exit"]
        proper = dict(filled=filled, paid=paid, sales=sales, fee=fee)
        self.reject("STOP later/step", account.post, ticket, {**later, "step": 2}, unexpected, unexpected)
        for field, corrupt, key in (
            ("filled", {"T000": -39, "T005": 3}, "STOP settle/filled/T000"),
            ("filled", {"T000": -40, "T005": 3, "T599": 0}, "STOP settle/filled/T599"),
            ("paid", paid - 1, "STOP settle/paid"),
            ("sales", {"T000": sales["T000"] - 30}, "STOP settle/sales/T000"),
            ("fee", None, "UNKNOWN settle/fee"),
        ):
            with self.subTest(field=field):
                self.reject(key, account.post, ticket, later, lambda *args: {**proper, field: corrupt}, unexpected)
        self.reject("STOP accrue/000/D/T000", account.post, ticket, later, lambda *args: proper,
                    lambda *args: {**earned, "000/D/T000": 2_000_000})
        self.reject("STOP accrue/001/D/T002", account.post, ticket, later, lambda *args: proper,
                    lambda *args: {k: v for k, v in earned.items() if not k.endswith("T002")})
        self.assertEqual(ticket, original)

    def test_wrap_moves_held_names_and_keeps_right_from_old_list(self):
        before, after = (self.cases[key] for key in ("wrap_before", "wrap_after"))
        self.assertEqual(before["state"], after["before"])
        self.assertEqual(after["ticket"]["step"], 300)
        self.assertFalse({"T598", "T599"} & set(FIXTURE.signal(300)["active"]))
        self.assertEqual(after["ticket"]["package"]["orders"]["T598"], (-9, 7042))
        self.assertEqual(after["ticket"]["package"]["orders"]["T599"], (-6, 7108))
        self.assertEqual(after["detail"]["filled"], {"T598": -9})
        self.assertEqual(after["state"]["old"]["T599"], 6)
        self.assertEqual(after["state"]["marks"]["T599"], 7134)
        self.assertEqual(after["state"]["claims"]["299/D/T598"], 810_000)

    def test_limits_are_exact_and_can_cross_at_same_quantities(self):
        self.assertEqual(self.exposures["after_fills"], dict(nav=99_976_062_358, stock=79_792_140_000,
                         max_issue=9_977_400_000, slack80=1_887_098_864, slack10=202_062_358))
        self.assertEqual(self.exposures["close"], dict(nav=101_649_582_358, stock=81_465_660_000,
                         max_issue=10_245_750_000, slack80=-1_459_941_136, slack10=-807_917_642))
        price_case = self.cases["exposure"]
        self.assertEqual(price_case["ticket"]["target"], price_case["state"]["old"])
        self.assertEqual(account.exposure(FIXTURE.initial()),
                         dict(nav=100_000_000_000, stock=0, max_issue=0,
                              slack80=800_000_000_000, slack10=100_000_000_000))

    def test_reproducible_outputs_keep_unknown_and_stops(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            run.build(REPO, path)
            summary = json.loads((path / "summary.json").read_text(encoding="utf-8"))
            with (path / "positions.csv").open(newline="", encoding="utf-8") as file:
                rows = {(row["case"], row["issue"]): row for row in csv.DictReader(file)}
            self.assertEqual(len(rows), 89)
            self.assertEqual(summary["deletion_error_micro"],
                             {"refused_T000_at_close": 295_200_000, "refused_T599_at_close": 428_040_000})
            lost = rows["unknown_execution", "T000"]
            refused = rows["refusal", "T000"]
            self.assertEqual((lost["status"], lost["filled"], lost["end_quantity"]), ("UNKNOWN", "", ""))
            self.assertEqual((refused["status"], refused["filled"], refused["end_quantity"]), ("LIMIT_REFUSAL", "0", "40"))
            self.assertEqual(summary["market_admission"], "STOP")
            self.assertTrue(all(result.startswith("STOP ") for result in summary["purchase_priority"]["negative_checks"].values()))
