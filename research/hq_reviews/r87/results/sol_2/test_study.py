from collections import Counter
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
import tempfile
import unittest

from ledger import KEY, Refusal, amount, decimal_text, fragment, minimum_rate, right_calendar, sign
from run import probes, summarize
from study import R86, R87, index, load_cases, make_case, read_rows, study, verify_inputs


ROOT = Path(__file__).resolve().parents[5]


def key_for(row):
    return tuple(row[name] for name in KEY)


class StudyTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        verify_inputs(ROOT)
        cls.cases, cls.calendar = load_cases(ROOT)
        cls.result = study(cls.cases, cls.calendar)
        cls.summary = summarize(cls.result)
        cls.by_key = {key_for(row): row for row in cls.result["positions"]}
        cls.cash_key = ("2021", "2021-11-30", "2021-12-09", "CUSIP.69351T106")
        cls.diagnostic_key = ("2019", "2019-01-31", "2019-02-13", "CUSIP.29364G103")

    def test_scope_and_exact_component_values(self):
        rows = self.by_key
        self.assertEqual(list(rows), sorted(rows))
        self.assertEqual(len(rows), 20)
        self.assertEqual(self.summary["distinct_dates"], 19)
        self.assertEqual(Counter(row["year"] for row in self.result["positions"]), {"2019": 10, "2021": 10})
        expected = {
            "CUSIP.713448108": ("16016", "16062", "107.5", "16169.5", "153.5"),
            "CUSIP.69351T106": ("2917", "2860", "41.5", "2901.5", "-15.5"),
            "CUSIP.931142103": ("13715", "13850", "55", "13905", "190"),
            "CUSIP.609207105": ("6637", "6575", "35", "6610", "-27"),
        }
        seen = set()
        for row in rows.values():
            self.assertEqual(row["cash_availability"], "UNKNOWN")
            self.assertEqual(row["event_result"], "UNKNOWN")
            self.assertEqual(row["scheduled_payment_date"], "")
            code = row["security_id"]
            if row["status"] == "OK":
                seen.add(code)
                values = tuple(row[name] for name in
                               ("opening_usd", "stock_usd", "right_usd", "total_usd", "change_usd"))
                self.assertEqual(values, tuple(Fraction(value) for value in expected[code]))
                self.assertEqual(row["payment_scope"], "OUTSIDE")
            else:
                self.assertIsNotNone(row["opening_usd"])
                self.assertTrue(all(row[name] is None for name in ("stock_usd", "right_usd", "total_usd", "change_usd")))
                self.assertEqual(row["reason"], "CLOSE_UNKNOWN|RATE_UNKNOWN")
        self.assertEqual(seen, set(expected))

    def test_diagnostic_price_keeps_unknown_right_and_total(self):
        rows = [row for row in self.result["sensitivity"] if key_for(row) == self.diagnostic_key]
        self.assertEqual(len(rows), 5)
        for row in rows:
            self.assertEqual(row["status"], "UNKNOWN")
            self.assertEqual(row["stock_usd"], row["price_cents"])
            self.assertTrue(all(row[name] is None for name in ("right_usd", "total_usd", "change_usd")))
        candidate = next(row for row in rows if row["method"] == "CANDIDATE")
        self.assertEqual((candidate["stock_usd"], candidate["stock_change_usd"]), (8936, -150))
        self.assertIsNone(self.by_key[self.diagnostic_key]["stock_usd"])

    def test_missing_method_with_known_right_keeps_known_component(self):
        row = next(row for row in self.result["sensitivity"] if row["date"] == "2021-12-02"
                   and row["method"] == "MEAN5")
        self.assertEqual(row["status"], "UNKNOWN")
        self.assertEqual(row["right_usd"], Fraction("107.5"))
        self.assertIsNone(row["stock_usd"])
        self.assertIsNone(row["change_usd"])

    def test_missing_base_price_keeps_sign_comparison_unknown(self):
        source = next(case for case in self.cases if case.key == self.cash_key)
        unresolved = replace(source, approved_cents=None, price_status="UNKNOWN")
        results = study([unresolved], self.calendar)
        position = results["positions"][0]
        self.assertEqual(position["right_usd"], Fraction("41.5"))
        self.assertIsNone(position["total_usd"])
        for row in results["signs"]:
            self.assertEqual(row["status"], "UNKNOWN")
            self.assertIsNone(row["strict_flip"])

    def test_thresholds_use_exact_printed_prices(self):
        rows = self.result["thresholds"]
        self.assertEqual(len(rows), 78)
        self.assertEqual(Counter(row["year"] for row in rows), {"2019": 48, "2021": 30})
        self.assertEqual(Counter(row["zero_rate_sign"] for row in rows),
                         {"NEGATIVE": 40, "POSITIVE": 19, "ZERO": 19})
        self.assertEqual(max(row["break_even_usd"] for row in rows), Fraction("2.82"))
        peer = next(row for row in rows if key_for(row) == self.diagnostic_key and row["method"] == "PEERS")
        self.assertEqual(peer["break_even_usd"], Fraction("0.10645577"))
        self.assertEqual(decimal_text(peer["break_even_usd"]), "0.10645577")
        for row in rows:
            opening = self.by_key[key_for(row)]["opening_usd"]
            check = fragment(opening, row["price_cents"], row["break_even_usd"])
            self.assertGreaterEqual(check["change_usd"], 0)
            if row["break_even_usd"] > 0:
                slightly_less = row["break_even_usd"] * Fraction(999, 1000)
                self.assertLess(fragment(opening, row["price_cents"], slightly_less)["change_usd"], 0)

    def test_strict_rate_boundary_and_zero(self):
        high = minimum_rate(100, 101)
        self.assertEqual((high["break_even_usd"], high["strict_gain_relation"], high["zero_rate_sign"]),
                         (0, "ALL_NONNEGATIVE", "POSITIVE"))
        self.assertIsNone(high["equality_rate_usd"])
        same = minimum_rate(100, 100)
        self.assertEqual((same["sign_at_break_even"], same["equality_rate_usd"],
                          same["strict_gain_relation"]), ("ZERO", 0, "GT_THRESHOLD"))
        low = minimum_rate(100, 99)
        self.assertEqual((low["break_even_usd"], low["sign_at_break_even"], low["zero_rate_sign"]),
                         (Fraction("0.01"), "ZERO", "NEGATIVE"))

    def test_replacing_price_alone_flips_two_keys(self):
        known = [row for row in self.result["signs"] if row["status"] == "OK"]
        flips = [row for row in known if row["strict_flip"]]
        self.assertEqual(len(known), 18)
        self.assertEqual(len(flips), 6)
        self.assertEqual(Counter(row["security_id"] for row in flips), {"CUSIP.69351T106": 4, "CUSIP.609207105": 2})
        self.assertEqual(sum(row["zero_touch"] for row in known), 0)
        witness = next(row for row in flips if key_for(row) == self.cash_key and row["method"] == "PREV")
        self.assertEqual((witness["rate_usd"], witness["zero_change_price_cents"]), (Fraction("0.415"), Fraction("2875.5")))
        self.assertEqual((witness["approved_change_usd"], witness["scenario_change_usd"]),
                         (Fraction("-15.5"), Fraction("41.5")))

    def test_exact_tie_and_single_cent_jump(self):
        rate = Fraction("0.415")
        self.assertEqual(fragment(2917, Fraction("2875.5"), rate)["change_usd"], 0)
        for price, expected in ((2875, Fraction("-0.5")), (2876, Fraction("0.5"))):
            self.assertEqual(fragment(2917, price, rate)["change_usd"], expected)

    def test_explicit_zero_and_missing_price_or_rate(self):
        self.assertIsNone(amount("", "rate"))
        self.assertEqual(amount("0", "rate"), 0)
        self.assertEqual(fragment(99, 99, amount("0", "rate"))["right_usd"], 0)
        self.assertEqual(fragment(99, 99, amount("0", "rate"))["status"], "OK")
        self.assertIsNone(fragment(99, 99, amount("", "rate"))["change_usd"])
        incomplete = fragment(99, None, Fraction("0.25"))
        self.assertEqual(incomplete["right_usd"], 25)
        self.assertEqual((incomplete["change_usd"], incomplete["reason"]), (None, "CLOSE_UNKNOWN"))
        self.assertEqual(sign(None), "UNKNOWN")

    def test_rights_to_last_close_without_receipts(self):
        rows = self.result["rights_calendar"]
        self.assertEqual(len(rows), 78)
        for record in self.result["right_dates"]:
            matching = [row for row in rows if key_for(row) == key_for(record)]
            self.assertEqual(matching[0]["calendar_date"], record["date"])
            self.assertEqual(matching[-1]["calendar_date"], "2021-12-31")
            self.assertEqual(sum(row["starts_right"] for row in matching), 1)
            self.assertTrue(all(row["right_status"] == "OPEN_CONDITIONAL"
                                and row["open_right_usd"] == record["event_right_usd"]
                                and row["due_in_period_by_plan"] == 0
                                and row["actual_credit_status"] == row["cash_availability"] == "UNKNOWN"
                                and not row["scheduled_payment_date"] for row in matching))
        witness = next(row for row in self.result["right_dates"] if key_for(row) == self.cash_key)
        self.assertEqual((witness["dates"], witness["trading_closes"]), (23, 16))

    def test_unproven_payment_and_truncated_calendar(self):
        dates, trading, _ = self.calendar["2021"]
        unavailable = right_calendar(self.cash_key, Fraction("41.5"), "UNKNOWN", dates, max(trading))
        self.assertEqual((unavailable["status"], unavailable["reason"], unavailable["rows"]),
                         ("UNKNOWN", "PAYMENT_SCOPE_UNKNOWN", []))
        with self.assertRaises(Refusal) as failure:
            right_calendar(self.cash_key, Fraction("41.5"), "OUTSIDE", dates[:-1], max(trading))
        self.assertEqual(failure.exception.status, "UNKNOWN")

    def test_dated_evidence_and_unconfirmed_prices_cannot_be_substituted(self):
        priority = index(read_rows(ROOT, R86 / "acceptance/output/priority.csv"))
        recovery = index([row for row in read_rows(ROOT, R86 / "shared/recovery.csv") if row["focus"] == "1"],
                         with_kind=True)
        quote, div = [recovery[(*self.diagnostic_key, kind)] for kind in ("CLOSE", "dividends")]
        row = priority[self.diagnostic_key]
        for amended, event in (
            (dict(row, conditional_cents=row["candidate_cents"]), div),
            (dict(row, rate_usd="0"), div),
            (row, dict(div, date="2019-02-14")),
        ):
            with self.subTest(row=amended, event=event):
                with self.assertRaises(Refusal) as error:
                    make_case(amended, quote, event)
                self.assertEqual(error.exception.status, "STOP")

    def test_input_hash_and_duplicate_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / R87).mkdir(parents=True)
            (root / R87 / "sol_2.sha256").write_text(f"{'0' * 64}  proof.csv\n", encoding="utf-8")
            with self.assertRaises(Refusal) as missing:
                verify_inputs(root)
            self.assertEqual(missing.exception.status, "UNKNOWN")
            (root / "proof.csv").write_text("different\n", encoding="utf-8")
            with self.assertRaises(Refusal) as conflict:
                verify_inputs(root)
            self.assertEqual(conflict.exception.status, "STOP")
        one = dict(zip(KEY, self.cash_key, strict=True))
        with self.assertRaises(Refusal) as duplicate:
            index([one, one])
        self.assertEqual(duplicate.exception.status, "STOP")

    def test_published_author_statuses(self):
        records = {row["probe"]: row for row in probes(self.calendar)}
        self.assertEqual(records["INVALID_NEGATIVE_RATE"]["status"], "STOP")
        self.assertEqual(records["UNPROVEN_PAYMENT"]["status"], "UNKNOWN")
        self.assertEqual(records["ZERO_RATE"]["change_sign"], "ZERO")
        self.assertIsNone(records["UNKNOWN_RATE"]["right_usd"])


if __name__ == "__main__":
    unittest.main()
