"""Авторские проверки единицы, точных границ и результата по описи R117"""

import importlib.util
import unittest
from copy import deepcopy
from fractions import Fraction as F
from pathlib import Path
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("astra_run", HERE / "run.py")
if spec is None or spec.loader is None:
    raise ImportError("run")
run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(run)
api = run.api
SHARED = HERE.parents[1] / "shared"


class TestExposure(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lot = next(r for r in run.read(SHARED, "r68_lots")
                       if r["model"] == "B" and r["issue"] == "323" and r["date"] == "2020-01-02")
        cls.mark = next(r for r in run.read(SHARED, "session")
                        if r["issue"] == "323" and r["date"] == "2020-01-02")

    def test_exact_unit_and_no_side_effects(self):
        mark = dict(self.mark, main="89.83001", cta_first="89.82", after="4", split="2")
        before = deepcopy((self.lot, mark))
        self.assertEqual(api.exposure(self.lot, mark),
                         dict(qty=111, baseline=F(997113, 100), main_delta=F(111, 100000),
                              cta_delta=F(-111, 100), status="OK"))
        self.assertEqual(before, (self.lot, mark))

    def test_zero_and_unknown_are_distinct(self):
        for prior, state in (("9", "CLOSED"), ("0", "FLAT")):
            lot = dict(self.lot, current="0", prior=prior, close_cents="")
            self.assertEqual(api.exposure(lot, dict(self.mark, main="", after="")),
                             dict(qty=0, baseline=0, main_delta=0, cta_delta=0, status=state))
        self.assertIsNone(api.exposure(dict(self.lot, current=""), self.mark)["qty"])
        self.assertIsNone(api.exposure(dict(self.lot, close_cents=""), self.mark)["baseline"])

    def test_unavailable_price_does_not_destroy_known_components(self):
        r = api.exposure(self.lot, dict(self.mark, main="", cta_first="89.84", reason="CTA_VS_PATH"))
        self.assertEqual(r["status"], "UNKNOWN_PRICE")
        self.assertEqual(r["cta_delta"], F(111, 100))
        self.assertIsNone(r["main_delta"])
        self.assertIsNotNone(r["baseline"])
        out = api.exposure(self.lot, dict(self.mark, paths="0", reason="OUTSIDE", main="",
                                            cta_first="", segment_start="", after="", split=""))
        self.assertEqual(out["status"], "OUTSIDE")
        self.assertEqual(out["baseline"], r["baseline"])
        self.assertIsNone(out["cta_delta"])

    def test_break_in_unit_and_no_future_filter(self):
        held = dict(self.lot, prior="111")
        for mutation in (dict(first_unknown=held["date"]), dict(first_unknown="2019-12-30"),
                         dict(segment_start=held["date"]), dict(split=""), dict(after="")):
            r = api.exposure(held, dict(self.mark, **mutation))
            self.assertEqual(r["status"], "UNKNOWN_UNIT")
            self.assertIsNone(r["main_delta"])
            self.assertIsNone(r["cta_delta"])
        fresh = dict(self.mark, segment_start=self.lot["date"])
        self.assertEqual(api.exposure(self.lot, fresh)["status"], "OK")
        self.assertEqual(api.exposure(held, dict(self.mark, first_unknown="2020-02-01")),
                         api.exposure(held, self.mark))

    def test_wrong_schema_or_key(self):
        for lot in ({}, dict(self.lot, current="-2"), dict(self.lot, close_cents="5.6"),
                    dict(self.lot, issue="9"), dict(self.lot, date="2020-01-03")):
            with self.assertRaises(ValueError):
                api.exposure(lot, self.mark)
        for row in (None, {}, dict(self.mark, paths="0"), dict(self.mark, main="-5"),
                    dict(self.mark, segment_start="2020-03-01"), dict(self.mark, after="1/0")):
            with self.assertRaises(ValueError):
                api.exposure(self.lot, row)


class TestThresholds(unittest.TestCase):
    def test_equal_quantities_only_remove_one_component(self):
        r = api.boundary(7, 0, 100, [101, 99])
        self.assertEqual((r["gap_min"], r["gap_max"], r["reverse_side"]), (7, 7, "CONSTANT"))
        self.assertEqual(api.boundary(0, 0, 100, [])["reverse_side"], "ALWAYS_TIED")
        self.assertEqual(api.boundary(0, 2, 100, [])["reverse_side"], "TIED_AT_BASE")

    def test_boundary_does_not_reverse_sign(self):
        for dq in (-1, 1):
            tie = F(1000 - dq, 100)
            r = api.boundary(F(1, 100), dq, 10, [tie, None])
            self.assertEqual(r["tie_price"], tie)
            self.assertTrue(r["observed_tie"])
            self.assertFalse(r["observed_reversal"])
            self.assertEqual(r["cent_move"], -2*dq)
            self.assertEqual(r["bp"], -10*dq)

    def test_attained_interval_is_not_a_continuum(self):
        r = api.boundary(9, -2, 7, [None, 4, 17])
        self.assertEqual((r["price_min"], r["price_max"]), (4, 17))
        self.assertEqual((r["gap_min"], r["gap_max"]), (-11, 15))
        self.assertFalse(r["observed_tie"])
        self.assertTrue(r["observed_reversal"])
        self.assertEqual(r["reverse_side"], "ABOVE")

    def test_strict_positive_domain_and_tick(self):
        for gap in (10, 11):
            result = api.boundary(gap, 1, 10, [])
            self.assertFalse(result["admissible"])
            self.assertEqual(result["reverse_side"], "NONE")
        tiny = api.boundary(F(9999, 1000), 1, 10, [])
        self.assertTrue(tiny["admissible"])
        self.assertEqual(tiny["cent_move"], "")
        for bad in (0, -1, 4.5):
            with self.assertRaises(ValueError):
                api.boundary(1, 2, bad, [])

    def test_joint_three_way_tie(self):
        rows = [dict(date="2020-01-02", issue="323", pair=pair,
                     **api.boundary(-dq, dq, 10, []))
                for pair, dq in (("HB", 2), ("HM", 3), ("BM", 1))]
        self.assertEqual([r["order"] for r in run.joint_order(rows)], ["M>B>H", "H=B=M", "H>B>M"])


class TestProjection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.summary, cls.tables = run.analyze(SHARED)

    def test_coverage_and_no_effect(self):
        dates = self.tables["dates"]
        self.assertEqual(len(dates), 253)
        self.assertEqual(dates[0]["status"], "EMPTY")
        self.assertTrue(all(d["status"] == "COMPLETE" for d in dates[1:]))
        self.assertEqual(self.summary["dates"]["stock_checks"], 759)
        self.assertEqual(sum(r["unique"] for r in dates), 3400)
        self.assertEqual(sum(r["all_three"] for r in dates), 1485)
        self.assertEqual(self.summary["positions"]["status"]["CLOSED"], 126)
        self.assertEqual(self.summary["positions"]["positive"], 7736)
        for d in dates:
            self.assertEqual(d["HB_gap"] + d["BM_gap"], d["HM_gap"])
            for p in (*run.MODELS, *run.PAIRS):
                self.assertEqual((d[p + "_main"], d[p + "_cta"]), (0, 0))
        self.assertEqual(self.summary["direct"]["disputed_keys"], 0)

    def test_all_thresholds_and_integer_cents(self):
        for b in self.tables["bounds"]:
            self.assertEqual(b["keys"], b["positive"] + b["equal_qty"] + b["nonpositive"])
        for w in self.tables["witnesses"]:
            self.assertEqual(w["gap_min"], w["gap_max"])
            if w["dq"] == 0:
                continue
            self.assertEqual(w["gap"] + w["dq"]*w["move"], 0)
            self.assertEqual(w["bp"] * w["price"], 10000 * w["move"])
            c = w["cent_move"]
            if c != "":
                self.assertGreater(w["price"] + F(c, 100), 0)
                self.assertLess(w["gap"] * (w["gap"] + F(w["dq"]*c, 100)), 0)
                prev = c - run.sign(c)
                self.assertGreaterEqual(w["gap"] * (w["gap"] + F(w["dq"]*prev, 100)), 0)

    def test_joint_boundary_and_exact_minimum(self):
        self.assertEqual(self.summary["closest_shared"]["shift_bp"], "194547/763555")
        self.assertEqual([r["order"] for r in self.tables["joint"]],
                         ["H>M>B", "H>B=M", "H>B>M", "H=B>M", "B>H>M", "B>H=M", "B>M>H"])
        self.assertEqual(self.summary["cent_control"], {"shared_keys": 8, "dates": 3})
        self.assertEqual([r["max_per_usd"] for r in self.tables["bounds"] if r["scope"] == "BOTH"],
                         [266, 143, 261])

    def test_calendar_and_totals_reject_damaged_inputs(self):
        files = {name: run.read(SHARED, name) for name in
                 ("r68_lots", "r68_accounts", "r68_batches", "session")}
        for name, field, value in (("r68_batches", "signal", "2019-12-30"),
                                   ("r68_lots", "issue", "99999"),
                                   ("r68_accounts", "stock_micro", "1")):
            changed = files[name].copy()
            changed[0] = dict(changed[0], **{field: value})
            with patch.object(run, "read", side_effect=lambda _, k: changed if k == name else files[k]):
                with self.assertRaises(ValueError):
                    run.closing_data(SHARED)
        with self.assertRaises(ValueError):
            run.index([files["session"][0]] * 2, "issue", "date")

    def test_later_positive_quote_cannot_restore_units(self):
        original = run.read

        def read_copy(folder, name):
            data = original(folder, name)
            if name == "session":
                for r in data:
                    if r["date"] == "2020-01-02" and r["issue"] == "323":
                        r.update(after="", split="", first_unknown=r["date"])
            return data

        with patch.object(run, "read", side_effect=read_copy):
            days, _, _, _, _ = run.closing_data(SHARED)
        self.assertIsNone(days[1]["HB_main"])
        self.assertIsNone(days[2]["HB_main"])
        self.assertEqual(days[2]["status"], "UNKNOWN")

    def test_same_price_for_three_books_and_isolation_by_date(self):
        original = run.read

        def read_copy(folder, name):
            data = original(folder, name)
            if name == "session":
                for r in data:
                    if r["date"] == "2020-01-02" and r["issue"] == "323":
                        r.update(main="89.84", cta_first="")
            return data
        with patch.object(run, "read", side_effect=read_copy):
            days, _, _, _, _ = run.closing_data(SHARED)
        self.assertEqual(days[1]["HB_main"], F(-90, 100))
        self.assertEqual(days[1]["BM_main"], F(85, 100))
        self.assertEqual(days[1]["HM_main"], F(-5, 100))
        self.assertIsNone(days[1]["BM_cta"])
        self.assertEqual(days[2:], self.tables["dates"][2:])
