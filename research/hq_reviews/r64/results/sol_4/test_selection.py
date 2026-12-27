import json
from fractions import Fraction
from math import ceil
from unittest import TestCase
from xml.etree import ElementTree as ET

from selection import selection_analysis, selection_svg


def observation(signal, issuer, value, side="buy"):
    return {
        "signal": signal, "security_id": issuer, "side": side, "status": "OK" if value is not None else "UNKNOWN",
        "adverse_bp": value, "min_buffer_bp": max(0, ceil(Fraction(value))) if value is not None else None,
    }


class SelectionTests(TestCase):
    def test_exact_bias_and_issuer_decomposition(self):
        observations = [observation("first", "X", -100), observation("first", "Y", 100),
                        observation("second", "X", 500), observation("second", "Y", 300)]
        result = selection_analysis(observations)
        stats = result["summary"]["by_direction"]["buy"]["100"]
        self.assertEqual(result["status"], "OK")
        self.assertEqual((stats["known_count"], stats["inside_count"], stats["excluded_count"]), (4, 2, 2))
        self.assertEqual((stats["mean_all_bp"], stats["mean_inside_bp"], stats["mean_excluded_bp"]), ("200", "0", "400"))
        self.assertEqual(stats["bias_bp"], stats["frequency_times_severity_bp"])
        self.assertEqual((stats["adverse_count_excluded_share"], stats["adverse_magnitude_excluded_share"]), ("2/3", "8/9"))
        issues = [row for row in result["rows"]["selection_by_issuer.csv"] if row["buffer_bp"] == 100]
        contributions = {row["security_id"]: Fraction(row["bias_contribution_bp"]) for row in issues}
        self.assertEqual(contributions, {"X": Fraction(125), "Y": Fraction(75)})
        self.assertEqual(sum(contributions.values()), Fraction(stats["bias_bp"]))
        at_upper = result["summary"]["by_direction"]["buy"]["500"]
        self.assertEqual(at_upper["bias_bp"], "0")
        self.assertEqual(at_upper["frequency_times_severity_bp"], "0")
        self.assertIsNone(at_upper["excluded_minus_inside_bp"])

    def test_leave_one_date_out_recomputes_both_means(self):
        observations = [observation("first", "X", -100), observation("first", "Y", 500),
                        observation("second", "X", -50), observation("second", "Y", 50)]
        result = selection_analysis(observations)
        stats = result["summary"]["by_direction"]["buy"]["100"]
        self.assertEqual(stats["bias_bp"], "400/3")
        self.assertEqual((stats["loo_min_bias_bp"], stats["loo_max_bias_bp"]), ("0", "300"))
        self.assertEqual(stats["loo_most_influential_signal"], "second")
        removed = [row for row in result["rows"]["selection_leave_one_date.csv"] if row["buffer_bp"] == 100]
        self.assertEqual({row["excluded_signal"]: row["change_in_bias_bp"] for row in removed},
                         {"first": "-400/3", "second": "500/3"})
        self.assertEqual({row["excluded_signal"]: row["date_excluded_adverse_count"] for row in removed},
                         {"first": 1, "second": 0})

    def test_missing_and_empty_conditional_sample_remain_unknown(self):
        observations = [observation("first", "X", 125, "sell"), observation("second", "X", None, "sell"),
                        observation("second", "Y", 225, "sell")]
        result = selection_analysis(observations)
        self.assertEqual(result["status"], "UNKNOWN")
        stats = result["summary"]["by_direction"]["sell"]["0"]
        self.assertEqual((stats["known_count"], stats["unknown_count"], stats["inside_count"]), (2, 1, 0))
        self.assertEqual((stats["mean_all_bp"], stats["mean_excluded_bp"]), ("175", "175"))
        self.assertIsNone(stats["mean_inside_bp"])
        self.assertIsNone(stats["bias_bp"])
        self.assertIn("UNKNOWN_ADVERSE_CHANGE", {issue["reason"] for issue in result["issues"]})
        self.assertIn("NO_INSIDE_LIMIT_OBSERVATIONS", {issue["reason"] for issue in result["issues"]})
        issuer_rows = [row for row in result["rows"]["selection_by_issuer.csv"] if row["buffer_bp"] == 0]
        self.assertTrue(all(row["bias_contribution_bp"] is None for row in issuer_rows))

    def test_bad_limit_and_duplicate_stop(self):
        row = observation("first", "X", "100001/1000")
        self.assertEqual(selection_analysis([row, row])["issues"][0]["reason"], "DUPLICATE_SELECTION_KEY")
        row["min_buffer_bp"] = 100
        result = selection_analysis([row])
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["issues"][0]["reason"], "INCONSISTENT_MIN_BUFFER")

    def test_both_directions_keep_favorable_and_flat_observations(self):
        observations = [observation("first", "X", -5), observation("first", "Y", 0),
                        observation("second", "X", 5), observation("first", "X", 5, "sell"),
                        observation("first", "Y", 0, "sell"), observation("second", "X", -5, "sell")]
        result = selection_analysis(observations)
        for side in ("buy", "sell"):
            stats = result["summary"]["by_direction"][side]["0"]
            self.assertEqual((stats["favorable_count"], stats["flat_count"], stats["adverse_count"]), (1, 1, 1))
            self.assertEqual((stats["inside_count"], stats["bias_bp"]), (2, "5/2"))
        json.dumps(result, ensure_ascii=False)
        figure = selection_svg(result)
        self.assertEqual(figure, selection_svg(result))
        root = ET.fromstring(figure)
        self.assertEqual(root.attrib["viewBox"], "0 0 960 622")

    def test_pinned_panel_selection_reconciles(self):
        import csv
        from pathlib import Path

        from panel_buffers import buffer_panel

        panel = Path(__file__).resolve().parents[2] / "panel"
        with (panel / "signals.csv").open(encoding="utf-8", newline="") as source:
            before = list(csv.DictReader(source))
        with (panel / "next.csv").open(encoding="utf-8", newline="") as source:
            after = list(csv.DictReader(source))
        buffers = buffer_panel(before, after)
        self.assertEqual(buffers["status"], "OK")
        result = selection_analysis(buffers["observations"])
        self.assertEqual(result["status"], "OK")
        self.assertEqual(len(result["rows"]["selection_leave_one_date.csv"]), 96)
        by_direction = result["summary"]["by_direction"]
        buy, sell = by_direction["buy"]["500"], by_direction["sell"]["500"]
        self.assertEqual((buy["known_count"], sell["known_count"]), (192, 192))
        self.assertEqual((buy["adverse_count_excluded_share"], sell["adverse_count_excluded_share"]), ("11/103", "4/89"))
        self.assertEqual((buy["loo_min_bias_bp"], buy["loo_most_influential_signal"]), ("0", "2020-02-28"))
        for total in result["rows"]["selection_summary.csv"]:
            contributions = [row for row in result["rows"]["selection_by_issuer.csv"]
                             if (row["side"], row["buffer_bp"]) == (total["side"], total["buffer_bp"])]
            self.assertEqual(sum(Fraction(row["bias_contribution_bp"]) for row in contributions), Fraction(total["bias_bp"]))
            self.assertEqual(sum(Fraction(row["excluded_adverse_magnitude_bp"]) for row in contributions),
                             Fraction(total["excluded_adverse_magnitude_bp"]))
