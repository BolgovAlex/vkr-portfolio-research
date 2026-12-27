from collections import defaultdict
from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import unittest

from adapter import control, prepare, price_slice
from run import pinned_inputs
from synthetic import run_examples


HERE = Path(__file__).resolve().parent


class PriceContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.example = control.Example()
        cls.results = run_examples()

    def sample(self):
        day = "2020-01-08"
        signal = self.example.cases[day]["signal"]
        _, prices, pair = self.example.inputs(signal, day)
        return prices, pair

    def test_calendar_keeps_settlement_only_on_first_session(self):
        window = self.example.windows[0]
        signal, first, later = window["signal"], *window["days"][:2]
        _, prices, _ = self.example.inputs(signal, first)
        target = price_slice(signal, first, prices["closes"], prices["execution"], prices["settlement"])
        self.assertEqual(len(target["execution"]), 17)
        self.assertEqual(len(target["settlement"]), 1)
        self.assertEqual(target["settlement"][0]["sale_date"], first)
        _, day_prices, _ = self.example.inputs(signal, later)
        settlement = [{"sale_date": later, "settlement_t_plus_2": self.example.days[3],
                       "first_open_strictly_after": self.example.days[4]}]
        target = price_slice(signal, later, day_prices["closes"], [], settlement)
        self.assertEqual(target["closes"], day_prices["closes"])
        self.assertEqual((target["execution"], target["settlement"]), ([], []))
        illegal = [{**prices["execution"][0], "date": later}]
        self.assertEqual(price_slice(signal, later, day_prices["closes"], illegal, settlement)["issues"][0]["reason"],
                         "EXECUTION_OUTSIDE_FIRST_SESSION")

    def test_prepare_proves_exact_pair_and_preserves_every_other_row(self):
        prices, pair = self.sample()
        before = deepcopy(prices)
        key = pair["security_id"]
        approved = prepare(prices, pair, 10)
        self.assertEqual((approved["status"], approved["applied"], approved["quantity"]), ("OK", True, 10))
        after = approved.get("data")
        if not isinstance(after, dict):
            self.fail("missing prepared price data")
        initial_rows, revised_rows = prices["closes"], after["closes"]
        self.assertEqual([row["security_id"] for row in revised_rows], [row["security_id"] for row in initial_rows])
        for old, new in zip(initial_rows, revised_rows):
            if old["security_id"] == key:
                self.assertEqual(new, {**old, **pair["changes"]["close"]})
            else:
                self.assertEqual(new, old)
        self.assertEqual(prices, before)
        neutral = prepare(prices, pair, 0)
        self.assertEqual((neutral["status"], neutral["applied"], neutral["data"]), ("OK", False, before))
        self.assertIsNot(neutral["data"], prices)

    def test_tampering_is_rejected_even_without_a_holding(self):
        prices, pair = self.sample()
        for field in ("event", "close"):
            changed = deepcopy(pair)
            changes = changed["changes"][field]
            name = next(iter(changes))
            changes[name] = "ALTERED"
            result = prepare(prices, changed, 0)
            self.assertEqual((result["status"], result["issues"][0]["reason"]), ("STOP", "UNPINNED_SYNTHETIC_PAIR"))
        for qty in (-1, True, 2.0):
            self.assertEqual(prepare(prices, pair, qty)["issues"][0]["reason"], "INVALID_QUANTITY")
        altered_price = deepcopy(prices)
        issue = pair["security_id"]
        next(row for row in altered_price["closes"] if row["security_id"] == issue)["source_close_usd"] = "63.06"
        self.assertEqual(prepare(altered_price, pair, 1)["issues"][0]["reason"], "ORIGINAL_CLOSE_CONFLICT")
        missing = {**prices, "closes": [row for row in prices["closes"] if row["security_id"] != issue]}
        answer = prepare(missing, pair, 1)
        self.assertEqual((answer["status"], answer["issues"][0]["reason"]), ("UNKNOWN", "ORIGINAL_CLOSE_MISSING"))

    def test_tampered_bystander_prices_stop_on_all_three_special_dates(self):
        for day, expected in self.example.cases.items():
            signal = expected["signal"]
            _, prices, pair = self.example.inputs(signal, day)
            altered = deepcopy(prices)
            bystander = "SYN.002"
            row = next(row for row in altered["closes"] if row["security_id"] == bystander)
            if day == "2020-01-08":
                self.assertEqual(row["source_close_usd"], "66.15")
                self.assertEqual(row["admissible_close_usd"], "66.15")
            row.update(source_close_usd="500.00", admissible_close_usd="500.00")
            for quantity in (0, 10):
                with self.subTest(day=day, quantity=quantity):
                    self.assertEqual(prepare(altered, pair, quantity), {"status": "STOP", "issues": [{
                        "key": f"{signal}/{day}/{bystander}", "reason": "ORIGINAL_CLOSE_CONFLICT",
                    }]})

    def test_complete_reordered_slice_keeps_received_order_for_zero_and_positive_quantity(self):
        for day, expected in self.example.cases.items():
            _, prices, pair = self.example.inputs(expected["signal"], day)
            prices["closes"].reverse()
            for quantity in (0, 10):
                with self.subTest(day=day, quantity=quantity):
                    original = deepcopy(prices)
                    prepared = prepare(prices, pair, quantity)
                    self.assertEqual(prices, original)
                    self.assertEqual((prepared["status"], prepared["applied"]), ("OK", quantity > 0))
                    expected_data = deepcopy(original)
                    if quantity > 0:
                        issue = pair["security_id"]
                        row = next(row for row in expected_data["closes"] if row["security_id"] == issue)
                        row.update(pair["changes"]["close"])
                    self.assertEqual(prepared["data"], expected_data)

    def test_missing_and_duplicate_source_keys_keep_distinct_statuses_for_both_quantities(self):
        prices, pair = self.sample()
        source = pair["security_id"]
        other = "SYN.002"
        for quantity in (0, 10):
            for issue in (source, other):
                with self.subTest(issue=issue, quantity=quantity):
                    missing = {**prices, "closes": [row for row in prices["closes"] if row["security_id"] != issue]}
                    result = prepare(missing, pair, quantity)
                    self.assertEqual(result, {"status": "UNKNOWN", "issues": [{
                        "key": f"2019-12-31/2020-01-08/{issue}", "reason": "ORIGINAL_CLOSE_MISSING",
                    }]})
                    row = next(row for row in prices["closes"] if row["security_id"] == issue)
                    duplicate = {**prices, "closes": [*prices["closes"], row]}
                    result = prepare(duplicate, pair, quantity)
                    self.assertEqual(result, {"status": "STOP", "issues": [{
                        "key": f"closes/2019-12-31/2020-01-08/{issue}", "reason": "DUPLICATE_PRICE_KEY",
                    }]})
            empty_quote = deepcopy(prices)
            row = next(row for row in empty_quote["closes"] if row["security_id"] == source)
            row["source_close_usd"] = ""
            self.assertEqual(prepare(empty_quote, pair, quantity), {"status": "UNKNOWN", "issues": [{
                "key": f"2019-12-31/2020-01-08/{source}", "reason": "ORIGINAL_CLOSE_MISSING",
            }]})

    def test_required_mark_and_joint_rights_are_separate(self):
        groups = self.results["fixtures"]["events"]
        for date, cents, earn, pay_date in [
            ("2020-01-08", 6305, 3_500_000, "2020-01-15"), ("2020-06-05", 10692, 7_800_000, "2020-07-13"),
            ("2020-12-07", 7144, 4_200_000, "2021-01-08"),
        ]:
            with self.subTest(date=date):
                group = groups[date]
                cases = group["cases"]
                self.assertEqual(cases["PRICE_ONLY"]["close"]["response"]["status"], "OK")
                self.assertEqual(cases["PRICE_ONLY"]["rights"]["response"]["status"], "STOP")
                self.assertEqual(cases["RIGHT_ONLY"]["close"]["response"]["status"], "UNKNOWN")
                self.assertEqual(cases["RIGHT_ONLY"]["rights"]["response"]["status"], "OK")
                advance = cases["BOTH_HELD"]["advance"]["response"]
                paper = group["pair"]["security_id"]
                self.assertEqual((advance["account"]["marks_cents"][paper], advance["earned_micro"]), (cents, earn))
                self.assertEqual(advance["account"]["rights"][0]["planned"], pay_date)
                self.assertEqual(advance["account"]["stock"], {paper: 10})
                self.assertEqual(cases["BOTH_ZERO"]["advance"]["response"]["account"]["nav_micro"], 100_000_000_000)
                self.assertEqual(group["held_mark_missing"]["response"]["status"], "UNKNOWN")
                self.assertEqual(group["tampered_single_price_field"]["response"]["status"], "STOP")

    def test_sale_settlement_clock_and_right_in_cash_are_distinct(self):
        sale, between, t2, release = self.results["rows"]["synthetic_settlement.csv"]
        self.assertEqual((sale["date"], sale["filled_shares"], sale["first_open_after_t_plus_2"]),
                         ("2020-07-01", -10, "2020-07-07"))
        self.assertEqual((t2["date"], t2["paid_micro"], t2["pending_after_micro"]),
                         ("2020-07-06", 5_000_000, 1_067_079_780))
        self.assertEqual(release["cash_after_micro"] - t2["cash_after_micro"], 1_067_079_780)
        self.assertEqual((between["rights_after_micro"], release["pending_after_micro"]), (5_000_000, 0))

    def test_price_slice_agrees_with_published_calendar_and_all_r25_dates(self):
        _, data = pinned_inputs(HERE.parents[4])
        closes, execution = defaultdict(list), defaultdict(list)
        for group, key in ((closes, "closes"), (execution, "execution")):
            for row in data[key]:
                group[row["signal"], row["date"]].append(row)
        settlements = {row["sale_date"]: row for row in data["settlements"]}
        starts = {row["signal"]: row["execution"] for row in data["windows"]}
        counts = defaultdict(int)
        for row in data["sessions"]:
            key = row["signal"], row["date"]
            prices = price_slice(*key, closes[key], execution[key], [settlements[key[1]]])
            self.assertEqual(set(prices), {"closes", "execution", "settlement"})
            self.assertEqual(len(prices["settlement"]), int(starts[key[0]] == key[1]))
            for name, entries in prices.items():
                counts[name] += len(entries)
        self.assertEqual(dict(counts), {"closes": 10_319, "execution": 490, "settlement": 12})

    def test_public_functions_load_by_path(self):
        spec = spec_from_file_location("hq_r67_sol_4", HERE / "adapter.py")
        if spec is None or spec.loader is None:
            self.fail("missing role adapter")
        imported = module_from_spec(spec)
        spec.loader.exec_module(imported)
        self.assertEqual(imported.process(self.results["example"]["request"]), self.results["example"]["response"])


if __name__ == "__main__":
    unittest.main()
