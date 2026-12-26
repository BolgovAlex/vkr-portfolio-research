"""Авторские проверки общего вектора уступок и отдельных векторов книг"""

import itertools
import json
import sys
import unittest
from pathlib import Path
from typing import cast


ROOT = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(ROOT))

from research.hq_reviews.r51.results.sol_4.bounds import Profile, analyze_bounds


class BoundsTests(unittest.TestCase):
    def test_equal_slopes_cancel_and_one_sided_sale_keeps_its_effect(self):
        purchase, sale = ("A", "BUY"), ("C", "SELL")
        caps = {purchase: 5, sale: 4}
        prices = {purchase: 100, sale: 200}
        profiles: dict[str, Profile] = {
            "B": {"kind": "BOOK", "left": "B", "right": None, "base_micro": 100, "weights": {purchase: 4}},
            "M": {"kind": "BOOK", "left": "M", "right": None, "base_micro": 70, "weights": {purchase: 4, sale: 2}},
            "B-M": {"kind": "PAIR", "left": "B", "right": "M", "base_micro": 30, "weights": {sale: -2}},
        }
        tables = analyze_bounds(caps, prices, {"FULL_MINUS_OLD": profiles})
        _, rows = tables["bounds.csv"]
        row = next(row for row in rows if row["pair"] == "B-M")
        self.assertEqual((row["common_min_micro"], row["common_max_micro"]), (30, 38))
        self.assertEqual((row["separate_min_micro"], row["separate_max_micro"]), (10, 58))
        self.assertEqual(row["common_cancellation_micro"], 20)
        _, witnesses = tables["bound_witnesses.csv"]
        witness = next(row for row in witnesses if row["pair"] == "B-M" and row["extremum"] == "MAX")
        actual = json.loads(cast(str, witness["changed_prices_json"]))
        self.assertEqual(actual, [{"security_id": "C", "side": "SELL", "concession_cents": 4, "price_cents": 196}])

    def test_extrema_and_witnesses_match_all_corners(self):
        keys = (("A", "BUY"), ("C", "SELL"), ("D", "BUY"))
        caps = dict(zip(keys, (5, 4, 0), strict=True))
        prices = dict.fromkeys(keys, 100)
        profiles: dict[str, Profile] = {
            "H": {
                "kind": "BOOK", "left": "H", "right": None, "base_micro": 65,
                "weights": dict(zip(keys, (5, 1, 3), strict=True)),
            },
            "M": {
                "kind": "BOOK", "left": "M", "right": None, "base_micro": 20,
                "weights": dict(zip(keys, (2, 7, 0), strict=True)),
            },
            "H-M": {
                "kind": "PAIR", "left": "H", "right": "M", "base_micro": 45,
                "weights": dict(zip(keys, (3, -6, 3), strict=True)),
            },
        }

        def evaluate(target, concession_vector):
            profile = profiles[target]
            cost = sum(profile["weights"][key] * cents for key, cents in zip(keys, concession_vector, strict=True))
            return profile["base_micro"] - cost

        tables = analyze_bounds(caps, prices, {"FULL_MINUS_EXIT": profiles})
        _, rows = tables["bounds.csv"]
        _, witnesses = tables["bound_witnesses.csv"]
        corners = list(itertools.product(*((0, cap) for cap in caps.values())))
        by_target = {target: [evaluate(target, vector) for vector in corners] for target in profiles}
        pair_separate = [lhs - rhs for lhs in by_target["H"] for rhs in by_target["M"]]
        for row in rows:
            target = cast(str, row["target"])
            values = by_target[target]
            separate = pair_separate if target == "H-M" else values
            self.assertEqual((row["common_min_micro"], row["common_max_micro"]), (min(values), max(values)))
            self.assertEqual((row["separate_min_micro"], row["separate_max_micro"]), (min(separate), max(separate)))
        for witness in witnesses:
            changed_prices = json.loads(cast(str, witness["changed_prices_json"]))
            by_key = {(row["security_id"], row["side"]): row["concession_cents"] for row in changed_prices}
            point = [by_key.get(key, 0) for key in keys]
            achieved = evaluate(witness["target"], point)
            self.assertEqual(witness["effect_micro"], achieved)
            for row in changed_prices:
                key = row["security_id"], row["side"]
                sign = 1 if key[1] == "BUY" else -1
                self.assertEqual(row["price_cents"], prices[key] + sign * by_key[key])

    def test_inconsistent_pair_is_rejected(self):
        key = ("A", "BUY")
        profiles: dict[str, Profile] = {
            "B": {"kind": "BOOK", "left": "B", "right": None, "base_micro": 0, "weights": {key: 1}},
            "H": {"kind": "BOOK", "left": "H", "right": None, "base_micro": 0, "weights": {key: 0}},
            "B-H": {"kind": "PAIR", "left": "B", "right": "H", "base_micro": 0, "weights": {}},
        }
        with self.assertRaisesRegex(ValueError, "Профиль пары"):
            analyze_bounds({key: 1}, {key: 1}, {"FULL_MINUS_OLD": profiles})


if __name__ == "__main__":
    unittest.main()
