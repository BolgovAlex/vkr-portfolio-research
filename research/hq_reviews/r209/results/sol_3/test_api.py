from copy import deepcopy
from fractions import Fraction
import unittest

from api import feed, funding


def example():
    return {
        "signals": {"H": [
            {"signal": "2020-01-02", "execution": "2020-01-03",
             "cash": 300_000_000, "reserve": 200_000_000, "slack": 100_000_000},
            {"signal": "2020-01-06", "execution": "2020-01-07",
             "cash": 200_010_003, "reserve": 200_000_000, "slack": 10_003},
            {"signal": "2020-01-08", "execution": "2020-01-09",
             "cash": 200_029_996, "reserve": 200_000_000, "slack": 29_996},
        ]},
        "groups": {
            "sale": {
                "signal": "2020-01-02", "date": "2020-01-03", "settled": "2020-01-08",
                "d": -1, "p": 24_000, "cap": 2, "qty": {"H": 1}, "limits": {"H": 23_998},
            },
            "buy": {
                "signal": "2020-01-02", "date": "2020-01-03", "settled": None,
                "d": 1, "p": 12_000, "cap": 1, "qty": {"H": 1, "B": 1},
                "limits": {"H": 12_004, "B": 12_001},
            },
        },
    }


class FundingTests(unittest.TestCase):
    def test_fractional_threshold_and_settlement_on_signal(self):
        result = funding(example(), "H")
        self.assertEqual((result["status"], result["threshold_bp"]), ("CROSS", "5/6"))
        self.assertEqual(result["signal"], "2020-01-08")
        self.assertEqual((result["slack_before"], result["slack_at"]), (19_999, -1))
        self.assertEqual(result["signals"][1]["at_10_bp"], {"buy_extra": 10_003, "sale_extra": 0, "slack": 0})
        self.assertEqual(result["example"]["sale_extra"], 19_994)

    def test_simultaneous_steps_choose_earliest_short(self):
        data = example()
        second = data["signals"]["H"][1]
        second["cash"] -= 1
        second["slack"] -= 1
        result = funding(data, "H")
        self.assertEqual((result["threshold_bp"], result["signal"]), ("5/6", "2020-01-06"))
        self.assertEqual((result["slack_before"], result["slack_at"]), (10_002, -1))

    def test_zero_on_common_limits_is_feasible(self):
        data = example()
        last = data["signals"]["H"][-1]
        last["cash"] += 1
        last["slack"] += 1
        late_buy = deepcopy(data["groups"]["buy"])
        late_buy.update(signal=last["signal"], date=last["execution"])
        data["groups"]["late_buy"] = late_buy
        result = funding(data, "H")
        self.assertEqual((result["status"], result["threshold_bp"]), ("NO_CROSS", None))
        self.assertEqual((result["limit"]["min_slack"], result["limit"]["first_short"]), (0, None))
        self.assertEqual(result["example"]["signal"], "2020-01-06")

    def test_missing_settlement_is_unknown_above_zero(self):
        data = example()
        data["groups"]["sale"]["settled"] = None
        result = funding(data, "H")
        self.assertEqual((result["status"], result["threshold_bp"]), ("UNKNOWN", None))
        self.assertEqual(result["levels"]["0"]["min_slack"], 10_003)
        self.assertIsNone(result["levels"]["10"]["min_slack"])
        self.assertIsNone(result["signals"][2]["at_10_bp"])

    def test_archived_first_thresholds_against_direct_sums(self):
        data = feed.load()
        expected = {
            "H": ("10000/927", "2020-09-30", 290_805, -1_729_801, 12),
            "B": ("4375/947", "2020-11-30", 479_227, -280_545, 8),
            "M": ("20000/1481", "2020-09-30", 22_297, -777_943, 12),
        }
        for book, (rate, date, before, at, funded_at_10) in expected.items():
            with self.subTest(book=book):
                result = funding(data, book)
                self.assertEqual(len(result["signals"]), 12)
                self.assertEqual(
                    (result["threshold_bp"], result["signal"], result["slack_before"], result["slack_at"]),
                    (rate, date, before, at),
                )
                self.assertEqual(sum(r["at_10_bp"]["slack"] >= 0 for r in result["signals"]), funded_at_10)

                shorts = []
                for row in data["signals"][book]:
                    left = right = row["cash"] - row["reserve"]
                    for group in data["groups"].values():
                        qty = group["qty"].get(book, 0)
                        if not qty or feed.due(group) > row["signal"]:
                            continue
                        steps = group["p"] * Fraction(rate) / 10000
                        unit = qty * (10000 + 3 * group["d"])
                        left -= unit * min(group["cap"], (steps.numerator - 1) // steps.denominator)
                        right -= unit * min(group["cap"], steps.numerator // steps.denominator)
                    self.assertGreaterEqual(left, 0)
                    if right < 0:
                        shorts.append((row["signal"], left, right))
                self.assertEqual(shorts[0], (date, before, at))
