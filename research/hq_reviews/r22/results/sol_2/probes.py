"""Искусственные проверки модуля R22 Sol 2 по заранее закрепленной описи."""
import csv
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
REPO = HERE.parents[4]
BOOKS = ("H", "B", "M")
ORIGIN, FIRST, EX, JAN, SUNDAY, LAST = "2019-12-31", "2020-01-02", "2020-01-30", "2020-01-31", "2020-02-02", "2020-02-03"
X, Y, C = "CUSIP.SYN000001", "CUSIP.SYN000002", "CUSIP.SYN000003"
RATE = Fraction(3, 10_000)
RESERVE = Fraction("105.0315")
MICRO_USD = Fraction("0.000001")
PAYMENT = Fraction(70)
LATER_RIGHT = Fraction("7.25")
SALE_NET = Fraction("90.25") * (1 - RATE)
TRADE = ("model", "signal", "execution", "security_id")
SCHEMA = {
    "calendar.csv": ("date",),
    "packets.csv": (*TRADE[:3], "order_count", "orders_sha256"),
    "orders.csv": (*TRADE, "held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd"),
    "fills.csv": (*TRADE, "archived_fill", "fill_price_usd"),
    "expected_cost.csv": (*TRADE, "commission_usd"),
    "events.csv": ("model", "date", "security_id", "type", "origin", "amount_usd"),
    "planned_dates.csv": ("origin", "security_id", "scheduled_date"),
    "marks.csv": ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd"),
    "closes.csv": ("date", "security_id", "close_usd", "status"),
}
REPORTS = (
    "expected_daily.csv", "state.csv", "holdings.csv", "planned_open_rights.csv", "open_rights.csv", "packet_checks.csv"
)


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def write(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        out = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def change(folder, filename, edit):
    path = folder / filename
    write(path, SCHEMA[filename], edit(read(path)))


def row_at(rows, **key):
    row, = (r for r in rows if all(r.get(name) == value for name, value in key.items()))
    return row


def matches(row, key):
    return all(row.get(field) == value for field, value in key.items())


def frozen():
    pins = json.loads((FIXTURES / "sha256.json").read_bytes())
    for name in sorted(pins):
        if sha256((FIXTURES / name).read_bytes()).hexdigest() != pins[name]:
            raise ValueError(f"STOP: хеш закрепленного синтетического входа {name}")
    return {name: read(FIXTURES / name) for name in pins}


def synthetic_marks():
    for signal, session, levels in ((ORIGIN, FIRST, ("95200", "100", "40.12")),
                                    (JAN, LAST, ("95", "100", "40.12"))):
        for sid, quote in zip((X, Y, C), levels):
            yield dict(signal=signal, security_id=sid, active="0" if (signal, sid) == (JAN, X) else "1",
                       signal_at_utc=f"{signal}T23:00:00+00:00", next_session=session, mark_usd=quote)


def synthetic_closes(calendar, first_price, refuses):
    for date in (item["date"] for item in calendar if item["date"] != ORIGIN):
        levels = {
            X: first_price if date == FIRST else "90.25" if date == LAST else "95",
            Y: ("105.01" if refuses else "105") if date == LAST else "100",
            C: "42.13" if date == FIRST else "40.12",
        }
        for sid, quote in levels.items():
            yield dict(date=date, security_id=sid, close_usd=str(quote), status="conditional_nominal_vendor_close")


def synthetic_outcomes(orders, first_price, refuses):
    fills, costs = [], []
    for order in orders:
        key = {field: order[field] for field in TRADE}
        group = order["model"], order["execution"]
        sid = order["security_id"]
        # Исходы заданы явно для искусственной задачи, расчетное правило находится в основном модуле
        refused = group == ("B", FIRST) or (sid == Y and refuses)
        price = "" if refused else {X: first_price if group[1] == FIRST else "90.25", Y: "105"}[sid]
        quantity = "0" if refused else order["signed_order"]
        commission = 0 if refused else abs(int(quantity)) * Fraction(price) * RATE
        fills.append(dict(key, archived_fill=quantity, fill_price_usd=str(price)))
        costs.append(dict(key, commission_usd=str(commission)))
    return fills, costs


def synthetic_events(end, pay_day):
    events = []
    for origin, due, value in ((EX, pay_day, PAYMENT), (JAN, "2020-02-05", LATER_RIGHT)):
        for book in BOOKS:
            amount = str(value if book == "H" else 0)
            key = dict(model=book, origin=origin, security_id=X, amount_usd=amount)
            events.append(dict(key, date=origin, type="dividend_entitlement"))
            if due <= end:
                events.append(dict(key, date=due, type="dividend_payment"))
    return events


def prepare(folder, pins, *, cash=RESERVE, mode="normal", refuses=False, pay_day=SUNDAY):
    folder.mkdir()
    end = JAN if mode == "prefix" else LAST
    calendar = [row for row in pins["calendar.csv"] if row["date"] <= end]
    orders = pins[f"{mode}_orders.csv"]
    first_price = (100_000 - cash) / (1 + RATE)
    fills, costs = synthetic_outcomes(orders, first_price, refuses)
    tables = {
        "calendar.csv": calendar,
        "packets.csv": pins[f"{mode}_packets.csv"],
        "orders.csv": orders,
        "fills.csv": fills,
        "expected_cost.csv": costs,
        "events.csv": synthetic_events(end, pay_day),
        "planned_dates.csv": [dict(origin=origin, security_id=X, scheduled_date=due)
                              for origin, due in ((EX, pay_day), (JAN, "2020-02-05"))],
        "marks.csv": synthetic_marks(),
        "closes.csv": synthetic_closes(calendar, first_price, refuses),
    }
    for name, rows in tables.items():
        write(folder / name, SCHEMA[name], rows)


@dataclass
class Outcome:
    returncode: int
    tables: dict
    diagnostic: dict
    stdout: str
    stderr: str


def run_example(pins, mutate=None, **options):
    with tempfile.TemporaryDirectory(prefix="r22-sol2-synthetic-") as work:
        source, out = Path(work) / "in", Path(work) / "out"
        prepare(source, pins, **options)
        if mutate is not None:
            mutate(source)
        job = subprocess.run(
            [sys.executable, "-I", "-B", str(HERE / "run.py"), str(source), str(out)],
            capture_output=True, text=True, timeout=30,
        )
        result = {name: read(out / name) for name in REPORTS if (out / name).is_file()}
        note = out / "diagnostic.json"
        return Outcome(job.returncode, result, json.loads(note.read_bytes()) if note.is_file() else {},
                       job.stdout, job.stderr)


class Probes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pins = frozen()

    def accepted(self, outcome):
        self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
        self.assertFalse(outcome.diagnostic)
        self.assertEqual(set(outcome.tables), set(REPORTS))
        return outcome.tables

    def rejected(self, outcome, status, key):
        self.assertNotEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
        self.assertEqual(outcome.diagnostic.get("status"), status, outcome.diagnostic or outcome.stderr)
        issues = outcome.diagnostic.get("diagnostics", [outcome.diagnostic])
        self.assertTrue(any(matches(issue.get("key", {}), key) for issue in issues), issues)
        print(f"PROBE {self._testMethodName} {json.dumps(outcome.diagnostic, ensure_ascii=False)}", flush=True)
        return issues

    def cash(self, row, field, expected):
        self.assertEqual(Fraction(row[field]), expected, row)

    def closing(self, tables, book, date):
        return row_at(tables["expected_daily.csv"], book=book, date=date)

    def phase(self, tables, book, signal, phase):
        return row_at(tables["packet_checks.csv"], model=book, signal=signal, phase=phase)

    def test_exact_signal_reserve_and_execution_on_both_limits(self):
        tables = self.accepted(run_example(self.pins))
        self.assertEqual(len(tables["expected_daily.csv"]), 69)
        self.assertEqual(len(tables["state.csv"]), 6)
        signal = self.phase(tables, "H", JAN, "signal")
        self.cash(signal, "settled_usd", RESERVE)
        self.cash(signal, "reserve_usd", RESERVE)
        self.cash(signal, "remaining_usd", 0)
        execution = self.phase(tables, "H", JAN, "execution")
        self.cash(execution, "settled_usd", RESERVE + PAYMENT)
        self.cash(execution, "buy_spent_usd", RESERVE)
        self.cash(execution, "sale_pending_usd", SALE_NET)
        self.cash(execution, "remaining_usd", PAYMENT)
        end = self.closing(tables, "H", LAST)
        self.cash(end, "archive_settled_usd", PAYMENT)
        self.cash(end, "archive_unsettled_usd", SALE_NET)
        self.cash(end, "archive_equity_usd", 105)
        self.cash(end, "archive_nav_usd", PAYMENT + SALE_NET + LATER_RIGHT + 105)
        outgoing = row_at(tables["holdings.csv"], model="H", signal=JAN, security_id=X)
        self.assertEqual(outgoing["held_shares"], "1")
        self.assertFalse(any(matches(row, {"model": "M", "signal": JAN, "security_id": X})
                             for row in tables["holdings.csv"]))

    def test_presignal_reserve_includes_refused_orders_and_empty_packages(self):
        tables = self.accepted(run_example(self.pins))
        first_b = self.phase(tables, "B", ORIGIN, "signal")
        self.cash(first_b, "reserve_usd", 3 * Fraction("42.12") * (1 + RATE))
        first_b_exec = self.phase(tables, "B", ORIGIN, "execution")
        self.cash(first_b_exec, "buy_spent_usd", 0)
        self.cash(self.closing(tables, "B", FIRST), "archive_settled_usd", 100_000)
        for day in (ORIGIN, JAN):
            for phase in ("signal", "execution"):
                empty = self.phase(tables, "M", day, phase)
                self.assertEqual(empty["order_count"], "0")
                self.cash(empty, "reserve_usd", 0)

    def test_later_payment_and_proceeds_cannot_cover_signal_deficit(self):
        for cash, refuses in ((Fraction(50), False), (RESERVE - MICRO_USD, False), (Fraction(50), True)):
            with self.subTest(cash=str(cash), future_refusal=refuses):
                outcome = run_example(self.pins, cash=cash, refuses=refuses)
                issues = self.rejected(outcome, "STOP", {"model": "H", "signal": JAN, "execution": LAST})
                issue = next(item for item in issues if item["reason"] == "insufficient_cash_at_signal")
                self.assertEqual(issue["phase"], "signal_reserve")
                self.cash(issue["key"], "reserve_usd", RESERVE)
                self.cash(issue["key"], "settled_usd", cash)
                self.cash(row_at(outcome.tables["state.csv"], model="H", signal=JAN), "settled_usd", cash)
                self.cash(row_at(outcome.tables["state.csv"], model="H", signal=JAN), "rights_usd",
                          PAYMENT + LATER_RIGHT)
                self.assertFalse(any(matches(r, {"book": "H", "date": LAST})
                                     for r in outcome.tables["expected_daily.csv"]))
                self.assertEqual(len(outcome.tables["expected_daily.csv"]), 68)

    def test_explicit_refusal_debits_neither_reserve_nor_cost(self):
        tables = self.accepted(run_example(self.pins, refuses=True))
        self.cash(self.phase(tables, "H", JAN, "signal"), "reserve_usd", RESERVE)
        self.cash(self.phase(tables, "H", JAN, "execution"), "buy_spent_usd", 0)
        end = self.closing(tables, "H", LAST)
        self.cash(end, "archive_settled_usd", RESERVE + PAYMENT)
        self.cash(end, "archive_unsettled_usd", SALE_NET)
        self.cash(end, "archive_equity_usd", 0)

    def test_separate_payment_day_changes_execution_cash_only(self):
        sunday = self.accepted(run_example(self.pins))
        monday = self.accepted(run_example(self.pins, pay_day=LAST))
        self.cash(self.phase(sunday, "H", JAN, "execution"), "settled_usd", RESERVE + PAYMENT)
        self.cash(self.phase(monday, "H", JAN, "execution"), "settled_usd", RESERVE)
        self.cash(self.phase(monday, "H", JAN, "execution"), "remaining_usd", 0)
        self.assertEqual(monday["state.csv"], sunday["state.csv"])
        self.assertEqual(monday["expected_daily.csv"], sunday["expected_daily.csv"])
        self.assertNotIn(SUNDAY, {row["date"] for row in sunday["expected_daily.csv"]})

    def test_prefix_physically_omits_later_outcomes(self):
        # Каждый вызов получает собственную временную папку, полный набор создается после префикса
        part = self.accepted(run_example(self.pins, mode="prefix"))
        full = self.accepted(run_example(self.pins))
        self.assertEqual(len(part["expected_daily.csv"]), 66)
        self.assertEqual(len(part["packet_checks.csv"]), 6)
        for name in ("state.csv", "holdings.csv", "planned_open_rights.csv"):
            self.assertEqual(part[name], full[name], name)
        self.assertEqual(part["expected_daily.csv"], [r for r in full["expected_daily.csv"] if r["date"] <= JAN])
        self.assertEqual(len(part["open_rights.csv"]), 6)
        self.assertEqual(len(full["open_rights.csv"]), 3)
        planned = row_at(part["open_rights.csv"], model="H", security_id=X, origin=EX)
        self.assertEqual(planned["scheduled_date"], SUNDAY)
        self.cash(planned, "amount_usd", PAYMENT)
        self.cash(row_at(part["open_rights.csv"], model="M", security_id=X, origin=EX), "amount_usd", 0)
        self.cash(row_at(full["open_rights.csv"], model="H", security_id=X, origin=JAN), "amount_usd", LATER_RIGHT)

    def test_input_order_is_free(self):
        expected = self.accepted(run_example(self.pins))

        def reorder(folder):
            for name in SCHEMA:
                change(folder, name, reversed)

        actual = self.accepted(run_example(self.pins, mutate=reorder))
        for name in REPORTS:
            by_values = lambda rows: sorted(tuple(row.items()) for row in rows)
            self.assertEqual(by_values(actual[name]), by_values(expected[name]), name)

    def test_duplicate_rows_are_rejected(self):
        for name in ("packets.csv", "orders.csv", "fills.csv", "expected_cost.csv"):
            with self.subTest(name=name):
                def duplicate(folder):
                    change(folder, name, lambda rows: [*rows, row_at(
                        rows, model="H", signal=JAN, execution=LAST,
                        **({} if name == "packets.csv" else {"security_id": Y}),
                    )])
                self.rejected(run_example(self.pins, mutate=duplicate), "STOP",
                              {"model": "H", "signal": JAN, "execution": LAST})

    def test_loss_of_whole_nonempty_or_empty_packet(self):
        for book in ("H", "M"):
            with self.subTest(book=book):
                key = {"model": book, "signal": JAN, "execution": LAST}

                def drop_package(folder):
                    for name in ("packets.csv", "orders.csv", "fills.csv", "expected_cost.csv"):
                        change(folder, name, lambda rows: [row for row in rows if not matches(row, key)])

                outcome = run_example(self.pins, mutate=drop_package)
                self.rejected(outcome, "UNKNOWN", key)
                self.assertFalse(any(matches(row, {"book": book, "date": LAST})
                                     for row in outcome.tables["expected_daily.csv"]))
                self.assertEqual(len(outcome.tables["expected_daily.csv"]), 68)

    def test_same_drop_from_fills_and_cost_does_not_pass(self):
        key = {"model": "H", "signal": JAN, "execution": LAST, "security_id": Y}

        def drop_only_outcomes(folder):
            for name in ("fills.csv", "expected_cost.csv"):
                change(folder, name, lambda rows: [row for row in rows if not matches(row, key)])

        expected = self.accepted(run_example(self.pins, mode="prefix"))
        outcome = run_example(self.pins, mutate=drop_only_outcomes)
        self.rejected(outcome, "UNKNOWN", key)
        self.assertEqual(outcome.tables["state.csv"], expected["state.csv"])
        self.assertEqual(outcome.tables["holdings.csv"], expected["holdings.csv"])
        self.assertEqual([r for r in outcome.tables["expected_daily.csv"] if r["date"] <= JAN],
                         expected["expected_daily.csv"])
        self.assertEqual(len(outcome.tables["expected_daily.csv"]), 68)

    def test_changed_submission_fails_unchanged_commitment(self):
        key = {"model": "H", "signal": JAN, "execution": LAST, "security_id": Y}

        def decrease(folder):
            def edit(rows):
                row_at(rows, **key)["signed_order"] = "2"
                return rows
            change(folder, "orders.csv", edit)

        issues = self.rejected(run_example(self.pins, mutate=decrease), "STOP", {k: key[k] for k in TRADE[:3]})
        self.assertTrue(any(r["reason"] == "order_commitment_mismatch" and r["source"] == "packets.csv"
                            for r in issues), issues)

    def test_same_key_fee_perturbation_is_rejected(self):
        key = {"model": "H", "signal": JAN, "execution": LAST, "security_id": Y}

        def change_cost(folder):
            def edit(rows):
                row = row_at(rows, **key)
                row["commission_usd"] = str(Fraction(row["commission_usd"]) + MICRO_USD)
                return rows
            change(folder, "expected_cost.csv", edit)

        issues = self.rejected(run_example(self.pins, mutate=change_cost), "STOP", key)
        self.assertTrue(any(r["reason"] == "commission_mismatch" and r["source"] == "expected_cost.csv"
                            for r in issues), issues)

    def test_presealed_short_sale_is_rejected(self):
        outcome = run_example(self.pins, mode="oversell")
        self.rejected(outcome, "STOP", {"model": "H", "signal": JAN, "security_id": X})
        actual = row_at(outcome.tables["holdings.csv"], model="H", signal=JAN, security_id=X)
        self.assertEqual(actual["held_shares"], "1")

    def test_missing_close_cannot_be_substituted_by_refusal(self):
        def omit_quote(folder):
            change(folder, "closes.csv", lambda rows: [r for r in rows if not matches(r, {"date": FIRST, "security_id": C})])

        self.rejected(run_example(self.pins, mutate=omit_quote), "UNKNOWN", {"model": "B", "security_id": C})

    def test_explicit_zero_cannot_have_a_price(self):
        key = {"model": "B", "signal": ORIGIN, "execution": FIRST, "security_id": C}

        def give_price(folder):
            def edit(rows):
                row_at(rows, **key)["fill_price_usd"] = "42.13"
                return rows
            change(folder, "fills.csv", edit)

        self.rejected(run_example(self.pins, mutate=give_price), "STOP", key)

    def test_touched_limit_cannot_be_reported_as_refusal(self):
        def touch_quote(folder):
            def edit(rows):
                row_at(rows, date=FIRST, security_id=C)["close_usd"] = "42.12"
                return rows
            change(folder, "closes.csv", edit)

        key = {"model": "B", "signal": ORIGIN, "execution": FIRST, "security_id": C}
        issues = self.rejected(run_example(self.pins, mutate=touch_quote), "STOP", key)
        self.assertTrue(any(r["reason"] == "conditional_fill_mismatch" for r in issues), issues)

    def test_execution_gate_does_not_credit_current_sale_to_cash(self):
        sys.path.insert(0, str(REPO))
        sys.path.insert(0, str(HERE))
        from packet_gate import certify, execution
        from research.hq_reviews.r20.results.sol_2 import run as ledger

        key = ("H", JAN, LAST)
        group = dict(zip(TRADE[:3], key))
        orders = [row for row in self.pins["normal_orders.csv"] if matches(row, group)]
        manifest = [row for row in self.pins["normal_packets.csv"] if matches(row, group)]
        positions = {X: 1}
        marks = {X: (False, Fraction(95)), Y: (True, Fraction(100))}
        packet = certify(key, manifest, orders, positions, marks, RESERVE)
        fills, costs = synthetic_outcomes(orders, first_price=Fraction(1), refuses=False)
        closes = {X: ("90.25", "conditional_nominal_vendor_close"), Y: ("105", "conditional_nominal_vendor_close")}
        valid = execution(packet, fills, costs, closes, RESERVE, positions)
        self.assertEqual((valid.buy_spent, valid.sale_pending), (RESERVE, SALE_NET))
        available = Fraction(50)
        self.assertGreater(available + SALE_NET, RESERVE)
        with self.assertRaises(ledger.Rejected) as rejected:
            execution(packet, fills, costs, closes, available, positions)
        self.assertEqual((rejected.exception.detail["status"], rejected.exception.detail["reason"]),
                         ("STOP", "insufficient_cash_before_execution"))
        print(f"PROBE {self._testMethodName} {json.dumps(rejected.exception.detail, ensure_ascii=False)}", flush=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
