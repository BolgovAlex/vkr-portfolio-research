import csv
from fractions import Fraction as F
from pathlib import Path
import unittest

from entry_stress import U_END, U_START, entry_stress, paired_delta, zero_events


HQ = Path(__file__).resolve().parents[3]
PANEL = HQ / "r66/observations/panel.csv"
FORECASTS = HQ / "r25/results/astra/forecasts.csv"


def scenario(signal, security_id, h, b, status="CONDITIONAL", entry=100, exit_=100, rights=0):
    return {
        "signal": signal, "security_id": security_id, "status": status,
        "entry_usd": F(entry), "exit_usd": F(exit_), "known_rights_usd": F(rights),
        "h": tuple(map(F, h)), "b": tuple(map(F, b)),
    }


def pinned_records():
    with FORECASTS.open(encoding="utf-8", newline="") as stream:
        forecasts = {
            (row["signal"], row["security_id"], row["method"]): tuple(F(row[q]) for q in ("q05", "q50", "q95"))
            for row in csv.DictReader(stream)
        }
    with PANEL.open(encoding="utf-8", newline="") as stream:
        return [
            {**row, **{c: None if row[c] == "UNKNOWN" else F(row[c])
                       for c in ("entry_usd", "exit_usd", "known_rights_usd")},
             "h": forecasts[row["signal"], row["security_id"], "history"],
             "b": forecasts[row["signal"], row["security_id"], "boosted_market"]}
            for row in csv.DictReader(stream)
        ]


class StressAnalyticTest(unittest.TestCase):
    def test_nonmonotonic_crossing_not_visible_at_endpoints(self):
        row = scenario("2020-01-31", "SYN.A", ("-.008", "-.003", ".1"), ("-.006", "-.005", ".1"))
        result = entry_stress([row])
        profile = result["summary"]["by_signal"]["2020-01-31"]
        self.assertEqual((profile["delta_0_bp"], profile["delta_100_bp"]), (3, 3))
        self.assertEqual(F(profile["min_delta_bp"]), F(-11, 3))
        self.assertEqual(F(profile["strict_boundary_shock_bp"]), F(390_000, 9961))
        self.assertGreater(F(profile["strict_left_witness_delta_bp"]), 0)
        self.assertLess(F(profile["strict_witness_delta_bp"]), 0)
        self.assertEqual(profile["interior_knots"], 4)

    def test_isolated_touch_preserves_sign(self):
        row = scenario("2020-01-31", "SYN.A", ("-.007", "-.003", ".1"), ("-.005", "-.005", ".122"))
        result = entry_stress([row])
        profile = result["summary"]["by_signal"]["2020-01-31"]
        self.assertEqual(F(profile["first_zero_shock_bp"]), F(10_000, 199))
        self.assertEqual(profile["strict_status"], "NO")
        self.assertEqual(profile["min_delta_bp"], 0)

    def test_zero_plateau_has_distinct_equality_and_strict_boundary(self):
        row = scenario("2020-01-31", "SYN.A", ("-.006", "-.003", ".1"), ("-.008", "-.005", ".118"))
        result = entry_stress([row])
        profile = result["summary"]["by_signal"]["2020-01-31"]
        self.assertEqual(F(profile["first_zero_shock_bp"]), F(10_000, 199))
        self.assertEqual(F(profile["strict_boundary_shock_bp"]), F(30_000, 497))
        self.assertEqual(profile["strict_status"], "CROSS")

    def test_endpoint_and_identically_zero_are_not_strict_crossings(self):
        self.assertEqual(zero_events([(U_START, F(1)), (U_END, F(0))]), (U_END, None))
        self.assertEqual(zero_events([(U_START, F(0)), (U_END, F(-1))]), (U_START, None))
        self.assertEqual(zero_events([(U_START, F(0)), (U_END, F(0))]), (U_START, None))

    def test_equal_date_weights_and_no_fill_of_unknown_or_incomplete(self):
        qh = ("-.1", ".02", ".1")
        qb = ("-.1", ".01", ".1")
        rows = [scenario("2020-01-31", "SYN.A", qh, qb, rights=4),
                scenario("2020-01-31", "SYN.U", qh, qb, "UNKNOWN"),
                scenario("2020-02-28", "SYN.A", qb, qh),
                scenario("2020-02-28", "SYN.B", qb, qh),
                scenario("2020-11-30", "SYN.A", qh, qb, "INCOMPLETE")]
        result = entry_stress(rows)
        full = result["summary"]["equal_date_mean"]
        dates = result["summary"]["by_signal"]
        expected = (F(dates["2020-01-31"]["delta_0_bp"]) + F(dates["2020-02-28"]["delta_0_bp"])) / 2
        self.assertEqual((full["n_known"], full["n_calendar"], full["n_dates"]), (3, 4, 2))
        self.assertEqual(F(full["delta_0_bp"]), expected)
        self.assertEqual({row["status"] for row in result["rows"]["entry_stress_exclusions.csv"]},
                         {"INCOMPLETE", "UNKNOWN"})
        wholly_unknown = scenario("2020-03-31", "SYN.U", qh, qb, "UNKNOWN")
        self.assertEqual(entry_stress([*rows, wholly_unknown])["summary"]["equal_date_mean"]["status"], "UNKNOWN")


class StressPinnedTest(unittest.TestCase):
    def test_pinned_crossings_and_exact_evaluation_of_every_interval(self):
        records = pinned_records()
        result = entry_stress(records)
        summary = result["summary"]
        self.assertEqual((summary["n_known"], summary["n_calendar"], summary["n_dates"]), (174, 176, 11))
        self.assertEqual((summary["n_unknown"], summary["n_incomplete"]), (2, 16))
        profiles = summary["by_signal"]
        self.assertEqual({signal for signal, row in profiles.items() if row["strict_status"] == "CROSS"},
                         {"2020-01-31", "2020-04-30", "2020-07-31"})
        self.assertEqual(summary["equal_date_mean"]["strict_status"], "NO")
        self.assertLess(F(summary["equal_date_mean"]["max_delta_bp"]), 0)
        self.assertEqual(summary["equal_date_mean"]["interior_knots"], 30)

        by_date = {}
        for record in records:
            if record["status"] == "CONDITIONAL":
                ratio = (record["exit_usd"] + record["known_rights_usd"]) / record["entry_usd"]
                by_date.setdefault(record["signal"], []).append({**record, "gross_ratio": ratio})

        def direct(u):
            return sum(sum(paired_delta(row, u) for row in group) / len(group)
                       for group in by_date.values()) / len(by_date)

        aggregate = [r for r in result["rows"]["entry_stress_knots.csv"] if r["scope"] == "EQUAL_DATES"]
        for left, right in zip(aggregate, aggregate[1:]):
            middle = (F(left["u"]) + F(right["u"])) / 2
            self.assertEqual(direct(middle), (F(left["delta_bp"]) + F(right["delta_bp"])) / 2)
        for signal, row in profiles.items():
            if row["strict_status"] != "CROSS":
                continue
            root = 1 / (1 + F(row["strict_boundary_shock_bp"]) / 10_000)
            self.assertEqual(sum(paired_delta(r, root) for r in by_date[signal]), 0)
            self.assertLess(F(row["strict_left_witness_delta_bp"]) * F(row["strict_witness_delta_bp"]), 0)


if __name__ == "__main__":
    unittest.main()
