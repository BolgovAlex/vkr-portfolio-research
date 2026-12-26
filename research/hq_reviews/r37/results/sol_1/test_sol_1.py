"""Проверка полномочий, чистого расчета и границы количества добавок"""
from dataclasses import replace
from fractions import Fraction
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r20.results.sol_1.run import ContractError
from research.hq_reviews.r26.results.astra.intake import Packet
from research.hq_reviews.r29.results.sol_1.sources import Refusal, TARGETS, rows, table
from research.hq_reviews.r35.results.sol_1 import feasibility as f
from research.hq_reviews.r35.results.sol_1.test_sol_1 import january_report, make_input
from research.hq_reviews.r37.results.sol_1 import allocation as a, run


class AllocationTests(unittest.TestCase):
    def test_pure_conversion_of_unseen_goals_at_another_signal(self):
        _, bound = make_input("400")
        packet = bound.packet
        assert isinstance(packet, Packet)
        report = january_report(bound, first=7, second=11)
        raw = report["targets"]
        assert isinstance(raw, bytes)
        date = "2020-02-14"
        old, new = f.JAN.encode(), date.encode()
        inputs = replace(packet, signal=date, files={name: data.replace(old, new) for name, data in packet.files.items()})
        with patch("builtins.open", side_effect=AssertionError("чтение файла")), \
                patch.object(Path, "open", side_effect=AssertionError("чтение пути")):
            result = a.calculate(inputs, ["TEST.A", "TEST.B"], raw.replace(old, new))
        self.assertEqual([row["raw_signed"] for row in result["rows"]], [7, 11, -5])
        self.assertEqual([row["cash_limited_signed"] for row in result["rows"]], [1, 2, -5])
        self.assertEqual(Fraction(result["discarded_buy_usd"]), Fraction(result["unused_usd"]))

    def test_repinning_goals_inside_report_cannot_replace_external_pin(self):
        slot, bound = make_input("400")
        report = january_report(bound)
        raw = report["targets"]
        assert isinstance(raw, bytes)
        header, first, second, last = raw.splitlines(keepends=True)
        changed = header + second + first + last
        own = dict(report, targets=changed, targets_sha256=run.digest(changed))
        accepted = a.analyze(slot, bound, report, lock_sha256=report["packet_lock_sha256"],
                             targets_sha256=report["targets_sha256"])
        bad = a.analyze(slot, bound, own, lock_sha256=report["packet_lock_sha256"],
                        targets_sha256=report["targets_sha256"])
        missing = a.analyze(slot, bound, report, lock_sha256=report["packet_lock_sha256"], targets_sha256=None)
        self.assertEqual(accepted["status"], "PASS")
        self.assertEqual([row["security_id"] for row in accepted["rows"]], ["TEST.A", "TEST.B", "TEST.EXIT"])
        self.assertEqual((bad["status"], bad["submission"], bad["step"]), ("STOP", "STOP", "targets"))
        self.assertEqual((missing["status"], missing["submission"]), ("UNKNOWN", "STOP"))
        self.assertNotIn("rows", bad)
        self.assertNotIn("rows", missing)

    def test_complete_ordered_cover_hold_cell_and_exit(self):
        slot, bound = make_input("400")
        report = january_report(bound)
        original = rows(report["targets"], TARGETS)
        outside = dict(original[0], security_id="TEST.OUTSIDE")
        cases = (
            ("missing", original[1:], "UNKNOWN"),
            ("reordered_and_repinned", [original[1], original[0], original[2]], "STOP"),
            ("duplicate", [*original, original[0]], "STOP"),
            ("outside", [*original, outside], "STOP"),
            ("wrong_hold", [dict(original[0], rule_status="HOLD"), *original[1:]], "STOP"),
            ("short_cell", [dict(original[0], target_shares="-1"), *original[1:]], "STOP"),
            ("unproved_cell", [dict(original[0], rule_status="UNKNOWN", target_shares=""), *original[1:]], "UNKNOWN"),
            ("exit_remainder", [*original[:-1], dict(original[-1], target_shares="1")], "STOP"),
        )
        for name, targets, status in cases:
            with self.subTest(case=name):
                raw = table(targets, TARGETS)
                pin = run.digest(raw)
                result = a.analyze(slot, bound, dict(report, targets=raw, targets_sha256=pin),
                                   lock_sha256=report["packet_lock_sha256"], targets_sha256=pin)
                self.assertEqual((result["status"], result["step"], result["submission"]), (status, "targets", "STOP"))
                self.assertNotIn("rows", result)

    def test_exit_order_differs_between_markowitz_and_kelly(self):
        _, bound = make_input("400")
        raw = january_report(bound)["targets"]
        for model in ("H", "B", "M"):
            def adapt(data):
                return data.replace(b"TEST.EXIT", b"TEST.0").replace(b"H,", model.encode() + b",")
            packet = replace(bound.packet, model=model, files={k: adapt(v) for k, v in bound.packet.files.items()})
            goals = rows(adapt(raw), TARGETS)
            by_id = sorted(goals, key=lambda row: row["security_id"])
            good, bad = (by_id, goals) if model == "M" else (goals, by_id)
            active = ["TEST.A", "TEST.B"]
            with self.subTest(model=model):
                result = a.calculate(packet, active, table(good, TARGETS))
                self.assertEqual([r["security_id"] for r in result["rows"]], [r["security_id"] for r in good])
                with self.assertRaisesRegex(Refusal, "порядок целей"):
                    a.calculate(packet, active, table(bad, TARGETS))

    def test_existing_short_position_stops_conversion(self):
        _, bound = make_input("400")
        packet = bound.packet
        assert isinstance(packet, Packet)
        files = dict(packet.files)
        files["holdings.csv"] = files["holdings.csv"].replace(b",TEST.A,0,", b",TEST.A,-1,")
        with self.assertRaises(ContractError):
            a.calculate(replace(packet, files=files), ["TEST.A", "TEST.B"], january_report(bound)["targets"])

    def test_prepared_report_cannot_issue_quantities(self):
        slot, bound = make_input("400", signal=f.FEB)
        packet = bound.packet
        assert isinstance(packet, Packet)
        lock = run.digest(packet.lock)
        base = dict(model="H", signal=f.FEB, scope=f.PREPARATION, authorization=f.AUTHORIZATION)
        for status, step in (("UNKNOWN", "EVIDENCE"), ("STOP", "BINDING")):
            response = dict(base, status=status, step=step, reason="искусственный отказ")
            result = a.analyze(slot, bound, response, lock_sha256=lock, targets_sha256=None)
            self.assertEqual((result["status"], result["step"], result["submission"]), (status, step, "STOP"))
            self.assertFalse({"rows", "additions", "targets"} & result.keys())
        wrong = a.analyze(slot, bound, dict(base, status="PASS"), lock_sha256=lock, targets_sha256=None)
        self.assertEqual((wrong["status"], wrong["submission"]), ("STOP", "STOP"))
        self.assertNotIn("rows", wrong)

    def test_cheapest_and_dearest_affordable_sets_and_next_size(self):
        units = {sid: Fraction(price) for sid, price in (("A", 2), ("B", 3), ("C", 4), ("D", 5))}
        result = a.addition_bounds(units, Fraction(8))
        self.assertEqual(result["max_additions"], 2)
        self.assertEqual(result["cheapest_ids"], ("A", "B"))
        self.assertEqual(result["cheapest_usd"], "5")
        self.assertEqual(result["dearest_ids"], ("B", "D"))
        self.assertEqual(result["dearest_usd"], "8")
        self.assertEqual(result["next_size_min_usd"], "9")
        self.assertEqual(a.addition_bounds(units, Fraction(9))["max_additions"], 3)
        self.assertEqual(a.addition_bounds(units, Fraction(0))["next_size_min_usd"], "2")
        all_fit = a.addition_bounds(units, Fraction(14))
        self.assertEqual((all_fit["max_additions"], all_fit["next_size_min_usd"]), (4, None))

    def test_no_missing_purchase_keeps_surplus_unassigned(self):
        slot, bound = make_input("100")
        packet = bound.packet
        assert isinstance(packet, Packet)
        report = january_report(bound, first=0, second=0)
        result = a.calculate(packet, ["TEST.A", "TEST.B"], report["targets"])
        self.assertEqual((result["scale"], result["surplus_usd"], result["unused_usd"]), ("1", "100", "100"))
        self.assertEqual((result["additions"]["eligible"], result["additions"]["max_additions"]), (0, 0))
        self.assertIsNone(result["additions"]["next_size_min_usd"])


class PublishedChecks(unittest.TestCase):
    def test_pins(self):
        run.verify_manifest(ROOT)

    def test_archived_subset_limits_by_independent_bit_masks(self):
        output = HERE / "output"
        diagnostics = run.read_table(output / "breakdown.csv")
        self.assertEqual(diagnostics, run.read_table(ROOT / run.R36_OUT / "breakdown.csv"))
        rounding = run.index(run.read_table(ROOT / run.ROUNDING), "model", "signal")
        for book in run.read_table(output / "additions.csv"):
            key = book["model"], book["signal"]
            units = {row["security_id"]: Fraction(row["unit_with_fee_usd"]) for row in diagnostics
                     if (row["model"], row["signal"]) == key and int(row["missing_buy_shares"] or 0) > 0}
            budget = Fraction(book["budget_usd"])
            with self.subTest(key=key):
                entries = list(units.values())
                self.assertEqual(len(entries), 7)
                totals = [
                    (mask.bit_count(), sum((cost for bit, cost in enumerate(entries) if mask & (1 << bit)), Fraction()))
                    for mask in range(1 << len(entries))
                ]
                size = max(k for k, cost in totals if cost <= budget)
                affordable = [cost for k, cost in totals if k == size and cost <= budget]
                self.assertEqual(int(book["max_additions"]), size)
                self.assertEqual(Fraction(book["cheapest_usd"]), min(affordable))
                self.assertEqual(Fraction(book["dearest_usd"]), max(affordable))
                self.assertEqual(Fraction(book["next_size_min_usd"]), min(cost for k, cost in totals if k == size + 1))
                self.assertEqual(Fraction(book["all_units_usd"]), Fraction(rounding[key]["all_seven_usd"]))
                for side in ("cheapest", "dearest"):
                    issues = book[f"{side}_ids"].split("|")
                    self.assertEqual(len(set(issues)), size)
                    self.assertEqual(sum((units[sid] for sid in issues), Fraction()), Fraction(book[f"{side}_usd"]))

    def test_no_february_issuance_and_preserved_source_limits(self):
        output = HERE / "output"
        result = json.loads((output / "report.json").read_bytes())
        prior = json.loads((ROOT / run.R36_OUT / "report.json").read_bytes())
        self.assertEqual(result["source_limits"], prior["source_limits"])
        self.assertEqual((result["new_searches"], result["new_trades"], result["annual"]), (0, 0, "NOT_RUN"))
        self.assertEqual(result["february"]["quantities_issued"], 0)
        reference = run.index(run.read_table(ROOT / run.R36 / "inputs/february.csv"), "model", "signal", "input_case")
        actual = run.index((row for row in run.read_table(output / "refusals.csv") if row["signal"] == f.FEB),
                           "model", "signal", "case")
        self.assertEqual(reference.keys(), actual.keys())
        for key, row in actual.items():
            src = reference[key]
            self.assertEqual((row["status"], row["step"], row["submission"], row["authorization"]), (
                src["consumer"], src["step"], src["submission"], src["authorization"],
            ))


if __name__ == "__main__":
    unittest.main(verbosity=2)
