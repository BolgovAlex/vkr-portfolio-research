import csv
from fractions import Fraction
import json
from pathlib import Path
import unittest

from panel_buffers import buffer_panel, limit_cents


PANEL = Path(__file__).resolve().parents[2] / "panel"


def signal(security_id, mark, ordinal=1, on="2019-12-31"):
    return {"signal": on, "security_id": security_id, "ordinal": ordinal, "mark_cents": mark}


def close(security_id, price, on="2019-12-31", next_date="2020-01-02", status="OK"):
    return {"signal": on, "security_id": security_id, "date": next_date, "status": status, "close_cents": price}


def read(name):
    with (PANEL / f"{name}.csv").open(newline="", encoding="utf-8") as source:
        return list(csv.DictReader(source))


class BufferPanelTest(unittest.TestCase):
    def test_fractional_required_buffer_and_adjacent_price_in_both_directions(self):
        result = buffer_panel([signal("A", 99), signal("B", 99, ordinal=2)],
                              [close("A", 100), close("B", 98)])
        self.assertEqual(result["status"], "OK")
        by_key = {(row["security_id"], row["side"]): row for row in result["observations"]}
        for security, side, at_min, before in (("A", "buy", 100, 99), ("B", "sell", 98, 99)):
            row = by_key[security, side]
            self.assertEqual(row["min_buffer_bp"], 102)
            self.assertEqual(row["adverse_bp"], "10000/99")
            self.assertEqual((row["limit_at_min_cents"], row["preceding_limit_cents"]), (at_min, before))
            self.assertTrue(row["allows_at_min"])
            self.assertFalse(row["allows_at_preceding"])
        for security, side in (("A", "sell"), ("B", "buy")):
            row = by_key[security, side]
            self.assertEqual((row["min_buffer_bp"], row["adverse_bp"]), (0, "-10000/99"))
            self.assertIsNone(row["preceding_buffer_bp"])
            self.assertTrue(row["allows_at_min"])

    def test_equality_at_zero_and_exact_integer_threshold(self):
        result = buffer_panel(
            [signal("A", 10000), signal("B", 10000, ordinal=2), signal("C", 10000, ordinal=3)],
            [close("A", 10000), close("B", 10100), close("C", 9900)],
        )
        by_key = {(row["security_id"], row["side"]): row for row in result["observations"]}
        for side in ("buy", "sell"):
            self.assertEqual(by_key["A", side]["min_buffer_bp"], 0)
            self.assertEqual(by_key["A", side]["adverse_bp"], 0)
        self.assertEqual(by_key["B", "buy"]["min_buffer_bp"], 100)
        self.assertEqual(by_key["C", "sell"]["min_buffer_bp"], 100)
        self.assertEqual((limit_cents(10000, "buy", 99), limit_cents(10000, "sell", 99)), (10099, 9901))

    def test_full_key_preserves_issue_on_two_dates(self):
        result = buffer_panel(
            [signal("A", 10000), signal("A", 10000, on="2020-01-31")],
            [close("A", 10000), close("A", 10120, on="2020-01-31", next_date="2020-02-03")],
        )
        self.assertEqual(result["status"], "OK")
        self.assertEqual(result["summary"]["pairs"], 2)
        self.assertEqual([row["min_buffer_bp"] for row in result["observations"] if row["side"] == "buy"],
                         [0, 120])

    def test_unknown_stays_out_of_known_coverage(self):
        result = buffer_panel(
            [signal("A", 10000), signal("B", 10000, ordinal=2), signal("C", 10000, ordinal=3)],
            [close("A", 10000), close("B", 10000, status="UNKNOWN")],
        )
        self.assertEqual(result["status"], "UNKNOWN")
        self.assertEqual(result["summary"]["known_pairs"], 1)
        self.assertEqual(result["summary"]["unknown_pairs"], 2)
        self.assertEqual({issue["reason"] for issue in result["issues"]},
                         {"NEXT_CLOSE_PRICE_UNKNOWN", "NEXT_CLOSE_ROW_MISSING"})
        for row in result["summary"]["coverage_all"]:
            self.assertEqual((row["known_pairs"], row["unknown_pairs"], row["admitted"]), (1, 2, 1))
        self.assertTrue(all(row["close_cents"] is None for row in result["observations"] if row["status"] == "UNKNOWN"))

    def test_duplicate_key_does_not_multiply_observations(self):
        result = buffer_panel([signal("A", 10000)],
                              [close("A", 10000), close("A", 10000)])
        self.assertEqual(result["status"], "STOP")
        self.assertEqual(result["summary"]["stop_pairs"], 1)
        self.assertEqual(len(result["observations"]), 2)
        self.assertEqual(result["issues"], [{"key": "2019-12-31/A", "reason": "DUPLICATE_SIGNAL_SECURITY"}])

    def test_conflicting_signal_date_or_ordinal_stops_affected_pairs(self):
        for marks, closes, reason in (
            ([signal("A", 10000), signal("B", 10000)],
             [close("A", 10000), close("B", 10000)], "DUPLICATE_SIGNAL_ORDINAL"),
            ([signal("A", 10000), signal("B", 10000, ordinal=2)],
             [close("A", 10000), close("B", 10000, next_date="2020-01-03")], "NEXT_CLOSE_DATE_CONFLICT"),
        ):
            with self.subTest(reason=reason):
                result = buffer_panel(marks, closes)
                self.assertEqual(result["status"], "STOP")
                self.assertEqual(result["summary"]["stop_pairs"], 2)
                self.assertEqual({issue["reason"] for issue in result["issues"]}, {reason})

    def test_pinned_192_pairs_and_two_sided_witnesses(self):
        result = buffer_panel(read("signals"), read("next"))
        self.assertEqual((result["status"], result["issues"]), ("OK", []))
        self.assertEqual((result["summary"]["signals"], result["summary"]["known_pairs"]), (12, 192))
        self.assertEqual(set(result["summary"]["pairs_by_signal"].values()), {16})
        self.assertEqual(len(result["observations"]), 384)
        self.assertEqual(len(result["rows"]["buffer_coverage.csv"]), 104)
        expected = {"buy": [89, 133, 165, 181], "sell": [103, 149, 176, 188]}
        for side, counts in expected.items():
            rows = [row for row in result["summary"]["coverage_all"] if row["side"] == side]
            self.assertEqual([row["admitted"] for row in rows], counts)
            self.assertEqual([Fraction(row["admitted_share_known"]) for row in rows],
                             [Fraction(count, 192) for count in counts])
        by_signal = {}
        for row in result["observations"]:
            by_signal.setdefault(row["signal"], set()).add(row["ordinal"])
            self.assertTrue(row["allows_at_min"])
            if row["min_buffer_bp"] > 0:
                self.assertFalse(row["allows_at_preceding"])
            else:
                self.assertIsNone(row["allows_at_preceding"])
        self.assertTrue(all(ordinals == set(range(1, 17)) for ordinals in by_signal.values()))
        json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
