"""Проверки входного вектора и изоляции дат на материалах Astra"""

import importlib.util
import unittest
from collections import defaultdict
from copy import deepcopy
from fractions import Fraction as F
from pathlib import Path


def load():
    spec = importlib.util.spec_from_file_location("astra121", Path(__file__).with_name("run.py"))
    if not spec or not spec.loader:
        raise ImportError("run")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


run = load()
basis = run.api.basis
ROOT = Path(__file__).resolve().parents[5]


class BasisTests(unittest.TestCase):
    def setUp(self):
        self.state = dict(
            model="B", date="2020-11-02", positions={"3": 2, "95": 1},
            known_cash_micro=5, pending_micro=7, known_rights_micro=1, stock_micro=70000,
            rights_unknown=False, cash_unknown=False, nav_micro=70013,
            pending_by_date={"2020-11-03": 2, "2020-11-04": 5})
        self.marks = [dict(model="B", date=self.state["date"], issue=i, close_cents=p)
                      for i, p in (("3", "2"), ("95", "3"), ("383", "7"))]

    def test_exact_and_unchanged(self):
        original = deepcopy((self.state, self.marks))
        result = basis(self.state, self.marks)
        self.assertEqual(original, (self.state, self.marks))
        self.assertEqual(result, basis(self.state, self.marks[::-1]))
        self.assertEqual(result["holdings_micro"], {"3": 40000, "95": 30000})
        self.assertEqual(result["weights"], {"3": F(40000, 70013), "95": F(30000, 70013)})
        self.assertEqual(tuple(result[k] for k in run.WEIGHTS),
                         tuple(F(n, 70013) for n in (70000, 5, 7, 1)))
        self.assertEqual(result["status"], "READY")

    def test_unknown_preserves_positions(self):
        for cash, rights in ((False, True), (True, False), (True, True)):
            state = dict(self.state, cash_unknown=cash, rights_unknown=rights, nav_micro=None)
            result = basis(state, self.marks)
            self.assertEqual(result["status"], "UNKNOWN")
            self.assertEqual(result["holdings_micro"], {"3": 40000, "95": 30000})
            self.assertEqual(result["weights"], {"3": None, "95": None})
            for k in (*run.WEIGHTS, "nav_micro"):
                self.assertIsNone(result[k])

    def test_cash_only_and_zero_capital(self):
        empty = dict(self.state, positions={}, stock_micro=0, known_rights_micro=0,
                     pending_micro=0, pending_by_date={}, nav_micro=5)
        result = basis(empty, [])
        self.assertEqual(result["weights"], {})
        self.assertEqual(result["cash_weight"], F(1))
        self.assertIsInstance(result["stock_weight"], F)
        zero = basis(dict(empty, known_cash_micro=0, nav_micro=0), [])
        self.assertEqual(zero["nav_micro"], 0)
        self.assertEqual(zero["status"], "UNKNOWN")
        self.assertIsNone(zero["cash_weight"])

    def test_missing_fields(self):
        for name in self.state.keys()-{"pending_by_date"}:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "state"):
                basis({k: v for k, v in self.state.items() if k != name}, self.marks)
        for name in self.marks[0]:
            with self.assertRaisesRegex(ValueError, "marks"):
                basis(self.state, [{k: v for k, v in self.marks[0].items() if k != name}, *self.marks[1:]])

    def test_marks_conflicts(self):
        for marks in (self.marks[1:], self.marks+self.marks[:1],
                      self.marks+[dict(self.marks[0], issue="7", model="M")],
                      self.marks+[dict(self.marks[0], issue="7", date="2020-11-03")]):
            with self.assertRaisesRegex(ValueError, "marks"):
                basis(self.state, marks)
        for value in ("0", "", "-1", "3.5", "UNKNOWN", None, True, 2.0):
            with self.assertRaisesRegex(ValueError, "marks"):
                basis(self.state, [dict(self.marks[0], close_cents=value), *self.marks[1:]])

    def test_state_conflicts(self):
        for change in (dict(model="other"), dict(date="2020-02-31"), dict(stock_micro=70001),
                       dict(known_cash_micro=6), dict(nav_micro=None), dict(nav_micro=70012),
                       dict(nav_micro=70013.0), dict(rights_unknown=1), dict(cash_unknown=True),
                       dict(known_rights_micro=-1, nav_micro=70011), dict(positions={"3": 0}),
                       dict(positions={"3": True}), dict(pending_by_date={"2020-11-02": 7}),
                       dict(pending_by_date={"2020-11-04": 6})):
            with self.subTest(change=change), self.assertRaisesRegex(ValueError, "state"):
                basis(dict(self.state, **change), self.marks)
        with self.assertRaisesRegex(ValueError, "stock_micro"):
            basis(dict(self.state, nav_micro=None, cash_unknown=True, stock_micro=1), self.marks)


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tables = run.read_tables(ROOT)
        cls.data = run.analyze(cls.tables)
        cls.states = {(s["model"], s["date"], s["mode"]): s for s in cls.data["components"]}

    def test_all_dates_and_lots(self):
        archive = self.tables["controls"]
        self.assertEqual(len(archive), 759)
        self.assertEqual(len(self.data["holdings"]), 7736)
        positions = defaultdict(dict)
        for r in self.data["holdings"]:
            positions[r["model"], r["date"]][r["issue"]] = r
        for lot in self.tables["lot_controls"]:
            k = lot["model"], lot["date"]
            issue = lot["issue"]
            qty = int(lot["current"])
            if not qty:
                self.assertNotIn(issue, positions[k])
                continue
            row = positions[k][issue]
            amount = qty*int(lot["close_cents"])*10000
            self.assertEqual(row["quantity"], qty)
            self.assertEqual(row["holding_micro"], amount)
            self.assertEqual(row["recorded_weight"], F(amount, self.states[(*k, "RECORDED")]["nav_micro"]))
            if lot["date"] >= run.ORIGIN:
                self.assertIsNone(row["masked_weight"])
            else:
                self.assertEqual(row["masked_weight"], row["recorded_weight"])
        for c in archive:
            k = c["model"], c["date"]
            row = self.states[(*k, "RECORDED")]
            values = positions[k].values()
            self.assertEqual(row["positions"], len(values))
            self.assertEqual(row["status"], "READY")
            self.assertEqual(row["nav_micro"], int(c["nav_micro"]))
            self.assertEqual(row["stock_weight"], sum(v["recorded_weight"] for v in values))
            self.assertEqual(sum(row[field] for field in run.WEIGHTS), 1)
            for name in ("cash", "pending", "rights"):
                self.assertEqual(row[name+"_weight"], F(int(c[name+"_micro"]), row["nav_micro"]))

    def test_cut_calendar_before_call(self):
        for model in "HBM":
            for day in run.FOCUS:
                trimmed = run.prefix(self.tables, model, day)
                self.assertTrue(all(r["date"] <= day and r["model"] == model
                                    for rows in trimmed.values() for r in rows))
                self.assertTrue(all(set(r) == {"model", "date"} for r in trimmed["batches"]))
                state, marks, signal, masked, _ = list(run.snapshots(trimmed, model))[-1]
                self.assertTrue(signal)
                self.assertTrue(all(r["date"] == day for r in marks))
                for mode, snapshot in (("RECORDED", state), ("T_MASKED", masked)):
                    result = basis(snapshot, marks)
                    self.assertEqual(run.components(snapshot, result, True, mode),
                                     self.states[model, day, mode])
                    field = "recorded_weight" if mode == "RECORDED" else "masked_weight"
                    expected = {r["issue"]: r[field] for r in self.data["holdings"]
                                if (r["model"], r["date"]) == (model, day)}
                    self.assertEqual(result["weights"], expected)

    def test_one_missing_key_per_book(self):
        self.assertEqual(len(self.data["focus"]), 6)
        amounts = {"H": 86320000, "B": 108160000, "M": 86840000}
        for row in self.data["focus"]:
            model, day = row["model"], row["date"]
            self.assertEqual(row["missing_key"], f"{model}|3|2020-10-08")
            self.assertIsNone(row["masked_nav_micro"])
            self.assertTrue(row["rights_unknown"])
            self.assertEqual(row["cash_unknown"], day == "2020-11-30")
            self.assertEqual(row["known_sum_micro"]+amounts[model], row["recorded_nav_micro"])
            self.assertEqual(row["recorded_cash_micro"]-row["known_cash_micro"],
                             amounts[model] if day == "2020-11-30" else 0)
            self.assertEqual(row["recorded_rights_micro"]-row["known_rights_micro"],
                             amounts[model] if day == "2020-10-30" else 0)
        oct_b, nov_b = [r for r in self.data["focus"] if r["model"] == "B"]
        self.assertEqual((oct_b["prior_on_origin"], nov_b["held_t"]), (208, 390))
        self.assertEqual((oct_b["known_sum_micro"], nov_b["known_sum_micro"]),
                         (113383228762, 118818356222))

    def test_archive_conflicts(self):
        batch = run.prefix(self.tables, "H", "2020-11-30")
        batch["entries"] = [dict(r, amount_micro="1")
                            if (r["origin"], r["issue"], r["kind"]) == (run.ORIGIN, "3", "paid")
                            else r for r in batch["entries"]]
        with self.assertRaisesRegex(ValueError, "entries"):
            list(run.snapshots(batch, "H"))
        batch["marks"].append(batch["marks"][0])
        with self.assertRaisesRegex(ValueError, "marks"):
            list(run.snapshots(batch, "H"))

    def test_maximum_by_direct_subtraction(self):
        errors = []
        for lot in self.data["holdings"]:
            m, d = lot["model"], lot["date"]
            state = self.states[m, d, "RECORDED"]
            short = state["stock_micro"] + state["known_cash_micro"]
            delta = F(lot["holding_micro"], short)-lot["recorded_weight"]
            self.assertGreaterEqual(delta, 0)
            errors.append((10000*delta, m, d, lot["issue"], lot["is_signal"]))
        summary = run.summary(self.data)
        self.assertEqual((summary["signals"], summary["signal_holdings"]), (36, 338))
        self.assertEqual((summary["pending_signals"], summary["pending_dates"]), (0, 99))
        for field, pool in (("peak_daily", errors), ("peak_signal", [e for e in errors if e[-1]])):
            peak = max(x[0] for x in pool)
            self.assertEqual({(m, d, i) for err, m, d, i, _ in pool if err == peak},
                             {(r["model"], r["date"], r["issue"]) for r in summary[field]})
            self.assertEqual(summary[field][0]["error_bp"], peak)
        self.assertEqual(max(e for e in errors if e[-1])[1:4], ("B", "2020-10-30", "95"))
        self.assertEqual(max(errors)[1:4], ("B", "2020-12-03", "383"))
