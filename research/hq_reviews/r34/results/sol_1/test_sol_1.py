"""Кассовые границы на независимых входах и денежная сверка опубликованных строк"""
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from fractions import Fraction
from json import loads
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r20.results.sol_1.run import raw_order, submit_packet
from research.hq_reviews.r26.results.sol_1.decision import HOLDINGS, MARKS, STATE, Refusal
from research.hq_reviews.r29.results.sol_1.sources import table
from research.hq_reviews.r34.results.sol_1 import caps, run


SIGNAL = "2020-02-28"


def example(settled="210.063", pending="0", rights="0", exit_qty="3"):
    model = "M"
    positions = [("buy", "0", "100.007", "1"), ("exit", exit_qty, "100.007", "0")]
    state = dict(model=model, signal=SIGNAL, nav_usd="50000", settled_usd=settled,
                 unsettled_usd=pending, rights_usd=rights)
    holdings = [dict(model=model, signal=SIGNAL, security_id=sid, held_shares=qty, mark_usd=mark)
                for sid, qty, mark, _ in positions]
    marks = [dict(signal=SIGNAL, security_id=sid, active=active, signal_at_utc=SIGNAL + "T23:00:00+00:00",
                  next_session="2020-03-02", mark_usd=mark)
             for sid, _, mark, active in positions]
    return SimpleNamespace(
        model=model, signal=SIGNAL, files={
            "state.csv": table([state], STATE), "holdings.csv": table(holdings, HOLDINGS),
            "marks.csv": table(marks, MARKS), "forecast.json": b"synthetic",
        },
    )


class BoundsTests(unittest.TestCase):
    def test_exact_cash_touch(self):
        _, _, (cap,) = caps.assess(example())
        self.assertEqual(cap["buy_limit_cents"], 10500)
        self.assertEqual(cap["max_buy_shares"], 2)
        self.assertEqual(cap["reserve_usd"], Fraction("210.063"))
        self.assertEqual(cap["free_usd"], 0)
        self.assertEqual(cap["shortfall_next_usd"], Fraction("105.0315"))

    def test_one_micro_short(self):
        _, _, (cap,) = caps.assess(example(settled="210.062999"))
        self.assertEqual(cap["max_buy_shares"], 1)
        self.assertEqual(cap["free_usd"], Fraction("105.031499"))
        self.assertEqual(cap["shortfall_next_usd"], Fraction("0.000001"))

    def test_unsettled_rights_and_exit_proceeds_are_excluded(self):
        _, forced, (cap,) = caps.assess(example(settled="0", pending="250", rights="1000"))
        self.assertEqual(cap["max_buy_shares"], 0)
        self.assertEqual(cap["shortfall_next_usd"], Fraction("105.0315"))
        sale, = forced
        self.assertEqual(sale["shares"], 3)
        self.assertEqual(sale["sell_limit_cents"], 9501)
        self.assertEqual(sale["mark_value_usd"], Fraction("300.021"))
        self.assertEqual(sale["net_at_limit_usd"], Fraction("284.944491"))

    def test_r20_sells_unchanged_under_active_targets_and_cash_haircut(self):
        _, (sale,), _ = caps.assess(example())
        key = "M", SIGNAL
        exit_order = raw_order((*key, "exit"), ("3", "100.007"), ("CELL", "0"))
        for goal in ("0", "1", "3"):
            active_order = raw_order((*key, "buy"), ("1", "100.007"), ("CELL", goal))
            for settled in (Fraction(0), Fraction(1000)):
                with self.subTest(goal=goal, settled=settled):
                    first, last = submit_packet(key, [active_order, exit_order], settled)
                    self.assertEqual(first[-2], min(0, active_order.shares) if not settled else active_order.shares)
                    self.assertEqual(last[-3:-1], (-sale["shares"], -sale["shares"]))
                    self.assertEqual(Fraction(last[-1]) * 100, sale["sell_limit_cents"])

    def test_unknown_quantity_is_not_zero(self):
        packet = example(exit_qty="")
        with self.assertRaises(Refusal) as failure:
            caps.assess(packet)
        self.assertEqual((failure.exception.status, failure.exception.key), ("UNKNOWN", ("M", SIGNAL, "exit")))

    def test_missing_position_row_is_not_zero(self):
        packet = example()
        rows = packet.files["holdings.csv"].splitlines(keepends=True)
        packet.files["holdings.csv"] = b"".join(rows[:-1])
        with self.assertRaises(Refusal) as failure:
            caps.assess(packet)
        self.assertEqual((failure.exception.status, failure.exception.key), ("UNKNOWN", ("M", SIGNAL, "exit")))

    def test_proven_zero_is_not_an_exit(self):
        _, forced, (cap,) = caps.assess(example(exit_qty="0"))
        self.assertFalse(forced)
        self.assertEqual(cap["max_buy_shares"], 2)

    def test_fractional_holding_stops(self):
        with self.assertRaises(Refusal) as failure:
            caps.assess(example(exit_qty="0.5"))
        self.assertEqual(failure.exception.status, "STOP")

    def test_forecast_does_not_enter_arithmetic(self):
        packet = example()
        replaced = replace_forecast(packet)
        self.assertEqual(caps.assess(packet), caps.assess(replaced))

    def test_repeated_key_and_other_signal_stops(self):
        packet = example()
        original = packet.files["marks.csv"]
        packet.files["marks.csv"] = original + original.splitlines(keepends=True)[-1]
        with self.assertRaises(Refusal) as repeated:
            caps.assess(packet)
        self.assertEqual(repeated.exception.status, "STOP")
        packet.files["marks.csv"] = original.replace(b"2020-02-28", b"2020-03-02")
        with self.assertRaises(Refusal) as future:
            caps.assess(packet)
        self.assertEqual(future.exception.status, "STOP")


def replace_forecast(packet):
    return SimpleNamespace(
        model=packet.model, signal=packet.signal, files={**packet.files, "forecast.json": b"changed synthetic"},
    )


class SavedChecks(unittest.TestCase):
    def test_input_hashes(self):
        run.verify_manifest(ROOT)

    def test_all_exits_in_cents_and_usd(self):
        key = "model", "signal", "security_id"
        expected = run.index(run.read_table(ROOT / run.INPUT / "exits.csv"), *key)
        actual = run.index(run.read_table(HERE / "output/forced.csv"), *key)
        self.assertEqual(set(actual), set(expected))
        self.assertEqual(len(actual), 11)
        fee = Decimal("0.0003")
        for issue, source in expected.items():
            with self.subTest(issue=issue):
                quote = Decimal(source["mark_usd"])
                qty = int(source["shares"])
                cents = (95 * quote).to_integral_value(rounding=ROUND_CEILING)
                row = actual[issue]
                self.assertEqual(int(row["shares"]), qty)
                self.assertEqual(Decimal(row["mark_usd"]), quote)
                self.assertEqual(Decimal(row["sell_limit_cents"]), cents)
                self.assertEqual(Decimal(row["mark_value_usd"]), qty * quote)
                self.assertEqual(Decimal(row["net_at_limit_usd"]), cents * qty / 100 * (1 - fee))

    def test_all_buy_caps_against_pinned_cash_and_marks(self):
        marks_path = ROOT / "research/hq_reviews/r25/results/sol_1/output/marks.csv"
        marks = {
            row["security_id"]: Decimal(row["mark_usd"]) for row in run.read_table(marks_path)
            if row["signal"] == SIGNAL and row["active"] == "1"
        }
        self.assertEqual(len(marks), 16)
        actual = run.index(run.read_table(HERE / "output/cash_caps.csv"), "model", "signal", "security_id")
        self.assertEqual(set(actual), {(model, SIGNAL, sid) for model in run.SLOTS for sid in marks})
        for model in run.SLOTS:
            account = ROOT / run.INPUT / f"{model}.account.json"
            numerator, _, denominator = loads(account.read_bytes())["cash"].partition("/")
            cash = Decimal(numerator) / Decimal(denominator or "1")
            for sid, quote in marks.items():
                key = model, SIGNAL, sid
                with self.subTest(issue=key):
                    row = actual[key]
                    cents = (105 * quote).to_integral_value(rounding=ROUND_FLOOR)
                    unit = cents / 100 * Decimal("1.0003")
                    maximum = int(row["max_buy_shares"])
                    used = maximum * unit
                    self.assertEqual(Decimal(row["mark_usd"]), quote)
                    self.assertEqual(Decimal(row["settled_usd"]), cash)
                    self.assertEqual(Decimal(row["buy_limit_cents"]), cents)
                    self.assertEqual(Decimal(row["unit_with_fee_usd"]), unit)
                    self.assertEqual(Decimal(row["reserve_usd"]), used)
                    self.assertLessEqual(used, cash)
                    self.assertLess(cash, used + unit)
                    self.assertEqual(Decimal(row["free_usd"]), cash - used)
                    self.assertEqual(Decimal(row["shortfall_next_usd"]), used + unit - cash)

    def test_prepared_input_fingerprints_and_dollars(self):
        expected = run.index(run.read_table(ROOT / run.INPUT / "next.csv"), "model", "signal")
        actual = run.index(run.read_table(HERE / "output/intake.csv"), "model", "signal")
        self.assertEqual(set(actual), set(expected))
        for key, row in actual.items():
            self.assertEqual(row["binding"], "OWN")
            self.assertEqual(row["authorization"], "NOT_GRANTED")
            self.assertEqual(row["status"], "PASS")
            for name in ("slot", "previous", "account_sha256", "snapshot_sha256", "queue_sha256",
                         "inventory_sha256", "forecast_sha256", "packet_lock_sha256"):
                self.assertEqual(row[name], expected[key][name], (key, name))


if __name__ == "__main__":
    unittest.main(verbosity=2)
