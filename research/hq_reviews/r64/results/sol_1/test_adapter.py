from copy import deepcopy
from fractions import Fraction as F
import json
from math import ceil
from pathlib import Path
import sys
import unittest
from unittest.mock import patch


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import policy, process, universe_at_signal
from bounds import BASIS_POINTS, START_ISSUE_RATIO, TOLERANCES, exact_threshold, panel_bounds, rounding_loss, sufficient_threshold
from cases import active_ids, decision_input, example, examples, signal_inputs
from run import market_panel, nominal_losses, synthetic_decisions, synthetic_thresholds


ROOT = HERE.parents[4]


class DecisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profile = example()
        cls.snapshots = signal_inputs(cls.profile)
        cls.cases = examples(cls.snapshots)

    def test_calendar_signals_delegate_full_responses_without_session(self):
        self.assertEqual((len(self.profile.signals), len(self.profile.days)), (12, 252))
        with patch.object(self.profile, "session", side_effect=AssertionError("доступ к следующей сессии")):
            for signal, payload in signal_inputs(self.profile).items():
                ids = active_ids(payload)
                for model in ("E", "C"):
                    request = decision_input(model, signal, payload)
                    answer = process(request)
                    direct = policy.decide(dict(model=model, signal=signal, account=request["account"], active=ids,
                                                marks_cents={sid: payload["marks_cents"][sid] for sid in ids}))
                    self.assertEqual(answer, direct)
                    self.assertEqual(answer["status"], "OK")
                    if model == "C":
                        self.assertEqual((answer["orders"], answer["reserve_micro"]), ([], 0))
                        self.assertTrue(all(target["shares"] == 0 for target in answer["targets"].values()))

    def test_active_change_forces_exit_and_replaces_new_member(self):
        old = self.cases["retained"]
        new = self.cases["rotated"]
        retired, = set(active_ids(old)) - set(active_ids(new))
        entered, = set(active_ids(new)) - set(active_ids(old))
        retained, rotated = process(old), process(new)
        self.assertEqual(retained["orders"], [])
        self.assertGreater(rotated["targets"][entered]["shares"], 0)
        self.assertEqual(rotated["targets"][retired]["shares"], 0)
        exits = [row for row in rotated["orders"] if row["required_exit"]]
        self.assertEqual(len(exits), 1)
        self.assertEqual((exits[0]["security_id"], exits[0]["change"]), (retired, -new["account"]["stock"][retired]))
        self.assertGreater(F(rotated["evidence"]["turnover_ratio"]), F(retained["evidence"]["turnover_ratio"]))

    def test_cash_cut_excludes_pending_rights_and_sale(self):
        full, limited = self.cases["rotated"], self.cases["limited"]
        ready, cut = process(full), process(limited)
        self.assertEqual(ready["targets"], cut["targets"])
        self.assertEqual(ready["evidence"]["capital_ratio"], cut["evidence"]["capital_ratio"])
        self.assertEqual(ready["evidence"]["buy_cash_factor"], "1")
        self.assertLess(F(cut["evidence"]["buy_cash_factor"]), 1)
        self.assertEqual((ready["reserve_micro"], cut["reserve_micro"]), (5_232_229_198, 682_464_678))
        self.assertLessEqual(cut["reserve_micro"], limited["account"]["cash_micro"])
        self.assertEqual([o for o in ready["orders"] if o["change"] < 0], [o for o in cut["orders"] if o["change"] < 0])

    def test_stale_data_missing_dependent_price_and_bad_nav(self):
        expected = {
            "stale_universe": ("STOP", "request/universe/SYN.000/signal"),
            "stale_account": ("STOP", "request/account"),
            "stale_quote": ("STOP", "request/account/marks_cents/SYN.015"),
            "missing_held": ("UNKNOWN", "request/marks_cents/SYN.015"),
            "missing_active": ("UNKNOWN", "request/marks_cents/SYN.016"),
            "bad_nav": ("STOP", "request/account/nav_micro"),
        }
        for name, result in expected.items():
            answer = process(self.cases[name])
            self.assertEqual((answer["status"], answer["issues"][0]["key"]), result)
            self.assertNotIn("orders", answer)

    def test_extra_known_inactive_price_has_no_effect(self):
        original = self.cases["initial_e"]
        request = deepcopy(original)
        inactive, = set(request["marks_cents"]) - set(active_ids(request))
        del request["marks_cents"][inactive]
        request["universe"].reverse()
        self.assertEqual(process(request), process(original))

    def test_incomplete_active_roster_is_unknown(self):
        request = deepcopy(self.cases["initial_e"])
        request["universe"].remove(next(row for row in request["universe"] if row["active"] == "1"))
        answer = process(request)
        self.assertEqual((answer["status"], answer["issues"][0]["key"]), ("UNKNOWN", "request/universe"))

    def test_ordinal_order_and_request_integrity(self):
        request = deepcopy(self.cases["initial_e"])
        request["universe"].reverse()
        before = deepcopy(request)
        ids, _ = universe_at_signal(request["universe"], request["signal"])
        response = process(request)
        self.assertEqual(request, before)
        self.assertEqual(ids, active_ids(request))
        self.assertEqual(set(response["targets"]), set(ids))
        self.assertEqual(json.loads(json.dumps(response)), response)
        active = [row for row in request["universe"] if row["active"] == "1"]
        active[1]["ordinal"] = active[0]["ordinal"]
        self.assertEqual(process(request)["status"], "STOP")

    def test_decision_is_read_only_after_import(self):
        request = self.cases["rotated"]
        with patch("builtins.open", side_effect=AssertionError("открыт файл")), patch.object(
            Path, "open", side_effect=AssertionError("открыт файл")
        ):
            self.assertEqual(process(request)["status"], "OK")

    def test_nominal_loss_terms_are_separate_and_exact(self):
        rotated, limited = self.cases["rotated"], self.cases["limited"]
        normal = nominal_losses(rotated, process(rotated))
        shortage = nominal_losses(limited, process(limited))
        for key in ("fee_micro", "risky_nominal_reduction_fee_micro", "risky_nominal_loss_rounding_micro"):
            self.assertEqual(normal[key], shortage[key])
        self.assertEqual(normal["risky_nominal_loss_funding_micro"], 0)
        self.assertEqual(shortage["risky_nominal_loss_funding_micro"], 4_332_000_000)
        self.assertGreater(F(shortage["active_spread_sent_bp"]), F(normal["active_spread_sent_bp"]))

    def test_fixture_has_diagnostics_and_independent_signal_checks(self):
        signals, fixture, _, statuses = synthetic_decisions(self.snapshots)
        self.assertEqual(len(signals), 24)
        self.assertEqual(set(statuses.values()), {"OK", "STOP", "UNKNOWN"})
        for pair in json.loads(json.dumps(fixture)):
            self.assertEqual(process(pair["request"]), pair["response"])


class RoundingProofTests(unittest.TestCase):
    def test_all_published_signal_bounds_use_last_analytic_interval(self):
        rows, dates = panel_bounds(market_panel(ROOT))
        self.assertEqual((len(rows), len(dates)), (768, 48))
        a = F(625, 12503)
        self.assertEqual(a, START_ISSUE_RATIO)
        for row in rows:
            p, b = row["price_cents"], row["bps"]
            t = F(b, BASIS_POINTS)
            last_k = ceil(a / t) - 1
            first_good = ceil(last_k * p / a)
            self.assertGreaterEqual(first_good - 1, (last_k - 1) * p / (a - t))
            self.assertEqual(row["exact_min_capital_cents"], first_good)
            self.assertLess(first_good, row["one_lot_sufficient_cents"])
        for row in dates:
            t = F(row["bps"], BASIS_POINTS)
            self.assertEqual(row["sum_sufficient_min_capital_cents"], ceil(row["sum_prices_cents"] / t))

    def test_witnesses_are_strict_and_nonmonotone_on_practice_prices(self):
        checks, trace = synthetic_thresholds(signal_inputs(example()))
        self.assertEqual((len(checks), len(trace)), (48, 12))
        for level in TOLERANCES:
            early, late, after = [row for row in trace if row["bps"] == level]
            self.assertLess(F(early["nominal_loss_bp"]), F(late["nominal_loss_bp"]))
            self.assertGreaterEqual(F(late["nominal_loss_bp"]), level)
            self.assertLess(F(after["nominal_loss_bp"]), level)
            self.assertEqual(early["capital_cents"] + 2, after["capital_cents"])

    def test_one_cent_algebraic_boundary_with_empty_last_interval(self):
        price, level = 1, 1
        capital = exact_threshold(price, level)
        self.assertEqual(capital, 9803)
        self.assertEqual(sufficient_threshold(price, level), 10_000)
        self.assertGreaterEqual(rounding_loss(capital - 1, price) * BASIS_POINTS, (capital - 1) * level)
        self.assertLess(rounding_loss(capital, price) * BASIS_POINTS, capital * level)


if __name__ == "__main__":
    unittest.main()
