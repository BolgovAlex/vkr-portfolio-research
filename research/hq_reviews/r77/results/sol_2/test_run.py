"""Авторские проверки сопоставимости, денежных тождеств и публикации."""

from copy import deepcopy
import csv
from fractions import Fraction
import gzip
import json
from pathlib import Path
import sys
import tempfile
import unittest
from xml.etree import ElementTree


ROLE = Path(__file__).resolve().parent
REPO = ROLE.parents[4]
sys.path.insert(0, str(ROLE))

from analysis import BP, analyze, drawdown, log_rows
from journal import MICRO, RECORD, START, START_DATE, Close, load, read_book
from report import number
from run import run


class AnalysisTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dates, cls.books, weights, risk, cls.hashes = load(REPO)
        cls.summary, cls.daily = analyze(cls.dates, cls.books, weights, risk)
        cls.views = {view["key"]: view for view in cls.summary["views"]}

    def test_calendar_boundaries_and_same_start(self):
        expected = {
            "regime_0_common": ("2020-09-01", 169),
            "regime_1_common": ("2020-08-03", 148),
            "regime_2_common": ("2020-04-01", 63),
            "all_common": ("2020-04-01", 63),
            "regime_2_full": ("2020-12-30", 252),
        }
        self.assertEqual(self.summary["start_nav_micro"], START)
        self.assertEqual(self.summary["observed_transitions"], 1518)
        self.assertEqual(set(self.views), set(expected))
        for key, (end, count) in expected.items():
            view = self.views[key]
            self.assertEqual((view["start_date"], view["end_date"], view["transitions"]), (START_DATE, end, count))
        self.assertEqual(self.views["regime_2_common"]["regimes"]["2"], self.views["all_common"]["regimes"]["2"])
        self.assertEqual(len(self.views["all_common"]["regimes"]), 3)

    def test_stop_close_observed_and_terminal_unknown(self):
        self.assertEqual((self.summary["complete_paths"], self.summary["stopped_paths"]), (2, 7))
        self.assertEqual(self.summary["unfilled_required_sales_at_stops"], 13)
        for key, state in self.summary["paths"].items():
            if key in ("2/B", "2/H"):
                self.assertEqual(state["path_status"], "COMPLETE")
                self.assertEqual(state["last_nav_micro"], state["terminal_micro"])
            else:
                self.assertEqual(state["path_status"], "STOP")
                self.assertEqual(state["reason"], "REQUIRED_EXIT")
                self.assertEqual(state["annual_status"], "UNKNOWN")
                self.assertIsNone(state["terminal_micro"])
                self.assertGreater(state["last_nav_micro"], 0)
        common = self.views["regime_2_common"]["regimes"]["2"]["books"]
        self.assertEqual([common[m]["scope"] for m in "HBM"], ["INTERMEDIATE", "INTERMEDIATE", "STOP_CLOSE"])
        full = self.views["regime_2_full"]["regimes"]["2"]
        self.assertEqual(full["books"]["M"]["status"], "UNKNOWN")
        self.assertNotIn("nav_micro", full["books"]["M"])
        self.assertEqual(full["pairs"]["B-M"], {"status": "UNKNOWN", "missing_models": ["M"]})
        self.assertEqual(full["pairs"]["H-M"], {"status": "UNKNOWN", "missing_models": ["M"]})

    def test_regime_order_compared_on_one_date_at_a_time(self):
        for mode, window_name, expected in (
            ("0", "regime_0_common", "BMH"), ("1", "regime_1_common", "MBH"),
            ("0", "all_common", "BHM"), ("1", "all_common", "BHM"), ("2", "all_common", "BHM"),
        ):
            group = self.views[window_name]["regimes"][mode]
            ordered = sorted(group["books"], key=lambda m: group["books"][m]["nav_micro"], reverse=True)
            self.assertEqual("".join(ordered), expected)

    def test_every_pair_reconciles_exactly_on_fixed_start_base(self):
        evaluated = 0
        for view in self.summary["views"]:
            for group in view["regimes"].values():
                for label, pair in group["pairs"].items():
                    if pair["status"] != "OK":
                        continue
                    evaluated += 1
                    left, right = label.split("-")
                    nav = group["books"][left]["nav_micro"] - group["books"][right]["nav_micro"]
                    money = pair["difference_micro"]
                    self.assertEqual(money["price"] + money["earned"] + money["fee_effect"], money["net"])
                    self.assertEqual(money["net"], nav)
                    self.assertEqual(Fraction(pair["bp_from_start"]["net"]), Fraction(BP * nav, START))
                    self.assertEqual(pair["log_identity_residual_exact_bp"], "0")
        self.assertEqual(evaluated, 19)

    def test_annual_attribution_agrees_with_published_result(self):
        full = self.views["regime_2_full"]["regimes"]["2"]
        self.assertEqual(full["books"]["H"]["nav_micro"], 104_085_779_766)
        self.assertEqual(full["books"]["B"]["nav_micro"], 105_196_145_449)
        bh = full["pairs"]["B-H"]
        self.assertEqual(bh["difference_micro"], {
            "price": 1_510_240_000, "earned": -321_120_000, "fee_effect": -78_754_317, "net": 1_110_365_683,
        })
        self.assertEqual(bh["difference_log_bp"]["net"], "106.112948")
        self.assertEqual(sum(row["net_micro"] for row in self.daily), bh["difference_micro"]["net"])

    def test_top3_is_ranked_by_absolute_daily_increment_and_uses_full_denominator(self):
        result = self.summary["full_daily_B_minus_H"]
        money = result["money_micro"]
        self.assertEqual(len(self.daily), 252)
        self.assertEqual(
            [(row["date"], row["net"]) for row in money["top"]],
            [("2020-03-16", -1_683_890_000), ("2020-03-17", 1_413_650_000), ("2020-06-22", -1_282_960_000)],
        )
        self.assertEqual(money["absolute_sum"], sum(abs(row["net_micro"]) for row in self.daily))
        self.assertEqual(money["absolute_sum"], 67_544_326_065)
        self.assertEqual(Fraction(money["top_share"]), Fraction(4_380_500_000, 67_544_326_065))
        self.assertEqual(
            [row["date"] for row in result["log_bp"]["top"]], ["2020-03-16", "2020-06-22", "2020-03-17"],
        )

    def test_drawdown_censor_uses_the_requested_boundary(self):
        prefix = self.views["regime_2_common"]["regimes"]["2"]["books"]["B"]["drawdown"]
        full = self.views["regime_2_full"]["regimes"]["2"]["books"]["B"]["drawdown"]
        for row in (prefix, full):
            self.assertIsNone(row["recovery_date"])
            self.assertTrue(row["recovery_right_censored"])
        self.assertEqual((prefix["trough_date"], prefix["observed_to"], prefix["post_trough_transitions"]), (
            "2020-03-26", "2020-04-01", 4,
        ))
        self.assertEqual((full["trough_date"], full["observed_to"], full["post_trough_transitions"]), (
            "2020-06-23", "2020-12-30", 132,
        ))
        stop = self.views["regime_0_common"]["regimes"]["0"]["books"]["B"]["drawdown"]
        self.assertEqual(stop["trough_date"], stop["observed_to"])
        self.assertEqual(stop["post_trough_transitions"], 0)

    def test_first_trough_latest_equal_peak_and_future_recovery(self):
        days = tuple(
            Close(day, v * MICRO, 0, 0, 0) for day, v in zip(
                self.dates, (111_000, 111_000, 99_900, 99_900, 110_000, 111_000), strict=False,
            )
        )
        clipped, complete = drawdown(days[:4]), drawdown(days)
        self.assertEqual(complete["peak_date"], self.dates[1])
        self.assertEqual(complete["trough_date"], self.dates[2])
        self.assertEqual(complete["recovery_date"], self.dates[5])
        self.assertEqual(complete["depth_bp"], "1000")
        self.assertIsNone(clipped["recovery_date"])
        self.assertTrue(clipped["recovery_right_censored"])
        self.assertEqual(clipped["post_trough_transitions"], 1)

    def test_log_neutral_money_step_and_zero_nav(self):
        zero_net = Close(self.dates[0], START, -90 * MICRO, 120 * MICRO, 30 * MICRO)
        self.assertEqual(log_rows((zero_net,)), [(Fraction(-9), Fraction(12), Fraction(-3), Fraction(0))])
        bankrupt = Close(self.dates[1], 0, -START, 0, 0)
        self.assertIsNone(log_rows((zero_net, bankrupt)))
        self.assertEqual(number("-0.125", 2), "-0,12")

    def test_year_risk_preserves_missing_mass(self):
        result = self.summary["annual_risk"]
        self.assertEqual({k: row["missing_mass"] for k, row in result.items()}, {"H": "5/9", "B": "5/9", "M": "1"})
        self.assertTrue(all(row["risk_status"] == "UNKNOWN" for row in result.values()))

    def test_corrupted_close_and_rows_after_stop_are_rejected(self):
        source = REPO / f"{RECORD}/2_year_M.json.gz"
        journal = json.loads(gzip.decompress(source.read_bytes()))
        broken = deepcopy(journal)
        broken["observations"][0]["record"]["payload"]["advance"]["account"]["nav_micro"] += 1
        with self.assertRaisesRegex(ValueError, "NAV does not reconcile"):
            read_book(broken, self.dates, "2", "M")
        after = deepcopy(journal)
        after["observations"].append(deepcopy(journal["observations"][-1]))
        with self.assertRaisesRegex(ValueError, "continuation boundary"):
            read_book(after, self.dates, "2", "M")

    def test_payment_field_does_not_change_growth_attribution(self):
        source = REPO / f"{RECORD}/0_year_H.json.gz"
        journal = json.loads(gzip.decompress(source.read_bytes()))
        record = journal["observations"][-1]["record"]["payload"]["advance"]
        record["paid_micro"] += MICRO
        self.assertEqual(read_book(journal, self.dates, "0", "H"), self.books["0", "H"])

    def test_replay_with_only_consumed_files_and_hash_rejection(self):
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            for relative in self.hashes:
                if "_prefix_" in relative:
                    self.fail(f"unexpected prefix input {relative}")
                target = folder / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes((REPO / relative).read_bytes())
            first, second = folder / "first", folder / "second"
            run(folder, first)
            run(folder, second)
            by_name = {path.name: path.read_bytes() for path in first.iterdir()}
            self.assertEqual(by_name, {path.name: path.read_bytes() for path in second.iterdir()})
            chapter = by_name["section.md"].decode()
            self.assertIn(r"\sum_{t=1}^T \big", chapter)
            self.assertIn(r"\max_{s\le t}", chapter)
            self.assertFalse(any(ord(c) < 32 and c != "\n" for c in chapter))
            svg = ElementTree.fromstring(by_name["trajectories.svg"])
            self.assertEqual(len(svg.findall("{http://www.w3.org/2000/svg}polyline")), 9)
            published = list(csv.DictReader(by_name["full_daily_bh.csv"].decode().splitlines()))
            self.assertEqual(len(published), 252)
            corrupted = folder / f"{RECORD}/2_year_M.json.gz"
            corrupted.write_bytes(corrupted.read_bytes() + b"\n")
            refused = folder / "corrupted"
            with self.assertRaisesRegex(ValueError, "SHA-256 differs"):
                run(folder, refused)
            self.assertFalse(refused.exists())


if __name__ == "__main__":
    unittest.main()
