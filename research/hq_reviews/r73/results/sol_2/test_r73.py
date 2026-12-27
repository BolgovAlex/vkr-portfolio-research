import csv
import importlib.util
import json
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import experiment as e
import run


ROOT = Path(__file__).resolve().parents[5]


def buy(bp=10, **changes):
    return {"op": "settle", "bp": bp, "sent": 10, "filled": 10, "limit_cents": e.LIMIT, "price_cents": e.MARK,
            "fee_micro": 10 * e.MARK * bp, "cash_micro": e.FREE + e.RIGHT_MICRO, "held": 0, **changes}


class Settle(unittest.TestCase):
    def test_import_absolute_path_and_pure_json(self):
        source = Path(__file__).with_name("adapter.py").resolve()
        spec = importlib.util.spec_from_file_location("r73_absolute_test", source)
        module = importlib.util.module_from_spec(spec)
        cwd = Path.cwd()
        spec.loader.exec_module(module)
        self.assertEqual(Path.cwd(), cwd)
        request = buy()
        snapshot = deepcopy(request)
        with patch("builtins.open", side_effect=AssertionError("adapter opened file")):
            answer = module.process(request)
        self.assertEqual(request, snapshot)
        self.assertEqual(answer, json.loads(json.dumps(answer)))
        self.assertEqual(answer, {"status": "OK", "cash_after_micro": 50_050_000, "pending_micro": 0,
                                  "shares_after": 10, "nav_delta_micro": -1_000_000})

    def test_exact_limit_price_and_one_micro_around_funding(self):
        for bp in (3, 10):
            full = 10 * e.LIMIT * (adapter.CENT_MICRO + bp)
            for gap, expected in ((-1, "STOP"), (0, "OK"), (1, "OK")):
                with self.subTest(bp=bp, gap=gap):
                    result = adapter.process(buy(bp, cash_micro=full + gap,
                                                 price_cents=e.LIMIT, fee_micro=10 * e.LIMIT * bp))
                    self.assertEqual(result["status"], expected)
                    if expected == "OK":
                        self.assertEqual(result["cash_after_micro"], gap)
                    else:
                        self.assertEqual(result["key"], "reserve_micro")

    def test_sale_and_refusal_move_different_components(self):
        for bp, fee in ((3, 120_000), (10, 400_000)):
            sale = buy(bp, held=4, sent=-4, filled=-4, price_cents=e.MARK, limit_cents=e.MARK, fee_micro=fee, cash_micro=0)
            result = adapter.process(sale)
            self.assertEqual(result, {"status": "OK", "cash_after_micro": 0, "pending_micro": 400_000_000 - fee,
                                      "shares_after": 0, "nav_delta_micro": -fee})
            below = {**sale, "price_cents": e.MARK - 1, "filled": 0, "fee_micro": 0}
            result = adapter.process(below)
            self.assertEqual((result["status"], result["shares_after"], result["pending_micro"]), ("OK", 4, 0))
            self.assertEqual(adapter.process({**below, "held": 3})["key"], "held")
        above = buy(price_cents=e.LIMIT + 1, filled=0, fee_micro=0)
        self.assertEqual(adapter.process(above)["status"], "OK")
        self.assertEqual(adapter.process({**above, "filled": 1})["key"], "filled")

    def test_zero_refusal_and_missing_fee_are_distinct(self):
        explicit = buy(price_cents=e.LIMIT + 1, filled=0, fee_micro=0)
        for row in (explicit, buy(sent=0, filled=0, cash_micro=0, fee_micro=0)):
            with self.subTest(sent=row["sent"]):
                result = adapter.process(row)
                self.assertEqual((result["status"], result["nav_delta_micro"]), ("OK", 0))
                missing = {key: value for key, value in row.items() if key != "fee_micro"}
                outcome = adapter.process(missing)
                self.assertEqual((outcome["status"], outcome["key"]), ("UNKNOWN", "fee_micro"))

    def test_bad_fee_amount_and_invalid_integral_types(self):
        for key in adapter.FIELDS:
            bad = adapter.process(buy(**{key: True}))
            self.assertEqual((bad["status"], bad["key"]), ("STOP", key))
        for key, value in (("bp", 4), ("price_cents", 0), ("cash_micro", -1), ("limit_cents", -1), ("held", -1),
                           ("fee_micro", 0), ("fee_micro", 2_000_000), ("filled", 9)):
            response = adapter.process(buy(**{key: value}))
            self.assertEqual((response["status"], response["key"]), ("STOP", key))
        self.assertEqual(adapter.process(buy(fee_micro=None))["status"], "UNKNOWN")


class VerifiedAssemblies(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.assembly = e.load_module("test_assembly", ROOT / run.R73 / "assemble.py")
        cls.bases, cls.builds = run.verified_builds(cls.assembly, Path(temporary.name))
        cls.versions = {bp: e.load_version(cls.bases[bp], bp) for bp in run.RATES}
        cls.days = {bp: e.mixed_day(version) for bp, version in cls.versions.items()}
        cls.funding = [row for version in cls.versions.values() for row in e.funding(version)]
        cls.decomp = e.decomposition(cls.funding)
        cls.faults = e.fault_checks(cls.versions, cls.days)

    def test_branch_modules_are_separate_and_builds_match_after_calls(self):
        self.assertEqual((len(self.builds), sum(row["changed"] for row in self.builds)), (28, 8))
        for port in ("prep", "market", "ledger", "check"):
            low, high = (getattr(self.versions[bp], port) for bp in run.RATES)
            self.assertNotEqual(low.__name__, high.__name__)
            self.assertEqual((low.FEE_BP, high.FEE_BP), (3, 10))
            self.assertNotEqual(low.__file__, high.__file__)
        for bp in run.RATES:
            self.assertEqual(self.assembly.verify(self.bases[bp], bp), 28)

    def test_one_day_revaluation_and_settlement_sources(self):
        rows, fills = run.summaries(self.days)
        self.assertEqual([(r["price_micro"], r["fee_micro"], r["nav_change_micro"]) for r in rows],
                         [(12_000_000, 420_000, 11_580_000), (12_000_000, 1_400_000, 10_600_000)])
        self.assertEqual([r["pending_micro"] for r in rows], [399_880_000, 399_600_000])
        for row in rows:
            self.assertEqual((row["sale_usable_at_close_micro"], row["sale_usable_at_t2_micro"], row["first_available_open"]),
                             (0, 0, e.RELEASE))
            self.assertEqual(row["sale_usable_at_release_micro"], row["pending_micro"])
        self.assertEqual([(r["filled"], r["fee_micro"]) for r in fills if r["security_id"] == e.REJECT], [(0, 0), (0, 0)])
        with patch.object(self.versions[10].check, "walk", side_effect=AssertionError("forbidden walk")):
            self.assertEqual(e.mixed_day(self.versions[10])["closed"]["status"], "OK")

    def test_funding_right_and_cutoff(self):
        rows = {(r["bp"], r["case"], r["policy"]): r for r in self.funding}
        self.assertEqual(len(rows), 28)
        self.assertEqual(rows[3, "NO_RIGHT", "FIXED"]["filled"], 10)
        for state in ("NO_RIGHT", "OPEN", "PAID_LOCKED"):
            row = rows[10, state, "FIXED"]
            self.assertEqual((row["status"], row["margin_full_micro"]), ("STOP", -550_000))
            self.assertEqual(rows[10, state, "CAPPED"]["filled"], 9)
        available = rows[10, "AVAILABLE", "FIXED"]
        self.assertEqual((available["status"], available["margin_full_micro"], available["filled"]), ("OK", 0, 10))
        for bp in run.RATES:
            self.assertEqual([rows[bp, case, "FIXED"]["status"] for case in ("BELOW_1_MICRO", "EXACT", "ABOVE_1_MICRO")],
                             ["STOP", "OK", "OK"])

    def test_attribution_changes_basis_with_same_zero_residual(self):
        cases = {(row["example"], row["basis"]): row for row in self.decomp}
        self.assertEqual(cases["SAME_QUANTITY", "COMMON"]["observed_delta_micro"], -700_000)
        observed = []
        for basis in ("COMMON", "OLD"):
            row = cases["REDUCED_QUANTITY", basis]
            observed.append(tuple(row[field] for field in ("tariff_micro", "quantity_fee_micro", "revaluation_micro",
                                                           "observed_delta_micro", "residual_micro")))
        self.assertEqual(observed, [(-630_000, 30_000, -2_000_000, -2_600_000, 0),
                                     (-700_000, 100_000, -2_000_000, -2_600_000, 0)])

    def test_bound_journal_catches_matched_tampering(self):
        status = {(r["bp"], r["case"], r["check"]): r["status"] for r in self.faults}
        for bp in run.RATES:
            for case in ("early_future_release", "matching_order_and_refusal_missing"):
                self.assertEqual(status[bp, case, "R58_advance"], "OK")
                self.assertEqual(status[bp, case, "R59_session"], "OK")
                self.assertEqual(status[bp, case, "independent_journal"], "STOP")
            self.assertEqual(status[bp, "early_future_release", "R58_market_source"], "STOP")
            self.assertEqual(status[bp, "missing_release_source", "R58_market_source"], "UNKNOWN")
            self.assertEqual(status[bp, "zero_fee_field_omitted", "independent_journal"], "UNKNOWN")
            self.assertEqual(status[bp, "zero_fee_on_refusal", "independent_journal"], "OK")
            self.assertEqual(status[bp, "wrong_preparation_rate", "R59_packet"], "STOP")
            self.assertEqual(status[bp, "wrong_market_rate", "R58_advance"], "STOP")
            self.assertEqual(status[bp, "wrong_advance_rate", "R58_advance"], "STOP")
            self.assertEqual(status[bp, "wrong_journal_rate", "R59_session"], "STOP")
        self.assertEqual(status[10, "stale_reserve_with_original_cash", "R59_session_alone"], "OK")
        self.assertEqual(status[10, "stale_reserve_with_original_cash", "R59_packet"], "STOP")

    def test_repeat_and_example(self):
        with tempfile.TemporaryDirectory() as temp:
            one, two = Path(temp) / "one", Path(temp) / "two"
            for out in (one, two):
                status = run.run(ROOT, out)
                self.assertEqual((status["status"], status["optimizer_calls"], status["portfolio_runs"], status["yearly_admission"]),
                                 ("OK", 0, 0, "NOT_GRANTED"))
            self.assertEqual({p.name: p.read_bytes() for p in one.iterdir()},
                             {p.name: p.read_bytes() for p in two.iterdir()})
            sample = json.loads((one / "example.json").read_bytes())
            self.assertEqual(adapter.process(sample["request"]), sample["response"])
            with (one / "checks.csv").open(newline="", encoding="utf-8") as file:
                self.assertEqual(len(list(csv.DictReader(file))), 94)

    def test_missing_and_changed_inventory(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self.assertEqual(run.run(root, root / "missing")["status"], "UNKNOWN")
            path = root / run.INVENTORY
            path.parent.mkdir(parents=True)
            path.write_text("changed", encoding="utf-8")
            self.assertEqual(run.run(root, root / "changed")["status"], "STOP")


if __name__ == "__main__":
    unittest.main()
