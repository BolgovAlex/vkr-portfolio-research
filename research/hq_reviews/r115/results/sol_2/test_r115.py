"""Авторские проверки перехода, альтернатив и открытых прав R115."""

from copy import deepcopy
from fractions import Fraction
from importlib.util import module_from_spec, spec_from_file_location
import inspect
from pathlib import Path
import unittest


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]


def load(name):
    spec = spec_from_file_location(name, ROLE / f"{name}.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = load("api")
run = load("run")


def term(branch="ordinary", **fields):
    result = dict(event_id="GAP|TEST-OLD|2007-03-22|CONVERSION", series="GAP", issue="TEST-OLD",
                  effective="2007-03-22", kind="CONVERSION", branch=branch, cash="2.125",
                  ratio="1.67", successor="TEST-NEW", record="", special="")
    return result | fields


def state(quantity=2):
    return dict(series="GAP", issue="TEST-OLD", old=quantity, free_cash=Fraction("9.25"),
                seen=set(), rights={"older": {"special": {"cash": Fraction(3)}}})


class TransitionTests(unittest.TestCase):
    def test_api_and_actions(self):
        params = inspect.signature(api.transition).parameters
        self.assertEqual(tuple(params), ("row", "quantity", "stage", "eligible", "seen"))
        source = term()
        cases = (
            (source, 1, "BEFORE", True, "KEEP", "BEFORE_BOUNDARY"),
            (source, 1, "UNORDERED", True, "PENDING", "UNORDERED"),
            (source, 0, "AFTER", None, "EMPTY", "ZERO_QUANTITY"),
            (source, None, "AFTER", True, "PENDING", "QUANTITY_UNKNOWN"),
            (source, 1, "AFTER", None, "PENDING", "ELIGIBILITY_UNKNOWN"),
            (source, 1, "AFTER", False, "PENDING", "INELIGIBLE_BRANCH"),
            (source, 1, "AFTER", True, "REPLACE", "CONFIRMED_CONVERSION"),
            (term(kind="VENUE"), 1, "AFTER", True, "PENDING", "VENUE_ONLY"),
        )
        for row, quantity, stage, eligible, action, reason in cases:
            with self.subTest(quantity=quantity, stage=stage, eligible=eligible, reason=reason):
                self.assertEqual(api.transition(row, quantity, stage, eligible, set()),
                                 dict(action=action, free_delta=0, reason=reason))

    def test_seen_short_circuits_changed_branch_and_fails_no_valid_evidence(self):
        key = term()["event_id"]
        old_notice = {"event_id": key}
        self.assertEqual(api.transition(old_notice, -1, "UNKNOWN", 1, frozenset({key})),
                         dict(action="ALREADY", free_delta=0, reason="EVENT_APPLIED"))
        bad = ((term(), -1, "AFTER", True, set()),
               (term(), True, "AFTER", True, set()),
               (term(), 1, "AFTER", 1, set()),
               (term(), 1, "AFTER", True, []),
               (term(), 1, "DURING", True, set()),
               (term(kind="other"), 1, "AFTER", True, set()))
        for args in bad:
            with self.subTest(args=args), self.assertRaisesRegex(ValueError, "STOP"):
                api.transition(*args)

    def test_fraction_and_explicit_zero(self):
        known = api.branch_rights(term(), 3)
        self.assertEqual(known["shares"], Fraction(501, 100))
        self.assertEqual((known["whole"], known["fraction"]), (5, Fraction(1, 100)))
        self.assertEqual(known["exchange_cash"], Fraction(51, 8))
        incomplete = api.branch_rights(term(cash="", ratio="0", successor=""), None)
        self.assertIsNone(incomplete["exchange_cash"])
        self.assertEqual(incomplete["shares"], 0)
        self.assertIsNone(api.branch_rights(term(ratio=""), 1)["shares"])
        with self.assertRaisesRegex(ValueError, "STOP недопустимая ставка"):
            api.branch_rights(term(cash="nan"), 1)


class StateTests(unittest.TestCase):
    def test_partial_conversion_and_existing_rights(self):
        row = term(cash="")
        before = state()
        snapshot = deepcopy(before)
        result = api.apply_event(before, [row], stage="AFTER", eligible=True)
        updated = result["state"]
        exchange = updated["rights"][row["event_id"]]["exchange"]
        self.assertEqual(result["action"], "REPLACE")
        self.assertEqual(updated["old"], 0)
        self.assertEqual(updated["seen"], {row["event_id"]})
        self.assertEqual(exchange["old_quantity"], 2)
        self.assertEqual(exchange["shares"], Fraction(167, 50))
        self.assertEqual(exchange["fraction"], Fraction(17, 50))
        self.assertIsNone(exchange["exchange_cash"])
        self.assertEqual(before, snapshot)
        self.assertEqual(updated["rights"]["older"], before["rights"]["older"])
        self.assertEqual(updated["free_cash"], before["free_cash"])
        self.assertEqual(result["free_delta"], 0)

    def test_zero_and_unknown_old_preserve_preexisting_rights(self):
        row = term()
        for quantity, action in ((0, "EMPTY"), (None, "PENDING")):
            before = state(quantity)
            snapshot = deepcopy(before)
            result = api.apply_event(before, [row], stage="AFTER", eligible=True)
            after = result["state"]
            self.assertEqual(result["action"], action)
            self.assertEqual(after["old"], quantity)
            self.assertEqual(after["rights"]["older"], before["rights"]["older"])
            self.assertNotIn("exchange", after["rights"].get(row["event_id"], {}))
            self.assertEqual(after["seen"], set())
            self.assertEqual(after["free_cash"], before["free_cash"])
            self.assertEqual(before, snapshot)

    def test_before_and_unordered_do_not_use_supplied_later_terms(self):
        row = term()
        unreadable = {**row, "cash": object(), "ratio": object(), "special": object()}
        unreadable_later = {"branch": object()}
        before = state()
        for stage in ("BEFORE", "UNORDERED"):
            clean = api.apply_event(before, [row], stage=stage, eligible=True)
            modified = api.apply_event(before, [unreadable, unreadable_later], stage=stage, eligible=True)
            self.assertEqual(modified, clean)
            self.assertEqual(modified["state"], before)

    def test_pending_alternatives_and_late_different_choice(self):
        mixed = term("mixed", cash="27.60", ratio="0.618")
        cash = term("cash", cash="50.00", ratio="0", successor="")
        stock = term("stock", cash="", ratio="", successor="TEST-NEW")
        start = state()
        waiting = api.apply_event(start, [cash], stage="AFTER", eligible=True)
        self.assertEqual(waiting["action"], "PENDING")
        self.assertEqual(waiting["reason"], "ELECTION_UNKNOWN")
        continued = api.apply_event(waiting["state"], [stock, mixed], stage="AFTER", eligible=True)
        event_id = mixed["event_id"]
        bundle = continued["state"]["rights"][event_id]
        self.assertEqual(set(bundle["alternatives"]), {"mixed", "cash", "stock"})
        self.assertEqual(bundle["alternatives"]["mixed"]["ratio"], Fraction(309, 500))
        self.assertIsNone(bundle["alternatives"]["stock"]["cash_per_share"])
        self.assertNotIn("exchange", bundle)
        self.assertEqual(continued["state"]["old"], 2)
        accepted = api.apply_event(continued["state"], [cash], stage="AFTER", eligible=True, branch="cash")
        self.assertEqual(accepted["state"]["rights"][event_id]["exchange"]["exchange_cash"], 100)
        self.assertEqual(accepted["state"]["rights"][event_id]["exchange"]["shares"], 0)
        self.assertEqual(accepted["state"]["old"], 0)
        late = api.apply_event(accepted["state"], [stock], stage="AFTER", eligible=True, branch="stock")
        self.assertEqual((late["action"], late["reason"]), ("ALREADY", "LATE_BRANCH_CONFLICT"))
        self.assertEqual(late["state"], accepted["state"])
        repeat = api.apply_event(accepted["state"], [cash], stage="AFTER", eligible=True, branch="cash")
        self.assertEqual((repeat["action"], repeat["reason"]), ("ALREADY", "EVENT_APPLIED"))
        self.assertEqual(repeat["state"], accepted["state"])

    def test_duplicate_conflict_and_other_series_stop_without_mutation(self):
        before = state()
        row = term()
        snapshot = deepcopy(before)
        with self.assertRaisesRegex(ValueError, "STOP .*дублированная"):
            api.apply_event(before, [row, row], stage="AFTER", eligible=True)
        with self.assertRaisesRegex(ValueError, "STOP .*другой серии"):
            api.apply_event(before, [term(series="TERMS")], stage="AFTER", eligible=True)
        with self.assertRaisesRegex(ValueError, "STOP .*выбор владельца"):
            api.apply_event(before, [row], stage="AFTER", eligible=True, branch="missing")
        unresolved = api.apply_event(before, [term("cash")], stage="AFTER", eligible=True)
        snapshot_pending = deepcopy(unresolved)
        with self.assertRaisesRegex(ValueError, "STOP противоречивое свидетельство"):
            api.apply_event(unresolved["state"], [term("cash", cash="1000")], stage="AFTER", eligible=True)
        self.assertEqual(before, snapshot)
        self.assertEqual(unresolved, snapshot_pending)

    def test_record_right_and_exchange_reconcile_both_orders(self):
        row = term(cash="", special="7.50", record="2007-03-21")
        before = state()
        event = row["event_id"]
        record_first = api.apply_special(before, row, 3, stage="AFTER", eligible=True)
        self.assertEqual(record_first["action"], "ACCRUE")
        self.assertNotIn(event, record_first["state"]["seen"])
        exchange_second = api.apply_event(record_first["state"], [row], stage="AFTER", eligible=True)
        exchange_first = api.apply_event(before, [row], stage="AFTER", eligible=True)
        record_second = api.apply_special(exchange_first["state"], row, 3, stage="AFTER", eligible=True)
        self.assertEqual(record_second["state"], exchange_second["state"])
        entry = record_second["state"]["rights"][event]
        self.assertEqual(entry["special"], dict(record="2007-03-21", record_quantity=3, cash=Fraction(45, 2)))
        self.assertEqual(entry["exchange"]["old_quantity"], 2)
        self.assertIsNone(entry["exchange"]["exchange_cash"])
        self.assertEqual(record_second["state"]["old"], 0)
        duplicate = api.apply_special(record_second["state"], row, 0, stage="AFTER", eligible=True)
        self.assertEqual(duplicate["action"], "ALREADY")
        self.assertEqual(duplicate["state"], record_second["state"])
        self.assertEqual(record_second["state"]["free_cash"], before["free_cash"])

    def test_record_missing_or_zero_remains_distinct(self):
        before = state(0)
        row = term(special="2", record="2007-03-21")
        self.assertEqual(api.apply_special(before, row, 0, stage="AFTER", eligible=True)["action"], "EMPTY")
        self.assertEqual(api.apply_special(before, row, None, stage="AFTER", eligible=True)["action"], "PENDING")
        self.assertEqual(api.apply_special(before, row, 1, stage="UNORDERED", eligible=True)["action"], "PENDING")
        self.assertEqual(api.apply_special(before, term(), 1, stage="AFTER", eligible=True)["reason"], "NO_SEPARATE_RIGHT")
        unknown_amount = api.apply_special(before, term(record="2007-03-21"), 1, stage="AFTER", eligible=True)
        self.assertEqual(unknown_amount["action"], "ACCRUE")
        self.assertIsNone(unknown_amount["state"]["rights"][row["event_id"]]["special"]["cash"])


class PublishedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables, cls.summary = run.calculate(REPO)

    def test_series_are_reported_separately_and_actual_accounts_remain_pending(self):
        g, t = (self.summary["series"][name] for name in ("GAP", "TERMS"))
        self.assertEqual((g["events"], g["conditional_conversion_events"], g["venue_only_events"]), (13, 10, 3))
        self.assertEqual((g["conversion_branches"], g["complete_exchange_pairs"]), (10, 9))
        self.assertEqual((t["events"], t["branches"], t["requires_election"], t["complete_exchange_pairs"]), (9, 13, 2, 12))
        self.assertEqual((g["actual_pending_events"], t["actual_pending_events"]), (13, 9))
        self.assertEqual(self.summary["historical_account"], "UNKNOWN")
        self.assertEqual(self.summary["market_admission"], "STOP")
        self.assertTrue(all(row["free_delta"] == 0 for row in self.tables["events"]))

    def test_four_focus_cases_and_exact_records(self):
        focus = self.summary["focus"]
        self.assertEqual(focus["reebok"]["decision"]["action_at_signal_if_applicable"], "PENDING")
        self.assertEqual(focus["reebok"]["exchange"]["exchange_cash_per_old_usd"], 59)
        self.assertEqual((focus["cmx"]["old_at_record"], focus["cmx"]["special_per_record_share_usd"]), ("KEEP", Fraction(15, 2)))
        self.assertEqual(focus["cmx"]["exchange"]["successor_shares_per_old"], Fraction(167, 100))
        self.assertIsNone(focus["cmx"]["exchange"]["exchange_cash_per_old_usd"])
        self.assertEqual(focus["gm"]["reason_without_election"], "VENUE_ONLY")
        sears = focus["sears"]
        self.assertEqual(sears["decision"]["alternatives_kept"], 3)
        self.assertEqual(sears["decision"]["after_without_election"], "PENDING")
        self.assertEqual([row["exchange_cash_per_old_usd"] for row in sears["alternatives"]], [50, 50, None])
        self.assertEqual(run._disk(sears["alternatives"][-1]["successor_shares_per_old"]), "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
