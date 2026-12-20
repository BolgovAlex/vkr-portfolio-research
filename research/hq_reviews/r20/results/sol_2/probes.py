"""Пробы именованного CLI Sol 2 на копиях разрешенных входов."""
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
R20 = HERE.parents[1]
RESULT = "expected_daily.csv"
DG = "CUSIP.256677105"
ORIGIN, FIRST, LAST = "2019-12-31", "2020-01-02", "2020-02-03"
LAST_SIGNAL = "2020-01-31"
DG_EX, DG_PAY = "2020-01-06", "2020-01-21"
MONEY = ("settled", "unsettled", "rights", "equity", "nav")


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        r = csv.DictReader(stream)
        return r.fieldnames, list(r)


def replace(directory, file, transform):
    path = directory / file
    fields, rows = read(path)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(transform(rows))


def row_for(rows, **key):
    row, = [r for r in rows if all(r[k] == v for k, v in key.items())]
    return row


def accounts(path):
    return {(r["book"], r["date"]): tuple(Fraction(r[f"archive_{f}_usd"]) for f in MONEY)
            for r in read(path)[1]}


def invoke(input_dir, output_dir):
    return subprocess.run([sys.executable, "-I", "-B", HERE / "run.py", input_dir, output_dir],
                          capture_output=True, text=True)


class Probes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.work = Path(temp.name)
        cls.input = cls.work / "input"
        baseline = cls.work / "baseline"
        subprocess.run([sys.executable, "-I", "-S", "-B", R20 / "role.py", "prepare", "sol_2", cls.input],
                       check=True, capture_output=True)
        proc = invoke(cls.input, baseline)
        if proc.returncode:
            raise AssertionError(proc.stderr)
        cls.expected = accounts(baseline / RESULT)

    def case(self, change, accepted=True, hq_pass=None):
        with tempfile.TemporaryDirectory() as work:
            input_dir, out = Path(work) / "in", Path(work) / "out"
            shutil.copytree(self.input, input_dir)
            change(input_dir)
            proc = invoke(input_dir, out)
            if accepted:
                self.assertEqual(proc.returncode, 0, proc.stderr)
                result = accounts(out / RESULT)
                self.assertEqual({p.name for p in out.iterdir()}, {RESULT})
                self.assertEqual(result.keys(), self.expected.keys())
                if hq_pass is not None:
                    checked = subprocess.run([sys.executable, "-I", "-S", "-B", R20 / "role.py", "check", "sol_2", out],
                                             capture_output=True)
                    self.assertEqual(checked.returncode == 0, hq_pass, checked.stderr.decode())
                    if not hq_pass:
                        print("STOP эталона", self._testMethodName, flush=True)
                return result
            self.assertNotEqual(proc.returncode, 0)
            self.assertEqual({p.name for p in out.iterdir()}, {"diagnostic.json"})
            detail = json.loads((out / "diagnostic.json").read_bytes())
            print(self._testMethodName, json.dumps(detail, ensure_ascii=False), flush=True)
            return detail

    def assert_delta(self, result, change):
        for (book, day), expected in self.expected.items():
            self.assertEqual(result[book, day], tuple(a + b for a, b in zip(expected, change(book, day))),
                             (book, day))

    def test_archive_fixture_has_no_look_at_own_reference(self):
        def trap(folder):
            (folder / RESULT).write_text("Этот файл не является входом", encoding="utf-8")
        self.assertEqual(self.case(trap, hq_pass=True), self.expected)
        self.assertEqual(len(self.expected), 69)

    def test_any_input_row_order(self):
        def reorder(folder):
            for file in sorted(folder.glob("*.csv")):
                replace(folder, file.name, lambda rows: reversed(rows))
        self.assertEqual(self.case(reorder), self.expected)

    def test_replaced_cost_changes_purchase_cash_or_sale_pending(self):
        for date, signal, sale in ((FIRST, ORIGIN, False), (LAST, LAST_SIGNAL, True)):
            with self.subTest(date=date):
                def change(folder):
                    def change_fee(rows):
                        row = row_for(rows, model="H", signal=signal, execution=date, security_id=DG)
                        row["commission_usd"] = str(Fraction(row["commission_usd"]) + Fraction(1, 3))
                        return rows
                    replace(folder, "expected_cost.csv", change_fee)

                def delta(book, day):
                    impact = -Fraction(1, 3) if book == "H" and day >= date else 0
                    return (0, impact, 0, 0, impact) if sale else (impact, 0, 0, 0, impact)

                self.assert_delta(self.case(change, hq_pass=False), delta)

    def test_replaced_events_change_right_then_cash(self):
        def change(folder):
            def change_pair(rows):
                for date in (DG_EX, DG_PAY):
                    row = row_for(rows, model="H", date=date, origin=DG_EX, security_id=DG)
                    row["amount_usd"] = str(Fraction(row["amount_usd"]) + Fraction(1, 7))
                return rows
            replace(folder, "expected_events.csv", change_pair)

        def delta(book, day):
            value = Fraction(1, 7) if book == "H" and day >= DG_EX else 0
            return (value if day >= DG_PAY else 0, 0, value if day < DG_PAY else 0, 0, value)

        self.assert_delta(self.case(change, hq_pass=False), delta)

    def test_missing_or_negative_commission(self):
        for remove in (True, False):
            with self.subTest(remove=remove):
                def change(folder):
                    def change_fee(rows):
                        row = row_for(rows, model="H", execution=FIRST, security_id=DG)
                        if remove:
                            return [r for r in rows if r is not row]
                        row["commission_usd"] = "-" + row["commission_usd"]
                        return rows
                    replace(folder, "expected_cost.csv", change_fee)

                detail = self.case(change, accepted=False)
                self.assertEqual(detail["key"]["security_id"], DG)
                expected = ("UNKNOWN", "missing_commission") if remove else ("STOP", "negative_commission")
                self.assertEqual((detail["status"], detail["reason"]), expected)

    def test_sales_and_current_day_payout_do_not_fund_buys(self):
        _, event_rows = read(self.input / "expected_events.csv")
        _, fill_rows = read(self.input / "archive_fills.csv")
        for book in ("B", "H"):
            with self.subTest(book=book):
                current_payment = sum((Fraction(r["amount_usd"]) for r in event_rows if
                                       (r["model"], r["date"], r["type"]) == (book, LAST, "dividend_payment")), Fraction(0))
                end_cash, pending, *_ = self.expected[book, LAST]
                residual = end_cash - current_payment
                shortage = Fraction(1, 1000000)
                self.assertGreater(pending, shortage)
                self.assertGreater(residual, 0)
                if book == "H":
                    self.assertGreater(current_payment, shortage)
                trade = next(r for r in fill_rows if r["model"] == book and r["execution"] == LAST
                             and Fraction(r["archived_fill"]) > 0)

                def change(folder):
                    def boost(rows):
                        row = row_for(rows, model=book, execution=LAST, security_id=trade["security_id"])
                        row["commission_usd"] = str(Fraction(row["commission_usd"]) + residual + shortage)
                        return rows
                    replace(folder, "expected_cost.csv", boost)

                detail = self.case(change, accepted=False)
                self.assertEqual((detail["status"], detail["key"]["model"], detail["key"]["execution"], detail["reason"]),
                                 ("STOP", book, LAST, "insufficient_settled_cash_before_payments"))

    def test_missing_dated_mark_has_no_fallback(self):
        sid = "CUSIP.337932107"

        def change(folder):
            def drop(rows):
                row_for(rows, book="H", date=LAST_SIGNAL, security_id=sid)
                missing = row_for(rows, book="H", date=LAST, security_id=sid)
                return [r for r in rows if r is not missing]
            replace(folder, "marks.csv", drop)

        self.assertEqual(self.case(change, accepted=False), {
            "status": "UNKNOWN", "source": "marks.csv", "key": {"book": "H", "date": LAST, "security_id": sid},
            "reason": "missing_dated_close",
        })

    def test_final_mark_changes_only_final_row_of_that_book(self):
        sid = "CUSIP.337932107"
        _, fills = read(self.input / "archive_fills.csv")
        units = sum(Fraction(r["archived_fill"]) for r in fills if r["model"] == "H" and r["security_id"] == sid)
        self.assertEqual(units, 176)

        def change(folder):
            def change_mark(rows):
                row = row_for(rows, book="H", date=LAST, security_id=sid)
                row["mark_usd"] = str(Fraction(row["mark_usd"]) + Fraction(1, 1000000))
                return rows
            replace(folder, "marks.csv", change_mark)

        def delta(book, day):
            impact = units / 1000000 if (book, day) == ("H", LAST) else 0
            return (0, 0, 0, impact, impact)

        self.assert_delta(self.case(change), delta)

    def test_payment_without_right(self):
        def change(folder):
            def drop(rows):
                entitlement = row_for(rows, model="H", date=DG_EX, origin=DG_EX, security_id=DG)
                return [r for r in rows if r is not entitlement]
            replace(folder, "expected_events.csv", drop)
        detail = self.case(change, accepted=False)
        self.assertEqual((detail["reason"], detail["key"]["origin"], detail["key"]["date"]),
                         ("dividend_without_entitlement", DG_EX, DG_PAY))

    def test_mismatched_payment_amount(self):
        def change(folder):
            def adjust(rows):
                pay = row_for(rows, model="H", date=DG_PAY, origin=DG_EX, security_id=DG)
                pay["amount_usd"] = str(Fraction(pay["amount_usd"]) + Fraction(1, 1000000))
                return rows
            replace(folder, "expected_events.csv", adjust)
        detail = self.case(change, accepted=False)
        self.assertEqual((detail["status"], detail["key"]["origin"], detail["reason"]),
                         ("STOP", DG_EX, "dividend_payment_amount_mismatch"))

    def test_repeat_payment_after_first_date(self):
        def change(folder):
            def repeated(rows):
                pay = row_for(rows, model="H", date=DG_PAY, origin=DG_EX, security_id=DG)
                return [*rows, dict(pay, date="2020-01-22")]
            replace(folder, "expected_events.csv", repeated)
        detail = self.case(change, accepted=False)
        self.assertEqual((detail["status"], detail["key"]["origin"], detail["reason"]),
                         ("STOP", DG_EX, "dividend_paid_twice"))

    def test_same_day_full_sale_preserves_pretrade_entitlement(self):
        def change(folder):
            def add(rows):
                return [*rows, {"model": "H", "date": LAST, "security_id": DG,
                                "type": "dividend_entitlement", "origin": LAST, "amount_usd": "16"}]
            replace(folder, "expected_events.csv", add)

        def delta(book, day):
            impact = 16 if (book, day) == ("H", LAST) else 0
            return (0, 0, impact, 0, impact)

        self.assert_delta(self.case(change), delta)

    def test_second_right_by_original_ex_date(self):
        second = "2020-01-09"

        def change(folder):
            def add(rows):
                return [*rows, {"model": "H", "date": second, "security_id": DG,
                                "type": "dividend_entitlement", "origin": second, "amount_usd": "1/3"}]
            replace(folder, "expected_events.csv", add)

        def delta(book, day):
            impact = Fraction(1, 3) if book == "H" and day >= second else 0
            return (0, 0, impact, 0, impact)

        self.assert_delta(self.case(change), delta)

    def test_duplicate_keys(self):
        for file in ("archive_fills.csv", "expected_cost.csv", "expected_events.csv", "marks.csv", "calendar.csv"):
            with self.subTest(file=file):
                def change(folder):
                    replace(folder, file, lambda rows: [*rows, rows[0]])
                detail = self.case(change, accepted=False)
                self.assertEqual((detail["status"], detail["source"], detail["reason"]), ("STOP", file, "duplicate_key"))
                self.assertTrue(detail["key"])

    def test_linked_missing_fill_is_caught_by_separate_reference(self):
        def change(folder):
            def drop(rows):
                selected = row_for(rows, model="H", signal=LAST_SIGNAL, execution=LAST, security_id="CUSIP.704326107")
                return [r for r in rows if r is not selected]
            for file in ("archive_fills.csv", "expected_cost.csv"):
                replace(folder, file, drop)
        result = self.case(change, hq_pass=False)
        self.assertNotEqual(result["H", LAST], self.expected["H", LAST])

    def test_existing_output_is_not_rewritten(self):
        with tempfile.TemporaryDirectory() as work:
            output = Path(work) / "out"
            self.assertEqual(invoke(self.input, output).returncode, 0)
            before = (output / RESULT).read_bytes()
            result = invoke(self.input, output)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(json.loads(result.stderr)["reason"], "new_output_directory_required")
            self.assertEqual((output / RESULT).read_bytes(), before)
            self.assertEqual({p.name for p in output.iterdir()}, {RESULT})


if __name__ == "__main__":
    unittest.main(verbosity=2)
