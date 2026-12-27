"""Авторские проверки без расчета контрольных счетов на исходной ленте"""

from collections import defaultdict
from copy import deepcopy
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
from examples import example_rows, fixture, rights_request, validate_controls
from run import read_rows, verify_inputs
from study import PLAN, Claim, analyze, package_paths, read_claims


ROOT = adapter.HQ.parents[1]


class BindingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.example, cls.manifest = fixture()
        cls.day = min(cls.example.cases)
        cls.signal = cls.example.cases[cls.day]["signal"]

    def new_source(self):
        actions, _, pair = self.example.inputs(self.signal, self.day)
        return actions, pair

    def prepare_fixture(self, data, pair, quantity=7, manifest=None):
        return adapter._prepare(data, pair, quantity, self.manifest if manifest is None else manifest,
                                "SYNTHETIC_ONLY")

    def test_six_sealed_views_without_positions(self):
        verify_inputs(ROOT)
        rows = validate_controls(ROOT, adapter._manifest())
        self.assertEqual(len(rows), 6)
        self.assertEqual({r["path"] for r in rows}, {"nominal", "zero"})
        for nominal, zero in zip(rows[:3], rows[3:]):
            self.assertEqual({k: v for k, v in nominal.items() if k != "path"},
                             {k: v for k, v in zero.items() if k != "path"})
            self.assertEqual(nominal["validation_status"], "OK")
            self.assertEqual(nominal["source_event_status"], "STOP")
            self.assertEqual(nominal["planned_amount_usd"], "")
            self.assertEqual(nominal["actual_spendability"], "UNKNOWN")

    def test_manifest_required_with_pinned_hash(self):
        data, pair = self.new_source()
        with TemporaryDirectory() as name:
            root = Path(name)
            target = root / adapter.MANIFEST_PATH
            target.parent.mkdir(parents=True)
            with patch.object(adapter, "HQ", target.parent.parent):
                self.assertEqual(adapter.validate(data, pair)["status"], "UNKNOWN")
                target.write_text("{}", encoding="utf-8")
                self.assertEqual(adapter.validate(data, pair)["issues"][0]["reason"], "PINNED_MANIFEST_MISMATCH")

    def test_positive_and_zero_are_pure_and_preserve_contract(self):
        data, pair = self.new_source()
        source = deepcopy((data, pair))
        sid = pair["security_id"]
        changed = self.prepare_fixture(data, pair)
        self.assertEqual(changed, dict(status="OK", date=self.day, security_id=sid, quantity=7, applied=True,
                                       data=dict(data, events=[dict(pair["original"]["event"], **pair["changes"]["event"])])))
        zero = self.prepare_fixture(data, pair, 0)
        self.assertEqual(zero, dict(status="OK", date=self.day, security_id=sid, quantity=0, applied=False, data=data))
        zero["data"]["coverage"][0].clear()
        self.assertEqual((data, pair), source)
        for invalid in (-1, 7.0, True, "7"):
            with self.subTest(quantity=invalid):
                self.assertEqual(self.prepare_fixture(data, pair, invalid)["status"], "STOP")

    def test_missing_source_fields_and_rows_are_unknown(self):
        data, pair = self.new_source()
        for changed in (dict(data, events=[]), dict(data, coverage=data["coverage"][1:]),
                        {k: v for k, v in data.items() if k != "events"}):
            with self.subTest(keys=changed.keys()):
                answer = self.prepare_fixture(changed, pair)
                self.assertEqual(answer["status"], "UNKNOWN")
                self.assertIn("key", answer["issues"][0])
        original_missing_field = deepcopy(data)
        del original_missing_field["events"][0]["cash_per_share_usd"]
        self.assertEqual(self.prepare_fixture(original_missing_field, pair)["status"], "UNKNOWN")

    def test_duplicates_unrelated_changes_and_list_reordering_are_stops(self):
        data, pair = self.new_source()
        duplicate = dict(data, events=data["events"] * 2)
        self.assertEqual(self.prepare_fixture(duplicate, pair)["status"], "STOP")
        unrelated = deepcopy(data)
        row = next(r for r in unrelated["coverage"] if r["security_id"] != pair["security_id"])
        row["another_version"] = "event"
        for changed in (unrelated, dict(data, universe=list(reversed(data["universe"])))):
            self.assertEqual(self.prepare_fixture(changed, pair)["issues"][0]["reason"], "ACTION_SLICE_MISMATCH")

    def test_second_reported_event_is_preserved_and_bound(self):
        data, pair = self.new_source()
        other = next(r for r in data["coverage"] if r["security_id"] != pair["security_id"])
        other.update(event_rows="1", source_observation="REPORTED")
        extra = dict(pair["original"]["event"], security_id=other["security_id"], cash_failure="False",
                     cash_per_share_usd="0.25", scheduled_date="2020-01-16", usability="CONDITIONAL")
        data["events"].insert(0, extra)
        seal = deepcopy(self.manifest)
        seal["sessions"][self.day]["actions"] = adapter.previous.digest(data)
        good = self.prepare_fixture(data, pair, manifest=seal)
        self.assertEqual(good["status"], "OK")
        self.assertEqual(good["data"]["events"][0], extra)
        self.assertIsNot(good["data"]["events"][0], extra)
        changed = deepcopy(data)
        changed["events"][0]["cash_per_share_usd"] = "0.50"
        self.assertEqual(self.prepare_fixture(changed, pair, manifest=seal)["status"], "STOP")
        missing = dict(data, events=data["events"][1:])
        self.assertEqual(self.prepare_fixture(missing, pair, manifest=seal)["status"], "UNKNOWN")

    def test_pair_edits_and_execution_day_are_refused(self):
        data, pair = self.new_source()
        for side in ("event", "close"):
            changed = deepcopy(pair)
            changed["changes"][side]["unauthorized_version"] = "changed"
            self.assertEqual(self.prepare_fixture(data, changed)["issues"][0]["reason"], "PAIR_OR_CHANGES_MISMATCH")
        wrong_date = dict(pair, date=self.example.days[-1])
        self.assertEqual(self.prepare_fixture(data, wrong_date)["issues"][0]["reason"], "DAY_OUTSIDE_SIGNAL")
        invalid_seal = deepcopy(self.manifest)
        for day in list(invalid_seal["sessions"]):
            if invalid_seal["sessions"][day]["signal"] == self.signal and day < self.day:
                del invalid_seal["sessions"][day]
        choice = self.prepare_fixture(data, pair, manifest=invalid_seal)
        self.assertEqual(choice["issues"][0]["reason"], "PAIR_ON_EXECUTION_DAY")
        self.assertEqual(adapter.validate(data, pair)["issues"][0]["reason"], "PAIR_SCOPE_OUTSIDE_SOURCE")

    def test_unresolved_synthetic_event_with_positive_position_is_stop(self):
        data, pair = self.new_source()
        result = adapter.process(rights_request(self.example, self.day, stock={pair["security_id"]: 7}, data=data))
        self.assertEqual(result["status"], "STOP")

    def test_after_sale_zero_and_beyond_calendar(self):
        start, after, paid, zero, late, end = example_rows()
        self.assertEqual((start["earned_micro"], start["remaining_micro"], start["applied"]), (2_450_000, 2_450_000, True))
        self.assertEqual((after["quantity_before"], after["paid_micro"], after["remaining_micro"]), (0, 0, 2_450_000))
        self.assertEqual((paid["quantity_before"], paid["paid_micro"], paid["remaining_micro"]), (0, 2_450_000, 0))
        self.assertEqual((zero["applied"], zero["earned_micro"], zero["remaining_micro"]), (False, 0, 0))
        self.assertEqual((late["earned_micro"], end["paid_micro"], end["remaining_micro"]), (1_260_000, 0, 1_260_000))
        self.assertTrue(all(r["actual_spendability"] == "UNKNOWN" for r in (start, after, paid, zero, late, end)))


class DelayTests(unittest.TestCase):
    def test_model_close_is_inclusive_and_zero_margin_is_feasible(self):
        batch = dict(model="B", signal="s1", execution="s2", reserve_micro="85")
        account = dict(cash_micro="100", rights_micro="50", nav_micro="150", stock_micro="0", pending_micro="0")
        receipts = [Claim("B", "s0", "A", "s1", 15, 1, "s1", PLAN),
                    Claim("B", "s0", "B", "s0", 8, 1, "s0", "OTHER"),
                    Claim("B", "s0", "C", "s2", 1000, 1, "s2", "OTHER"),
                    Claim("B", "s1", "D", "s3", 50, 1, None, PLAN)]
        rows, summary, moves = package_paths(batch, account, receipts, {"s0": 0, "s1": 1, "s2": 2}, 2)
        self.assertEqual([r["margin_micro"] for r in rows], [15, 0, -8])
        self.assertEqual([r["rights_after_delay_micro"] for r in rows], [50, 65, 73])
        self.assertEqual([r["reserve_status"] for r in rows], ["OK", "OK", "STOP"])
        self.assertEqual((summary["last_ok_lag"], summary["first_short_lag"]), (1, 2))
        self.assertEqual([r["security_id"] for r in moves if r["enters_at_crossing"]], ["B"])

    def test_entitlement_key_uses_origin_and_survives_disposal(self):
        days = ["2020-01-02", "2020-01-03"]
        origin, paid = days
        earned = dict(model="B", date=origin, origin=origin, security_id="SYN.099", planned=paid,
                      kind="earned", prior="1", amount_micro="17")
        receipt = dict(earned, date=paid, kind="paid", prior="0")
        claim, = read_claims([earned, receipt], days, {})
        self.assertEqual((claim.quantity, claim.paid, claim.amount), (1, paid, 17))
        for rows in ([earned, earned, receipt], [receipt], [earned, dict(receipt, amount_micro="16")]):
            with self.assertRaises(ValueError):
                read_claims(rows, days, {})

    def test_full_archive_by_direct_cutoff_and_exact_witnesses(self):
        files = ROOT / "research/hq_reviews/r68/shared"
        accounts, batches, dividends, lots = (read_rows(files / f"{name}.csv") for name in
                                             ("accounts", "batches", "dividends", "lots"))
        manifest = adapter._manifest()
        rows, thresholds, changes, events, summary = analyze(accounts, batches, dividends, lots, manifest)
        self.assertEqual(len(rows), 36 * 253)
        self.assertEqual(sum(r["first_short_lag"] is not None for r in thresholds), 8)
        self.assertTrue(all(r["first_short_plan_only_lag"] is None for r in thresholds))
        self.assertEqual([(r["model"], r["last_ok_lag"], r["first_short_lag"]) for r in summary["books"]],
                         [("H", 75, 76), ("B", 19, 20), ("M", 91, 92)])
        self.assertEqual({(r["model"], r["signal"], r["first_short_lag"]) for r in thresholds
                          if r["first_short_lag"] is not None},
                         {("H", "2020-06-30", 85), ("B", "2020-06-30", 92), ("M", "2020-06-30", 92),
                          ("H", "2020-09-30", 76), ("B", "2020-09-30", 82), ("M", "2020-09-30", 106),
                          ("B", "2020-10-30", 104), ("B", "2020-11-30", 20)})
        self.assertEqual(len(events), 9)
        self.assertEqual(sum(r["model_status"] == "NO_POSITION" for r in events), 3)
        pos = {d: i for i, d in enumerate(["2019-12-31", *sorted(manifest["sessions"])])}
        scenario_keys = {(d, p["security_id"]) for d, p in manifest["cases"].items()}
        receipts = defaultdict(list)
        for entry in dividends:
            if entry["kind"] == "paid":
                scenario = (entry["origin"], entry["security_id"]) in scenario_keys
                receipts[entry["model"]].append((pos[entry["date"]], int(entry["amount_micro"]), scenario))
        for row in rows:
            lag, t = row["lag_sessions"], pos[row["signal"]]
            other, plan = 0, 0
            for p, amount, scenario in receipts[row["model"]]:
                if p <= t < p + lag:
                    if scenario:
                        plan += amount
                    else:
                        other += amount
            self.assertEqual((row["withheld_plan_close_3_micro"], row["withheld_other_micro"]), (plan, other))
        witness = [r for r in changes if r["signal"] == "2020-11-30" and r["enters_at_crossing"]]
        self.assertEqual([(r["security_id"], r["amount_micro"]) for r in witness],
                         [("CUSIP.00206R102", 108_160_000), ("CUSIP.92343V104", 111_067_500)])
        signal = next(r for r in thresholds if r["model"] == "B" and r["signal"] == "2020-11-30")
        self.assertEqual((signal["last_ok_margin_micro"], signal["first_short_margin_micro"],
                          signal["first_short_other_only_lag"]), (217_966_492, -1_261_008, 43))


if __name__ == "__main__":
    unittest.main()
