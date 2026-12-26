"""Проверка кассы, условных продаж и точных порогов"""
from dataclasses import replace
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys
import unittest


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r26.results.astra.intake import Packet
from research.hq_reviews.r26.results.sol_1.decision import HOLDINGS, MARKS, STATE
from research.hq_reviews.r26.results.sol_2.month_ledger import text
from research.hq_reviews.r29.results.sol_1.sources import Refusal, TARGETS, rows, table
from research.hq_reviews.r35.results.sol_1.test_sol_1 import january_report, make_input
from research.hq_reviews.r37.results.sol_2.process_call import PreparedCall
from research.hq_reviews.r38.results.sol_1 import exit_margins, run
from research.hq_reviews.r38.results.sol_1.funds import diagnose


def funds_input(cash):
    slot, bound = make_input(cash)
    packet = bound.packet
    assert isinstance(packet, Packet)
    hashes = {name: run.digest(raw) for name, raw in packet.files.items()}
    job = dict(model=slot["model"], signal=slot["signal"], slot=slot["slot"],
               packet_lock_sha256=run.digest(packet.lock))
    manifest = {f"input/{name}": (len(raw), hashes[name]) for name, raw in packet.files.items()}
    call = PreparedCall(slot, bound, job, Path("synthetic"), dict(input_sha256=hashes), manifest, b"")
    report = january_report(bound)
    return call, report["targets"], job["packet_lock_sha256"], report["targets_sha256"]


def market_packet(active_values):
    model, signal = "H", "2020-02-14"
    active_positions = [(f"TEST.{i}", 1, Fraction(value), "1") for i, value in enumerate(active_values)]
    positions = [*active_positions, ("TEST.ZERO", 0, Fraction(1), "1"), ("TEST.EXIT", 1, Fraction(10), "0")]
    cash = 1000 - 2 - 3 - sum(qty * mark for _, qty, mark, _ in positions)
    state = dict(model=model, signal=signal, nav_usd="1000", settled_usd=text(cash), unsettled_usd="2", rights_usd="3")
    holdings = [dict(model=model, signal=signal, security_id=sid, held_shares=str(qty), mark_usd=text(mark))
                for sid, qty, mark, _ in positions]
    marks = [dict(signal=signal, security_id=sid, active=active, signal_at_utc=signal + "T23:00:00+00:00",
                  next_session="2020-02-18", mark_usd=text(mark)) for sid, _, mark, active in positions]
    files = {"state.csv": table([state], STATE), "holdings.csv": table(holdings, HOLDINGS),
             "marks.csv": table(marks, MARKS)}
    limits = [dict(model=model, signal=signal, security_id="TEST.EXIT", authorization="NOT_GRANTED",
                   shares="1", mark_usd="10", sell_limit_cents="950")]
    return Packet(model, signal, b"", files, {}), [sid for sid, _, _, active in positions if active == "1"], limits


class FundsTests(unittest.TestCase):
    def test_only_settled_cash_is_available(self):
        call, raw, lock, targets = funds_input("0")
        result = diagnose(call, raw, lock_sha256=lock, targets_sha256=targets)
        self.assertEqual((result["status"], result["submission"], result["reserve_usd"]), ("PASS", "STOP", "0"))
        self.assertEqual([row["cash_limited_signed"] for row in result["rows"]], [0, 0, -5])

    def test_independent_locks_and_missing_answer(self):
        call, raw, lock, targets = funds_input("210.063")
        for table_bytes, lock_sha, table_sha, status in (
            (None, lock, None, "UNKNOWN"), (raw, "0" * 64, targets, "STOP"),
            (raw, lock, "0" * 64, "STOP"),
        ):
            with self.subTest(status=status, lock_sha=lock_sha):
                with self.assertRaises(Refusal) as failure:
                    diagnose(call, table_bytes, lock_sha256=lock_sha, targets_sha256=table_sha)
                self.assertEqual(failure.exception.status, status)

    def test_workspace_state_hash_is_checked_even_with_matching_packet_lock(self):
        call, raw, lock, targets = funds_input("210.063")
        files = dict(call.files)
        size, _ = files["input/state.csv"]
        files["input/state.csv"] = (size, "0" * 64)
        with self.assertRaisesRegex(Refusal, "рабочей папки") as failure:
            diagnose(replace(call, files=files), raw, lock_sha256=lock, targets_sha256=targets)
        self.assertEqual(failure.exception.status, "STOP")

    def test_canonical_order_hold_exit_and_missing_quantity(self):
        call, raw, lock, _ = funds_input("210.063")
        first, second, exit_row = rows(raw, TARGETS)
        cases = (
            ([second, first, exit_row], "STOP"),
            ([dict(first, rule_status="HOLD"), second, exit_row], "STOP"),
            ([first, second, dict(exit_row, target_shares="1")], "STOP"),
            ([dict(first, rule_status="UNKNOWN", target_shares=""), second, exit_row], "UNKNOWN"),
        )
        for records, status in cases:
            with self.subTest(status=status, keys=[row["security_id"] for row in records]):
                altered = table(records, TARGETS)
                with self.assertRaises(ValueError) as failure:
                    diagnose(call, altered, lock_sha256=lock, targets_sha256=run.digest(altered))
                self.assertEqual(getattr(failure.exception, "status", "STOP"), status)


class MarginTests(unittest.TestCase):
    def test_sale_receivable_retains_cash_and_reconciles_nav(self):
        packet, ids, limits = market_packet(["99.99"])
        scenarios, issues, thresholds = exit_margins.assess(packet, ids, limits)
        before, marks, low = scenarios
        self.assertEqual([row["nav_usd"] for row in scenarios], list(map(Fraction, ("1000", "999.997", "999.49715"))))
        self.assertEqual([row["settled_usd"] for row in scenarios], [Fraction("885.01")] * 3)
        self.assertEqual([row["rights_usd"] for row in scenarios], [3, 3, 3])
        self.assertEqual((before["unsettled_usd"], marks["unsettled_usd"], low["unsettled_usd"]),
                         (2, Fraction("11.997"), Fraction("11.49715")))
        issue = run.index(issues, "case", "security_id")
        self.assertEqual([issue[case, "TEST.EXIT"]["shares"] for case in ("BEFORE", "AT_MARK", "AT_LIMIT")], [1, 0, 0])
        self.assertEqual(issue["AT_LIMIT", "TEST.0"]["value_usd"], Fraction("99.99"))
        self.assertEqual(issue["AT_LIMIT", "TEST.0"]["slack_10_usd"], Fraction("-0.040285"))
        bounds = run.index(thresholds, "security_id")
        threshold = bounds["TEST.0",]
        self.assertTrue(threshold["reachable"])
        self.assertEqual(threshold["loss_at_equality_usd"], Fraction("0.1"))
        self.assertEqual(threshold["additional_loss_vs_mark_sale_usd"], Fraction("0.097"))
        self.assertEqual(bounds["TEST.ZERO",]["status"], "ZERO_EXPOSURE")
        self.assertIsNone(bounds["TEST.ZERO",]["loss_at_equality_usd"])

    def test_both_interval_endpoints_are_inclusive(self):
        for values, issue, endpoint in (
            (["99.9997"] * 8, "", "interval_low_loss_usd"),
            (["99.949715"], "TEST.0", "interval_high_loss_usd"),
        ):
            with self.subTest(endpoint=endpoint):
                _, _, bounds = exit_margins.assess(*market_packet(values))
                chosen = run.index(bounds, "security_id")[issue,]
                self.assertEqual(chosen["loss_at_equality_usd"], chosen[endpoint])
                self.assertTrue(chosen["reachable"])

    def test_missing_position_and_limit_are_unknown(self):
        packet, ids, limits = market_packet(["99.99"])
        files = dict(packet.files)
        files["holdings.csv"] = b"".join(row for row in files["holdings.csv"].splitlines(keepends=True)
                                        if b"TEST.ZERO" not in row)
        for data, source in ((replace(packet, files=files), limits), (packet, [])):
            with self.assertRaises(Refusal) as failure:
                exit_margins.assess(data, ids, source)
            self.assertEqual(failure.exception.status, "UNKNOWN")


class SavedChecks(unittest.TestCase):
    def test_pins(self):
        run.verify_manifest(ROOT)

    def test_all_books_balance_and_thresholds(self):
        output = HERE / "output"
        scenarios = run.index(run.read_table(output / "scenarios.csv"), "model", "case")
        issues = run.index(run.read_table(output / "issues.csv"), "model", "case", "security_id")
        thresholds = run.read_table(output / "thresholds.csv")
        limits = run.read_table(ROOT / run.LIMITS)
        self.assertEqual((len(scenarios), len(issues), len(thresholds)), (9, 177, 62))
        for model in "HBM":
            source = ROOT / run.HQ / f"r34/inputs/{model}.account.json"
            account = json.loads(source.read_bytes())
            before = scenarios[model, "BEFORE"]
            settled = Fraction(account["cash"])
            rights = sum(Fraction(item["amount"]) for item in account["rights"])
            old_pending = sum(Fraction(item["net"]) for item in account["queue"])
            expected_positions = dict(account["positions"])
            self.assertEqual({sid: int(row["shares"]) for (book, case, sid), row in issues.items()
                              if book == model and case == "BEFORE" and int(row["shares"])}, expected_positions)
            given = [row for row in limits if row["model"] == model]
            sold_marks = sum(int(row["shares"]) * Decimal(row["mark_usd"]) for row in given)
            sold_limits = sum(int(row["shares"]) * Decimal(row["sell_limit_cents"]) / 100 for row in given)
            for case, gross in (("BEFORE", Decimal(0)), ("AT_MARK", sold_marks), ("AT_LIMIT", sold_limits)):
                with self.subTest(model=model, case=case):
                    row = scenarios[model, case]
                    nav = Fraction(row["nav_usd"])
                    eq = Fraction(row["equity_usd"])
                    net = Fraction(gross * Decimal("0.9997"))
                    self.assertEqual(Fraction(row["settled_usd"]), settled)
                    self.assertEqual(Fraction(row["rights_usd"]), rights)
                    self.assertEqual(Fraction(row["exit_receivable_usd"]), net)
                    self.assertEqual(Fraction(row["unsettled_usd"]), old_pending + net)
                    self.assertEqual(nav, eq + settled + old_pending + net + rights)
                    self.assertEqual(Fraction(row["equity_weight"]), eq / nav)
                    self.assertEqual(Fraction(row["slack_80_usd"]), Fraction("0.8") * nav - eq)
                    for (book, period, sid), record in issues.items():
                        if (book, period) != (model, case):
                            continue
                        opening = issues[model, "BEFORE", sid]
                        shares = ("0" if opening["active"] == "False" else opening["shares"]) if case != "BEFORE" else opening["shares"]
                        self.assertEqual(record["shares"], shares)
                        value = int(shares) * Fraction(opening["mark_usd"])
                        self.assertEqual(Fraction(record["slack_10_usd"]), Fraction("0.1") * nav - value)
            for item in (row for row in thresholds if row["model"] == model):
                exposure = Fraction(item["exposure_usd"])
                if not exposure:
                    self.assertEqual((item["status"], item["loss_at_equality_usd"]), ("ZERO_EXPOSURE", ""))
                    continue
                required = Fraction(before["nav_usd"]) - exposure / Fraction(item["cap"])
                self.assertEqual(Fraction(item["loss_at_equality_usd"]), required)
                low, high = (Fraction(scenarios[model, case]["loss_usd"]) for case in ("AT_MARK", "AT_LIMIT"))
                self.assertEqual(item["reachable"], str(low <= required <= high))
                self.assertEqual(Fraction(item["additional_loss_vs_mark_sale_usd"]), required - low)

    def test_no_february_issuance_and_preserved_source_limits(self):
        output = HERE / "output"
        result = json.loads((output / "report.json").read_bytes())
        prior = json.loads((ROOT / run.R37 / "report.json").read_bytes())
        self.assertEqual(result["source_limits"], prior["source_limits"])
        self.assertEqual((result["new_searches"], result["new_trades"], result["annual"]), (0, 0, "NOT_RUN"))
        self.assertEqual(result["february"]["quantities_issued"], 0)
        cases = run.index(run.read_table(output / "refusals.csv"), "model", "case")
        self.assertEqual(len(cases), 6)
        for model in "HBM":
            self.assertEqual(cases[model, "MISSING"]["status"], "UNKNOWN")
            self.assertEqual(cases[model, "FOREIGN_JANUARY"]["status"], "STOP")


if __name__ == "__main__":
    unittest.main(verbosity=2)
