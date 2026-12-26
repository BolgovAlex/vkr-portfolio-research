import json
import unittest
from copy import deepcopy
from itertools import product

from run import DAYS, HERE, MODELS, PAIRS, apply_examples, delay_bounds, load_inputs, measure_errors, rights

ROOT = HERE.parents[4]
FE = "CUSIP.337932107"
ATT = "CUSIP.00206R102"


class RightsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.seed, cls.tape, cls.examples = load_inputs(ROOT)
        cls.events, cls.balances, cls.cohorts = apply_examples(cls.seed, cls.tape, cls.examples)

    def test_strict_stops_before_touching_inputs(self):
        class Unreadable:
            def __getattribute__(self, _):
                raise AssertionError("Обращение к входу после остановки")

        blocked = Unreadable()
        expected = {"status": "STOP", "reason": "FE_NONSESSION"}
        self.assertEqual(rights(blocked, blocked, blocked, None, "STRICT"), expected)
        zero_book = self.seed["books"]["B"]
        self.assertEqual(rights(zero_book, zero_book["rights"], {}, blocked, "STRICT"), expected)
        with self.assertRaisesRegex(ValueError, "режим"):
            rights(blocked, blocked, blocked, blocked, "UNKNOWN")

    def test_keys_before_and_after_sale_including_zero(self):
        for model, old, new in (("H", 68_250_000, 35_000_000), ("B", 0, 0), ("M", 64_350_000, 33_000_000)):
            book = self.seed["books"][model]
            held = {sid: position["held"] for sid, position in book["positions"].items()}
            mark = self.examples["MARK"][model]
            day = {key: value for key, value in self.tape["MARK"][0].items() if key != "marks"}
            result = rights(book, book["rights"], held, day, "NEXT_CLOSE")
            new_claim = {"sid": FE, "origin": "D0", "amount": new, "due": 2}
            old_claim = {"sid": FE, "origin": "2020-02-06", "amount": old, "due": 0}
            self.assertIn(old_claim, result["paid"])
            self.assertIn(new_claim, result["created"])
            self.assertIn(new_claim, result["opened"])
            self.assertNotIn(old_claim, result["opened"])
            self.assertEqual(mark["after"].get(FE, 0), 0)
            for t in (1, 2):
                result = rights(book, result["opened"], mark["after"], self.tape["MARK"][t], "NEXT_CLOSE")
            self.assertIn(new_claim, result["paid"])
            self.assertNotIn(new_claim, result["opened"])

    def test_missing_coverage_position_origin_or_due_stops(self):
        book = deepcopy(self.seed["books"]["H"])
        held = {sid: position["held"] for sid, position in book["positions"].items()}
        day = deepcopy(self.tape["MARK"][3])
        del day["coverage"][ATT]
        with self.assertRaisesRegex(ValueError, f"UNKNOWN охват.*{ATT}"):
            rights(book, [], held, day, "NEXT_CLOSE")
        day = deepcopy(self.tape["MARK"][0])
        day["coverage"][FE] = 0
        with self.assertRaisesRegex(ValueError, f"coverage/ex.*{FE}"):
            rights(book, book["rights"], held, day, "NEXT_CLOSE")
        with self.assertRaisesRegex(ValueError, f"before.{FE}"):
            rights(book, book["rights"], {}, self.tape["MARK"][0], "NEXT_CLOSE")
        day = deepcopy(self.tape["MARK"][0])
        del day["ex"][FE]["due"]
        with self.assertRaisesRegex(ValueError, "due"):
            rights(book, book["rights"], held, day, "NEXT_CLOSE")
        book["rights"].append(book["rights"][0])
        with self.assertRaisesRegex(ValueError, "повтор права"):
            rights(book, book["rights"], held, self.tape["MARK"][0], "NEXT_CLOSE")
        outside = deepcopy(self.seed["books"]["B"])
        outside["outside_zero"] = {}
        with self.assertRaisesRegex(ValueError, f"UNKNOWN количество {FE}"):
            rights(outside, [], {}, self.tape["MARK"][0], "NEXT_CLOSE")

    def test_json_resume_at_every_close_and_inputs_unchanged(self):
        original = deepcopy((self.seed, self.tape, self.examples))
        self.assertEqual(len(self.balances), 75)
        for case, days in self.tape.items():
            for model, book in self.seed["books"].items():
                direct = restored = book["rights"]
                example = self.examples[case][model]
                for t, day in enumerate(days):
                    before = example["after"] if t else {s: p["held"] for s, p in book["positions"].items()}
                    continuous = rights(book, direct, before, day, "NEXT_CLOSE")
                    resumed = rights(book, restored, before, day, "NEXT_CLOSE")
                    self.assertEqual(resumed, continuous)
                    self.assertEqual((resumed["grant"], resumed["pay"]), (example["grant"][t], example["pay"][t]))
                    self.assertEqual(sum(r["amount"] for r in restored) + resumed["grant"],
                                     sum(r["amount"] for r in resumed["opened"]) + resumed["pay"])
                    direct = continuous["opened"]
                    restored = json.loads(json.dumps(resumed, sort_keys=True))["opened"]
        self.assertEqual((self.seed, self.tape, self.examples), original)

    def test_erroneous_filters_and_zero_claims(self):
        errors = measure_errors(self.cohorts, self.seed, self.examples)
        by_key = {(r["case"], r["model"], r["t"], r["faulty_rule"]): r for r in errors}
        for t in DAYS:
            row = by_key["MARK", "H", t, "GRANT_AFTER_TRADE"]
            self.assertEqual(row["delta_open_rights_micro"], -35_000_000 if t < 2 else 0)
            self.assertEqual(row["delta_payment_micro"], -35_000_000 if t == 2 else 0)
            self.assertEqual(row["delta_opening_cash_micro"], -35_000_000 if t >= 3 else 0)
            self.assertEqual(row["delta_nav_micro"], -35_000_000)
            self.assertEqual(by_key["BUY_ONLY", "H", t, "DROP_EXCLUDED"]["delta_nav_micro"], -103_250_000)
            self.assertEqual(by_key["BUY_ONLY", "H", t, "DROP_NO_HOLDING"]["delta_nav_micro"], 0)
            self.assertEqual(by_key["MARK", "B", t, "DROP_NO_HOLDING"]["delta_nav_micro"], -23_750_000)
        zero_rows = [r for r in errors if r["faulty_rule"] == "DROP_ZERO_AMOUNT"]
        self.assertEqual(min(r["delta_open_count"] for r in zero_rows), -6)
        for row in zero_rows:
            self.assertTrue(all(v == 0 for k, v in row.items() if k.endswith("_micro")))

    def test_delay_bounds_against_replaying_every_joint_profile(self):
        bounds, keys = delay_bounds(self.cohorts, self.seed["settlement_days"])
        self.assertEqual(len(bounds), 150)
        expected_keys = [(FE, "2020-02-06"), (FE, "D0"), (ATT, "D1")]
        profiles = tuple("".join(codes) for codes in product("KNW", repeat=3))
        for case, days in self.tape.items():
            self.assertEqual([(r["sid"], r["origin"]) for r in keys if r["case"] == case and r["model"] == "H"], expected_keys)
            cash = {}
            for profile in profiles:
                decisions = dict(zip(expected_keys, profile))
                for model, book in self.seed["books"].items():
                    example = self.examples[case][model]
                    received = 0

                    def move(raw, sid):
                        option = decisions.get((sid, raw["origin"]), "K")
                        if option == "W":
                            return dict(raw, due=None)
                        if option == "N":
                            return dict(raw, due=raw["due"] + 1)
                        return raw.copy()

                    opened = [move(raw, raw["sid"]) for raw in book["rights"]]
                    for t, day in enumerate(days):
                        cash[profile, model, t] = received
                        shifted = dict(day, ex={sid: move(raw, sid) for sid, raw in day["ex"].items()})
                        held = example["after"] if t else {sid: position["held"] for sid, position in book["positions"].items()}
                        result = rights(book, opened, held, shifted, "NEXT_CLOSE")
                        opened = result["opened"]
                        received += result["pay"]
                        baseline_asset = sum(r["amount"] for r in book["rights"]) + sum(example["grant"][:t+1])
                        self.assertEqual(received + sum(r["amount"] for r in opened), baseline_asset)

            for t in DAYS:
                for left, right in [(model, None) for model in MODELS] + list(PAIRS):
                    scores = []
                    for profile in profiles:
                        left_loss = cash["KKK", left, t] - cash[profile, left, t]
                        right_loss = (cash["KKK", right, t] - cash[profile, right, t]) if right else 0
                        scores.append((left_loss - right_loss, 3 - profile.count("K"), profile))
                    pair = f"{left}-{right}" if right else None
                    row = next(r for r in bounds if r["case"] == case and r["t"] == t
                               and r["model"] == (left if not right else None) and r["pair"] == pair)
                    self.assertEqual((row["min_lost_available_micro"], row["min_delays"], row["min_profile"]), min(scores))
                    self.assertEqual((row["max_lost_available_micro"], row["max_delays"], row["max_profile"]),
                                     min(scores, key=lambda score: (-score[0], score[1], score[2])))


if __name__ == "__main__":
    unittest.main()
