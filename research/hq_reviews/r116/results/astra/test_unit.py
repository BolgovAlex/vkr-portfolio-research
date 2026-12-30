"""Авторские проверки передачи единицы и границ покрытия S04"""

import importlib.util
import unittest
from copy import deepcopy
from fractions import Fraction
from pathlib import Path


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("astra_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
advance = run.advance
SHARED = HERE.parents[1] / "shared"


def session(name, number, day):
    result = []
    for r in run.read(SHARED / (name + ".csv.gz")):
        if r["issue"] == number and r["date"] == day:
            result.append(r)
        if name == "paths" and r["date"] > day:
            break
    return result


class TestAdvance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = session("paths", "131", "2011-03-01")
        cls.events = session("events", "131", "2011-03-01")

    def test_one_documented_action_two_signals(self):
        saved = deepcopy((self.rows, self.events))
        self.assertEqual(len(self.rows), 2)
        self.assertEqual(len(self.events), 2)
        for rows, events in ((self.rows, self.events[::-1]), (self.rows[::-1], self.events),
                             (self.rows[:1], self.events[:1])):
            self.assertEqual(advance(rows, events, Fraction(2, 3)),
                             dict(factor_after=Fraction(4, 3), status="SPLIT", split=2))
        self.assertEqual(saved, (self.rows, self.events))

    def test_unknown_position_does_not_hide_the_action(self):
        self.assertEqual(advance(self.rows, self.events, None),
                         dict(status="UNKNOWN", split=2, factor_after=None))
        self.assertEqual(advance(self.rows, [], None),
                         dict(status="UNKNOWN", split=1, factor_after=None))

    def test_fraction_and_cumulative_factor(self):
        events = [dict(e, factor=f) for e, f in zip(self.events, ("0.125", "1/8"))]
        result = advance(self.rows, events, 3)
        self.assertEqual(result["factor_after"], Fraction(3, 8))
        self.assertIsInstance(result["split"], Fraction)
        # На следующей сессии коэффициент пути по-прежнему 2
        tomorrow = session("paths", "131", "2011-03-02")
        self.assertEqual(tomorrow[0]["factor"], "2")
        self.assertEqual(advance(tomorrow, [], 2),
                         dict(factor_after=2, split=1, status="SAME"))

    def test_conflicting_or_uncertain_evidence(self):
        e, f = self.events
        for change in (dict(factor="3"), dict(factor=""), dict(factor="0"),
                       dict(factor="-1"), dict(basis_failure="1"),
                       dict(status="unresolved_basis_distribution_or_multiple_actions"),
                       dict(status="primary_distribution_outside_simple_cash_ledger")):
            with self.subTest(change=change):
                self.assertEqual(advance(self.rows, [e, dict(f, **change)], 1),
                                 dict(status="UNKNOWN", factor_after=None, split=None))
        self.assertIsNone(advance(self.rows, [e, e], 1)["split"])
        blocked = [self.rows[0], dict(self.rows[1], basis_failure="1")]
        self.assertIsNone(advance(blocked, self.events, 1)["factor_after"])
        self.assertIsNone(advance(blocked, [], 1)["split"])

    def test_missing_cash_or_price_does_not_change_units(self):
        row = dict(self.rows[0], quote="BAR", old="", cash_failure="1")
        event = dict(self.events[0], kind="dividends", cash_failure="1",
                     factor="1", status="unresolved_cash_amount_or_payment")
        self.assertEqual(advance([row], [event], 5), dict(factor_after=5, split=1, status="SAME"))

    def test_wrong_key_or_structure(self):
        r, s = self.rows
        for bad in ([], [r, r], [r, s, r], [None], [r, {}], [r, dict(s, issue="13")],
                    [r, dict(s, date="2011-03-02")], [dict(r, signal=r["date"])],
                    [dict(r, basis_failure="X")], [dict(r, date="2011-02-29")]):
            with self.subTest(rows=bad), self.assertRaises(ValueError):
                advance(bad, [], 1)
        for bad in (None, [{}], [self.events[1]], [dict(self.events[0], factor="1/0")],
                    [dict(self.events[0], issue="13")], [dict(self.events[0], kind="other")]):
            with self.subTest(events=bad), self.assertRaises(ValueError):
                advance([r], bad, 1)
        for invalid in (-1, 0.1, True, "1"):
            with self.assertRaises(ValueError):
                advance([r], [], invalid)

    def test_main_empty_overrides_old(self):
        overlay = dict(self.rows[0], main="", cta_first="53.55", reason="CTA_VS_PATH")
        data = list(run.sessions(self.rows, self.events, [overlay]))
        self.assertEqual(data[0][-3:], ("", "53.55", "CTA_VS_PATH"))
        for bad in ([overlay, overlay], [dict(overlay, date="2011-03-02")]):
            with self.assertRaises(ValueError):
                list(run.sessions(self.rows, [], bad))

    def test_new_path_and_later_mark_cannot_repair_the_past(self):
        prior = session("paths", "131", "2011-02-28")
        prior[0]["basis_failure"] = "1"
        prior[0]["quote"] = "BASIS"
        prior[0]["old"] = ""
        paths = prior + self.rows
        _, spans, changes, _, boundaries, _ = run.scan(paths, self.events, [])
        self.assertEqual(spans[0]["marked_unknown"], 1)
        self.assertIsNone(spans[0]["factor_after"])
        self.assertEqual((changes[-1]["split"], changes[-1]["status"]), (2, "UNKNOWN"))
        self.assertIsNone(boundaries[0]["final_factor"])
        self.assertEqual(boundaries[1]["final_factor"], 2)
        self.assertEqual(boundaries[1]["from_close_factor"], 1)
        later = session("paths", "131", "2011-03-02")
        later[0]["old"] = "1"
        later[0]["basis_failure"] = "1"
        _, _, extended, _, _, _ = run.scan(paths + later, self.events, [])
        self.assertEqual(extended[:len(changes)], changes)


class TestPanel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary, cls.tables = run.analyze(SHARED)

    def test_partition_and_calendar(self):
        s = self.summary
        spans = self.tables["segments"]
        self.assertEqual((s["panel"]["issues"], s["panel"]["sessions"]), (423, 2876))
        self.assertEqual(sum(r["sessions"] for r in spans), 658081)
        self.assertEqual(sum(r["shared"] + r["sessions"] for r in spans), 688850)
        self.assertEqual(len(spans), 423 + len(self.tables["gaps"]))
        self.assertTrue(all(g["missed"] > 0 and g["carried_factor"] is None
                            for g in self.tables["gaps"]))
        self.assertEqual(s["path_start"]["differences"], 0)
        self.assertEqual(s["path_start"]["checked"] + s["path_start"]["unknown"], 688850)

    def test_documented_splits_and_no_cross_gap_product(self):
        events = self.tables["actions"]
        self.assertEqual((len(events), sum(e["records"] for e in events)), (85, 106))
        self.assertEqual([(e["issue"], e["twice_over_once"], e["by_records_over_once"])
                          for e in events if e["split"] is not None],
                         [(131, 2, 2), (129, 2, 2), (36, 7, 1), (135, 3, 3), (36, 4, 1)])
        self.assertEqual([s["factor_after"] for s in self.tables["segments"] if s["issue"] == 36],
                         [1, 7, 4, 1])

    def test_unknowns_and_recovered_marks(self):
        basis = [r for r in self.tables["new_marks"] if r["quote"] == "BASIS"]
        self.assertEqual(len(basis), 302)
        self.assertTrue(all(r["segment_factor"] is None and r["path_factor"] is None
                            for r in basis))
        keys = {(r["issue"], r["date"]) for r in basis}
        self.assertEqual(len(keys), 298)
        self.assertEqual(len({d for _, d in keys}), 231)
        self.assertEqual(len(keys), self.summary["segment_start"]["marked_unknown"])
        self.assertEqual(sum(r["split"] == 1 for r in basis), 274)

    def test_old_returns(self):
        records = self.tables["after_basis"]
        back = [r for r in records if r["old"]]
        self.assertEqual((len(records), len(back)), (97, 62))
        self.assertTrue(all(r["missed"] > 0 and r["carried_factor"] is None and r["main"]
                            for r in back))
        self.assertEqual(sum(r["observation"] == "NO_NEXT_PATH" for r in records), 17)

    def test_all_origins(self):
        grouped = self.tables["boundaries"]
        self.assertEqual(sum(g["origins"] for g in grouped), 31336)
        self.assertEqual(sum(g["rows"] for g in grouped), 688850)
        self.assertEqual(sum(g["origins"] for g in grouped if g["final_factor"] is None), 3126)
        self.assertEqual(sum(g["origins"] for g in grouped if g["from_close_factor"] is None), 3108)
        self.assertEqual(sum(g["priced_unknown"] for g in grouped), 14025)
        self.assertEqual(sum(g["marked_unknown"] for g in grouped), 302)
