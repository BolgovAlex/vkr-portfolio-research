"""Проверки границ и отказов на искусственных состояниях и сохраненном январе"""
from dataclasses import replace
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r20.results.sol_1 import run as rules
from research.hq_reviews.r26.results.astra import intake
from research.hq_reviews.r26.results.sol_1.decision import HOLDINGS, MARKS, STATE
from research.hq_reviews.r27.results.sol_1.adapter import PinnedPacket
from research.hq_reviews.r29.results.sol_1.sources import TARGETS, table
from research.hq_reviews.r35.results.sol_1 import feasibility as f, run


EPS = Fraction(1, 1_000_000)
UNIT = Fraction("105.0315")


def make_input(cash, signal=f.JAN, unsettled="500000", rights="500000"):
    execution = {f.JAN: "2020-02-03", f.FEB: "2020-03-02"}[signal]
    slot = dict(slot=f.SLOTS[signal]["H"], model="H", signal=signal, path="nominal", execution=execution,
                authorization=f.AUTHORIZATION)
    positions = [("TEST.A", "0", "1"), ("TEST.B", "0", "1"), ("TEST.EXIT", "5", "0")]
    state = dict(model="H", signal=signal, nav_usd="5000", settled_usd=str(cash),
                 unsettled_usd=unsettled, rights_usd=rights)
    holdings = [dict(model="H", signal=signal, security_id=sid, held_shares=held, mark_usd="100")
                for sid, held, _ in positions]
    marks = [dict(signal=signal, security_id=sid, signal_at_utc=signal + "T23:00:00+00:00",
                  next_session=execution, mark_usd="100", active=active)
             for sid, _, active in positions]
    files = {
        "state.csv": table([state], STATE), "holdings.csv": table(holdings, HOLDINGS),
        "marks.csv": table(marks, MARKS), "forecast.json": b"synthetic forecast",
    }
    hashes = {name: sha256(value).hexdigest() for name, value in files.items()}
    matrices = {"once": b"matrix once", "separate": b"matrix separate"}
    lock = intake.encode(dict(
        model="H", signal=signal, execution=execution, ids=["TEST.A", "TEST.B"], hashes=hashes,
        matrices={mode: {"file_sha256": sha256(raw).hexdigest()} for mode, raw in matrices.items()},
    ))
    inventory = intake.encode(dict(model="H", signal=signal, complete=True, hashes=hashes))
    packet = intake.Packet("H", signal, lock, files, matrices)
    bound = PinnedPacket(packet, inventory, sha256(inventory).hexdigest())
    slot["forecast_sha256"] = hashes["forecast.json"]
    return slot, bound


def january_report(bound, first=3, second=2):
    goals = [dict(model="H", signal=f.JAN, security_id=sid, rule_status="CELL", target_shares=str(q))
             for sid, q in (("TEST.A", first), ("TEST.B", second), ("TEST.EXIT", 0))]
    targets = table(goals, TARGETS)
    return dict(model="H", signal=f.JAN, scope=f.ARCHIVE, authorization=f.AUTHORIZATION, status="PASS",
                packet_lock_sha256=sha256(bound.packet.lock).hexdigest(), targets_sha256=sha256(targets).hexdigest(),
                targets=targets)


def inspect_cash(cash, first=3, second=2, **other):
    slot, bound = make_input(cash, **other)
    report = january_report(bound, first, second)
    return f.inspect(slot, bound, report, lock_sha256=report["packet_lock_sha256"],
                     targets_sha256=report["targets_sha256"])


class CashTests(unittest.TestCase):
    def test_strict_upper_and_inclusive_lower_with_one_micro(self):
        full = 5 * UNIT
        lower, upper = full / 3, full / 2
        expected = (lower, upper)
        self.assertEqual(inspect_cash(2 * UNIT)["status"], "PASS")
        for cash, same in (
            (lower - EPS, False), (lower, True), (lower + EPS, True),
            (upper - EPS, True), (upper, False), (upper + EPS, False),
        ):
            with self.subTest(cash=cash):
                result = inspect_cash(cash)
                calculated = Fraction(result["lower_usd"]), Fraction(result["upper_usd"])
                self.assertEqual(calculated == expected, same)
                self.assertTrue(result["lower_inclusive"])
                self.assertFalse(result["upper_inclusive"])
                self.assertEqual(Fraction(result["required_full_cash_usd"]), full)
                self.assertEqual(Fraction(result["next_increase_usd"]), calculated[1] - cash)
        inside = inspect_cash(2 * UNIT)
        self.assertEqual(inside["lower_security_ids"], ("TEST.A",))
        self.assertEqual(inside["upper_security_ids"], ("TEST.B",))

    def test_full_floor_first_reached_with_all_raw_buys_and_ties(self):
        full = 4 * UNIT
        below = inspect_cash(full - EPS, 2, 2)
        at = inspect_cash(full, 2, 2)
        above = inspect_cash(full + EPS, 2, 2)
        self.assertEqual(Fraction(below["upper_usd"]), full)
        self.assertEqual(below["upper_security_ids"], ("TEST.A", "TEST.B"))
        for result in (at, above):
            self.assertEqual(Fraction(result["lower_usd"]), full)
            self.assertEqual(result["lower_security_ids"], ("TEST.A", "TEST.B"))
            self.assertIsNone(result["upper_usd"])
            self.assertIsNone(result["next_increase_usd"])
            self.assertEqual(Fraction(result["cash_limited_reserve_usd"]), full)

    def test_pinned_archive_order_may_differ_from_holdings(self):
        slot, bound = make_input(500)
        report = january_report(bound, first=2, second=2)
        header, first, second, exit_row = report["targets"].splitlines(keepends=True)
        reordered = header + second + first + exit_row
        pin = sha256(reordered).hexdigest()
        result = f.inspect(slot, bound, dict(report, targets=reordered, targets_sha256=pin),
                           lock_sha256=report["packet_lock_sha256"], targets_sha256=pin)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["lower_security_ids"], ("TEST.B", "TEST.A"))

    def test_empty_buys_and_nonempty_sale(self):
        result = inspect_cash(0, first=0, second=0)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["required_full_cash_usd"], "0")
        self.assertEqual(result["lower_usd"], "0")
        self.assertEqual(result["lower_security_ids"], ())
        self.assertTrue(result["lower_inclusive"])
        self.assertIsNone(result["upper_usd"])
        self.assertIsNone(result["upper_inclusive"])
        self.assertIsNone(result["next_increase_usd"])

    def test_only_settled_funds_costs(self):
        actual = inspect_cash(0)
        dry = inspect_cash(0, unsettled="0", rights="0")
        self.assertEqual(Fraction(actual["cash_limited_reserve_usd"]), 0)
        for field in ("required_full_cash_usd", "lower_usd", "upper_usd", "next_increase_usd"):
            self.assertEqual(actual[field], dry[field])
        self.assertEqual(Fraction(actual["upper_usd"]), 5 * UNIT / 3)
        self.assertEqual(actual["upper_security_ids"], ("TEST.A",))

    def test_unknown_settled_cash_keeps_issuance_stopped(self):
        result = inspect_cash("")
        self.assertEqual((result["status"], result["submission"]), ("UNKNOWN", "STOP"))
        self.assertNotIn("lower_usd", result)

    def test_live_refusal_keeps_status_step_and_reason(self):
        slot, bound = make_input("100", signal=f.FEB)
        lock = sha256(bound.packet.lock).hexdigest()
        for status in ("UNKNOWN", "STOP"):
            report = dict(model="H", signal=f.FEB, scope=f.PREPARATION, authorization=f.AUTHORIZATION,
                          status=status, step="EVIDENCE", reason="искусственный отказ")
            with self.subTest(status=status):
                result = f.inspect(slot, bound, report, lock_sha256=lock, targets_sha256=None)
                self.assertEqual((result["status"], result["step"], result["reason"], result["submission"]),
                                 (status, "EVIDENCE", "искусственный отказ", "STOP"))
                self.assertNotIn("lower_usd", result)
                self.assertNotIn("targets", result)

    def test_independent_inventory_detects_changed_matrix(self):
        slot, bound = make_input("100")
        report = january_report(bound)
        packet = replace(bound.packet, matrices=dict(bound.packet.matrices, once=b"changed matrix"))
        result = f.inspect(slot, replace(bound, packet=packet), report,
                           lock_sha256=report["packet_lock_sha256"], targets_sha256=report["targets_sha256"])
        self.assertEqual((result["status"], result["step"], result["submission"]), ("STOP", "inventory", "STOP"))
        self.assertNotIn("lower_usd", result)


class SavedChecks(unittest.TestCase):
    def test_pins(self):
        run.verify_manifest(ROOT)

    def test_all_january_intervals_against_r20_cash_cut(self):
        result = run.index(run.read_table(HERE / "output/cash_intervals.csv"), "model", "signal")
        self.assertEqual(result.keys(), {(model, f.JAN) for model in "HBM"})
        pilot = ROOT / run.R25_PILOT
        source = run.index(run.read_table(ROOT / run.R32_CASH), "model", "signal")
        positions = run.index(run.read_table(pilot / "prefix/holdings.csv"), "model", "signal", "security_id")
        for key, row in result.items():
            with self.subTest(key=key):
                model, signal = key
                goals = run.read_table(pilot / "decisions" / f"{model}_{signal}" / "targets.csv")
                buys = []
                for goal in goals:
                    sid = goal["security_id"]
                    pos = positions[(*key, sid)]
                    order = rules.raw_order(
                        (*key, sid), (pos["held_shares"], pos["mark_usd"]),
                        (goal["rule_status"], goal["target_shares"]),
                    )
                    if order.shares > 0:
                        buys.append(order)

                def vector(cash):
                    return tuple(record[4] for record in rules.submit_packet(key, buys, cash))

                lower, upper, actual = (Fraction(row[name]) for name in ("lower_usd", "upper_usd", "settled_usd"))
                full = Fraction(row["required_full_cash_usd"])
                observed = vector(actual)
                self.assertLessEqual(lower, actual)
                self.assertLess(actual, upper)
                self.assertEqual((row["lower_inclusive"], row["upper_inclusive"]), ("True", "False"))
                for cash in (lower, lower + EPS, upper - EPS):
                    self.assertEqual(vector(cash), observed)
                for cash in (lower - EPS, upper, upper + EPS):
                    self.assertNotEqual(vector(cash), observed)
                lower_ids = [order.key[-1] for order, before, after in zip(buys, vector(lower - EPS), observed)
                             if before != after]
                upper_ids = [order.key[-1] for order, before, after in zip(buys, observed, vector(upper))
                             if before != after]
                self.assertEqual(row["lower_security_ids"].split("|"), lower_ids)
                self.assertEqual(row["upper_security_ids"].split("|"), upper_ids)
                self.assertEqual(Fraction(row["next_increase_usd"]), upper - actual)
                self.assertEqual(full, Fraction(source[key]["reserve_before_usd"]))
                self.assertEqual(vector(full), tuple(order.shares for order in buys))
                self.assertNotEqual(vector(full - EPS), vector(full))

    def test_refusals_and_zero_budget(self):
        refusals = run.read_table(HERE / "output/refusals.csv")
        february = {row["model"]: row for row in refusals if row["fixture"] == "PREPARED_INPUT"}
        self.assertEqual(set(february), set("HBM"))
        self.assertEqual(len(refusals), 14)
        for row in february.values():
            self.assertEqual((row["status"], row["step"], row["scope"]), ("UNKNOWN", "evidence", f.PREPARATION))
        for row in refusals:
            self.assertEqual((row["authorization"], row["submission"]), (f.AUTHORIZATION, "STOP"))
        report = json.loads((HERE / "output/report.json").read_bytes())
        self.assertEqual((report["new_searches"], report["new_trades"], report["annual"]), (0, 0, "NOT_RUN"))
        self.assertEqual(report["source_limits"]["FE_queue"], "STOP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
