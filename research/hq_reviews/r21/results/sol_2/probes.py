"""Подмены входов Sol 2 с проверкой независимой части счета."""
import csv
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
PREFIX = "2020-01-31"
FINAL = "2020-02-03"
ORIGIN = "2019-12-31"
OUTPUTS = ("expected_daily.csv", "state.csv", "holdings.csv", "open_rights.csv")
FIELDS = ("settled", "unsettled", "rights", "equity", "nav")
VZ = "CUSIP.92343V104"


def invoke(module, *args):
    return subprocess.run([sys.executable, "-I", "-B", HERE / module, *args], capture_output=True, text=True)


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        r = csv.DictReader(stream)
        return r.fieldnames, list(r)


def replace(directory, file, transform):
    path = directory / file
    header, rows = read(path)
    updated = transform(rows)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=header, lineterminator="\n")
        writer.writeheader()
        writer.writerows(updated)


def one(rows, **key):
    item, = (r for r in rows if all(r[k] == v for k, v in key.items()))
    return item


def daily(directory):
    _, rows = read(directory / "expected_daily.csv")
    return {(r["book"], r["date"]): tuple(Fraction(r[f"archive_{f}_usd"]) for f in FIELDS) for r in rows}


class Probes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name)
        cls.inputs = {mode: cls.work / mode for mode in ("full", "prefix")}
        cls.outputs = {mode: cls.work / (mode + "-out") for mode in cls.inputs}
        for mode, directory in cls.inputs.items():
            proc = invoke("prepare.py", mode, directory)
            if proc.returncode:
                raise AssertionError(proc.stderr)
            proc = invoke("run.py", directory, cls.outputs[mode])
            if proc.returncode:
                raise AssertionError(proc.stderr)
        cls.expected = daily(cls.outputs["full"])
        cls.prefix_expected = daily(cls.outputs["prefix"])

    def probe(self, change, accepted=True, scope="full", omit_check=False):
        with tempfile.TemporaryDirectory() as work:
            folder, out = Path(work) / "in", Path(work) / "out"
            shutil.copytree(self.inputs[scope], folder)
            change(folder)
            proc = invoke("run.py", folder, out)
            if accepted:
                self.assertEqual(proc.returncode, 0, proc.stderr)
                self.assertEqual({p.name for p in out.iterdir()}, set(OUTPUTS))
                if omit_check:
                    receipt = invoke("check.py", folder, out)
                    self.assertNotEqual(receipt.returncode, 0)
                    diagnostic = receipt.stderr + receipt.stdout
                    self.assertIn("archive_orders.csv", diagnostic)
                    for x in ("H", PREFIX, FINAL, "CUSIP.704326107"):
                        self.assertIn(x, diagnostic)
                    print("STOP независимой сверки archive_orders", diagnostic.strip().splitlines()[-1], flush=True)
                return daily(out), {n: (out / n).read_bytes() for n in OUTPUTS[1:]}
            self.assertNotEqual(proc.returncode, 0)
            detail = json.loads((out / "diagnostic.json").read_bytes())
            print(self._testMethodName, json.dumps(detail, ensure_ascii=False), flush=True)
            data = daily(out) if (out / OUTPUTS[0]).exists() else {}
            artifacts = {n: (out / n).read_bytes() for n in OUTPUTS[1:] if (out / n).is_file()}
            return detail, data, artifacts

    def assert_signals_unchanged(self, artifacts):
        for name in OUTPUTS[1:]:
            self.assertEqual(artifacts[name], (self.outputs["full"] / name).read_bytes(), name)

    def test_physical_prefix_and_preserved_state(self):
        for name, field in (("calendar.csv", "date"), ("archive_fills.csv", "execution"),
                            ("expected_cost.csv", "execution"), ("all_events.csv", "date"), ("closes.csv", "date")):
            _, rows = read(self.inputs["prefix"] / name)
            self.assertTrue(all(r[field] <= PREFIX for r in rows), name)
        self.assertEqual(len(self.prefix_expected), 66)
        self.assertEqual(self.prefix_expected, {k: v for k, v in self.expected.items() if k[1] <= PREFIX})
        self.assert_signals_unchanged({n: (self.outputs["prefix"] / n).read_bytes() for n in OUTPUTS[1:]})
        _, schedules = read(self.inputs["prefix"] / "planned_dates.csv")
        vz = one(schedules, origin="2020-01-09", security_id=VZ)
        self.assertEqual(vz["scheduled_date"], FINAL)

    def test_runtime_independent_of_control_and_plan_files(self):
        def change(folder):
            (folder / "planned_dates.csv").unlink()
            for n in ("expected_daily.csv", "instruments.csv", "balances.csv", "archive_orders.csv"):
                (folder / n).write_text("Не является входом", encoding="utf-8")
        result, artifacts = self.probe(change, scope="prefix")
        self.assertEqual(result, self.prefix_expected)
        self.assert_signals_unchanged(artifacts)

    def test_future_close_only_changes_exposed_final_rows(self):
        sid = "CUSIP.337932107"
        _, fills = read(self.inputs["full"] / "archive_fills.csv")
        units = {b: sum((Fraction(r["archived_fill"]) for r in fills
                         if r["model"] == b and r["security_id"] == sid), Fraction(0))
                 for b in ("H", "B", "M")}
        self.assertGreater(units["H"], 0)

        def change(folder):
            def move(rows):
                quote = one(rows, date=FINAL, security_id=sid)
                quote["close_usd"] = str(Fraction(quote["close_usd"]) + Fraction(1, 1000000))
                return rows
            replace(folder, "closes.csv", move)

        result, artifacts = self.probe(change)
        self.assert_signals_unchanged(artifacts)
        for (book, day), values in self.expected.items():
            impact = units[book] / 1000000 if day == FINAL else 0
            self.assertEqual(result[book, day], (*values[:3], values[3] + impact, values[4] + impact), (book, day))

    def test_missing_final_quote_preserves_previous_signals(self):
        sid = "CUSIP.337932107"

        def change(folder):
            def drop(rows):
                quote = one(rows, date=FINAL, security_id=sid)
                return [r for r in rows if r is not quote]
            replace(folder, "closes.csv", drop)

        detail, data, artifacts = self.probe(change, accepted=False)
        self.assertEqual(detail["status"], "UNKNOWN")
        self.assertTrue(any(r["reason"] == "missing_dated_close" and r["key"]["security_id"] == sid
                            for r in detail["diagnostics"]))
        self.assertEqual({k:v for k, v in data.items() if k[1] <= PREFIX}, self.prefix_expected)
        self.assert_signals_unchanged(artifacts)

    def test_malformed_late_close_key_keeps_independent_prefix(self):
        def change(folder):
            def invalidate(rows):
                last = next(r for r in reversed(rows) if r["date"] == FINAL)
                last["security_id"] = ""
                return rows
            replace(folder, "closes.csv", invalidate)
        detail, data, artifacts = self.probe(change, accepted=False)
        self.assertTrue(any(r["status"] == "UNKNOWN" and r["reason"] == "missing_security_id" and
                            r["key"]["date"] == FINAL for r in detail["diagnostics"]))
        self.assertEqual({k:v for k, v in data.items() if k[1] <= PREFIX}, self.prefix_expected)
        self.assert_signals_unchanged(artifacts)

    def test_active_key_with_whitespace_stops_not_invents_zero_lot(self):
        def change(folder):
            def invalidate(rows):
                item = one(rows, signal=ORIGIN, security_id="CUSIP.018802108")
                item["security_id"] += " "
                return rows
            replace(folder, "marks.csv", invalidate)
        detail, data, artifacts = self.probe(change, accepted=False)
        self.assertEqual(data, self.expected)
        self.assertTrue(any(r["reason"] == "invalid_security_id" for r in detail["diagnostics"]))
        self.assertEqual(len(artifacts["state.csv"].splitlines()), 4)
        self.assertNotIn(ORIGIN.encode(), artifacts["holdings.csv"])

    def test_missing_exit_quote_stops_only_dependent_signal(self):
        def change(folder):
            def drop(rows):
                old = one(rows, signal=PREFIX, security_id="CUSIP.209115104")
                self.assertEqual(old["active"], "0")
                return [r for r in rows if r is not old]
            replace(folder, "marks.csv", drop)
        detail, data, artifacts = self.probe(change, accepted=False)
        self.assertEqual(data, self.expected)
        failed = sorted(r["model"] for r in detail["diagnostics"] if
                        r["reason"] == "missing_signal_mark_for_held_exit")
        self.assertEqual(failed, ["H", "M"])
        self.assertEqual(len(artifacts["state.csv"].splitlines()), 5)

    def test_lost_commission_preserves_other_books_and_past(self):
        def change(folder):
            def without(rows):
                row = one(rows, model="H", signal=PREFIX, execution=FINAL, security_id="CUSIP.704326107")
                return [r for r in rows if r is not row]
            replace(folder, "expected_cost.csv", without)
        detail, result, artifacts = self.probe(change, accepted=False)
        self.assertEqual(result, {k:v for k, v in self.expected.items() if k != ("H", FINAL)})
        self.assertEqual([(r["status"], r["reason"]) for r in detail["diagnostics"]], [("UNKNOWN", "missing_commission")])
        self.assert_signals_unchanged(artifacts)

    def test_unknown_book_in_late_fee_keeps_all_past_days(self):
        def change(folder):
            def without_book(rows):
                item = one(rows, model="H", signal=PREFIX, execution=FINAL, security_id="CUSIP.704326107")
                item["model"] = "UNKNOWN"
                return rows
            replace(folder, "expected_cost.csv", without_book)
        detail, data, artifacts = self.probe(change, accepted=False)
        self.assertEqual(detail["status"], "UNKNOWN")
        self.assertTrue(any(r["reason"] == "unknown_book" and r["key"]["execution"] == FINAL
                            for r in detail["diagnostics"]))
        self.assertEqual(data, self.prefix_expected)
        self.assert_signals_unchanged(artifacts)

    def test_order_check_catches_consistent_missing_fill_and_cost(self):
        def change(folder):
            def drop(rows):
                item = one(rows, model="H", signal=PREFIX, execution=FINAL, security_id="CUSIP.704326107")
                return [r for r in rows if r is not item]
            for file in ("archive_fills.csv", "expected_cost.csv"):
                replace(folder, file, drop)
        result, artifacts = self.probe(change, omit_check=True)
        self.assertNotEqual(result["H", FINAL], self.expected["H", FINAL])
        self.assert_signals_unchanged(artifacts)

    def test_off_session_payment_funds_next_open_same_day_payment_cannot(self):
        _, fills = read(self.inputs["full"] / "archive_fills.csv")
        buy = next(r for r in fills if r["model"] == "H" and r["execution"] == FINAL and int(r["archived_fill"]) > 0)
        _, events = read(self.inputs["full"] / "all_events.csv")
        payment = one(events, model="H", date=FINAL, security_id=VZ, type="dividend_payment")
        value = Fraction(payment["amount_usd"])
        extra_fee = self.expected["H", FINAL][0] - value + Fraction(1, 1000000)

        def change(folder, sunday=False):
            def increase(rows):
                fee = one(rows, model="H", execution=FINAL, security_id=buy["security_id"])
                fee["commission_usd"] = str(Fraction(fee["commission_usd"]) + extra_fee)
                return rows
            replace(folder, "expected_cost.csv", increase)
            if sunday:
                def reschedule(rows):
                    one(rows, model="H", date=FINAL, security_id=VZ, type="dividend_payment")["date"] = "2020-02-02"
                    return rows
                replace(folder, "all_events.csv", reschedule)

        detail, result, _ = self.probe(change, accepted=False)
        self.assertTrue(any(r["reason"] == "insufficient_settled_cash_before_payments" for r in detail["diagnostics"]))
        self.assertNotIn(("H", FINAL), result)
        result, artifacts = self.probe(lambda folder: change(folder, sunday=True))
        self.assert_signals_unchanged(artifacts)
        self.assertEqual(len(result), 69)
        a = self.expected["H", FINAL]
        self.assertEqual(result["H", FINAL], (a[0] - extra_fee, *a[1:4], a[4] - extra_fee))
        self.assertEqual({k:v for k, v in result.items() if k != ("H", FINAL)},
                         {k:v for k, v in self.expected.items() if k != ("H", FINAL)})

    def test_zero_payment_needs_prior_zero_entitlement(self):
        def change(folder):
            def drop(rows):
                claim = one(rows, model="B", date="2020-01-09", origin="2020-01-09", security_id=VZ,
                            type="dividend_entitlement")
                self.assertEqual(Fraction(claim["amount_usd"]), 0)
                return [r for r in rows if r is not claim]
            replace(folder, "all_events.csv", drop)
        detail, result, _ = self.probe(change, accepted=False)
        self.assertEqual(result, {k:v for k, v in self.expected.items() if k != ("B", FINAL)})
        self.assertTrue(any(r["reason"] == "dividend_without_entitlement" and r["key"]["security_id"] == VZ
                            for r in detail["diagnostics"]))

    def test_zero_payment_cannot_repeat(self):
        def change(folder):
            def repeat(rows):
                p = one(rows, model="B", date="2020-01-24", security_id="CUSIP.871829107", type="dividend_payment")
                self.assertEqual(Fraction(p["amount_usd"]), 0)
                return [*rows, dict(p, date="2020-01-27")]
            replace(folder, "all_events.csv", repeat)
        detail, result, _ = self.probe(change, accepted=False)
        self.assertTrue(any(r["reason"] == "dividend_paid_twice" and r["model"] == "B" for r in detail["diagnostics"]))
        self.assertNotIn(("B", "2020-01-27"), result)
        self.assertIn(("H", FINAL), result)

    def test_checker_cannot_accept_output_with_stop(self):
        with tempfile.TemporaryDirectory() as work:
            folder, out, proof = Path(work) / "in", Path(work) / "out", Path(work) / "proof.csv"
            shutil.copytree(self.inputs["full"], folder)
            replace(folder, "closes.csv", lambda rows: [*rows, dict(rows[-1], date="2020-02-04")])
            proc = invoke("run.py", folder, out)
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual(len(daily(out)), 69)
            checked = invoke("check.py", folder, out, "--proof", proof)
            self.assertNotEqual(checked.returncode, 0)
            self.assertIn("quote_outside_calendar", checked.stderr + checked.stdout)
            self.assertFalse(proof.exists())
            print("STOP проверки выходного статуса", checked.stderr.strip().splitlines()[-1], flush=True)

    def test_checker_preserves_global_unknown_when_runtime_has_no_csv(self):
        with tempfile.TemporaryDirectory() as work:
            folder, out, proof = Path(work) / "in", Path(work) / "out", Path(work) / "proof.csv"
            shutil.copytree(self.inputs["full"], folder)
            (folder / "closes.csv").unlink()
            proc = invoke("run.py", folder, out)
            self.assertNotEqual(proc.returncode, 0)
            original = json.loads((out / "diagnostic.json").read_bytes())
            self.assertEqual(original["status"], "UNKNOWN")
            result = invoke("check.py", folder, out, "--proof", proof)
            self.assertNotEqual(result.returncode, 0)
            checked = json.loads(result.stderr)
            for field in ("status", "source", "key", "reason"):
                self.assertEqual(checked[field], original[field])
            self.assertFalse(proof.exists())
            print("UNKNOWN проверки исходного статуса", result.stderr.strip(), flush=True)

    def test_checker_rejects_replaced_plan_without_reading_future_payment(self):
        with tempfile.TemporaryDirectory() as work:
            folder, out, proof = Path(work) / "in", Path(work) / "out", Path(work) / "proof.csv"
            shutil.copytree(self.inputs["prefix"], folder)

            def future_plan(rows):
                item = one(rows, origin="2020-01-09", security_id=VZ)
                self.assertEqual(item["scheduled_date"], FINAL)
                item["scheduled_date"] = "2020-02-04"
                return rows

            replace(folder, "planned_dates.csv", future_plan)
            self.assertEqual(invoke("run.py", folder, out).returncode, 0)
            self.assertEqual(daily(out), self.prefix_expected)
            checked = invoke("check.py", folder, out, "--proof", proof)
            self.assertNotEqual(checked.returncode, 0)
            diagnostic = checked.stderr + checked.stdout
            for value in ("planned_dates.csv", "2020-01-09", VZ):
                self.assertIn(value, diagnostic)
            self.assertFalse(proof.exists())
            print("STOP плановой даты", diagnostic.strip().splitlines()[-1], flush=True)

    def test_neighbor_names_and_row_order(self):
        def change(folder):
            for file in ("marks.csv", "closes.csv", "archive_fills.csv", "all_events.csv", "expected_cost.csv"):
                replace(folder, file, lambda rows: reversed(rows))
            (folder / "archive_fills.csv").rename(folder / "fills.csv")
            (folder / "all_events.csv").rename(folder / "events.csv")
        result, artifacts = self.probe(change)
        self.assertEqual(result, self.expected)
        self.assert_signals_unchanged(artifacts)


if __name__ == "__main__":
    unittest.main(verbosity=2)
